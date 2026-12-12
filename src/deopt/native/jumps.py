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
- an entry of a table in read-only memory (or in private data, or a slot
  of a private table, under those assumptions: private.py), when the
  guards along every path bound the index;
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


def runtime_written(path):
    """[lo, hi) of the bytes of the ELF file at path that the dynamic
    linker may write without a relocation: the dynamic section (glibc adds
    the load address to its pointers in place, and writes DT_DEBUG's), and
    the three words at DT_PLTGOT (lazy binding). cle shows the dynamic
    section read-only when it is in the part made read-only after
    relocation (PT_GNU_RELRO), but it is written before. None if the file
    cannot be read."""
    from elftools.elf.elffile import ELFFile

    out = []
    try:
        with open(path, "rb") as f:
            for seg in ELFFile(f).iter_segments():
                if seg["p_type"] != "PT_DYNAMIC":
                    continue
                out.append((seg["p_vaddr"],
                            seg["p_vaddr"] + max(seg["p_memsz"], 1)))
                for tag in seg.iter_tags():
                    if tag.entry.d_tag == "DT_PLTGOT":
                        out.append((tag.entry.d_val, tag.entry.d_val + 24))
    except Exception:  # noqa: BLE001  a file pyelftools cannot read
        return None
    return out


def written(proj):
    """[lo, hi) of the bytes of the file that something but its code may
    write as it is loaded, sorted: each relocation's (8 bytes, or the
    copied symbol's size for R_*_COPY) and the dynamic linker's
    (runtime_written); None if the file cannot be read."""
    obj = proj.loader.main_object
    runtime = runtime_written(obj.binary)
    if runtime is None:
        return None
    out = []
    for r in obj.relocs:
        n = 8
        if type(r).__name__.endswith("_COPY") and r.symbol is not None:
            n = max(n, r.symbol.size or 0)
        out.append((r.rebased_addr, r.rebased_addr + n))
    return sorted(out + runtime)


class StaticMemory:
    """What the file fixes about memory, whatever the program does: bytes
    in a segment the program cannot write that nothing else writes either
    (written), and under the assumptions of private.py, the slots of the
    tables and the objects of data taken as constant. cle shows the part
    of a segment made read-only after relocation (PT_GNU_RELRO) as
    read-only; what the dynamic linker writes there (the dynamic section,
    a copy relocation's object) is in written. Like the code, which the
    provers read as the file holds it, a segment that is not writable is
    taken to stay so: a program that makes one writable (mprotect) and
    writes into it is not handled (TODO: find the files that may)."""

    def __init__(self, proj, assumed=None, data=(), bits=None):
        """assumed: {address of a slot: its offset in the file}, for the
        slots that the dynamic linker fills with the load address plus an
        offset and that are taken to keep that value (private.py, TABLES);
        data: [lo, hi) of the objects of private data taken to keep the
        bytes of the file (DATA); bits: {address of a byte of one: the
        mask of the bits it keeps}, for the bytes that keep fewer than all
        of them (a store writes the others: private.Check.kept_bits)."""
        self.proj = proj
        self.obj = proj.loader.main_object
        self.relocs = collections.defaultdict(list)
        for r in self.obj.relocs:
            self.relocs[r.rebased_addr].append(r)
        # What the dynamic linker writes; all of the file if that cannot
        # be read.
        self.written = written(proj)
        if self.written is None:
            self.written = [(0, 1 << 64)]
        self.longest = max((b - a for a, b in self.written), default=0)
        self.starts = [a for a, _ in self.written]
        self.assumed = dict(assumed or {})
        self.data = sorted(data)
        self.bits = dict(bits or {})

    def _private(self, a, n):
        """Whether the n bytes at a are all in one object of data."""
        i = bisect.bisect_right(self.data, (a, float("inf"))) - 1
        return i >= 0 and self.data[i][0] <= a and a + n <= self.data[i][1]

    def _relocated(self, a, n):
        """Whether the dynamic linker may write one of the n bytes at a
        (written)."""
        i = bisect.bisect_left(self.starts, a - self.longest)
        for lo, hi in self.written[i:]:
            if lo >= a + n:
                return False
            if a < hi:
                return True
        return False

    def _kept(self, a, n):
        """(mask, value) of the bits of the n bytes at a, in one object of
        data, that keep the file's (bits), as an integer (little-endian);
        None if they are not in one object."""
        if not self._private(a, n):
            return None
        mask = value = 0
        for k in range(n):
            m = self.bits.get(a + k, 0xff)
            mask |= m << (8 * k)
        if mask:
            try:
                data = self.proj.loader.memory.load(a, n)
            except KeyError:
                return None
            if len(data) != n:
                return None
            value = int.from_bytes(data, "little") & mask
        return mask, value

    def kept(self, a, n):
        """(mask, value) of the bits of the n bytes at a that keep the
        file's, in one object of data, if some do; else None."""
        kept = self._kept(a, n)
        return kept if kept is not None and kept[0] else None

    def constant(self, a, n):
        """The n bytes at a as an integer (little-endian), if they are in a
        segment the program cannot write and no relocation changes them,
        or in one object of data that keeps all their bits; else None."""
        kept = self._kept(a, n)
        if kept is not None and kept[0] != (1 << (8 * n)) - 1:
            return None
        seg = self.obj.find_segment_containing(a)
        if not self._private(a, n) and (
                seg is None or seg.is_writable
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
        constant (see constant), the load address plus the offset of a
        slot in assumed, or, in an object of data that keeps some of
        their bits (bits), a fresh symbol with those bits as the file
        holds them (each load reads its own); else None."""
        v = self.constant(a, n)
        if v is not None:
            return claripy.BVV(v, n * 8)
        if n == 8 and a in self.assumed:
            return load_base(self.proj) + self.assumed[a]
        kept = self._kept(a, n)
        if kept is not None and kept[0]:
            mask, value = kept
            rest = ((1 << (8 * n)) - 1) ^ mask
            return (claripy.BVS(f"kept_{a:x}", n * 8) & rest) | value
        return None

    def fixed(self, a, n):
        """The n bytes at a as one symbol, rom_<a>_<n>, if they are in a
        segment the program cannot write (the part made read-only after
        relocation, PT_GNU_RELRO, included): they hold one value while
        the code runs, the file's or what the dynamic linker wrote there
        as it loaded the file, before any code of the file runs but the
        resolvers of indirect functions (IFUNC), each of which sees one
        value through its execution. So two loads of them, anywhere, read
        the same value, as the one symbol says; the path prover replaces
        it with what the file fixes (value, pointer). None if not."""
        seg = self.obj.find_segment_containing(a)
        if (seg is None or seg.is_writable
                or self.obj.find_segment_containing(a + n - 1) is not seg):
            return None
        return claripy.BVS(f"rom_{a:x}_{n}", n * 8, explicit_name=True)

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
