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
  A's entry (they hold on every way into A), only one side is feasible;
- that code (A excluded) is made of instructions that only write
  registers (Arch.pure, nops, direct branches, and ARM64's loads of one
  register: no call, return, system call, division or barrier), or
  store one register into the frame (Arch.STORES); its loads and stores
  cannot fault: they access the function's frame, between the stack
  pointer (on x86-64, the 128 bytes of its red zone included) and the
  stack pointer at the function's start, and a store is at an offset
  known from that start;
- the registers and flags it changes are dead at B (liveness.py), and
  so are the bytes of the frame it stores (slots_dead).

The jump then goes where the execution went, minus code that has no
effect. Each jump is threaded as far as it can go: to the last block of
the walk where the changes are dead, once a conditional branch has been
decided on the way, or one proven constant before (a jump to a jump is
left as it is).

A select that is not constant, in a block that ends with code the walk
can run, is threaded the same way twice: once with its condition true,
once false, from just after it. If both walks end somewhere, the select
and the rest of its block become a conditional branch on the select's
condition (`b.cond`, `jcc`, with the flags the select read) to the first
place and a jump to the second, padded with nops (never run); what the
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
time (stack.py, below_sp); by a load at an offset not known, by a call (it may read its stack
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

Nothing else changes: the dispatcher stays, for the jumps not threaded.
TODO: a shared tail whose block has no instruction to give up for the
room (on x86-64 a jcc and a jmp to far places take 11 bytes) is not
threaded. In most -O0 functions with a dispatcher in the CTF files
(experiments/native_bcf/README.md), the frame escapes: an address in it
is passed to a call or stored outside it (a buffer to read into, an
array), and nothing in the frame is known after that.

The walk runs on the code as patched so far (the proven branches and
selects, and what was threaded before): each patch keeps the behaviour
of the code it is applied to, and the values of the registers the walk
reads (they are live at A's exit) are those of the code before it.
"""

import bisect
import types

from angr import claripy

from .common import (
    blank_state,
    load_base,
    may_hold,
    new_solver,
    rebase,
    select_condition,
    successors,
)
from .stack import Frames

STEPS = 64  # blocks walked from the target of a jump
LIMIT = 4096  # (block, bytes) pairs a search of slot liveness visits
TRIES = 3  # tails of a block tried for a branch on a shared select
TRIES_IND = 8  # tails of a block tried for an indirect jump
# Exits that end an execution with a signal: an alignment check (movaps)
# or a division by zero in the block of the jump. The executions that
# take them do not reach the jump.
FAULTS = frozenset({"Ijk_SigSEGV", "Ijk_SigBUS", "Ijk_SigFPE",
                    "Ijk_SigFPE_IntDiv", "Ijk_SigFPE_IntOvf", "Ijk_SigILL",
                    "Ijk_SigTRAP"})


class _Stop(Exception):
    """The walk cannot go on: the code is not pure, or its way not
    decided."""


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
        self.steps = 0
        self.errors = {}
        # Why a walk that stored did not end where it could have: counts.
        self.slot_reasons = {}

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

    def _record(self, addr, code):
        for i in self.proj.arch.capstone.disasm(code, addr):
            if i.address not in self.lv.code:
                bisect.insort(self.keys, i.address)
            self.lv.code[i.address] = bytes(i.bytes)

    # One execution of a block.

    def _safe_load(self, s, n, address):
        """Whether an n-byte load at address cannot fault: in the
        function's frame at or above the stack pointer, or in its red zone
        (x86-64; the ABI lets a function use it). Not at a constant
        address: the file is loaded at address 0 here, so a constant
        inside its segments may be one the code computed from where it
        runs (adrp, lea rip) or one that is fixed (mov x10, #16), and
        only the first is in the file where it runs."""
        if not address.symbolic:
            return False
        loc = self.frames._locate(address)
        if loc is None or loc[1] + n > 0:
            return False
        top = self.frames.upper(s.regs.sp)
        return (top is not None and top[0] == loc[0]
                and loc[1] >= top[1] - self.arch.red_zone)

    def _walk_loads(self):
        """Loads for the walk: a stack slot's value, else a fresh symbol
        (its name made unique: one execution of the walk is not the one
        the propagation named). A load that may fault marks the state."""
        def load(s, n, address):
            if not self._safe_load(s, n, address):
                s.globals["unsafe"] = True

            def symbol(prefix):
                return claripy.BVS(f"{prefix}walk", n * 8)
            return self.frames.load(s, n, address, symbol)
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
        return self._restart(out[0], target), out[0].history.jump_guard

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
        st.globals["written"] = s.globals.get("written", frozenset())
        return st

    def _block(self, addr):
        """The instructions of the VEX block at addr (patched), with the
        units each changes; _Stop if one is not allowed in the walk."""
        irsb = self.proj.factory.block(addr, byte_string=self.code(addr, 400))
        insns = irsb.instruction_addrs
        if not insns:
            raise _Stop("no instruction")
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
    def _decided(succs, guards):
        """The one successor some assignment allows, given the guards of
        the walk so far; _Stop if there is not exactly one."""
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
        there}, passed), kind "load" or "kill" (a store made on every way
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
                unknown[0] = True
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

    def thread(self, node, target):
        """Where the jump from node to target can go instead (an address),
        with the number of blocks skipped; None if nowhere."""
        st, guard = self._exit(node, target)
        # What holds where the jump runs.
        guards = [] if guard.is_true() else [guard]
        return self._walk(st, target, guards, frozenset())

    def _walk(self, st, pos, guards, changed, avoid=range(0)):
        """The farthest place the walk from st at pos reaches through
        decided branches and pure code, once one conditional branch is
        decided, where what it changed (from changed on) is dead: (address,
        blocks walked), or None. guards: what holds at pos; avoid: the
        addresses it may not end in (the bytes to be rewritten)."""
        guards = list(guards)
        best, seen, decided = None, set(), 0
        for k in range(STEPS):
            if (decided and pos not in avoid
                    and not self.lv.live(pos, changed)
                    and self.slots_dead(pos, st.globals["written"])):
                best = (pos, k)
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
                        or any(self.patches.get(a, {}).get("kind")
                               == "branch" for a in insns))
            pos = nxt.regs.pc.concrete_value
            st = nxt
        return best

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
        it may take) for each direct unconditional jump at the end of a
        live node whose target is not a function."""
        arch, lv = self.arch, self.lv
        for node in nodes:
            if not self._candidate(node):
                continue
            a = node.instruction_addrs[-1]
            i = lv.insn(a)
            t = None if i is None else arch.jump_target(i)
            if t is None or t in self.tails or not self.obj.contains_addr(t):
                continue
            p = self.patches.get(a)
            yield node, i, t, len(p["bytes"]) if p else i.size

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
        if addr == node.addr:
            return st, claripy.true()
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
        return out[0], out[0].history.jump_guard

    def thread_select(self, node, insn, sel, room):
        """Where execution goes after the select sel, in node, when its
        condition holds and when it fails, if both are found: the select
        and the code after it to the end of node can then be replaced by
        a conditional branch and a jump. (to, else, blocks walked) or
        None."""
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
        # The branch, run where it is put, goes to `to` exactly when the
        # select would have moved its first operand.
        succs = self._run(start, p, len(code), 1, data=code)
        taken = [s.history.jump_guard for s in succs.all_successors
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
            v = mem.constant(address.concrete_value, n)
            return None if v is None else claripy.BVV(v, n * 8)
        solver = new_solver(s.solver.constraints)
        addrs = (PathProver._few(solver, address, LIMIT * 8)
                 if may_hold(solver) else None)
        vals = [mem.constant(a, n) for a in addrs or ()]
        if not vals or any(v is None for v in vals):
            return None
        e = claripy.BVV(vals[-1], n * 8)
        for a, v in zip(addrs[-2::-1], vals[-2::-1]):
            e = claripy.If(address == a, claripy.BVV(v, n * 8), e)
        return e

    def _indirect_hooks(self):
        """Loads and stores for the old and new code of an indirect jump:
        a load returns a stack slot's value, else what the file fixes, else
        a fresh symbol; each load is recorded with whether it may fault,
        each store in order ("loads", "stores")."""
        def load(s, n, address):
            safe = (self._safe_load(s, n, address)
                    or self._static_value(s, n, address) is not None)
            s.globals["loads"] = s.globals["loads"] + (
                (s.scratch.ins_addr, safe),)

            def symbol(prefix):
                v = self._static_value(s, n, address)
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
        for k in range(len(insns) - 1, max(-1, len(insns) - 1 - TRIES_IND),
                       -1):
            if any(addrs[k] <= t < end for t in targets):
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
        lv = self.lv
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
        # Drop what can be dropped; keep what the check finds needed.
        drop = set()
        for i in tail:
            eff = lv.effects(i.address, lv.bytes_at(i.address))
            if eff is not None and eff.mem != "store" and not eff.exits:
                drop.add(i.address)
        unsafe = {a for a, safe in old.globals["loads"] if not safe}
        drop -= unsafe
        for _ in range(len(tail) + 1):
            kept = [i for i in tail if i.address not in drop]
            body = self._moved(kept, p)
            if body is None or len(body) >= end - p:
                return None
            room = end - p - len(body)
            new = self._indirect_code(st, guards, solver, conds, body, p,
                                      room, targets)
            if new is None:
                return None
            code, to, other = new
            verdict = self._indirect_same(st, guards, solver, old, conds,
                                          code, p, drop, tail)
            if verdict is True:
                return p, code, to, other
            if not verdict:
                return None
            drop -= verdict
        return None

    def _indirect_code(self, st, guards, solver, conds, body, p, room,
                       targets):
        """body, then a jump to the one target, or a branch whose
        condition, on the state after body, holds exactly when the old
        code goes to its target, and a jump to the other: (bytes, to,
        else) or None."""
        arch = self.arch
        q = p + len(body)
        if len(targets) == 1:
            try:
                code = arch.taken(types.SimpleNamespace(address=q, size=room),
                                  targets[0])
            except ValueError:
                return None
            return body + self._pad(code, room), targets[0], None
        mid = self._run(st.copy(), p, len(body), data=body) if body else None
        if mid is not None:
            mids = [s for s in mid.all_successors
                    if not s.history.jump_guard.is_false()]
            if len(mids) != 1 or mids[0].history.jumpkind != "Ijk_Boring":
                return None
            mid = mids[0]
        else:
            mid = st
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
                    succs = self._run(mid.copy(), q, len(code), num=1,
                                      data=code).all_successors
                    taken = [s.history.jump_guard for s in succs
                             if s.history.jumpkind == "Ijk_Boring"
                             and not s.regs.pc.symbolic
                             and s.regs.pc.concrete_value == to]
                    if len(taken) != 1:
                        continue
                    g = taken[0]
                if self._equivalent(solver, g, c):
                    return body + code, to, other
        return None

    def _branch_and_jump(self, form, q, to, other, room):
        """At q, room bytes: the branch form to `to`, then a jump to
        other, then nops; None if they do not fit or reach."""
        arch = self.arch
        for size in ((2, 6) if arch.name == "x86-64" else (4,)):
            try:
                branch = arch.branch_form(form, q, to, size)
                if len(branch) > size:
                    continue
                jump = arch.taken(types.SimpleNamespace(
                    address=q + size, size=room - size), other)
            except ValueError:
                continue
            if size + len(jump) > room:
                continue
            return self._pad(branch + jump, room)
        return None

    def _pad(self, code, room):
        """code, then nops (never run) to room bytes."""
        n = room - len(code)
        if self.arch.name == "x86-64":
            return code + self.arch.nops(n)
        return code + self.arch.NOP.to_bytes(4, "little") * (n // 4)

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

    @staticmethod
    def _equivalent(solver, g, c):
        """Whether g holds exactly when c does, given the guards."""
        return not may_hold(solver, g != c)

    def _indirect_same(self, st, guards, solver, old, conds, code, p, drop,
                       tail):
        """Whether the new code, run where the old one was, goes where it
        went, made the same stores, and left the same value in every unit
        (register byte, flag) live where it goes. True if so; else the
        dropped instructions to keep (a set, empty if none would help)."""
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

    def run(self, nodes, function_name):
        """Thread every select it can, then every jump it can (but those
        in the bytes of a threaded select); returns the records, by
        address."""
        out, rewritten = {}, set()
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
            self._record(insn.address, code)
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
            self._record(p, code)
            rewritten |= set(range(p, jump.address + jump.size))
            out[p] = {
                "function": function_name(node),
                "addr": f"{p:#x}", "insn_addr": p,
                "insn": f"{jump.mnemonic} {jump.op_str}".strip(),
                "select": f"{sel.address:#x}",
                "to": f"{to:#x}", "else": f"{other:#x}",
                "blocks_skipped": blocks, "bytes": code}
        for node, insn, target, size in self.jumps(nodes):
            if insn.address in rewritten:
                continue
            try:
                found = self.thread(node, target)
            except _Stop:
                continue
            if found is None:
                continue
            to, blocks = found
            slot = types.SimpleNamespace(address=insn.address, size=size)
            try:
                code = self.arch.taken(slot, to)
            except ValueError:
                continue  # too far for the bytes the jump has
            self._record(insn.address, code)
            out[insn.address] = {
                "function": function_name(node),
                "addr": f"{insn.address:#x}", "insn_addr": insn.address,
                "insn": f"{insn.mnemonic} {insn.op_str}".strip(),
                "from": f"{target:#x}", "to": f"{to:#x}",
                "blocks_skipped": blocks, "bytes": code}
        for node, jump, targets in self.indirect(nodes, rewritten):
            try:
                found = self.rewrite_indirect(node, jump, targets)
            except _Stop:
                continue
            if found is None:
                continue
            p, code, to, other = found
            self._record(p, code)
            rewritten |= set(range(p, jump.address + jump.size))
            rec = {"function": function_name(node),
                   "addr": f"{p:#x}", "insn_addr": p, "kind": "indirect",
                   "insn": f"{jump.mnemonic} {jump.op_str}".strip(),
                   "jump": f"{jump.address:#x}", "to": f"{to:#x}",
                   "blocks_skipped": 0, "bytes": code}
            if other is not None:
                rec["else"] = f"{other:#x}"
            out[p] = rec
        return out


def thread_jumps(proj, arch, graph, prop, lv, patches, tails, function_name):
    """Thread the jumps of the live code (see the module's docstring).
    Returns ({jump address: record}, the Threader, for its counts)."""
    t = Threader(proj, arch, graph, prop, lv, patches, tails)
    nodes = sorted(graph.cfg.model.nodes(), key=lambda n: n.addr)
    return t.run(nodes, function_name), t

