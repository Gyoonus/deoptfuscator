#!/usr/bin/env python3
"""Draw the control-flow graph of one function before and after
deobfuscate-so, side by side (graphviz's dot; writes OUT_PREFIX.dot,
.svg and .png). Static: nothing is executed.

Usage: cfgdraw.py ORIG PATCHED REPORT.json FUNC_ADDR OUT_PREFIX [TITLE]

The pictures in pictures/ are of tests/fixtures/native/cases/flat.c's
function in libflat.O0.so (README, "One small function").

Each graph holds the blocks reachable from the function's entry in that
file (what a decompiler shows): a call falls through to the next
instruction and is drawn inside its block; a return or a call to a
function that does not return ends a path. Blocks of the original that
the patched file no longer reaches are drawn grey (the dispatcher);
jumps that deobfuscate-so threaded are drawn green in the patched graph.
"""

import html
import json
import subprocess
import sys

import angr

NORETURN = {"exit", "abort", "__stack_chk_fail", "_exit", "__assert_fail"}
MAXLINES = 5


def load(path):
    """As deobfuscate-so loads it: a shared library or PIE at 0."""
    proj = angr.Project(path, auto_load_libs=False)
    if proj.loader.main_object.pic:
        proj = angr.Project(path, auto_load_libs=False,
                            main_opts={"base_addr": 0})
    return proj


def plt_names(proj):
    obj = proj.loader.main_object
    return {a: n for n, a in getattr(obj, "plt", {}).items()}


def graph(proj, entry):
    """{addr: (insns, succs, kind)} of the blocks reachable from entry,
    with calls folded into their block."""
    plt = plt_names(proj)
    nodes, todo = {}, [entry]
    while todo:
        a = todo.pop()
        if a in nodes:
            continue
        insns, succs, kind, cur = [], [], "fall", a
        while True:
            b = proj.factory.block(cur)
            if not b.size:
                kind = "bad"
                break
            insns += [(i.address, i.mnemonic, i.op_str)
                      for i in b.capstone.insns]
            irsb = b.vex
            jk = irsb.jumpkind
            nxt = irsb.next
            target = nxt.con.value if hasattr(nxt, "con") else None
            if jk == "Ijk_Call":
                name = plt.get(target)
                if name in NORETURN:
                    kind = "noreturn"
                    break
                cur = cur + b.size  # the call returns here: same block
                continue
            exits = [s.dst.value for s in irsb.statements
                     if type(s).__name__ == "Exit"
                     and s.jumpkind == "Ijk_Boring"]
            if jk == "Ijk_Ret":
                kind = "ret"
                succs = exits
            elif jk == "Ijk_Boring" and target is not None:
                succs = exits + [target]
                kind = "branch" if exits else "jump"
            else:
                kind = "indirect"
                succs = exits
            break
        nodes[a] = (insns, succs, kind)
        todo.extend(succs)
    # A block that another one jumps into the middle of starts there too:
    # split it so that each edge goes to the start of a node.
    starts = set(nodes) | {s for _, ss, _ in nodes.values() for s in ss}
    out = {}
    for a, (insns, succs, kind) in nodes.items():
        cut = [i for i, x in enumerate(insns) if i and x[0] in starts]
        if not cut:
            out[a] = (insns, succs, kind)
            continue
        pieces = [0] + cut + [len(insns)]
        for k in range(len(pieces) - 1):
            part = insns[pieces[k]:pieces[k + 1]]
            if k + 2 < len(pieces):
                out.setdefault(part[0][0], (part, [insns[pieces[k + 1]][0]],
                                            "fall"))
            else:
                out.setdefault(part[0][0], (part, succs, kind))
    return out


def label(insns, plt):
    lines = []
    for addr, mn, ops in insns:
        if mn in ("call", "bl"):
            try:
                t = int(ops.split()[-1].lstrip("#"), 16)
                ops = plt.get(t, ops)
            except ValueError:
                pass
        lines.append(f"{mn} {ops}".strip())
    if len(lines) > MAXLINES:
        lines = lines[:2] + [f"... ({len(lines) - 4} more)"] + lines[-2:]
    head = f"<b>{insns[0][0]:#x}</b>"
    body = "<br align='left'/>".join(html.escape(x[:38]) for x in lines)
    return f"<{head}<br/>{body}<br align='left'/>>"


def cluster(name, title, nodes, plt, grey, green_from):
    out = [f'subgraph cluster_{name} {{',
           f'label=<<font point-size="22"><b>{html.escape(title)}</b>'
           f'</font>>; labelloc=t; fontname="DejaVu Sans"; '
           'style=rounded; color="#cccccc";']
    for a, (insns, succs, kind) in sorted(nodes.items()):
        fill = "#e8e8e8" if a in grey else "#dbeafe"
        line = "#9a9a9a" if a in grey else "#1d4ed8"
        if kind == "ret":
            fill, line = "#dcfce7", "#15803d"
        out.append(f'{name}_{a:x} [label={label(insns, plt)}, '
                   f'fillcolor="{fill}", color="{line}"];')
    for a, (insns, succs, kind) in sorted(nodes.items()):
        last = insns[-1][0]
        for s in succs:
            if s not in nodes:
                continue
            attr = ""
            if last in green_from:
                attr = ' [color="#16a34a", penwidth=3]'
            elif a in grey or s in grey:
                attr = ' [color="#9a9a9a"]'
            out.append(f"{name}_{a:x} -> {name}_{s:x}{attr};")
    out.append("}")
    return out


def main():
    orig, patched, report, func, prefix = sys.argv[1:6]
    title = sys.argv[6] if len(sys.argv) > 6 else ""
    func = int(func, 16)
    rep = json.load(open(report))
    threaded = {int(t["addr"], 16) for t in rep["threaded"]}
    p0, p1 = load(orig), load(patched)
    g0, g1 = graph(p0, func), graph(p1, func)
    grey = set(g0) - set(g1)
    plt = plt_names(p0)
    lines = ['digraph G {', 'rankdir=TB; newrank=true; nodesep=0.25; '
             'ranksep=0.35;',
             'node [shape=box, style="rounded,filled", fontname='
             '"DejaVu Sans Mono", fontsize=10, margin="0.08,0.04"];',
             'edge [arrowsize=0.6, color="#1d4ed8"];']
    if title:
        lines.append(f'label=<<font point-size="26"><b>{html.escape(title)}'
                     '</b></font>>; labelloc=t; fontname="DejaVu Sans";')
    still = sum(1 for a in g0 if a not in grey)
    head = f"before: {len(g0)} blocks"
    if grey:
        head += f" (grey: {len(grey)} no longer reached)"
    lines += cluster("before", head, g0, plt, grey, set())
    lines += cluster("after", f"after deobfuscate-so: {len(g1)} blocks",
                     g1, plt, set(), threaded)
    lines.append("}")
    with open(prefix + ".dot", "w") as f:
        f.write("\n".join(lines))
    for fmt in ("svg", "png"):
        extra = ["-Gdpi=110"] if fmt == "png" else []
        subprocess.run(["dot", f"-T{fmt}", *extra, prefix + ".dot",
                        "-o", f"{prefix}.{fmt}"], check=True)
    print(f"before {len(g0)} blocks, {sum(len(v[1]) for v in g0.values())}"
          f" edges; no longer reached {len(grey)}; still {still}; after "
          f"{len(g1)} "
          f"blocks, {sum(len(v[1]) for v in g1.values())} edges; "
          f"threaded jumps drawn {len(threaded)}")


if __name__ == "__main__":
    main()
