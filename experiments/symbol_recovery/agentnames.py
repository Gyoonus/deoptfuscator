#!/usr/bin/env python3
"""Step 5 of symbol recovery: let an agent analyze the obfuscated app from
start to finish with Deoptfuscator's MCP server, and score the names it
records against the same test sets as step 4.

Step 4 sent one request per class family, with the code already
deobfuscated and rendered by the experiment. Here the model gets only the
obfuscated APK and the tools of `deoptfuscator mcp` (overview, deobfuscate,
list_classes, show, search, xrefs, rename, export_names), and decides
itself what to read and what to name. The names it records with `rename`
end up in the names file next to the APK (`app.names.json`); they are then
scored like step 4's:

    library    the 178 UIL identifiers of step 4 (step 3's names), the same
               items as llmnames.json's `v2` condition
    app        the 30 identifiers of the app's own code that appnames.py
               maps to the public source

Exact matches ignore case; sub-token F1 as in step 4. An identifier the
agent did not name counts as not answered (F1 0).

The harness is a plain tool-use loop over the Claude API (the key in the
variable --api-key-env names), with the MCP server's instructions as the
system prompt, as an MCP client such as Claude Code would give them.
Server-side refusal fallbacks are on (unless --no-fallbacks, for models
that have none); old tool results are cleared
server-side once the context grows past --clear-at tokens (names recorded
earlier stay visible in every later tool output). The run stops when the
agent ends its turn, or at --max-cost (a system message asks it to wrap up
at --warn-cost). Tool calls may only name files in the work directory.
Nothing is executed: the server only parses the APK and runs redex-all on
it. The conversation is saved after every turn (--resume continues it);
the saved state and the APKs stay in the work directory, outside git.

    python3 agentnames.py --apk ../../tests/fixtures/2buntu/obfuscated.apk \\
        --work WORK --model MODEL --api-key-env NAME \\
        --out results/agentnames.json [--dry-run | --resume | --score-only]
"""

import argparse
import asyncio
import collections
import json
import os
import shutil
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from llmnames import f1

HERE = os.path.dirname(os.path.abspath(__file__))

SYSTEM = """\
You are an agent in a reverse-engineering session. Your only tools are \
those of the deoptfuscator MCP server; its instructions follow. The \
analysis is static: nothing is installed or run.

# deoptfuscator MCP server instructions

"""

TASK = """\
{apk} is an obfuscated Android app. Use the deoptfuscator tools to find \
out what it does and to recover the original names of its obfuscated \
classes, methods and fields. Record every name you can work out with \
rename, with a short note on the evidence. Cover the whole app, including \
any libraries bundled in it. When you are done, reply with a short summary \
of the app and of what you named."""

WRAP_UP = """\
The budget for this session is nearly used up. Record the names you have \
worked out but not recorded yet, then end with your summary."""

PATH_ARGS = ("apk", "output")
BETAS = ["server-side-fallback-2026-07-01", "context-management-2025-06-27"]
PROMPT_KEYS = ("input_tokens", "cache_creation_input_tokens",
               "cache_read_input_tokens")


# --------------------------------------------------------------------------
# Tools


def tool_defs(tools):
    """MCP tools as Claude API tool definitions (sorted: a stable prefix
    for the prompt cache)."""
    out = []
    for t in sorted(tools, key=lambda t: t.name):
        schema = getattr(t, "input_schema", None) or t.inputSchema
        out.append({"name": t.name, "description": t.description or "",
                    "input_schema": schema})
    return out


def check_args(args, work):
    """None, or why the call is refused: every file a call names must be in
    the work directory, and the Redex config is the default one."""
    for key in PATH_ARGS:
        value = args.get(key)
        if value is None:
            continue
        if not isinstance(value, str):
            return f"{key} must be a path"
        path = os.path.realpath(os.path.join(work, value))
        if os.path.commonpath([path, work]) != work:
            return f"{key}: only files in {work} can be used in this session"
    if args.get("config"):
        return "config: only the default configuration is available"
    return None


async def call(session, work, block):
    """Run one tool_use block; returns (tool_result block, trace entry)."""
    args = block["input"] if isinstance(block["input"], dict) else {}
    refused = check_args(args, work)
    if refused:
        text, error = refused, True
    else:
        try:
            res = await session.call_tool(block["name"], args)
            text = "\n".join(c.text for c in res.content
                             if getattr(c, "type", "") == "text")
            error = bool(getattr(res, "is_error", getattr(res, "isError",
                                                          False)))
        except Exception as e:  # noqa: BLE001 (any failure goes to the agent)
            text, error = f"tool call failed: {e}", True
    shown = {k: (os.path.relpath(os.path.join(work, v), work)
                 if k in PATH_ARGS and isinstance(v, str) else v)
             for k, v in args.items()}
    result = {"type": "tool_result", "tool_use_id": block["id"],
              "content": text or "(no output)"}
    if error:
        result["is_error"] = True
    return result, {"tool": block["name"], "args": shown, "error": error,
                    "refused": bool(refused), "chars": len(text)}


# --------------------------------------------------------------------------
# Agent loop


def read_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def cost_of(usage, prices, long_above=0, long_factor=1.0):
    """USD for one request. Some models charge more for every token of a
    request whose prompt is longer than `long_above` tokens."""
    prompt = sum(usage.get(k, 0) for k in PROMPT_KEYS)
    factor = long_factor if long_above and prompt > long_above else 1.0
    return factor * sum(usage.get(k, 0) * prices[k] for k in prices) / 1e6


def total_cost(trace, args, prices):
    return sum(cost_of(t["usage"], prices, args.long_above, args.long_factor)
               for t in trace)


def cleared_note(entry):
    n = sum(e.get("cleared_tool_uses", 0) for e in entry["cleared"])
    return f"[{n} cleared] " if n else ""


def save(path, state):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False)
    os.replace(tmp, path)


async def run_agent(args, apk, state_path, prices):
    import anthropic
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    work = os.path.dirname(apk)
    env = {k: os.environ[k] for k in ("PATH", "HOME", "LANG", "LC_ALL")
           if k in os.environ}  # not the API key
    env["DEOPTFUSCATOR_ANDROID_JAR"] = args.android_jar
    if args.redex:
        env["REDEX"] = args.redex
    params = StdioServerParameters(command=args.server[0],
                                   args=args.server[1:], env=env, cwd=work)
    async with stdio_client(params) as (read, write), \
            ClientSession(read, write) as session:
        init = await session.initialize()
        tools = tool_defs((await session.list_tools()).tools)
        system = SYSTEM + (init.instructions or "")
        if args.dry_run:
            chars = len(system) + len(json.dumps(tools))
            print(json.dumps({"tools": [t["name"] for t in tools],
                              "system_and_tools_chars": chars,
                              "task": TASK.format(apk=apk)}, indent=1))
            print(system)
            return None

        key = os.environ.get(args.api_key_env)
        if not key:
            sys.exit(f"{args.api_key_env} is not set")
        client = anthropic.Anthropic(api_key=key, max_retries=6)

        if args.resume and os.path.exists(state_path):
            state = read_json(state_path)
        else:
            state = {"messages": [{"role": "user",
                                   "content": TASK.format(apk=apk)}],
                     "usage": {}, "trace": [], "warned": False,
                     "end": None, "started": time.time()}
        usage = collections.Counter(state["usage"])
        edits = [{"type": "clear_tool_uses_20250919",
                  "trigger": {"type": "input_tokens", "value": args.clear_at},
                  "keep": {"type": "tool_uses", "value": args.keep_tool_uses},
                  "clear_at_least": {"type": "input_tokens",
                                     "value": args.clear_at_least},
                  "exclude_tools": ["rename"]}]
        fallback_options = {"betas": BETAS[1:]} if args.no_fallbacks else \
            {"betas": BETAS, "fallbacks": "default"}
        while state["end"] is None:
            turn = len(state["trace"]) + 1
            if turn > args.max_turns:
                state["end"] = "max_turns"
                break
            try:
                resp = client.beta.messages.create(
                    model=args.model,
                    max_tokens=16000,
                    **fallback_options,
                    output_config={"effort": args.effort},
                    system=[{"type": "text", "text": system,
                             "cache_control": {"type": "ephemeral"}}],
                    tools=tools,
                    messages=state["messages"],
                    cache_control={"type": "ephemeral"},
                    context_management={"edits": edits},
                )
            except anthropic.APIStatusError as e:
                save(state_path, state)
                sys.exit(f"turn {turn}: HTTP {e.status_code}: {e.message} "
                         "(state saved; rerun with --resume)")
            except anthropic.APIConnectionError as e:
                save(state_path, state)
                sys.exit(f"turn {turn}: connection error: {e} "
                         "(state saved; rerun with --resume)")
            u = {k: getattr(resp.usage, k, 0) or 0 for k in prices}
            usage.update(u)
            content = [b.to_dict(mode="json") for b in resp.content]
            state["messages"].append({"role": "assistant",
                                      "content": content})
            cm = getattr(resp, "context_management", None)
            entry = {"turn": turn, "model": resp.model,
                     "stop_reason": resp.stop_reason, "usage": u,
                     "request_id": resp._request_id, "calls": [],
                     "cleared": [e.to_dict(mode="json")
                                 for e in (cm.applied_edits if cm else [])]}
            if resp.stop_reason == "refusal":
                entry["refusal"] = resp.stop_details and \
                    resp.stop_details.category
            uses = [b for b in content if b["type"] == "tool_use"]
            if resp.stop_reason == "tool_use" and uses:
                done = await asyncio.gather(*(call(session, work, b)
                                              for b in uses))
                results = [r for r, _ in done]
                entry["calls"] = [t for _, t in done]
                state["messages"].append({"role": "user",
                                          "content": results})
            elif resp.stop_reason == "max_tokens":
                results = [{"type": "tool_result", "tool_use_id": b["id"],
                            "is_error": True,
                            "content": "not run: the response hit the output "
                                       "limit; repeat the call"}
                           for b in uses]
                state["messages"].append({"role": "user", "content": [
                    *results, {"type": "text", "text":
                               "Your last response was cut off at the output "
                               "limit. Continue."}]})
            elif resp.stop_reason == "pause_turn":
                pass  # send the conversation again
            else:  # end_turn, refusal, stop_sequence
                state["end"] = resp.stop_reason
            state["trace"].append(entry)
            state["usage"] = dict(usage)
            cost = total_cost(state["trace"], args, prices)
            calls = ", ".join(c["tool"] + ("!" if c["error"] else "")
                              for c in entry["calls"])
            print(f"turn {turn:3d} {resp.stop_reason:9s} "
                  f"in {sum(u[k] for k in PROMPT_KEYS):7d} "
                  f"out {u['output_tokens']:5d} ${cost:6.2f} "
                  f"{cleared_note(entry)}{calls}",
                  flush=True)
            if state["end"] is None:
                if cost >= args.max_cost:
                    state["end"] = "max_cost"
                elif cost >= args.warn_cost and not state["warned"] \
                        and state["messages"][-1]["role"] == "user":
                    # appended after the tool results: the history stays
                    # append-only, so cache and thinking blocks stay valid
                    state["messages"].append({"role": "system",
                                              "content": WRAP_UP})
                    state["warned"] = True
                    entry["wrap_up"] = True
            save(state_path, state)
        state["finished"] = time.time()
        save(state_path, state)
        return state


# --------------------------------------------------------------------------
# Scoring


def load_names(path):
    if not os.path.exists(path):
        return {"classes": {}, "methods": {}, "fields": {}}
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def score(items, names):
    """items: [{kind, app, expected, ...}] -> (summary, scored items)."""
    table = {"class": names["classes"], "method": names["methods"],
             "field": names["fields"]}
    summary = {k: {"n": 0, "answered": 0, "exact": 0, "f1": 0.0}
               for k in ("class", "method", "field")}
    out = []
    for it in items:
        entry = table[it["kind"]].get(it["app"])
        pred = entry["name"] if entry else None
        s = summary[it["kind"]]
        s["n"] += 1
        if pred:
            s["answered"] += 1
            s["exact"] += pred.lower() == it["expected"].lower()
            s["f1"] += f1(pred, it["expected"])
        out.append({**it, "proposed": pred,
                    "note": entry.get("note") if entry else None})
    for s in summary.values():
        s["f1"] = round(s["f1"] / s["n"], 3) if s["n"] else None
    return summary, out


def test_sets(results_dir):
    with open(os.path.join(results_dir, "llmnames.json"),
              encoding="utf-8") as f:
        step4 = json.load(f)
    with open(os.path.join(results_dir, "appnames.json"),
              encoding="utf-8") as f:
        app = json.load(f)
    by_cond = collections.defaultdict(dict)
    for it in step4["items"]:
        by_cond[it["condition"]][(it["kind"], it["app"])] = it
    library = [{"kind": it["kind"], "app": it["app"],
                "expected": it["expected"], "family": it["family"],
                "step4_v2": it["proposed"],
                "step4_v2_context":
                    by_cond["v2+context"][(it["kind"], it["app"])]["proposed"]}
               for it in step4["items"] if it["condition"] == "v2"]
    app_items = [{"kind": it["kind"], "app": it["app"],
                  "expected": it["expected"], "source": it["source"],
                  "step4_v2_context": it["proposed"]}
                 for it in app["items"]]
    return library, app_items


def compare(items, field):
    """How the agent's exact matches relate to a step-4 condition's."""
    c = collections.Counter()
    for it in items:
        a = bool(it["proposed"]) and \
            it["proposed"].lower() == it["expected"].lower()
        b = bool(it[field]) and it[field].lower() == it["expected"].lower()
        c[{(True, True): "both", (True, False): "agent_only",
           (False, True): "step4_only", (False, False): "neither"}[a, b]] += 1
    return dict(c)


def coverage(apk, names, android_jar, base=None):
    """Named classes, methods and fields against those in the deobfuscated
    APK (or `base`) whose names were obfuscated (renaming kept the others).
    Names given to fields that are not in it, the counter fields
    deobfuscation removes, are counted apart."""
    from deopt.platform import Platform
    from deopt.program import Program

    out = os.path.splitext(apk)[0] + "_deobfuscated.apk"
    path = base or (out if os.path.exists(out) else apk)
    p = Program(path, Platform(android_jar))
    total = collections.Counter()
    named = collections.Counter()
    for k in p.classes.values():
        inner = k.name[1:-1].rsplit("$", 1)[-1]
        if k.name.startswith("Lo/") and not inner.isdigit():
            total["class"] += 1
            named["class"] += k.name in names["classes"]
        for m in k.methods.values():
            if m.name.isascii() or p.family(m)[1]:
                continue
            total["method"] += 1
            named["method"] += m.key in names["methods"]
        for fl in k.fields.values():
            if not fl.name.isascii():
                total["field"] += 1
                named["field"] += fl.key in names["fields"]
    present = {fl.key for k in p.classes.values() for fl in k.fields.values()}
    return {"file": os.path.basename(path),
            "named_fields_not_in_file": sum(1 for key in names["fields"]
                                            if key not in present),
            "rule": "renamed by the obfuscator: classes in package o "
                    "(anonymous classes excluded), methods and fields whose "
                    "names have non-ASCII characters (all of the "
                    "obfuscator's member names do; methods that override "
                    "platform methods excluded)",
            "total": dict(total), "named": dict(named)}


def clearings(trace):
    """Turns at which the server cleared more tool results than before.
    Every request sends the whole conversation, so the server applies the
    earlier clearings again on each later turn and reports them again."""
    out, before = [], 0
    for t in trace:
        n = sum(e.get("cleared_tool_uses", 0) for e in t["cleared"])
        if n > before:
            out.append({"turn": t["turn"], "cleared_tool_uses": n,
                        "cleared_input_tokens": sum(
                            e.get("cleared_input_tokens", 0)
                            for e in t["cleared"])})
        before = n
    return out


def report(args, apk, state, prices):
    names_path = os.path.splitext(apk)[0] + ".names.json"
    names = load_names(names_path)
    library, app_items = test_sets(os.path.join(HERE, "results"))
    lib_summary, lib_items = score(library, names)
    app_summary, app_scored = score(app_items, names)
    calls = collections.Counter()
    errors = collections.Counter()
    refused = 0
    for t in state["trace"]:
        for c in t["calls"]:
            calls[c["tool"]] += 1
            errors[c["tool"]] += c["error"]
            refused += c["refused"]
    final = [b["text"] for b in state["messages"][-1]["content"]
             if b.get("type") == "text"] \
        if state["messages"][-1]["role"] == "assistant" else []
    models = collections.Counter(t["model"] for t in state["trace"])
    result = {
        "condition": args.condition,
        "model": args.model, "effort": args.effort,
        "settings": {"max_tokens": 16000, "clear_at": args.clear_at,
                     "keep_tool_uses": args.keep_tool_uses,
                     "clear_at_least": args.clear_at_least,
                     "warn_cost": args.warn_cost, "max_cost": args.max_cost,
                     "max_turns": args.max_turns,
                     "betas": BETAS[1:] if args.no_fallbacks else BETAS,
                     "fallbacks": None if args.no_fallbacks else "default"},
        "prompts": {"system": SYSTEM + "<the server's instructions>",
                    "task": TASK.format(apk="WORK/app.apk"), "wrap_up": WRAP_UP},
        "end": state["end"], "turns": len(state["trace"]),
        "served_by": dict(models),
        "wall_seconds": round(state.get("finished", time.time())
                              - state["started"]),
        "usage": state["usage"],
        "prices_usd_per_mtok": prices,
        "long_prompt_pricing": {"above_tokens": args.long_above,
                                "factor": args.long_factor}
        if args.long_above else None,
        "cost_usd": round(total_cost(state["trace"], args, prices), 2),
        "tool_calls": dict(calls), "tool_errors": dict(errors),
        "refused_calls": refused,
        "context_clearings": clearings(state["trace"]),
        "wrap_up_sent": state["warned"],
        "names_recorded": {k: len(v) for k, v in names.items()},
        "coverage": coverage(apk, names, args.android_jar,
                             args.coverage_apk),
        "library": {"summary": lib_summary,
                    "against_step4_v2": compare(lib_items, "step4_v2"),
                    "against_step4_v2_context":
                        compare(lib_items, "step4_v2_context"),
                    "items": lib_items},
        "app": {"summary": app_summary,
                "against_step4_v2_context":
                    compare(app_scored, "step4_v2_context"),
                "items": app_scored},
        "final_message": "\n".join(final).replace(
            os.path.dirname(apk) + os.sep, "WORK/"),
    }
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(result, f, indent=1, ensure_ascii=False)
    base = os.path.splitext(args.out)[0]
    shutil.copyfile(names_path, base + ".names.json") \
        if os.path.exists(names_path) else None
    trace = [{k: v for k, v in t.items() if k != "request_id"}
             for t in state["trace"]]
    with open(base + ".trace.json", "w", encoding="utf-8") as f:
        json.dump(trace, f, indent=1, ensure_ascii=False)
    print(json.dumps({k: result[k] for k in (
        "end", "turns", "served_by", "cost_usd", "usage", "tool_calls",
        "tool_errors", "refused_calls", "context_clearings",
        "names_recorded", "coverage")}, indent=1))
    print(json.dumps({"library": lib_summary, "app": app_summary,
                      "library_vs_v2": result["library"]["against_step4_v2"],
                      "library_vs_v2_context":
                          result["library"]["against_step4_v2_context"],
                      "app_vs_v2_context":
                          result["app"]["against_step4_v2_context"]},
                     indent=1))


# --------------------------------------------------------------------------


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--apk", required=True, help="the obfuscated APK")
    ap.add_argument("--work", required=True,
                    help="work directory (the APK is copied there as "
                         "app.apk; names, outputs and state go there too)")
    ap.add_argument("--model", required=True)
    ap.add_argument("--effort", default="medium",
                    choices=("low", "medium", "high", "xhigh", "max"))
    ap.add_argument("--server", nargs="+",
                    default=["deoptfuscator", "mcp"],
                    help="command that starts the MCP server")
    ap.add_argument("--redex", default=os.environ.get("REDEX"),
                    help="redex-all for the server (default $REDEX)")
    ap.add_argument("--android-jar",
                    default="/usr/lib/android-sdk/platforms/android-23/"
                            "android.jar")
    ap.add_argument("--api-key-env", default="ANTHROPIC_API_KEY",
                    metavar="NAME",
                    help="environment variable holding the API key")
    ap.add_argument("--price-in", type=float, default=4.0,
                    help="USD per million uncached input tokens")
    ap.add_argument("--price-out", type=float, default=20.0)
    ap.add_argument("--price-cache-write", type=float, default=5.0)
    ap.add_argument("--price-cache-read", type=float, default=0.2)
    ap.add_argument("--long-above", type=int, default=0,
                    help="prompt length above which --long-factor applies "
                         "to every price of a request (0: never)")
    ap.add_argument("--long-factor", type=float, default=1.0)
    ap.add_argument("--no-fallbacks", action="store_true",
                    help="for models without server-side refusal fallbacks")
    ap.add_argument("--warn-cost", type=float, default=20.0)
    ap.add_argument("--max-cost", type=float, default=25.0)
    ap.add_argument("--max-turns", type=int, default=400)
    ap.add_argument("--clear-at", type=int, default=150_000,
                    help="clear old tool results past this many input "
                         "tokens")
    ap.add_argument("--keep-tool-uses", type=int, default=20)
    ap.add_argument("--clear-at-least", type=int, default=40_000)
    ap.add_argument("--condition", default="with redex-all",
                    help="label recorded with the results")
    ap.add_argument("--coverage-apk",
                    help="deobfuscated APK to count coverage against "
                         "(default: the run's own app_deobfuscated.apk)")
    ap.add_argument("--dry-run", action="store_true",
                    help="start the server and show the prompts only")
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--score-only", action="store_true",
                    help="score the saved state and names; no requests")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    work = os.path.realpath(args.work)
    os.makedirs(work, exist_ok=True)
    apk = os.path.join(work, "app.apk")
    state_path = os.path.join(work, "agent-state.json")
    if not (args.resume or args.score_only) and not args.dry_run:
        if os.path.exists(state_path):
            sys.exit(f"{state_path} exists: use --resume, --score-only or "
                     "another --work")
        shutil.copyfile(args.apk, apk)
    elif not os.path.exists(apk):
        shutil.copyfile(args.apk, apk)
    prices = {"input_tokens": args.price_in, "output_tokens": args.price_out,
              "cache_creation_input_tokens": args.price_cache_write,
              "cache_read_input_tokens": args.price_cache_read}
    if args.score_only:
        with open(state_path, encoding="utf-8") as f:
            state = json.load(f)
    else:
        state = asyncio.run(run_agent(args, apk, state_path, prices))
        if state is None:
            return
    report(args, apk, state, prices)


if __name__ == "__main__":
    main()
