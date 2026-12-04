#!/usr/bin/env python3
"""Step 4 of symbol recovery: ask an LLM for the original names of
obfuscated classes, methods and fields, and measure it on the library code
step 3 already named.

Test set: the UIL classes, methods and fields that libnames.py mapped in v2
(results/libnames_v2.pairs.json); their reference names are the expected
answers. Method signatures are the same in the obfuscated app and in v2, so
the same identifiers are asked about in three conditions:

    obfuscated   the code as the obfuscated app has it
    v2           the same code after Deoptfuscator v2
    v2+context   v2 code in which the other mapped UIL classes, methods and
                 fields carry their recovered names; the class family under
                 test keeps its obfuscated names (leave one family out)

A class family is an app class and the classes nested in it (`o.ˎ`,
`o.ˎ$ˊ`, ...). Each request shows one family's declarations and code and
asks for a name for every listed identifier; the answer is JSON
(structured outputs). Scoring, per identifier: exact match (ignoring case)
and sub-token F1 (camelCase split), as in DeGuard and code2vec. Not scored:
constructors, names that renaming kept (overrides), synthetic names
(`access$...`, `this$0`) and anonymous classes.

With --name-rest, the families with no mapped class are also named, with
the full context (no scoring: there are no expected names for them).

The model sees bytecode only; nothing is executed. Requests go to the Claude
API (the key in ANTHROPIC_API_KEY, or in the variable --api-key-env names)
with server-side refusal fallbacks enabled. Answers
are cached in --cache-dir, so an interrupted run resumes. --dry-run writes
the prompts and estimates the cost without calling the API.

    python3 llmnames.py --apk obfuscated=../../tests/fixtures/2buntu/obfuscated.apk \\
        --apk v2=V2.apk --pairs results/libnames_v2.pairs.json --model MODEL \\
        --cache-dir llm-cache --out results/llmnames.json [--dry-run]
"""

import argparse
import collections
import concurrent.futures
import hashlib
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import apkinfo  # noqa: E402

EST_OUTPUT_TOKENS = 3000  # per request, thinking included (a guess)

SYSTEM = """\
You recover identifiers in an Android app. The code is Dalvik bytecode in \
smali-like syntax. An obfuscator renamed the app's classes, methods and \
fields to meaningless short names. Android and Java platform classes and \
members kept their names, and so did methods that override platform \
methods. Some app classes and members may already carry recovered original \
names.

For every identifier listed with an id (c1, m1, f1, ...), give the most \
likely original name as written in the Java source: for a class its simple \
name (for a nested class, only the part after the last '$'), for a method \
or field its name. Base each name on what the code does and on how it is \
used. Give exactly one entry per id."""

SCHEMA = {
    "type": "object",
    "properties": {
        "names": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"id": {"type": "string"},
                               "name": {"type": "string"}},
                "required": ["id", "name"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["names"],
    "additionalProperties": False,
}

CONDITIONS = ("obfuscated", "v2", "v2+context")
PROGUARD_SUFFIX = re.compile(r"\$[0-9a-f]{8}$")
MEMBER_REF = re.compile(r"(L[^;\s]+;)->([^\s(]+)(\([^)]*\)\S+| \S+)")
TYPE_REF = re.compile(r"L[^;\s]+;")
BRANCH = re.compile(r"([-+][0-9a-f]+)h$")  # androguard: "{:+04x}h"


# --------------------------------------------------------------------------
# Test set


def simple_name(descriptor):
    return descriptor[1:-1].rsplit("/", 1)[-1].rsplit("$", 1)[-1]


def outer(descriptor):
    return descriptor.split("$", 1)[0].rstrip(";") + ";"


def expected_method(ref_key, app_key):
    """Original method name to expect, or None if it is not scored."""
    name = ref_key.split("->", 1)[1].split("(", 1)[0]
    app = app_key.split("->", 1)[1].split("(", 1)[0]
    name = PROGUARD_SUFFIX.sub("", name)  # added by the reference's ProGuard
    if name.startswith(("<", "access$")) or name == app:
        return None
    return name


def expected_field(ref_key, app_key):
    name = ref_key.split("->", 1)[1].split(":", 1)[0]
    app = app_key.split("->", 1)[1].split(":", 1)[0]
    return None if "$" in name or name == app else name


class Names:
    """Recovered names from step 3: app identifier -> original name."""

    def __init__(self, pairs):
        # A merged class's name fits only some of its members: it is neither
        # scored nor substituted (its mapped methods and fields still are).
        self.cls = {v["app"]: r for r, v in pairs["classes"].items()
                    if not v["merged"]}
        self.mapped = {v["app"] for v in pairs["classes"].values()}
        self.meth = {v["app"]: r for r, v in pairs["methods"].items()}
        self.fld = {v["app"]: r for r, v in pairs["fields"].items()}

    def expected(self, kind, app_key):
        if kind == "class":
            r = self.cls.get(app_key)
            return None if r is None or simple_name(r).isdigit() \
                else simple_name(r)
        if kind == "method":
            r = self.meth.get(app_key)
            return r and expected_method(r, app_key)
        r = self.fld.get(app_key)
        return r and expected_field(r, app_key)


def families(program):
    """Outermost app class -> its classes (outer first)."""
    out = collections.defaultdict(list)
    for c in sorted(program.classes, key=lambda c: (c.count("$"), c)):
        out[outer(c)].append(c)
    return dict(out)


# --------------------------------------------------------------------------
# Rendering


class Renamer:
    """Substitutes recovered names into bytecode text, except for the
    classes in `hidden` and their members."""

    def __init__(self, program, names, hidden):
        self.p, self.n, self.hidden = program, names, set(hidden)

    def type(self, t):
        r = self.n.cls.get(t) if self.n else None
        return r if r and t not in self.hidden else t

    def types(self, text):
        return TYPE_REF.sub(lambda m: self.type(m.group(0)), text)

    def member(self, m):
        owner, name, rest = m.groups()
        if self.n is not None:
            if rest.startswith("("):
                desc = apkinfo.norm(rest)
                _, decl = self.p.resolve_method(owner, name, desc)
                new = self.n.meth.get(f"{decl}->{name}{desc}")
                if new and decl not in self.hidden:
                    name = PROGUARD_SUFFIX.sub(
                        "", new.split("->", 1)[1].split("(", 1)[0])
            else:
                desc = rest.strip()
                _, decl = self.p.resolve_field(owner, name, desc)
                new = self.n.fld.get(f"{decl}->{name}:{desc}")
                if new and decl not in self.hidden:
                    name = new.split("->", 1)[1].split(":", 1)[0]
        return f"{self.type(owner)}->{name}{self.types(rest)}"

    def code(self, text):
        return self.types(MEMBER_REF.sub(self.member, text))


def render_method(method, rn):
    lines, offset = [], 0
    for ins in method.encoded.get_instructions():
        op = ins.get_name()
        # one instruction per line: escape line breaks in string constants
        out = ins.get_output().replace("\r", "\\r").replace("\n", "\\n")
        if op.startswith(("if-", "goto")):
            b = BRANCH.search(out)
            if b:  # relative branch offset -> absolute label
                target = offset + int(b.group(1), 16)
                out = out[:b.start()] + f":{target:04x}"
        lines.append(f"      {offset:04x}: {op} {rn.code(out)}".rstrip())
        offset += ins.get_length() // 2
    return lines


def render_family(program, classes, rn, components):
    """Text of a family's declarations and code, and id -> (kind, key)."""
    ids, lines, count = {}, [], collections.Counter()

    def new_id(kind, key):
        count[kind] += 1
        i = f"{kind[0]}{count[kind]}"
        ids[i] = (kind, key)
        return i

    for cname in classes:
        c = program.classes[cname]
        cid = new_id("class", cname)
        head = f"class {cid} {rn.type(cname)}"
        if c.super:
            head += f" extends {rn.type(c.super)}"
        if c.interfaces:
            head += " implements " + ", ".join(map(rn.type, c.interfaces))
        lines.append(head)
        if cname in components:
            lines.append(f"  // manifest component: {components[cname]}")
        for name, desc in sorted(c.fields.items()):
            fid = new_id("field", f"{cname}->{name}:{desc}")
            lines.append(f"  field {fid} {name}: {rn.types(desc)}")
        for m in sorted(c.methods.values(), key=lambda m: (m.name, m.desc)):
            mid = new_id("method", m.key)
            flags = " static" if m.static else ""
            over = program.overridden_platform_method(m)
            if over:
                flags += f"  // overrides {over}"
            lines.append(f"  method {mid} {m.name}{rn.types(m.desc)}{flags}")
            if m.encoded.get_code() is not None:
                lines += render_method(m, rn)
        lines.append("")
    return "\n".join(lines), ids


# --------------------------------------------------------------------------
# Requests


def build_requests(programs, names, name_rest):
    """[(condition, family, text, ids)]"""
    v2 = programs["v2"]
    comps = {k: p.components() for k, p in programs.items()}
    out = []
    for fam, classes in sorted(families(v2).items()):
        if any(c in names.mapped for c in classes):
            for cond in CONDITIONS:
                variant = "obfuscated" if cond == "obfuscated" else "v2"
                prog = programs[variant]
                ctx = names if cond == "v2+context" else None
                present = [c for c in classes if c in prog.classes]
                text, ids = render_family(prog, present,
                                          Renamer(prog, ctx, classes),
                                          comps[variant])
                out.append((cond, fam, text, ids))
        elif name_rest:
            text, ids = render_family(v2, classes, Renamer(v2, names, classes),
                                      comps["v2"])
            out.append(("rest", fam, text, ids))
    return out


def cache_path(cache_dir, model, effort, cond, text):
    h = hashlib.sha256(f"{model}\n{effort}\n{SYSTEM}\n{text}".encode())
    return os.path.join(cache_dir, f"{cond}-{h.hexdigest()[:16]}.json")


def ask(client, args, cond, text):
    """One request; returns a JSON-serializable record."""
    import anthropic

    try:
        resp = client.beta.messages.create(
            model=args.model,
            max_tokens=16000,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            output_config={"effort": args.effort,
                           "format": {"type": "json_schema",
                                      "schema": SCHEMA}},
            system=SYSTEM,
            messages=[{"role": "user", "content": text}],
        )
    except anthropic.BadRequestError as e:
        return {"error": f"bad request: {e.message}"}
    except anthropic.APIStatusError as e:
        return {"error": f"HTTP {e.status_code}: {e.message}", "retry": True}
    except anthropic.APIConnectionError as e:
        return {"error": f"connection: {e}", "retry": True}
    rec = {"model": resp.model, "stop_reason": resp.stop_reason,
           "usage": {"input_tokens": resp.usage.input_tokens,
                     "output_tokens": resp.usage.output_tokens},
           "request_id": resp._request_id}
    if resp.stop_reason == "refusal":
        rec["refusal"] = resp.stop_details and resp.stop_details.category
        return rec
    text_out = next((b.text for b in resp.content if b.type == "text"), None)
    if resp.stop_reason == "max_tokens" or text_out is None:
        rec["error"] = "no complete answer"
        return rec
    rec["names"] = {e["id"]: e["name"]
                    for e in json.loads(text_out)["names"]}
    return rec


# --------------------------------------------------------------------------
# Scoring


def subtokens(name):
    parts = re.findall(r"[A-Z]+(?=[A-Z][a-z]|\d|\b)|[A-Z]?[a-z]+|[A-Z]+|\d+",
                       name)
    return [p.lower() for p in parts]


def f1(pred, truth):
    p, t = collections.Counter(subtokens(pred)), \
        collections.Counter(subtokens(truth))
    common = sum((p & t).values())
    if not common:
        return 0.0
    precision, recall = common / sum(p.values()), common / sum(t.values())
    return 2 * precision * recall / (precision + recall)


def score(requests, records, names):
    summary = {c: {k: {"n": 0, "answered": 0, "exact": 0, "f1": 0.0}
                   for k in ("class", "method", "field")}
               for c in CONDITIONS}
    items = []
    for (cond, fam, _text, ids), rec in zip(requests, records):
        if cond == "rest":
            continue
        answers = rec.get("names") or {}
        for i, (kind, key) in ids.items():
            truth = names.expected(kind, key)
            if truth is None:
                continue
            s = summary[cond][kind]
            s["n"] += 1
            pred = answers.get(i)
            if pred:
                s["answered"] += 1
                s["exact"] += pred.lower() == truth.lower()
                s["f1"] += f1(pred, truth)
            items.append({"condition": cond, "family": fam, "kind": kind,
                          "app": key, "expected": truth, "proposed": pred})
    for kinds in summary.values():
        for s in kinds.values():
            s["f1"] = round(s["f1"] / s["n"], 3) if s["n"] else None
    return summary, items


# --------------------------------------------------------------------------


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--apk", action="append", required=True,
                    metavar="NAME=APK", help="obfuscated=... and v2=...")
    ap.add_argument("--pairs", required=True,
                    help="libnames.py output for v2 (*.pairs.json)")
    ap.add_argument("--model", required=True,
                    help="Claude API model ID (recorded with the results)")
    ap.add_argument("--price-in", type=float, default=4.0,
                    help="USD per million input tokens for --model "
                         "(--dry-run estimate)")
    ap.add_argument("--price-out", type=float, default=20.0,
                    help="USD per million output tokens for --model")
    ap.add_argument("--effort", default="medium",
                    choices=("low", "medium", "high", "xhigh", "max"))
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--name-rest", action="store_true",
                    help="also name the families with no mapped class")
    ap.add_argument("--cache-dir", required=True)
    ap.add_argument("--dry-run", action="store_true",
                    help="write the prompts and estimate the cost only")
    ap.add_argument("--android-jar", default=apkinfo.ANDROID_JAR)
    ap.add_argument("--api-key-env", metavar="NAME",
                    help="read the API key from this environment variable "
                         "(default: the SDK's own lookup, ANTHROPIC_API_KEY "
                         "first)")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    platform = apkinfo.Platform(args.android_jar)
    programs = {}
    for spec in args.apk:
        name, path = spec.split("=", 1)
        programs[name] = apkinfo.Program(path, platform)
    with open(args.pairs) as f:
        names = Names(json.load(f))
    requests = build_requests(programs, names, args.name_rest)
    os.makedirs(args.cache_dir, exist_ok=True)

    if args.dry_run:
        prompt_dir = os.path.join(args.cache_dir, "prompts")
        os.makedirs(prompt_dir, exist_ok=True)
        chars = collections.Counter()
        for cond, fam, text, _ids in requests:
            chars[cond] += len(SYSTEM) + len(text)
            safe = hashlib.sha256(fam.encode()).hexdigest()[:8]
            with open(os.path.join(prompt_dir, f"{cond}-{safe}.txt"), "w",
                      encoding="utf-8") as f:
                f.write(f"# family {fam}\n{text}")
        # ~3 characters per token for this text (a rough guess)
        tokens_in = sum(chars.values()) / 3
        cost = tokens_in / 1e6 * args.price_in + \
            len(requests) * EST_OUTPUT_TOKENS / 1e6 * args.price_out
        scored = collections.defaultdict(collections.Counter)
        for cond, _fam, _text, ids in requests:
            for kind, key in ids.values():
                if cond != "rest" and names.expected(kind, key):
                    scored[cond][kind] += 1
        print(json.dumps({
            "requests": collections.Counter(c for c, *_ in requests),
            "scored_identifiers": scored,
            "characters": chars,
            "estimated_input_tokens": int(tokens_in),
            "estimated_cost_usd": round(cost, 2),
            "prompts": prompt_dir}, indent=1))
        return

    import anthropic

    if args.api_key_env:
        key = os.environ.get(args.api_key_env)
        if not key:
            sys.exit(f"{args.api_key_env} is not set")
        client = anthropic.Anthropic(api_key=key)
    else:
        client = anthropic.Anthropic()
    records = [None] * len(requests)
    todo = []
    for i, (cond, _fam, text, _ids) in enumerate(requests):
        path = cache_path(args.cache_dir, args.model, args.effort, cond, text)
        if os.path.exists(path):
            with open(path) as f:
                records[i] = json.load(f)
        else:
            todo.append((i, path))
    print(f"{len(requests)} requests, {len(todo)} to send", flush=True)
    with concurrent.futures.ThreadPoolExecutor(args.workers) as pool:
        futures = {pool.submit(ask, client, args, requests[i][0],
                               requests[i][2]): (i, path)
                   for i, path in todo}
        for fut in concurrent.futures.as_completed(futures):
            i, path = futures[fut]
            rec = fut.result()
            records[i] = rec
            if not rec.get("retry"):
                with open(path, "w") as f:
                    json.dump(rec, f, ensure_ascii=False)
            status = rec.get("error") or rec.get("refusal") and "refusal" \
                or "ok"
            print(f"{requests[i][0]:11s} {requests[i][1]} {status}",
                  flush=True)

    summary, items = score(requests, records, names)
    usage = collections.Counter()
    problems = collections.Counter()
    for (cond, *_), rec in zip(requests, records):
        usage.update(rec.get("usage", {}))
        if "names" not in rec:
            problems[f"{cond}: {rec.get('error') or 'refusal'}"] += 1
    proposals = {}
    for (cond, fam, _text, ids), rec in zip(requests, records):
        if cond == "rest":
            for i, (kind, key) in ids.items():
                proposals[key] = (rec.get("names") or {}).get(i)
    result = {"model": args.model, "effort": args.effort,
              "summary": summary, "usage": dict(usage),
              "problems": dict(problems), "items": items}
    if args.name_rest:
        result["proposals_unmapped"] = proposals
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(result, f, indent=1, ensure_ascii=False)
    print(json.dumps({"summary": summary, "usage": dict(usage),
                      "problems": dict(problems)}, indent=1))


if __name__ == "__main__":
    main()
