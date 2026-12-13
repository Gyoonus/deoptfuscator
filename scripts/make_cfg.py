#!/usr/bin/env python3
"""Make site/cfg-data.js: the control-flow graphs on the project page, drawn
from the 2buntu fixture before and after deobfuscation.

For each example method, the script reads the method from the obfuscated
APK and from the deobfuscated one, splits it into basic blocks and lays
each graph out with Graphviz (dot). Nothing is executed.

In the obfuscated graph every block is also given a kind and marked live
or dead. A block is dead if it cannot be reached once every counter field
holds its initial value (from the pass's report), which is what
DeoptfuscatorPass proves. The script finds this with a small constant and
parity propagation over the method. That walk is for the picture only;
the pass does its own analysis over the whole program.

Kinds: "predicate" (a counter update or a parity test), "switch" (a
switch), "goto" (only goto or nop), "code" (anything else).

Needs androguard (pip install -e .) and Graphviz's dot. Without
--deobfuscated it also needs redex-all (on PATH or $REDEX), and runs
`deoptfuscator deobfuscate` on a temporary copy of the fixture.

Run: python3 scripts/make_cfg.py [--out site/cfg-data.js]
                                 [--deobfuscated APK --report JSON]
"""

import argparse
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile

try:  # androguard logs through loguru
    from loguru import logger

    logger.remove()
except ImportError:  # pragma: no cover
    pass

from androguard.core.dex import DEX

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIXTURE = os.path.join(ROOT, "tests", "fixtures", "2buntu", "obfuscated.apk")

# (method, title, what the method does, read from the deobfuscated code)
EXAMPLES = [
    ("Lo/ˎ;->ॱ(Lo/ˎ;)Z", "A size check",
     "Returns whether a cache has grown past its limits: two comparisons, "
     "two returns."),
    ("Lo/ˎ$ॱ;->ˎ([Ljava/lang/String;)V", "A loop",
     "Parses the numbers of a cache journal line into an array, and throws "
     "if the line has the wrong length."),
    ("Lo/ˎˎ;->onCreate(Landroid/database/sqlite/SQLiteDatabase;)V",
     "Straight-line code",
     "Creates the app's article table: one SQL statement. This is the "
     "method in the demo above."),
]

# Node layout, in px (the page draws with the same numbers). Blocks of the
# deobfuscated method show their code; blocks of the obfuscated one are
# drawn small, one bar per instruction, and show their code on hover.
CHAR_W, LINE_H, PAD_X, PAD_Y = 7.0, 15, 10, 8
MINI_W, MINI_BAR, MINI_PAD = 56, 4, 6
MAX_COLS = 34

BRANCH = re.compile(r"([-+][0-9a-f]+)h$")
FIELD_REF = re.compile(r"L[^;\s]+;->([^\s(]+) \S+")
METHOD_REF = re.compile(r"L(?:[^;\s]*/)?([^;/\s]+);->([^\s(]+)\([^)]*\)\S+")
TYPE_REF = re.compile(r"L(?:[^;\s]*/)?([^;/\s]+);")
NO_SUCC = ("return", "throw")
NOT_THROWING = ("nop", "goto", "const", "move", "if-", "return-void",
                "packed-switch", "sparse-switch", "neg-", "not-",
                "int-to-", "add-int", "sub-int", "mul-int", "and-int",
                "or-int", "xor-int", "shl-int", "shr-int", "ushr-int",
                "rsub-int", "cmp")


# --- reading a method -------------------------------------------------------

class Ins:
    def __init__(self, addr, op, text, size):
        self.addr, self.op, self.text, self.size = addr, op, text, size
        self.targets = []      # branch or switch targets (absolute)
        self.keys = []         # switch keys, matching targets

    @property
    def regs(self):
        return re.findall(r"\bv(\d+)\b", self.text)


def find_method(dex, key):
    cls, rest = key.split("->", 1)
    for c in dex.get_classes():
        if c.get_name() != cls:
            continue
        for m in c.get_methods():
            if m.get_name() + m.get_descriptor().replace(" ", "") == rest:
                return m
    raise SystemExit(f"method not found: {key}")


def read_method(m):
    """Instructions (payloads left out, their targets put on the switch)
    and exception handlers: [(start, end, [handler addrs])]."""
    ins, payloads, addr = [], {}, 0
    for i in m.get_instructions():
        op = i.get_name()
        if op.endswith("-payload"):
            if "switch" in op:
                payloads[addr] = (i.get_keys(), i.get_targets())
        else:
            x = Ins(addr, op, i.get_output(), i.get_length() // 2)
            if op.startswith(("if-", "goto")):
                b = BRANCH.search(x.text)
                if b:
                    x.targets = [addr + int(b.group(1), 16)]
                    x.text = x.text[:b.start()].rstrip(", ")
            elif op in ("packed-switch", "sparse-switch"):
                x.payload = addr + i.get_ref_off()
                x.text = x.text.split(",")[0]
            ins.append(x)
        addr += i.get_length() // 2
    for x in ins:
        if hasattr(x, "payload"):
            keys, rel = payloads[x.payload]
            x.keys, x.targets = list(keys), [x.addr + r for r in rel]
    code, tries = m.get_code(), []
    if code.get_tries_size():
        by_off, handlers = {}, code.get_handlers()
        for h in handlers.get_list():
            addrs = [p.get_addr() for p in h.get_handlers()]
            if h.get_size() <= 0:
                addrs.append(h.get_catch_all_addr())
            # try items count from the start of the handler list
            by_off[h.get_off() - handlers.get_off()] = addrs
        for t in code.get_tries():
            start = t.get_start_addr()
            tries.append((start, start + t.get_insn_count(),
                          by_off[t.get_handler_off()]))
    return ins, tries


def ends_block(x):
    return (x.op.startswith(("if-", "goto", "packed-switch", "sparse-switch"))
            or x.op.startswith(NO_SUCC))


def falls_through(x):
    return not (x.op.startswith(("goto",) + NO_SUCC))


def can_throw(x, counters):
    if x.op.startswith(("sget", "sput")) and field_of(x) in counters:
        return False  # removed by the pass
    return not x.op.startswith(NOT_THROWING)


def field_of(x):
    """'Lo/A;.name:I' (the report's spelling) of a static field access."""
    m = re.search(r"(L[^;\s]+;)->(\S+) (\S+)", x.text)
    return f"{m.group(1)}.{m.group(2)}:{m.group(3)}" if m else None


def handlers_of(x, tries):
    return [h for s, e, hs in tries if s <= x.addr < e for h in hs]


def blocks_of(ins, tries, counters):
    """Basic blocks as lists of instructions, and edges
    (src, dst, kind) between block indices."""
    by_addr = {x.addr: k for k, x in enumerate(ins)}
    leaders = {0}
    for k, x in enumerate(ins):
        leaders.update(x.targets)
        if ends_block(x) and k + 1 < len(ins):
            leaders.add(ins[k + 1].addr)
    for s, e, hs in tries:
        leaders.update(hs)
        leaders.add(s)
        if e in by_addr:
            leaders.add(e)
    blocks, cur = [], []
    for x in ins:
        if x.addr in leaders and cur:
            blocks.append(cur)
            cur = []
        cur.append(x)
    if cur:
        blocks.append(cur)
    block_at = {b[0].addr: n for n, b in enumerate(blocks)}
    edges = []
    for n, b in enumerate(blocks):
        last = b[-1]
        if last.op.startswith("goto"):
            edges.append((n, block_at[last.targets[0]], "goto"))
        elif last.op.startswith("if-"):
            edges.append((n, block_at[last.targets[0]], "true"))
        elif last.op.endswith("-switch"):
            for t in last.targets:
                edges.append((n, block_at[t], "case"))
        if falls_through(last) and n + 1 < len(blocks):
            kind = "default" if last.op.endswith("-switch") else (
                "false" if last.op.startswith("if-") else "next")
            edges.append((n, n + 1, kind))
        hs = sorted({h for x in b if can_throw(x, counters)
                     for h in handlers_of(x, tries)})
        for h in hs:
            edges.append((n, block_at[h], "catch"))
    # one edge per (src, dst): a switch can send several keys to one block
    seen, unique = set(), []
    for e in edges:
        if e[:2] not in seen:
            seen.add(e[:2])
            unique.append(e)
    return blocks, unique


# --- which code is live with the counters fixed ---------------------------

def java_rem(a, b):
    return int(math.fmod(a, b))


def step(x, regs, counters):
    """Abstract effect of one instruction on the registers. A value is
    (kind, n, k): kind "c" a constant n, "p" an int of parity n, "nz"
    non-zero; k says whether it was computed from a counter. A missing
    register is unknown."""
    op, r = x.op, x.regs
    out = dict(regs)

    def val(i):
        return regs.get(r[i])

    def lit():
        return int(x.text.rsplit(",", 1)[1].strip(), 0)

    if op.startswith("const") and not op.startswith(("const-string",
                                                     "const-class")):
        if "wide" in op:
            out.pop(r[0], None)
            out.pop(str(int(r[0]) + 1), None)
        else:
            out[r[0]] = ("c", lit(), False)
    elif op == "sget" and field_of(x) in counters:
        out[r[0]] = ("p", counters[field_of(x)] & 1, True)
    elif op in ("move", "move/from16", "move/16"):
        if val(1) is None:
            out.pop(r[0], None)
        else:
            out[r[0]] = val(1)
    elif re.match(r"(add|mul|and|or|xor|rsub)-int/lit(8|16)$", op) or \
            op == "rsub-int":
        a, n = val(1), lit()
        name = op.split("-")[0]
        f = {"add": lambda p, q: p + q, "mul": lambda p, q: p * q,
             "and": lambda p, q: p & q, "or": lambda p, q: p | q,
             "xor": lambda p, q: p ^ q, "rsub": lambda p, q: q - p}[name]
        if a is None or a[0] == "nz":
            out.pop(r[0], None)
        elif a[0] == "c":
            out[r[0]] = ("c", f(a[1], n), a[2])
        else:
            out[r[0]] = ("p", f(a[1], n) & 1, a[2])
    elif re.match(r"rem-int/lit(8|16)$", op):
        a, n = val(1), lit()
        if a is None or a[0] == "nz" or n == 0:
            out.pop(r[0], None)
        elif a[0] == "c":
            out[r[0]] = ("c", java_rem(a[1], n), a[2])
        elif n % 2:
            out.pop(r[0], None)
        elif abs(n) == 2:
            out[r[0]] = ("c", 0, a[2]) if a[1] == 0 else ("nz", None, a[2])
        else:
            out[r[0]] = ("p", a[1], a[2])
    elif re.match(r"(add|sub|mul|and|or|xor)-int(/2addr)?$", op):
        two = op.endswith("2addr")
        a, b = (val(0), val(1)) if two else (val(1), val(2))
        name = op.split("-")[0]
        f = {"add": lambda p, q: p + q, "sub": lambda p, q: p - q,
             "mul": lambda p, q: p * q, "and": lambda p, q: p & q,
             "or": lambda p, q: p | q, "xor": lambda p, q: p ^ q}[name]
        if a and b and a[0] == b[0] == "c":
            out[r[0]] = ("c", f(a[1], b[1]), a[2] or b[2])
        elif a and b and a[0] in "cp" and b[0] in "cp":
            out[r[0]] = ("p", f(a[1] & 1, b[1] & 1) & 1, a[2] or b[2])
        else:
            out.pop(r[0], None)
    elif op.startswith(("sput", "iput", "aput", "invoke", "if-", "goto",
                        "return", "throw", "monitor", "fill-array",
                        "packed-switch", "sparse-switch", "nop",
                        "check-cast")):
        pass
    elif r:
        out.pop(r[0], None)
        if "wide" in op:
            out.pop(str(int(r[0]) + 1), None)
    return out


def successors(x, regs):
    """(target addresses, or None for the next instruction) that x can
    go to, given the registers."""
    op, r = x.op, x.regs
    if op.startswith("goto"):
        return x.targets
    if op.startswith(NO_SUCC):
        return []
    if op in ("if-eqz", "if-nez"):
        a = regs.get(r[0])
        zero = None
        if a and a[0] == "c":
            zero = a[1] == 0
        elif a and a[0] == "nz":
            zero = False
        if zero is None:
            return x.targets + [None]
        return x.targets if zero == (op == "if-eqz") else [None]
    if op.startswith("if-") and len(r) == 2:
        a, b = regs.get(r[0]), regs.get(r[1])
        if a and b and a[0] == b[0] == "c":
            cmp = {"eq": a[1] == b[1], "ne": a[1] != b[1],
                   "lt": a[1] < b[1], "ge": a[1] >= b[1],
                   "gt": a[1] > b[1], "le": a[1] <= b[1]}[op[3:5]]
            return x.targets if cmp else [None]
        return x.targets + [None]
    if op.startswith("if-"):
        a = regs.get(r[0])
        if a and a[0] == "c":
            cmp = {"lt": a[1] < 0, "ge": a[1] >= 0, "gt": a[1] > 0,
                   "le": a[1] <= 0}[op[3:5]]
            return x.targets if cmp else [None]
        return x.targets + [None]
    if op.endswith("-switch"):
        a = regs.get(r[0])
        if a and a[0] == "c":
            for k, t in zip(x.keys, x.targets):
                if k == a[1]:
                    return [t]
            return [None]
        return x.targets + [None]
    return [None]


def uses_counter(x, regs, counters):
    """Whether x reads or writes a counter, or a value computed from one."""
    if x.op.startswith(("sget", "sput")) and field_of(x) in counters:
        return True
    r = x.regs
    srcs = r[:1] if x.op in ("if-eqz", "if-nez") else r[1:]
    return any(regs.get(v) and regs[v][2] for v in srcs)


def live_code(ins, tries, counters):
    """Addresses reachable, the (from, to) instruction steps taken, and the
    addresses of instructions that work on counter values, with every
    counter at its initial value."""
    by_addr = {x.addr: k for k, x in enumerate(ins)}
    seen, states, taken, uses = set(), {}, set(), set()
    work = [(0, ())]
    while work:
        addr, frozen = work.pop()
        if (addr, frozen) in seen:
            continue
        seen.add((addr, frozen))
        states.setdefault(addr, set()).add(frozen)
        if len(states[addr]) > 64:  # give up on precision, stay sound
            frozen = ()
        k = by_addr[addr]
        x = ins[k]
        regs = dict(frozen)
        if uses_counter(x, regs, counters):
            uses.add(addr)
        after = step(x, regs, counters)
        for t in successors(x, after):
            t = ins[k + 1].addr if t is None else t
            taken.add((addr, t))
            work.append((t, tuple(sorted(after.items()))))
        if can_throw(x, counters):
            for t in handlers_of(x, tries):  # registers unknown there
                taken.add((addr, t))
                work.append((t, ()))
    return {a for a, _ in seen}, taken, uses


# --- labels and layout ------------------------------------------------------

def short(x):
    """One line of a node: the instruction with references shortened."""
    text = x.text
    if x.op.startswith("const-string"):
        reg, _, s = text.partition(", ")
        s = s.replace("\n", "\\n")
        text = f"{reg}, {s}"
    elif x.op.startswith("invoke"):
        m = METHOD_REF.search(text)
        text = f"{m.group(1)}.{m.group(2)}()" if m else text
    else:
        text = METHOD_REF.sub(lambda m: f"{m.group(1)}.{m.group(2)}()", text)
        text = FIELD_REF.sub(lambda m: m.group(1), text)
        text = TYPE_REF.sub(lambda m: m.group(1), text)
    line = f"{x.op} {text}".strip()
    return line if len(line) <= MAX_COLS else line[:MAX_COLS - 1] + "…"


def kind_of(block, counters, uses):
    ops = [x.op for x in block]
    if all(o.startswith(("goto", "nop")) for o in ops):
        return "goto"
    if any(x.addr in uses or (x.op.startswith(("sget", "sput"))
                              and field_of(x) in counters) for x in block):
        return "predicate"
    if any(o.endswith("-switch") for o in ops):
        return "switch"
    return "code"


def graph(m, counters, liveness):
    """The method's CFG. With liveness (the obfuscated method), blocks also
    get live flags and are sized as minis."""
    ins, tries = read_method(m)
    blocks, edges = blocks_of(ins, tries, counters)
    live, taken, uses = (live_code(ins, tries, counters) if liveness
                         else (None, None, set()))
    nodes = []
    for n, b in enumerate(blocks):
        lines = [short(x) for x in b]
        if liveness:
            w, h = MINI_W, len(lines) * MINI_BAR + 2 * MINI_PAD
        else:
            w = max(len(s) for s in lines) * CHAR_W + 2 * PAD_X
            h = len(lines) * LINE_H + 2 * PAD_Y
        node = {"id": n, "addr": f"{b[0].addr:04x}", "lines": lines,
                "kind": kind_of(b, counters, uses), "w": round(w),
                "h": h}
        if liveness:
            node["live"] = b[0].addr in live
        nodes.append(node)
    out_edges = []
    for s, d, kind in edges:
        e = {"from": s, "to": d, "kind": kind}
        if liveness:
            last = blocks[s][-1]
            if kind == "catch":
                e["live"] = any((x.addr, blocks[d][0].addr) in taken
                                for x in blocks[s])
            else:
                e["live"] = (last.addr, blocks[d][0].addr) in taken
        out_edges.append(e)
    return {"nodes": nodes, "edges": out_edges,
            "layouts": {d: layout(nodes, out_edges, liveness, d)
                        for d in ("TB", "LR")},
            "instructions": len(ins), "blocks": len(blocks),
            **({"dead": sum(1 for x in nodes if not x["live"]),
                "predicates": sum(1 for x in nodes
                                  if x["kind"] == "predicate")}
               if liveness else {})}


def layout(nodes, edges, mini, rankdir):
    """Node positions (top-left corners) and edge paths from dot, in px
    with y downwards."""
    sep = "nodesep=0.16, ranksep=0.16" if mini else \
        "nodesep=0.3, ranksep=0.35"
    lines = ["digraph g {",
             f"graph [rankdir={rankdir}, {sep}, splines=spline];",
             "node [shape=box, fixedsize=true];"]
    for n in nodes:
        lines.append(f'n{n["id"]} [width={n["w"] / 72:.3f}, '
                     f'height={n["h"] / 72:.3f}];')
    for k, e in enumerate(edges):
        attrs = "constraint=false" if e["kind"] == "catch" else ""
        lines.append(f'n{e["from"]} -> n{e["to"]} [id=e{k} {attrs}];')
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


# --- main -------------------------------------------------------------------

def deobfuscate(tmp):
    app = os.path.join(tmp, "app.apk")
    shutil.copy(FIXTURE, app)
    env = {**os.environ, "PYTHONPATH": os.path.join(ROOT, "src")}
    out = subprocess.run([sys.executable, "-m", "deopt", "deobfuscate", app,
                          "--json"], capture_output=True, text=True,
                         cwd=ROOT, env=env)
    if out.returncode:
        sys.exit(f"deobfuscate failed:\n{out.stderr}")
    r = json.loads(out.stdout)
    return r["output"], r["report"]


def read_dex(apk):
    return DEX(zipfile.ZipFile(apk).read("classes.dex"))


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", default=os.path.join(ROOT, "site",
                                                  "cfg-data.js"))
    ap.add_argument("--deobfuscated", help="APK made by deobfuscate")
    ap.add_argument("--report", help="its report (JSON)")
    a = ap.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        if a.deobfuscated:
            if not a.report:
                ap.error("--deobfuscated needs --report")
            after_apk, report = a.deobfuscated, a.report
        else:
            after_apk, report = deobfuscate(tmp)
        with open(report, encoding="utf-8") as f:
            counters = {x["field"]: x["value"]
                        for x in json.load(f)["removed_fields"]}
        before_dex, after_dex = read_dex(FIXTURE), read_dex(after_apk)
        data = []
        for key, title, about in EXAMPLES:
            data.append({
                "method": key, "title": title, "about": about,
                "before": graph(find_method(before_dex, key), counters,
                                True),
                "after": graph(find_method(after_dex, key), counters,
                               False),
            })
    text = dict(charW=CHAR_W, lineH=LINE_H, padX=PAD_X, padY=PAD_Y,
                miniBar=MINI_BAR, miniPad=MINI_PAD, maxCols=MAX_COLS)
    js = ("// Made by scripts/make_cfg.py from tests/fixtures/2buntu: "
          "do not edit.\n"
          f"window.CFG_TEXT = {json.dumps(text)};\n"
          "window.CFG_DATA = "
          + json.dumps(data, ensure_ascii=False, separators=(",", ":"))
          + ";\n")
    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as f:
        f.write(js)
    for d in data:
        b, f = d["before"], d["after"]
        print(f"{d['method']}: {b['blocks']} blocks ({b['dead']} dead, "
              f"{b['predicates']} with counters), {b['instructions']} "
              f"instructions -> {f['blocks']} blocks, {f['instructions']}"
              " instructions")


if __name__ == "__main__":
    main()
