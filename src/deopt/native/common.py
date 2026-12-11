"""What the two provers share: the over-approximated machine.

Both provers run angr's VEX engine on states where nothing is assumed:
registers start as fresh symbols, every memory load returns a fresh symbol
(but what the file fixes, for the path prover: paths.py) and stores are
dropped. Every real execution is one assignment of those symbols, so a
branch side that is infeasible here is infeasible in every real
execution.

A shared library or PIE runs where the loader puts it, but angr loads it
at address 0. So that no proof holds only there, an address the code
makes from its own (adrp, adr, lea rip, a literal or rip-relative load,
the return address of a call) is the symbol `base` (load_base: any page
below 2**63) plus the address at 0, and a load is from the file only at
an address that is base plus a constant offset into it (rebase). The
program counter stays the address at 0: a jump is to base plus its
target.
"""

from angr import BP_AFTER, BP_BEFORE, claripy
from angr import options as o

from .arch import arch_of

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


BASE = "base"


def load_base(proj):
    """Where the file is loaded, as an expression: 0 for an executable
    linked where it runs; for a shared library or PIE (loaded at 0 here)
    the symbol `base` at a 4 KiB boundary below 2**63, where Linux puts
    user space on ARM64 and x86-64 (so base plus an offset into the file
    does not wrap)."""
    b = getattr(proj, "_deopt_base", None)
    if b is None:
        if getattr(proj.loader.main_object, "pic", True):
            b = claripy.Concat(claripy.BVV(0, 1),
                               claripy.BVS(BASE, 51, explicit_name=True),
                               claripy.BVV(0, 12))
        else:
            b = claripy.BVV(0, 64)
        proj._deopt_base = b
    return b


def rebase(proj, e):
    """The address in the file (as loaded here, at 0) of the address e
    computes where the code runs: e minus load_base, as an expression
    without the base; None if e is not the base plus an offset (in a file
    loaded anywhere, a constant is an absolute address, not one in it)."""
    base = load_base(proj)
    if not base.symbolic:
        return e
    out = _rebase(e, base)
    if out is None or BASE in out.variables:
        return None
    return out


def _rebase(e, base):
    if same(e, base):
        return claripy.BVV(0, e.size())
    if e.op == "__add__":
        for k, x in enumerate(e.args):
            r = _rebase(x, base)
            if r is not None:
                rest = [y for j, y in enumerate(e.args) if j != k]
                for y in rest:
                    r = r + y
                return r
        return None
    if e.op == "__sub__":
        r = _rebase(e.args[0], base)
        if r is None:
            return None
        for y in e.args[1:]:
            r = r - y
        return r
    if e.op == "If":  # an entry of a table of addresses in the file
        a, b = _rebase(e.args[1], base), _rebase(e.args[2], base)
        if a is None or b is None:
            return None
        return claripy.If(e.args[0], a, b)
    return None


def code_address(proj, pc):
    """The address at 0 of the instruction that pc, computed by an
    indirect jump or call where the code runs, is at: an int, or None if
    pc is not one constant there."""
    off = rebase(proj, pc)
    return None if off is None or off.symbolic else off.concrete_value


def successors(proj, st, **kw):
    """angr's successors of st. In a file loaded anywhere, without VEX's
    optimizations: they would put the constant an adrp or lea rip writes
    straight into the instructions that read it, past the hook that adds
    the base (blank_state)."""
    if load_base(proj).symbolic:
        kw.setdefault("opt_level", 0)
    return proj.factory.successors(st, **kw)


def _pc_relative(proj, s, addr):
    """The arch.PcRelative of the instruction at addr that s runs (the
    bytes in s.globals["code"], (address, bytes), if it covers addr; else
    the file's), or None."""
    cache = proj.__dict__.setdefault("_deopt_pcrel", {})
    arch = proj.__dict__.get("_deopt_arch") or proj.__dict__.setdefault(
        "_deopt_arch", arch_of(proj))
    code = s.globals.get("code") if "code" in s.globals else None
    if code is not None and code[0] <= addr < code[0] + len(code[1]):
        data = bytes(code[1][addr - code[0]:addr - code[0] + arch.max_insn])
    else:
        data = None
    key = (addr, data)
    if key not in cache:
        if data is None:
            data = proj.loader.memory.load(addr, arch.max_insn)
        insn = next(proj.arch.capstone.disasm(data, addr, 1), None)
        cache[key] = None if insn is None else arch.pc_relative(insn)
    return cache[key]


def _relocate(proj, st, base):
    """Breakpoints on st that make the values an instruction computes from
    its own address base plus that address (see the module's doc). The
    accesses are passed through the returned function, (state, address,
    data or None) -> (address, data)."""
    cur = [None]  # PcRelative of the instruction running
    regs = proj.arch.registers

    def instruction(s):
        cur[0] = _pc_relative(proj, s, s.inspect.attrs.instruction)

    def done(s):  # writes outside an instruction are the caller's own
        cur[0] = None

    def write(s):
        info = cur[0]
        if info is None or info.dest is None:
            return
        at = s.inspect.attrs.reg_write_offset
        if not isinstance(at, int):
            at = at.concrete_value  # a BVV on VEX's writes
        if at != regs[info.dest][0]:
            return
        v = s.inspect.attrs.reg_write_expr
        n = v.size()
        if v.symbolic:
            raise ValueError("address made from the pc not constant")
        if n == 64 and info.size == 8:
            v = v + base
        elif n == 64 and info.size == 4:  # lea r32 zero-extends
            v = claripy.ZeroExt(32, v[31:0] + base[31:0])
        elif n == 8 * info.size:
            v = v + base[n - 1:0]
        else:
            raise ValueError("address made from the pc not understood")
        s.inspect.attrs.reg_write_expr = v

    def access(s, address, data):
        info = cur[0]
        if info is None:
            return address, data
        if info.memory and not address.symbolic:
            address = address + base
        if (info.pushes and data is not None and not data.symbolic
                and data.size() == 64):
            data = data + base
        return address, data

    st.inspect.b("instruction", when=BP_BEFORE, action=instruction)
    st.inspect.b("instruction", when=BP_AFTER, action=done)
    st.inspect.b("reg_write", when=BP_BEFORE, action=write)
    return access


def blank_state(proj, addr, values, load_symbol, store=None, insn=None):
    """A state at addr with the given register values. Every load returns
    load_symbol(state, nbytes, address), where address is the expression
    the code computed; stores go nowhere that is read, but are passed to
    store(state, address, data, nbytes, condition) if given. insn(state)
    is called at the start of every instruction."""
    # angr would list up to 256 values of a symbolic jump or return
    # target, to make a state of each; the provers read the target itself.
    # Nor does angr ask its solver (which has no time limit) whether each
    # successor can run: the provers read all_successors, which has them
    # all, and decide that themselves.
    st = proj.factory.blank_state(
        addr=addr,
        add_options={o.SYMBOL_FILL_UNCONSTRAINED_REGISTERS,
                     o.SYMBOL_FILL_UNCONSTRAINED_MEMORY,
                     o.NO_SYMBOLIC_JUMP_RESOLUTION,
                     o.LAZY_SOLVES})
    for name, v in values.items():
        st.registers.store(name, v)

    base = load_base(proj)
    access = (_relocate(proj, st, base) if base.symbolic
              else (lambda s, a, d: (a, d)))
    address = []

    def before_read(s):
        a, _ = access(s, s.inspect.attrs.mem_read_address, None)
        address.append(a)
        s.inspect.attrs.mem_read_address = claripy.BVV(SCRATCH, 64)

    def after_read(s):
        n = s.inspect.attrs.mem_read_length
        if not isinstance(n, int):
            n = s.solver.eval_one(n)
        s.inspect.attrs.mem_read_expr = load_symbol(s, n, address.pop())

    def before_write(s):
        a, data = access(s, s.inspect.attrs.mem_write_address,
                         s.inspect.attrs.mem_write_expr)
        if store is not None:
            store(s, a, data, data.size() // 8,
                  s.inspect.attrs.mem_write_condition)
        s.inspect.attrs.mem_write_address = claripy.BVV(SCRATCH, 64)

    def before_tmp(s):
        e = s.inspect.attrs.tmp_write_expr
        new = shifts(e)
        if new is not e:
            s.inspect.attrs.tmp_write_expr = new

    st.inspect.b("mem_read", when=BP_BEFORE, action=before_read)
    st.inspect.b("mem_read", when=BP_AFTER, action=after_read)
    st.inspect.b("mem_write", when=BP_BEFORE, action=before_write)
    st.inspect.b("tmp_write", when=BP_BEFORE, action=before_tmp)
    if insn is not None:
        st.inspect.b("instruction", when=BP_BEFORE, action=insn)
    return st


DIVISIONS = frozenset(("__floordiv__", "__mod__", "SDiv", "SMod"))


def _power(e):
    """j if e is the constant 2**j, else None."""
    if e.op != "BVV":
        return None
    c = e.concrete_value
    return c.bit_length() - 1 if c > 0 and not c & (c - 1) else None


def _rewritten(e):
    """What e equals, without a division or a multiplication, if it is
    one of these forms; None otherwise (each identity is proven in the
    test, DivisionTest):
    - a division or a remainder by a constant 2**j (a positive one if
      signed: a quotient rounded toward zero, a remainder with the
      dividend's sign, as in C, VEX and claripy): shifts and masks;
    - (v >> j) * 2**j, (v >> j) << j (either shift right): v with its
      low j bits cleared;
    - x - (x & m): x & ~m (the bits of m taken away borrow nothing).
    The last two make a remainder that the code computes from the
    quotient (ARM64's udiv and msub: x - (x / 2**j) * 2**j) a mask."""
    op, args = e.op, e.args
    if op in DIVISIONS:
        x, j = args[0], _power(args[1])
        n = x.size()
        signed = op in ("SDiv", "SMod")
        if j is None or (signed and j == n - 1):
            return None
        if op == "__floordiv__":
            return claripy.LShR(x, j)
        if op == "__mod__":
            return x & claripy.BVV((1 << j) - 1, n)
        # A negative dividend gets 2**j - 1 added, so that the arithmetic
        # shift rounds it toward zero.
        q = x if j == 0 else (x + claripy.LShR(x >> (n - 1), n - j)) >> j
        return q if op == "SDiv" else x - (q << j)
    if op in ("__mul__", "__lshift__") and len(args) == 2:
        a, b = args
        if op == "__mul__" and a.op == "BVV":
            a, b = b, a
        j = _power(b) if op == "__mul__" else (
            b.concrete_value if b.op == "BVV" else None)
        if (j is not None and a.op in ("LShR", "__rshift__")
                and a.args[1].op == "BVV" and a.args[1].concrete_value == j
                and j < a.size()):
            v = a.args[0]
            return v & claripy.BVV(~((1 << j) - 1) % (1 << v.size()),
                                   v.size())
    if op == "__sub__" and len(args) == 2 and args[1].op == "__and__" \
            and len(args[1].args) == 2:
        x, (m0, m1) = args[0], args[1].args
        for y, m in ((m0, m1), (m1, m0)):
            if same(x, y):
                return x & ~m
    return None


def shifts(e, depth=2):
    """e with each form of _rewritten at most depth operations below its
    top written as what it equals, again until none is left: identities,
    but Z3 can take far longer over a division or a product (the parity
    of a product that ARM64 at -O0 takes with udiv and msub: more than two
    minutes in a query on pluto-all.O0.aarch64.so, against 0.02 s as a
    mask). blank_state rewrites each temporary of VEX as it is written:
    its operands are temporaries rewritten before, and angr puts at most
    an extension or an extract around a division (VEX's DivMod)."""
    if not hasattr(e, "op") or e.is_leaf():
        return e
    for _ in range(8):
        found = _forms(e, depth, [])
        if not found:
            break
        for old, new in found:
            e = e.replace(old, new)
    return e


def _forms(a, depth, found):
    """found, with (node, what it equals) for each form of _rewritten at
    most depth operations below a's top (not below one)."""
    r = _rewritten(a)
    if r is not None:
        found.append((a, r))
    elif depth:
        for b in a.args:
            if hasattr(b, "op") and not b.is_leaf():
                _forms(b, depth - 1, found)
    return found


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


# Milliseconds a solver query may take. Mixed boolean-arithmetic (Pluto's
# mba) makes products that Z3 can take hours over. A query out of time
# answers what proves nothing: a condition may hold (may_hold), the values
# of an expression are not known (solutions). That is sound, but the result
# then depends on the machine's speed.
SOLVER_TIMEOUT = 5000


def new_solver(constraints=()):
    """A solver with the constraints, whose queries stop after
    SOLVER_TIMEOUT."""
    solver = claripy.Solver(timeout=SOLVER_TIMEOUT)
    solver.add(list(constraints))
    return solver


def may_hold(solver, *extra):
    """Whether some assignment satisfies solver's constraints and extra;
    True if the solver runs out of time."""
    try:
        return solver.satisfiable(extra_constraints=list(extra))
    except claripy.errors.ClaripySolverInterruptError:
        return True


def solutions(solver, e, n):
    """Up to n values of e under solver's constraints (a tuple); None if
    the solver runs out of time."""
    try:
        return tuple(solver.eval(e, n))
    except claripy.errors.ClaripySolverInterruptError:
        return None


def feasible_sides(guard, assumptions=()):
    """The sides of a branch whose taken-guard is `guard` that some
    assignment allows, given the assumptions (both where the solver runs
    out of time)."""
    solver = new_solver(assumptions)
    sides = set()
    if may_hold(solver, guard):
        sides.add(TAKEN)
    if may_hold(solver, claripy.Not(guard)):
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
    succs = successors(proj, s, num_inst=1).all_successors
    if len(succs) != 1:
        return None
    n = succs[0]
    if (n.history.jumpkind != "Ijk_Boring" or n.regs.pc.symbolic
            or n.regs.pc.concrete_value != sel.address + sel.size):
        return None
    moved = (_IF_TRUE if sel.if_true else 0) & ((1 << sel.width) - 1)
    return n.registers.load(sel.dst) == moved, n
