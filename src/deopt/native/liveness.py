"""Register liveness for folding dead computations.

A branch whose two sides reach the same instruction, one directly and one
after some instructions that only compute registers, can be folded when
none of those registers is read afterwards: both sides then behave the
same. The registers an instruction reads and writes come from angr's VEX
lifting (capstone 5's regs_access is wrong for some instructions: it
reports `cmp w8, #10` as writing w8 and reading nothing).

A register is dead at an instruction when every path from there writes it
before reading it. Calls and returns are handled by AAPCS64 (see
ASSUMPTIONS in bcf.py): a call to code outside the library reads only its
argument registers, sp and x18; a call to a function of the library reads
what that function's code reads before writing (followed a few calls
deep); either may leave every other register as it was. A call through
the PLT to a function the library defines reads x8 only if that
definition does (x8 carries the address of a returned structure). A
return is read by the caller only through x0-x7, v0-v15, x19-x29, sp and
x18. Indirect jumps count as reading every register.

Loads are allowed in the skipped instructions only when they cannot fault:
from a constant address inside the library's segments, or from the object
a GOT slot points to (the address in the slot, within the size of the
symbol it is relocated to).
"""

import functools

from capstone.arm64 import ARM64_OP_IMM, ARM64_OP_MEM, ARM64_OP_REG

from .common import NOP, decode_b

FLAGS = ("cc_op", "cc_dep1", "cc_dep2", "cc_ndep")
IGNORED = {"pc", "ip", "ip_at_syscall"}
CALLS = {"bl", "blr", "blraa", "blrab", "blraaz", "blrabz"}
STOPS = {"ret", "retaa", "retab", "br", "braa", "brab", "braaz", "brabz",
         "eret"}
# Instructions without side effects other than writing registers: no
# memory access, no system registers, cannot trap.
PURE = {"mov", "movz", "movn", "movk", "mvn", "adr", "adrp", "add", "sub",
        "neg", "mul", "mneg", "madd", "msub", "smull", "umull", "smulh",
        "umulh", "and", "orr", "eor", "orn", "eon", "bic", "lsl", "lsr",
        "asr", "ror", "ubfx", "sbfx", "ubfiz", "sbfiz", "bfi", "bfxil",
        "sxtb", "sxth", "sxtw", "uxtb", "uxth", "csel", "csinc", "csinv",
        "csneg", "cset", "csetm", "cinc", "cinv", "cneg", "nop", "cmp",
        "cmn", "tst", "ccmp", "ccmn", "adds", "subs", "ands", "negs"}
LOADS = {"ldr": None, "ldur": None, "ldrb": 1, "ldurb": 1, "ldrsb": 1,
         "ldursb": 1, "ldrh": 2, "ldurh": 2, "ldrsh": 2, "ldursh": 2,
         "ldrsw": 4, "ldursw": 4}  # access size; None: the register's
GPR = {f"x{i}" for i in range(31)}
VEC = {f"v{i}" for i in range(32)}
# AAPCS64: what a callee may read, and what a caller reads after a return.
CALL_READS = {f"x{i}" for i in range(9)} | {"x18", "sp"} | {
    f"v{i}" for i in range(8)}
RET_READS = ({f"x{i}" for i in range(8)} | {f"x{i}" for i in range(18, 31)}
             | {"sp"} | {f"v{i}" for i in range(16)})


class Liveness:
    def __init__(self, proj, words, func_starts, local_funcs=(),
                 plt_local=None, limit=4096, depth=3):
        """words: {address: patched instruction word} applied on top of the
        file; func_starts: addresses of function entries (a `b` to one is
        a tail call); local_funcs: those whose code is in the library (not
        PLT stubs), which calls are followed into; plt_local: {PLT stub:
        the library's own definition of the function it calls}."""
        self.proj = proj
        self.words = words
        self.func_starts = func_starts
        self.local_funcs = set(local_funcs)
        self.plt_local = plt_local or {}
        self.limit = limit
        self.depth = depth
        obj = proj.loader.main_object
        self.segments = [(seg.vaddr, seg.vaddr + seg.memsize)
                         for seg in obj.segments]
        self.got = got_slots(obj)
        self.offsets = {}  # VEX offset -> (widest register there, size)
        for name, (off, size) in proj.arch.registers.items():
            if off not in self.offsets or self.offsets[off][1] < size:
                self.offsets[off] = (name, size)

    def word(self, a):
        w = self.words.get(a)
        if w is None:
            w = int.from_bytes(self.proj.loader.memory.load(a, 4), "little")
        return w

    def insn(self, a):
        """The capstone instruction at a, with patches applied."""
        return self._insn(a, self.word(a))

    @functools.cache  # noqa: B019  one cache per run
    def _insn(self, a, w):
        cs = self.proj.arch.capstone
        return next(cs.disasm(w.to_bytes(4, "little"), a), None)

    @functools.cache  # noqa: B019
    def effects(self, a, w):
        """(reads, writes) of the instruction word w at a, as register
        names (x0..x30, sp, v0..v31, flags), or None if VEX cannot lift
        it."""
        try:
            irsb = self.proj.factory.block(
                a, byte_string=w.to_bytes(4, "little"), num_inst=1).vex
        except Exception:  # noqa: BLE001  pyvex errors have no common base
            return None
        reads, writes, flags_put = set(), set(), set()
        written = set()  # offsets put so far: a later Get reads that value
        for st in irsb.statements:
            for e in st.expressions:
                if e.tag == "Iex_Get":
                    n = self._name(e.offset)
                    if n and n not in written:
                        reads.add(n)
            if st.tag == "Ist_Put":
                n = self._name(st.offset)
                full = (st.offset in self.offsets and
                        st.data.result_size(irsb.tyenv)
                        == self.offsets[st.offset][1] * 8)
                if n in FLAGS:
                    flags_put.add(n)
                elif n and full:
                    writes.add(n)
                    written.add(n)
                elif n:
                    reads.add(n)  # a partial write keeps the rest
                else:
                    return None  # a register this module does not know
            elif st.tag in ("Ist_PutI", "Ist_Dirty", "Ist_CAS", "Ist_LLSC"):
                return None
        reads = {"flags" if n in FLAGS else n for n in reads}
        if flags_put == set(FLAGS):
            writes.add("flags")
        elif flags_put:
            reads.add("flags")  # a partial update keeps the rest
        return frozenset(reads), frozenset(writes)

    def _name(self, off):
        n = self.offsets.get(off)
        if n is None:
            return None
        name = n[0]
        if name in IGNORED:
            return None
        if name.startswith(("w", "x")) and name[1:].isdigit():
            return "x" + name[1:]
        if name in ("xsp", "wsp", "sp"):
            return "sp"
        if name in ("x29", "fp", "w29"):
            return "x29"
        if name in ("x30", "lr", "w30"):
            return "x30"
        if name[0] in "bhsdqv" and name[1:].isdigit():
            return "v" + name[1:]
        return name

    def successors(self, a):
        """(kind, next addresses): kind is "next", "call" (returns to the
        next instruction), "return", "tail" (a jump to a function) or
        "unknown" (an indirect jump, or code that cannot be decoded)."""
        i = self.insn(a)
        if i is None:
            return "unknown", []
        w = self.word(a)
        if w == NOP:
            return "next", [a + 4]
        t = decode_b(w, a)
        if t is not None:
            return ("tail", []) if t in self.func_starts else ("next", [t])
        m = i.mnemonic
        if m in CALLS:
            return "call", [a + 4]
        if m in ("ret", "retaa", "retab"):
            return "return", []
        if m in STOPS:
            return "unknown", []
        if m.startswith("b.") or m in ("cbz", "cbnz", "tbz", "tbnz"):
            return "next", [i.operands[-1].imm, a + 4]
        return "next", [a + 4]

    def live(self, start, regs, callee=0):
        """True if some register in regs may be read on a path from start
        before it is written (or if that cannot be ruled out). callee > 0:
        start is a called function's entry and only its own reads count
        (what happens after it returns is the caller's business)."""
        work, seen = [(start, frozenset(regs))], set()
        while work:
            a, pending = work.pop()
            if (a, pending) in seen:
                continue
            seen.add((a, pending))
            if len(seen) > self.limit:
                return True
            eff = self.effects(a, self.word(a))
            if eff is None:
                return True
            reads, writes = eff
            if pending & reads:
                return True
            kind, succ = self.successors(a)
            if kind == "unknown":
                return True
            if kind in ("call", "tail") and self._call_reads(a, pending,
                                                             callee):
                return True
            if kind in ("return", "tail"):
                if not callee and pending & RET_READS:
                    return True
                continue
            # After a call every pending register may still hold its value.
            pending = pending - writes
            if pending:
                work.extend((n, pending) for n in succ)
        return False

    def _call_reads(self, a, pending, callee):
        """Whether the call or tail jump at a may read a pending register."""
        i = self.insn(a)
        w = self.word(a)
        target = decode_b(w, a)
        if target is None and i.mnemonic == "bl":
            target = i.operands[0].imm
        if target in self.local_funcs and callee < self.depth:
            return self.live(target, pending, callee + 1)
        reads = CALL_READS
        if (target in self.plt_local and "x8" in pending
                and callee < self.depth
                and not self.live(self.plt_local[target], {"x8"},
                                  callee + 1)):
            # Only a function that returns a structure through x8 reads
            # it, and an interposed definition has the same prototype
            # (ASSUMPTIONS). The other registers stay as AAPCS64 says.
            reads = CALL_READS - {"x8"}
        return bool(pending & reads)

    def dead_path(self, start, join, entry=None, loads=None, limit=16):
        """If the instructions from start reach join through nops, `b` and
        instructions that only write registers (see PURE, and loads that
        cannot fault), the registers they write; else None. entry: the
        propagation prover's register values at start; loads: its
        {load symbol: (constant address, size)}."""
        vals = {}  # register -> ("const", c) or ("object", size)
        for name, v in (entry or {}).items():
            r = self._name(self.proj.arch.registers[name][0])
            if r not in GPR:
                continue
            if not v.symbolic:
                vals[r] = ("const", v.concrete_value)
            elif v.op == "BVS" and loads and v.args[0] in loads:
                addr, n = loads[v.args[0]]
                if n == 8 and addr in self.got:
                    vals[r] = ("object", self.got[addr])
        a, writes = start, set()
        for _ in range(limit):
            if a == join:
                return frozenset(writes)
            w = self.word(a)
            if w == NOP:
                a += 4
                continue
            t = decode_b(w, a)
            if t is not None:
                if t in self.func_starts:
                    return None
                a = t
                continue
            i = self.insn(a)
            eff = self.effects(a, w) if i is not None else None
            if eff is None or "sp" in eff[1] or "x30" in eff[1]:
                return None
            if i.mnemonic in LOADS:
                v = self._safe_load(i, vals)
                if v is False:
                    return None
            elif i.mnemonic in PURE:
                v = self._pure_value(i, vals)
            else:
                return None
            for r in eff[1]:
                vals.pop(r, None)
            if v is not None:
                vals[v[0]] = v[1]
            writes |= eff[1]
            a += 4
        return None

    def _reg(self, i, op):
        return self._name_of(i.reg_name(op))

    def _name_of(self, cs_name):
        if cs_name is None:
            return None
        n = cs_name.lower()
        if n[0] in "wx" and n[1:].isdigit():
            return "x" + n[1:]
        return {"sp": "sp", "wsp": "sp", "fp": "x29", "lr": "x30",
                "x29": "x29", "x30": "x30"}.get(n)

    def _pure_value(self, i, vals):
        """(register, value) that a pure instruction gives, if known."""
        ops = i.operands
        m = i.mnemonic
        if m in ("adrp", "adr") and len(ops) == 2:
            return self._reg(i, ops[0].reg), ("const", ops[1].imm)
        if (m == "add" and len(ops) == 3 and ops[2].type == ARM64_OP_IMM
                and ops[2].shift.value == 0):
            base = vals.get(self._reg(i, ops[1].reg))
            if base and base[0] == "const":
                return (self._reg(i, ops[0].reg),
                        ("const", base[1] + ops[2].imm))
        if m == "mov" and len(ops) == 2 and ops[1].type == ARM64_OP_REG:
            d, src = self._reg(i, ops[0].reg), self._reg(i, ops[1].reg)
            if (d and src and i.reg_name(ops[0].reg)[0] == "x"
                    and src in vals):
                return d, vals[src]
        return None

    def _safe_load(self, i, vals):
        """False if the load may fault; else (register, value) of what it
        loads (a GOT slot gives the object it points to), or None."""
        ops = i.operands
        if len(ops) != 2 or getattr(i, "writeback", False):
            return False
        dest = i.reg_name(ops[0].reg)
        d = self._name_of(dest)
        if d not in GPR:
            return False  # only general registers
        size = LOADS[i.mnemonic] or (8 if dest[0] == "x" else 4)
        mem = ops[1]
        if mem.type == ARM64_OP_IMM:  # literal: ldr x0, label
            base, disp = ("const", mem.imm), 0
        elif mem.type == ARM64_OP_MEM and not mem.mem.index:
            base = vals.get(self._name_of(i.reg_name(mem.mem.base)))
            disp = mem.mem.disp
        else:
            return False
        if base is None:
            return False
        if base[0] == "const":
            lo = base[1] + disp
            if not any(s <= lo and lo + size <= e for s, e in self.segments):
                return False
            if size == 8 and lo in self.got:
                return d, ("object", self.got[lo])
            return None
        if not 0 <= disp <= base[1] - size:  # inside the object
            return False
        return None


def plt_local_functions(obj, functions, local_funcs):
    """{PLT stub address: address of the function this library defines
    under the stub's name}, for calls the library makes to its own
    exported functions (they go through the PLT, as the definition may be
    interposed)."""
    out = {}
    for a, f in functions.items():
        if not f.is_plt:
            continue
        sym = obj.get_symbol(f.name)
        if (sym is not None and not sym.is_import and sym.is_function
                and sym.rebased_addr in local_funcs):
            out[a] = sym.rebased_addr
    return out


def got_slots(obj):
    """{GOT slot address: size of the data object it is relocated to},
    for slots relocated to a data symbol that this library defines."""
    out = {}
    for r in obj.relocs:
        sym = r.symbol
        kind = type(r).__name__
        if (sym is None or not kind.endswith(("GLOB_DAT", "ABS64"))
                or sym.is_import or not sym.size
                or sym.type.name != "TYPE_OBJECT"):
            continue
        out[r.rebased_addr] = sym.size
    return out
