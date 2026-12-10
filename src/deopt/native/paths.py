"""Path prover: symbolic execution of short paths that end at the branch.

The branch at the end of block B is first run from a state that assumes
nothing at B's start. If both sides stay feasible, the prover goes back to
B's predecessors and runs each path P -> B (path-sensitive: the guards of
the edges taken along it are kept), as long as every way into P is a known
edge, and so on up to a depth. A side is infeasible if it is infeasible on
every path. Each path starts from the register values the propagation
prover carried to its first block (entry, set each round; they hold on
every way into that block), or from a state that assumes nothing, so it
covers every execution that ends with that path. With those values a path
can use an input computed many blocks before it (through a loop) together
with the guards along it, which neither prover has alone: an `or` that
substitution turned into `(a & b) | (a ^ b)` needs the guard of the first
test to prove the second.

Each path also starts from the stack slots the propagation carried to its
first block (stack.py), and its loads and stores in the frame follow the
same rules as there (Frames): a value the code keeps in its frame (an -O0
build keeps every variable there, the address of a table of jump targets
too) is the one it stored, as far as the propagation knows it at the
path's start, then along the path. At a call on the path every slot is
dropped, and the frame escapes if the call may read an address in it.

A load from a constant address in the file returns what the file fixes
there (jumps.StaticMemory): bytes that no one may write (read-only, and
neither a relocation nor the dynamic linker writes them), and under the
assumptions asked for, the slots of private tables and the objects of
private data (private.py). Any other load returns a fresh symbol.

The same paths answer two other questions: whether the condition of a
conditional select (`csel`, `cmov`) is constant, and where an indirect
jump that angr left open can go (jumps.py).
"""

import collections
import copy

from angr import claripy

from .arch import arch_of
from .common import (
    BOTH,
    blank_state,
    feasible_sides,
    havoc_values,
    load_base,
    may_hold,
    new_solver,
    rebase,
    registers,
    select_condition,
    solutions,
    successors,
)
from .jumps import LIMIT
from .stack import Frames

SOME = 32  # targets listed before looking at how the target is computed


class Unknown(Exception):
    """The way into a block, or the code in it, is not known well enough."""


def _conjuncts(e):
    if e.op == "And":
        for a in e.args:
            yield from _conjuncts(a)
    else:
        yield e


class PathProver:
    def __init__(self, proj, graph, depth):
        self.proj, self.depth = proj, depth
        self.arch = arch_of(proj)
        self.g = graph
        self.cache = {}
        self.entry = {}  # block address -> {register: value}, from propagate
        # Its stack slots and whether the frame escaped, on entry to each
        # block, and its stack.Frames (a copy: walks record nothing in it).
        self.slots, self.escaped, self.frames = {}, {}, None
        self.loads = {}  # its load symbols -> (constant address, bytes)
        self.memory = None  # jumps.StaticMemory
        # Facts assumed at the start of the last block of every path: a
        # function of the state there, returning constraints (query.py).
        self.facts = None
        self.steps = 0
        self.errors = collections.Counter()  # paths angr could not run

    def seed(self, prop):
        """Start the paths from what the propagation prop carried to each
        block: its registers, its stack slots, and where its loads from
        constant addresses read."""
        self.entry, self.loads = prop.entry, prop.load_address
        self.slots, self.escaped = prop.slots, prop.escaped
        self.frames = copy.copy(prop.frames)
        self.frames.moved, self.frames.readers = set(), {}
        self.frames.reading, self.frames.stale = None, set()

    def _load(self, s, n, address):
        """What the file fixes about the n bytes at address
        (jumps.StaticMemory), if it is a constant address in the file;
        else a fresh symbol."""
        if self.memory is not None:
            a = rebase(self.proj, address)
            if a is not None and not a.symbolic:
                v = self.memory.value(a.concrete_value, n)
                if v is not None:
                    return v
        return claripy.BVS("mem", n * 8)

    def _frame_load(self, other, unknown):
        """A load_symbol that reads the frame's slots (stack.Frames.load),
        and memory elsewhere with other. A value nothing fixes is a fresh
        symbol, whose name is added to unknown if it is a set."""
        frames = self.frames

        def load(s, n, address):
            if frames is None or not frames.reads_frame(address):
                return other(s, n, address)

            def symbol(prefix):
                v = claripy.BVS(f"{prefix}mem", n * 8)
                if unknown is not None:
                    unknown.add(v.args[0])
                return v
            return frames.load(s, n, address, symbol)
        return load

    def entries(self, node):
        """The live blocks that jump or fall into node; Unknown if node
        can be entered in a way the graph does not show."""
        g = self.g
        if node.addr in g.roots:
            raise Unknown(g.root_reason(node))
        preds = g.cfg.model.get_predecessors_and_jumpkinds(
            node, excluding_fakeret=False)
        out = []
        for p, kind in preds:
            if kind == "Ijk_FakeRet":
                if not p.block or not p.block.capstone.insns:
                    raise Unknown("odd return edge")
                last = p.block.capstone.insns[-1].insn
                if (not self.arch.is_call(last)
                        or self.arch.fall(last) != node.addr):
                    raise Unknown("odd return edge")
            elif kind != "Ijk_Boring":
                raise Unknown(f"entered by {kind}")
            if p.addr in g.live and (p.addr, node.addr) not in g.dead:
                out.append(p)
        return out

    def _after_call(self, st, ret_addr):
        """The state at the return of the call whose successor is st: the
        callee-saved registers as they were, every other one unknown; no
        stack slot (the callee may write its stack arguments, which are in
        the caller's frame), and the frame escaped if the call may read an
        address in it (stack.Frames.call_escapes)."""
        s = st.copy()
        if self.frames is not None:
            values = {r.name: st.registers.load(r.name)
                      for r in registers(self.proj.arch)}
            s.globals["escaped"] = (
                s.globals["escaped"]
                or self.frames.call_escapes(values, s.globals["slots"]))
            s.globals["slots"] = {}
        for r in registers(self.proj.arch):
            if r.name in self.arch.callee_saved:
                continue
            if r.name == "cc_op":
                s.registers.store("cc_op", claripy.BVV(0, 64))
            else:
                s.registers.store(r.name,
                                  claripy.BVS(f"ret_{r.name}", r.size * 8))
        if self.arch.ret_sp:  # the return pops what the call pushed
            s.regs.sp = s.regs.sp + self.arch.ret_sp
        s.regs.pc = claripy.BVV(ret_addr, 64)
        return s

    def _is_call_to(self, node, nxt):
        if not node.block.capstone.insns:
            return False
        last = node.block.capstone.insns[-1].insn
        return self.arch.is_call(last) and self.arch.fall(last) == nxt.addr

    def _walk(self, path, load=None, unknown=None):
        """The state at the start of the last block of path, and the
        guards of the edges taken along it. load reads memory outside the
        frame; unknown, if a set, gets the names of the fresh symbols
        loads from the frame return."""
        values = (self.entry.get(path[0].addr)
                  or havoc_values(self.proj.arch, "in"))
        load = self._frame_load(load or self._load, unknown)
        frames = self.frames
        if frames is None:
            st = blank_state(self.proj, path[0].addr, values, load)
        else:
            # A block the propagation did not reach starts escaped.
            st = blank_state(self.proj, path[0].addr, values, load,
                             frames.store, frames.below_sp)
            Frames.start(st, self.slots.get(path[0].addr, {}),
                         self.escaped.get(path[0].addr, True))
        guards = []
        for node, nxt in zip(path, path[1:]):
            self.steps += 1
            succs = successors(self.proj, st,
                               num_inst=len(node.instruction_addrs))
            if self._is_call_to(node, nxt):
                calls = [s for s in succs.all_successors
                         if s.history.jumpkind == "Ijk_Call"]
                if len(calls) != 1 or not calls[0].history.jump_guard.is_true():
                    raise Unknown("call not lifted")
                st = self._after_call(calls[0], nxt.addr)
                continue
            exits = succs.all_successors
            for s in exits:
                if s.history.jumpkind != "Ijk_Boring":
                    raise Unknown(f"exit {s.history.jumpkind}")
            if len(exits) == 1 and self._indirect(node):
                # An indirect jump: on this path it goes to nxt, where the
                # code runs.
                guards.append(exits[0].regs.pc
                              == load_base(self.proj) + nxt.addr)
                st = exits[0].copy()
                st.regs.pc = claripy.BVV(nxt.addr, 64)
                continue
            to = []
            for s in exits:
                if s.regs.pc.symbolic:
                    raise Unknown("symbolic exit")
                if (s.regs.pc.concrete_value == nxt.addr
                        and not s.history.jump_guard.is_false()):
                    to.append(s)
            if not to:
                raise Unknown("path edge not lifted")
            # Two exits to nxt (a branch to the next instruction): the edge
            # is taken under either guard, but each state holds its own.
            if len(to) > 1:
                raise Unknown("two exits to one block")
            st = to[0]
            guards.append(st.history.jump_guard)
        if self.facts is not None:
            guards = guards + self.facts(st)
        return st, guards

    def _indirect(self, node):
        """Whether node ends with an indirect jump."""
        insns = node.block.capstone.insns if node.block else ()
        if not insns:
            return False
        return self.arch.is_jump_register(insns[-1].insn)

    @staticmethod
    def _only(guards, states):
        """Raise Unknown if angr constrained a state beyond the guards."""
        allowed = {c.hash() for x in guards for c in _conjuncts(x)}
        for s in states:
            for c in s.solver.constraints:
                if not c.is_true() and c.hash() not in allowed:
                    raise Unknown("constraint added during execution")

    def _branch(self, path, target, fall):
        """The sides of the last block's branch feasible along path."""
        st, guards = self._walk(path)
        self.steps += 1
        succs = successors(self.proj, st,
                           num_inst=len(path[-1].instruction_addrs))
        exits = {}
        for s in succs.all_successors:
            if s.history.jumpkind != "Ijk_Boring":
                raise Unknown(f"exit {s.history.jumpkind}")
            if s.regs.pc.symbolic:
                raise Unknown("symbolic exit")
            exits[s.regs.pc.concrete_value] = s
        if set(exits) != {target, fall}:
            raise Unknown("unexpected exits")
        g = exits[target].history.jump_guard
        self._only([*guards, g, claripy.Not(g)], exits.values())
        return feasible_sides(g, guards)

    def _select(self, path, sel):
        """Whether the condition of the select sel, in the last block of
        path, can hold (TAKEN) and can fail (NOT_TAKEN) along path."""
        st, guards = self._walk(path)
        self.steps += 1
        k = path[-1].instruction_addrs.index(sel.address)
        if k:
            succs = successors(self.proj, st, num_inst=k)
            succs = succs.all_successors
            if (len(succs) != 1 or succs[0].history.jumpkind != "Ijk_Boring"
                    or succs[0].regs.pc.symbolic
                    or succs[0].regs.pc.concrete_value != sel.address):
                raise Unknown("select not reached in one way")
            st = succs[0]
        res = select_condition(self.proj, st, sel)
        if res is None:
            raise Unknown("select not lifted")
        self._only(guards, [res[1]])
        return feasible_sides(res[0], guards)

    @staticmethod
    def _few(solver, e, span):
        """The values e can take under solver's constraints, if there are
        at most LIMIT of them, within span of one another; else None.
        (Listing the values of an expression that nothing bounds would
        take LIMIT queries to find that out.) None too if the solver runs
        out of time."""
        values = solutions(solver, e, 2)
        if values is None or len(values) < 2:
            return None if values is None else list(values)
        if may_hold(solver, claripy.UGT(e - values[0] + span, 2 * span)):
            return None
        values = solutions(solver, e, LIMIT + 1)
        return None if values is None or len(values) > LIMIT else list(values)

    @staticmethod
    def _value_variables(e):
        """The symbols e's value is computed from, other than to choose
        between the sides of an if-then-else."""
        seen, out, work = set(), set(), [e]
        while work:
            x = work.pop()
            if not isinstance(x, claripy.ast.Base) or x.hash() in seen:
                continue
            seen.add(x.hash())
            if x.op == "BVS":
                out.add(x.args[0])
            elif x.op == "If":
                work.extend(x.args[1:])
            else:
                work.extend(x.args)
        return out

    def _static_load(self, s, n, address, unknown):
        """A load for _targets: what the file fixes about the bytes read
        (jumps.StaticMemory), else a fresh symbol, whose name is added to
        unknown. If the guards so far leave the address few values, all
        in read-only memory, the value is the one at the address it
        has. Only an address in the file (common.rebase) is read."""
        mem = self.memory
        fresh = claripy.BVS("mem", n * 8)
        address = rebase(self.proj, address)
        if address is None:
            unknown.add(fresh.args[0])
            return fresh
        if not address.symbolic:
            a = address.concrete_value
            v = mem.value(a, n)
            if v is not None:
                return v
            if mem.pointer(a, n):
                return claripy.BVS(f"got_{a:x}", 64, explicit_name=True)
            unknown.add(fresh.args[0])
            return fresh
        solver = new_solver(s.solver.constraints)
        addrs = (self._few(solver, address, LIMIT * 8)
                 if may_hold(solver) else None)
        vals = [mem.value(a, n) for a in addrs or ()]
        if not vals or any(v is None for v in vals):
            unknown.add(fresh.args[0])
            return fresh
        e = vals[-1]
        for a, v in zip(addrs[-2::-1], vals[-2::-1]):
            e = claripy.If(address == a, v, e)
        return e

    def _static(self, e):
        """e with the propagation prover's load symbols replaced by what
        the file fixes about the address they were read from."""
        for name in e.variables:
            if name not in self.loads:
                continue
            a, n = self.loads[name]
            v = self.memory.value(a, n)
            if v is not None:
                new = v
            elif self.memory.pointer(a, n):
                new = claripy.BVS(f"got_{a:x}", 64, explicit_name=True)
            else:
                continue
            e = e.replace(claripy.BVS(name, n * 8, explicit_name=True), new)
        return e

    def _targets(self, path):
        """The addresses the indirect jump that ends path can go to along
        it (frozenset; of a pointer from the GOT, only the definition in
        this file). Unknown if they cannot be listed."""
        unknown = set()
        st, guards = self._walk(
            path, lambda s, n, a: self._static_load(s, n, a, unknown),
            unknown)
        self.steps += 1
        succs = successors(self.proj, st, num_inst=len(
            path[-1].instruction_addrs)).all_successors
        if len(succs) != 1 or succs[0].history.jumpkind != "Ijk_Boring":
            raise Unknown("not one jump")
        self._only(guards, succs)
        solver = new_solver(guards)
        if not may_hold(solver):
            return frozenset()  # no execution takes this path
        pc = self._static(succs[0].regs.pc)
        if pc.op == "BVS":
            name = next(iter(pc.variables))
            if not name.startswith("got_"):
                raise Unknown("jump to an unknown value")
            here = self.memory.pointer(int(name[4:], 16), 8)[1]
            return frozenset(() if here is None else (here,))
        # Where the jump goes in the file: pc is where the code runs.
        pc = rebase(self.proj, pc)
        if pc is None:
            raise Unknown("jump to an address not in the file")
        if not pc.symbolic:
            return frozenset({pc.concrete_value})
        values = solutions(solver, pc, SOME + 1)
        if values is None:
            raise Unknown("the solver ran out of time")
        if len(values) <= SOME:
            return frozenset(values)
        # More than a few: not worth listing if the target is computed
        # from memory that may hold anything (an entry of a table that
        # the program can write).
        if self._value_variables(pc) & unknown:
            raise Unknown("jump to a value read from memory")
        values = self._few(solver, pc, 2 ** 28)
        if values is None:
            raise Unknown("too many targets")
        return frozenset(values)

    def _extend(self, path, key, final, top):
        """final(path); if that is top (nothing known: both sides, or no
        list of targets), the union of the same over the paths that enter
        path, up to the depth."""
        k = (tuple(n.addr for n in path), key)
        if k in self.cache:
            return self.cache[k]
        try:
            res = final(path)
        except Unknown:
            res = top
        except Exception as e:  # noqa: BLE001  angr could not model the code
            self.errors[f"{type(e).__module__}.{type(e).__name__}"] += 1
            res = top
        if res == top and len(path) <= self.depth:
            try:
                res = frozenset()
                for p in self.entries(path[0]):
                    more = self._extend([p, *path], key, final, top)
                    res = top if more == top else res | more
                    if res == top:
                        break
            except Unknown:
                res = top
        self.cache[k] = res
        return res

    def sides(self, path, target, fall):
        """The feasible sides of the branch that ends path."""
        return self._extend(path, target,
                            lambda p: self._branch(p, target, fall), BOTH)

    def select_sides(self, node, sel):
        """Whether the condition of the select sel in node can hold
        (TAKEN) and can fail (NOT_TAKEN)."""
        return self._extend([node], ("select", sel.address),
                            lambda p: self._select(p, sel), BOTH)

    def targets(self, node):
        """The addresses the indirect jump that ends node can go to
        (frozenset), or None if they cannot be listed."""
        return self._extend([node], "jump", self._targets, None)

    def forget_unproven(self):
        """Drop cached failures (call after the graph lost edges, or when
        the values paths start from got more precise)."""
        self.cache = {k: v for k, v in self.cache.items()
                      if v != BOTH and v is not None}
