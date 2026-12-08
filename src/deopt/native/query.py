"""check_branch: the question "is this branch (or select) constant?", asked
about one instruction, optionally with facts that the caller assumes.

An agent that reads decompiled code often has a hypothesis the provers do
not make by themselves: that a register holds one of a few values where
the branch is reached (the state variable of a flattened function, a flag
that a global is always set to). The answer is one of

- proven: only one side of the branch is feasible, with no assumption but
  those every report lists (the proof deobfuscate_so would patch the
  branch with, in its first round);
- assumed: both sides are feasible, and with the facts only one is. This
  is a statement about the facts, not about the program: nothing here
  shows that the facts hold;
- refuted: a claim ("this branch is always taken") that the prover shows
  false, by proving the other side only (with the facts, if any were
  given);
- open: both sides stay feasible on the paths looked at (which is not a
  proof that both occur: the prover looks at a few blocks back only);
- contradicted: the facts leave no side feasible on any of the paths, so
  no execution that reaches the block along them has the facts;
- unreachable and unknown: the block cannot be reached once the graph is
  settled, or sits in code that a jump with unknown targets may reach.

The facts hold at the start of the block that ends in the instruction,
for registers only (`x8 = 5`, `w9 in 1, 2, 3`, `rax in 0x10..0x20`).
"""

import re
import time

from .bcf import NativeError, _prepare, assumptions
from .common import NOT_TAKEN, TAKEN

VERDICTS = ("proven", "assumed", "refuted", "open", "contradicted",
            "unreachable", "unknown")
CLAIMS = {"taken": TAKEN, "always taken": TAKEN, "not-taken": NOT_TAKEN,
          "not taken": NOT_TAKEN, "never taken": NOT_TAKEN,
          "holds": TAKEN, "fails": NOT_TAKEN}

_FACT = re.compile(r"^\s*([a-z][a-z0-9_]*)\s*(=|==|in)\s*(.+?)\s*$", re.I)
_NUMBER = re.compile(r"^(-?)(0x[0-9a-f]+|[0-9]+)$", re.I)


def _number(text, bits):
    m = _NUMBER.match(text.strip())
    if m is None:
        raise NativeError(f"not a number: {text.strip()!r}")
    v = int(m.group(2), 0)
    v = -v if m.group(1) else v
    if not -(1 << (bits - 1)) <= v < (1 << bits):
        raise NativeError(f"{text.strip()} does not fit in {bits} bits")
    return v % (1 << bits)


# The registers a fact may name, by the architecture's name in angr:
# the general registers and their parts, not the flags, the vector
# registers or the program counter.
FACT_REGISTERS = {
    "AARCH64": re.compile(r"^([xw]([0-9]|[12][0-9]|30)|sp|lr|fp)$"),
    "AMD64": re.compile(
        r"^(r(ax|bx|cx|dx|si|di|bp|sp)|e(ax|bx|cx|dx|si|di|bp|sp)"
        r"|[abcd]x|[sd]i|[sb]p|[abcd][lh]|[sd]il|[sb]pl"
        r"|r(8|9|1[0-5])[dwb]?)$"),
}


def parse_facts(proj, facts):
    """[(register, size in bits, [(low, high)], text)] from texts such as
    "x8 = 5", "w9 in 1, 2, 3", "rax in 0x10..0x20" (inclusive, unsigned)."""
    arch = proj.arch
    allowed = FACT_REGISTERS[arch.name]
    out = []
    for text in facts:
        m = _FACT.match(text)
        if m is None:
            raise NativeError(f"fact {text!r}: write it as REGISTER = VALUE "
                              "or REGISTER in V1, V2, LOW..HIGH")
        name = m.group(1).lower()
        if name not in arch.registers or not allowed.match(name):
            raise NativeError(f"fact {text!r}: {name} is not a general "
                              f"register of {arch.name}")
        bits = arch.registers[name][1] * 8
        ranges = []
        for part in m.group(3).split(","):
            if ".." in part:
                lo, hi = part.split("..", 1)
                lo, hi = _number(lo, bits), _number(hi, bits)
                if lo > hi:
                    raise NativeError(f"fact {text!r}: {part.strip()} is an "
                                      "empty range")
            else:
                lo = hi = _number(part, bits)
            ranges.append((lo, hi))
        if m.group(2) != "in" and len(ranges) != 1:
            raise NativeError(f"fact {text!r}: use `in` for several values")
        out.append((name, bits, ranges, text.strip()))
    return out


def _constraints(facts):
    from angr import claripy

    def at(st):
        out = []
        for name, bits, ranges, _text in facts:
            reg = st.registers.load(name)
            out.append(claripy.Or(*[
                reg == lo if lo == hi else claripy.And(reg.UGE(lo),
                                                       reg.ULE(hi))
                for lo, hi in ranges]))
        return out
    return at


def _side(res):
    return next(iter(res)) if len(res) == 1 else None


def prepare(path, depth=3, log=None):
    """The file settled (CFG, indirect jumps, propagation): what check_branch
    starts from, which takes minutes for a library of a few thousand
    branches. Pass it as `front` to ask more than one question."""
    return _prepare(path, depth, log or (lambda *_: None))


def check_branch(path, address, assume=(), claim=None, depth=3, log=None,
                 front=None):
    """Whether the conditional branch or select at address (in the ELF
    file at path) is constant, with the facts in `assume` if any, and
    whether it is `claim`ed to be (CLAIMS). Returns a dict: verdict (see
    VERDICTS), side (the only feasible one, or None), by, reason, and the
    instruction's function and text. `front` is prepare(path, depth)."""
    from .paths import PathProver

    log = log or (lambda *_: None)
    t0 = time.time()
    if isinstance(address, str):
        address = int(address, 0)
    want = None
    if claim is not None:
        want = CLAIMS.get(str(claim).strip().lower())
        if want is None:
            raise NativeError(f"claim {claim!r}: one of "
                              f"{', '.join(sorted(CLAIMS))}")
    f = front or _prepare(path, depth, log)
    depth = f.paths.depth
    proj, arch, graph, paths, prop = f.proj, f.arch, f.graph, f.paths, f.prop
    facts = parse_facts(proj, assume)

    found = None
    for node, last in f.branches:
        if last.address == address:
            found = (node, last, None)
    for node, insn, sel in f.selects:
        if sel.address == address:
            found = (node, insn, sel)
    if found is None:
        raise NativeError(
            f"{address:#x}: no conditional branch or conditional select "
            "there (give the address of the instruction)")
    node, insn, sel = found
    text = f"{insn.mnemonic} {insn.op_str}".strip()
    out = {"address": f"{address:#x}", "function": graph.function_name(node),
           "kind": "branch" if sel is None else "select", "insn": text,
           "block": f"{node.addr:#x}", "arch": arch.name, "depth": depth,
           "facts": [x[3] for x in facts], "claim": claim}

    def word(side):
        # A select has no side to take: its condition holds or fails.
        if sel is None:
            return side
        return "holds" if side == TAKEN else "fails"

    def done(verdict, side=None, by=None, reason=""):
        if side is not None:
            side = word(side)
        out.update(verdict=verdict, side=side, by=by, reason=reason,
                   seconds=round(time.time() - t0, 1),
                   assumptions=assumptions(type(arch)))
        return out

    if node.addr not in graph.live:
        return done("unreachable", reason="no path from an entry reaches "
                    "the block in the graph")
    if graph.unprovable(node):
        return done("unknown", reason="in code that a jump with unknown "
                    "targets may reach: nothing is proven there")

    def sides(prover, with_prop):
        if sel is None:
            target, fall = arch.target(insn), arch.fall(insn)
            if with_prop:
                res = prop.sides(node, target)
                if res is not None and len(res) == 1:
                    return res, "propagation"
            return prover.sides([node], target, fall), "paths"
        if with_prop:
            res = prop.select_sides(node, sel)
            if res is not None and len(res) == 1:
                return res, "propagation"
        return prover.select_sides(node, sel), "paths"

    base, by = sides(paths, True)
    side = _side(base)
    if len(base) == 0:
        return done("unreachable", reason="no side is feasible: no "
                    "execution reaches the block")
    if facts:
        with_facts = PathProver(proj, graph, depth)
        with_facts.entry, with_facts.loads = prop.entry, prop.load_address
        with_facts.memory = graph.memory
        with_facts.facts = _constraints(facts)
        res, _ = sides(with_facts, False)
    if side is not None:
        if facts:
            out["note"] = ("the facts were not needed" if res
                           else "the facts leave no side feasible: they "
                           "cannot hold where the block is entered")
        if want is None or want == side:
            return done("proven", side, by,
                        "one side is infeasible, with no assumption made")
        return done("refuted", side, by,
                    f"only the {word(side)} side is feasible, not the "
                    f"{word(want)} one")
    if not facts:
        return done("open", reason="both sides stay feasible on the paths "
                    f"up to {depth} blocks back")

    side = _side(res)
    if len(res) == 0:
        return done("contradicted", reason="with the facts no side is "
                    "feasible on any path: they cannot hold where the block "
                    "is entered along them")
    if side is None:
        return done("open", reason="both sides stay feasible with the facts "
                    f"too, on the paths up to {depth} blocks back")
    if want is None or want == side:
        return done("assumed", side, "paths with facts",
                    f"only the {word(side)} side is feasible if the facts "
                    "hold at the start of the block; they are not shown to "
                    "hold")
    return done("refuted", side, "paths with facts",
                f"with the facts only the {word(side)} side is feasible, "
                f"not the {word(want)} one: the claim fails wherever they "
                "hold")
