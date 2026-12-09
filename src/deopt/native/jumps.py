"""Indirect jumps: where they may go.

angr resolves most jump tables, with heuristics (angr 10.0.8,
jumptable.py): it looks for the bound of the index in a slice of at most
four blocks before the jump, bounds a table without one by the next
address that something refers to, and reads a table in memory the program
can write as the file has it. It leaves open the jumps it does not
recognize (a table of 16-bit offsets on ARM64, a table whose base a loop
keeps in a register, a jump through a pointer, like the tail call of
`deregister_tm_clones`). So its targets are a hint, and every indirect
jump outside the PLT is checked here. An unchecked jump may go anywhere in its function, so
nothing there can be proven (ENTRY in bcf.py), and without symbols "its
function" may be most of the file.

The path prover lists the targets (PathProver.targets): it runs the paths
that end at the jump with loads that return what the file fixes
(StaticMemory), and lists the values the target can take:

- a constant;
- an entry of a table in read-only memory, when the guards along every
  path bound the index;
- a pointer the dynamic linker stores in the GOT: the address of a symbol,
  which is a function's start, here or in another file.

Why this is sound although each list relies on the graph that the others
complete: Graph.resolve checks every jump again on the graph that has all
the edges found so far, until nothing is added. On that final graph, take
an execution and the first time it leaves the graph. Only an indirect
jump can do that (calls enter functions, which are roots, and returns
follow calls). Until then the execution followed the graph, so it is one
of those the provers covered when they listed the targets of that jump on
that graph: the target is listed, and its edge is in the graph.

A target may be an address where angr starts no block (a case that the
case before it falls into). The CFG is then built again with the targets
listed so far given to angr (listed_resolvers), which splits the block
and puts the cases in the function of the jump; the jumps are checked
again on the new graph, like any other, and the CFG is built again while
they list a target the build was not given (bcf.BUILDS).
"""

import bisect
import collections

from angr import claripy

from .common import load_base

LIMIT = 1024  # targets of one jump, or table entries one load may read

# Relocations that store the address of a symbol, as the dynamic linker
# resolves it, in a pointer-sized slot.
SYMBOL_SLOTS = ("_GLOB_DAT", "_JUMP_SLOT")


class StaticMemory:
    """What the file fixes about memory, whatever the program does."""

    def __init__(self, proj, assumed=None):
        """assumed: {address of a slot: its offset in the file}, for the
        slots that the dynamic linker fills with the load address plus an
        offset and that are taken to keep that value (private.py)."""
        self.proj = proj
        self.obj = proj.loader.main_object
        self.relocs = collections.defaultdict(list)
        for r in self.obj.relocs:
            self.relocs[r.rebased_addr].append(r)
        self.reloc_addrs = sorted(self.relocs)
        self.assumed = dict(assumed or {})

    def _relocated(self, a, n):
        """Whether a relocation may write one of the n bytes at a (a
        relocation writes at most 8 bytes)."""
        i = bisect.bisect_left(self.reloc_addrs, a - 7)
        return i < len(self.reloc_addrs) and self.reloc_addrs[i] < a + n

    def constant(self, a, n):
        """The n bytes at a as an integer (little-endian), if they are in a
        segment the program cannot write and no relocation changes them;
        else None."""
        seg = self.obj.find_segment_containing(a)
        if (seg is None or seg.is_writable
                or self.obj.find_segment_containing(a + n - 1) is not seg
                or self._relocated(a, n)):
            return None
        try:
            data = self.proj.loader.memory.load(a, n)
        except KeyError:
            return None
        if len(data) != n:
            return None
        return int.from_bytes(data, "little")

    def value(self, a, n):
        """The n bytes at a as an expression where the code runs: a
        constant (see constant), or the load address plus the offset of a
        slot in assumed; else None."""
        v = self.constant(a, n)
        if v is not None:
            return claripy.BVV(v, n * 8)
        if n == 8 and a in self.assumed:
            return load_base(self.proj) + self.assumed[a]
        return None

    def pointer(self, a, n):
        """If the n bytes at a are a slot where the dynamic linker stores
        the address of a symbol: (the symbol's name, the address of its
        definition in this file or None). Else None."""
        rs = self.relocs.get(a)
        if n != 8 or not rs or len(rs) != 1:
            return None
        sym = rs[0].symbol
        if sym is None or not type(rs[0]).__name__.endswith(SYMBOL_SLOTS):
            return None
        defined = (not sym.is_import and sym.rebased_addr
                   and self.obj.contains_addr(sym.rebased_addr))
        return sym.name, sym.rebased_addr if defined else None

    def executable(self, a):
        """Whether a is in a segment of the file that can run."""
        seg = self.obj.find_segment_containing(a)
        return seg is not None and seg.is_executable


def indirect_jumps(cfg):
    """{address of the jump instruction: its block, or None if angr has no
    block that ends with it}, for the indirect jumps (not calls or
    returns) outside the PLT, whose stubs go where the dynamic linker
    binds them."""
    import pyvex

    from .arch import arch_of

    obj = cfg.project.loader.main_object
    arch = arch_of(cfg.project)
    sites = {}
    for node in cfg.model.nodes():
        if (node.block is None or node.size == 0 or node.is_simprocedure
                or not obj.contains_addr(node.addr)
                or not node.instruction_addrs):
            continue
        vex = node.block.vex
        if vex.jumpkind != "Ijk_Boring":
            continue
        # VEX makes a constant of a target the block computes from
        # constants (mov x8, #0x20000; br x8): an absolute address, which
        # in a file loaded anywhere is not where angr loads it.
        insns = node.block.capstone.insns
        if (isinstance(vex.next, pyvex.expr.Const)
                and not (insns and arch.is_jump_register(insns[-1].insn))):
            continue
        sites[node.instruction_addrs[-1]] = node
    # Those angr knows of in a block the graph does not have.
    for ij in cfg.indirect_jumps.values():
        if ij.jumpkind == "Ijk_Boring":
            sites.setdefault(ij.ins_addr, None)

    def in_plt(a, node):
        sec = obj.find_section_containing(a)
        if sec is not None and sec.name.startswith(".plt"):
            return True
        f = node and cfg.kb.functions.get(node.function_address)
        return f is not None and f.is_plt

    return {a: n for a, n in sites.items() if not in_plt(a, n)}


def listed_resolvers(proj, known):
    """angr's resolvers of indirect jumps, after one that gives the
    targets in known ({address of the jump instruction: addresses}) for
    the jumps the path prover has listed."""
    from angr.analyses.cfg.indirect_jump_resolvers.default_resolvers import (
        default_indirect_jump_resolvers,
    )
    from angr.analyses.cfg.indirect_jump_resolvers.resolver import (
        IndirectJumpResolver,
    )

    class Listed(IndirectJumpResolver):
        def __init__(self, project):
            super().__init__(project, timeless=True)

        def filter(self, cfg, addr, func_addr, block, jumpkind):
            return (jumpkind == "Ijk_Boring" and block.instruction_addresses
                    and block.instruction_addresses[-1] in known)

        def resolve(self, cfg, addr, func_addr, block, jumpkind, **kwargs):
            return True, sorted(known[block.instruction_addresses[-1]])

    return [Listed(proj),
            *default_indirect_jump_resolvers(proj.loader.main_object, proj)]


def function_entries(cfg, arch):
    """Sorted addresses where functions surely start: the main object's
    function symbols, the starts of the ranges its unwinding tables
    describe (.eh_frame), and the targets of direct calls. Not the
    functions angr makes from other code it finds: it makes one at a jump
    table's base, and at a case that follows a return."""
    obj = cfg.project.loader.main_object
    entries = {sym.rebased_addr for sym in obj.symbols
               if sym.is_function and sym.rebased_addr}
    delta = obj.mapped_base - obj.linked_base
    for hint in getattr(obj, "function_hints", ()):
        seg = obj.find_segment_containing(hint.addr + delta)
        if seg is not None and seg.is_executable:
            entries.add(hint.addr + delta)
    for n, m, d in cfg.model.graph.edges(data=True):
        if d.get("jumpkind") != "Ijk_Call" or not n.block:
            continue
        insns = n.block.capstone.insns
        if insns and arch.call_target(insns[-1].insn) == m.addr:
            entries.add(m.addr)
    return sorted(entries)


def around(obj, entries, a):
    """[lo, hi): from the function entry at or before a to the next one,
    within a's section or segment."""
    part = obj.find_section_containing(a) or obj.find_segment_containing(a)
    lo = part.vaddr if part is not None else 0
    hi = part.vaddr + part.memsize if part is not None else 2 ** 64
    i = bisect.bisect_right(entries, a)
    if i:
        lo = max(lo, entries[i - 1])
    if i < len(entries):
        hi = min(hi, entries[i])
    return lo, hi
