"""What the two provers share: the over-approximated machine and ARM64
encodings.

Both provers run angr's VEX engine on states where nothing is assumed:
registers start as fresh symbols, every memory load returns a fresh symbol
and stores are dropped. Every real execution is one assignment of those
symbols, so a branch side that is infeasible here is infeasible in every
real execution.
"""

from angr import BP_AFTER, BP_BEFORE, claripy
from angr import options as o

# Loads and stores are redirected to this concrete address, so that angr
# never concretizes a symbolic address (which would add constraints).
SCRATCH = 0xDEAD_0000_0000

NOP = 0xD503201F
COND = {"cbz", "cbnz", "tbz", "tbnz"}
CALLS = {"bl", "blr", "blraa", "blrab", "blraaz", "blrabz"}
# AAPCS64: a call returns with these as they were. The compiler that made
# the code relied on it as well; everything else is unknown after a call.
CALLEE_SAVED = {f"x{i}" for i in range(19, 30)} | {"xsp"}

TAKEN, NOT_TAKEN = "taken", "not-taken"
BOTH = frozenset((TAKEN, NOT_TAKEN))


def is_cond(insn):
    return insn.mnemonic.startswith("b.") or insn.mnemonic in COND


def encode_b(pc, target):
    """The word of `b target` at pc."""
    off = (target - pc) >> 2
    if not -(1 << 25) <= off < (1 << 25):
        raise ValueError(f"b from {pc:#x} cannot reach {target:#x}")
    return 0x14000000 | (off & 0x3FFFFFF)


def decode_b(word, pc):
    """The target of `b` if word is one, else None."""
    if word >> 26 != 0b000101:
        return None
    off = word & 0x3FFFFFF
    if off & (1 << 25):
        off -= 1 << 26
    return pc + off * 4


def registers(arch):
    """The registers a state is built from (all but the program counter)."""
    return [r for r in arch.register_list
            if r.name not in ("pc", "ip") and r.size]


def same(a, b):
    """Structurally the same expression. claripy's identical() also holds
    for distinct symbols of one size, so it must not be used for this."""
    return a is b or (a.hash() == b.hash() and a.variables == b.variables
                      and a.depth == b.depth)


def blank_state(proj, addr, values, load_symbol):
    """A state at addr with the given register values. Every load returns
    load_symbol(state, nbytes, address), where address is the expression
    the code computed; stores go nowhere that is read."""
    st = proj.factory.blank_state(
        addr=addr,
        add_options={o.SYMBOL_FILL_UNCONSTRAINED_REGISTERS,
                     o.SYMBOL_FILL_UNCONSTRAINED_MEMORY})
    for name, v in values.items():
        st.registers.store(name, v)

    address = []

    def before_read(s):
        address.append(s.inspect.attrs.mem_read_address)
        s.inspect.attrs.mem_read_address = claripy.BVV(SCRATCH, 64)

    def after_read(s):
        n = s.inspect.attrs.mem_read_length
        if not isinstance(n, int):
            n = s.solver.eval_one(n)
        s.inspect.attrs.mem_read_expr = load_symbol(s, n, address.pop())

    def before_write(s):
        s.inspect.attrs.mem_write_address = claripy.BVV(SCRATCH, 64)

    st.inspect.b("mem_read", when=BP_BEFORE, action=before_read)
    st.inspect.b("mem_read", when=BP_AFTER, action=after_read)
    st.inspect.b("mem_write", when=BP_BEFORE, action=before_write)
    return st


def havoc_values(arch, tag):
    """Fresh symbols for every register; the flags as an unknown NZCV."""
    values = {}
    for r in registers(arch):
        if r.name == "cc_op":
            # Thunk op COPY with an unknown DEP1: covers every flag state.
            values[r.name] = claripy.BVV(0, 64)
        else:
            values[r.name] = claripy.BVS(f"{tag}_{r.name}", r.size * 8)
    return values


def feasible_sides(guard, assumptions=()):
    """The sides of a branch whose taken-guard is `guard` that some
    assignment allows, given the assumptions."""
    solver = claripy.Solver()
    solver.add(list(assumptions))
    sides = set()
    if solver.satisfiable(extra_constraints=[guard]):
        sides.add(TAKEN)
    if solver.satisfiable(extra_constraints=[claripy.Not(guard)]):
        sides.add(NOT_TAKEN)
    return frozenset(sides)
