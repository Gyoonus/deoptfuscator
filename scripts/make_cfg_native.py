#!/usr/bin/env python3
"""Make site/cfg-native.js: the shrinking control-flow graphs of the
project page's native study, drawn from an ARM64 library before and after
`deoptfuscator deobfuscate-so` (a prototype on the research/native branch).

deobfuscate-so turns each conditional branch it proves constant into `b`
or `nop` and changes no other byte, so an address means the same
instruction in both files. For each example function the script
disassembles the function in both files (capstone), splits the code
reachable from its entry into basic blocks, and lays each graph out with
Graphviz (dot). Nothing is executed.

Every block of the obfuscated graph either never runs once the branches
are patched ("dead": no path from the entry reaches it), or lies inside
one block of the patched graph, at a known instruction offset, which is
where the page's animation moves it. A block whose last branch was
patched is a "predicate" block; the report says which proof patched it.

Needs capstone, pyelftools and Graphviz's dot.

Run: python3 scripts/make_cfg_native.py OBFUSCATED.so PATCHED.so
                                        --report REPORT.json
                                        [--out site/cfg-native.js]

The page's data comes from research/native's
tests/fixtures/native/cjson/libcjson.bcf.so and the output of
`deoptfuscator deobfuscate-so` on it.
"""

import argparse
import json
import os
import subprocess

from capstone import CS_ARCH_ARM64, CS_MODE_ARM, Cs
from elftools.elf.elffile import ELFFile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# (function, title, what it does, from cJSON 1.7.18's source)
EXAMPLES = [
    ("cJSON_Delete", "Free a tree",
     "Frees an item, its siblings and, recursively, their children and "
     "strings. Patched, it has the same 14 blocks and 8 conditional "
     "branches as in the plain build."),
    ("add_item_to_array", "Append to an array",
     "Checks its arguments, then links an item at the end of an array's "
     "list of children."),
    ("cJSON_strdup", "Copy a string",
     "Copies a string with cJSON's allocator: two NULL checks, strlen and "
     "memcpy."),
]

# Blocks are drawn as minis, one bar per instruction, as on the hero.
MINI_W, MINI_BAR, MINI_PAD = 56, 4, 6
MAX_COLS = 30

CONDITIONAL = ("cbz", "cbnz", "tbz", "tbnz")
RETURNS = ("ret", "retaa", "retab")
INDIRECT = ("br", "braa", "brab", "braaz", "brabz")
TRAPS = ("brk", "udf", "hlt")


class Unsupported(Exception):
    pass


def functions(elf):
    """name -> (address, size) of the defined functions."""
    out = {}
    for sec in elf.iter_sections():
        if sec.name not in (".symtab", ".dynsym"):
            continue
        for s in sec.iter_symbols():
            if (s["st_info"]["type"] == "STT_FUNC" and s["st_size"]
                    and s["st_value"]):
                out[s.name] = (s["st_value"], s["st_size"])
    return out


def disassemble(elf, md, addr, size):
    for sec in elf.iter_sections():
        lo = sec["sh_addr"]
        if sec["sh_type"] == "SHT_PROGBITS" and lo <= addr < lo + sec[
                "sh_size"]:
            code = sec.data()[addr - lo:addr - lo + size]
            ins = list(md.disasm(code, addr))
            if sum(i.size for i in ins) != size:
                raise Unsupported(f"{addr:#x}: data inside the function")
            return {i.address: i for i in ins}
    raise Unsupported(f"{addr:#x}: in no section")


def flow(i, lo, hi):
    """(ends the block, [(target, edge kind)]) of instruction i. A target
    outside the function (a tail call) is no edge."""
    m = i.mnemonic
    nxt = i.address + i.size
    if m.startswith("b.") or m in CONDITIONAL:
        t = i.operands[-1].imm
        out = [(nxt, "false")]
        if lo <= t < hi:
            out.insert(0, (t, "true"))
        return True, out
    if m == "b":
        t = i.operands[-1].imm
        return True, [(t, "goto")] if lo <= t < hi else []
    if m in RETURNS or m in TRAPS:
        return True, []
    if m in INDIRECT:
        raise Unsupported(f"{i.address:#x}: indirect branch")
    return False, [(nxt, "next")]


def cfg(ins, entry, lo, hi):
    """Basic blocks of the code reachable from entry, in address order, and
    the edges between them as (from, to, kind)."""
    reach, leaders, work = set(), {entry}, [entry]
    while work:
        a = work.pop()
        while a not in reach:
            if a not in ins:
                raise Unsupported(f"{a:#x}: runs off the function")
            reach.add(a)
            ends, succ = flow(ins[a], lo, hi)
            if not ends:
                a = succ[0][0]
                continue
            for t, _ in succ:
                leaders.add(t)
                work.append(t)
            break
    # An instruction that follows a block's end is reached only through a
    # branch or a fall-through edge, so it is a leader too.
    blocks, ended = [], True
    for a in sorted(reach):
        if ended or a in leaders:
            blocks.append([])
        blocks[-1].append(ins[a])
        ended = flow(ins[a], lo, hi)[0]
    index = {b[0].address: n for n, b in enumerate(blocks)}
    edges = []
    for n, b in enumerate(blocks):
        for t, kind in flow(b[-1], lo, hi)[1]:
            edges.append((n, index[t], kind))
    return blocks, edges


def text(i):
    line = f"{i.mnemonic} {i.op_str}".strip()
    return line if len(line) <= 40 else line[:39] + "…"


def layout(nodes, edges, rankdir):
    """Node positions (top-left corners) and edge paths from dot, in px
    with y downwards."""
    lines = ["digraph g {",
             f"graph [rankdir={rankdir}, nodesep=0.16, ranksep=0.16, "
             "splines=spline];",
             "node [shape=box, fixedsize=true];"]
    for n in nodes:
        lines.append(f'n{n["id"]} [width={n["w"] / 72:.3f}, '
                     f'height={n["h"] / 72:.3f}];')
    for k, e in enumerate(edges):
        lines.append(f'n{e["from"]} -> n{e["to"]} [id=e{k}];')
    lines.append("}")
    out = subprocess.run(["dot", "-Tjson"], input="\n".join(lines),
                         capture_output=True, text=True, check=True).stdout
    g = json.loads(out)
    _, _, W, H = (float(v) for v in g["bb"].split(","))

    def pt(s):
        x, y = (float(v) for v in s.split(","))
        return f"{x:.1f},{H - y:.1f}"

    pos = [None] * len(nodes)
    for o in g["objects"]:
        n = nodes[int(o["name"][1:])]
        x, y = (float(v) for v in o["pos"].split(","))
        pos[n["id"]] = [round(x - n["w"] / 2, 1), round(H - y - n["h"] / 2, 1)]
    paths = [None] * len(edges)
    for ge in g.get("edges", []):
        tip, pts = None, []
        for part in ge["pos"].split():
            if part.startswith("e,"):
                tip = part[2:]
            elif not part.startswith("s,"):
                pts.append(part)
        d = f"M{pt(pts[0])}"
        for i in range(1, len(pts) - 2, 3):
            d += f" C{pt(pts[i])} {pt(pts[i + 1])} {pt(pts[i + 2])}"
        if tip:
            d += f" L{pt(tip)}"
        paths[int(ge["id"][1:])] = d
    return {"width": round(W), "height": round(H), "pos": pos,
            "paths": paths}


def mini(n, b):
    return {"id": n, "addr": f"{b[0].address:x}",
            "lines": [text(i) for i in b], "w": MINI_W,
            "h": len(b) * MINI_BAR + 2 * MINI_PAD}


def conditional(i):
    return i.mnemonic.startswith("b.") or i.mnemonic in CONDITIONAL


def example(name, before, after, md, patched):
    lo, size = before["funcs"][name]
    hi = lo + size
    if after["funcs"].get(name) != (lo, size):
        raise Unsupported(f"{name}: not at the same address in both files")
    ins_b = disassemble(before["elf"], md, lo, size)
    ins_a = disassemble(after["elf"], md, lo, size)
    bb, be = cfg(ins_b, lo, lo, hi)
    ab, ae = cfg(ins_a, lo, lo, hi)
    where = {}  # instruction address -> (after block, offset in it)
    for n, b in enumerate(ab):
        for k, i in enumerate(b):
            where[i.address] = (n, k)

    nodes = []
    for n, b in enumerate(bb):
        node = mini(n, b)
        last = b[-1]
        changed = ins_a[last.address].bytes != last.bytes
        if changed:
            p = patched.get(last.address)
            if p is None:
                raise Unsupported(f"{last.address:#x}: changed, not in the "
                                  "report")
            node["kind"] = "predicate"
            node["patch"] = f"{text(last)} → {text(ins_a[last.address])}"
            node["by"] = p["by"]
        else:
            node["kind"] = "code"
        if b[0].address in where:
            to, slot = where[b[0].address]
            node["to"], node["slot"] = to, slot
        nodes.append(node)
    # Only the last instruction of a block can be patched.
    for b in bb:
        for i in b[:-1]:
            if ins_a[i.address].bytes != i.bytes:
                raise Unsupported(f"{i.address:#x}: patched mid-block")

    edges = []
    for s, d, kind in be:
        last = bb[s][-1]
        alive = "to" in nodes[s] and "to" in nodes[d]
        if alive and nodes[s]["kind"] == "predicate":
            # The side the patched instruction no longer takes is dead.
            new = ins_a[last.address]
            keeps = "goto" if new.mnemonic == "b" else "next"
            alive = (kind == "true") == (keeps == "goto")
        edges.append({"from": s, "to": d, "kind": kind, "live": alive})

    anodes = [dict(mini(n, b), kind="code") for n, b in enumerate(ab)]
    aedges = [{"from": s, "to": d, "kind": k} for s, d, k in ae]

    def stats(blocks):
        return {"blocks": len(blocks),
                "instructions": sum(len(b) for b in blocks),
                "conditional": sum(1 for b in blocks if conditional(b[-1]))}

    data = {"function": name,
            "before": {"nodes": nodes, "edges": edges,
                       "layouts": {r: layout(nodes, edges, r)
                                   for r in ("TB", "LR")},
                       **stats(bb),
                       "dead": sum(1 for x in nodes if "to" not in x),
                       "patched": sum(1 for x in nodes
                                      if x["kind"] == "predicate")},
            "after": {"nodes": anodes, "edges": aedges,
                      "layouts": {r: layout(anodes, aedges, r)
                                  for r in ("TB", "LR")},
                      **stats(ab)}}
    return data


def load(path):
    f = open(path, "rb")  # kept open: pyelftools reads lazily
    elf = ELFFile(f)
    if elf["e_machine"] != "EM_AARCH64":
        raise SystemExit(f"{path}: not an ARM64 ELF file")
    return {"elf": elf, "funcs": functions(elf)}


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("obfuscated")
    ap.add_argument("patched", help="deobfuscate-so's output")
    ap.add_argument("--report", required=True,
                    help="deobfuscate-so's report (JSON)")
    ap.add_argument("--out", default=os.path.join(ROOT, "site",
                                                  "cfg-native.js"))
    a = ap.parse_args()
    md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    md.detail = True
    before, after = load(a.obfuscated), load(a.patched)
    with open(a.report, encoding="utf-8") as f:
        report = json.load(f)
    patched = {int(p["addr"], 16): p for p in report["patched"]}
    data = []
    for name, title, about in EXAMPLES:
        d = example(name, before, after, md, patched)
        d.update(title=title, about=about)
        data.append(d)
    text_ = dict(miniBar=MINI_BAR, miniPad=MINI_PAD, maxCols=MAX_COLS)
    js = ("// Made by scripts/make_cfg_native.py from research/native's "
          "cJSON fixture: do not edit.\n"
          f"window.NATIVE_TEXT = {json.dumps(text_)};\n"
          "window.NATIVE_DATA = "
          + json.dumps(data, ensure_ascii=False, separators=(",", ":"))
          + ";\n")
    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as f:
        f.write(js)
    for d in data:
        b, f = d["before"], d["after"]
        print(f"{d['function']}: {b['blocks']} blocks ({b['dead']} dead, "
              f"{b['patched']} patched), {b['instructions']} instructions, "
              f"{b['conditional']} conditional -> {f['blocks']} blocks, "
              f"{f['instructions']} instructions, {f['conditional']} "
              "conditional")


if __name__ == "__main__":
    main()
