"""What the two provers share: the over-approximated machine.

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

TAKEN, NOT_TAKEN = "taken", "not-taken"
BOTH = frozenset((TAKEN, NOT_TAKEN))


def registers(arch):
    """The registers a state is built from (all but the program counter)."""
    return [r for r in arch.register_list
            if r.vex_offset != arch.ip_offset and r.size]


def same(a, b):
    """Structurally the same expression. claripy's identical() also holds
    for distinct symbols of one size, so it must not be used for this."""
    return a is b or (a.hash() == b.hash() and a.variables == b.variables
                      and a.depth == b.depth)


def blank_state(proj, addr, values, load_symbol, store=None, insn=None):
    """A state at addr with the given register values. Every load returns
    load_symbol(state, nbytes, address), where address is the expression
    the code computed; stores go nowhere that is read, but are passed to
    store(state, address, data, nbytes, condition) if given. insn(state)
    is called at the start of every instruction."""
    # angr would list up to 256 values of a symbolic jump or return
    # target, to make a state of each; the provers read the target itself.
    st = proj.factory.blank_state(
        addr=addr,
        add_options={o.SYMBOL_FILL_UNCONSTRAINED_REGISTERS,
                     o.SYMBOL_FILL_UNCONSTRAINED_MEMORY,
                     o.NO_SYMBOLIC_JUMP_RESOLUTION})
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
        if store is not None:
            data = s.inspect.attrs.mem_write_expr
            store(s, s.inspect.attrs.mem_write_address, data,
                  data.size() // 8, s.inspect.attrs.mem_write_condition)
        s.inspect.attrs.mem_write_address = claripy.BVV(SCRATCH, 64)

    st.inspect.b("mem_read", when=BP_BEFORE, action=before_read)
    st.inspect.b("mem_read", when=BP_AFTER, action=after_read)
    st.inspect.b("mem_write", when=BP_BEFORE, action=before_write)
    if insn is not None:
        st.inspect.b("instruction", when=BP_BEFORE, action=insn)
    return st


def havoc_values(arch, tag):
    """Fresh symbols for every register; the flags unknown."""
    values = {}
    for r in registers(arch):
        if r.name == "cc_op":
            # Thunk op COPY (0 on ARM64 and x86-64) with an unknown DEP1:
            # covers every flag state.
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


# Two values no instruction derives from one another: what a select's
# operand registers are set to, to see which one it moves.
_IF_TRUE, _IF_FALSE = 0x1111_1111_1111_1111, 0x2222_2222_2222_2222


def select_condition(proj, st, sel):
    """(the condition of the conditional select sel (arch.Select) as an
    expression, the state after it), from st, a state at the instruction;
    None if angr does not run it as one instruction that falls through.
    The condition reads only the flags, so the operand registers are first
    set to two constants: the destination then tells which one moved. (If
    the instruction leaves the same value either way, like a csel of one
    register, the condition reads as always true.)"""
    s = st.copy()
    if sel.if_false:
        s.registers.store(sel.if_false, claripy.BVV(_IF_FALSE, 64))
    if sel.if_true:
        s.registers.store(sel.if_true, claripy.BVV(_IF_TRUE, 64))
    succs = proj.factory.successors(s, num_inst=1).all_successors
    if len(succs) != 1:
        return None
    n = succs[0]
    if (n.history.jumpkind != "Ijk_Boring" or n.regs.pc.symbolic
            or n.regs.pc.concrete_value != sel.address + sel.size):
        return None
    moved = (_IF_TRUE if sel.if_true else 0) & ((1 << sel.width) - 1)
    return n.registers.load(sel.dst) == moved, n
