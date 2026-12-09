#!/usr/bin/env python3
"""Measure `deoptfuscator suggest-names` on the 2buntu fixture.

The fixture bundles Universal Image Loader (Apache-2.0).
fixtures/2buntu/expected-names.json holds the original names of 178 of its
classes, methods and fields (36, 73 and 69), keyed by their descriptors in
Deoptfuscator's output; tests/fixtures/README.md says where they come from.
This script asks suggest-names for names in the class families that hold
them, as a run on the whole app asks for those families (same prompts),
and scores each expected name: exact match ignoring case, and sub-token F1
(camelCase split), as DeGuard and code2vec do. An identifier suggest-names
does not ask about counts as unanswered.

Nothing is executed; redex-all is needed for Deoptfuscator's output. Without
--dry-run, requests go to the Claude API and cost money: run --dry-run first
for the estimate. Credentials: the SDK's own (ANTHROPIC_API_KEY, or a
profile from `ant auth login`), or the key in the variable --api-key-env
names. The key is never printed or written.

    python3 tests/eval_suggest.py --model sonnet --dry-run
    python3 tests/eval_suggest.py --model sonnet --api-key-env MY_KEY \\
        --out sonnet.json
"""

import argparse
import collections
import json
import os
import re
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from deopt import suggest  # noqa: E402
from deopt.names import Names, names_path  # noqa: E402
from deopt.program import Klass  # noqa: E402
from deopt.tools import ToolError, Workspace  # noqa: E402

APK = os.path.join(ROOT, "tests", "fixtures", "2buntu", "obfuscated.apk")
EXPECTED = os.path.join(ROOT, "tests", "fixtures", "2buntu",
                        "expected-names.json")
KINDS = ("class", "method", "field")
CACHE_WRITE = 1.25  # x the input price (5-minute cache writes)


def subtokens(name):
    parts = re.findall(r"[A-Z]+(?=[A-Z][a-z]|\d|\b)|[A-Z]?[a-z]+|[A-Z]+|\d+",
                       name)
    return [p.lower() for p in parts]


def f1(pred, truth):
    p = collections.Counter(subtokens(pred))
    t = collections.Counter(subtokens(truth))
    common = sum((p & t).values())
    if not common:
        return 0.0
    precision, recall = common / sum(p.values()), common / sum(t.values())
    return 2 * precision * recall / (precision + recall)


def load_expected(path=EXPECTED):
    """{(kind, descriptor): name}"""
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    return {(kind, key): name for kind in KINDS
            for key, name in data[kind + "es" if kind == "class"
                                  else kind + "s"].items()}


def owner(kind, key):
    return key if kind == "class" else key.split("->", 1)[0]


def targets_for(p, n, expected):
    """Class descriptors whose suggestions cover every identifier that
    suggest-names would ask about in the families holding `expected`."""
    fams = suggest.families(p)
    wanted = {suggest.outer(owner(kind, key)) for kind, key in expected}
    out = []
    for fam in sorted(wanted):
        for k in fams.get(fam, []):
            if any(suggest.wanted(p, n, x)
                   for x in (k, *suggest._members(k))):
                out.append(k.name)
    return out


def score(result, mine, expected):
    """Summary per kind and overall, and one item per expected name."""
    by_key = {}
    for s in result["suggestions"]:
        x = mine.by_id[s["id"]]
        key = x.name if isinstance(x, Klass) else x.key
        by_key[(s["kind"], key)] = s
    rows = {k: {"n": 0, "asked": 0, "answered": 0, "exact": 0, "f1": 0.0}
            for k in (*KINDS, "all")}
    items = []
    for (kind, key), truth in sorted(expected.items()):
        s = by_key.get((kind, key))
        pred = s.get("name") if s else None
        hit = bool(pred) and pred.lower() == truth.lower()
        sub = f1(pred, truth) if pred else 0.0
        for row in (rows[kind], rows["all"]):
            row["n"] += 1
            row["asked"] += s is not None
            row["answered"] += bool(pred)
            row["exact"] += hit
            row["f1"] += sub
        items.append({"kind": kind, "key": key, "expected": truth,
                      "proposed": pred, "exact": hit, "f1": round(sub, 3),
                      "reason": s.get("reason") if s else None})
    for row in rows.values():
        row["exact_rate"] = round(row["exact"] / row["n"], 3) \
            if row["n"] else None
        row["f1"] = round(row["f1"] / row["n"], 3) if row["n"] else None
    return rows, items


def cost(usage, line, price=None):
    """USD at list prices, or None for an unknown line. Cache reads are
    not priced (their rate differs by model): TODO if any are reported."""
    pin, pout = price or suggest.PRICES.get(line, (None, None))
    if pin is None or usage.get("cache_read_input_tokens"):
        return None
    return round((usage.get("input_tokens", 0)
                  + CACHE_WRITE * usage.get("cache_creation_input_tokens", 0))
                 / 1e6 * pin + usage.get("output_tokens", 0) / 1e6 * pout, 4)


def make_client(env_name):
    try:
        import anthropic
    except ImportError:
        sys.exit(suggest.NO_CLIENT)
    key = os.environ.get(env_name)
    if not key:
        sys.exit(f"{env_name} is not set")
    return anthropic.Anthropic(api_key=key)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--model", required=True,
                    help="sonnet, opus or a model id (claude-...)")
    ap.add_argument("--effort", default="medium", choices=suggest.EFFORTS)
    ap.add_argument("--dry-run", action="store_true",
                    help="write the prompts and estimate the cost only")
    ap.add_argument("--yes", action="store_true",
                    help="send without asking, whatever the estimate")
    ap.add_argument("--api-key-env", metavar="NAME",
                    help="read the API key from this environment variable")
    ap.add_argument("--cache-dir", help="Deoptfuscator's output and the "
                    "answers (default: suggest-names' own cache)")
    ap.add_argument("--prompts-dir", help="with --dry-run: where to write "
                    "the prompts")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--price", nargs=2, type=float, metavar=("IN", "OUT"),
                    help="USD per million input and output tokens")
    ap.add_argument("--out", help="write the result (JSON) here")
    args = ap.parse_args(argv)

    expected = load_expected()
    tmp = tempfile.mkdtemp(prefix="deopt-eval-")
    try:
        # A copy: no names file of the fixture's is read or written.
        apk = os.path.join(tmp, "obfuscated.apk")
        shutil.copyfile(APK, apk)
        assert not os.path.exists(names_path(apk))
        ws = Workspace()
        code, _counts, _ = suggest.ensure_deobfuscated(ws, apk,
                                                       args.cache_dir)
        p = ws.open(code)[0]
        missing = sorted(key for kind, key in expected
                         if (kind == "class" and key not in p.classes)
                         or (kind != "class" and not _member(p, kind, key)))
        if missing:
            sys.exit(f"{len(missing)} expected identifiers are not in "
                     f"Deoptfuscator's output, e.g. {missing[0]}")
        targets = targets_for(p, Names(names_path(apk)), expected)

        def confirm(text):
            sys.stderr.write(text + " [y/N] ")
            sys.stderr.flush()
            return sys.stdin.readline().strip().lower() in ("y", "yes")

        client = (make_client(args.api_key_env)
                  if args.api_key_env and not args.dry_run else None)
        result = suggest.suggest_names(
            ws, apk, targets, model=args.model, effort=args.effort,
            dry_run=args.dry_run, yes=args.yes,
            confirm=confirm if sys.stdin.isatty() else None,
            write=False, cache_dir=args.cache_dir,
            prompts_dir=args.prompts_dir, workers=args.workers,
            price=tuple(args.price) if args.price else None, client=client,
            log=lambda line: print(line, file=sys.stderr, flush=True))
        if args.dry_run:
            print(json.dumps({"targets": len(targets),
                              "expected": len(expected),
                              "requests": result["requests"],
                              "estimate": result["estimate"],
                              "prompts": result["prompts"]}, indent=1))
            return 0
        mine = ws.open(apk)[0]
        summary, items = score(result, mine, expected)
        usage = result.get("usage", {})
        out = {
            "model": result["model"], "effort": args.effort,
            "requests": result["requests"], "cached": result.get("cached"),
            "usage": usage,
            "cost_usd": cost(usage, suggest.model_line(args.model),
                             args.price),
            "answered_by": result.get("answered_by"),
            "problems": result["problems"], "summary": summary,
            "items": items,
        }
        if args.out:
            with open(args.out, "w", encoding="utf-8") as f:
                json.dump(out, f, indent=1, ensure_ascii=False)
        print(json.dumps({k: out[k] for k in (
            "model", "effort", "requests", "cached", "usage", "cost_usd",
            "answered_by", "problems", "summary")}, indent=1))
        return 0
    except ToolError as e:
        sys.exit(f"error: {e}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _member(p, kind, key):
    cls, _, rest = key.partition("->")
    k = p.classes.get(cls)
    if k is None:
        return None
    if kind == "method":
        name, paren, desc = rest.partition("(")
        return k.methods.get((name, paren + desc))
    name, _, desc = rest.partition(":")
    return k.fields.get((name, desc))


if __name__ == "__main__":
    sys.exit(main())
