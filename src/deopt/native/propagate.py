"""Propagation prover: symbolic register values carried over the CFG.

Every live block entry gets, for each register, either one expression that
holds on every live way in, or a fresh symbol phi_<block>_<reg>. Memory
loads give symbols ld_<insn>_<n>; stores are dropped. A symbol made at a
block names the value of that block's latest execution, so on entry to the
block any value that mentions one of its symbols is replaced by a phi (it
would be a copy from an earlier execution). The branch at the end of a
block is constant if its guard over these expressions is valid or
unsatisfiable; no path condition is used, so the result holds on every
path.

This proves predicates whose inputs are computed blocks earlier and carried
through loops that do not change them, which bounded paths cannot reach.
"""

import collections

from angr import claripy

from .arch import arch_of
from .common import blank_state, feasible_sides, registers, same

TOP = object()
MAX_DEPTH = 48  # larger expressions become a phi


class Propagator:
    def __init__(self, proj, graph):
        self.proj, self.g = proj, graph
        self.regs = registers(proj.arch)
        self.reg = {r.name: r for r in self.regs}
        self.arch = arch_of(proj)
        self.sp = proj.arch.register_names[proj.arch.sp_offset]
        self.entry = {}  # block address -> {register: expression}
        self.steps = 0
        self.consts = {}  # expression hash -> its only value, or None
        self.errors = collections.Counter()  # blocks angr could not run
        self.load_address = {}  # ld_ symbol -> the constant address read

    def _fold(self, v):
        """v, or the constant it equals for every assignment. Two paths
        often compute the same constant from different loads (an opaque
        predicate repeated); as expressions they differ, as constants
        they merge."""
        if v.concrete or v.op == "BVS" or v.depth > MAX_DEPTH:
            return v
        key = (v.hash(), v.variables, v.depth)  # as same() compares
        if key not in self.consts:
            values = claripy.Solver().eval(v, 2)
            self.consts[key] = values[0] if len(values) == 1 else None
        c = self.consts[key]
        return v if c is None else claripy.BVV(c, v.size())

    def _phi(self, addr, reg):
        return claripy.BVS(f"phi_{addr:x}_{reg.name}", reg.size * 8,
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
        """A load_symbol for one execution of a block: the n-th load of an
        instruction is ld_<insn>_<n> (ldp loads twice). Constant addresses
        are recorded in load_address."""
        counts = {}

        def load(s, n, address):
            ins = s.scratch.ins_addr
            k = counts.get(ins, 0)
            counts[ins] = k + 1
            name = f"ld_{ins:x}_{k}"
            if not address.symbolic:
                self.load_address[name] = (address.concrete_value, n)
            return claripy.BVS(name, n * 8, explicit_name=True)
        return load

    @staticmethod
    def _made_at(node):
        lo, hi = node.addr, node.addr + node.size
        tag = f"phi_{node.addr:x}_"

        def made_here(v):
            for name in v.variables:
                if name.startswith(tag):
                    return True
                if (name.startswith("ld_")
                        and lo <= int(name.split("_")[1], 16) < hi):
                    return True
            return False
        return made_here

    def _step(self, node):
        self.steps += 1
        st = blank_state(self.proj, node.addr, self.entry[node.addr],
                         self._loads())
        try:
            return self.proj.factory.successors(
                st, num_inst=len(node.instruction_addrs))
        except Exception as e:  # noqa: BLE001  angr could not model the code
            self.errors[f"{type(e).__module__}.{type(e).__name__}"] += 1
            return None

    def _merge(self, node, incoming):
        """Merge incoming {register: expression or TOP} into the entry of
        node. True if the entry changed."""
        made_here = self._made_at(node)
        cur = self.entry.get(node.addr)
        new = {}
        for r in self.regs:
            v = incoming[r.name]
            if v is TOP or v.depth > MAX_DEPTH or made_here(v):
                v = self._phi(node.addr, r)
            if cur is not None and not same(cur[r.name], v):
                v = self._phi(node.addr, r)
            new[r.name] = v
        new = self._known_op(node.addr, new)
        if cur is not None and all(same(cur[k], new[k]) for k in new):
            return False
        self.entry[node.addr] = new
        return True

    def solve(self):
        g = self.g
        work = []
        for n in g.cfg.model.graph.nodes:
            if n.addr in g.live and n.addr in g.roots and n.block:
                self.entry[n.addr] = self._known_op(
                    n.addr, {r.name: self._phi(n.addr, r) for r in self.regs})
                work.append(n)
        queued = {n.addr for n in work}
        while work:
            n = work.pop(0)
            queued.discard(n.addr)
            succs = self._step(n)
            out = {}
            if succs is not None:
                for s in succs.all_successors:
                    vals = {r.name: self._fold(s.registers.load(r.name))
                            for r in self.regs}
                    if s.history.jumpkind == "Ijk_Call":
                        out["call"] = vals
                    elif (s.history.jumpkind == "Ijk_Boring"
                          and not s.regs.pc.symbolic):
                        out[s.regs.pc.concrete_value] = vals
            for m, kind in g.cfg.model.get_successors_and_jumpkinds(
                    n, excluding_fakeret=False):
                if (m.addr not in g.live or m.addr in g.roots
                        or (n.addr, m.addr) in g.dead or not m.block):
                    continue
                if kind == "Ijk_Boring":
                    vals = out.get(m.addr)
                    inc = vals or {r.name: TOP for r in self.regs}
                elif kind == "Ijk_FakeRet":
                    vals = out.get("call")
                    inc = {r.name: (vals[r.name] if vals and
                                    r.name in self.arch.callee_saved else TOP)
                           for r in self.regs}
                    if vals and self.arch.ret_sp:  # the return pops it
                        inc[self.sp] = self._fold(
                            vals[self.sp] + self.arch.ret_sp)
                else:
                    continue
                if self._merge(m, inc) and m.addr not in queued:
                    work.append(m)
                    queued.add(m.addr)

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
        return feasible_sides(guard)
