#!/usr/bin/env python3
"""Similarity of every string-anchored method pair under each matcher.

For each anchored pair (see run_uil.anchors) of an eligible reference method
and its target method, prints the block and edge counts of both CFGs and the
similarity under four settings, all at theta = 0.6:

    vf2   thesis method (induced subgraph isomorphism, two-sided theta)
    vf2x  + subgraph monomorphism + one-sided theta
    mcs   maximum-weight common subgraph, two-sided theta
    mcs1  + one-sided theta

    python3 anchored_pairs.py REF.dex|zip TARGET.apk [OUT.json]

REF is the prepared reference (e.g. the uil-norm.zip that run_uil.py builds
with --symmetric --ref-proguard; keep its work directory with TMPDIR).
"""

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import cfgmatch  # noqa: E402
from run_uil import anchors, read_dex  # noqa: E402

SETTINGS = {
    "vf2": cfgmatch.Config(theta=0.6),
    "vf2x": cfgmatch.Config(theta=0.6, induced=False, one_sided_theta=True),
    "mcs": cfgmatch.Config(theta=0.6, mcs=True),
    "mcs1": cfgmatch.Config(theta=0.6, mcs=True, one_sided_theta=True),
}


def main():
    refs = cfgmatch.load_methods(read_dex(sys.argv[1]))
    targets = cfgmatch.load_methods(read_dex(sys.argv[2]))
    rows = []
    for ri, ti in sorted(anchors(refs, targets).items()):
        r, t = refs[ri], targets[ti]
        if not cfgmatch.eligible(r, SETTINGS["vf2"]):
            continue
        row = {"reference": r.name,
               "ref_blocks": r.blocks,
               "ref_edges": r.graph.number_of_edges(),
               "target_blocks": t.blocks,
               "target_edges": t.graph.number_of_edges()}
        for name, cfg in SETTINGS.items():
            row[name] = round(cfgmatch.method_similarity(r, t, cfg), 3)
        rows.append(row)
        print(f"{r.blocks:3d}/{row['ref_edges']:3d} -> "
              f"{t.blocks:3d}/{row['target_edges']:3d}  " +
              "  ".join(f"{k} {row[k]:.3f}" for k in SETTINGS) +
              f"  {r.name}")
    n = len(rows)
    for k in SETTINGS:
        print(f"{k}: mean {sum(x[k] for x in rows) / n:.3f}, "
              f">= 0.8: {sum(x[k] >= 0.8 for x in rows)}/{n}")
    if len(sys.argv) > 3:
        with open(sys.argv[3], "w") as f:
            json.dump(rows, f, indent=1)


if __name__ == "__main__":
    main()
