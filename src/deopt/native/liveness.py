"""Register liveness for folding dead computations.

A branch whose two sides reach the same instruction, one directly and one
after some instructions that only compute registers, can be folded when
none of those registers is read afterwards: both sides then behave the
same. The registers an instruction reads and writes come from angr's VEX
lifting (capstone 5's regs_access is wrong for some instructions: it
reports `cmp w8, #10` as writing w8 and reading nothing).

A register is dead at an instruction when every path from there writes it
before reading it. Registers are followed byte by byte, so that a write of
part of a register (setb cl on x86-64) leaves the rest as dead as it was;
the flags are followed flag by flag on x86-64, where inc and dec keep CF
(see effects() and Arch.flag_effects).

Calls and returns follow the calling convention (see arch.py and
ASSUMPTIONS in bcf.py): a call to code outside the library reads only the
registers the convention passes to a callee; a call to a function of the
library reads what that function's code reads before writing (followed a
few calls deep); either may leave every other register as it was. A call through the PLT to a function the library
defines reads the registers in Arch.by_definition (x8 on ARM64, al on
x86-64) only if that definition does; one to a standard C library
function reads only the arguments of its prototype (libc.py). A return is
read by the caller only through the registers the convention returns or
preserves. Indirect jumps count as reading every register.

Loads are allowed in the skipped instructions only when they cannot fault:
from a constant address inside the library's segments, or from the object
a GOT slot points to (the address in the slot, within the size of the
symbol it is relocated to). In a file that may be loaded anywhere (a
shared library, a PIE) and is analysed at address 0, a constant counts as
an address in the file only if the code made it from its own address
(adrp, adr, lea rip, a literal or rip-relative load, plus an immediate):
an immediate (`mov r64, imm`, a `[disp32]` operand) is where it is
wherever the file is, which is not in it. The values a skipped side starts
with then come from entries(), which follows only those, and not from the
propagation prover, whose constants do not say how they were made.
"""

import collections
import functools

from .arch import arch_of

IGNORED = {"pc", "ip", "rip", "ip_at_syscall"}
# VEX narrowing operations: how many low bytes of their argument they keep.
NARROW = {"Iop_64to8": 1, "Iop_32to8": 1, "Iop_16to8": 1, "Iop_64to16": 2,
          "Iop_32to16": 2, "Iop_64to32": 4}

# Units: register bytes (VEX offsets) and flag units (Arch.flag_units).
# writes: units written whole; changes: written, or changed in part (a flag
# unit).
Effects = collections.namedtuple("Effects", "reads writes changes mem exits")


class Liveness:
    def __init__(self, proj, code, func_starts, local_funcs=(),
                 plt_local=None, prototypes=None, limit=4096, depth=3):
        """code: {address: patched bytes} applied on top of the file;
        func_starts: addresses where functions surely start (a jump to
        one is a tail call; not the functions angr makes of code it finds
        after a return, which a jump may enter with registers the code
        there reads); local_funcs: those whose code is in the library (not
        PLT stubs), which calls are followed into; plt_local: {PLT stub:
        the library's own definition of the function it calls};
        prototypes: {PLT stub: its standard prototype (libc.py)}."""
        self.proj = proj
        self.arch = arch_of(proj)
        self.code = code
        self.func_starts = func_starts
        self.local_funcs = set(local_funcs)
        self.plt_local = plt_local or {}
        self.prototypes = prototypes or {}
        self.limit = limit
        self.depth = depth
        obj = proj.loader.main_object
        self.segments = [(seg.vaddr, seg.vaddr + seg.memsize)
                         for seg in obj.segments]
        self.got = got_slots(obj)
        # Loaded anywhere: an absolute constant is not an address in it.
        self.pic = bool(getattr(obj, "pic", True))

    def bytes_at(self, a):
        """The bytes of the instruction at a (and maybe more), with
        patches applied."""
        c = self.code.get(a)
        return c if c is not None else self._file_bytes(a)

    @functools.cache  # noqa: B019  one cache per run
    def _file_bytes(self, a):
        try:
            return self.proj.loader.memory.load(a, self.arch.max_insn)
        except KeyError:
            return b""

    def insn(self, a):
        """The capstone instruction at a, with patches applied."""
        return self._insn(a, self.bytes_at(a))

    @functools.cache  # noqa: B019
    def _insn(self, a, code):
        return next(self.proj.arch.capstone.disasm(code, a), None)

    @functools.cache  # noqa: B019
    def effects(self, a, code):
        """Effects of the first instruction of code at a: the units it
        reads, writes and changes (see units()), whether it accesses memory
        (None, "load" or "store") and whether VEX gives it a conditional
        exit (a trap, such as a division by zero, or a branch). None if VEX
        cannot lift it.

        Registers are followed byte by byte, as VEX puts them: a write of
        part of a register (setb cl) writes those bytes and keeps the
        others. VEX gets a whole register and narrows it (64to8) to read
        part of it: a get only narrowed reads the bytes kept. The flags are
        followed as the architecture's flag_units (Arch.flag_effects)."""
        try:
            irsb = self.proj.factory.block(a, byte_string=code,
                                           num_inst=1).vex
        except Exception:  # noqa: BLE001  pyvex errors have no common base
            return None
        reads, writes = set(), set()
        gets = {}  # temporary -> (bytes got, bytes written before the get)
        used = {}  # temporary -> the bytes of its get that are used
        mem, exits = None, False
        for st in irsb.statements:
            if (st.tag == "Ist_WrTmp" and st.data.tag == "Iex_Get"
                    and st.data.offset not in self.arch.thunk_offsets):
                n = st.data.result_size(irsb.tyenv) // 8
                gets[st.tmp] = (self._bytes(st.data.offset, n),
                                frozenset(writes))
                used[st.tmp] = set()
                continue
            for e in st.expressions:
                if e.tag == "Iex_Get":
                    if e.offset not in self.arch.thunk_offsets:
                        n = e.result_size(irsb.tyenv) // 8
                        reads |= self._bytes(e.offset, n) - writes
                elif e.tag == "Iex_RdTmp" and e.tmp in gets:
                    got = sorted(gets[e.tmp][0])
                    k = NARROW.get(st.data.op) if (
                        st.tag == "Ist_WrTmp" and st.data.tag == "Iex_Unop"
                    ) else None
                    used[e.tmp] |= set(got[:k] if k else got)
                elif e.tag == "Iex_GetI":
                    return None  # an indexed register file (x87)
                elif e.tag == "Iex_Load" and mem is None:
                    mem = "load"
            if st.tag == "Ist_Put":
                if st.offset in self.arch.thunk_offsets:
                    continue
                n = st.data.result_size(irsb.tyenv) // 8
                for b in range(st.offset, st.offset + n):
                    r = self.arch.base.get(b)
                    if r is None:
                        return None  # a register this module does not know
                    if r[0] not in IGNORED:
                        writes.add(b)
            elif st.tag in ("Ist_Store", "Ist_StoreG"):
                mem = "store"
            elif st.tag == "Ist_LoadG" and mem is None:
                mem = "load"
            elif st.tag == "Ist_Exit":
                exits = True
            elif st.tag in ("Ist_PutI", "Ist_Dirty", "Ist_CAS", "Ist_LLSC"):
                return None
        for t, (got, before) in gets.items():
            reads |= used[t] - before
        freads, fwrites, fchanges = self.arch.flag_effects(irsb)
        return Effects(frozenset(reads | freads), frozenset(writes | fwrites),
                       frozenset(writes | fchanges), mem, exits)

    def _bytes(self, off, n):
        """The bytes of registers from VEX offset off to off + n, but those
        of IGNORED registers."""
        return {b for b in range(off, off + n)
                if (r := self.arch.base.get(b)) and r[0] not in IGNORED}

    @functools.cache  # noqa: B019
    def units(self, names):
        """The units of the registers in names (canonical names, or names
        of parts of registers such as al): their bytes."""
        return frozenset().union(*(self.arch.bytes_of.get(n, ())
                                   for n in names))

    def names(self, units):
        """The canonical names of the registers that units has bytes of."""
        return {self.arch.base[u][0] for u in units if isinstance(u, int)}

    def successors(self, a):
        """(kind, next addresses): kind is "next", "call" (returns to the
        next instruction), "return", "tail" (a jump to a function) or
        "unknown" (an indirect jump, or code that cannot be decoded)."""
        i = self.insn(a)
        if i is None:
            return "unknown", []
        if self.arch.is_nop(i):
            return "next", [a + i.size]
        t = self.arch.jump_target(i)
        if t is not None:
            return ("tail", []) if t in self.func_starts else ("next", [t])
        return self.arch.flow(i)

    def live(self, start, regs, callee=0, unread=frozenset(),
             calls=True):
        """True if some unit in regs (see effects()) may be read on a path
        from start before it is written (or if that cannot be ruled out).
        callee > 0:
        start is a called function's entry and only its own reads count
        (what happens after it returns is the caller's business).
        unread: units that a return does not read, nor a call (its callee
        outside the file) unless calls."""
        work, seen = [(start, frozenset(regs))], set()
        while work:
            a, pending = work.pop()
            if (a, pending) in seen:
                continue
            seen.add((a, pending))
            if len(seen) > self.limit:
                return True
            eff = self.effects(a, self.bytes_at(a))
            if eff is None:
                return True
            if pending & eff.reads:
                return True
            kind, succ = self.successors(a)
            if kind == "unknown":
                return True
            if kind in ("call", "tail") and self._call_reads(
                    a, pending, callee, unread, calls):
                return True
            if kind in ("return", "tail"):
                if not callee and pending & (self.units(
                        self.arch.ret_reads) - unread):
                    return True
                continue
            # After a call every pending register may still hold its value.
            pending = pending - eff.writes
            if pending:
                work.extend((n, pending) for n in succ)
        return False

    def _call_reads(self, a, pending, callee, unread=frozenset(),
                    calls=True):
        """Whether the call or tail jump at a may read a pending register
        (unread, calls: see live)."""
        i = self.insn(a)
        target = self.arch.jump_target(i)
        if target is None:
            target = self.arch.call_target(i)
        if target in self.local_funcs and callee < self.depth:
            return self.live(target, pending, callee + 1, unread, calls)
        if not calls:
            pending = pending - unread
        reads = self.arch.call_reads
        if target in self.prototypes:
            # A standard library function: its prototype (ASSUMPTIONS).
            reads = self.arch.prototype_reads(self.prototypes[target])
        reads = self.units(reads)
        by_def = pending & self.units(self.arch.by_definition)
        if (target in self.plt_local and by_def and callee < self.depth
                and not self.live(self.plt_local[target], by_def,
                                  callee + 1)):
            # The definition shows the prototype, and an interposed
            # definition has the same one (ASSUMPTIONS). The other
            # registers stay as the calling convention says.
            reads = reads - by_def
        return bool(pending & reads)

    def dead_path(self, start, join, entry=None, loads=None, limit=16,
                  known=None):
        """If the instructions from start reach join through nops,
        unconditional jumps and instructions that only write registers
        (Arch.pure, and loads that cannot fault), the units they change
        (see effects()); else None. entry: the propagation prover's register values
        at start; loads: its {load symbol: (constant address, size)};
        known: instead of both, the values at start that entries() gives
        (for a file loaded anywhere)."""
        # register -> ("const", c), ("abs", c) or ("object", size)
        vals = dict(known or {})
        for name, v in ({} if known is not None else entry or {}).items():
            r = self.arch.canon.get(name)
            if r not in self.arch.gpr:
                continue
            if not v.symbolic:
                vals[r] = ("abs", v.concrete_value)
            elif v.op == "BVS" and loads and v.args[0] in loads:
                addr, n = loads[v.args[0]]
                if n == 8 and addr in self.got and not self.pic:
                    vals[r] = ("object", self.got[addr])
        step = self._step
        a, writes = start, set()
        for _ in range(limit):
            if a == join:
                return frozenset(writes)
            i = self.insn(a)
            if i is None:
                return None
            if self.arch.is_nop(i):
                a += i.size
                continue
            t = self.arch.jump_target(i)
            if t is not None:
                if t in self.func_starts:
                    return None
                a = t
                continue
            eff = self.effects(a, self.bytes_at(a))
            if eff is None:
                return None
            changed = self.names(eff.changes)
            if (eff.exits or eff.mem == "store" or self.arch.sp in changed
                    or (self.arch.lr and self.arch.lr in changed)):
                return None
            v = step(i, eff, vals)
            if v is False:
                return None
            for r in changed:
                vals.pop(r, None)
            if v is not None:
                vals[v[0]] = v[1]
            writes |= eff.changes
            a += i.size
        return None

    @property
    def _step(self):
        return (self._step_arm64 if self.arch.angr_name == "AARCH64"
                else self._step_amd64)

    def entries(self, graph):
        """{block address: {register: ("const", address) or ("object",
        size)}}: the values a skipped side may build on at the start of a
        block, from a forward pass over graph with the steps of dead_path:
        addresses the code made from its own address, and pointers loaded
        from a GOT slot. A register is kept where every way in agrees; a
        call keeps the callee-saved ones; a root has none. Each holds on
        every way into its block, wherever the file is loaded."""
        g, step = graph, self._step
        model = g.cfg.model.graph
        out, entry, work = {}, {}, []
        for n in model.nodes:
            if n.addr in g.live and n.block and n.addr in g.roots:
                entry[n.addr] = {}
                work.append(n)
        seen = {n.addr for n in work}
        while work:
            n = work.pop()
            seen.discard(n.addr)
            vals = dict(entry[n.addr])
            for a in n.instruction_addrs:
                i = self.insn(a)
                eff = None if i is None else self.effects(a, self.bytes_at(a))
                if eff is None:
                    vals = {}
                    continue
                v = step(i, eff, vals)
                for r in self.names(eff.changes):
                    vals.pop(r, None)
                if v:
                    vals[v[0]] = v[1]
            for m, kind in g.cfg.model.get_successors_and_jumpkinds(
                    n, excluding_fakeret=False):
                if (m.addr not in g.live or m.addr in g.roots
                        or (n.addr, m.addr) in g.dead or not m.block):
                    continue
                if kind == "Ijk_Boring":
                    inc = vals
                elif kind == "Ijk_FakeRet":
                    inc = {r: v for r, v in vals.items()
                           if r in self.arch.callee_saved}
                else:
                    continue
                cur = entry.get(m.addr)
                new = (dict(inc) if cur is None else
                       {r: v for r, v in cur.items() if inc.get(r) == v})
                if new != cur:
                    entry[m.addr] = new
                    if m.addr not in seen:
                        work.append(m)
                        seen.add(m.addr)
        for a, vals in entry.items():
            out[a] = {r: v for r, v in vals.items() if v[0] != "abs"}
        return out

    def _check(self, base, disp, size, dest):
        """False if a load of size bytes at base + disp may fault; else
        (dest, value) if it reads a GOT slot into the 64-bit register dest,
        else None. base: ("const", address), ("abs", address), an
        immediate, which is in the file only if the file is not loaded
        anywhere, or ("object", size)."""
        if base is None or (base[0] == "abs" and self.pic):
            return False
        if base[0] in ("const", "abs"):
            lo = base[1] + disp
            if not any(s <= lo and lo + size <= e for s, e in self.segments):
                return False
            if size == 8 and dest and lo in self.got:
                return dest, ("object", self.got[lo])
            return None
        if not 0 <= disp <= base[1] - size:  # inside the object
            return False
        return None

    # ARM64

    def _step_arm64(self, i, eff, vals):
        """False if i is not allowed in a skipped side; else the
        (register, value) it gives, if known."""
        if i.mnemonic in self.arch.LOADS:
            if eff.mem != "load":
                return False
            return self._load_arm64(i, vals)
        if i.mnemonic in self.arch.pure:
            if eff.mem is not None:
                return False
            return self._value_arm64(i, vals)
        return False

    def _value_arm64(self, i, vals):
        from capstone.arm64 import ARM64_OP_IMM, ARM64_OP_REG
        reg = self.arch.register
        ops = i.operands
        m = i.mnemonic
        if m in ("adrp", "adr") and len(ops) == 2:
            return reg(i.reg_name(ops[0].reg)), ("const", ops[1].imm)
        if (m == "add" and len(ops) == 3 and ops[2].type == ARM64_OP_IMM
                and ops[2].shift.value == 0):
            base = vals.get(reg(i.reg_name(ops[1].reg)))
            if base and base[0] in ("const", "abs"):
                return (reg(i.reg_name(ops[0].reg)),
                        (base[0], base[1] + ops[2].imm))
        if m == "mov" and len(ops) == 2 and ops[1].type == ARM64_OP_REG:
            d = reg(i.reg_name(ops[0].reg))
            src = reg(i.reg_name(ops[1].reg))
            if (d in self.arch.gpr and src in vals
                    and i.reg_name(ops[0].reg)[0] == "x"):
                return d, vals[src]
        return None

    def _load_arm64(self, i, vals):
        from capstone.arm64 import ARM64_OP_IMM, ARM64_OP_MEM
        reg = self.arch.register
        ops = i.operands
        if len(ops) != 2 or getattr(i, "writeback", False):
            return False
        dest = i.reg_name(ops[0].reg)
        d = reg(dest)
        if d not in self.arch.gpr:
            return False  # only general registers
        size = self.arch.LOADS[i.mnemonic] or (8 if dest[0] == "x" else 4)
        mem = ops[1]
        if mem.type == ARM64_OP_IMM:  # literal: ldr x0, label
            base, disp = ("const", mem.imm), 0
        elif mem.type == ARM64_OP_MEM and not mem.mem.index:
            base = vals.get(reg(i.reg_name(mem.mem.base)))
            disp = mem.mem.disp
        else:
            return False
        return self._check(base, disp, size, d if dest[0] == "x" else None)

    # x86-64

    def _step_amd64(self, i, eff, vals):
        """As _step_arm64. A memory operand of a pure instruction (but lea)
        is a load, allowed where it cannot fault."""
        from capstone.x86 import X86_OP_IMM, X86_OP_MEM, X86_OP_REG
        if i.mnemonic not in self.arch.pure:
            return False
        reg = self.arch.register
        ops = i.operands
        mems = [op for op in ops if op.type == X86_OP_MEM]
        if i.mnemonic == "lea":
            m = mems[0].mem
            if (i.reg_name(m.base) == "rip" and not m.index
                    and ops[0].size == 8):
                return (reg(i.reg_name(ops[0].reg)),
                        ("const", i.address + i.size + m.disp))
            return None
        if eff.mem is None:
            if mems:
                return False  # a memory operand VEX does not read
            if (i.mnemonic == "mov" and len(ops) == 2
                    and ops[0].type == ops[1].type == X86_OP_REG
                    and ops[0].size == ops[1].size == 8):
                src = reg(i.reg_name(ops[1].reg))
                if src in vals:
                    return reg(i.reg_name(ops[0].reg)), vals[src]
            if (i.mnemonic in ("mov", "movabs") and len(ops) == 2
                    and ops[0].type == X86_OP_REG and ops[0].size == 8
                    and ops[1].type == X86_OP_IMM):
                return (reg(i.reg_name(ops[0].reg)),
                        ("abs", ops[1].imm & (2**64 - 1)))
            return None
        if eff.mem != "load" or len(mems) != 1:
            return False
        op = mems[0]
        m = op.mem
        if m.segment or m.index:
            return False
        base_name = i.reg_name(m.base) if m.base else None
        if base_name == "rip":
            base = ("const", i.address + i.size)
        elif base_name is None:
            base = ("abs", 0)
        else:
            base = vals.get(reg(base_name))
        dest = None
        if (i.mnemonic == "mov" and ops[0].type == X86_OP_REG
                and ops[0].size == 8):
            dest = reg(i.reg_name(ops[0].reg))
        return self._check(base, m.disp, op.size, dest)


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
        if (sym is None
                or not kind.endswith(("GLOB_DAT", "ABS64", "X86_64_64"))
                or sym.is_import or not sym.size
                or sym.type.name != "TYPE_OBJECT"):
            continue
        out[r.rebased_addr] = sym.size
    return out
