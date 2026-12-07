"""Removal of bogus control flow from ARM64 and x86-64 ELF files.

deobfuscate_so() patches every conditional branch it proves constant: it
becomes a jump to its target (always taken) or nops (never taken), of the
same length (`b.cond`, `cbz`/`cbnz`, `tbz`/`tbnz` on ARM64: `b` or `nop`;
`jcc` on x86-64: `jmp` or a multi-byte nop). So does a branch whose two
sides do the same: they
reach the same instruction, one of them perhaps after instructions that
only write registers nothing reads afterwards (see liveness.py). The code
that computes the predicates stays in place, its result unused. Nothing is
executed: the proofs are symbolic, see common.py, paths.py and
propagate.py.

The proofs rest on these assumptions, also listed in every report (the
calling convention, the PLT rule and the lifter for the file's instruction
set, see arch.py):
"""

import collections
import logging
import os
import time

ENTRY = (
    "Code is entered only at the starts of the functions angr finds, at "
    "addresses that data or code refer to, at blocks with no known "
    "predecessor (such as exception landing pads), and by indirect jumps "
    "that angr resolves (from a table whose size it did not guess). An "
    "indirect jump that angr does not resolve stays in its function, whose "
    "code lies between the function entry before the jump and the next "
    "one (entries: function symbols and the targets of direct calls); it "
    "may go to any instruction there, so no branch of that code (or of "
    "angr's function with the jump) is proven constant.")
LOADS = ("Loads from the GOT, and from the data objects its slots point to "
         "(within the size of their symbol), do not fault.")
STACK = (
    "A function's frame (the memory below the stack pointer at its start) "
    "changes only by the function's own stores, and during its calls, "
    "until an address in it is stored outside the frame or passed to a "
    "call; memory below the current stack pointer may change at any time. "
    "This holds when a function starts with nothing below its stack "
    "pointer in use and uses no value left in memory it has not written "
    "as a pointer, and when its callees use the callee-saved registers "
    "only to restore them and keep no address in its frame that it did "
    "not pass to them (such as that of a stack argument) after they "
    "return.")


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
    """The CFG with what is known so far: blocks that may run (live) and
    edges never taken (dead: the other side of proven branches)."""

    def __init__(self, cfg, arch):
        self.cfg = cfg
        funcs = cfg.kb.functions
        self.func_starts = set(funcs)
        self.unsafe = {a for a, f in funcs.items() if f.has_unresolved_jumps}
        self.anywhere = unresolved_ranges(cfg, arch)
        self.referenced = set(cfg.memory_data) | set(cfg.kb.xrefs.xrefs_by_dst)
        g = cfg.model.graph
        self.no_preds = {n.addr for n in g.nodes if g.in_degree(n) == 0}
        self.conflicted = conflicting_blocks(cfg)
        self.after_conflict = {m.addr for n in g.nodes
                               if n.addr in self.conflicted
                               for m in g.successors(n)}
        self.roots = {n.addr for n in g.nodes
                      if n.addr in self.func_starts
                      or n.addr in self.referenced
                      or n.addr in self.no_preds
                      or n.addr in self.after_conflict
                      or self.unprovable(n)}
        self.dead = set()
        self.live = set()
        self.update_live()

    def unprovable(self, node):
        """Whether an indirect jump that angr did not resolve may go into
        node, at any of its instructions (see ENTRY)."""
        if node.function_address in self.unsafe:
            return True
        return (self.jumped_into(node.addr)
                or self.jumped_into(node.addr + max(node.size - 1, 0)))

    def jumped_into(self, addr):
        """Whether an unresolved indirect jump may go to addr."""
        return any(lo <= addr < hi for lo, hi in self.anywhere)

    def root_reason(self, node):
        if self.unprovable(node):
            return ("an indirect jump that angr did not resolve may go "
                    "anywhere in this code")
        if node.addr in self.func_starts:
            return "function entry"
        if node.addr in self.referenced:
            return "address referenced"
        if node.addr in self.after_conflict:
            return ("entered from a block that overlaps another at a "
                    "different instruction boundary")
        return "no known predecessor"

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


def unresolved_ranges(cfg, arch):
    """[lo, hi) ranges where an indirect jump that angr did not resolve
    (or resolved from a table whose size it guessed) may go: from the
    function entry at or before the jump to the next one. Entries are the
    main object's function symbols and the targets of direct calls, not
    the functions angr makes from other code it finds (it makes one at a
    jump table's base, and the cases after it belong to that one)."""
    import bisect
    obj = cfg.project.loader.main_object
    sites = set()
    for ij in cfg.indirect_jumps.values():
        if ij.jumpkind != "Ijk_Boring":
            continue
        if (not ij.resolved_targets
                or any(t.entries_guessed for t in ij.jumptables)):
            sites.add(ij.ins_addr)
    if not sites:
        return []
    entries = {sym.rebased_addr for sym in obj.symbols
               if sym.is_function and sym.rebased_addr}
    for n, m, d in cfg.model.graph.edges(data=True):
        if d.get("jumpkind") != "Ijk_Call" or not n.block:
            continue
        insns = n.block.capstone.insns
        if insns and arch.call_target(insns[-1].insn) == m.addr:
            entries.add(m.addr)
    entries = sorted(entries)
    ranges = []
    for a in sorted(sites):
        part = (obj.find_section_containing(a)
                or obj.find_segment_containing(a))
        lo = part.vaddr if part is not None else 0
        hi = part.vaddr + part.memsize if part is not None else 2 ** 64
        i = bisect.bisect_right(entries, a)
        if i:
            lo = max(lo, entries[i - 1])
        if i < len(entries):
            hi = min(hi, entries[i])
        ranges.append((lo, hi))
    return ranges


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
        for node, last in branches:
            if node.addr in patches or node.addr not in graph.live:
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
                written = lv.dead_path(other, join, prop.entry.get(other),
                                       prop.load_address)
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


def deobfuscate_so(path, output, depth=3, log=None):
    """Patch the constant branches of the ARM64 or x86-64 ELF file at path
    into output. Returns the report (a dict)."""
    _import_angr()
    import angr

    from .arch import arch_of
    from .common import BOTH, TAKEN
    from .libc import plt_prototypes
    from .liveness import Liveness, plt_local_functions
    from .paths import PathProver
    from .propagate import Propagator

    log = log or (lambda *_: None)
    t0 = time.time()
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
    log("building the CFG")
    cfg = proj.analyses.CFGFast(normalize=True, data_references=True,
                                cross_references=True,
                                force_complete_scan=arch.complete_scan,
                                force_smart_scan=arch.complete_scan)
    graph = Graph(cfg, arch)
    paths = PathProver(proj, graph, depth)
    branches = _branches(cfg, obj, arch, graph)
    patches = {}
    rnd = 0

    local = {a for a, f in cfg.kb.functions.items()
             if not f.is_plt and not f.is_simprocedure
             and obj.contains_addr(a)}
    lv = Liveness(proj, {}, graph.func_starts, local,
                  plt_local_functions(obj, cfg.kb.functions, local),
                  plt_prototypes(cfg.kb.functions))

    def record(node, last, verdict, code, by):
        assert len(code) == last.size
        f = cfg.kb.functions.get(node.function_address)
        lv.code[last.address] = code
        patches[node.addr] = {
            "function": f.name if f else None,
            "addr": f"{last.address:#x}", "insn_addr": last.address,
            "insn": f"{last.mnemonic} {last.op_str}".strip(),
            "verdict": verdict, "bytes": code, "by": by, "round": rnd}

    psteps, perrors = 0, collections.Counter()
    while True:
        rnd += 1
        prop = Propagator(proj, graph)
        prop.solve()
        paths.entry = prop.entry
        psteps += prop.steps
        perrors += prop.errors
        new = 0
        for node, last in branches:
            if (node.addr in patches or node.addr not in graph.live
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
            record(node, last, verdict, code, by)
            graph.dead.add((node.addr, dead))
            new += 1
        same = _fold_equivalent(proj, branches, patches, graph, record,
                                prop, lv)
        log(f"round {rnd}: {new} proven constant, {same} with equivalent "
            "sides")
        if not new:
            break
        graph.update_live()
        paths.forget_unproven()

    kept = []
    for node, last in branches:
        if node.addr in patches:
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
        f = cfg.kb.functions.get(node.function_address)
        kept.append({"function": f.name if f else None,
                     "addr": f"{last.address:#x}",
                     "insn": f"{last.mnemonic} {last.op_str}".strip(),
                     "reason": reason})

    with open(path, "rb") as f:
        data = bytearray(f.read())
    for p in patches.values():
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
    return {
        "input": os.path.abspath(path),
        "output": os.path.abspath(output),
        "arch": arch.name,
        "conditional_branches": len(branches),
        "patched": patched,
        "patched_by": dict(collections.Counter(p["by"] for p in patched)),
        "kept": kept,
        "kept_reasons": dict(collections.Counter(k["reason"] for k in kept)),
        "rounds": rnd,
        "depth": depth,
        "steps": {"paths": paths.steps, "propagation": psteps},
        # Blocks or paths angr raised an error on; each counts as unknown.
        "errors": {"paths": dict(paths.errors), "propagation": dict(perrors)},
        "seconds": round(time.time() - t0, 1),
        "assumptions": assumptions(type(arch)),
    }
