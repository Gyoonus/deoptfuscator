"""Private tables and private data: two assumptions made only when asked
(private_tables, TABLES below; private_data, DATA), and the check that
lets them hold.

Obfuscators that hide branches behind indirect jumps (Hikari's
`indibran`, Arkari's `indbr`) keep the targets in a table of their own: a
private global array of code addresses (Arkari's are stored minus a
key), in writable data, which the dynamic linker fills with relocations
(R_*_RELATIVE: the load address plus an offset) and which only the
function that jumps through it reads. Memory the program can write is
unknown to the provers (jumps.py), so these jumps cannot be listed. An
optimizing compiler would know better: LLVM's GlobalOpt marks a private
global that no instruction writes and whose address does not leave the
code as constant, and folds its loads. This module does the same on the
machine code, for each table it finds:

- Candidates (candidates): maximal runs of 8-byte slots, each filled by
  one R_*_RELATIVE relocation and nothing else, split where a symbol
  starts. The object a run belongs to is the run itself, or the symbols
  that cover it if any do; a run that an exported symbol covers is no
  candidate.
- A candidate is dropped (reasons in Check.bad) when a relocation's value
  points into its object (an address of it kept in data), when code that
  is not analysed may compute an address in it (scan: an adrp of its page
  or an adr into it on ARM64, a 32-bit offset from an instruction's end
  into it on x86-64), and, by the taint analysis below, when a store may
  write into it, or when an address in it may leave the code: stored
  anywhere but in a slot of a frame; passed to a call, a tail call or a
  system call in a register the callee may read (the calling convention,
  arch.py), or on the stack to a callee not analysed (another file's, or
  through a register); returned in a register the caller may read; live
  at a jump whose targets are not listed, at a jump or call to code angr
  did not decode, at a call through a register whose target is not
  known, at a trap (brk, int3, ud2, an instruction that does not
  decode: a signal handler may read the registers and the frame), at a
  call whose callee returns elsewhere (Graph.move_returns), or, in a file
  whose unwinding tables name a personality routine (landing_pads), in a
  callee-saved register or the frame at a call, which the unwinder may
  hand to a landing pad that angr need not have decoded; in the stack
  pointer at a call (the callee's frame would be in it); kept in a frame
  whose addresses leave the function.

The taint analysis runs over every block of the graph from the roots of
Graph (bcf.py), once the graph is settled with the candidates taken as
constant (StaticMemory.value). An abstract value is a constant (absolute,
or the load base plus an offset: an address in the file), the stack
pointer at a function's start plus an offset, or the set of candidates it
may point into and whether it may be an address in a stack frame. A
value computed from an address in the file with an unknown offset points
into the object that holds the address (C: pointer arithmetic stays in
its object), or the one it ends at. Comparisons give no address. A load
returns the value of a frame slot it reads, else no address of a
candidate (none is ever stored elsewhere, or the candidate is dropped),
but for these, which may return any address that a frame slot ever held
(spilled): a byte of a frame that its function has not written since it
got the frame, or, below the stack pointer, since a call (STALE: another
frame was there); a load through an address that may be in a frame at
an offset not known. A load from the caller's part of the stack (stack
arguments) returns what the function's callers, or the callers of the
functions that jump to it, held at that offset above the stack pointer
at their calls (outgoing); a byte there that a caller did not write is
stale (any table ever in a frame slot); and past a caller's frame, or
where a caller's stack pointer is not known, it may be any frame's at a
call (at_calls), or stale. The frame at a call whose stack pointer is
not known may all be stack arguments. Calls keep the callee-saved
registers and clear the others. Code entered in a way the graph does not show (Graph's roots
that are not a function's start) starts with no table's address, as
none is live at such a way out (Check.leave), and with the stack pointer
and the callee-saved registers in a frame at an offset not known; a
frame whose address is live at such a way out gets out. A way out of a
function also drops the tables its callers may have left in its
registers (inherited): a function does not read them as addresses, but
a signal handler, or the code a way out reaches, may.

A table's entries (the code addresses the dynamic linker writes in it)
are followed the same way: a load from a table returns its entries, and
an entry at one of the ways out above lets code outside the file enter
the code it points to (Check.leaving). The slots of a kept table whose
entries do not leave the code are then no reference to that code (ENTRY
in bcf.py): angr's graph takes an address that data or code refers to
as a way in from anywhere, which would hide what the jumps through the
table carry there (an -O0 build keeps everything in its frame). Such a
target is still entered from anywhere where something else refers to it
(entered): another relocation, an instruction that angr saw refer to
it other than a load from a table, or code not analysed that may make
it (scan_targets); and all of them where the unwinder may resume at a
landing pad. (A word that no relocation writes is a number, not an
address: the file is loaded at a base the code does not know.)

Private data (DATA) is the same for the globals that Hikari's bogus
control flow compares: private (LLVM's private linkage: no symbol),
written once by the obfuscator in the file and never by the code, which
an -O0 build does not fold. The candidates (data_candidates), in a shared
library or PIE only, are in each writable section that is loaded (but the
thread-local ones, which are templates): the object that a symbol with a
size names (symbols that overlap make one), and outside those, each run
of bytes between where a symbol starts, a section starts or ends, and
where something but the code writes (jumps.written: a relocation, or the
dynamic linker without one, in the dynamic section and the words at
DT_PLTGOT). One with a byte so written, or an exported symbol, is no
candidate. The same check drops one where it drops a table: a store into
it at an address not known, an address in it that leaves the code, a
relocation that points into it, code not analysed that may make an
address in it. A load from one returns no entry: no relocation writes
its bytes, and no address is stored into it (the address's object, or
the frame, would be dropped), so they hold no address. The provers read
a kept one as the file holds it (StaticMemory). A file linked where it
runs has none: its code can make an address in an object from any
number, which the check does not follow (TODO).

Counters (Check.kept_bits) are what Deoptfuscator's pass removes from
Android apps, on machine code: private globals that the code stores
into, but only with values that keep some of their bits (the parity of
a counter that steps by 2, or of one computed from others with
parity-preserving arithmetic), and branches that test those bits. A
store into an object of data at an address the code made from its own
plus a constant (stores) does not drop it: the object keeps the bits of
the file that every such store writes again. Each byte of a store is the
byte of its value at the same offset (both instruction sets are
little-endian); a bit is kept where the solver shows that, for every
value of the store's inputs, it is the file's, where a load in the
store's block reads the bits its bytes keep as the file holds them (and
any value elsewhere: another object, a table, any other memory), and a
word register at the block's start holds the bits it holds on every way
into the block (Check.register_bits, bits.py; any value in the others):
a value that a block before loaded and computed. Those bits come from
the blocks' last runs, the ways the graph shows (a call's return keeps
only the callee-saved registers, a system call's too), and the loads of
each block, as the bits kept say; a block entered from outside the file
(a root) or by a block angr cannot run knows none. Code may also be
entered where the graph shows no way (Check._entered): at a landing pad
an LSDA names, at any instruction of a function whose LSDA this does not
read (unwinder_entries), and at a reference into the middle of a block.
Such a block is entered as a root is (no value of a register known,
none of its bits), a store past such a reference may store anything,
and the blocks after it are entered as roots too. The store's
condition, if it has one, is not used. A timeout keeps no bit. The bits
are taken away until every store keeps them (a greatest fixed point,
the registers' bits computed again from the objects' at each step; the
stores are checked again in the check until no bit is taken away, a
limit of time), and the graph is settled again with what is left, and
checked again, until the check keeps the bits it was settled with
(bcf._prepare). The provers then read a byte that keeps some bits as a
symbol of its own for each load with those bits as the file holds them
(StaticMemory.value): two loads need not read the same value, as code
may store between them, in another thread too. An object whose bytes
keep no bit is dropped.

Why this is sound: take an execution and the first time it writes into a
candidate kept a value without the bits it is taken to keep (all of the
file's, but where it keeps fewer), or lets an address in it out. Until
then the candidates held what the dynamic linker wrote, or the file
holds, in the bits they keep, so every jump went to a target the
provers listed (they read those bits as constants): the execution
followed the graph, which the analysis covers, and the analysis would
have seen the store or the escape; every load it made of a kept
candidate read the bits it keeps, and every block it entered by a way
the graph shows held the registers' bits (each way's block computed
them from what it was entered with and what it loaded, and a block
entered in another way is taken to hold none), so the store, which the
check saw, wrote them again. A store into an object needs an address in it, which
(TABLES, DATA) only one computed from an address in it can be. So no
execution writes a kept candidate but with the bits it keeps, and a
branch proven with them is proven for every execution. The
same holds for the first time code outside the file enters a target of
a kept table that the graph takes as entered only by its jumps: until
then the execution followed the graph, and code outside can only have
got that address from a reference, which entered checks, or from the
file's code, which the analysis would have seen let it out.
"""

import bisect
import collections

from angr import claripy

from . import bits as kbits
from . import jumps
from .common import (blank_state, load_base, may_hold, new_solver, rebase,
                     registers, successors)
from .stack import split

# What TABLES and DATA both assume of the code.
_CODE = (
    "a function reads at its start, as addresses, only the registers and "
    "the stack arguments that the calling convention passes it (not its "
    "callee-saved registers); code runs only from the file's executable "
    "segments; a signal handler reads the registers and the frame of the "
    "code it interrupts only where that code traps; and code outside the "
    "file enters its code only where data or code refers to it (ENTRY), or "
    "at an address the file's code let out.")

TABLES = (
    "Made only when asked (private_tables): a run of 8-byte slots that the "
    "dynamic linker fills with the load address plus an offset "
    "(R_*_RELATIVE), with no exported symbol, is an object of its own, or "
    "part of the symbols that cover it: the program reaches it only "
    "through addresses computed from an address in it, as C's pointer "
    "arithmetic stays in its object, and the address just past it, where "
    "a section or another symbol starts, names that one once it leaves "
    "the code; no code outside the file, nor the dynamic linker after it "
    "relocated the file, writes it unless the file gave it an address in "
    "it; " + _CODE)

DATA = (
    "Made only when asked (private_data), in a shared library or a PIE: in "
    "a writable section, a run of bytes that no relocation writes, between "
    "where a symbol starts, a section starts or ends and a relocation "
    "writes, is one object or several, and so is what a symbol with a "
    "size covers; one with no exported symbol is reached by the program "
    "only through addresses computed from an address in it, as C's "
    "pointer arithmetic stays in its object, and the address just past "
    "it, where a section or another symbol starts, names that one once it "
    "leaves the code; no code outside the file, nor the dynamic linker "
    "after it relocated the file (but in the dynamic section, the "
    "thread-local data and the three words at DT_PLTGOT), writes it "
    "unless the file gave it an address in it; " + _CODE)

# By angr's name of the architecture (arch.Arch.angr_name).
FRAME_POINTERS = {"AARCH64": "x29", "AMD64": "rbp"}
SYSCALL_ARGS = {"AARCH64": ("x0", "x1", "x2", "x3", "x4", "x5"),
                "AMD64": ("rdi", "rsi", "rdx", "r10", "r8", "r9")}

Table = collections.namedtuple("Table", "lo hi slots data bits",
                               defaults=(False, ()))
# lo, hi: the object, [lo, hi); slots: {address: offset the linker adds
# the load address to}; data: an object of private data (DATA), with no
# slots, taken to keep the bytes of the file; bits: of such an object
# that the code stores into, ((address of a byte, the mask of its bits
# taken to keep the file's), ...) for the bytes not taken to keep all of
# theirs (kept_bits), sorted.

NONE = frozenset()
CLEAN = ("t", NONE, False)
# Not a register: the tables that the callers of the function the code is
# in, or the functions that jump to it, may have left in its registers
# (Check.inherited). The function reads none of them as an address
# (TABLES), but they are still there at its ways out (Check.leave).
INHERITED = "inherited"
# A byte of a frame that the function has not written since it got the
# frame (or since a call, below the stack pointer): what another frame
# left there, any table ever in a slot or any frame's address.
STALE = ("u",)
COMPARISONS = frozenset({
    "__eq__", "__ne__", "ULT", "ULE", "UGT", "UGE", "SLT", "SLE", "SGT",
    "SGE", "__lt__", "__le__", "__gt__", "__ge__", "And", "Or", "Not",
    "BoolV"})


def _symbols(obj):
    """The symbols of the file that name code or data (not ARM's mapping
    symbols $x, $d)."""
    for s in obj.symbols:
        if (s.rebased_addr and not s.is_import and s.name
                and not s.name.startswith("$")
                and obj.contains_addr(s.rebased_addr)):
            yield s


def candidates(proj, tables=True, data=False):
    """The candidate tables of the file (see the module's doc), and with
    data the candidate objects of private data (data_candidates), sorted."""
    out = _tables(proj) if tables else []
    return sorted(out + (data_candidates(proj) if data else []))


def _tables(proj):
    """The candidate tables of the file, sorted."""
    obj = proj.loader.main_object
    by = collections.defaultdict(list)
    for r in obj.relocs:
        by[r.rebased_addr].append(r)
    addrs = sorted(by)
    starts = {s.rebased_addr for s in _symbols(obj)}

    def lone(a):
        rs = by[a]
        if (a % 8 or len(rs) != 1
                or not type(rs[0]).__name__.endswith("_RELATIVE")):
            return False
        i = bisect.bisect_left(addrs, a - 7)
        return all(b == a for b in addrs[i:bisect.bisect_left(addrs, a + 8)])

    runs = []
    for a in addrs:
        if not lone(a) or obj.find_segment_containing(a) is None:
            continue
        if runs and runs[-1][-1] == a - 8 and a not in starts:
            runs[-1].append(a)
        else:
            runs.append([a])
    out = []
    for run in runs:
        lo, hi = run[0], run[-1] + 8
        exported = False
        for s in _symbols(obj):
            end = s.rebased_addr + max(s.size, 1)
            if s.rebased_addr < run[-1] + 8 and run[0] < end:
                exported = exported or s.is_export
                lo, hi = min(lo, s.rebased_addr), max(hi, end)
        if not exported:
            out.append(Table(lo, hi, {a: by[a][0].addend for a in run}))
    return sorted(out)


def data_candidates(proj):
    """The candidate objects of private data (DATA) of the file, sorted:
    in a writable section that is loaded (but the thread-local ones, which
    are templates), a symbol's object (symbols with a size that overlap
    make one) or, outside those, a run of bytes between where a symbol
    starts, a section starts or ends, and where something writes
    (jumps.written); with no byte that a relocation or the dynamic linker
    writes and no exported symbol. None in a file linked where it runs,
    whose code may make an address in it from any number (TODO), or
    whose dynamic section cannot be read."""
    obj = proj.loader.main_object
    if not getattr(obj, "pic", False):
        return []
    written = jumps.written(proj)
    if written is None:
        return []
    syms = list(_symbols(obj))
    exported = [(s.rebased_addr, s.rebased_addr + max(s.size, 1))
                for s in syms if s.is_export]
    spans = sorted((s.rebased_addr, s.rebased_addr + s.size)
                   for s in syms if s.size)

    def clean(lo, hi):
        return not any(a < hi and lo < b for a, b in written + exported)

    out = []
    for sec in obj.sections:
        if (not sec.is_writable or not sec.occupies_memory
                or sec.flags & 0x400):  # SHF_TLS: not where it runs
            continue
        lo, hi = sec.vaddr, sec.vaddr + sec.memsize
        merged = []
        for a, b in spans:
            if not (a < hi and lo < b):
                continue
            if merged and a < merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], b)
            else:
                merged.append([a, b])
        cuts = {lo, hi}
        cuts.update(s.rebased_addr for s in syms
                    if lo < s.rebased_addr < hi)
        for a, b in written:
            cuts.update(x for x in (a, b) if lo < x < hi)
        for a, b in merged:
            cuts.update(x for x in (a, b) if lo < x < hi)
            if lo <= a and b <= hi and clean(a, b):
                out.append(Table(a, b, {}, True))
        cuts = sorted(cuts)
        for a, b in zip(cuts, cuts[1:]):
            if (not any(x < b and a < y for x, y in merged)
                    and clean(a, b)):
                out.append(Table(a, b, {}, True))
    return sorted(out)


def relocation_values(proj):
    """(address of the relocation, the address it stores, at load
    address 0) for the relocations of the file that store an address in
    it."""
    obj = proj.loader.main_object
    for r in obj.relocs:
        sym = r.symbol
        v = r.addend or 0
        if sym is not None and sym.name and not sym.is_import:
            if not sym.rebased_addr:
                continue
            v += sym.rebased_addr
        elif sym is not None and sym.name:
            continue  # another file's symbol
        yield r.rebased_addr, v


class Check:
    """The taint analysis over a settled graph (bcf.Graph) for the tables
    taken as constant; bad: {index of a table: why it is not kept}."""

    def __init__(self, proj, graph, arch, tables):
        self.proj, self.g, self.arch = proj, graph, arch
        self.tables = tables
        self.bounds = [(t.lo, t.hi) for t in tables]
        obj = self.obj = proj.loader.main_object
        self.named = ({x.rebased_addr for x in obj.symbols if x.rebased_addr}
                      | {x.vaddr for x in obj.sections if x.vaddr})
        self.base = load_base(proj)
        self.regs = [r for r in registers(proj.arch)]
        self.sp = proj.arch.register_names[proj.arch.sp_offset]
        # The registers whose known bits are followed from block to block
        # (register_bits): those of the word, not the flags' thunk.
        self.words = {r.name: r.size for r in self.regs
                      if r.size == proj.arch.bytes
                      and not r.name.startswith("cc_")}
        names = {r.name for r in self.regs}
        # What a callee may read at a call, a caller after a return (the
        # calling convention, arch.py), in angr's names of the registers;
        # the stack pointer apart (a table's address in it at a call is
        # not kept: see _exits).
        self.reads = self._angr(arch.call_reads, names)
        # The callee-saved registers hold at a return what they did at
        # the function's start, which the caller still knows; the link
        # register, where the return goes.
        self.results = (self._angr(arch.ret_reads, names)
                        - set(arch.callee_saved) - {arch.lr})
        self.syscall_args = SYSCALL_ARGS[arch.angr_name]
        self.fp = FRAME_POINTERS[arch.angr_name]
        self.bad = {}
        # Tables whose entries may leave the code: {index: why}. In a set
        # of tables (tables_of), -1 - i stands for the entries of table i.
        self.leaving = {}
        self.table_loads = set()      # instructions that load from a table
        self.spilled = set()          # tables ever held in a frame slot
        self.spilled_by = collections.defaultdict(set)  # frame -> tables
        self.escaped = set()          # frames whose addresses got out
        self.pads = landing_pads(proj)
        # Stack arguments, by callee (its start; None: a call whose
        # target is not known): {(callee, offset from the stack pointer at
        # the call, on x86-64 once the return address is pushed): tables
        # in the caller's slot there}; areas: {callee: {(how far the stack
        # pointer is below the caller's frame start at a call, the offsets
        # from the stack pointer of the bytes up to there that the caller
        # wrote)}}; loose: callees of a call with the stack pointer at an
        # offset not known (a landing pad's), which may read any frame at a
        # call (at_calls); tails: {callee: functions that jump to it,
        # freeing their frame}.
        self.outgoing = collections.defaultdict(frozenset)
        self.areas = collections.defaultdict(set)
        self.loose_callees = set()
        self.at_calls = set()
        self.tails = collections.defaultdict(set)
        # {function's start: tables its callers, or the functions that
        # jump to it, may have left in its registers}. A function reads
        # none of them as an address (TABLES), but they are still there
        # at its ways out (leave). A call whose target is not known is a
        # way out.
        self.inherited = collections.defaultdict(frozenset)
        self.analysed = set()         # instructions run
        self.entries = {}             # block -> state at its start
        self.frame_starts = None
        # Stores into objects of data at an address in the file:
        # {(block, instruction, address, size, data's hash): (address,
        # size, data, {symbol of a load in data: (address in the file,
        # size)}, instruction, block)} (kept_bits).
        self.stores = {}
        # What each block passes on, in its last run of the last round:
        # {block: [(where, {register: its value, an expression of the
        # block's in_ and ld_ symbols})]}, the loads of data it makes
        # ({block: {symbol: (address in the file, size)}}), and the blocks
        # entered in ways the graph does not show (register_bits).
        self.flows = {}
        self.block_loads = {}
        self.root_blocks = set()
        # Blocks that code may enter other than by the graph's ways
        # (_entered): at their start, after it ({block: the first such
        # address in it}), and the blocks after those.
        self.entered_roots = set()
        self.inside = {}
        self.after_inside = set()

    def _angr(self, regs, names):
        out = set()
        for r in regs:
            if r[0] == "v" and r[1:].isdigit():
                r = "q" + r[1:]  # ARM64: v0 is the low half of q0
            elif r == "al":
                r = "rax"
            if r in names and r != self.sp:
                out.add(r)
        return frozenset(out)

    # Abstract values.

    def at(self, c, exact=False):
        """The tables whose object holds address c, or ends at it: an
        address just past an object may reach it by going back. Not if
        exact (no offset is added to it) where a section or another
        symbol starts: that one is named (TABLES)."""
        return frozenset(i for i, (lo, hi) in enumerate(self.bounds)
                         if lo <= c < hi or (c == hi and not (
                             exact and hi in self.named)))

    def tables_of(self, v):
        if v[0] == "base":
            return self.at(v[1], exact=True)
        if v[0] == "u":
            return frozenset(self.spilled)
        return v[1] if v[0] == "t" else NONE

    @staticmethod
    def stack_of(v):
        return v[0] in ("sp", "u") or (v[0] == "t" and v[2])

    def join(self, a, b):
        if a == b:
            return a
        return ("t", self.tables_of(a) | self.tables_of(b),
                self.stack_of(a) or self.stack_of(b))

    def loose(self, v):
        return ("t", self.tables_of(v), self.stack_of(v))

    def drop(self, tables, why):
        for i in tables:
            if i < 0:
                self.leaving.setdefault(-1 - i, why)
            else:
                self.bad.setdefault(i, why)

    def _anchors(self, r):
        """The constant parts of r (an offset in the file, without the
        base); None if r has none in a form known."""
        if not r.symbolic:
            return [r.concrete_value]
        if r.op == "__add__":
            return [sum(a.concrete_value for a in r.args if not a.symbolic)
                    & ((1 << 64) - 1)]
        if r.op == "__sub__":
            return self._anchors(r.args[0])
        if r.op == "If":
            a, b = self._anchors(r.args[1]), self._anchors(r.args[2])
            return None if a is None or b is None else a + b
        return None

    def value(self, e, names):
        """The abstract value of expression e; names: {symbol: value}."""
        if not e.symbolic:
            return ("abs", e.concrete_value)
        if e.op == "BVS":
            v = names.get(e.args[0])
            if v is not None:
                return v
        if e.size() == 64:
            loc = split(e)
            if loc is not None and loc[0] in names and names[loc[0]][0] == "sp":
                v = names[loc[0]]
                return ("sp", v[1], v[2] + loc[1])
            if self.base.symbolic:
                r = rebase(self.proj, e)
                if r is not None and not r.symbolic:
                    return ("base", r.concrete_value)
        tables, stack = self._walk(e, names)
        return ("t", tables, stack)

    def _walk(self, e, names):
        memo = {}
        everything = frozenset(range(len(self.tables)))

        def go(x):
            if not isinstance(x, claripy.ast.Base):
                return NONE, False
            k = x.hash()
            if k in memo:
                return memo[k]
            memo[k] = (NONE, False)
            if not x.symbolic or x.op in COMPARISONS:
                out = (NONE, False)
            elif x.op == "BVS":
                v = names.get(x.args[0])
                if v is None:
                    # The load base alone, or a symbol angr made.
                    out = ((everything, True) if x.args[0] == "base"
                           else (NONE, False))
                else:
                    out = (self.tables_of(v), self.stack_of(v))
            elif x.op == "If":
                a, b = go(x.args[1]), go(x.args[2])
                out = (a[0] | b[0], a[1] or b[1])
            elif ("base" in x.variables and self.base.symbolic
                  and x.op in ("__add__", "__sub__", "Concat")):
                r = rebase(self.proj, x)
                anchors = None if r is None else self._anchors(r)
                if anchors is None:
                    out = union(x.args)
                else:
                    t = NONE
                    for c in anchors:
                        t |= self.at(c)
                    rest = go(r)
                    out = (t | rest[0], rest[1])
            else:
                out = union(x.args)
            memo[k] = out
            return out

        def union(args):
            t, s = NONE, False
            for a in args:
                u = go(a)
                t, s = t | u[0], s or u[1]
            return t, s

        return go(e)

    # Frame slots: {(frame, offset of a byte): (value, start, size)}.

    def read_slots(self, slots, frame, off, n):
        got = [slots.get((frame, off + k), (STALE, None, None))
               for k in range(n)]
        if (all(g == got[0] for g in got) and got[0][1] == off
                and got[0][2] == n):
            return got[0][0]
        t, s = NONE, False
        for g in got:
            t, s = t | self.tables_of(g[0]), s or self.stack_of(g[0])
        return ("t", t, s)

    def all_slots(self, slots):
        t, s = frozenset(self.spilled), True
        for v, _, _ in slots.values():
            t, s = t | self.tables_of(v), s or self.stack_of(v)
        return ("t", t, s)

    def frame_value(self, v):
        """The frames value may be an address in: {frame}, or None for any."""
        if v[0] == "sp":
            return {v[1]}
        return None if self.stack_of(v) else set()

    def stack_args(self, frame, k, n):
        """The tables the function that starts at frame may read at
        offsets [k, k + n) from the stack pointer at its start (k >= 0):
        in the slots of a caller, or past the caller's frame, of the
        caller's caller. A function that jumps to it (a tail call) frees
        its frame first: its callers are the callee's."""
        callees, todo = {frame, None}, [frame]
        while todo:
            for g in self.tails.get(todo.pop(), ()):
                if g not in callees:
                    callees.add(g)
                    todo.append(g)
        t = set()
        for c in callees:
            for j in range(k, k + n):
                t |= self.outgoing.get((c, j), NONE)
            if c in self.loose_callees:
                t |= self.at_calls | self.spilled
            for depth, written in self.areas.get(c, ()):
                if k + n > depth:  # past the caller's frame
                    t |= self.at_calls | self.spilled
                if any(j not in written for j in range(k, min(k + n, depth))):
                    t |= self.spilled  # a byte the caller did not write
        return frozenset(t)

    def area(self, regs, slots):
        """Tables in the slots at or above the stack pointer: what a
        callee may read as its stack arguments. With a stack pointer at an
        offset not known, any slot, and any frame at a call (a landing
        pad's stack pointer may be in any)."""
        sp = regs.get(self.sp, CLEAN)
        if sp[0] == "sp":
            return frozenset().union(*[
                self.tables_of(v) for (f, b), (v, _, _) in slots.items()
                if f == sp[1] and b >= sp[2]])
        if not self.stack_of(sp):
            return NONE
        return frozenset(self.at_calls).union(*[
            self.tables_of(v) for v, _, _ in slots.values()])

    def escape_frame(self, v):
        f = self.frame_value(v)
        if f is None:
            self.escaped.add(None)
        else:
            self.escaped |= f

    def inherit(self, dest, regs):
        """A call or jump with regs to the function at dest: what its
        registers may hold there (INHERITED included)."""
        t = self.tainted(regs, {})
        if not t <= self.inherited.get(dest, NONE):
            self.inherited[dest] = self.inherited[dest] | t

    def leave(self, regs, slots, why):
        """For a way out to code not analysed: no table whose address is
        in regs (INHERITED included) or slots is kept, and frames whose
        addresses are there get out."""
        self.drop(self.tainted(regs, slots), why)
        for v in list(regs.values()) + [v for v, _, _ in slots.values()]:
            if self.stack_of(v):
                self.escape_frame(v)

    # One block.

    def run(self, node, regs, slots):
        """Run node from regs ({register: value}) and slots; returns the
        successors and the symbols' values, or None if angr could not."""
        names = {}
        values = {}
        for r in self.regs:
            v = regs.get(r.name, CLEAN)
            n = r.size * 8
            if r.name == "cc_op":
                values[r.name] = claripy.BVV(v[1] if v[0] == "abs" else 0, n)
                continue
            if v[0] == "abs":
                values[r.name] = claripy.BVV(v[1] & ((1 << n) - 1), n)
            elif v[0] == "base" and n == 64:
                values[r.name] = self.base + v[1]
            elif v[0] == "sp" and n == 64:
                sym = f"frame_{v[1]:x}"
                names[sym] = ("sp", v[1], 0)
                values[r.name] = (claripy.BVS(sym, 64, explicit_name=True)
                                  + v[2])
            else:
                sym = f"in_{r.name}"
                names[sym] = self.loose(v)
                values[r.name] = claripy.BVS(sym, n, explicit_name=True)
        counter = [0]
        here = node.addr
        loads = {}  # symbol of a load -> (address in the file, size)

        def load(s, n, address):
            a = self.value(address, names)
            if a[0] == "sp":
                if a[2] < 0:
                    v = self.read_slots(s.globals["slots"], a[1], a[2], n)
                elif a[2] < self.arch.ret_sp:
                    v = CLEAN  # the return address
                else:  # the caller's frame: stack arguments
                    v = ("t", self.stack_args(a[1], a[2], n), True)
            elif self.stack_of(a):
                v = self.all_slots(s.globals["slots"])
            else:
                v = CLEAN
            # From a table: its entries (private data holds no address).
            read = [i for i in self.tables_of(a)
                    if i >= 0 and not self.tables[i].data]
            if read:
                self.table_loads.add(s.scratch.ins_addr)
                v = ("t", self.tables_of(v) | {-1 - i for i in read},
                     self.stack_of(v))
            counter[0] += 1
            sym = f"ld_{here:x}_{counter[0]}"
            names[sym] = v
            if a[0] == "base":
                loads[sym] = (a[1], n)
            return claripy.BVS(sym, n * 8, explicit_name=True)

        def store(s, address, data, n, condition):
            a = self.value(address, names)
            d = self.value(data, names)
            insn = s.scratch.ins_addr
            if a[0] == "base":
                # A table changes where a slot is written; private data
                # keeps the bits that every store writes again
                # (kept_bits).
                hit = [i for i, t in enumerate(self.tables)
                       if not t.data and any(a[1] < slot + 8
                                             and slot < a[1] + n
                                             for slot in t.slots)]
                self.drop(hit, f"stored into at {insn:#x}")
                if any(t.data and a[1] < t.hi and t.lo < a[1] + n
                       for t in self.tables):
                    used = {k: loads[k] for k in data.variables
                            if k in loads}
                    self.stores[(here, insn, a[1], n, data.hash())] = (
                        a[1], n, data, used, insn, here)
            else:
                self.drop(self.tables_of(a), f"may be stored into at "
                                             f"{insn:#x}")
            dt = self.tables_of(d)
            if a[0] == "sp" and a[2] + n <= 0:
                frame, off = a[1], a[2]
                sl = dict(s.globals["slots"])
                sure = condition is None or condition.is_true()
                for k in range(n):
                    old = sl.get((frame, off + k), (STALE, None, None))
                    new = (d, off, n)
                    if not sure:
                        new = (self.join(d, old[0]), None, None)
                    sl[(frame, off + k)] = new
                s.globals["slots"] = sl
                if dt:
                    self.spilled |= dt
                    self.spilled_by[frame] |= dt
                return
            if dt:
                self.drop(dt, f"its address is stored at {insn:#x}")
            if self.stack_of(d):
                self.escape_frame(d)
            if self.stack_of(a) and self.stack_of(d):
                self.escape_frame(a)

        st = blank_state(self.proj, node.addr, values, load, store)
        st.globals["slots"] = dict(slots)
        try:
            succs = successors(self.proj, st,
                               num_inst=len(node.instruction_addrs))
        except Exception:  # noqa: BLE001  angr could not model the code
            return None, names
        self.block_loads[here] = loads
        return succs.all_successors, names

    def kept_bits(self, bad):
        """The bits of the objects of data, but those in bad, that every
        store into them (stores) writes again as the file holds them: a
        greatest fixed point, from the bits each object is taken to keep
        (Table.bits), where a load in a store's data reads the bits its
        bytes keep as the file holds them, and any value elsewhere (in
        another object, a table or any other memory). ({index of an
        object: its bits, as Table.bits}, {index of an object that keeps
        no bit: why})."""
        objs = sorted((t.lo, t.hi, i) for i, t in enumerate(self.tables)
                      if t.data and i not in bad)
        starts = [lo for lo, _, _ in objs]

        def owner(b):
            k = bisect.bisect_right(starts, b) - 1
            return objs[k][2] if k >= 0 and b < objs[k][1] else None

        masks = {}
        for lo, hi, i in objs:
            masks.update(self.tables[i].bits)
        written, why = set(), {}
        for a, n, _, _, insn, _ in self.stores.values():
            for b in range(a, a + n):
                i = owner(b)
                if i is not None:
                    masks.setdefault(b, 0xff)
                    written.add(i)
        memory = self.proj.loader.memory

        def init(b):
            return memory.load(b, 1)[0]

        def known(a, n):
            """(mask, value) of the n bytes at a that a load reads."""
            mask = value = 0
            for k in range(n):
                b = a + k
                if owner(b) is None:
                    continue
                m = masks.get(b, 0xff)
                mask |= m << (8 * k)
                value |= (init(b) & m) << (8 * k)
            return mask, value

        changed = True
        while changed:
            changed = False
            regs = self.register_bits(known)
            for a, n, data, used, insn, block in self.stores.values():
                for k in range(n):
                    if masks.get(a + k):
                        break
                else:
                    continue
                # A store that code may reach by entering its block after
                # the start (_entered) may store anything; one in a block
                # that no way reaches while the objects keep their bits
                # does not run before a store that changes them
                # (register_bits).
                if self.inside.get(block, insn + 1) <= insn:
                    data = claripy.BVS("inside", n * 8)
                elif block not in regs:
                    continue
                # A register the block is entered with holds its known
                # bits, any value in the others.
                for r, (mask, value) in regs.get(block, {}).items():
                    name = f"in_{r}"
                    if name in data.variables:
                        size = self.words[r] * 8
                        x = claripy.BVS(name, size, explicit_name=True)
                        y = claripy.BVS(name + "_any", size,
                                        explicit_name=True)
                        rest = ((1 << size) - 1) ^ mask
                        data = data.replace(x, (y & rest) | value)
                for sym, (la, ln) in used.items():
                    mask, value = known(la, ln)
                    if mask:
                        x = claripy.BVS(sym, ln * 8, explicit_name=True)
                        y = claripy.BVS(sym + "_any", ln * 8,
                                        explicit_name=True)
                        rest = ((1 << (ln * 8)) - 1) ^ mask
                        data = data.replace(x, (y & rest) | value)
                for k in range(n):
                    b = a + k
                    m = masks.get(b) if owner(b) is not None else None
                    if not m:
                        continue
                    keep = self._same_bits(data[8 * k + 7:8 * k], init(b), m)
                    if keep != m:
                        masks[b] = keep
                        # The reason names the store that took the last
                        # bit the object kept (masks only lose bits).
                        i = owner(b)
                        t = self.tables[i]
                        if all(masks.get(c, 0xff) == 0
                               for c in range(t.lo, t.hi)):
                            why[i] = f"stored into at {insn:#x}"
                        changed = True
        bits, none = {}, {}
        for lo, hi, i in objs:
            if i not in written and not self.tables[i].bits:
                continue
            if all(masks.get(b, 0xff) == 0 for b in range(lo, hi)):
                none[i] = why.get(i, "stored into")
                continue
            bits[i] = tuple((b, masks[b]) for b in range(lo, hi)
                            if masks.get(b, 0xff) != 0xff)
        return bits, none

    @staticmethod
    def _same_bits(byte, init, mask):
        """The bits of mask that byte (an expression of 8 bits) holds as
        init does for every value of its symbols; not those the solver
        cannot show in its time."""
        solver = new_solver()
        if not may_hold(solver, byte & mask != init & mask):
            return mask
        keep = 0
        for j in range(8):
            if (mask >> j & 1 and not may_hold(
                    solver, byte[j:j] != (init >> j) & 1)):
                keep |= 1 << j
        return keep

    def out(self, s, names, entry):
        """The registers and slots of successor s of a block entered
        with the registers entry."""
        regs = {r.name: self.value(s.registers.load(r.name), names)
                for r in self.regs}
        regs[INHERITED] = entry.get(INHERITED, CLEAN)
        return regs, s.globals["slots"]

    def tainted(self, regs, slots, which=None):
        t = NONE
        for name, v in regs.items():
            if which is None or name in which:
                t |= self.tables_of(v)
        if which is None:
            for v, _, _ in slots.values():
                t |= self.tables_of(v)
        return t

    # The fixed point.

    def merge(self, addr, regs, slots, work):
        cur = self.entries.get(addr)
        if cur is None:
            new = (dict(regs), dict(slots))
        else:
            r0, s0 = cur
            nr = {k: self.join(r0.get(k, CLEAN), regs.get(k, CLEAN))
                  for k in set(r0) | set(regs)}
            ns = {}
            for k in set(s0) | set(slots):
                a, b = s0.get(k), slots.get(k)
                if a == b:
                    ns[k] = a
                else:
                    va = a[0] if a else STALE
                    vb = b[0] if b else STALE
                    ns[k] = (self.join(va, vb), None, None)
            new = (nr, ns)
            if new == cur:
                return
        self.entries[addr] = new
        work.append(addr)

    def solve(self):
        g = self.g
        model = g.cfg.model
        obj = self.proj.loader.main_object
        calls = {m.addr for n, m, d in model.graph.edges(data=True)
                 if d.get("jumpkind") == "Ijk_Call"}
        symbols = {s.rebased_addr for s in obj.symbols
                   if s.is_function and s.rebased_addr}
        frame_starts = {a for a in g.func_starts
                        if (a in calls or a in symbols)
                        and a not in g.unsafe and not g.jumped_into(a)}
        tails = set(g.sure) | {a for a, f in g.cfg.kb.functions.items()
                               if f.is_plt or f.is_simprocedure}
        moved_calls = set(g._moved_calls())
        self.outside = {a for a, f in g.cfg.kb.functions.items()
                        if f.is_plt or f.is_simprocedure}
        self._entered(model)
        while True:
            before = self._state()
            self.entries = {}
            self.flows, self.block_loads = {}, {}
            self.root_blocks = set()
            work = []
            for n in model.graph.nodes:
                if (n.addr not in g.roots and n.addr not in self.entered_roots
                        and n.addr not in self.after_inside) or not n.block:
                    continue
                if n.addr in g.roots:
                    self.root_blocks.add(n.addr)
                if n.addr in frame_starts:
                    regs = {r.name: CLEAN for r in self.regs}
                    regs[self.sp] = ("sp", n.addr, 0)
                    regs[self.fp] = ("t", NONE, True)  # the caller's
                    regs[INHERITED] = ("t", self.inherited.get(n.addr, NONE),
                                       False)
                else:
                    # Entered in a way the graph does not show: no table's
                    # address is live there, nor the address of a frame
                    # that did not get out (Check.leave at such a way
                    # out, INHERITED included; a landing pad: see _exits).
                    # Callee-saved registers and the stack pointer may
                    # hold a frame's.
                    regs = {r.name: (("t", NONE, True)
                                     if r.name in self.arch.callee_saved
                                     else CLEAN)
                            for r in self.regs}
                self.merge(n.addr, regs, {}, work)
            nodes = {n.addr: n for n in model.graph.nodes}
            while work:
                addr = work.pop()
                node = nodes[addr]
                regs, slots = self.entries[addr]
                succs, names = self.run(node, regs, slots)
                # Its last run says what it passes on (_flow); a block
                # angr cannot run passes nothing known.
                self.flows[addr] = []
                if succs is None:
                    self.flows[addr] = [(m.addr, {}, None) for m in
                                        model.graph.successors(node)]
                    self.drop(self.tainted(regs, slots),
                              f"in a block angr cannot run, {addr:#x}")
                    continue
                self.analysed.update(node.instruction_addrs)
                self._exits(node, regs, slots, succs, names, tails,
                            moved_calls, nodes, work)
            if before == self._state():
                break
        # Frames whose addresses got out: whatever their slots held.
        for f in self.escaped:
            held = (self.spilled if f is None else self.spilled_by[f])
            self.drop(held, "held in a frame whose addresses leave its "
                            "function")

    def _exits(self, node, regs, slots, succs, names, tails, moved_calls,
               nodes, work):
        g = self.g
        model = g.cfg.model
        last = node.instruction_addrs[-1]
        boring = [s for s in succs if s.history.jumpkind == "Ijk_Boring"]
        for s in succs:
            kind = s.history.jumpkind
            if kind == "Ijk_Call" or kind.startswith("Ijk_Sys"):
                r, sl = self.out(s, names, regs)
                if kind == "Ijk_Call":
                    args, what = self.reads, "a call"
                elif kind == "Ijk_Sys_syscall":
                    args, what = self.syscall_args, "a system call"
                else:  # x86-64's int 0x80 reads ebx, ecx, ...
                    args, what = set(r) - {self.sp}, "a system call"
                self.drop(self.tainted(r, sl, set(args)),
                          f"passed to {what} at {last:#x}")
                for a in args:
                    if self.stack_of(r.get(a, CLEAN)):
                        self.escape_frame(r[a])
                self.drop(self.tables_of(r[self.sp]),
                          f"the stack pointer may point into it at {what} "
                          f"at {last:#x}")
                if kind == "Ijk_Call" and s.regs.pc.symbolic:
                    # The callee may be code not analysed, which may read
                    # any register (not the stack pointer: as at any
                    # call, it reads the frame through _stack_args).
                    self.drop(self.tainted(r, {}),
                              f"live at a call at {last:#x} whose target is "
                              "not known")
                    for k, v in r.items():
                        if k != self.sp and self.stack_of(v):
                            self.escape_frame(v)
                elif kind == "Ijk_Call":
                    self.inherit(s.regs.pc.concrete_value, r)
                if kind == "Ijk_Call":
                    self._stack_args(s, r, sl, last, nodes)
                ret = node.addr + node.size
                after = {k: (v if k in self.arch.callee_saved
                             or k == INHERITED else CLEAN)
                         for k, v in r.items()}
                if kind == "Ijk_Call" and self.pads:
                    # The unwinder may resume at a landing pad, which angr
                    # may not have decoded, with the callee-saved
                    # registers and the frame as they are here.
                    why = (f"live at a call at {last:#x} that may throw to "
                           "a landing pad")
                    self.drop(self.tainted(
                        after, {}, set(self.arch.callee_saved) - {self.sp}),
                        why)
                    self.drop(self.area(r, sl), why)
                if kind == "Ijk_Call" and self.arch.ret_sp:
                    sp = r[self.sp]
                    after[self.sp] = (("sp", sp[1], sp[2] + self.arch.ret_sp)
                                      if sp[0] == "sp" else sp)
                elif kind != "Ijk_Call":
                    after = r
                if kind == "Ijk_Call" and not s.regs.pc.symbolic:
                    t = s.regs.pc.concrete_value
                    if (self.obj.contains_addr(t) and t not in self.outside
                            and (t not in nodes or nodes[t].block is None)):
                        self.leave(r, sl, f"live at a call at {last:#x} to "
                                          "code not analysed")
                if last in moved_calls:
                    # The callee returns elsewhere: whatever the registers
                    # hold may be read there, the convention aside.
                    self.leave(r, sl, f"live at a call at {last:#x} whose "
                                      "callee returns elsewhere")
                    continue
                # The callee's frame was below the stack pointer.
                sp = r[self.sp]
                sl = {k: v for k, v in sl.items()
                      if sp[0] == "sp" and not (k[0] == sp[1]
                                                and k[1] < sp[2])}
                if ret not in nodes:
                    self.leave(after, sl, f"live at a call at {last:#x} "
                                          "whose return is not analysed")
                    continue
                # Only the callee-saved registers hold what they did
                # (a system call too: it may write the others).
                self._flow(node, ret, s, self.arch.callee_saved)
                self.merge(ret, after, sl, work)
            elif kind == "Ijk_Ret":
                r, sl = self.out(s, names, regs)
                self.drop(self.tainted(r, sl, set(self.results)),
                          f"returned at {last:#x}")
            elif kind != "Ijk_Boring":
                # A trap (brk, int3, ud2, an instruction VEX cannot
                # decode): its handler may read the registers and the
                # frame. The code after it is not followed: what it makes
                # is found by the scan, as code not analysed.
                r, sl = self.out(s, names, regs)
                self.leave(r, sl, f"live at a trap at {last:#x} ({kind})")
        # Jumps and branches: where a direct one goes, where the provers
        # listed an indirect one going (not angr's guesses).
        own = None
        for s in boring:
            r, sl = self.out(s, names, regs)
            pc = s.regs.pc
            if not pc.symbolic:
                dests = [pc.concrete_value]
            elif last in g.unresolved:
                self.leave(r, sl, f"live at a jump at {last:#x} whose "
                                  "targets are not listed")
                continue
            elif last in g.sites:
                dests = sorted(g.targets.get(last, ()))
            else:
                dests = [None]  # the PLT's: to another file
            for d in dests:
                if own is None:
                    own = self._own(node)
                if d is None or (d in tails and d not in own):
                    self.drop(self.tainted(r, sl, set(self.reads)),
                              f"passed to a tail call at {last:#x}")
                    if d is not None:
                        self.tail(r, d)
                        self.inherit(d, r)
                    for a in self.reads:
                        if self.stack_of(r.get(a, CLEAN)):
                            self.escape_frame(r[a])
                    continue
                if d not in nodes or nodes[d].block is None:
                    self.leave(r, sl, f"live at a jump at {last:#x} to code "
                                      "not analysed")
                    continue
                self._flow(node, d, s)
                self.merge(d, r, sl, work)

    def _entered(self, model):
        """The blocks that code may enter in a way the graph does not
        show, for register_bits and kept_bits: at a reference into the
        code (Graph.referenced: code outside the file may jump there), or
        where the unwinder may resume it (unwinder_entries: a landing pad,
        or any instruction of a function whose pads are not known). One
        entered at its start is in entered_roots, one entered after its
        start in inside, with the first such address, and the blocks it
        leads to in after_inside: solve enters those and the first as it
        enters a root (with no value known), besides their ways in, and
        register_bits takes them as roots (with no bit known); kept_bits
        takes a store in an inside block, at or after its first such
        address, to store anything. (Graph.roots has the blocks that a reference goes to the start
        of.)"""
        pads, ranges = unwinder_entries(self.proj)
        points = sorted(set(self.g.referenced) | pads)
        merged = []  # the ranges, apart and in order
        for r_lo, r_hi in sorted(ranges):
            if merged and r_lo <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], r_hi)
            else:
                merged.append([r_lo, r_hi])
        los = [lo for lo, _ in merged]
        self.entered_roots, self.inside = set(), {}
        self.after_inside = set()
        for n in model.graph.nodes:
            if not n.block:
                continue
            lo, hi = n.addr, n.addr + max(n.size, 1)
            first = None
            i = bisect.bisect_left(points, lo)
            if i < len(points) and points[i] == lo:
                self.entered_roots.add(lo)
                i += 1
            if i < len(points) and points[i] < hi:
                first = points[i]
            # The range that holds the block's start, or the next one.
            k = bisect.bisect_right(los, lo) - 1
            p = None
            if k >= 0 and merged[k][1] > lo:
                self.entered_roots.add(lo)
                p = lo + 1
            elif k + 1 < len(merged):
                p = merged[k + 1][0]
            if p is not None and p < hi and (first is None or p < first):
                first = p
            if first is not None:
                self.inside[lo] = first
                self.after_inside |= {m.addr for m in
                                      model.graph.successors(n)}

    def cut_off(self):
        """In a pass after another, the instructions that the check of
        the pass before ran (or left out in turn: Graph.analysed_before)
        and that no block a way reaches now holds: this pass reads the
        output of the one before, whose patches cut them off, as they cut
        off a block with no known way in (Graph.roots_before), whether
        angr decodes them now or not (on x86-64 it does not scan the code
        after a return). Code that does not run makes no address and
        jumps nowhere, so scan and scan_targets leave it out. Code that
        no way reached before either is still scanned, as in a first
        pass (angr's graph is a hint), and so are the bytes of a block
        that a way reaches, which angr may not be able to run, and where
        the threading may have written new instructions."""
        before = self.g.analysed_before
        if self.g.roots_before is None or not before:
            return set()
        spans = sorted((n.addr, n.addr + n.size)
                       for n in self.g.cfg.model.graph.nodes
                       if n.block and n.addr in self.entries)
        starts = [lo for lo, _ in spans]
        reach = 0  # how far the spans that start at or before go
        far = []
        for _, hi in spans:
            reach = max(reach, hi)
            far.append(reach)
        out = set()
        for a in before:
            i = bisect.bisect_right(starts, a) - 1
            if i < 0 or far[i] <= a:
                out.add(a)
        return out

    def _flow(self, node, dest, s, keep=None):
        """Record that node, by its successor s, enters dest with the
        values of its word registers (but those not in keep), under the
        guard of that exit."""
        self.flows[node.addr].append((dest, {
            r: s.registers.load(r) for r in self.words
            if keep is None or r in keep}, s.scratch.guard))

    def register_bits(self, known):
        """The known bits of the word registers on every way into each
        block (bits.py), where a load of data in a block reads the bits
        known(address, size) gives: {block: {register: (mask, value)}}.
        A greatest fixed point from the ways in that the graph shows, on
        the blocks' last runs (flows); a block entered in another way (a
        root: code outside the file, a jump whose targets are not
        listed, a return elsewhere; a reference into the code or a
        landing pad, _entered; a block that one entered after its start
        leads to, as it may take any exit with any value) or by a block
        angr cannot run has none, and a call's return only those of the
        callee-saved registers. A way whose guard the
        bits of its block make false passes nothing (as the propagation's
        exits, but decided by the bits alone): while the objects keep
        their bits, no execution takes it. A block that no way reaches
        is not in the result, and none of its code runs while they do."""
        roots = self.root_blocks | self.entered_roots | self.after_inside
        entry = {a: {} for a in roots}
        work = list(roots)
        while work:
            a = work.pop()
            env = {f"in_{r}": kb for r, kb in entry[a].items()}
            for sym, (la, ln) in self.block_loads.get(a, {}).items():
                kb = known(la, ln)
                if kb[0]:
                    env[sym] = kb
            k = kbits.Known(env)
            for dest, exprs, guard in self.flows.get(a, ()):
                if guard is not None and k.boolean(guard) is False:
                    continue
                out = {}
                for r, e in exprs.items():
                    kb = k(e)
                    if kb[0]:
                        out[r] = kb
                cur = entry.get(dest)
                if cur is not None:
                    out = {r: j for r, j in (
                        (r, kbits.join(kb, out[r])) for r, kb in cur.items()
                        if r in out) if j[0]}
                    if out == cur:
                        continue
                entry[dest] = out
                work.append(dest)
        return entry

    def _state(self):
        return (frozenset(self.spilled),
                dict(self.outgoing),
                {c: frozenset(a) for c, a in self.areas.items()},
                frozenset(self.loose_callees), frozenset(self.at_calls),
                {c: frozenset(g) for c, g in self.tails.items()},
                dict(self.inherited))

    def _stack_args(self, s, r, sl, last, nodes):
        """Record what a call passes on the stack; a callee not analysed
        (in another file, or not known) may read all of it."""
        pc = s.regs.pc
        t = None if pc.symbolic else pc.concrete_value
        area = self.area(r, sl)
        self.at_calls |= area
        sp = r[self.sp]
        if sp[0] == "sp":
            written = set()
            for (f, b), (v, _, _) in sl.items():
                if f != sp[1] or b < sp[2]:
                    continue
                written.add(b - sp[2])
                tv = self.tables_of(v)
                if tv:
                    k = (t, b - sp[2])
                    self.outgoing[k] = self.outgoing[k] | tv
            self.areas[t].add((-sp[2], frozenset(written)))
        elif self.stack_of(sp):
            self.loose_callees.add(t)
        if (t is None or t in self.outside or t not in nodes
                or nodes[t].block is None):
            self.drop(area, f"passed on the stack to a call at {last:#x} "
                            "not analysed")

    def tail(self, regs, dest):
        """A jump from the frame in regs' stack pointer to the function at
        dest, which reads the stack arguments of that frame's callers."""
        sp = regs.get(self.sp, CLEAN)
        if sp[0] == "sp":
            self.tails[dest].add(sp[1])
        elif self.stack_of(sp):
            self.loose_callees.add(dest)

    def _own(self, node):
        """Blocks of node's function in angr's graph (a jump back to the
        function's own start is a loop, not a tail call)."""
        f = self.g.cfg.kb.functions.get(node.function_address)
        return set(f.block_addrs_set) if f is not None else set()


def landing_pads(proj):
    """Whether the unwinder may resume the file's code at a landing pad:
    its unwinding tables name a personality routine or a
    language-specific data area (a CIE's augmentation has P or L), it has
    a .gcc_except_table, or the tables cannot be read.
    TODO: list the landing pads from the LSDAs, so that only what is live
    at a call one covers is dropped."""
    from elftools.elf.elffile import ELFFile
    from elftools.dwarf.callframe import CIE

    try:
        with open(proj.loader.main_object.binary, "rb") as f:
            elf = ELFFile(f)
            if not elf.num_sections():
                return True
            if elf.get_section_by_name(".gcc_except_table") is not None:
                return True
            if elf.get_section_by_name(".eh_frame") is None:
                return any(seg["p_type"] == "PT_GNU_EH_FRAME"
                           for seg in elf.iter_segments())
            dwarf = elf.get_dwarf_info()
            if not dwarf.has_EH_CFI():
                return True
            for e in dwarf.EH_CFI_entries():
                if isinstance(e, CIE) and (
                        b"P" in e.header.augmentation
                        or b"L" in e.header.augmentation):
                    return True
    except Exception:  # noqa: BLE001  tables that cannot be read
        return True
    return False


# Readers of a value in an LSDA, by its encoding (DW_EH_PE_*, the low
# four bits; no modifier): (bytes, offset) -> (value, next offset).
def _uleb(data, i):
    v = shift = 0
    while True:
        b = data[i]
        i += 1
        v |= (b & 0x7F) << shift
        shift += 7
        if not b & 0x80:
            return v, i


def _sleb(data, i):
    v, j = _uleb(data, i)
    bits = 7 * (j - i)
    if v >> (bits - 1) & 1:
        v -= 1 << bits
    return v, j


def _fixed(size, signed):
    def read(data, i):
        if i + size > len(data):
            raise IndexError(i)
        return (int.from_bytes(data[i:i + size], "little", signed=signed),
                i + size)
    return read


_LSDA_READ = {0x01: _uleb, 0x02: _fixed(2, False), 0x03: _fixed(4, False),
              0x04: _fixed(8, False), 0x09: _sleb, 0x0A: _fixed(2, True),
              0x0B: _fixed(4, True), 0x0C: _fixed(8, True)}


def _lsda_pads(data, i, start):
    """The landing pads that the LSDA at offset i of data names, for the
    function that starts at start (GCC's format, which LLVM writes too:
    an LPStart, a type table's offset, then the call sites, each a start,
    a length, a landing pad from LPStart or 0 for none, and an action);
    None where it is in a form this does not read (an LPStart of its own,
    a call site's encoding with a modifier, a table that does not end
    where its length says)."""
    if data[i] != 0xFF:          # LPStart: the function's start only
        return None
    i += 1
    ttype = data[i]
    i += 1
    if ttype != 0xFF:            # the type table's offset
        _, i = _uleb(data, i)
    read = _LSDA_READ.get(data[i])
    if read is None:
        return None
    length, i = _uleb(data, i + 1)
    end = i + length
    pads = set()
    while i < end:
        _, i = read(data, i)
        _, i = read(data, i)
        pad, i = read(data, i)
        _, i = _uleb(data, i)
        if pad:
            pads.add(start + pad)
    if i != end:
        return None
    return pads


def unwinder_entries(proj):
    """Where the unwinder may resume the file's code, as it is loaded:
    (the landing pads its LSDAs name, the ranges [lo, hi) of code where
    it may resume at any instruction). Each entry of the unwinding tables
    whose CIE names a personality routine or an LSDA (P or L) is read: an
    entry with no LSDA has no pad, and the range of one whose LSDA this
    cannot read (_lsda_pads), or whose pointers are absolute in a file
    loaded anywhere (a relocation may write them), is of the second
    kind. Tables that cannot be read, or that landing_pads finds the
    unwinder may resume the code by and that name no personality routine
    and no LSDA, make the whole file such a range."""
    from elftools.dwarf.callframe import FDE
    from elftools.elf.elffile import ELFFile

    if not landing_pads(proj):
        return set(), []
    obj = proj.loader.main_object
    delta = obj.mapped_base - obj.linked_base
    everywhere = (set(), [(obj.min_addr, obj.max_addr + 1)])
    pads, ranges, seen = set(), [], False
    segments = {}

    def blob(a):
        """(bytes of the segment that holds a, a's offset in them)."""
        seg = obj.find_segment_containing(a)
        if seg is None:
            raise KeyError(a)
        if seg.vaddr not in segments:
            segments[seg.vaddr] = proj.loader.memory.load(seg.vaddr,
                                                          seg.memsize)
        return segments[seg.vaddr], a - seg.vaddr

    try:
        with open(obj.binary, "rb") as f:
            elf = ELFFile(f)
            if elf.get_section_by_name(".eh_frame") is None:
                return everywhere
            for e in elf.get_dwarf_info().EH_CFI_entries():
                if not isinstance(e, FDE):
                    continue
                aug = e.cie.header.augmentation
                if b"P" not in aug and b"L" not in aug:
                    continue
                seen = True
                encs = e.cie.augmentation_dict
                lo = e.header["initial_location"] + delta
                hi = lo + e.header["address_range"]
                if obj.pic and any(
                        encs.get(k, 0x10) & 0x70 != 0x10 and
                        encs.get(k, 0x10) != 0xFF
                        for k in ("FDE_encoding", "LSDA_encoding")):
                    if encs.get("FDE_encoding", 0x10) & 0x70 != 0x10:
                        return everywhere
                    ranges.append((lo, hi))
                    continue
                lsda = getattr(e, "lsda_pointer", None)
                if lsda is None:
                    if b"L" in aug:  # an LSDA not read
                        ranges.append((lo, hi))
                    continue
                if not lsda:
                    continue
                try:
                    got = _lsda_pads(*blob(lsda + delta), lo)
                except (KeyError, IndexError):
                    got = None
                if got is None:
                    ranges.append((lo, hi))
                else:
                    pads |= got
    except Exception:  # noqa: BLE001  tables that cannot be read
        return everywhere
    if not seen:
        return everywhere
    return pads, ranges


def scan(proj, tables, analysed):
    """The tables that code no prover analysed may compute an address in:
    {index: why}. ARM64: an adrp of a page of the object, or an adr into
    it, at a word not analysed; x86-64: a 32-bit offset from the end of
    an instruction into the object at a byte not in an instruction
    analysed."""
    obj = proj.loader.main_object
    out = {}
    arm = proj.arch.name == "AARCH64"
    insn_bytes = set() if arm else _analysed_bytes(proj, analysed)
    for sec in obj.segments:
        if not sec.is_executable or not sec.memsize:
            continue
        data = proj.loader.memory.load(sec.vaddr, sec.memsize)
        if arm:
            for k in range(0, len(data) - 3, 4):
                a = sec.vaddr + k
                if a in analysed:
                    continue
                w = int.from_bytes(data[k:k + 4], "little")
                if w & 0x1F000000 != 0x10000000:
                    continue  # not adr / adrp
                imm = ((w >> 29) & 3) | (((w >> 5) & 0x7FFFF) << 2)
                if imm >> 20:
                    imm -= 1 << 21
                if w >> 31:  # adrp
                    page = (a & ~0xFFF) + (imm << 12)
                    hit = [i for i, t in enumerate(tables)
                           if page <= t.hi and t.lo < page + 0x1000]
                else:
                    hit = [i for i, t in enumerate(tables)
                           if t.lo <= a + imm <= t.hi]
                for i in hit:
                    out.setdefault(i, f"an address in it is made at {a:#x}, "
                                      "in code not analysed")
        else:
            for k in range(0, len(data) - 3):
                a = sec.vaddr + k
                if a in insn_bytes:
                    continue
                d = int.from_bytes(data[k:k + 4], "little", signed=True)
                for extra in (0, 1, 2, 4):
                    t_addr = a + 4 + extra + d
                    for i, t in enumerate(tables):
                        if t.lo <= t_addr <= t.hi:
                            out.setdefault(i, f"an address in it may be "
                                              f"made at {a:#x}, in code "
                                              "not analysed")
    return out


def targets(proj, tables, which):
    """The code addresses in the slots of the tables at the indices in
    which, by the slots' addresses."""
    obj = proj.loader.main_object
    out = {}
    for i in which:
        for a, off in tables[i].slots.items():
            seg = obj.find_segment_containing(off)
            if seg is not None and seg.is_executable:
                out[a] = off
    return out


def entered(proj, graph, analysed, loads, slots):
    """{target: why code outside the file may enter it}, for the code
    addresses in slots ({slot: target}, those of tables whose entries do
    not leave the code): another reference to it (see the module's doc).
    loads: the instructions that load from a table."""
    quiet = set(slots.values())
    out = {}
    for at, v in relocation_values(proj):
        if v in quiet and at not in slots:
            out.setdefault(v, f"the relocation at {at:#x} points to it")
    if quiet and landing_pads(proj):
        # TODO: list the landing pads from the LSDAs.
        return {t: "the unwinder may resume the code at a landing pad "
                   "that angr need not know" for t in quiet}
    xrefs = graph.cfg.kb.xrefs.xrefs_by_dst
    for t in sorted(quiet):
        for x in xrefs.get(t, ()):
            if x.ins_addr is not None and x.ins_addr not in loads:
                out.setdefault(t, f"the code at {x.ins_addr:#x} refers "
                                  "to it")
    for t, why in scan_targets(proj, quiet, analysed).items():
        out.setdefault(t, why)
    return out


def _analysed_bytes(proj, analysed):
    out = set()
    for a in analysed:
        insn = proj.factory.block(a, num_inst=1).capstone.insns
        if insn:
            out.update(range(a, a + insn[0].size))
    return out


def scan_targets(proj, targets, analysed):
    """{target: where} for the code addresses in targets that code no
    prover analysed may make or jump to: ARM64, an adr to it, an adrp of
    its page, or a b, bl, b.cond, cbz, cbnz, tbz or tbnz to it, at a word
    not analysed; x86-64, at a byte not in an instruction analysed, a
    32-bit offset from an instruction's end to it after a ModRM byte that
    makes it relative to rip, or after the opcode of a call, a jmp or a
    jcc, or an 8-bit offset after that of a short jump, a jcc, a loop or
    a jrcxz."""
    obj = proj.loader.main_object
    targets = set(targets)
    pages = {t & ~0xFFF for t in targets}
    out = {}
    arm = proj.arch.name == "AARCH64"
    insn_bytes = set() if arm else _analysed_bytes(proj, analysed)

    def hit(t, a):
        if t in targets and t not in out:
            out[t] = f"its address may be made at {a:#x}, in code not analysed"

    def go(t, a):
        if t in targets and t not in out:
            out[t] = f"code not analysed may jump to it at {a:#x}"

    def signed(v, bits):
        return v - (1 << bits) if v >> (bits - 1) else v

    for sec in obj.segments:
        if not sec.is_executable or not sec.memsize:
            continue
        data = proj.loader.memory.load(sec.vaddr, sec.memsize)
        if arm:
            for k in range(0, len(data) - 3, 4):
                a = sec.vaddr + k
                if a in analysed:
                    continue
                w = int.from_bytes(data[k:k + 4], "little")
                if w & 0x1F000000 == 0x10000000:  # adr, adrp
                    imm = signed(((w >> 29) & 3) | (((w >> 5) & 0x7FFFF) << 2),
                                 21)
                    if w >> 31:
                        page = (a & ~0xFFF) + (imm << 12)
                        if page in pages:
                            for t in targets:
                                if t & ~0xFFF == page:
                                    hit(t, a)
                    else:
                        hit(a + imm, a)
                elif w & 0x7C000000 == 0x14000000:  # b, bl
                    go(a + 4 * signed(w & 0x3FFFFFF, 26), a)
                elif (w & 0xFF000010 == 0x54000000  # b.cond
                      or w & 0x7E000000 == 0x34000000):  # cbz, cbnz
                    go(a + 4 * signed((w >> 5) & 0x7FFFF, 19), a)
                elif w & 0x7E000000 == 0x36000000:  # tbz, tbnz
                    go(a + 4 * signed((w >> 5) & 0x3FFF, 14), a)
        else:
            for k in range(1, len(data)):
                a = sec.vaddr + k
                if a in insn_bytes:
                    continue
                op = data[k - 1]
                if k + 4 <= len(data):
                    d = int.from_bytes(data[k:k + 4], "little", signed=True)
                    if op & 0xC7 == 0x05:  # ModRM: rip + disp32
                        for extra in (0, 1, 2, 4):
                            hit(a + 4 + extra + d, a)
                    if (op in (0xE8, 0xE9) or (
                            0x80 <= op <= 0x8F and k >= 2
                            and data[k - 2] == 0x0F)):
                        go(a + 4 + d, a)
                if op == 0xEB or 0x70 <= op <= 0x7F or 0xE0 <= op <= 0xE3:
                    go(a + 1 + signed(data[k], 8), a)
    return out


def check(proj, graph, arch, tables, quiet=()):
    """For tables (candidates) on the settled graph, where the targets
    of the tables at the indices in quiet are taken as entered only by
    the jumps that list them: ({index of a table: why it is not kept},
    {index of a table: why its entries may leave the code}, {target of a
    table in quiet: why code outside the file may enter it}, {index of an
    object of data that the code stores into: the bits it keeps, as
    Table.bits} (Check.kept_bits), the instructions it ran or left out
    as cut off (Check.cut_off), for the pass after this one)."""
    bad = {}
    c = Check(proj, graph, arch, tables)
    for at, v in relocation_values(proj):
        for i in c.at(v, exact=True):
            bad.setdefault(i, f"the relocation at {at:#x} points into it")
    c.solve()
    for i, why in c.bad.items():
        bad.setdefault(i, why)
    analysed = c.analysed | c.cut_off()
    for i, why in scan(proj, tables, analysed).items():
        bad.setdefault(i, why)
    bits, none = c.kept_bits(set(bad))
    for i, why in none.items():
        bad.setdefault(i, why)
    slots = targets(proj, tables, [i for i in quiet if i not in bad
                                   and i not in c.leaving])
    return (bad, dict(c.leaving),
            entered(proj, graph, analysed, c.table_loads, slots), bits,
            frozenset(analysed))
