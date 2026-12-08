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
  register: no store, call, return, system call, division or barrier),
  and its loads cannot fault: they read the function's frame, between
  the stack pointer and the stack pointer at the function's start;
- the registers and flags it changes are dead at B (liveness.py).

The jump then goes where the execution went, minus code that has no
effect. Each jump is threaded as far as it can go: to the last block of
the walk where the changes are dead, once a conditional branch has been
decided on the way (a jump to a jump is left as it is).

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

Nothing else changes: the dispatcher stays, for the jumps not threaded.
TODO: the dispatcher of -O0 code stores the state it compares into the
frame (threading it needs the liveness of stack slots); a shared tail
whose block has no instruction to give up for the room (on x86-64 a jcc
and a jmp to far places take 11 bytes) is not threaded.

The walk runs on the code as patched so far (the proven branches and
selects, and what was threaded before): each patch keeps the behaviour
of the code it is applied to, and the values of the registers the walk
reads (they are live at A's exit) are those of the code before it.
"""

import bisect
import types

from angr import claripy

from .common import blank_state, select_condition
from .stack import Frames

STEPS = 64  # blocks walked from the target of a jump
TRIES = 3  # tails of a block tried for a branch on a shared select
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
        self.steps = 0
        self.errors = {}

    # The code as patched.

    def code(self, addr, n):
        """n bytes from addr, with the patches applied."""
        try:
            data = bytearray(self.proj.loader.memory.load(addr, n))
        except KeyError:
            return b""
        i = bisect.bisect_left(self.keys, addr)
        while i < len(self.keys) and self.keys[i] < addr + len(data):
            a = self.keys[i]
            c = self.lv.code[a]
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
        function's frame at or above the stack pointer. Not at a constant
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
        return top is not None and top[0] == loc[0] and loc[1] >= top[1]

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

    def _run(self, st, addr, size=None, num=None, data=None):
        """The successors of st at addr over the patched bytes, or over
        data (one VEX block, or num instructions in size bytes)."""
        self.steps += 1
        data = data or self.code(addr, size or 400)
        if not data:
            raise _Stop("no code")
        kw = {"num_inst": num} if num else {}
        try:
            return self.proj.factory.successors(st, insn_bytes=data, **kw)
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
        are checked (_walk_loads) and whose stores are not recorded (a
        block that stores stops the walk)."""
        self.frames.below_sp(s)
        values = {r.name: s.registers.load(r.name) for r in self.prop.regs}
        st = blank_state(self.proj, addr, values, self._walk_loads(),
                         None, self.frames.below_sp)
        Frames.start(st, s.globals["slots"], s.globals["escaped"])
        st.globals["unsafe"] = False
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
            if not (arch.jump_target(i) is not None or arch.is_cond(i)
                    or arch.is_nop(i) or i.mnemonic in arch.pure
                    or i.mnemonic in getattr(arch, "LOADS", ())):
                raise _Stop(f"{i.mnemonic} is not pure")
            if eff.mem == "store":
                raise _Stop("store")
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
            if not g.is_true():
                solver = claripy.Solver()
                solver.add(guards)
                if not solver.satisfiable(extra_constraints=[g]):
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
                    and not self.lv.live(pos, changed)):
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
            decided += self.arch.is_cond(self.lv.insn(insns[-1]))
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

    def _at(self, node, addr):
        """The state at addr, inside node, from the propagation's values
        at node's entry, and what holds there."""
        prop = self.prop
        st = blank_state(self.proj, node.addr, prop.entry[node.addr],
                         prop._loads(), self.frames.store,
                         self.frames.below_sp)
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
        solver = claripy.Solver()
        solver.add(guards)
        if (len(taken) != 1 or solver.satisfiable(
                extra_constraints=[taken[0] != cond[0]])):
            return None
        return p, code, to, other, max(k1, k2)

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
        return out


def thread_jumps(proj, arch, graph, prop, lv, patches, tails, function_name):
    """Thread the jumps of the live code (see the module's docstring).
    Returns ({jump address: record}, the Threader, for its counts)."""
    t = Threader(proj, arch, graph, prop, lv, patches, tails)
    nodes = sorted(graph.cfg.model.nodes(), key=lambda n: n.addr)
    return t.run(nodes, function_name), t

