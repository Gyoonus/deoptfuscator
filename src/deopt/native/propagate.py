"""Propagation prover: symbolic register values carried over the CFG.

Every live block entry gets, for each register, either one expression that
holds on every live way in, or a fresh symbol phi_<block>_<reg> (fphi_ if
one of the values may be an address in the function's stack frame). So
does every stack slot (stack.py): memory at a known offset from the stack
pointer at the function's start, while the frame's addresses stay in the
function. Other memory loads give symbols ld_<insn>_<n> (fld_ if the value
may be an address in the frame), and other stores are dropped; but a load
of bytes the program cannot write, at an address the code made from its
own, gives the one symbol rom_<address>_<n> of those bytes wherever it
runs (fixed_load, jumps.StaticMemory.fixed), as they hold one value while
the code runs. A symbol made at a block names the value of that block's
latest execution, so on entry to the block any value that mentions one of
its symbols is replaced by a phi (it would be a copy from an earlier
execution); a rom_ symbol is made at no block. The branch at
the end of a block is constant if its guard over these expressions is
valid or unsatisfiable; no path condition is used, so the result holds on
every path.

A register may also have a set of values at a block's entry (at most
VALUES): the values it takes on every way in, where the solver lists
them on each, under the sets of the block the way comes from and the
guard of its exit. A merge takes the union of its ways' sets, and a way
whose values are not listed (an unknown, too many, a solver out of time)
leaves none. A register whose set has one value is that constant. The
queries at a block assume its sets (assumptions()): a dispatcher whose
cases end in one merged block still knows the state there.

A register also has the bits it holds on every way into a block
(bits): those that each way's value has (bits.py, as LLVM's known bits),
from the bits of the phis it names at their blocks and of the loads of
bytes of private data that keep some bits (jumps.StaticMemory.kept,
private.py: whatever execution of the load the symbol names, it read
them), joined over the ways in: the bits on which they all agree. They
are a greatest fixed point like the values: the first way in gives its
bits, a later one takes away those it does not hold, and the block runs
again. The flags' thunk has none (a merge rebuilds it, _known_op, and
its bits would be those of another operation). The queries at a block
assume the bits that its registers' expressions do not give by
themselves (assumptions()): a counter carried in a register through a
loop that keeps its parity is still known to be even at a branch in the
loop.

Each block entry also lists the bytes read on every way in since the
last call (read: address expression and size; note_read, read_covers):
a load that has run did not fault, and the same bytes stay mapped until
the code calls something or makes a system call, which may unmap them
(other threads, and a signal handler that resumes past a fault, are not
modelled, as everywhere in the provers). The list is the intersection of
its ways' lists, empty at a root and after a call or a system call. So
it names no symbol of an execution that a later one replaced: the list
at a block is part of that of the first way in, made before the block
ever ran, so it names none of the block's own symbols (ld_ of its loads,
its phis), and a read of the block's last execution is in the list
after it only if that execution made it.

An exit whose guard is false for the values at its block's
entry passes nothing on, as in conditional constant propagation: a block
that only such exits enter gets no values (none of its branches is
proven), and a dispatcher that only one way still enters, with one state,
does not get the states of the cases that way never reaches. A block runs
again whenever its entry changes, and its exits are then looked at again.

This proves predicates whose inputs are computed blocks earlier and carried
through loops that do not change them, which bounded paths cannot reach.
"""

import collections

from angr import claripy

from . import bits as kbits
from .arch import arch_of
from .common import (
    BASE,
    blank_state,
    code_address,
    feasible_sides,
    may_hold,
    new_solver,
    rebase,
    registers,
    same,
    select_condition,
    solutions,
    successors,
)
from .stack import Frames

TOP = object()
MAX_DEPTH = 48  # larger expressions become a phi
VALUES = 16  # the most values a register's set at a block entry holds
# The flags' thunk is rebuilt at a merge (_known_op): no set.
THUNK = ("cc_op", "cc_dep1", "cc_dep2", "cc_ndep")


def _read_key(address, n):
    """The key of a read of n bytes at address, as same() compares."""
    return (address.hash(), frozenset(address.variables), address.depth, n)


def note_read(s, n, address):
    """Record in s.globals["read"] (if s keeps one) that the n bytes at
    address were read: the load ran, so it did not fault. Not a guarded
    load, which may not run."""
    read = s.globals.get("read")
    if read is None:
        return
    cond = s.inspect.attrs.mem_read_condition
    if cond is not None and not (cond.concrete and cond.is_true()):
        return
    key = _read_key(address, n)
    if key not in read:
        s.globals["read"] = {**read, key: (address, n)}


def read_covers(read, address, n):
    """Whether the n bytes at address are among those read ({key:
    (address, size)}): at an offset from a read's address that is the
    same for every value of their symbols (the solver lists one), inside
    its bytes."""
    for a, m in read.values():
        if a.variables != address.variables:
            continue
        if same(a, address):
            off = 0
        else:
            got = solutions(new_solver(), address - a, 2)
            if not got or len(got) != 1:
                continue  # not one offset, or out of time
            off = got[0]
            if off >= 1 << (address.size() - 1):
                off -= 1 << address.size()
        if 0 <= off and off + n <= m:
            return True
    return False


def fixed_load(proj, graph, n, address):
    """The one symbol of the n bytes at address, where the code computed
    it from its own (common.rebase), if the program cannot write them
    (jumps.StaticMemory.fixed); else None."""
    memory = getattr(graph, "memory", None)
    here = rebase(proj, address)
    if memory is None or here is None or here.symbolic:
        return None
    return memory.fixed(here.concrete_value, n)


class Propagator:
    def __init__(self, proj, graph, libc=None):
        """libc: {PLT stub: name} of the standard functions under the
        assumption of libc.py (stack.py, Frames.after_call), if made."""
        self.proj, self.g = proj, graph
        self.regs = registers(proj.arch)
        self.reg = {r.name: r for r in self.regs}
        self.arch = arch_of(proj)
        self.sp = proj.arch.register_names[proj.arch.sp_offset]
        self.entry = {}  # block address -> {register: expression}
        # block address -> {register: frozenset of its values, or None}
        self.sets = {}
        # block address -> {register: its known bits on every way in, as
        # bits.py gives them}
        self.bits = {}
        # block address -> {key: (address, size)}: the bytes read on every
        # way in since the last call (note_read).
        self.read = {}
        self.steps = 0
        self.consts = {}  # expression hash -> its only value, or None
        self.errors = collections.Counter()  # blocks angr could not run
        self.load_address = {}  # ld_ symbol -> the constant address read
        # Stack slots (stack.py) on entry to each block, and whether the
        # frame may have escaped.
        self.frames = Frames(self.sp, self.arch.callee_saved,
                             self.arch.ret_sp, self.arch.red_zone, libc,
                             self.arch.args, self.arch.result)
        # Functions (their starts) whose return may not go to the
        # instruction after their call: see moved_returns.
        self.ret_moved = set()
        self.slots = {}
        self.escaped = {}
        # Blocks where a frame starts: function starts entered with a new
        # frame (the target of a call, or a function symbol).
        obj = proj.loader.main_object
        calls = {m.addr for n, m, d in graph.cfg.model.graph.edges(data=True)
                 if d.get("jumpkind") == "Ijk_Call"}
        symbols = {sym.rebased_addr for sym in obj.symbols
                   if sym.is_function and sym.rebased_addr}
        self.frame_starts = {a for a in graph.func_starts
                             if (a in calls or a in symbols)
                             and a not in graph.unsafe
                             and not graph.jumped_into(a)}

    def _fold(self, v):
        """v, or the constant it equals for every assignment. Two paths
        often compute the same constant from different loads (an opaque
        predicate repeated); as expressions they differ, as constants
        they merge."""
        if v.concrete or v.op == "BVS" or v.depth > MAX_DEPTH:
            return v
        key = (v.hash(), v.variables, v.depth)  # as same() compares
        if key not in self.consts:
            vals = solutions(new_solver(), v, 2)  # None: out of time
            self.consts[key] = vals[0] if vals and len(vals) == 1 else None
        c = self.consts[key]
        return v if c is None else claripy.BVV(c, v.size())

    def _phi(self, addr, reg, derived=False):
        prefix = "fphi_" if derived else "phi_"
        return claripy.BVS(f"{prefix}{addr:x}_{reg.name}", reg.size * 8,
                           explicit_name=True)

    def _known_op(self, addr, vals):
        """Unknown flags as the thunk COPY (0 on ARM64 and x86-64) of an
        unknown cc_dep1, not as a symbolic cc_op: the same flag states, and
        angr's x86 flag helpers fail on a symbolic cc_op."""
        if vals["cc_op"].symbolic:
            vals["cc_op"] = claripy.BVV(0, 64)
            vals["cc_dep1"] = self._phi(addr, self.reg["cc_dep1"])
        return vals

    def _loads(self):
        """A load_symbol for one execution of a block: a stack slot's
        value, or a symbol; the n-th load of an instruction is
        ld_<insn>_<n> (ldp loads twice), but a load of bytes the program
        cannot write gives their one symbol (fixed_load). Constant
        addresses in the file (common.rebase) are recorded in
        load_address."""
        counts = {}

        def load(s, n, address):
            ins = s.scratch.ins_addr
            k = counts.get(ins, 0)
            counts[ins] = k + 1

            def symbol(prefix):
                name = f"{prefix}{ins:x}_{k}"
                # The symbol names the value of the latest execution, so
                # its address is the one of the latest step: an earlier
                # one may have read a constant address that a later way
                # into the block changed.
                for other in ("ld_", "fld_"):
                    self.load_address.pop(f"{other}{ins:x}_{k}", None)
                here = rebase(self.proj, address)
                if here is not None and not here.symbolic:
                    self.load_address[name] = (here.concrete_value, n)
                return claripy.BVS(name, n * 8, explicit_name=True)
            note_read(s, n, address)
            v = fixed_load(self.proj, self.g, n, address)
            if v is not None:
                self.load_address[v.args[0]] = (
                    rebase(self.proj, address).concrete_value, n)
                return v
            return self.frames.load(s, n, address, symbol)
        return load

    @staticmethod
    def _made_at(node):
        lo, hi = node.addr, node.addr + node.size
        tags = (f"phi_{node.addr:x}_", f"fphi_{node.addr:x}_")

        def made_here(v):
            for name in v.variables:
                if name.startswith(tags):
                    return True
                if (name.startswith(("ld_", "fld_"))
                        and lo <= int(name.split("_")[1], 16) < hi):
                    return True
            return False
        return made_here

    def _step(self, node, insns=None):
        """The successors of node's entry state after insns instructions
        (default: the block); None if angr could not run them."""
        self.steps += 1
        st = blank_state(self.proj, node.addr, self.entry[node.addr],
                         self._loads(), self.frames.store,
                         self.frames.below_sp)
        Frames.start(st, self.slots[node.addr], self.escaped[node.addr])
        st.globals["read"] = self.read.get(node.addr, {})
        if insns == 0:
            return st
        try:
            return successors(self.proj, st,
                              num_inst=insns or len(node.instruction_addrs))
        except Exception as e:  # noqa: BLE001  angr could not model the code
            self.errors[f"{type(e).__module__}.{type(e).__name__}"] += 1
            return None

    def assumptions(self, addr):
        """What the sets at the entry of the block at addr say: each
        register there whose value is not a constant is one of its set (a
        list of conditions; empty if none, or if addr was not analysed)."""
        entry, sets = self.entry.get(addr), self.sets.get(addr)
        if entry is None:
            return []
        out = []
        for name, vs in (sets or {}).items():
            v = entry[name]
            if vs is not None and not v.concrete:
                out.append(claripy.Or(*(v == claripy.BVV(c, v.size())
                                        for c in sorted(vs))))
        for name, kb in self.bits.get(addr, {}).items():
            v = entry[name]
            # Only bits that the expression alone does not give.
            if (kb[0] and not v.concrete
                    and kb[0] & ~kbits.known(v, {})[0]):
                out.append(kbits.condition(kb, v))
        return out

    def _finite(self, addr):
        """The symbols of the registers that the sets at the entry of the
        block at addr list (each holds one of a few values there)."""
        entry, sets = self.entry.get(addr), self.sets.get(addr)
        out = set()
        for name, vs in (sets or {}).items():
            if vs is not None and entry is not None:
                out |= entry[name].variables
        return out

    def known_bits(self, v):
        """The known bits of v, an expression at a block entry or exit:
        those of the phis it names at their blocks (bits.py)."""
        return kbits.known(v, _PhiBits(self))

    def _narrow(self, vals, assume, guard, finite):
        """The set of each register's values on an exit whose guard is
        guard, from a block whose sets and bits say assume: {register:
        frozenset, or None if not listed}. Only a register whose symbols
        the sets name (finite: their symbols) is listed: the bits leave
        too many values to list, and the solver would list them at every
        exit of every block a counter flows through. A register with one
        value is made that constant in vals."""
        known = finite
        solver, sets = None, {}
        for name, v in vals.items():
            if v.concrete:
                sets[name] = frozenset((v.concrete_value,))
                continue
            sets[name] = None
            if name in THUNK or not v.variables or not v.variables <= known:
                continue
            if solver is None:
                solver = new_solver([*assume, guard])
            got = solutions(solver, v, VALUES + 1)
            if got is None or not got or len(got) > VALUES:
                continue
            sets[name] = frozenset(got)
            if len(got) == 1:
                vals[name] = claripy.BVV(got[0], v.size())
        return sets

    def _merge(self, node, incoming, slots, escaped, sets=None, read=None):
        """Merge incoming {register: expression or TOP}, their sets
        ({register: frozenset or None}; None: only the constants are
        known), stack slots and the bytes read ({key: (address, size)};
        None: none) into the entry of node. True if the entry changed."""
        made_here = self._made_at(node)
        read = read or {}
        if node.addr in self.entry:  # what every way in read
            read = {k: v for k, v in self.read[node.addr].items() if k in read}
        derived = self.frames.derived
        cur = self.entry.get(node.addr)
        cur_sets = self.sets.get(node.addr) or {}
        cur_bits = self.bits.get(node.addr, {})
        new, new_sets, new_bits = {}, {}, {}
        env = _PhiBits(self)
        for r in self.regs:
            v = incoming[r.name]
            # The bits the register holds on this way in, and on every
            # way so far (the first way: its own).
            kb = (kbits.NONE if v is TOP or r.name in THUNK
                  else kbits.known(v, env))
            if cur is not None:
                kb = kbits.join(cur_bits.get(r.name, kbits.NONE), kb)
            if kb[0]:
                new_bits[r.name] = kb
            if v is TOP:
                vs = None
            elif sets is not None:
                vs = sets.get(r.name)
            else:
                vs = frozenset((v.concrete_value,)) if v.concrete else None
            if r.name in THUNK:
                vs = None
            if cur is None:
                ns = vs
            else:
                old = cur_sets.get(r.name)
                ns = None if old is None or vs is None else old | vs
                if ns is not None and len(ns) > VALUES:
                    ns = None
            if v is TOP or v.depth > MAX_DEPTH or made_here(v):
                v = self._phi(node.addr, r, v is not TOP and derived(v))
            if cur is not None and not same(cur[r.name], v):
                v = self._phi(node.addr, r,
                              derived(cur[r.name]) or derived(v))
            if ns is not None and len(ns) == 1:
                v = claripy.BVV(next(iter(ns)), r.size * 8)
            new[r.name], new_sets[r.name] = v, ns
        new = self._known_op(node.addr, new)
        # The stack pointer on this way in, were it merged here (stack.py).
        v = incoming[self.sp]
        self.frames.cover(f"fphi_{node.addr:x}_{self.sp}",
                          None if v is TOP else v)

        def phi(prefix, key, size, *ways):
            return self.frames.slot_phi(prefix, node.addr, key, size, *ways)
        escaped = escaped or (cur is not None and self.escaped[node.addr])
        new_slots = {}
        if not escaped:
            slots = {k: (phi("fphi_" if derived(v) else "phi_", k, v.size(), v)
                         if v.depth > MAX_DEPTH or made_here(v) else v)
                     for k, v in slots.items()}
            new_slots = (slots if cur is None
                         else self.frames.merge(self.slots[node.addr], slots,
                                                phi))
            if new_slots is None:
                escaped, new_slots = True, {}
        if (cur is not None and all(same(cur[k], new[k]) for k in new)
                and new_sets == cur_sets and new_bits == cur_bits
                and read.keys() == self.read[node.addr].keys()
                and escaped == self.escaped[node.addr]
                and new_slots.keys() == self.slots[node.addr].keys()
                and all(same(self.slots[node.addr][k], v)
                        for k, v in new_slots.items())):
            return False
        self.entry[node.addr] = new
        self.sets[node.addr] = new_sets
        self.bits[node.addr] = new_bits
        self.read[node.addr] = read
        self.slots[node.addr] = new_slots
        self.escaped[node.addr] = escaped
        return True

    def _check_return(self, node, s):
        """ARM64: a return (successor s of node) to an address the prover
        knows that is not the one in the link register at the start of the
        function (`add x30, x30, #4`, `adr x30, ...` before `ret`) moves
        the return. One it does not know (x30 loaded from a slot that was
        dropped) is left to the calling convention."""
        lr, start = self.arch.lr, node.function_address
        if lr is None or start not in self.frame_starts:
            return
        entry = f"phi_{start:x}_{lr}"
        t = s.regs.pc
        # (An address made from the code's own is the base plus one.)
        if t.symbolic and not t.variables <= {entry, BASE}:
            return
        if t.symbolic and same(t, claripy.BVS(entry, t.size(),
                                              explicit_name=True)):
            return
        self.ret_moved.add(start)

    def _callee(self, node, s):
        """The address of the function that the call ending node, with
        successor s, goes to; None if not one known."""
        pc = s.regs.pc
        insns = node.block.capstone.insns if node.block else ()
        if insns and self.arch.call_target(insns[-1].insn) is not None:
            return None if pc.symbolic else pc.concrete_value  # direct
        return code_address(self.proj, pc)

    @property
    def moved_returns(self):
        """The starts of the functions whose return may not go to the
        instruction after their call: on x86-64 they store into their
        return address (stack.py), on ARM64 they return to a known address
        other than the one in x30 at their start."""
        return self.ret_moved | {int(b.split("_")[1], 16)
                                 for b in self.frames.moved}

    def _out(self, s):
        """Register values, slots and whether the frame escaped, at the
        end of successor s."""
        self.frames.below_sp(s)
        vals = {r.name: self._fold(s.registers.load(r.name))
                for r in self.regs}
        slots = {k: self._fold(v) for k, v in s.globals["slots"].items()}
        return vals, slots, s.globals["escaped"]

    def solve(self):
        g = self.g
        work = []
        for n in g.cfg.model.graph.nodes:
            if n.addr in g.live and n.addr in g.roots and n.block:
                self.entry[n.addr] = self._known_op(
                    n.addr, {r.name: self._phi(n.addr, r) for r in self.regs})
                self.slots[n.addr] = {}
                self.read[n.addr] = {}
                # Other roots may be entered with addresses in the frame
                # anywhere.
                self.escaped[n.addr] = n.addr not in self.frame_starts
                if n.addr in self.frame_starts:
                    self.frames.bases.add(f"phi_{n.addr:x}_{self.sp}")
                work.append(n)
        queued = {n.addr for n in work}
        ran = {}
        while work:
            n = work.pop(0)
            queued.discard(n.addr)
            ran[n.addr] = n
            self.frames.reading = n.addr
            succs = self._step(n)
            out = {}
            # Targets of the block's exits that no execution takes: their
            # guard is false for the values at its entry, which hold on
            # every way in. Nothing flows to them along these exits, as in
            # conditional constant propagation: a dispatcher that only one
            # way still enters, with one state, does not pass the values
            # of its other cases on. When the entry changes, the block runs
            # again and its exits are looked at again.
            # The block's sets: an exit whose guard they make false is
            # not taken either.
            never, guards, reads = set(), {}, {}
            assume = self.assumptions(n.addr)
            finite = self._finite(n.addr)
            if succs is not None:
                exits = succs.all_successors
                for s in exits:
                    if s.history.jumpkind == "Ijk_Ret":
                        self._check_return(n, s)
                    elif s.history.jumpkind == "Ijk_Call":
                        out["call"] = (*self._out(s), self._callee(n, s))
                    elif s.history.jumpkind != "Ijk_Boring":
                        continue
                    elif not s.regs.pc.symbolic:
                        c, t = s.history.jump_guard, s.regs.pc.concrete_value
                        if c.is_false() or (
                                assume and not c.is_true()
                                and not may_hold(new_solver(assume), c)):
                            never.add(t)
                        else:
                            guards.setdefault(t, []).append(c)
                            out[t] = self._out(s)
                            # Two exits to one place: what both read.
                            r = s.globals.get("read", {})
                            reads[t] = ({k: v for k, v in reads[t].items()
                                         if k in r} if t in reads else r)
                    elif len(exits) == 1:
                        # An indirect jump: the same values wherever it
                        # goes.
                        out["jump"] = self._out(s)
                        reads["jump"] = s.globals.get("read", {})
            # The sets on each way out (two exits may go to one place).
            for t, gs in guards.items():
                vals, slots, escaped = out[t]
                c = gs[0] if len(gs) == 1 else claripy.Or(*gs)
                out[t] = (vals, slots, escaped,
                          self._narrow(vals, assume, c, finite))
            top = {r.name: TOP for r in self.regs}
            for m, kind in g.cfg.model.get_successors_and_jumpkinds(
                    n, excluding_fakeret=False):
                if (m.addr not in g.live or m.addr in g.roots
                        or (n.addr, m.addr) in g.dead or not m.block):
                    continue
                if kind == "Ijk_Boring":
                    # Another exit may go to the same place (a branch to
                    # the next instruction).
                    if m.addr in never and m.addr not in out:
                        continue
                    # Unknown if angr could not run the block.
                    inc, slots, escaped, *sets = (
                        out.get(m.addr) or out.get("jump") or (top, {}, True))
                    sets = sets[0] if sets else None
                    read = (reads.get(m.addr) if m.addr in out
                            else reads.get("jump"))
                elif kind == "Ijk_FakeRet":
                    vals, slots, escaped, target = out.get(
                        "call", (None, {}, True, None))
                    inc = {r.name: (vals[r.name] if vals and
                                    r.name in self.arch.callee_saved else TOP)
                           for r in self.regs}
                    if vals and self.arch.ret_sp:  # the return pops it
                        inc[self.sp] = self._fold(
                            vals[self.sp] + self.arch.ret_sp)
                    # The callee may unmap what was read.
                    sets, read = None, None
                    if vals is None:
                        escaped, slots = True, {}
                    else:
                        # The callee may write every slot (stack.py).
                        esc, slots, result, _ = self.frames.after_call(
                            vals, slots, target, m.addr)
                        escaped = escaped or esc
                        if result:
                            inc[self.arch.result] = claripy.BVS(
                                f"fld_{m.addr:x}_result", 64,
                                explicit_name=True)
                else:
                    continue
                if (self._merge(m, inc, slots, escaped, sets, read)
                        and m.addr not in queued):
                    work.append(m)
                    queued.add(m.addr)
            stale, self.frames.stale = self.frames.stale, set()
            for a in sorted(stale - queued):
                work.append(ran[a])
                queued.add(a)
        self.frames.reading = None

    def sides(self, node, target):
        """Feasible sides of node's branch, or None if not analysed."""
        if node.addr not in self.entry:
            return None
        succs = self._step(node)
        if succs is None:
            return None
        guard = None
        for s in succs.all_successors:
            if s.history.jumpkind != "Ijk_Boring" or s.regs.pc.symbolic:
                return None
            if s.regs.pc.concrete_value == target:
                guard = s.history.jump_guard
        if guard is None:
            return None
        return feasible_sides(guard, self.assumptions(node.addr))

    def select_sides(self, node, sel):
        """Whether the condition of the select sel (arch.Select) in node
        can hold (TAKEN) and can fail (NOT_TAKEN); None if not analysed."""
        if node.addr not in self.entry:
            return None
        st = self._step(node, node.instruction_addrs.index(sel.address))
        if st is None:
            return None
        try:
            if not hasattr(st, "regs"):  # successors of the instructions before
                st = st.all_successors
                if (len(st) != 1 or st[0].history.jumpkind != "Ijk_Boring"
                        or st[0].regs.pc.symbolic
                        or st[0].regs.pc.concrete_value != sel.address):
                    return None
                st = st[0]
            res = select_condition(self.proj, st, sel)
        except Exception as e:  # noqa: BLE001  angr could not model the code
            self.errors[f"{type(e).__module__}.{type(e).__name__}"] += 1
            return None
        return (None if res is None
                else feasible_sides(res[0], self.assumptions(node.addr)))


class _PhiBits:
    """An environment for bits.known: the known bits of the phis, by name
    (phi_<block>_<register>, fphi_ too), at their blocks' entries, and
    those of a load of bytes of private data that keep some bits
    (jumps.StaticMemory, private.py), whatever execution of the load the
    symbol names."""

    def __init__(self, prop):
        self.bits = prop.bits
        self.loads = prop.load_address
        self.memory = getattr(prop.g, "memory", None)

    def get(self, name):
        if name.startswith(("phi_", "fphi_")):
            _, addr, reg = name.split("_", 2)
            return self.bits.get(int(addr, 16), {}).get(reg)
        at = self.loads.get(name)
        if at is None or self.memory is None:
            return None
        return self.memory.kept(*at)
