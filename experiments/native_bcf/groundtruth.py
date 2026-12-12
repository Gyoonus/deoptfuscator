#!/usr/bin/env python3
"""Ground truth for the bogus control flow in an O-LLVM build (ARM64 or
x86-64).

O-LLVM's pass reads two global ints, x.N and y.N, in every predicate it
inserts, and the program itself never reads them. So a conditional branch
whose condition depends on a value loaded from one of those globals was
made by the pass (or derived from one by the compiler), and no other
branch was. This script finds those branches with a static taint analysis
of the binary, independently of the provers in src/deopt/native:

- each register holds a taint level (0 clean, 1 unknown: downstream of a
  block angr cannot run, 2 depends on x/y; merging takes the highest) and,
  when every way in agrees, the address of one of the globals (so that a
  GOT load hoisted out of a loop is still followed) or an offset from the
  stack pointer at the function's start; with --constants, any constant
  (so that an ARM64 adrp of a global's page hoisted out of the block
  that loads from it is still followed, as LLVM does at -O2 when one
  function loads several globals of a page);
- so does each stack slot (memory at such an offset): a store there sets
  its level, a load from it gives the highest level of the slots it reads
  (a slot not stored on some way in counts as clean there); stores
  through other pointers are not followed;
- a load from a GOT slot of a global gives its address, a load from the
  global gives a tainted value, any other load a value as tainted as its
  address (untainted, unless the address is unknown);
- calls keep the callee-saved registers, as the provers assume, and the
  stack slots;
- only data flow counts, not control dependence.

Blocks are those reachable from the function symbols, as in
tests/elfmetrics.py. Run it on the obfuscated library and on the output of
deobfuscate-so (same addresses), then compare with the report.

Conditional selects (what src/deopt/native/arch.py decodes as one: the
`csel` family on ARM64, `cmovcc` between registers on x86-64) get the
level of the flags where they stand. That is the level of all the flags
(VEX keeps them as one operation and its operands), so a select that
reads one flag is labelled by the others too. A tainted select is not
always constant: `cset w8, lt` of `y < 10` is half of a predicate.

Usage: groundtruth.py LIB.so [--json OUT] [--globals REGEX] [--constants]
"""

import argparse
import collections
import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "src"))

import angr
from angr import BP_AFTER, BP_BEFORE, claripy
from angr import options as o
from cle.backends.symbol import SymbolType

from deopt.native.arch import arch_of
from deopt.native.common import SCRATCH, registers

GLOBAL = re.compile(r"^[xy](\.\d+)?$")  # the pass's names
CLEAN, UNKNOWN, TAINTED = 0, 1, 2
FRAME = "frame_sp"  # the stack pointer at the function's start
FLAGS = ("cc_op", "cc_dep1", "cc_dep2", "cc_ndep")


def obfuscator_globals(obj, pattern=GLOBAL):
    """{address: name} of the pass's x.N/y.N, and {GOT slot: address}."""
    glob = {s.rebased_addr: s.name for s in obj.symbols
            if pattern.match(s.name) and s.type == SymbolType.TYPE_OBJECT}
    slots = {}
    for r in obj.relocs:
        if r.symbol is not None and r.symbol.rebased_addr in glob:
            slots[r.rebased_addr] = r.symbol.rebased_addr
    return glob, slots


def function_starts(obj):
    return {s.rebased_addr for s in obj.symbols
            if s.is_function and s.rebased_addr and s.size
            and obj.contains_addr(s.rebased_addr)}


class Taint:
    def __init__(self, path, pattern=GLOBAL, constants=False):
        self.constants = constants
        self.proj = angr.Project(path, auto_load_libs=False,
                                 main_opts={"base_addr": 0})
        self.obj = self.proj.loader.main_object
        self.arch = arch_of(self.proj)
        self.glob, self.got = obfuscator_globals(self.obj, pattern)
        self.regs = [r.name for r in registers(self.proj.arch)]
        self.cfg = self.proj.analyses.CFGFast(
            normalize=True, force_complete_scan=self.arch.complete_scan,
            force_smart_scan=self.arch.complete_scan)
        self.graph = self.cfg.model.graph
        self.starts = function_starts(self.obj)
        # addr -> {reg: (taint, address of a global, ("frame", offset) or
        # None)}, and addr -> {(offset, size): taint} for the stack slots.
        self.entry = {}
        self.slots = {}
        self.errors = collections.Counter()
        self._nodes = None

    def reachable(self):
        seen, work = set(), [n for n in self.graph.nodes
                             if n.addr in self.starts]
        while work:
            n = work.pop()
            if n in seen:
                continue
            seen.add(n)
            work.extend(self.graph.successors(n))
        return seen

    def _state(self, node):
        ent = self.entry[node.addr]
        st = self.proj.factory.blank_state(
            addr=node.addr,
            add_options={o.SYMBOL_FILL_UNCONSTRAINED_REGISTERS,
                         o.SYMBOL_FILL_UNCONSTRAINED_MEMORY})
        frame = claripy.BVS(FRAME, 64, explicit_name=True)
        for r in self.regs:
            _, addr = ent[r]
            if r == "cc_op":
                v = claripy.BVV(0, 64)  # COPY: the flags are cc_dep1
            elif isinstance(addr, int):
                v = claripy.BVV(addr, self._size(r))
            elif addr is not None:
                v = frame + addr[1]
            else:
                v = claripy.BVS(f"in_{r}", self._size(r), explicit_name=True)
            st.registers.store(r, v)
        st.globals["slots"] = dict(self.slots[node.addr])
        loaded = {}

        def before(s):
            a = s.inspect.attrs.mem_read_address
            loaded["addr"] = (a.concrete_value if not a.symbolic else None)
            loaded["frame"] = self._frame_offset(a)
            loaded["level"] = self._tainted(a, ent)
            s.inspect.attrs.mem_read_address = claripy.BVV(SCRATCH, 64)

        def after(s):
            n = s.inspect.attrs.mem_read_length
            n = n if isinstance(n, int) else s.solver.eval_one(n)
            a = loaded["addr"]
            if a in self.got and n == 8:
                v = claripy.BVV(self.got[a], 64)
            elif a in self.glob:
                v = claripy.BVS(f"G_{self.glob[a]}", n * 8,
                                explicit_name=True)
            elif loaded["frame"] is not None:
                off = loaded["frame"]
                level = max((t for (o_, size), t in s.globals["slots"].items()
                             if o_ < off + n and off < o_ + size),
                            default=CLEAN)
                v = claripy.BVS(f"L{level}_ld", n * 8)
            else:
                # Through an unknown (or tainted) pointer: as unknown.
                v = claripy.BVS(f"L{loaded['level']}_ld", n * 8)
            s.inspect.attrs.mem_read_expr = v

        def before_write(s):
            off = self._frame_offset(s.inspect.attrs.mem_write_address)
            if off is not None:
                data = s.inspect.attrs.mem_write_expr
                n = data.size() // 8
                slots = {k: t for k, t in s.globals["slots"].items()
                         if not (k[0] < off + n and off < k[0] + k[1])}
                slots[(off, n)] = self._tainted(data, ent)
                s.globals["slots"] = slots
            s.inspect.attrs.mem_write_address = claripy.BVV(SCRATCH, 64)

        st.inspect.b("mem_read", when=BP_BEFORE, action=before)
        st.inspect.b("mem_read", when=BP_AFTER, action=after)
        st.inspect.b("mem_write", when=BP_BEFORE, action=before_write)
        return st

    def _size(self, r):
        return self.proj.arch.registers[r][1] * 8

    @staticmethod
    def _frame_offset(address):
        """The offset from the stack pointer at the function's start, if
        address is that plus constants (sums and differences only; parsed
        here rather than with the provers' code)."""
        if address.size() != 64:
            return None
        off, frame, work = 0, 0, [(address, 1)]
        while work:
            e, sign = work.pop()
            if e.op == "BVV":
                off += sign * e.concrete_value
            elif e.op == "BVS" and e.args[0] == FRAME:
                frame += sign
            elif e.op == "__add__":
                work.extend((a, sign) for a in e.args)
            elif e.op == "__sub__" and len(e.args) == 2:
                work += [(e.args[0], sign), (e.args[1], -sign)]
            else:
                return None
        if frame != 1:
            return None
        off &= (1 << 64) - 1
        return off - (1 << 64) if off >> 63 else off

    def _tainted(self, expr, ent):
        level = CLEAN
        for v in expr.variables:
            if v.startswith("G_"):
                return TAINTED
            if v.startswith("in_") and v[3:] in ent:
                level = max(level, ent[v[3:]][0])
            elif v[:1] == "L" and v[1:2].isdigit():
                level = max(level, int(v[1]))
        return level

    def _step(self, node):
        try:
            return self.proj.factory.successors(
                self._state(node), num_inst=len(node.instruction_addrs))
        except Exception as e:  # noqa: BLE001
            self.errors[type(e).__name__] += 1
            return None

    def _out(self, s, ent):
        out = {}
        for r in self.regs:
            v = s.registers.load(r)
            addr = (v.concrete_value if not v.symbolic
                    and (self.constants or v.concrete_value in self.glob)
                    else None)
            off = self._frame_offset(v)
            if off is not None:
                addr = ("frame", off)
            out[r] = (self._tainted(v, ent), addr)
        flags = max(out[f][0] for f in FLAGS)
        for f in FLAGS:
            out[f] = (flags, None)
        return out, s.globals["slots"]

    def _merge(self, node, inc, slots):
        cur = self.entry.get(node.addr)
        if cur is None:
            self.entry[node.addr] = dict(inc)
            self.slots[node.addr] = dict(slots)
            return True
        new = {}
        for r in self.regs:
            t = max(cur[r][0], inc[r][0])
            a = cur[r][1] if cur[r][1] == inc[r][1] else None
            new[r] = (t, a)
        cur_slots = self.slots[node.addr]
        new_slots = {k: max(cur_slots.get(k, CLEAN), slots.get(k, CLEAN))
                     for k in cur_slots.keys() | slots.keys()}
        if new == cur and new_slots == cur_slots:
            return False
        self.entry[node.addr] = new
        self.slots[node.addr] = new_slots
        return True

    def solve(self):
        if self._nodes is not None:
            return self._nodes
        nodes = self.reachable()
        clean = {r: (CLEAN, None) for r in self.regs}
        clean[self.proj.arch.register_names[self.proj.arch.sp_offset]] = (
            CLEAN, ("frame", 0))
        work = [n for n in nodes if n.addr in self.starts]
        for n in work:
            self.entry[n.addr] = dict(clean)
            self.slots[n.addr] = {}
        queued = {n.addr for n in work}
        while work:
            n = work.pop()
            queued.discard(n.addr)
            if not n.block:
                continue
            ent = self.entry[n.addr]
            succs = self._step(n)
            outs = {}
            if succs is not None:
                for s in succs.all_successors:
                    jk = s.history.jumpkind
                    if jk == "Ijk_Call":
                        outs["call"] = self._out(s, ent)
                    elif jk == "Ijk_Boring" and not s.regs.pc.symbolic:
                        outs[s.regs.pc.concrete_value] = self._out(s, ent)
                    elif jk == "Ijk_Boring":
                        # An indirect jump (a jump table): the same
                        # registers at every target the CFG found.
                        outs["indirect"] = self._out(s, ent)
            unknown = ({r: (UNKNOWN, None) for r in self.regs}, {})
            for m, kind in self.cfg.model.get_successors_and_jumpkinds(
                    n, excluding_fakeret=False):
                if m not in nodes or m.addr in self.starts:
                    continue
                if kind == "Ijk_Boring":
                    # unknown if angr could not run the block
                    inc, slots = outs.get(m.addr,
                                          outs.get("indirect", unknown))
                elif kind == "Ijk_FakeRet":
                    c, slots = outs.get("call", (None, {}))
                    inc = {r: (c[r] if c and r in self.arch.callee_saved
                               else (CLEAN, None)) for r in self.regs}
                    if c is None:
                        inc, slots = unknown
                    else:
                        sp = self.proj.arch.register_names[
                            self.proj.arch.sp_offset]
                        t, a = inc[sp]
                        if isinstance(a, tuple):  # the return pops
                            inc[sp] = (t, ("frame", a[1] + self.arch.ret_sp))
                else:
                    continue
                if self._merge(m, inc, slots) and m.addr not in queued:
                    work.append(m)
                    queued.add(m.addr)
        self._nodes = nodes
        return nodes

    def branches(self):
        """{address of the branch: taint level of its condition, None if
        angr cannot run its block}."""
        nodes = self.solve()
        out = {}
        for n in sorted(nodes, key=lambda n: n.addr):
            if (not n.block or n.addr not in self.entry
                    or not n.block.capstone.insns):
                continue
            last = n.block.capstone.insns[-1].insn
            arch = self.arch
            if not arch.is_cond(last) or arch.target(last) == arch.fall(last):
                continue
            ent = self.entry[n.addr]
            succs = self._step(n)
            tainted = None
            if succs is not None:
                for s in succs.all_successors:
                    if (s.history.jumpkind == "Ijk_Boring"
                            and not s.regs.pc.symbolic
                            and s.regs.pc.concrete_value
                            == arch.target(last)):
                        tainted = self._tainted(s.history.jump_guard, ent)
            out[last.address] = tainted
        return out

    def selects(self):
        """{address of the conditional select: taint level of the flags
        where it stands, None if angr cannot run its block up to it}."""
        nodes = self.solve()
        out = {}
        for n in sorted(nodes, key=lambda n: n.addr):
            if not n.block or n.addr not in self.entry:
                continue
            ent = self.entry[n.addr]
            for i, insn in enumerate(n.block.capstone.insns):
                if self.arch.select(insn.insn) is not None:
                    out[insn.address] = self._flags_before(n, i, ent)
        return out

    def _flags_before(self, node, i, ent):
        states = [self._state(node)]
        if i:
            try:
                succs = self.proj.factory.successors(states[0], num_inst=i)
            except Exception as e:  # noqa: BLE001
                self.errors[type(e).__name__] += 1
                return None
            here = node.instruction_addrs[i]
            states = [s for s in succs.all_successors
                      if not s.regs.pc.symbolic
                      and s.regs.pc.concrete_value == here]
            if not states:
                return None
        return max(self._tainted(s.registers.load(f), ent)
                   for s in states for f in FLAGS)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("lib")
    ap.add_argument("--json")
    ap.add_argument("--globals", default=GLOBAL.pattern,
                    help="regex of the obfuscator's global names")
    ap.add_argument("--constants", action="store_true",
                    help="follow every constant across blocks, not only "
                    "the globals' addresses")
    a = ap.parse_args()
    t = Taint(a.lib, re.compile(a.globals), a.constants)
    br = t.branches()
    c = collections.Counter(br.values())
    print(f"{a.lib}: {len(t.glob)} globals, {len(t.got)} GOT slots; "
          f"{len(br)} reachable conditional branches: {c[TAINTED]} tainted, "
          f"{c[CLEAN]} clean, {c[UNKNOWN]} unknown, {c[None]} not run; "
          f"errors {dict(t.errors)}")
    sel = t.selects()
    c = collections.Counter(sel.values())
    print(f"{len(sel)} reachable conditional selects: {c[TAINTED]} tainted, "
          f"{c[CLEAN]} clean, {c[UNKNOWN]} unknown, {c[None]} not run")
    if a.json:
        with open(a.json, "w") as f:
            json.dump({"branches": {f"{k:#x}": v for k, v in br.items()},
                       "selects": {f"{k:#x}": v for k, v in sel.items()}},
                      f, indent=0)


if __name__ == "__main__":
    main()
