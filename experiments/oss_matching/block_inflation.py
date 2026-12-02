#!/usr/bin/env python3
"""How much counter-based control-flow obfuscation inflates CFGs, and what
that does to the thesis' node-count ratio filter (theta).

Compares every method of the obfuscated 2buntu app with the same method in the
v2 output (v2 keeps names) and reports the number of basic blocks and how many
methods would still pass theta >= 0.6 .. 1.0.

    python3 experiments/oss_matching/block_inflation.py OBFUSCATED.apk V2.apk
"""

import json
import statistics
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import cfgmatch  # noqa: E402
from run_uil import read_dex  # noqa: E402


def main(obf_path, v2_path):
    obf = {m.name: m for m in cfgmatch.load_methods(read_dex(obf_path))}
    v2 = {m.name: m for m in cfgmatch.load_methods(read_dex(v2_path))}
    common = [n for n in obf if n in v2 and max(obf[n].blocks, v2[n].blocks) >= 5]
    ratios = [cfgmatch.theta(obf[n], v2[n]) for n in common]
    print(json.dumps({
        "methods (>= 5 blocks on either side)": len(common),
        "block count changed": sum(obf[n].blocks != v2[n].blocks for n in common),
        "blocks obfuscated": sum(obf[n].blocks for n in common),
        "blocks v2": sum(v2[n].blocks for n in common),
        "median theta": round(statistics.median(ratios), 3),
        **{f"theta >= {t}": f"{sum(r >= t for r in ratios)}/{len(ratios)}"
           for t in (0.6, 0.7, 0.8, 0.9, 1.0)},
    }, indent=2))


if __name__ == "__main__":
    main(*sys.argv[1:3])
