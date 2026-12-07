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
"""

import collections

from angr import claripy

from .arch import arch_of
from .common import (
    BOTH,
    blank_state,
    feasible_sides,
    havoc_values,
    registers,
)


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
        self.steps = 0
        self.errors = collections.Counter()  # paths angr could not run

    def _load(self, s, n, _address):
        return claripy.BVS("mem", n * 8)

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
        callee-saved registers as they were, every other one unknown."""
        s = st.copy()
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

    def run(self, path, target, fall):
        """The sides of the last block's branch feasible along path."""
        values = (self.entry.get(path[0].addr)
                  or havoc_values(self.proj.arch, "in"))
        st = blank_state(self.proj, path[0].addr, values, self._load)
        guards = []
        for i, node in enumerate(path):
            self.steps += 1
            succs = self.proj.factory.successors(
                st, num_inst=len(node.instruction_addrs))
            if i + 1 < len(path) and self._is_call_to(node, path[i + 1]):
                calls = [s for s in succs.all_successors
                         if s.history.jumpkind == "Ijk_Call"]
                if len(calls) != 1 or not calls[0].history.jump_guard.is_true():
                    raise Unknown("call not lifted")
                st = self._after_call(calls[0], path[i + 1].addr)
                continue
            exits = {}
            for s in succs.all_successors:
                if s.history.jumpkind != "Ijk_Boring":
                    raise Unknown(f"exit {s.history.jumpkind}")
                if s.regs.pc.symbolic:
                    raise Unknown("symbolic exit")
                exits[s.regs.pc.concrete_value] = s
            if i + 1 < len(path):
                st = exits.get(path[i + 1].addr)
                if st is None:
                    raise Unknown("path edge not lifted")
                guards.append(st.history.jump_guard)
                continue
            if set(exits) != {target, fall}:
                raise Unknown("unexpected exits")
            g = exits[target].history.jump_guard
            # angr must not have constrained the state beyond the guards.
            allowed = {c.hash() for x in [*guards, g, claripy.Not(g)]
                       for c in _conjuncts(x)}
            for s in exits.values():
                for c in s.solver.constraints:
                    if not c.is_true() and c.hash() not in allowed:
                        raise Unknown("constraint added during execution")
            return feasible_sides(g, guards)
        raise Unknown("empty path")

    def sides(self, path, target, fall):
        key = (tuple(n.addr for n in path), target)
        if key in self.cache:
            return self.cache[key]
        try:
            res = self.run(path, target, fall)
        except Unknown:
            res = BOTH
        except Exception as e:  # noqa: BLE001  angr could not model the code
            self.errors[f"{type(e).__module__}.{type(e).__name__}"] += 1
            res = BOTH
        if res == BOTH and len(path) <= self.depth:
            try:
                res = frozenset()
                for p in self.entries(path[0]):
                    res |= self.sides([p, *path], target, fall)
                    if res == BOTH:
                        break
            except Unknown:
                res = BOTH
        self.cache[key] = res
        return res

    def forget_unproven(self):
        """Drop cached failures (call after the graph lost edges)."""
        self.cache = {k: v for k, v in self.cache.items() if v != BOTH}
