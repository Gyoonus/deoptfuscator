"""Removal of bogus control flow from ARM64 and x86-64 ELF files.

deobfuscate_so() patches every conditional branch it proves constant: it
becomes a jump to its target (always taken) or nops (never taken), of the
same length (`b.cond`, `cbz`/`cbnz`, `tbz`/`tbnz` on ARM64: `b` or `nop`;
`jcc` on x86-64: `jmp`, after nops where it is shorter, or a multi-byte
nop: no byte is left after a jump that nothing runs). So does a branch
whose two sides do the same: they
reach the same instruction, one of them perhaps after instructions that
only write registers nothing reads afterwards (see liveness.py). A
conditional select whose condition is proven constant (`csel` and its
family on ARM64, `cmovcc` between registers on x86-64) becomes the move it
always does: control-flow flattening turns the branches of bogus control
flow into selects of the next state. The code
that computes the predicates stays in place, its result unused. Nothing is
executed: the proofs are symbolic, see common.py, paths.py and
propagate.py.

Jumps into a flattening dispatcher are then threaded (deflat.py). A pass
that threads one is followed by another on its output (PASSES in all at
most), as a compiler runs its passes again: a dispatcher that only the
function's entry still falls into, as at -O0, is then entered with one
state, its branches are proven like any other and the jumps between them
threaded. Each pass keeps the behaviour of the file it reads.

The proofs rest on these assumptions, also listed in every report (the
calling convention, the PLT rule and the lifter for the file's instruction
set, see arch.py):
"""

import bisect
import collections
import logging
import os
import time
import types

from .private import relocation_values
from .jumps import (
    StaticMemory,
    around,
    function_entries,
    indirect_jumps,
    listed_resolvers,
)

ENTRY = (
    "Code is entered only at the starts of the functions angr finds, at "
    "addresses that data or code refer to (angr's references, and the "
    "code addresses that relocations write; in a shared library or PIE, "
    "not a number that the instructions referring to it hold as an "
    "immediate, as the file is never loaded at 0 and the code adds its "
    "load base to no such number in another block), at blocks with no known "
    "predecessor (such as exception landing pads), and by indirect jumps "
    "to the targets that the path prover lists (angr's own targets are "
    "only a hint). A function angr finds whose start is neither a "
    "function symbol, nor in the unwinding tables, nor the target of a "
    "direct call, and that only such jumps lead to, is a case of their "
    "tables, not a function. The prover lists the targets from what the "
    "file fixes: memory in "
    "segments that are never writable keeps the bytes of the file, and a "
    "GOT slot relocated to a symbol holds the address of that symbol, "
    "which is the start of a function, here or in another file. The "
    "stubs of the PLT go to the functions the dynamic linker binds them "
    "to. An indirect jump whose targets cannot be listed stays in its "
    "function, whose code lies between the function entry before the "
    "jump and the next one (entries: function symbols and the targets of "
    "direct calls); it may go to any instruction there, so nothing in "
    "that code (or in angr's function with the jump) is proven constant.")
LOADS = ("Loads from the GOT, and from the data objects its slots point to "
         "(within the size of their symbol), do not fault.")
STACK = (
    "A function's frame (the memory below the stack pointer at its start) "
    "changes only by the function's own stores, and during its calls, "
    "until an address in it is stored outside the frame or passed to a "
    "call; memory below the current stack pointer may change at any time, "
    "but for the 128 bytes just below it on x86-64 (the red zone of the "
    "System V AMD64 ABI). Loads and stores between the stack pointer (on "
    "x86-64, the start of its red zone) and the stack pointer at the "
    "function's start do not fault: the stack does not overflow. "
    "This holds when a function starts with nothing below its stack "
    "pointer in use and uses no value left in memory it has not written "
    "as a pointer, and when its callees use the callee-saved registers "
    "only to restore them and keep no address in its frame that it did "
    "not pass to them (such as that of a stack argument) after they "
    "return. A frame does not wrap around the address space: an address "
    "in it is the stack pointer at the function's start plus a signed "
    "offset, also after a loop that moves the stack pointer.")


LIBC = (
    "Made only when asked (libc_pointers): a call through the PLT to a "
    "standard C function of libc.py, but strtok, qsort, bsearch, atexit "
    "and the strto* functions, reads and writes the caller's frame only "
    "through the pointers passed to it (in its arguments, and for a "
    "variadic one also in the caller's slots), and keeps none of them once "
    "it returns: no address in the frame is left anywhere by it but in "
    "its result, for the functions that return a pointer into what an "
    "argument points to (memcpy, strchr, fgets and the like), as the "
    "caller reads no other register the call may have written. No address "
    "in a frame is read back from what the program printed or wrote "
    "(scanf's %p, fread).")


def assumptions(arch):
    """The assumptions of a run on arch (an arch.Arch class)."""
    return [x for x in (ENTRY, arch.decoding, arch.calling_convention,
                        STACK, arch.by_definition_assumption,
                        arch.prototype_assumption, LOADS, arch.lifter)
            if x]


def _all_assumptions():
    from .arch import Amd64, Arm64
    out = []
    for a in (Arm64, Amd64):
        for x in assumptions(a):
            if x not in out:
                out.append(x)
    return out


ASSUMPTIONS = _all_assumptions()
__doc__ += "".join(f"\n- {a}" for a in ASSUMPTIONS)

for _name in ("angr", "cle", "pyvex", "claripy", "archinfo"):
    logging.getLogger(_name).setLevel(logging.ERROR)


def numbers(cfg, targets):
    """The addresses of targets (in code, that angr's references name)
    that are numbers, not addresses, in a shared library or PIE: every
    reference angr has to each is from an instruction that holds it as an
    immediate operand, in a block that makes no value equal to the load
    base plus it (where common.blank_state puts the base: what an
    instruction makes from its own address, adr, adrp, a literal, lea
    rip, a branch's target, and what the block computes from that), in a
    temporary, a register or the target at an exit, or the address or the
    data of a load or a store. Such a number (cJSON compares a code point
    with 0xd800) is the same wherever the file is loaded, and the file is
    never loaded at 0 (the kernel puts a mapping at page 0 only when
    asked for that address, which the dynamic linker never does), so it
    is not the address of anything in the file, as a word that no
    relocation writes is not. A displacement or a shifted immediate is
    not one: the base may be in the register it is added to. A block angr
    cannot run, or that does not hold the instruction, keeps its
    references. None in an executable linked where it runs."""
    from angr import claripy
    from capstone import CS_OP_IMM

    from .common import blank_state, load_base, rebase, successors
    proj = cfg.project
    if not load_base(proj).symbolic:
        return set()
    cache = proj.__dict__.setdefault("_deopt_made", {})
    regs = [r.name for r in proj.arch.register_list if r.general_purpose]

    def offset(e):
        r = rebase(proj, e)
        return None if r is None or r.symbolic else r.concrete_value

    def made(block):
        """(the offsets from the base that the block makes, its
        instructions by address), or None if angr cannot run it."""
        if block in cache:
            return cache[block]
        out = set()

        def keep(e):
            if e is not None and (v := offset(e)) is not None:
                out.add(v)

        def load(s, n, a):
            keep(a)
            return claripy.BVS("number_ld", n * 8)

        def store(s, a, d, n, c):
            keep(a)
            keep(d)
        try:
            insns = {i.address: i
                     for i in proj.factory.block(block).capstone.insns}
            st = blank_state(proj, block, {}, load, store)
            for s in successors(proj, st).all_successors:
                for e in s.scratch.temps:
                    keep(e)
                for r in regs:
                    keep(s.registers.load(r))
                keep(s.regs.ip)
            got = (out, insns)
        except Exception:  # noqa: BLE001  angr could not run it
            got = None
        cache[block] = got
        return got

    def immediate(insn, t):
        """insn holds t as an immediate operand."""
        return any(o.type == CS_OP_IMM and o.imm % 2**64 == t
                   for o in insn.insn.operands)

    def number(t):
        xs = cfg.kb.xrefs.xrefs_by_dst.get(t)
        if not xs:
            return False
        for x in xs:
            if x.ins_addr is None or x.block_addr is None:
                return False
            m = made(x.block_addr)
            insn = None if m is None else m[1].get(x.ins_addr)
            if insn is None or not immediate(insn, t) or t in m[0]:
                return False
        return True
    return {t for t in targets if number(t)}


class NativeError(Exception):
    """The file cannot be deobfuscated (message for the user)."""


def _import_angr():
    try:
        import angr  # noqa: F401
    except ImportError:
        raise NativeError(
            "native support needs angr: pip install 'deoptfuscator[native]'"
        ) from None


class Graph:
    """The CFG with what is known so far: blocks that may run (live),
    edges never taken (dead: the other side of proven branches), and where
    the indirect jumps go (see jumps.py)."""

    def __init__(self, cfg, arch, moved=(), assumed=None, quiet=(),
                 data=(), roots_before=None, bits=None,
                 analysed_before=frozenset()):
        """assumed: slots taken to keep the value the dynamic linker
        writes (StaticMemory, private.py); quiet: code addresses that
        only such slots refer to, for code outside the file; data:
        objects of private data taken to keep the file's bytes; bits:
        {address of a byte of one: the mask of the bits it keeps}, for
        the bytes that keep fewer than all of them (private.Table.bits);
        roots_before: in a pass after another, the roots of the one
        before, which stay roots (a block with no known predecessor, or a
        function start that angr only guesses, is a root only there);
        analysed_before: the instructions that the check of private.py
        ran there or left out as cut off (private.Check.cut_off)."""
        self.cfg = cfg
        self.roots_before = roots_before
        self.analysed_before = frozenset(analysed_before)
        # Functions whose return may not go to the instruction after their
        # call (move_returns), from an earlier look if moved is given.
        self.moved_returns = set(moved)
        self.func_starts = set(cfg.kb.functions)
        # What data or code refers to: angr's references, and every code
        # address a relocation writes (angr misses some, such as those
        # into the middle of a function). Under TABLES, the code addresses
        # in the slots of tables whose entries do not leave the code
        # (private.py) are not a reference.
        obj = cfg.project.loader.main_object
        relocated = set()
        for _at, v in relocation_values(cfg.project):
            seg = obj.find_segment_containing(v)
            if seg is not None and seg.is_executable:
                relocated.add(v)
        self.referenced = (set(cfg.memory_data)
                           | set(cfg.kb.xrefs.xrefs_by_dst) | relocated)
        self.referenced -= set(quiet)
        # In a file loaded anywhere, a number the code makes from
        # immediates alone is not an address in it (numbers).
        self.referenced -= numbers(cfg, {
            t for t in self.referenced - relocated
            if (seg := obj.find_segment_containing(t)) is not None
            and seg.is_executable})
        self.conflicted = conflicting_blocks(cfg)
        g = cfg.model.graph
        self.after_conflict = {m.addr for n in g.nodes
                               if n.addr in self.conflicted
                               for m in g.successors(n)}
        # The indirect jumps, by the address of the instruction. angr's
        # edges are a hint: until resolve() has listed where a jump goes
        # (targets), or given up (unresolved), nothing is proven.
        self.sites = indirect_jumps(cfg)
        self.entries = function_entries(cfg, arch)
        self.sure = set(self.entries)
        self.targets = {}
        self.unresolved = {a for a, n in self.sites.items() if n is None}
        # Jumps listed with a target where no block starts: the CFG has
        # to be built again with these targets (see jumps.py).
        self.missing = {}
        self.settled = False
        self.fewer_roots = False  # see resolve
        self.memory = StaticMemory(cfg.project, assumed, data, bits)
        self.dead = set()
        self.live = set()
        self._set_roots()
        self.update_live()

    def _cases(self):
        """angr's function starts that are only cases of a table: every
        way in is a jump that lists them, and nothing says a function
        starts there (angr makes a function of the code after a return,
        which a case can be)."""
        g = self.cfg.model.graph
        ends = {n.addr: a for a, n in self.sites.items() if n is not None}
        out = set()
        for ts in self.targets.values():
            for t in ts:
                n = self.cfg.model.get_any_node(t)
                if (n is None or t not in self.func_starts
                        or t in self.sure):
                    continue
                preds = list(g.predecessors(n))
                if preds and all(
                        t in self.targets.get(ends.get(p.addr), ())
                        and ends[p.addr] not in self.unresolved
                        for p in preds):
                    out.add(t)
        return out

    def _set_roots(self):
        g = self.cfg.model.graph
        obj = self.cfg.project.loader.main_object
        # Where an unresolved jump may go, and angr's functions with one.
        self.anywhere = [around(obj, self.entries, a)
                         for a in sorted(self.unresolved)]
        self.unsafe = {self.sites[a].function_address
                       for a in self.unresolved if self.sites[a] is not None}
        # Where a call to a function that moves its return may return,
        # and angr's functions with such a call: the same.
        calls = self._moved_calls()
        self.returns = [around(obj, self.entries, a) for a in sorted(calls)]
        self.unsafe_returns = {n.function_address for n in calls.values()}
        self.anywhere += self.returns
        self.unsafe |= self.unsafe_returns
        # A block no known edge goes to may be entered from outside, as an
        # exception's landing pad is, and so may a start of a function
        # angr finds by scanning. A later pass reads the output of the one
        # before, whose ways in are those of the file: the roots of the
        # pass before stay roots, and such a block is not a new one (the
        # patches cut it off); a function symbol, an unwinding entry or a
        # call's target still is.
        before = self.roots_before
        starts = self.func_starts - self._cases()
        if before is None:
            self.no_preds = {n.addr for n in g.nodes if g.in_degree(n) == 0}
        else:
            self.no_preds = set()
            starts &= self.sure
        self.roots = {n.addr for n in g.nodes
                      if n.addr in starts
                      or n.addr in self.referenced
                      or n.addr in self.no_preds
                      or n.addr in self.after_conflict
                      or (before is not None and n.addr in before)
                      or self.unprovable(n)}

    def unprovable(self, node):
        """Whether an indirect jump whose targets are not known may go
        into node, at any of its instructions (see ENTRY)."""
        if node.function_address in self.unsafe:
            return True
        return (self.jumped_into(node.addr)
                or self.jumped_into(node.addr + max(node.size - 1, 0))
                or self.returned_into(node))

    def jumped_into(self, addr):
        """Whether an unresolved indirect jump may go to addr."""
        return any(lo <= addr < hi for lo, hi in self.anywhere)

    def returned_into(self, node):
        """Whether a call to a function that moves its return may return
        into node's bytes, perhaps inside one of its instructions: none
        of them is patched, not even by a fold."""
        hi = node.addr + max(node.size, 1)
        return any(lo < hi and node.addr < up for lo, up in self.returns)

    def _moved_calls(self):
        """{address of a call to a function in moved_returns: its block}."""
        out = {}
        for n, m, d in self.cfg.model.graph.edges(data=True):
            if (d.get("jumpkind") == "Ijk_Call" and n.block
                    and m.addr in self.moved_returns):
                out[n.block.capstone.insns[-1].address] = n
        return out

    def move_returns(self, starts):
        """Add the functions at starts to moved_returns: their return may
        not go to the instruction after their call (Propagator.
        moved_returns), as an obfuscator's call that hides the bytes after
        it from a disassembler does. A call to one is then like an
        indirect jump whose targets are not known (ENTRY): its function's
        code may be entered anywhere, and it may be entered inside an
        instruction angr decoded, so nothing there is patched. A function
        that jumps to the start of one (a tail call) returns where it
        does. Returns whether the graph changed."""
        from .liveness import plt_local_functions

        new = set(starts) - self.moved_returns
        if not new:
            return False
        self.moved_returns |= new
        g = self.cfg.model.graph
        obj = self.cfg.project.loader.main_object
        grew = True
        while grew:
            # A stub of the PLT for one of them goes to it, or to a
            # definition that interposes it: that one is not known.
            stubs = set(plt_local_functions(obj, self.cfg.kb.functions,
                                            self.moved_returns))
            grew = bool(stubs - self.moved_returns)
            self.moved_returns |= stubs
            for n, m, d in g.edges(data=True):
                f = n.function_address
                if (d.get("jumpkind") == "Ijk_Boring"
                        and m.addr in self.moved_returns
                        and m.addr == m.function_address and f != m.addr
                        and f not in self.moved_returns):
                    self.moved_returns.add(f)
                    grew = True
        self._set_roots()
        self.update_live()
        return True

    def root_reason(self, node):
        if (node.function_address in self.unsafe_returns
                or self.returned_into(node)):
            return ("a call to a function that changes its return address "
                    "may return anywhere in this code")
        if self.unprovable(node):
            return ("an indirect jump whose targets are not known may go "
                    "anywhere in this code")
        if node.addr in self.func_starts:
            return "function entry"
        if node.addr in self.referenced:
            return "address referenced"
        if node.addr in self.after_conflict:
            return ("entered from a block that overlaps another at a "
                    "different instruction boundary")
        return "no known predecessor"

    def function_name(self, node):
        """The name of the function node is in: angr's, unless angr made
        a function of its own of a case of a jump table; then that of
        the function entry before it."""
        if node is None:
            return None
        funcs = self.cfg.kb.functions
        f = funcs.get(node.function_address)
        if node.function_address not in self.sure:
            i = bisect.bisect_right(self.entries, node.addr)
            if i:
                f = funcs.get(self.entries[i - 1]) or f
        return f.name if f else None

    def update_live(self):
        g = self.cfg.model.graph
        live, work = set(), [n for n in g.nodes if n.addr in self.roots]
        while work:
            n = work.pop()
            if n.addr in live:
                continue
            live.add(n.addr)
            work.extend(m for m in g.successors(n)
                        if (n.addr, m.addr) not in self.dead)
        self.live = live

    def _blocks(self, targets):
        """The blocks that start at the targets inside the file; None if
        one of them is in its code but not at the start of a block."""
        out = []
        for t in targets:
            n = self.cfg.model.get_any_node(t)
            if n is not None:
                out.append(n)
            elif self.memory.executable(t):
                return None
        return out

    def resolve(self, targets, final=True, last=True):
        """Check where each indirect jump goes on the graph as it is now:
        targets(node) is the set of addresses, or None. The edges found
        are added. If final, a jump whose targets are not listed is given
        up: the code around it becomes unprovable. A jump with a target
        where no block starts is kept in missing; if last (the CFG will
        not be built again), it is given up too. Returns whether the
        graph changed; what was proven on it before assumed fewer ways
        into some block. fewer_roots is then whether only the roots
        changed, to fewer: what was proven before still holds, but the
        propagation may now know more."""
        g = self.cfg.model.graph
        changed = listed = False
        roots = set(self.roots)
        self.missing = {}
        for a, node in sorted(self.sites.items()):
            if a in self.unresolved or node.addr not in self.live:
                continue
            found = targets(node)
            blocks = None if found is None else self._blocks(found)
            if blocks is None:
                if found is not None:
                    self.missing[a] = found
                if final and (found is None or last):
                    self.unresolved.add(a)
                    changed = True
                continue
            ts = self.targets.get(a, frozenset()) | found
            if ts != self.targets.get(a):
                # Even with no new edge (a CFG built again has them): a
                # start that only listed jumps lead to is a case, not a
                # root (_cases).
                self.targets[a] = ts
                listed = True
            for m in blocks:
                if not g.has_edge(node, m):
                    g.add_edge(node, m, jumpkind="Ijk_Boring", ins_addr=a,
                               stmt_idx=-2)
                    changed = True
        if changed or listed:
            self._set_roots()
            self.update_live()
        # Targets listed with no new edge only take roots away (cases):
        # no way into a block is added, so what was proven still holds.
        if not changed and not self.roots <= roots:
            changed = True  # a root added: not expected, but then redo all
        self.fewer_roots = not changed and self.roots < roots
        return changed

    def listed(self):
        """{jump: the targets listed for it so far that are in the file's
        code}, for listed_resolvers."""
        out = {}
        for a in self.sites:
            ts = self.targets.get(a, frozenset()) | self.missing.get(
                a, frozenset())
            ts = {t for t in ts if self.memory.executable(t)}
            if ts:
                out[a] = ts
        return out


def conflicting_blocks(cfg):
    """Addresses of the blocks that end inside an instruction or overlap
    another block at a different instruction boundary: angr decoded one of
    them from the middle of an instruction (x86-64)."""
    owner, bad = {}, set()
    for n in cfg.model.nodes():
        if n.block is None or not n.size:
            continue
        insns = n.block.capstone.insns
        if sum(i.size for i in insns) != n.size:
            bad.add(n.addr)
            continue
        for i in insns:
            for b in range(i.address, i.address + i.size):
                start, node = owner.setdefault(b, (i.address, n.addr))
                if start != i.address:
                    bad |= {n.addr, node}
    return bad


def _branches(cfg, obj, arch, graph):
    out = []
    for node in sorted(cfg.model.nodes(), key=lambda n: n.addr):
        if node.block is None or node.size == 0 or node.is_simprocedure:
            continue
        if not obj.contains_addr(node.addr) or node.addr in graph.conflicted:
            continue
        last = node.block.capstone.insns[-1].insn
        if arch.is_cond(last) and arch.target(last) != arch.fall(last):
            out.append((node, last))
    return out


def _selects(cfg, obj, arch, graph):
    """(block, instruction, arch.Select) for every conditional select."""
    out = []
    for node in sorted(cfg.model.nodes(), key=lambda n: n.addr):
        if node.block is None or node.size == 0 or node.is_simprocedure:
            continue
        if not obj.contains_addr(node.addr) or node.addr in graph.conflicted:
            continue
        for i in node.block.capstone.insns:
            sel = arch.select(i.insn)
            if sel is not None:
                out.append((node, i.insn, sel))
    return out


def _fold_equivalent(proj, branches, patches, graph, record, prop, lv):
    """Fold every live branch whose two sides do the same thing:

    - both reach the same instruction through nops and unconditional
      branches only (same-destination: the branch becomes a nop);
    - one side reaches that instruction directly, the other after
      instructions that only write registers that are dead there
      (dead-computation: the branch skips them).

    Repeated, as one fold can make another branch foldable."""
    arch = lv.arch

    def canon(a):
        for _ in range(64):
            i = lv.insn(a)
            if i is None:
                return None
            if arch.is_nop(i):
                a += i.size
                continue
            t = arch.jump_target(i)
            if t is None:
                return a
            a = t
        return None

    total = 0
    while True:
        n = 0
        # In a file loaded anywhere, the propagation's constants may be
        # immediates, which are not addresses in it (liveness.py).
        known = lv.entries(graph) if lv.pic else None
        for node, last in branches:
            if (last.address in patches or node.addr not in graph.live
                    or graph.returned_into(node)):
                continue
            target, fall = arch.target(last), arch.fall(last)
            c = canon(target)
            if c is not None and c == canon(fall):
                record(node, last, "same-destination", arch.not_taken(last),
                       "same-destination")
                graph.dead.add((node.addr, target))
                n += 1
                continue
            for direct, other, skip in ((target, fall, True),
                                        (fall, target, False)):
                join = canon(direct)
                if join is None:
                    continue
                written = lv.dead_path(
                    other, join, prop.entry.get(other), prop.load_address,
                    known=None if known is None else known.get(other, {}))
                if not written or lv.live(join, written):
                    continue
                code = (arch.taken(last, target) if skip
                        else arch.not_taken(last))
                record(node, last, "equivalent", code, "dead-computation")
                graph.dead.add((node.addr, other))
                n += 1
                break
        total += n
        if not n:
            return total


# The CFG is built again while it lacks a block at a listed target of an
# indirect jump, as long as each build lists a target the one before was
# not given (each level of jumps that only lead to each other, the bytes
# after a jump where angr starts no block, needs one more), and at most
# this many times; after that, a jump that still goes elsewhere is given
# up.
BUILDS = 16
# Passes of deobfuscate_so, while each threads a jump. A pass that
# threads other jumps leaves the forks to the next (deflat.py,
# defer_forks): a dispatcher whose cases fork takes one more. A limit of
# time, not of soundness: O-LLVM's four passes at -O2 on x86-64 take five
# (experiments/native_bcf/README.md).
PASSES = 8


def _cfg(proj, arch, known):
    kw = {}
    if known:
        kw["indirect_jump_resolvers"] = listed_resolvers(proj, known)
    # A knowledge base of its own: CFGFast starts from what the project's
    # holds, so a build after another would depend on the builds before
    # it (on Hikari's encrypted jumps at -O2 the second build leaves an
    # instruction out of every block).
    import angr
    return proj.analyses.CFGFast.prep(kb=angr.KnowledgeBase(proj))(
        normalize=True, data_references=True, cross_references=True,
        force_complete_scan=arch.complete_scan,
        force_smart_scan=arch.complete_scan, **kw)


def _settle(proj, graph, paths, last, log, libc=None, given=frozenset()):
    """Check every indirect jump on the graph that has the edges of all
    of them, until none adds any (see jumps.py); nothing is proven before.
    Returns the propagations run, the last one on the settled graph; with
    graph.settled false if a jump goes where no block starts and the CFG
    is to be built again. given: the targets the CFG was built with."""
    from .propagate import Propagator

    def again():
        # Build the CFG again before propagating: a jump goes where no
        # block starts, at a target it was not given. One it was given
        # waits for no build (angr makes no block there: in a literal, in
        # the middle of an instruction), or the jumps that only the
        # propagation lists would never be listed before the last build.
        return not last and any(t not in given and graph.memory.executable(t)
                                for ts in graph.missing.values() for t in ts)

    props = []
    # A first look from paths alone: the edges found now save a round of
    # propagation. Nothing is given up yet.
    if graph.resolve(paths.targets, final=False):
        paths.cache.clear()
    while not again():
        prop = Propagator(proj, graph, libc)
        prop.solve()
        props.append(prop)
        paths.seed(prop)
        paths.forget_unproven()
        moved = graph.move_returns(prop.moved_returns)
        if moved:
            log(f"{len(graph.moved_returns)} functions change their return "
                "address; their callers' code is not proven")
        # The edges of the jumps listed now first: a jump whose base
        # register only the ways in through other jumps carry (a loop of
        # jumps) is listed once they are in the graph. Nothing is given up
        # while edges are still being added.
        if graph.resolve(paths.targets, final=False):
            paths.cache.clear()
            log("indirect jumps listed; propagating again")
            continue
        if graph.fewer_roots:
            # Cases that are no longer roots: the propagation knows more
            # at them. The targets listed so far still hold (a path from
            # fewer ways in has no more executions); a jump not listed is
            # looked at again.
            paths.forget_unproven()
            log("cases of listed jumps found; propagating again")
            continue
        if not graph.resolve(paths.targets, last=last) and not moved:
            graph.settled = not graph.missing
            break
        paths.cache.clear()
        log("indirect jumps checked; propagating again")
    return props


def _prepare(path, depth, log, moved=(), libc_pointers=False,
             private_tables=False, private_data=False, roots_before=None,
             analysed_before=frozenset()):
    """Load the ELF file at path and settle its graph (the CFG, built again
    until every indirect jump is checked, and the propagation on it):
    what deobfuscate_so and check_branch (query.py) both start from.
    moved: functions already known to move their return (Graph.
    move_returns). libc_pointers: make the assumption LIBC (libc.py).
    private_tables: make the assumption TABLES (private.py), for the
    tables that pass its check on the settled graph; the graph is settled
    again without those that do not. private_data: the same for DATA
    (private.py) and its objects of private data. roots_before,
    analysed_before: Graph's.
    Returns a namespace of the project, the architecture, the graph, the
    path prover, the last propagation, the standard functions under LIBC
    ({PLT stub: name}, empty without it), the branches and selects, and
    the instructions that the last check ran or left out as cut off
    (analysed, for the pass after this one)."""
    _import_angr()
    import angr

    from .arch import arch_of
    from .libc import plt_names
    from .paths import PathProver
    from .private import candidates, check, targets

    try:
        proj = angr.Project(path, auto_load_libs=False,
                            main_opts={"base_addr": 0})
    except Exception as e:  # noqa: BLE001  cle's errors have no common base
        raise NativeError(f"{path}: not a loadable ELF file ({e})") from None
    arch = arch_of(proj)
    if arch is None:
        raise NativeError(f"{path}: {proj.arch.name}; only ARM64 (AArch64) "
                          "and x86-64 ELF files are supported")
    obj = proj.loader.main_object
    psteps, perrors, pathsteps = 0, collections.Counter(), 0
    patherrors = collections.Counter()
    tables = (candidates(proj, private_tables, private_data)
              if private_tables or private_data else [])
    dropped = {}
    # Tables whose entries may leave the code, and targets of the others
    # that something else refers to: {table or target: why}. Their
    # targets are entered from anywhere (Graph.referenced).
    leaving, entered = {}, {}
    analysed = frozenset()
    total = 0
    while True:
        assumed = {a: off for t in tables for a, off in t.slots.items()}
        quiet_tables = [i for i, t in enumerate(tables)
                        if f"{t.lo:#x}" not in leaving]
        quiet = set(targets(proj, tables, quiet_tables).values())
        quiet = {t for t in quiet if f"{t:#x}" not in entered}
        known, builds, last = {}, 0, False
        while True:
            builds += 1
            log("building the CFG" if not known else
                f"building the CFG again with the targets of {len(known)} "
                "indirect jumps")
            cfg = _cfg(proj, arch, known)
            graph = Graph(cfg, arch, moved, assumed, quiet,
                          [(t.lo, t.hi) for t in tables if t.data],
                          roots_before,
                          {b: m for t in tables for b, m in t.bits},
                          analysed_before)
            paths = PathProver(proj, graph, depth)
            paths.memory = graph.memory
            libc = plt_names(cfg.kb.functions) if libc_pointers else {}
            props = _settle(proj, graph, paths, last or builds >= BUILDS,
                            log, libc, frozenset().union(*known.values()))
            psteps += sum(p.steps for p in props)
            for p in props:
                perrors += p.errors
            if graph.settled:
                break
            pathsteps += paths.steps
            patherrors += paths.errors
            listed = graph.listed()
            # No target the builds before were not given, and no function
            # found to move its return: the next one would be the same
            # graph, so it is the last. What was given before is given
            # again: where angr merges the block of a jump with its fall
            # through (one of the targets), the jump is named after the
            # block's last instruction, and the names would alternate.
            last = (all(ts <= known.get(a, frozenset())
                        for a, ts in listed.items())
                    and set(graph.moved_returns) <= set(moved))
            known = {a: known.get(a, frozenset()) | listed.get(a, frozenset())
                     for a in set(known) | set(listed)}
            moved = graph.moved_returns
        total += builds
        if not tables:
            break
        bad, out, refs, bits, analysed = check(proj, graph, arch, tables,
                                               quiet_tables)
        out = {f"{tables[i].lo:#x}": why for i, why in out.items()
               if i not in bad and i in quiet_tables}
        refs = {f"{t:#x}": why for t, why in refs.items() if t in quiet}
        # Objects of data that keep fewer bits than the graph took them to
        # (a store does not write the others again): settled again.
        fewer = {i: b for i, b in bits.items()
                 if i not in bad and b != tables[i].bits}
        if not bad and not out and not refs and not fewer:
            break
        for i, why in sorted(bad.items()):
            dropped[_object_name(tables[i])] = why
        leaving.update(out)
        entered.update(refs)
        tables = [t._replace(bits=fewer.get(i, t.bits))
                  for i, t in enumerate(tables) if i not in bad]
        moved = graph.moved_returns
        log(f"{len(bad)} tables or objects of data not kept constant, "
            f"{len(fewer)} objects of data keeping fewer bits, "
            f"{len(out)} tables whose "
            f"entries leave the code, {len(refs)} of their targets "
            "referred to otherwise; settling the graph again")
    return types.SimpleNamespace(
        tables=[f"{t.lo:#x}" for t in tables if not t.data],
        dropped_tables={k: v for k, v in dropped.items() if "-" not in k},
        data=[_object_name(t) for t in tables if t.data],
        data_bits={_object_name(t): {f"{b:#x}": m for b, m in t.bits}
                   for t in tables if t.data and t.bits},
        dropped_data={k: v for k, v in dropped.items() if "-" in k},
        leaving_tables={k: v for k, v in leaving.items()
                        if k in {f"{t.lo:#x}" for t in tables}},
        entered_targets=entered, analysed=analysed,
        proj=proj, arch=arch, obj=obj, cfg=cfg, graph=graph, paths=paths,
        prop=props[-1], libc=libc, builds=total, psteps=psteps,
        perrors=perrors,
        pathsteps=pathsteps, patherrors=patherrors,
        branches=_branches(cfg, obj, arch, graph),
        selects=_selects(cfg, obj, arch, graph))


def _object_name(t):
    """How the report names a table (its first byte) or an object of
    private data (its first and last byte)."""
    return f"{t.lo:#x}-{t.hi - 1:#x}" if t.data else f"{t.lo:#x}"


class _Moved(Exception):
    """A round found functions that move their return (Graph.
    move_returns) after branches were proven without knowing it."""

    def __init__(self, moved):
        super().__init__()
        self.moved = moved


def _analyse(path, depth, log, thread=True, libc_pointers=False,
             private_tables=False, private_data=False, defer_forks=False,
             roots_before=None, analysed_before=frozenset()):
    """_prepare, then the rounds that prove branches and selects constant:
    what deobfuscate_so patches. Returns the namespace of _prepare with
    patches (instruction address -> patch), rnd (the rounds run), and the
    last propagation, step and error counts; and, if thread, the jumps
    threaded on the patched code (threads, deflat.py). Starts again if a
    round finds a function that moves its return, which the proofs before
    assumed it did not."""
    moved = set()
    while True:
        try:
            return _analyse_once(path, depth, log, moved, thread,
                                 libc_pointers, private_tables,
                                 private_data, defer_forks, roots_before,
                                 analysed_before)
        except _Moved as e:
            moved = e.moved
            log(f"{len(moved)} functions change their return address; "
                "starting again")


def _analyse_once(path, depth, log, moved, thread=True, libc_pointers=False,
                  private_tables=False, private_data=False,
                  defer_forks=False, roots_before=None,
                  analysed_before=frozenset()):
    from .common import TAKEN
    from .libc import plt_prototypes
    from .liveness import Liveness, plt_local_functions
    from .propagate import Propagator

    front = _prepare(path, depth, log, moved, libc_pointers, private_tables,
                     private_data, roots_before, analysed_before)
    proj, arch, obj, cfg = front.proj, front.arch, front.obj, front.cfg
    graph, paths, prop = front.graph, front.paths, front.prop
    builds, psteps, perrors = front.builds, front.psteps, front.perrors
    pathsteps, patherrors = front.pathsteps, front.patherrors
    branches, selects = front.branches, front.selects
    patches = {}  # address of the instruction -> patch
    rnd = 0

    local = {a for a, f in cfg.kb.functions.items()
             if not f.is_plt and not f.is_simprocedure
             and obj.contains_addr(a)}
    # A jump to one of these is a tail call: the function entries, and
    # the PLT's stubs.
    tails = graph.sure | {a for a, f in cfg.kb.functions.items()
                                  if f.is_plt or f.is_simprocedure}
    lv = Liveness(proj, {}, tails, local,
                  plt_local_functions(obj, cfg.kb.functions, local),
                  plt_prototypes(cfg.kb.functions))

    def record(node, insn, kind, verdict, code, by):
        assert len(code) == insn.size
        # Liveness reads the patched code, one instruction at a time.
        for i in proj.arch.capstone.disasm(code, insn.address):
            lv.code[i.address] = bytes(i.bytes)
        patches[insn.address] = {
            "function": graph.function_name(node),
            "addr": f"{insn.address:#x}", "insn_addr": insn.address,
            "insn": f"{insn.mnemonic} {insn.op_str}".strip(),
            "kind": kind, "verdict": verdict, "bytes": code, "by": by,
            "round": rnd}

    while True:
        rnd += 1
        if rnd > 1:
            prop = Propagator(proj, graph, front.libc)
            prop.solve()
            if prop.moved_returns - graph.moved_returns:
                raise _Moved(graph.moved_returns | prop.moved_returns)
            paths.seed(prop)
            psteps += prop.steps
            perrors += prop.errors
        new = 0
        for node, last in branches:
            if (last.address in patches or node.addr not in graph.live
                    or graph.unprovable(node)):
                continue
            target, fall = arch.target(last), arch.fall(last)
            res, by = prop.sides(node, target), "propagation"
            if res is None or len(res) != 1:
                res, by = paths.sides([node], target, fall), "paths"
            if len(res) != 1:
                continue
            verdict = next(iter(res))
            if verdict == TAKEN:
                code, dead = arch.taken(last, target), fall
            else:
                code, dead = arch.not_taken(last), target
            record(node, last, "branch", verdict, code, by)
            graph.dead.add((node.addr, dead))
            new += 1
        moves = 0
        for node, insn, sel in selects:
            if (sel.address in patches or node.addr not in graph.live
                    or graph.unprovable(node)):
                continue
            res, by = prop.select_sides(node, sel), "propagation"
            if res is None or len(res) != 1:
                res, by = paths.select_sides(node, sel), "paths"
            if len(res) != 1:
                continue
            always = next(iter(res)) == TAKEN
            record(node, insn, "select", "always" if always else "never",
                   sel.always if always else sel.never, by)
            moves += 1
        same = _fold_equivalent(proj, branches, patches, graph,
                                lambda *a: record(a[0], a[1], "branch", *a[2:]),
                                prop, lv)
        log(f"round {rnd}: {new} proven constant, {same} with equivalent "
            f"sides, {moves} constant selects")
        if not new:
            break
        graph.update_live()
        paths.forget_unproven()
    front.threads, front.threader = {}, None
    if thread:
        from .deflat import thread_jumps
        front.threads, front.threader = thread_jumps(
            proj, arch, graph, prop, lv, patches, tails, graph.function_name,
            defer_forks)
        log(f"{len(front.threads)} jumps threaded past the code they "
            "skip")
    front.patches, front.rnd, front.prop = patches, rnd, prop
    front.psteps, front.perrors = psteps, perrors
    return front


def deobfuscate_so(path, output, depth=3, log=None, thread=True,
                   libc_pointers=False, passes=PASSES, private_tables=False,
                   private_data=False):
    """Patch the constant branches and selects of the ARM64 or x86-64 ELF
    file at path into output, and, if thread, retarget the jumps whose
    target only leads to one place (deflat.py). libc_pointers: also make
    the assumption LIBC (libc.py), which the report then lists;
    private_tables: the assumption TABLES (private.py), for the tables
    that pass its check (the report lists both); private_data: DATA, for
    the objects of private data that pass the same check. Returns the
    report (a dict).

    A pass that threads a jump is followed by another on its output, up
    to passes in all: a dispatcher that only the function's entry still
    falls into is then entered with one state, and its branches are
    proven like any other. Each pass keeps the behaviour of the file it
    reads, so the last keeps that of the first. The ways into that file
    are those of the first: in a pass after another, the roots of the
    pass before stay roots, and a block with no known predecessor, or a
    function start that angr only guesses, is a root only where the pass
    before had one (the others are cut off by its patches;
    Graph.roots_before)."""
    log = log or (lambda *_: None)
    t0 = time.time()
    report = _one_pass(path, output, depth, log, thread, libc_pointers,
                       private_tables, private_data, passes > 1)
    roots = report.pop("_roots")
    analysed = report.pop("_analysed")
    for p in [*report["patched"], *report["threaded"]]:
        p["pass"] = 1
    n = 1
    while thread and report["threaded"] and n < passes:
        n += 1
        log(f"pass {n}: the output again")
        tmp = output + ".pass"
        nxt = _one_pass(output, tmp, depth, log, thread, libc_pointers,
                        private_tables, private_data, n < passes, roots,
                        analysed)
        roots = nxt.pop("_roots")
        analysed = nxt.pop("_analysed")
        if not nxt["patched"] and not nxt["threaded"]:
            os.remove(tmp)
            n -= 1
            break
        os.replace(tmp, output)
        # A patch or a jump of this pass inside the bytes an earlier pass
        # threaded (a branch put in place of a select, proven constant now)
        # goes into that record: patched lists the input's instructions.
        spans = [(int(t["addr"], 16), t) for t in report["threaded"]]
        later = set()
        for key in ("patched", "threaded"):
            records = {p["addr"]: p for p in report[key]}
            for p in nxt[key]:
                p["pass"] = n
                a = int(p["addr"], 16)
                t = next((t for b, t in spans
                          if b <= a < b + len(t["bytes"]) // 2
                          and (a, key) != (b, "threaded")), None)
                if t is None:
                    records[p["addr"]] = p
                    if key == "patched":
                        later.add(p["addr"])
                    continue
                code = bytearray.fromhex(t["bytes"])
                new = bytes.fromhex(p["bytes"])
                off = a - int(t["addr"], 16)
                code[off:off + len(new)] = new
                t["bytes"] = code.hex()
                if "word" in t:
                    t["word"] = f"{int.from_bytes(code, 'little'):#010x}"
                t.setdefault("then", []).append(
                    {k: p[k] for k in ("pass", "addr", "insn", "kind",
                                       "verdict", "to", "by") if k in p})
            report[key] = sorted(records.values(),
                                 key=lambda p: int(p["addr"], 16))
        # What was kept: the branches and selects of the input, but those
        # patched since, with the reason of the last pass that saw them
        # (one threaded since is not seen again, and a select that was
        # stays kept: its branch went into the thread's record).
        for key in ("kept", "kept_selects"):
            now = {k["addr"]: k for k in nxt[key]}
            report[key] = [now.get(k["addr"], k) for k in report[key]
                           if k["addr"] not in later]
        report["kept_reasons"] = dict(collections.Counter(
            k["reason"] for k in report["kept"]))
        for key in ("steps", "errors"):
            for k, v in nxt[key].items():
                report[key][k] = (report[key][k] + v if key == "steps"
                                  else dict(collections.Counter(
                                      report[key][k]) + collections.Counter(v)))
        report["rounds"] += nxt["rounds"]
        report["cfg_builds"] += nxt["cfg_builds"]
        if not nxt["threaded"]:
            break
    report["output"] = os.path.abspath(output)
    report["patched_by"] = dict(collections.Counter(
        p["by"] for p in report["patched"]))
    report["patched_kinds"] = dict(collections.Counter(
        p["kind"] for p in report["patched"]))
    report["passes"] = n
    report["seconds"] = round(time.time() - t0, 1)
    return report


def _one_pass(path, output, depth, log, thread, libc_pointers,
              private_tables=False, private_data=False, defer_forks=False,
              roots_before=None, analysed_before=frozenset()):
    """One pass of deobfuscate_so (defer_forks: another follows if this
    one threads a jump; deflat.Threader.run; roots_before,
    analysed_before: those of the pass before, Graph's). The report's
    "_roots" and "_analysed" are this pass's."""
    from .common import BOTH
    from .private import DATA, TABLES

    t0 = time.time()
    front = _analyse(path, depth, log, thread, libc_pointers,
                     private_tables, private_data, defer_forks,
                     roots_before, analysed_before)
    proj, arch, obj, cfg = front.proj, front.arch, front.obj, front.cfg
    graph, paths = front.graph, front.paths
    builds, psteps, perrors = front.builds, front.psteps, front.perrors
    pathsteps, patherrors = front.pathsteps, front.patherrors
    branches, selects = front.branches, front.selects
    patches, rnd = front.patches, front.rnd

    kept = []
    for node, last in branches:
        if last.address in patches:
            continue
        if node.addr not in graph.live:
            reason = "unreachable once the proven branches are patched"
        elif node.addr in graph.roots:
            reason = (f"{graph.root_reason(node)}; both sides feasible from "
                      "an unknown state")
        else:
            reason = f"both sides feasible (paths up to {depth} blocks back)"
            if paths.sides([node], arch.target(last),
                           arch.fall(last)) != BOTH:
                reason = "no side feasible"
        kept.append({"function": graph.function_name(node),
                     "addr": f"{last.address:#x}",
                     "insn": f"{last.mnemonic} {last.op_str}".strip(),
                     "reason": reason})

    kept_selects = []
    for node, insn, sel in selects:
        if sel.address in patches:
            continue
        if node.addr not in graph.live:
            reason = "unreachable once the proven branches are patched"
        elif graph.unprovable(node):
            reason = "in code that a jump with unknown targets may reach"
        elif node.addr in graph.roots:
            reason = (f"{graph.root_reason(node)}; both sides feasible from "
                      "an unknown state")
        else:
            reason = f"both sides feasible (paths up to {depth} blocks back)"
            if paths.select_sides(node, sel) != BOTH:
                reason = "no side feasible"
        kept_selects.append({"function": graph.function_name(node),
                             "addr": f"{insn.address:#x}",
                             "insn": f"{insn.mnemonic} {insn.op_str}".strip(),
                             "reason": reason})

    with open(path, "rb") as f:
        data = bytearray(f.read())
    # A branch patched into a jump may have been threaded since: its
    # bytes are those of the thread.
    for p in [*patches.values(), *front.threads.values()]:
        off = obj.addr_to_offset(p["insn_addr"])
        data[off:off + len(p["bytes"])] = p["bytes"]
    tmp = output + ".tmp"
    with open(tmp, "wb") as f:
        f.write(data)
    os.chmod(tmp, os.stat(path).st_mode & 0o777)
    os.replace(tmp, output)

    patched = sorted(patches.values(), key=lambda p: p["insn_addr"])
    for p in patched:
        if arch.angr_name == "AARCH64":  # the instruction word, as before
            p["word"] = f"{int.from_bytes(p['bytes'], 'little'):#010x}"
        p["bytes"] = p["bytes"].hex()
        del p["insn_addr"]
    threaded = sorted(front.threads.values(), key=lambda p: p["insn_addr"])
    for p in threaded:
        if arch.angr_name == "AARCH64" and len(p["bytes"]) == 4:
            p["word"] = f"{int.from_bytes(p['bytes'], 'little'):#010x}"
        p["bytes"] = p["bytes"].hex()
        del p["insn_addr"]
    jumps = []
    for a, node in sorted(graph.sites.items()):
        entry = {"function": graph.function_name(node), "addr": f"{a:#x}"}
        if a in graph.unresolved:
            entry["targets"] = None
        elif a in graph.targets:
            entry["targets"] = [f"{x:#x}" for x in sorted(graph.targets[a])]
        else:
            continue  # never reached
        jumps.append(entry)
    report = {
        "input": os.path.abspath(path),
        "output": os.path.abspath(output),
        "arch": arch.name,
        "conditional_branches": len(branches),
        "conditional_selects": len(selects),
        "patched": patched,
        "patched_by": dict(collections.Counter(p["by"] for p in patched)),
        "patched_kinds": dict(collections.Counter(p["kind"]
                                                  for p in patched)),
        "kept": kept,
        "kept_reasons": dict(collections.Counter(k["reason"] for k in kept)),
        # The conditional selects (cmov, csel) that were not patched.
        "kept_selects": kept_selects,
        # Direct jumps retargeted past code that only leads to one place
        # (deflat.py): from is the old target, to the new one. A branch
        # in patched that is threaded too has these bytes in the output.
        # A select of the next state, and the code after it to the end of
        # its block, replaced by a branch to `to` on its condition and a
        # jump to `else`.
        "threaded": threaded,
        # The indirect jumps outside the PLT: where they go inside the
        # file, or null (nothing is proven in the code around them).
        "indirect_jumps": jumps,
        # Functions that change their return address: the code of their
        # callers is neither proven nor patched (Graph.move_returns).
        # Each is a start of angr's function (code that falls into one
        # counts too), so it is named by angr, not by the entry before.
        "moved_returns": [
            {"function": getattr(cfg.kb.functions.get(a), "name", None),
             "addr": f"{a:#x}"} for a in sorted(graph.moved_returns)],
        "rounds": rnd,
        "depth": depth,
        "cfg_builds": builds,
        "steps": {"paths": pathsteps + paths.steps, "propagation": psteps,
                  "threading": getattr(front.threader, "steps", 0)},
        # Blocks or paths angr raised an error on; each counts as unknown.
        "errors": {"paths": dict(patherrors + paths.errors),
                   "propagation": dict(perrors),
                   "threading": dict(getattr(front.threader, "errors", {}))},
        "seconds": round(time.time() - t0, 1),
        "_roots": frozenset(graph.roots),
        "_analysed": front.analysed,
        "assumptions": (assumptions(type(arch))
                        + ([LIBC] if libc_pointers else [])
                        + ([TABLES] if private_tables else [])
                        + ([DATA] if private_data else [])),
    }
    if private_tables:
        # Tables of addresses (private.py), by their first byte: those
        # taken to keep what the dynamic linker wrote, and those not, why.
        # Of the kept ones, those whose entries may leave the code, and
        # targets that something else refers to: entered from anywhere.
        report["private_tables"] = {"kept": front.tables,
                                    "dropped": front.dropped_tables,
                                    "entries_leave": front.leaving_tables,
                                    "targets_referred": front.entered_targets}
    if private_data:
        # Objects of private data (private.py), as first-last byte: those
        # taken to keep the file's bytes, and those not, why; of the kept
        # ones that the code stores into, the bytes that keep only some
        # bits of the file's ({byte: mask of the bits kept}).
        report["private_data"] = {"kept": front.data,
                                  "dropped": front.dropped_data,
                                  "bits": front.data_bits}
    return report
