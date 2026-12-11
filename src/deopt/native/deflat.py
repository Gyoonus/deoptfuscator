"""Deflattening: proven jump threading.

Control-flow flattening sends every block of a function through a
dispatcher: the block sets a state variable to a constant and jumps to
the dispatcher, which compares the state with the constant of each case
and jumps to the case that matches. A branch of the program becomes a
select of the next state (`csel` on ARM64, `cmov` on x86-64) before the
jump. thread_jumps() retargets a direct unconditional jump (`b D`,
`jmp D`, or a branch already proven always taken and patched into one)
at the end of block A to a later block B when, for every execution that
reaches the jump:

- the code from D reaches B through branches whose side is decided: from
  the register values and stack slots the propagation prover carried to
  A's entry (they hold on every way into A), and the relations between
  registers that hold there (relations.py), only one side is feasible;
- that code (A excluded) is made of instructions that only write
  registers (Arch.pure, nops, direct branches, and ARM64's loads of one
  register: no call, return, system call, division or barrier), or
  store one register into the frame (Arch.STORES); its loads and stores
  cannot fault: they access the function's frame, between the stack
  pointer (on x86-64, the 128 bytes of its red zone included) and the
  stack pointer at the function's start, and a store is at an offset
  known from that start; a load may also read bytes that were read on
  every way to the jump since the last call (the propagation's read,
  and A's own loads): that load did not fault, and nothing has unmapped
  them since;
- the registers and flags it changes are dead at B (liveness.py), and
  so are the bytes of the frame it stores (slots_dead); a register byte
  it writes that holds at B the value it holds at the jump, for every
  execution, is no change (a select of the state into the register
  that already holds it, before a return that reads it: _unchanged).
  The value at the jump is the propagation's, but a byte dead where A
  starts, not written in A, and that a rewrite made before in this pass
  may have left changed (a threaded jump: what its walk changed and did
  not find the same; any other rewrite: any byte) is unknown (_start):
  that rewrite may skip its write on a way to A.

The jump then goes where the execution went, minus code that has no
effect. Each jump is threaded as far as it can go: to the last block of
the walk where the changes are dead, once a conditional branch has been
decided on the way, or one proven constant before (a jump to a jump is
left as it is). The walk runs the blocks of the graph: a branch proven
in the same pass is nops now, which VEX runs on into the next block, so
a block VEX lifts is cut where another block of the graph starts
(_block), and the walk may end there.

A select that is not constant, in a block that ends with code the walk
can run, is threaded the same way twice: once with its condition true,
once false, from just after it. If both walks end somewhere, the select
and the rest of its block become a conditional branch on the select's
condition (`b.cond`, `jcc`, with the flags the select read) to the first
place and a jump to the second, nops before them where there is room
(they run and do nothing: no byte is left after the jump that nothing
runs, which a later pass would take for a way in, as a block with no
predecessor is one, with nothing known); what the
select wrote counts as changed, as it is no longer written. Selects are
threaded first: their block's jump is then part of them. Neither may go
into the bytes it rewrites (on x86-64 an instruction there may start
elsewhere afterwards).

Compilers merge blocks that end alike, so a select of the next state may
start a tail that several blocks jump to: its block is entered with a
state for each of them, and nothing in it is decided. The jump of each
of those blocks is then threaded through the select (thread_tail): the
jump and the instructions before it, as few as the room needs, become a
conditional branch and a jump as above. Those instructions run in the
walk like the code after the select: they must be pure and their
changes dead at both places. The branch tests the flags where it is put,
not where the select is, so the solver checks that it goes to the first
place exactly when the select would have moved its first operand.

Code built at -O0 keeps the state, and what the dispatcher computes
from it, in slots of the frame: the dispatcher stores. A byte the walk
stores is dead at B when, on every way from B, it is stored again before
anything may read it, or the function returns (slots_dead). That search
runs on the code before any threading, with the propagation's values at
each block: a threaded jump only skips stores whose bytes are dead, so
a byte dead before the threading stays dead after it. A byte is taken
as read where the frame may have escaped (any code may then read it),
but for an escape only by freeing the frame: slots that hold addresses
in the frame dropped as the stack pointer goes back to the frame's
start (on x86-64, past its red zone, so never there), after which every
byte of the frame is below the stack pointer and may change at any
time (stack.py, below_sp); by a load at an offset not known (but one
through an address with a bound, a merged stack pointer or slot, reads
only the bytes below the bound plus its size: stack.py), by a call (it may read its stack
arguments, in the caller's frame) unless the callee is a standard C
function whose arguments all fit in registers (libc.py), by a jump to a
function's start while the frame is still there, and by code the graph
does not know (a block an unknown jump may reach, a call to a function
that moves its return). A store counts as made on every way through its
block only if no instruction before it may leave the block: one with an
exit in VEX (a division traps when its divisor is 0) is let pass only
when, from the propagation's values at the block, no execution takes
the exit (a division by 2).

An indirect jump that the path prover lists with one target or two in
the file's code (Graph.targets: an entry of a table in read-only memory,
when the guards on every way in bound the index; obfuscators that hide
branches this way choose the entry with a flag) is rewritten the same
way (rewrite_indirect): the jump and as few instructions before it as
the room needs become those of them that are kept, moved up (on x86-64
a rip-relative operand is made to address what it did), then a jump to
the target, or a conditional branch to one target and a jump to the
other. The branch is on the flags (`b.cond`, `jcc`), or on ARM64 on a
register being zero or one of its bits (`cbz`, `tbz`). From the
propagation's values at the block, with what the file fixes about the
loads (the table), the solver checks that the branch goes to its target
exactly when the jump does, where the code runs (the target plus the
load base, common.py). The new code must make the same stores, in the
same order, and leave the same value in every register byte and flag
live where it goes; it drops no instruction that stores or may leave
the block, and no load that may fault (one at an address in the file
or in the frame above the stack pointer cannot). What is dropped and
found needed is kept, and the check runs again.

Built at -O2, flattened code keeps the state in a register, and the
compiler merges the ends of the cases: the walk from a case's jump may
meet a branch on the program's values, not on the state, before it
reaches the next case. Such a jump is rewritten where its walk forks
(rewrite_fork): the walk goes on along each side of the one branch with
two feasible sides, and each side ends somewhere as above (a decided
branch is needed before the fork or on one side at least: else the walk
only copies the branch). The jump and as few of the instructions before
it as the room needs (TRIES_FORK at most) become those of them that are
kept, then a conditional branch to the first side's place and a jump to
the other's, checked as rewrite_indirect checks its code: the branch
goes to the first place exactly when the walk takes the first side.
Besides the flags and registers as they are, the branch may test a
compare copied from the function (Arch.is_compare: cmp, cmn, tst, test,
of registers and an immediate), put in the new code before it; the flags
it writes must then be dead at both places. Only a compare whose flags,
where it is put, name a variable of the condition or of the guards is
tried with each branch form (_may_test, a limit of time). A block that
falls into the dispatcher, with no jump, is rewritten the same way, into
its kept instructions and a branch and a jump, or only a jump where the
walk does not fork: the bytes of the instructions dropped are the room.
On x86-64 the nops after a jump, up to the next block, are room too,
when nothing may enter them (_padding_end, _entered: no block starts
there, no address there is referenced or listed as a jump's target, and
no jump whose targets are not known may go there).

A walk stops at a load that may fault, as the jump would skip it: but
for one from a jump with no place to go short of the load (thread()),
or in rewrite_fork, the walk goes on past it, before any fork, and
notes it (_End.faults). The new code then makes those loads after the
instructions it keeps, in order, each with a copy of its instruction
(_copies: one that only loads, with no exit in VEX), and the check
(_indirect_same) finds that each copy loads as many bytes from the same
address as the walk's load, for every execution: the copy reads the
registers as they are where it is put, and a register that the walk
changes before its load gives another address. The flags and registers
a copy writes are dead where the new code goes, as the walk wrote them
too. A load on one side of the fork only is not copied (the new code
would make it on both ways): that side stops there. In the old and the
new code a load of bytes the program cannot write gives their one
symbol (propagate.fixed_load), so a kept load of a slot of the GOT and
the copy that loads through it read the same address. A register that
only a copy reads is not kept for it (TODO): such a copy is from
another address, and the jump stays.

Two rules keep a fork from taking a place a later pass would use
better; soundness needs neither. The decided branch a fork (or a
one-place rewrite) needs must still be a conditional branch in the code,
not one patched before: past a patched one the walk decides nothing the
code does not already decide, and the rewrite would only copy code, such
as a loop's test, into the jump's place. And while another pass is to
follow (defer_forks; PASSES in bcf.py), the forks of a function wait
for a pass that threads nothing else in it: the next pass may prove the
branches of a dispatcher that fewer places then fall into, and a plain
jump is put where the fork would have copied a test. A jump that waits is
left as it is: threaded short of its fork, it could not fork later.

A jump threaded before in the same pass may skip code that writes a
register byte or a flag dead at its new place; where new code goes, such
a byte need not hold the propagation's value. Each byte and flag dead
where the block of the new code starts, and that the block does not
write before it, holds a fresh symbol in the check of that code
(_unknown_dead): new code that reads one is not found to do what the old
did.

On ARM64 x18 is the platform register: a platform may reserve it (for a
shadow call stack), or it is a temporary register (Linux). Liveness
counts it as read at a return, so a walk that skips a write of it ends
nowhere. That read is not counted (_dead_at) when every execution that
reaches the walk's block entered the file at a root from which the
file's code does not read x18 before it writes it, calls and returns
not counted (_clobber_only): that code never gives back the value it was
entered with, so it returns with x18 as it last wrote it, or as it was
if it did not write it, and skipping some of those writes changes it at
a return only from one such value to another. A caller that relies on
x18 already gets from the original code a value it did not have; one
that does not reads nothing.

Nothing else changes: the dispatcher stays, for the jumps not threaded.
TODO: a shared tail whose block has no instruction to give up for the
room (on x86-64 a jcc and a jmp to far places take 11 bytes) is not
threaded. In most -O0 functions with a
dispatcher in the CTF files
(experiments/native_bcf/README.md), the frame escapes: an address in it
is passed to a call or stored outside it (a buffer to read into, an
array), and nothing in the frame is known after that.

The walk runs on the code as patched so far (the proven branches and
selects, and what was threaded before): each patch keeps the behaviour
of the code it is applied to, and the values of the registers the walk
reads (they are live at A's exit) are those of the code before it.
"""

import bisect
import functools
import types

from angr import claripy

from .arch import FLAGS
from .common import (
    blank_state,
    load_base,
    may_hold,
    new_solver,
    rebase,
    same,
    select_condition,
    successors,
)
from .propagate import fixed_load, read_covers
from .relations import Relations
from .stack import Frames

STEPS = 256  # blocks walked from the target of a jump (a limit of time)
LIMIT = 4096  # (block, bytes) pairs a search of slot liveness visits
TRIES = 3  # tails of a block tried for a branch on a shared select
TRIES_IND = 8  # tails of a block tried for an indirect jump
TRIES_FORK = 16  # instructions before a jump a fork may take (rewrite_fork)
LATE = 3  # queries of a search (_rewrite) out of the solver's time (time)
# Exits that end an execution with a signal: an alignment check (movaps)
# or a division by zero in the block of the jump. The executions that
# take them do not reach the jump.
FAULTS = frozenset({"Ijk_SigSEGV", "Ijk_SigBUS", "Ijk_SigFPE",
                    "Ijk_SigFPE_IntDiv", "Ijk_SigFPE_IntOvf", "Ijk_SigILL",
                    "Ijk_SigTRAP"})


class _Stop(Exception):
    """The walk cannot go on: the code is not pure, or its way not
    decided."""


class _Walked(Exception):
    """The walk from a fork's jump does not fork (rewrite_fork)."""


class _End(tuple):
    """Where a walk may end and the blocks it walked, (place, blocks);
    changed: the register bytes and flags it wrote that may not hold
    there what the old code leaves in them (all but those _unchanged
    finds); faults: the loads on the way that may fault, which new code
    must make (_copies), in order: (instruction, address, size, the fresh
    symbol the walk took for the bytes, or None for bytes the program
    cannot write, which have one symbol: propagate.fixed_load)."""

    def __new__(cls, pos, blocks, changed, faults=()):
        end = super().__new__(cls, (pos, blocks))
        end.changed = frozenset(changed)
        end.faults = tuple(faults)
        return end


def _shape(e):
    """A key that two expressions share only if they are structurally
    the same (common.same)."""
    return e.hash(), frozenset(e.variables), e.depth


class Threader:
    def __init__(self, proj, arch, graph, prop, lv, patches, tails):
        """prop: the propagation of the last round (its values hold on
        the code as patched); lv: the Liveness that has every patch in
        its code; patches: the proven patches, {address: record}; tails:
        the addresses a jump to is a tail call (function entries, PLT
        stubs)."""
        self.proj, self.arch, self.g = proj, arch, graph
        self.prop, self.lv, self.patches, self.tails = prop, lv, patches, tails
        self.frames = prop.frames
        obj = proj.loader.main_object
        self.obj = obj
        self.keys = sorted(lv.code)
        # The code before any threading, on which the liveness of stack
        # slots is found (slots_dead).
        self.code0 = dict(lv.code)
        self.keys0 = list(self.keys)
        self.nodes = {n.addr: n for n in graph.cfg.model.graph.nodes}
        self._summaries = {}
        self._asked, self._late = {}, 0
        self.steps = 0
        self.errors = {}
        # Why a walk that stored did not end where it could have: counts.
        self.slot_reasons = {}
        self.rel = Relations(proj, graph)
        self._starts = sorted(self.nodes)
        self._compare_cache = {}
        self._dead = {}  # (block, address) -> what is unknown (_unknown_dead)
        # Address -> the register bytes that may not hold there what the
        # old code leaves in them, after the rewrites made so far; whether
        # that may be any byte anywhere (_taint, _start).
        self._dirty, self._poison = {}, False
        sp = proj.arch.register_names[proj.arch.sp_offset]
        self._gprs = arch.gpr - {sp, "rsp"}
        self._gpr_units = frozenset(
            r.vex_offset + b for r in prop.regs if r.name in self._gprs
            for b in range(r.size))
        # The platform register, and the blocks some root that reads it
        # reaches (_clobber_only); whether the walk's node is not one.
        self._platform = lv.units(tuple(arch.platform))
        self._reads_platform = None
        self._free = False
        self._copyable = False  # thread()'s first walk met a load to copy

    def relations(self, addr):
        """What the relations at the entry of the block at addr
        (relations.py) and its sets (propagate.py) say of the
        propagation's values there, as one condition."""
        out = [*self.rel.holds(addr, self.prop.entry[addr]),
               *self.prop.assumptions(addr)]
        return claripy.And(*out) if out else claripy.true()

    # The code as patched.

    def code(self, addr, n, before=False):
        """n bytes from addr, with the patches applied (before: those
        made before the threading)."""
        try:
            data = bytearray(self.proj.loader.memory.load(addr, n))
        except KeyError:
            return b""
        keys, code = ((self.keys0, self.code0) if before
                      else (self.keys, self.lv.code))
        i = bisect.bisect_left(keys, addr)
        while i < len(keys) and keys[i] < addr + len(data):
            a = keys[i]
            c = code[a]
            data[a - addr:a - addr + len(c)] = c
            i += 1
        return bytes(data[:n])

    def _record(self, addr, code, places, skips=None):
        """Put code at addr into the code as patched; it goes to places.
        skips: the register bytes it may leave there with a value other
        than the old code's (a threaded jump's: _End.changed); None: any
        (_taint)."""
        for i in self.proj.arch.capstone.disasm(code, addr):
            if i.address not in self.lv.code:
                bisect.insort(self.keys, i.address)
            self.lv.code[i.address] = bytes(i.bytes)
        self._dead.clear()  # what is dead may change with the code
        units = self._gpr_units if skips is None else skips & self._gpr_units
        for t in places:
            self._taint(t, units)

    def _taint(self, start, units):
        """Note that the register bytes in units may not hold, from start
        on (until written), what the old code leaves in them (_dirty).
        They are dead there (a rewrite changes only what is dead where it
        goes, or what holds the same value), so they are dead wherever
        they flow before they are written. A return or a jump to a
        function ends the flow: the caller reads none of them (they would
        be live), a function's entry is a root (nothing is known there).
        A call does not: the callee keeps some registers. Where the code
        goes is not known (an indirect jump), every byte may be changed
        anywhere (_poison)."""
        work = [(start, frozenset(units))]
        while work and not self._poison:
            a, d = work.pop()
            have = self._dirty.get(a, frozenset())
            d = d - have
            if not d:
                continue
            self._dirty[a] = have | d
            eff = self.lv.effects(a, self.lv.bytes_at(a))
            kind, nxt = self.lv.successors(a)
            if eff is None or kind == "unknown":
                self._poison = True
                return
            if kind in ("return", "tail"):
                continue
            d = d - eff.writes
            work.extend((b, d) for b in nxt)

    # One execution of a block.

    def _safe_load(self, s, n, address):
        """Whether an n-byte load at address cannot fault: in the
        function's frame at or above the stack pointer, or in its red zone
        (x86-64; the ABI lets a function use it), or bytes read on every
        way here since the last call (s.globals["read"], if s keeps it:
        propagate.note_read). Not at a constant
        address: the file is loaded at address 0 here, so a constant
        inside its segments may be one the code computed from where it
        runs (adrp, lea rip) or one that is fixed (mov x10, #16), and
        only the first is in the file where it runs."""
        if not address.symbolic:
            return False
        if read_covers(s.globals.get("read", {}), address, n):
            return True
        loc = self.frames._locate(address)
        if loc is None or loc[1] + n > 0:
            return False
        top = self.frames.upper(s.regs.sp)
        return (top is not None and top[0] == loc[0]
                and loc[1] >= top[1] - self.arch.red_zone)

    def _walk_loads(self):
        """Loads for the walk: a stack slot's value, the one symbol of
        bytes the program cannot write (propagate.fixed_load), else a
        fresh symbol (its name made unique: one execution of the walk is
        not the one the propagation named). A load that may fault marks
        the state, or, where the walk may end in new code that makes it
        too (s.globals["copy"]: rewrite_fork), is noted in "faults". With
        copy None (thread()'s first walk, before any fork), it marks the
        state and notes that a walk with copies may go farther."""
        def load(s, n, address):
            fault = not self._safe_load(s, n, address)
            copy = s.globals.get("copy")
            if fault and not copy:
                s.globals["unsafe"] = True
                if copy is None:
                    self._copyable = True

            def symbol(prefix):
                return claripy.BVS(f"{prefix}walk", n * 8)
            v = fixed_load(self.proj, self.g, n, address)
            fresh = None
            if v is None:
                v = fresh = self.frames.load(s, n, address, symbol)
            if fault and copy:
                s.globals["faults"] = s.globals["faults"] + (
                    (s.scratch.ins_addr, address, n, fresh),)
            return v
        return load

    def _walk_store(self, s, address, data, n, condition):
        """A store of the walk: allowed into the function's frame at a
        known offset, at or above the stack pointer (or in its red zone),
        where it cannot fault, and not above the frame's start (the return
        address, the caller's frame), which outlives the function. It is
        recorded in the slots, and its bytes in "written": they must be
        dead where the walk ends (slots_dead, which also finds them live
        if the frame has escaped). Any other store marks the state."""
        frames = self.frames
        loc = frames._locate(address)
        top = frames.upper(s.regs.sp)
        if (loc is None or loc[1] + n > 0 or top is None
                or top[0] != loc[0]
                or loc[1] < top[1] - self.arch.red_zone):
            s.globals["unsafe"] = True
            return
        frames.store(s, address, data, n, condition)
        s.globals["written"] = s.globals["written"] | {
            (loc[0], loc[1] + k) for k in range(n)}

    def _run(self, st, addr, size=None, num=None, data=None, before=False):
        """The successors of st at addr over the patched bytes, or over
        data (one VEX block, or num instructions in size bytes)."""
        self.steps += 1
        data = data or self.code(addr, size or 400, before)
        if not data:
            raise _Stop("no code")
        kw = {"num_inst": num} if num else {}
        # The bytes run, for the instructions that use their own address
        # (common.blank_state).
        st.globals["code"] = (addr, bytes(data))
        try:
            return successors(self.proj, st, insn_bytes=data, **kw)
        except Exception as e:  # noqa: BLE001  angr could not model the code
            name = f"{type(e).__module__}.{type(e).__name__}"
            self.errors[name] = self.errors.get(name, 0) + 1
            raise _Stop("not lifted") from None

    def _exit(self, node, target):
        """The state at the end of node on its way to target, from the
        propagation's values at node's entry (node itself runs as the
        propagation runs it: its stores go to the slots)."""
        prop = self.prop
        st = blank_state(self.proj, node.addr, prop.entry[node.addr],
                         prop._loads(), self.frames.store,
                         self.frames.below_sp)
        Frames.start(st, prop.slots[node.addr], prop.escaped[node.addr])
        # What every way to node read, and its own loads (note_read).
        st.globals["read"] = prop.read.get(node.addr, {})
        # The node's bytes, not its count of instructions: a patch may
        # have made more of them (a cmov into a mov and a nop).
        succs = self._run(st, node.addr, node.size)
        out = []
        for s in succs.all_successors:
            if s.history.jump_guard.is_false() or s.history.jumpkind in FAULTS:
                continue  # an execution that does not reach the jump
            if (s.history.jumpkind != "Ijk_Boring" or s.regs.pc.symbolic
                    or s.regs.pc.concrete_value != target):
                raise _Stop("other exit")
            out.append(s)
        if len(out) != 1:
            raise _Stop("jump not lifted")
        st = self._restart(out[0], target)
        st.globals["start"] = self._start(st, node, node.addr + node.size)
        return st, claripy.And(self.relations(node.addr),
                               out[0].history.jump_guard)

    def _restart(self, s, addr):
        """A state at addr with the registers and slots of s, whose loads
        and stores are checked (_walk_loads, _walk_store), and the bytes
        of slots a walk to s stored ("written"), if s comes from one."""
        self.frames.below_sp(s)
        values = {r.name: s.registers.load(r.name) for r in self.prop.regs}
        st = blank_state(self.proj, addr, values, self._walk_loads(),
                         self._walk_store, self.frames.below_sp)
        Frames.start(st, s.globals["slots"], s.globals["escaped"])
        st.globals["unsafe"] = False
        st.globals["copy"], st.globals["faults"] = False, ()
        st.globals["written"] = s.globals.get("written", frozenset())
        st.globals["read"] = s.globals.get("read", {})
        return st

    def _block(self, addr):
        """The instructions of the VEX block at addr (patched), up to the
        next start of a block of the graph, with the units each changes;
        _Stop if one is not allowed in the walk. A branch proven in this
        pass may be nops now, which VEX runs on into the next block: the
        walk still stops at its start, where it may end."""
        irsb = self.proj.factory.block(addr, byte_string=self.code(addr, 400))
        insns = irsb.instruction_addrs
        if not insns:
            raise _Stop("no instruction")
        cut = next((k for k, a in enumerate(insns) if k and a in self.nodes),
                   None)
        if cut is not None:
            insns = insns[:cut]
        return insns, self._pure(insns)

    def _pure(self, insns):
        """The units the instructions at insns (addresses, patched code)
        change; _Stop if one is not allowed in the walk."""
        lv, arch = self.lv, self.arch
        changes = set()
        for a in insns:
            i = lv.insn(a)
            eff = lv.effects(a, lv.bytes_at(a))
            if i is None or eff is None:
                raise _Stop("not lifted")
            # Its loads and stores are checked as they run (_walk_loads,
            # _walk_store); a writeback changes a register like any write.
            if not (arch.jump_target(i) is not None or arch.is_cond(i)
                    or arch.is_nop(i) or i.mnemonic in arch.pure
                    or i.mnemonic in getattr(arch, "LOADS", ())
                    or i.mnemonic in arch.STORES):
                raise _Stop(f"{i.mnemonic} is not pure")
            changes |= eff.changes
        return frozenset(changes)

    @staticmethod
    def _feasible(succs, guards):
        """The successors some assignment allows, given the guards of the
        walk so far; _Stop if one leaves other than by a jump to a
        constant."""
        live = []
        for s in succs.all_successors:
            g = s.history.jump_guard
            if g.is_false():
                continue
            if s.history.jumpkind != "Ijk_Boring":
                raise _Stop(f"exit {s.history.jumpkind}")
            if s.regs.pc.symbolic:
                raise _Stop("jump to a value")
            if not g.is_true() and not may_hold(new_solver(guards), g):
                continue
            live.append(s)
        return live

    @classmethod
    def _decided(cls, succs, guards):
        """The one successor some assignment allows, given the guards of
        the walk so far; _Stop if there is not exactly one."""
        live = cls._feasible(succs, guards)
        if len(live) != 1:
            raise _Stop("both sides feasible" if live else "no way out")
        return live[0]

    def _fingerprint(self, st):
        regs = tuple(st.registers.load(r).hash() for r in sorted(self.arch.gpr))
        slots = tuple(sorted((k, v.hash())
                             for k, v in st.globals["slots"].items()))
        return regs, slots, st.globals["escaped"]

    # Liveness of stack slots, on the code before threading.

    def _summary(self, node):
        """What node does with its function's frame, from the
        propagation's values at its entry, on the code before threading:
        (escaped, unknown offset, [(kind, (frame, offset), bytes)], the
        targets of its calls, {target of a jump: the stack pointer
        there}, passed), kind "load", "below" (a load at an address with
        a bound, Frames.upper: at most offset, so it reads no byte at or
        above offset plus bytes) or "kill" (a store made on every way
        through node), in the order they run; or None if not known.
        escaped: the frame may have escaped at its entry or in it (another
        thread, a signal handler or a callee may read it through an
        address in it); unknown offset: a load reads the frame at an
        unknown offset; passed: an address in the frame is passed to a
        standard function that keeps none (stack.py, after_call). Each
        reads all of the frame."""
        if node.addr not in self._summaries:
            try:
                self._summaries[node.addr] = self._summarize(node)
            except _Stop:
                self._summaries[node.addr] = None
        return self._summaries[node.addr]

    def _summarize(self, node):
        prop, frames = self.prop, self.frames
        if node.addr not in prop.entry or not node.size:
            return None
        acc, escaped, unknown = [], [prop.escaped[node.addr]], [False]
        inner = prop._loads()

        def load(s, n, address):
            loc = frames._locate(address)
            if loc is not None:
                acc.append(("load", loc, n))
            elif frames.derived(address):
                top = frames.upper(address)
                if top is None:
                    unknown[0] = True
                else:
                    acc.append(("below", top, n))
            return inner(s, n, address)

        def store(s, address, data, n, condition):
            loc = frames._locate(address)
            if loc is not None and (condition is None or condition.is_true()):
                acc.append(("kill", loc, n))
            frames.store(s, address, data, n, condition)

        st = blank_state(self.proj, node.addr, prop.entry[node.addr], load,
                         store, frames.below_sp)
        Frames.start(st, prop.slots[node.addr], prop.escaped[node.addr])
        succs = self._run(st, node.addr, node.size, before=True)
        # An exit before the last instruction (a trap) leaves the stores
        # after it undone on that way: none counts, unless no execution
        # takes it (a division by a constant that is not 0).
        addrs = [i.address for i in self.proj.arch.capstone.disasm(
            self.code(node.addr, node.size, True), node.addr)]
        exits = False
        for a in addrs[:-1]:
            eff = self.lv.effects(a, self.code(a, self.arch.max_insn, True))
            if eff is None:
                exits = True
                break
            exits = exits or eff.exits
        if exits and self._may_exit(node, addrs):
            acc = [x for x in acc if x[0] == "load"]
        calls, jumps, passed = [], {}, False
        for s in succs.all_successors:
            if s.history.jump_guard.is_false() or s.history.jumpkind in FAULTS:
                continue
            # An escape only by freeing the frame (stack.py, below_sp)
            # leaves nothing of what the frame held before to read.
            escaped[0] = escaped[0] or (s.globals["escaped"]
                                        and not s.globals.get("freed"))
            pc = None if s.regs.pc.symbolic else s.regs.pc.concrete_value
            if s.history.jumpkind == "Ijk_Call":
                values = {r.name: s.registers.load(r.name)
                          for r in prop.regs}
                esc, _, _, given = frames.after_call(
                    values, s.globals["slots"], pc, 0)
                escaped[0] = escaped[0] or esc
                passed = passed or given
                calls.append(pc)
            elif s.history.jumpkind == "Ijk_Boring" and pc is not None:
                jumps[pc] = frames._locate(s.regs.sp)
        return escaped[0], unknown[0], acc, calls, jumps, passed

    def _may_exit(self, node, addrs):
        """Whether an execution of node (addrs: its instructions) may leave
        it before its last instruction, from the propagation's values at
        its entry: angr turns a trap's exit into a condition on the way
        on (a divisor not 0), which must then always hold."""
        if len(addrs) < 2:
            return False
        prop = self.prop
        st = blank_state(self.proj, node.addr, prop.entry[node.addr],
                         prop._loads(), self.frames.store,
                         self.frames.below_sp)
        Frames.start(st, prop.slots[node.addr], prop.escaped[node.addr])
        try:
            succs = self._run(st, node.addr, addrs[-1] - node.addr,
                              len(addrs) - 1, before=True)
        except _Stop:
            return True
        out = [s for s in succs.all_successors
               if not s.history.jump_guard.is_false()]
        if (len(out) != 1 or out[0].history.jumpkind != "Ijk_Boring"
                or out[0].regs.pc.symbolic
                or out[0].regs.pc.concrete_value != addrs[-1]):
            return True
        guard = out[0].history.jump_guard
        return not guard.is_true() and may_hold(
            new_solver(st.solver.constraints), claripy.Not(guard))

    def _no_stack_arguments(self, target):
        """Whether a call to target reads nothing of its caller's frame
        but through addresses passed to it (an escape): a standard
        function whose arguments all fit in registers (libc.py)."""
        n = self.lv.prototypes.get(target, False)
        return n is not None and n is not False and n <= len(self.arch.args)

    def slots_dead(self, start, written):
        """Whether the bytes written ({(frame, offset)}) of the stack are
        dead at start: on every way from it, on the code before
        threading, each is stored again before anything may read it, or
        the function returns. A call may read its stack arguments, which
        are in its caller's frame above the stack pointer: every byte,
        but for a standard function that takes none (and through an
        address in the frame, as anything may once the frame escapes).
        A jump to a function's start ends the frame if the stack pointer
        is back where it was at the start. Unknown code reads all."""
        if not written:
            return True
        bases = {b for b, _ in written}
        if len(bases) != 1:
            return False
        base = next(iter(bases))
        g, model = self.g, self.g.cfg.model
        work = [(start, frozenset(o for _, o in written))]
        seen = set()
        while work:
            a, pending = work.pop()
            if (a, pending) in seen:
                continue
            seen.add((a, pending))
            why = self._slot_step(a, pending, base, seen)
            if isinstance(why, str):
                self._count(why)
                return False
            node, pending = why
            if not pending:
                continue
            for m, kind in model.get_successors_and_jumpkinds(
                    node, excluding_fakeret=False):
                if (a, m.addr) in g.dead or m.addr not in g.live:
                    continue
                if kind == "Ijk_FakeRet":
                    work.append((m.addr, pending))
                elif kind == "Ijk_Boring":
                    if m.addr in self.tails:
                        sp = self._summary(node)[4].get(m.addr)
                        if sp != (base, 0):
                            self._count("tail call")
                            return False
                        continue  # the frame ends there
                    work.append((m.addr, pending))
                elif kind not in ("Ijk_Call", "Ijk_Ret"):
                    self._count(kind)
                    return False
        return True

    def _count(self, why):
        self.slot_reasons[why] = self.slot_reasons.get(why, 0) + 1

    def _slot_step(self, a, pending, base, seen):
        """The node at a and the bytes still pending after it, or why a
        byte may be read (a string)."""
        g = self.g
        node = self.nodes.get(a)
        if len(seen) > LIMIT:
            return "limit"
        # Code that a jump with unknown targets may reach, or whose own
        # jump or return goes where the graph does not say (none in a
        # function that has a jump to thread: _candidate). A block entered
        # from an unknown state starts with the frame escaped.
        if (node is None or a not in g.live or a in g.conflicted
                or g.unprovable(node) or not node.instruction_addrs
                or node.instruction_addrs[-1] in g.unresolved):
            return "unknown code"
        summ = self._summary(node)
        if summ is None:
            return "not run"
        escaped, unknown, acc, calls, _, passed = summ
        if any(t in g.moved_returns for t in calls):
            return "unknown code"
        if escaped:
            return "escaped"
        if unknown:
            return "unknown offset"
        for kind, (b, off), n in acc:
            if b != base:
                return "other frame"
            if kind == "below":
                if any(o < off + n for o in pending):
                    return "read below a bound"
                continue
            hit = {off + k for k in range(n)}
            if kind == "load" and hit & pending:
                return "read"
            if kind == "kill":
                pending = pending - hit
        # A call ends its block: it runs after the loads and stores above.
        if pending and passed:
            return "passed to a call"
        if pending and not all(self._no_stack_arguments(t) for t in calls):
            return "call"
        return node, pending

    def _clobber_only(self, node):
        """Whether every execution that reaches node entered the file at a
        root from which the file's own code does not read the platform
        register (Arch.platform: x18 on ARM64) before it writes it, calls
        and returns not counted. That code then never restores the value
        it was entered with, so it returns with x18 as it last wrote it,
        or as it was if it did not write it: skipping some of its writes
        (_dead_at) changes x18 at a return from one value the code wrote
        to another, or to the value it had. A caller that relies on x18
        (a platform that reserves it) gets from the original code already
        a value it did not have; one that does not (Linux, where x18 is a
        temporary register) reads nothing."""
        if not self._platform:
            return False
        if self._reads_platform is None:
            lv, g = self.lv, self.g
            graph = g.cfg.model.graph
            work = [n for n in graph.nodes if n.addr in g.roots
                    and lv.live(n.addr, self._platform,
                                unread=self._platform, calls=False)]
            seen = set()
            while work:
                n = work.pop()
                if n.addr not in seen:
                    seen.add(n.addr)
                    work.extend(graph.successors(n))
            self._reads_platform = seen
        return node.addr not in self._reads_platform

    def _may_end(self, pos, changed, st, guards=()):
        """Whether a walk at pos, from st, may end there: what it skipped
        wrote (changed, and the frame bytes st stored) is dead there, but
        the register bytes that hold there the value they hold where the
        new code is (_unchanged). None if not; else the units of changed
        but those."""
        if not self._dead_at(pos, changed):
            kept = self._unchanged(pos, st, changed, guards)
            changed = changed - kept
            if not kept or not self._dead_at(pos, changed):
                return None
        if not self.slots_dead(pos, st.globals["written"]):
            return None
        return changed

    def _start(self, st, node, p):
        """The general-purpose registers (but the stack pointer) at p in
        node, st's, as they are where new code at p leaves for the place
        a walk from there ends (the jump at the end of node, which writes
        none): a byte dead where node starts, not written in node before
        p, and that a rewrite made before in this pass may have left
        changed there (_dirty) is a fresh symbol. (A byte live where node
        starts holds the old code's value: a rewrite leaves a byte changed
        only where it is dead.)"""
        dead, _ = self._dead_units(node, p)
        dirty = (self._gpr_units if self._poison
                 else self._dirty.get(node.addr, frozenset()))
        out = {}
        for r in self.prop.regs:
            if r.name not in self._gprs:
                continue
            v = st.registers.load(r.name)
            units = dead.get(r.name, frozenset()) & dirty
            if units:
                v = claripy.Concat(*(
                    claripy.BVS(f"dead_{r.name}_{b}", 8)
                    if r.vex_offset + b in units else v[8 * b + 7:8 * b]
                    for b in reversed(range(v.size() // 8))))
            out[r.name] = v
        return out

    def _unchanged(self, pos, st, changed, guards):
        """The register bytes in changed that hold at pos, in st, the value
        they hold where the walk started (st.globals["start"], _start, if
        it was put there), for every execution the guards allow: the walk
        wrote them, but skipping its code leaves them as they would be (a
        select of the value a register already has)."""
        start = st.globals.get("start")
        if not start:
            return frozenset()
        out, solver = set(), None
        for r in self.prop.regs:
            vo = start.get(r.name)  # (only general-purpose ones: _start)
            if vo is None:
                continue
            units = {r.vex_offset + b for b in range(r.size)} & changed
            if not units:
                continue
            vn = st.registers.load(r.name)
            if same(vo, vn):
                out |= units
                continue
            live = None
            for u in sorted(units):
                b = u - r.vex_offset
                x, y = vo[8 * b + 7:8 * b], vn[8 * b + 7:8 * b]
                if same(x, y):
                    out.add(u)
                    continue
                if x.concrete and y.concrete:
                    continue  # two different numbers
                if live is None:  # no solver for a dead register
                    live = self.lv.live(pos, frozenset(units))
                if not live:
                    break
                if solver is None:
                    solver = new_solver(guards)
                if not may_hold(solver, x != y):
                    out.add(u)
        return frozenset(out)

    def _dead_at(self, pos, changed):
        """Whether the units in changed are dead at pos; in the platform
        register, but for its being read after a return, where the walk
        comes from a node of _clobber_only."""
        lv = self.lv
        plat = changed & self._platform
        if not (self._free and plat):
            return not lv.live(pos, changed)
        return (not lv.live(pos, changed - plat)
                and not lv.live(pos, plat, unread=self._platform))

    def thread(self, node, target):
        """Where the jump from node to target can go instead (an address),
        with the number of blocks skipped, or None if nowhere; and whether
        the walk goes on past a branch the values do not decide, each side
        to somewhere, or past a load that may fault (rewrite_fork then
        tries first: its new code makes the load)."""
        self._free = self._clobber_only(node)
        st, guard = self._exit(node, target)
        again = st.copy()
        # (A limit of time.) The walk with copies goes as the first walk
        # does up to a load that may fault before any fork: only once the
        # first stops at one is it walked.
        st.globals["copy"], self._copyable = None, False
        # What holds where the jump runs.
        guards = [] if guard.is_true() else [guard]
        best, fork, _ = self._fork_walk(st, target, guards, range(0))
        if best is None and fork is None and self._copyable:
            again.globals["copy"] = True
            best, fork, _ = self._fork_walk(again, target, guards, range(0))
            return None, best is not None or fork is not None
        return best, fork is not None

    def _walk(self, st, pos, guards, changed, avoid=range(0), decided=0,
              first=0, patched=True):
        """The farthest place the walk from st at pos reaches through
        decided branches and pure code, once one conditional branch is
        decided, where what it changed (from changed on) is dead: (address,
        blocks walked), or None. guards: what holds at pos; avoid: the
        addresses it may not end in (the bytes to be rewritten); decided,
        first: the branches decided and the blocks walked before pos;
        patched: whether a branch proven constant before counts as
        decided."""
        guards = list(guards)
        best, seen = None, set()
        for k in range(first, STEPS):
            if decided and pos not in avoid:
                left = self._may_end(pos, changed, st, guards)
                if left is not None:
                    best = _End(pos, k, left, st.globals["faults"])
            key = (pos, self._fingerprint(st))
            if key in seen:
                break  # the dispatcher loops on this state
            seen.add(key)
            try:
                insns, changes = self._block(pos)
                succs = self._run(st, pos, num=len(insns))
                nxt = self._decided(succs, guards)
            except _Stop:
                break
            if nxt.globals.get("unsafe"):
                break
            g = nxt.history.jump_guard
            if not g.is_true():
                guards.append(g)
            changed |= changes
            # A branch proven constant (a jump or nops now) was decided.
            decided += (self.arch.is_cond(self.lv.insn(insns[-1]))
                        or (patched and self._was_branch(insns)))
            pos = nxt.regs.pc.concrete_value
            st = nxt
        return best

    def _was_branch(self, insns):
        """Whether a branch among insns (addresses) was proven constant,
        and patched into a jump or nops."""
        return any(self.patches.get(a, {}).get("kind") == "branch"
                   for a in insns)

    def _candidate(self, node):
        """Whether node is code of the file that may run, whose way in
        the propagation knows, and that no jump with unknown targets may
        reach: where a jump or a select may be threaded from."""
        g = self.g
        return not (node.block is None or not node.size
                    or node.is_simprocedure
                    or not self.obj.contains_addr(node.addr)
                    or node.addr in g.conflicted
                    or node.addr not in g.live or g.unprovable(node)
                    or node.addr not in self.prop.entry)

    def jumps(self, nodes):
        """(node, the jump instruction at its end, its target, the bytes
        it may take: _last's) for each direct unconditional jump at the
        end of a live node whose target is not a function."""
        arch = self.arch
        for node in nodes:
            if not self._candidate(node):
                continue
            i, slot = self._last(node)
            t = None if i is None else arch.jump_target(i)
            if t is None or t in self.tails or not self.obj.contains_addr(t):
                continue
            yield node, i, t, slot

    def _last(self, node):
        """The last instruction of node as patched (None if none), and the
        bytes it may take (an address and a size): a branch proven
        constant may be nops and then a jump (Arch.taken), whose room is
        all of the patch's bytes."""
        a = node.instruction_addrs[-1]
        p = self.patches.get(a)
        if p is None:
            i = self.lv.insn(a)
            n = 0 if i is None else i.size
        else:
            n = len(p["bytes"])
            insns = list(self.proj.arch.capstone.disasm(self.code(a, n), a))
            i = insns[-1] if insns else None
        return i, types.SimpleNamespace(address=a, size=n)

    def _patched_insns(self, node):
        """The instructions of node as patched (capstone)."""
        return list(self.proj.arch.capstone.disasm(
            self.code(node.addr, node.size), node.addr))

    def selects(self, nodes, taken):
        """(node, select instruction, arch.Select, the bytes from it to
        the end of node) for each conditional select still in the
        patched code of a live node, but those whose bytes up to the end
        have a patch threaded already (taken: the addresses)."""
        arch = self.arch
        for node in nodes:
            if not self._candidate(node):
                continue
            end = node.addr + node.size
            for i in self._patched_insns(node):
                sel = arch.select(i)
                if sel is None or any(sel.address <= a < end for a in taken):
                    continue
                yield node, i, sel, end - sel.address

    def _at(self, node, addr, load=None, store=None):
        """The state at addr, inside node, from the propagation's values
        at node's entry, and what holds there (load, store: the hooks of
        blank_state, by default the propagation's)."""
        prop = self.prop
        st = blank_state(self.proj, node.addr, prop.entry[node.addr],
                         load or prop._loads(), store or self.frames.store,
                         self.frames.below_sp)
        st.globals["loads"], st.globals["stores"] = (), ()
        Frames.start(st, prop.slots[node.addr], prop.escaped[node.addr])
        rel = self.relations(node.addr)
        if addr == node.addr:
            return st, rel
        succs = self._run(st, node.addr, addr - node.addr)
        out = []
        for s in succs.all_successors:
            if s.history.jump_guard.is_false() or s.history.jumpkind in FAULTS:
                continue
            if (s.history.jumpkind != "Ijk_Boring" or s.regs.pc.symbolic
                    or s.regs.pc.concrete_value != addr):
                raise _Stop("other exit")
            out.append(s)
        if len(out) != 1:
            raise _Stop("not reached")
        return out[0], claripy.And(rel, out[0].history.jump_guard)

    def thread_select(self, node, insn, sel, room):
        """Where execution goes after the select sel, in node, when its
        condition holds and when it fails, if both are found: the select
        and the code after it to the end of node can then be replaced by
        a conditional branch and a jump. (to, else, blocks walked) or
        None."""
        self._free = self._clobber_only(node)
        st, guard = self._at(node, sel.address)
        cond = select_condition(self.proj, st, sel)
        if cond is None:
            return None
        succs = self._run(st, sel.address, sel.size, 1).all_successors
        if (len(succs) != 1 or succs[0].history.jumpkind != "Ijk_Boring"
                or succs[0].regs.pc.symbolic
                or succs[0].regs.pc.concrete_value != sel.address + sel.size):
            return None
        after = sel.address + sel.size
        guards = [] if guard.is_true() else [guard]
        eff = self.lv.effects(sel.address, self.lv.bytes_at(sel.address))
        if eff is None:
            return None
        avoid = range(sel.address, sel.address + room)
        found = []
        for c in (cond[0], claripy.Not(cond[0])):
            st = self._restart(succs[0], after)
            found.append(self._walk(st, after, [*guards, c], eff.changes,
                                    avoid))
            if found[-1] is None:
                return None
        (to, k1), (other, k2) = found
        return to, other, max(k1, k2)

    def shared_tails(self, nodes, taken):
        """(node, the jump at its end, its target, the select there, as
        an instruction and an arch.Select) for each direct jump of a live
        node, not in taken, whose target starts with a select: a tail
        that several blocks share, as compilers make of blocks that end
        alike."""
        for node, insn, target, _ in self.jumps(nodes):
            if insn.address in taken:
                continue
            first = next(self.proj.arch.capstone.disasm(
                self.code(target, 16), target, 1), None)
            sel = None if first is None else self.arch.select(first)
            if sel is not None:
                yield node, insn, target, first, sel

    def thread_tail(self, node, jump, target, insn, sel):
        """Where execution goes from the end of node, through the select
        sel at target, when its condition holds and when it fails, as for
        thread_select; and from where in node a conditional branch on the
        select's condition and a jump can replace the rest of node: (the
        address, its bytes, the place where the select's condition holds,
        the other, blocks walked) or None. The rest of node is the
        shortest tail of it that the two fit in (TRIES tails at most), and
        runs in the walk like the code after the select (its changes
        count, it must be pure); the branch's condition, on the flags
        there, must be the select's for every execution (an instruction
        between may set the flags)."""
        end = jump.address + jump.size
        addrs = [i.address for i in self._patched_insns(node)]
        tails = [a for a in reversed(addrs)
                 if end - a >= self.arch.BRANCH_ON_ROOM][:TRIES]
        for p in tails:
            found = self._tail_at(node, p, end, target, insn, sel)
            if found is not None:
                return found
        return None

    def _tail_at(self, node, p, end, target, insn, sel):
        """thread_tail with the rest of node from p on."""
        self._free = self._clobber_only(node)
        changes = self._pure([i.address for i in self._patched_insns(node)
                              if i.address >= p])
        st, guard = self._at(node, p)
        guards = [] if guard.is_true() else [guard]
        start = self._restart(st, p)
        at = self._decided(self._run(start.copy(), p, end - p), guards)
        if at.globals.get("unsafe") or at.regs.pc.concrete_value != target:
            return None
        if not at.history.jump_guard.is_true():
            guards.append(at.history.jump_guard)
        # The condition, from a copy whose operands are constants; the
        # walks go on from the select run on the real values.
        cond = select_condition(self.proj, at, sel)
        eff = self.lv.effects(sel.address, self.lv.bytes_at(sel.address))
        after = sel.address + sel.size
        succs = self._run(at, sel.address, sel.size, 1).all_successors
        if (cond is None or eff is None or len(succs) != 1
                or succs[0].history.jumpkind != "Ijk_Boring"
                or succs[0].regs.pc.symbolic
                or succs[0].regs.pc.concrete_value != after):
            return None
        changed = changes | eff.changes
        found = []
        for c in (cond[0], claripy.Not(cond[0])):
            st = self._restart(succs[0], after)
            found.append(self._walk(st, after, [*guards, c], changed,
                                    range(p, end)))
            if found[-1] is None:
                return None
        (to, k1), (other, k2) = found
        try:
            code = self.arch.branch_on(
                types.SimpleNamespace(address=p, bytes=insn.bytes), to, other,
                end - p)
        except ValueError:
            return None
        # The branch, run where it is put (after nops: Arch.taken), goes
        # to `to` exactly when the select would have moved its first
        # operand.
        taken = [g for s, g in self._follow(start.copy(), p, code)
                 if s.history.jumpkind == "Ijk_Boring"
                 and not s.regs.pc.symbolic
                 and s.regs.pc.concrete_value == to]
        if (len(taken) != 1
                or may_hold(new_solver(guards), taken[0] != cond[0])):
            return None
        return p, code, to, other, max(k1, k2)

    # Indirect jumps that the path prover listed with one or two targets.

    def indirect(self, nodes, taken):
        """(node, the jump instruction, its targets, sorted) for each
        indirect jump at the end of a live node that the path prover
        listed (Graph.targets) with one or two places in the file's code,
        none a function entry; not in taken (bytes rewritten already)."""
        g = self.g
        for node in nodes:
            if not self._candidate(node):
                continue
            a = node.instruction_addrs[-1]
            ts = g.targets.get(a)
            if (a not in g.sites or a in g.unresolved or not ts
                    or len(ts) > 2 or a in taken or a in self.patches):
                continue
            if any(t in self.tails or not g.memory.executable(t)
                   or not self.obj.contains_addr(t) for t in ts):
                continue
            i = self.lv.insn(a)
            if i is not None:
                yield node, i, sorted(ts)

    def _static_value(self, s, n, address):
        """What the file fixes about the n bytes at address (one value, or
        one for each of the few the address can take), or None."""
        from .paths import LIMIT, PathProver

        mem = self.g.memory
        address = rebase(self.proj, address)  # in the file, if it is
        if address is None:
            return None
        if not address.symbolic:
            return mem.value(address.concrete_value, n)
        solver = new_solver(s.solver.constraints)
        addrs = (PathProver._few(solver, address, LIMIT * 8)
                 if may_hold(solver) else None)
        vals = [mem.value(a, n) for a in addrs or ()]
        if not vals or any(v is None for v in vals):
            return None
        e = vals[-1]
        for a, v in zip(addrs[-2::-1], vals[-2::-1]):
            e = claripy.If(address == a, v, e)
        return e

    def _indirect_hooks(self):
        """Loads and stores for the old and new code of an indirect jump:
        a load returns a stack slot's value, else what the file fixes, else
        the one symbol of bytes the program cannot write
        (propagate.fixed_load: the old and the new code read the same),
        else a fresh symbol; each load is recorded with whether it may
        fault, its address and size, each store in order ("loads",
        "stores")."""
        def load(s, n, address):
            safe = (self._safe_load(s, n, address)
                    or self._static_value(s, n, address) is not None)
            s.globals["loads"] = s.globals["loads"] + (
                (s.scratch.ins_addr, safe, address, n),)

            def symbol(prefix):
                v = self._static_value(s, n, address)
                if v is None:
                    v = fixed_load(self.proj, self.g, n, address)
                return (v if v is not None
                        else claripy.BVS(f"{prefix}ind", n * 8))
            return self.frames.load(s, n, address, symbol)

        def store(s, address, data, n, condition):
            s.globals["stores"] = s.globals["stores"] + (
                (address, data, n, condition),)
            self.frames.store(s, address, data, n, condition)
        return load, store

    def _moved(self, insns, p):
        """The bytes of insns put one after the other from p (on x86-64 a
        rip-relative operand is made to address what it did), or None."""
        out = b""
        for i in insns:
            code = bytearray(self.lv.bytes_at(i.address)[:i.size])
            q = p + len(out)
            if q != i.address and self.arch.name == "x86-64":
                full = next(self.proj.arch.capstone.disasm(
                    bytes(code), i.address, 1), None)
                if full is None:
                    return None
                if "rip" in full.op_str:
                    off, size = full.disp_offset, full.disp_size
                    if size != 4:
                        return None
                    disp = full.disp + i.address - q
                    if not -(1 << 31) <= disp < (1 << 31):
                        return None
                    code[off:off + 4] = (disp & 0xFFFFFFFF).to_bytes(
                        4, "little")
            out += bytes(code)
        return out

    def rewrite_indirect(self, node, jump, targets):
        """Bytes that replace the end of node, whose indirect jump goes to
        one of targets: (address, bytes, to, else or None) or None. The
        jump and as few instructions before it as the room needs (TRIES_IND
        tails at most) become the instructions of that tail that are kept,
        moved up, then a jump (one target) or a branch to one target and a
        jump to the other (two). See the module's docstring for what is
        checked."""
        insns = self._patched_insns(node)
        addrs = [i.address for i in insns]
        if not addrs or addrs[-1] != jump.address:
            return None
        end = jump.address + jump.size
        self._late = 0  # _equivalent's queries out of time, in this rewrite
        for k in range(len(insns) - 1, max(-1, len(insns) - 1 - TRIES_IND),
                       -1):
            if any(addrs[k] <= t < end for t in targets) or self._late >= LATE:
                return None
            try:
                found = self._indirect_at(node, insns[k:-1], addrs[k], end,
                                          targets)
            except _Stop:
                found = None
            if found is not None:
                return found
        return None

    def _indirect_at(self, node, tail, p, end, targets):
        """rewrite_indirect with the tail from p (tail: its instructions
        before the jump)."""
        load, store = self._indirect_hooks()
        st, guard = self._at(node, p, load, store)
        guards = [] if guard.is_true() else [guard]
        st.globals["loads"], st.globals["stores"] = (), ()
        solver = new_solver(guards)
        # The old code: every execution leaves it by the jump.
        old = None
        for s in self._run(st.copy(), p, end - p).all_successors:
            g = s.history.jump_guard
            if g.is_false() or not may_hold(solver, g):
                continue
            if s.history.jumpkind != "Ijk_Boring" or old is not None:
                return None
            old = s
        if old is None:
            return None
        # Where the jump goes, where the code runs.
        pc, base = old.regs.pc, load_base(self.proj)
        conds = {t: pc == base + t for t in targets}
        if may_hold(solver,
                    claripy.And(*(claripy.Not(c) for c in conds.values()))):
            return None
        found = self._rewrite(node, st, solver, old, conds, tail, p, end)
        return None if found is None else (p, *found)

    def _copies(self, faults):
        """The instructions (capstone, as patched) whose loads are faults
        (_End.faults), one for each run of loads of one instruction, in
        order: each only loads (no store, no exit in VEX). None if one is
        not such an instruction."""
        out, lv = [], self.lv
        for k, (a, *_) in enumerate(faults):
            if k and faults[k - 1][0] == a:
                continue  # the same instruction's next load (ldp)
            eff = lv.effects(a, lv.bytes_at(a))
            i = lv.insn(a)
            if (eff is None or i is None or eff.mem != "load"
                    or eff.exits):
                return None
            out.append(i)
        return out

    def _rewrite(self, node, st, solver, old, conds, tail, p, end,
                 compares=False, faults=()):
        """The new code from p to end, in place of tail and the jump that
        old (the state after them) took: (bytes, to, else or None) or
        None. conds: {place: what holds when the old code goes there};
        compares: whether a branch may also follow a compare copied from
        the function (_codes); faults: the loads that may fault on the
        way from old to those places (_End.faults), which the new code
        makes after the instructions kept, with copies of their
        instructions (_copies). Drop what can be dropped; keep what the
        check finds needed."""
        lv = self.lv
        copies = self._copies(faults)
        if copies is None:
            return None
        self._asked = {}  # _equivalent's answers, for this solver
        drop = set()
        for i in tail:
            eff = lv.effects(i.address, lv.bytes_at(i.address))
            if eff is not None and eff.mem != "store" and not eff.exits:
                drop.add(i.address)
        unsafe = {a for a, safe, *_ in old.globals["loads"] if not safe}
        drop -= unsafe
        for _ in range(len(tail) + 1):
            kept = [i for i in tail if i.address not in drop]
            body = self._moved(kept, p)
            more = self._moved(copies, p + len(body or b""))
            if body is None or more is None:
                return None
            made = (p + len(body), p + len(body) + len(more), faults)
            body += more
            if len(body) >= end - p:
                return None
            room = end - p - len(body)
            keep = None
            for code, to, other in self._codes(node, st, solver, conds, body,
                                               p, room, compares):
                verdict = self._indirect_same(st, solver, old, conds, code,
                                              p, drop, tail, made)
                if verdict is True:
                    return code, to, other
                if verdict:
                    keep = verdict
                    break
            if not keep:
                return None
            drop -= keep
        return None

    def _codes(self, node, st, solver, conds, body, p, room, compares):
        """Candidates for the new code (bytes, to, else or None): body,
        then a jump to the one place of conds, or a branch whose
        condition, on the state after body, holds exactly when the old
        code goes to its place, and a jump to the other; the branch on
        the flags as they are, or on a register (ARM64), or, with
        compares, on the flags of a compare of node's function. They run
        from st with what is dead at p unknown (_unknown_dead): a dead
        register or flag may not hold the propagation's value."""
        arch = self.arch
        targets = list(conds)
        q = p + len(body)
        if len(targets) == 1:
            try:
                code = arch.taken(types.SimpleNamespace(address=q, size=room),
                                  targets[0])
            except ValueError:
                return
            yield body + code, targets[0], None
            return
        st = self._unknown_dead(st, node, p)
        mid = self._run(st.copy(), p, len(body), data=body) if body else None
        if mid is not None:
            mids = [s for s in mid.all_successors
                    if not s.history.jump_guard.is_false()]
            if len(mids) != 1 or mids[0].history.jumpkind != "Ijk_Boring":
                return
            mid = mids[0]
        else:
            mid = st
        plain = self._plain_codes(solver, conds, body, mid, q, room)
        copied = (self._compare_codes(node, solver, conds, body, mid, q, room)
                  if compares else ())
        # A copied compare reads what the branch in the code reads, not
        # what an earlier select made of it: try those first, so that the
        # select's result may die.
        yield from copied
        yield from plain

    def _plain_codes(self, solver, conds, body, mid, q, room):
        """_codes's branches on the flags as they are or on a register,
        from mid at q."""
        arch = self.arch
        targets = list(conds)
        regs = None
        for to, other in (targets, targets[::-1]):
            c = conds[to]
            samples = None
            for form in arch.branch_forms():
                g = None
                if form[0] != "cc":
                    if regs is None:
                        regs = [mid.registers.load(f"x{r}")
                                for r in range(31)]
                    if samples is None:
                        samples = self._samples(solver, regs, c)
                    if not self._fits(form, samples):
                        continue
                    g = arch.form_guard(form, regs)
                code = self._branch_and_jump(form, q, to, other, room)
                if code is None:
                    continue
                if g is None:
                    # Through the nops before the branch (Arch.taken).
                    taken = [g for s, g in self._follow(mid.copy(), q, code)
                             if s.history.jumpkind == "Ijk_Boring"
                             and not s.regs.pc.symbolic
                             and s.regs.pc.concrete_value == to]
                    if len(taken) != 1:
                        continue
                    g = taken[0]
                if self._equivalent(solver, g, c):
                    yield body + code, to, other

    def _compare_codes(self, node, solver, conds, body, mid, q, room):
        """_codes's branches on the flags of a compare of node's function,
        copied, from mid at q."""
        arch = self.arch
        targets = list(conds)
        names = solver.variables.union(*(c.variables for c in conds.values()))
        for b, _ in self._compares(node):
            if len(b) >= room or not self._may_test(mid, q, b, names):
                continue
            for to, other in (targets, targets[::-1]):
                for form in arch.branch_forms():
                    if form[0] != "cc":
                        continue
                    code = self._branch_and_jump(form, q + len(b), to, other,
                                                 room - len(b))
                    if code is None:
                        continue
                    code = b + code
                    taken = [g for s, g in self._follow(mid.copy(), q, code)
                             if s.history.jumpkind == "Ijk_Boring"
                             and not s.regs.pc.symbolic
                             and s.regs.pc.concrete_value == to]
                    if (len(taken) == 1
                            and self._equivalent(solver, taken[0],
                                                 conds[to])):
                        yield body + code, to, other

    def _may_test(self, mid, q, b, names):
        """(A limit of time.) Whether the flags that compare b leaves, run
        from mid at q, name one of names (the variables of the conditions
        and the guards): a branch on flags that name none of them is
        either constant or free to differ from a condition, and so never
        found the same (_equivalent). One run of b, before its branch
        forms each run it again (a function may hold a hundred
        compares)."""
        for s in self._run(mid.copy(), q, len(b), data=b).all_successors:
            if any(s.registers.load(f).variables & names for f in FLAGS):
                return True
        return False

    def _branch_and_jump(self, form, q, to, other, room):
        """At q, room bytes: nops, then the branch form to `to` and a jump
        to other (Arch.branch_and_jump); None if they do not fit or
        reach."""
        return self.arch.branch_and_jump(form, q, to, other, room)

    @staticmethod
    def _samples(solver, regs, c):
        """A few values of regs (x0..x30) where c holds and where it does
        not: (c's value, the values)."""
        out = []
        for want in (True, False):
            extra = [c if want else claripy.Not(c)]
            try:
                sols = solver.batch_eval(regs, 3, extra_constraints=extra)
            except Exception:  # noqa: BLE001  claripy's errors vary
                sols = []
            out += [(want, v) for v in sols]
        return out

    @staticmethod
    def _fits(form, samples):
        """Whether the register form's condition agrees with c on every
        sample."""
        for want, vals in samples:
            if form[0] == "cbz":
                _, r, wide, nz = form
                v = vals[r] if wide else vals[r] & 0xFFFFFFFF
                got = (v != 0) if nz else (v == 0)
            else:
                _, r, b, nz = form
                got = bool(vals[r] >> b & 1) == nz
            if got != want:
                return False
        return bool(samples)

    def _follow(self, st, p, code):
        """[(state, guard)] for each way the code at p (its bytes) leaves
        its bytes from st, with the conjunction of the guards on the way
        (VEX ends a block at a conditional branch)."""
        out, work = [], [(st, p, claripy.true())]
        for _ in range(4):
            nxt = []
            for s, a, guard in work:
                for t in self._run(s, a, p + len(code) - a,
                                   data=code[a - p:]).all_successors:
                    g = claripy.And(guard, t.history.jump_guard)
                    if (t.history.jumpkind == "Ijk_Boring"
                            and not t.regs.pc.symbolic
                            and p <= t.regs.pc.concrete_value < p + len(code)):
                        nxt.append((t, t.regs.pc.concrete_value, g))
                    else:
                        out.append((t, g))
            if not nxt:
                return out
            work = nxt
        raise _Stop("code runs too long")

    def _equivalent(self, solver, g, c):
        """Whether g holds exactly when c does, given the guards. Not if
        g names no variable that c or the guards name and may be either
        true or false: some assignment of its own variables then makes
        it differ from c, wherever the guards hold. That needs no query
        on c, which may be mixed boolean-arithmetic that the solver runs
        out of time over (a branch on flags that are dead there, so
        fresh symbols, _unknown_dead, against Pluto's states). The same
        question is asked once in a search (_rewrite): its candidates
        often ask it again (a branch on flags that hold constants is
        always or never taken, whatever its condition code). Once LATE
        queries ran out of time in a rewrite (rewrite_fork,
        rewrite_indirect: the searches of its tails), it asks no more (a
        limit of time): its candidates are all held against the same
        conditions, and a query out of time proves nothing."""
        key = (id(solver), _shape(g), _shape(c))
        if key not in self._asked:
            if (g.symbolic
                    and not g.variables & (c.variables | solver.variables)
                    and may_hold(new_solver(), g)
                    and may_hold(new_solver(), claripy.Not(g))):
                self._asked[key] = False
            elif self._late >= LATE:
                return False
            else:
                try:
                    differ = solver.satisfiable(extra_constraints=[g != c])
                except claripy.errors.ClaripySolverInterruptError:
                    self._late += 1  # common.may_hold's answer: may differ
                    differ = True
                self._asked[key] = not differ
        return self._asked[key]

    def _indirect_same(self, st, solver, old, conds, code, p, drop, tail,
                       made=None):
        """Whether the new code, run where the old one was, goes where it
        went, made the same stores, and left the same value in every unit
        (register byte, flag) live where it goes; made: (start, end,
        faults) of the copies of the loads that may fault (_rewrite),
        which must load from the same addresses, in the same order. True
        if so; else the dropped instructions to keep (a set, empty if none
        would help)."""
        lv = self.lv
        new, guard = {}, {}
        for s, g in self._follow(st.copy(), p, code):
            if g.is_false() or not may_hold(solver, g):
                continue
            if s.history.jumpkind != "Ijk_Boring" or s.regs.pc.symbolic:
                return set()
            t = s.regs.pc.concrete_value
            if t not in conds or t in new:
                return set()
            new[t], guard[t] = s, g
        for t, c in conds.items():
            if not self._equivalent(solver, guard.get(t, claripy.false()), c):
                return set()
        if made is not None and made[2]:
            lo, hi, faults = made
            for s in new.values():
                loads = [(a, n) for i, _, a, n in s.globals["loads"]
                         if lo <= i < hi]
                if len(loads) != len(faults):
                    return self._fed(drop, tail)
                for (a, n), (_, b, m, _) in zip(loads, faults):
                    if n != m or may_hold(solver, a != b):
                        return self._fed(drop, tail)
        # The same stores, in the same order; else keep what the kept
        # instructions read.
        for s in new.values():
            a, b = old.globals["stores"], s.globals["stores"]
            if len(a) != len(b):
                return self._fed(drop, tail)
            for x, y in zip(a, b):
                if x[2] != y[2] or may_hold(solver, claripy.Or(
                        x[0] != y[0], x[1] != y[1], x[3] != y[3])):
                    return self._fed(drop, tail)
        # The units live where it goes hold the same values.
        diff = set()
        for t, s in new.items():
            c = conds[t]
            units = set()
            for r in self.prop.regs:
                vo, vn = old.registers.load(r.name), s.registers.load(r.name)
                if vo is vn or vo.hash() == vn.hash():
                    continue
                if r.name.startswith("cc_"):
                    if may_hold(solver, c, vo != vn):
                        units |= set(self.arch.flag_units)
                    continue
                for b in range(r.size):
                    if may_hold(solver, c,
                                vo[8 * b + 7:8 * b] != vn[8 * b + 7:8 * b]):
                        units.add(r.vex_offset + b)
            if units and lv.live(t, frozenset(units)):
                diff |= {u for u in units if lv.live(t, frozenset({u}))}
        if not diff:
            return True
        keep = set()
        for a in drop:
            eff = lv.effects(a, lv.bytes_at(a))
            if eff is not None and eff.writes & diff:
                keep.add(a)
        return keep or self._fed(drop, tail)

    def _fed(self, drop, tail):
        """The dropped instructions that write what a later kept one
        reads."""
        lv, keep = self.lv, set()
        for i in tail:
            if i.address in drop:
                continue
            reads = lv.effects(i.address, lv.bytes_at(i.address)).reads
            keep |= {a for a in drop if a < i.address
                     and lv.effects(a, lv.bytes_at(a)).writes & reads}
        return keep

    # Jumps whose walk meets one branch that the values do not decide.

    def _fork_walk(self, st, pos, guards, avoid):
        """(what _walk from st at pos finds, fork, far): fork is None, or,
        if the walk meets a branch with both sides feasible and each side,
        walked on, ends somewhere, ([(place, blocks walked)] of the two
        sides, the condition of the first side's way); far is what _walk
        finds counting only the decided branches still in the code (not
        those proven constant before), or None."""
        guards = list(guards)
        best, seen, decided, changed = None, set(), 0, frozenset()
        real, far = 0, None  # those of the decided branches still there
        for k in range(STEPS):
            left = (self._may_end(pos, changed, st, guards)
                    if decided and pos not in avoid else None)
            if left is not None:
                best = _End(pos, k, left, st.globals["faults"])
                if real:
                    far = best
            key = (pos, self._fingerprint(st))
            if key in seen:
                break
            seen.add(key)
            try:
                insns, changes = self._block(pos)
                succs = self._run(st, pos, num=len(insns))
                live = self._feasible(succs, guards)
            except _Stop:
                break
            if len(live) == 2:
                changed |= changes
                sides, beyond = [], bool(real)
                for s in live:
                    if s.globals.get("unsafe"):
                        return best, None, far
                    # A load on one side only is not copied.
                    s.globals["copy"] = False
                    walk = functools.partial(
                        self._walk, s, s.regs.pc.concrete_value,
                        [*guards, s.history.jump_guard], changed, avoid,
                        first=k + 1, patched=False)
                    side = walk(decided=real)
                    if side is not None:
                        beyond = True
                    else:
                        side = walk(decided=1)
                        if side is None:
                            return best, None, far
                    sides.append(side)
                # A branch the values decide, before the fork or on a side,
                # that is still in the code (not one proven constant
                # before): else the walk only copies the branch, past jumps,
                # and the code that reaches it from elsewhere keeps it.
                if not beyond:
                    return best, None, far
                return best, (sides, live[0].history.jump_guard), far
            if len(live) != 1 or live[0].globals.get("unsafe"):
                break
            nxt = live[0]
            g = nxt.history.jump_guard
            if not g.is_true():
                guards.append(g)
            changed |= changes
            cond = self.arch.is_cond(self.lv.insn(insns[-1]))
            decided += cond or self._was_branch(insns)
            real += cond
            pos = nxt.regs.pc.concrete_value
            st = nxt
        return best, None, far

    def _entered(self, lo, hi):
        """Whether code may enter the bytes from lo to hi other than at
        lo: a block starts there, an address there is referenced or listed
        as a jump's target, or a jump with unknown targets may go there."""
        g = self.g
        i = bisect.bisect_right(self._starts, lo)
        if i < len(self._starts) and self._starts[i] < hi:
            return True
        if any(lo < a < hi for a in g.referenced):
            return True
        if any(lo < t < hi for ts in g.targets.values() for t in ts):
            return True
        return any(g.jumped_into(a) for a in range(lo, hi))

    def _padding_end(self, end):
        """The end of the nops that follow an unconditional jump ending at
        end, up to the next block, if nothing may enter them (64 bytes at
        most); else end. They are room for the new code."""
        i = bisect.bisect_left(self._starts, end)
        nxt = self._starts[i] if i < len(self._starts) else end
        if nxt <= end or nxt - end > 64 or self._entered(end - 1, nxt):
            return end
        q = end
        for insn in self.proj.arch.capstone.disasm(self.code(end, nxt - end),
                                                   end):
            if not self.arch.is_nop(insn):
                return end
            q = insn.address + insn.size
        return q if q == nxt else end

    def forks(self, nodes, taken):
        """(node, the direct unconditional jump at its end or None, where
        it goes) for each live node that ends with such a jump, or falls
        into the next block, whose last instruction is not in taken (bytes
        rewritten already)."""
        arch = self.arch
        model = self.g.cfg.model
        for node in nodes:
            if not self._candidate(node):
                continue
            i, slot = self._last(node)
            if i is None or slot.address in taken:
                continue
            t = arch.jump_target(i)
            if t is not None:
                if t not in self.tails and self.obj.contains_addr(t):
                    yield node, i, t
                continue
            end = node.addr + node.size
            succ = model.get_successors_and_jumpkinds(
                node, excluding_fakeret=False)
            if ([(m.addr, k) for m, k in succ] == [(end, "Ijk_Boring")]
                    and arch.flow(i) == ("next", [end])):
                yield node, None, end

    def rewrite_fork(self, node, jump, target):
        """Bytes that replace the end of node, whose jump (None: the way
        into the next block) goes to target, from which the walk meets one
        branch the values do not decide (_fork_walk; with no jump, maybe
        none): (address, bytes, to, else or None, blocks walked) or None.
        The jump and the instructions before it (TRIES_FORK of them at
        most, as many as can be first, so that more dead ones are dropped)
        become those of them that are kept, then a branch to one place and
        a jump to the other (or a jump), as rewrite_indirect makes them;
        the branch may also be on the flags of a compare copied from the
        function (cmp, cmn, tst, test: registers and an immediate)."""
        insns = self._patched_insns(node)
        addrs = [i.address for i in insns]
        if jump is not None:
            if not addrs or addrs[-1] != jump.address:
                return None
            insns = insns[:-1]
            end = self._padding_end(jump.address + jump.size)
        else:
            end = node.addr + node.size
        n = len(insns)
        self._late = 0  # _equivalent's queries out of time, in this rewrite
        for k in range(max(0, n - TRIES_FORK), n + 1):
            if (k == n and jump is None) or self._late >= LATE:
                break  # no room, or no more time
            p = addrs[k] if k < n else jump.address
            if self._entered(p, end):
                continue
            try:
                found = self._fork_at(node, insns[k:], p, end, jump, target)
            except _Walked:
                return None
            except _Stop:
                found = None
            if found is not None:
                return found
        return None

    def _fork_at(self, node, tail, p, end, jump, target):
        """rewrite_fork with the tail from p (tail: its instructions
        before the jump, or to the end of node)."""
        self._free = self._clobber_only(node)
        load, store = self._indirect_hooks()
        st, guard = self._at(node, p, load, store)
        guards = [] if guard.is_true() else [guard]
        st.globals["loads"], st.globals["stores"] = (), ()
        solver = new_solver(guards)
        stop = node.addr + node.size if jump is None else (
            jump.address + jump.size)
        old = None
        for s in self._run(st.copy(), p, stop - p).all_successors:
            g = s.history.jump_guard
            if g.is_false() or not may_hold(solver, g):
                continue
            if s.history.jumpkind != "Ijk_Boring" or old is not None:
                return None
            old = s
        if (old is None or old.regs.pc.symbolic
                or old.regs.pc.concrete_value != target):
            return None
        # The new code leaves in each unit live where it goes old's value
        # (_indirect_same): the walk's start.
        walk = self._restart(old, target)
        walk.globals["start"] = self._start(walk, node, stop)
        walk.globals["copy"] = True  # the new code may make its loads
        best, fork, far = self._fork_walk(walk, target, guards,
                                          range(p, end))
        if fork is not None:
            sides, c = fork
        elif jump is not None and best is not None and best.faults:
            sides, c = [best], None  # thread() cannot make the load
        elif jump is not None or far is None:
            # thread() goes there, or nowhere, or the way only goes past
            # branches proven before: so from any tail.
            raise _Walked
        else:
            sides, c = [far], None
        if c is None or sides[0][0] == sides[1][0]:
            conds = {sides[0][0]: claripy.true()}
        else:
            conds = {sides[0][0]: c, sides[1][0]: claripy.Not(c)}
        blocks = max(k for _, k in sides)
        # The loads before the fork are on both sides' ways.
        faults = sides[0].faults
        if c is not None and c.variables & frozenset().union(
                *(f[3].variables for f in faults if f[3] is not None)):
            # (A limit of time.) The fork tests what a load that may fault
            # read: the new code's copy of it reads another symbol, so no
            # branch is found to test the same.
            raise _Walked
        found = self._rewrite(node, st, solver, old, conds, tail, p, end,
                              compares=True, faults=faults)
        return None if found is None else (p, *found, blocks)

    def _compares(self, node):
        """The compares of node's function (Arch.is_compare), one of each,
        in address order: (bytes, instruction)."""
        f = node.function_address
        if f not in self._compare_cache:
            out, seen = [], set()
            for n in sorted(self.g.cfg.model.graph.nodes,
                            key=lambda n: n.addr):
                if n.function_address != f or n.block is None:
                    continue
                for i in self._patched_insns(n):
                    b = bytes(i.bytes)
                    if b not in seen and self.arch.is_compare(i):
                        seen.add(b)
                        out.append((b, i))
            self._compare_cache[f] = out
        return self._compare_cache[f]

    def _unknown_dead(self, st, node, p):
        """A copy of st, the state at p in node, in which each byte of a
        general-purpose register (but the stack pointer) dead where node
        starts, on the code as patched, and not written in node before p
        holds a fresh symbol, and so do the flags if one of them is. A jump
        threaded before in this pass may skip code that writes such a
        byte, which then need not hold the propagation's value: new code
        that reads it is not found the same as the old. (A byte node
        writes before p is made from bytes it reads, live where it
        starts.)"""
        dead, flags = self._dead_units(node, p)
        new = st.copy()
        for name, units in dead.items():
            v = new.registers.load(name)
            base = min(self.lv.units((name,)))
            new.registers.store(name, claripy.Concat(*(
                claripy.BVS(f"dead_{name}_{b}", 8) if base + b in units
                else v[8 * b + 7:8 * b]
                for b in reversed(range(v.size() // 8)))))
        if flags:
            # Thunk op COPY (0) with an unknown DEP1: every flag state.
            new.registers.store("cc_op", claripy.BVV(0, 64))
            new.registers.store("cc_dep1", claripy.BVS("dead_flags", 64))
            new.registers.store("cc_dep2", claripy.BVV(0, 64))
            new.registers.store("cc_ndep", claripy.BVV(0, 64))
        return new

    def _dead_units(self, node, p):
        """({register: its bytes dead where node starts, on the code as
        patched, and not written in node before p}, whether a flag is):
        _unknown_dead's."""
        lv = self.lv
        key = (node.addr, p)
        if key not in self._dead:
            written = set()
            for a in node.instruction_addrs:
                if a >= p:
                    break
                written |= lv.effects(a, lv.bytes_at(a)).writes
            at = node.addr
            sp = self.proj.arch.register_names[self.proj.arch.sp_offset]
            dead = {}
            for name in sorted(self.arch.gpr - {sp, "rsp"}):
                units = lv.units((name,)) - written
                if not units:
                    continue
                if not lv.live(at, units):
                    dead[name] = units
                    continue
                d = {u for u in units if not lv.live(at, frozenset({u}))}
                if d:
                    dead[name] = d
            flags = any(f not in written and not lv.live(at, frozenset({f}))
                        for f in self.arch.flag_units)
            self._dead[key] = (dead, flags)
        return self._dead[key]

    def run(self, nodes, function_name, defer_forks=False):
        """Thread every select it can, then every jump it can (but those
        in the bytes of a threaded select); returns the records, by
        address. defer_forks: another pass follows if anything is threaded,
        so the forks (rewrite_fork) of a function wait for a pass that
        threads nothing else in it: its propagation may decide what a fork
        would copy (a dispatcher only one way still enters)."""
        out, rewritten, pending = {}, set(), []
        nodes = list(nodes)
        for node, insn, sel, room in self.selects(nodes, ()):
            try:
                found = self.thread_select(node, insn, sel, room)
            except _Stop:
                continue
            if found is None:
                continue
            to, other, blocks = found
            try:
                code = self.arch.branch_on(insn, to, other, room)
            except ValueError:
                continue  # too far for the bytes there are
            self._record(insn.address, code, (to, other))
            rewritten |= set(range(insn.address, insn.address + room))
            out[insn.address] = {
                "function": function_name(node),
                "addr": f"{insn.address:#x}", "insn_addr": insn.address,
                "insn": f"{insn.mnemonic} {insn.op_str}".strip(),
                "to": f"{to:#x}", "else": f"{other:#x}",
                "blocks_skipped": blocks, "bytes": code}
        for node, jump, target, insn, sel in self.shared_tails(nodes, rewritten):
            try:
                found = self.thread_tail(node, jump, target, insn, sel)
            except _Stop:
                continue
            if found is None:
                continue
            p, code, to, other, blocks = found
            self._record(p, code, (to, other))
            rewritten |= set(range(p, jump.address + jump.size))
            out[p] = {
                "function": function_name(node),
                "addr": f"{p:#x}", "insn_addr": p,
                "insn": f"{jump.mnemonic} {jump.op_str}".strip(),
                "select": f"{sel.address:#x}",
                "to": f"{to:#x}", "else": f"{other:#x}",
                "blocks_skipped": blocks, "bytes": code}
        for node, insn, target, slot in self.jumps(nodes):
            if any(a in rewritten
                   for a in range(slot.address, slot.address + slot.size)):
                continue
            try:
                found, forked = self.thread(node, target)
            except _Stop:
                continue
            if forked and defer_forks:
                # Left as it is: threaded short of the fork, it could not
                # fork later (the walk from the fork decides nothing).
                pending.append((node, insn, target, slot))
                continue
            if forked:
                # Past a branch the values do not decide, the walk goes
                # farther: that branch in place of the jump, if it fits.
                rec = self._fork(node, insn, target, rewritten | set(out),
                                 function_name)
                if rec is not None:
                    out[rec["insn_addr"]] = rec
                    continue
            rec = self._jump(node, insn, target, slot, found, function_name)
            if rec is not None:
                out[rec["insn_addr"]] = rec
        for node, jump, targets in self.indirect(nodes, rewritten):
            try:
                found = self.rewrite_indirect(node, jump, targets)
            except _Stop:
                continue
            if found is None:
                continue
            p, code, to, other = found
            self._record(p, code, (to,) if other is None else (to, other))
            rewritten |= set(range(p, jump.address + jump.size))
            rec = {"function": function_name(node),
                   "addr": f"{p:#x}", "insn_addr": p, "kind": "indirect",
                   "insn": f"{jump.mnemonic} {jump.op_str}".strip(),
                   "jump": f"{jump.address:#x}", "to": f"{to:#x}",
                   "blocks_skipped": 0, "bytes": code}
            if other is not None:
                rec["else"] = f"{other:#x}"
            out[p] = rec
        # The functions that threaded something else: their forks wait.
        busy = ({r["function"] for r in out.values()} if defer_forks
                else set())
        for node, insn, target, slot in pending:
            if function_name(node) in busy:
                continue
            rec = self._fork(node, insn, target, rewritten | set(out),
                             function_name)
            if rec is None:
                # Walked again: the forks recorded since may have changed
                # what is live where it went.
                try:
                    found, _ = self.thread(node, target)
                except _Stop:
                    continue
                rec = self._jump(node, insn, target, slot, found,
                                 function_name)
            if rec is not None:
                out[rec["insn_addr"]] = rec
        for node, jump, target in self.forks(nodes, rewritten | set(out)):
            if jump is not None or function_name(node) in busy:
                continue  # the jumps' loop tried it, or it waits
            rec = self._fork(node, jump, target, rewritten | set(out),
                             function_name)
            if rec is not None:
                out[rec["insn_addr"]] = rec
        return out

    def _jump(self, node, insn, target, slot, found, function_name):
        """The record of the jump insn (in the bytes of slot) threaded to
        where found says (thread's), its bytes recorded; None if nowhere,
        or too far for its bytes."""
        if found is None:
            return None
        to, blocks = found
        try:
            code = self.arch.taken(slot, to)
        except ValueError:
            return None
        self._record(slot.address, code, (to,), found.changed)
        return {"function": function_name(node),
                "addr": f"{slot.address:#x}", "insn_addr": slot.address,
                "insn": f"{insn.mnemonic} {insn.op_str}".strip(),
                "from": f"{target:#x}", "to": f"{to:#x}",
                "blocks_skipped": blocks, "bytes": code}

    def _fork(self, node, jump, target, taken, function_name):
        """rewrite_fork's record, its bytes recorded, or None (also if
        they overlap taken, the bytes rewritten already)."""
        try:
            found = self.rewrite_fork(node, jump, target)
        except _Stop:
            return None
        if found is None:
            return None
        p, code, to, other, blocks = found
        if any(a in taken for a in range(p, p + len(code))):
            return None
        self._record(p, code, (to,) if other is None else (to, other))
        last = node.instruction_addrs[-1]
        rec = {"function": function_name(node),
               "addr": f"{p:#x}", "insn_addr": p, "kind": "fork",
               "insn": (f"{jump.mnemonic} {jump.op_str}".strip()
                        if jump is not None else ""),
               "jump": f"{(jump.address if jump else last):#x}",
               "from": f"{target:#x}", "to": f"{to:#x}",
               "blocks_skipped": blocks,
               "bytes": code}
        if other is not None:
            rec["else"] = f"{other:#x}"
        return rec

def thread_jumps(proj, arch, graph, prop, lv, patches, tails, function_name,
                 defer_forks=False):
    """Thread the jumps of the live code (see the module's docstring).
    Returns ({jump address: record}, the Threader, for its counts)."""
    t = Threader(proj, arch, graph, prop, lv, patches, tails)
    nodes = sorted(graph.cfg.model.nodes(), key=lambda n: n.addr)
    return t.run(nodes, function_name, defer_forks), t

