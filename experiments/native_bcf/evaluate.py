#!/usr/bin/env python3
"""Score a deobfuscate-so run against the ground truth of groundtruth.py.

Runs the taint analysis on the obfuscated input and on the patched output
(same addresses), and splits the input's reachable conditional branches by
what the tool did:

- obfuscator-made (tainted): patched (by which prover), unreachable once
  the patches are applied, or still reachable (missed);
- the program's own (clean): patched (sound, as every patch, but not the
  obfuscator's: constant comparisons the compiler left), unreachable, or
  still reachable.

The conditional selects are split the same way, by the level of the flags
where each stands. A patched select is not one any more, so "still
reachable" means still a select in the output.

Usage: evaluate.py IN.so OUT.so REPORT.json [--globals REGEX] [--json OUT]
                   [--constants]
"""

import argparse
import collections
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from groundtruth import CLEAN, GLOBAL, TAINTED, UNKNOWN, Taint

NAMES = {CLEAN: "clean", UNKNOWN: "unknown", TAINTED: "tainted",
         None: "not run"}


def _split(before, after, patched):
    """Rows (level, outcome, prover) -> count, and the tainted ones left."""
    rows = collections.Counter()
    missed = []
    for a, level in before.items():
        kind = NAMES[level]
        if a in patched:
            rows[(kind, "patched", patched[a])] += 1
        elif a in after:
            rows[(kind, "still reachable", "")] += 1
            if level == TAINTED:
                missed.append(f"{a:#x}")
        else:
            rows[(kind, "unreachable after", "")] += 1
    return rows, missed


def _rows(rows):
    return [{"kind": k, "outcome": o, "by": b, "n": n}
            for (k, o, b), n in sorted(rows.items())]


def evaluate(inp, out, report, pattern=GLOBAL, constants=False):
    t_in = Taint(inp, pattern, constants)
    t_out = Taint(out, pattern, constants)
    before, after = t_in.branches(), t_out.branches()
    patched = {int(p["addr"], 16): p["by"] for p in report["patched"]}
    rows, missed = _split(before, after, patched)
    tainted = sum(n for (k, _, _), n in rows.items() if k == "tainted")
    left = rows[("tainted", "still reachable", "")]
    sel_before, sel_after = t_in.selects(), t_out.selects()
    sel_rows, sel_missed = _split(sel_before, sel_after, patched)
    return {
        "branches": len(before),
        "tainted": tainted,
        "tainted_left": left,
        "recall": round(1 - left / tainted, 4) if tainted else None,
        "rows": _rows(rows),
        "missed": missed,
        "new_branches_in_output": len(set(after) - set(before)),
        "selects": len(sel_before),
        "select_rows": _rows(sel_rows),
        "selects_tainted_left": sel_missed,
        "new_selects_in_output": len(set(sel_after) - set(sel_before)),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("inp")
    ap.add_argument("out")
    ap.add_argument("report")
    ap.add_argument("--globals", default=GLOBAL.pattern)
    ap.add_argument("--json")
    ap.add_argument("--constants", action="store_true",
                    help="as groundtruth.py's")
    a = ap.parse_args()
    with open(a.report) as f:
        report = json.load(f)
    r = evaluate(a.inp, a.out, report, re.compile(a.globals), a.constants)
    for row in r["rows"]:
        print(f"{row['n']:6} {row['kind']:8} {row['outcome']:18} {row['by']}")
    print(f"obfuscator-made branches: {r['tainted']}, still reachable: "
          f"{r['tainted_left']} (recall {r['recall']})")
    print(f"conditional selects: {r['selects']}")
    for row in r["select_rows"]:
        print(f"{row['n']:6} {row['kind']:8} {row['outcome']:18} {row['by']}")
    if a.json:
        with open(a.json, "w") as f:
            json.dump(r, f, indent=1)


if __name__ == "__main__":
    main()
