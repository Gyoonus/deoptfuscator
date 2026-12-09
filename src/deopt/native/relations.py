"""Relations between registers that hold on every way into a block.

The propagation (propagate.py) gives each register, at a block's entry,
one expression over symbols, or a phi when the ways in disagree. A phi
loses what ties registers together. Flattened code built at -O2 selects
the next state into a register in one block (x17 = x8 even ? C11 : C10),
and a case reached through the dispatcher copies it into the state
register. The dispatcher merges ways from different rounds of the loop,
so x17 and x8 both become phis there, although x17 = f(x8) holds on
every way.

A relation r = e says that register r holds e, an expression of other
registers (their values at the same place) and constants. A block makes
one for each register it writes whose value at its end, as angr runs the
block from a symbol for each register, is an expression of registers the
block does not write. It keeps the relations it was entered with whose
registers it does not write. On entry to a block hold the relations that
hold on every way in (an intersection; a block not reached yet has all of
them, so a loop that does not write a relation's registers keeps it).
Nothing is said of flags (VEX's thunk), the stack pointer or memory: no
relation reads them, and none is about them. No relation enters a root,
or survives a call (the way past a call has none) or a block angr cannot
run.

The threading (deflat.py) adds what the relations say of the
propagation's values at a block's entry to what holds there
(Threader.relations): an equality between a register's value and its
relation's expression of the others' values.
"""

from angr import claripy

from .common import BASE, blank_state, registers, same, successors

MAX_DEPTH = 24  # larger expressions make no relation
PREFIX = "rel_"


class Relations:
    def __init__(self, proj, graph):
        self.proj, self.g = proj, graph
        arch = proj.arch
        sp, ip = (arch.register_names[arch.sp_offset],
                  arch.register_names[arch.ip_offset])
        self.regs = [r for r in registers(arch)
                     if r.general_purpose and r.name not in (sp, ip)]
        self.names = {r.name for r in self.regs}
        self.symbol = {r.name: claripy.BVS(PREFIX + r.name, r.size * 8,
                                           explicit_name=True)
                       for r in self.regs}
        self.at = {}  # block address -> {register: expression}
        self._effects = {}
        self.errors = 0
        self.solve()

    def _effect(self, node):
        """{exit: (registers written, {register: expression made})} of
        node run from symbols, where exit is a target's address, "jump"
        (an indirect jump) or "call"; None if angr cannot run it."""
        if node.addr in self._effects:
            return self._effects[node.addr]
        values = dict(self.symbol)
        for r in registers(self.proj.arch):
            if r.name not in values:
                values[r.name] = (claripy.BVV(0, 64) if r.name == "cc_op"
                                  else claripy.BVS(f"relx_{r.name}",
                                                   r.size * 8))

        def load(s, n, address):
            return claripy.BVS("relld", n * 8)
        st = blank_state(self.proj, node.addr, values, load)
        out = None
        try:
            succs = successors(self.proj, st,
                               num_inst=len(node.instruction_addrs))
        except Exception:  # noqa: BLE001  angr could not model the code
            self.errors += 1
        else:
            out = {}
            for s in succs.all_successors:
                kind = s.history.jumpkind
                if kind == "Ijk_Call":
                    key = "call"
                elif kind != "Ijk_Boring":
                    continue
                elif s.regs.pc.symbolic:
                    key = "jump"
                else:
                    key = s.regs.pc.concrete_value
                eff = self._made(s)
                if key in out:
                    # Two exits to one place: what both say.
                    w0, m0 = out[key]
                    w, m = w0 | eff[0], {}
                    for r, e in eff[1].items():
                        if r in m0 and same(m0[r], e):
                            m[r] = e
                    eff = (w, m)
                out[key] = eff
        self._effects[node.addr] = out
        return out

    def _made(self, s):
        """(registers written, {register: expression made}) at state s."""
        out = {r: s.registers.load(r) for r in self.names}
        written = {r for r, v in out.items()
                   if not same(v, self.symbol[r])}
        allowed = {PREFIX + r for r in self.names - written} | {BASE}
        made = {}
        for r in written:
            v = out[r]
            if v.depth <= MAX_DEPTH and v.variables <= allowed:
                made[r] = v
        return written, made

    def _through(self, facts, eff):
        """The relations after a block with effect eff entered with
        facts."""
        written, made = eff
        out = {r: e for r, e in facts.items()
               if r not in written
               and not any(v[len(PREFIX):] in written for v in e.variables
                           if v.startswith(PREFIX))}
        out.update(made)
        return out

    def solve(self):
        g = self.g
        model = g.cfg.model
        nodes = [n for n in model.graph.nodes
                 if n.addr in g.live and n.block]
        work = []
        for n in nodes:
            if n.addr in g.roots:
                self.at[n.addr] = {}
                work.append(n)
        queued = {n.addr for n in work}
        while work:
            n = work.pop(0)
            queued.discard(n.addr)
            effs = self._effect(n)
            facts = self.at[n.addr]
            for m, kind in model.get_successors_and_jumpkinds(
                    n, excluding_fakeret=False):
                if (m.addr not in g.live or m.addr in g.roots
                        or (n.addr, m.addr) in g.dead or not m.block):
                    continue
                if kind != "Ijk_Boring" or effs is None:
                    inc = {}  # past a call, or after unknown code
                else:
                    eff = effs.get(m.addr) or effs.get("jump")
                    if eff is None:
                        inc = {}
                    else:
                        inc = self._through(facts, eff)
                cur = self.at.get(m.addr)
                if cur is None:
                    new = inc
                else:
                    new = {r: e for r, e in cur.items()
                           if r in inc and same(inc[r], e)}
                    if len(new) == len(cur):
                        continue
                self.at[m.addr] = new
                if m.addr not in queued:
                    work.append(m)
                    queued.add(m.addr)

    def holds(self, addr, values):
        """What the relations at the entry of the block at addr say of
        values (the propagation's there): a list of equalities between a
        register's value and its relation's expression of the others'."""
        out = []
        for r, e in self.at.get(addr, {}).items():
            v = values[r]
            if v.concrete:
                continue
            for name in sorted(e.variables):
                if name.startswith(PREFIX):
                    q = name[len(PREFIX):]
                    e = e.replace(self.symbol[q], values[q])
            if not same(e, v):
                out.append(v == e)
        return out
