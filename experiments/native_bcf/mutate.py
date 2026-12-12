#!/usr/bin/env python3
"""Mutation tests of the rules of the dead-computation fold, of the stack
slots (in the propagation and on the path prover's paths), of the
indirect jumps and of where code is entered from, of the returns, of the
conditional selects, of the threading of jumps past a flattening
dispatcher, of the rewrite of an indirect jump with one or two targets,
of the exits the propagation leaves out (no execution takes them), of
where a file loaded anywhere runs, of what the file fixes about memory
(jumps.StaticMemory), of the assumption on standard C functions, and of
the check of tables of addresses and of their entries, and of private
data (private.py).

Each mutation removes one rule from src/deopt/native (by editing the source
text of a module in memory) and runs deobfuscate-so on the folding cases
(libfold.so), the stack cases (libstack.so), the path prover's cases
(libpaths.so), the jump cases (libjumps.so),
the select cases (libselect.so), the flattened cases (libdeflat.so), the
cases of exits no execution takes (libedges.so), the indirect jumps to
rewrite (libindirect.so), the load address cases (libbase.so), with the
assumption on standard C functions (libc_pointers), its cases
(libassume.so), and with the assumption on tables of addresses
(private_tables), the table cases (libtables.so and the ten
libtables_NAME.so of tables_apart.S, each a file of its own as its case
drops more tables than its own), and with the assumption on private data
(private_data), the data cases (libdata.so, and data_exec: data.S built
as an executable linked where it runs, which copies an object of
libdata_lib.so). A rule is covered when some keep_* branch
or select gets patched without it, or a jump or select of a keep_* function
threaded or rewritten beyond those tests/test_native.py checks by hand (a
fold mutation may also be caught by a stack case, as the stack cases have
branches whose sides differ by a store; libc-keep-derived patches
keep_libc_pointer_slot the right way, as p does point to x there, and is
caught by keep_libc_pointer_written). Five rules are of precision, not
of soundness: what they take away only makes the prover keep more, so no
keep_* branch is patched without them, and the mutation shows as a lost
opaque_* patch (both instruction sets): stack-slotphi-no-bound loses
opaque_stack_ptr_slot_loop and opaque_stack_ptr_slot_plain_way,
stack-slotphi-plain-way loses the second and stack-load-no-bound loses
opaque_stack_ptr_slot_load (libstack.so); paths-no-frames loses
opaque_paths_frame_slot (libpaths.so); tab-quiet-ignored loses both
branches of opaque_table_entries (libtables.so). Two more are of
precision but no case file shows them yet (TODO): jump-cases-stale-roots
(Arkari's indirect branches at -O2 on x86-64, build_variants.sh, keep
their jump without it) and jump-roots-clear-cache (computing every
target again lost 115 patches of cJSON's x86-64 build in a trial).
Some rules have
no effect on one instruction set, or on any case, and their mutations are
expected to patch nothing:

- ARM64: division does not trap; no instruction writes part of a general
  register, so which bytes a read keeps does not matter either; no call
  reads al; the flags are one unit (trap-allowed, thread-slot-trap,
  partial-as-write, partial-side-ignored, partial-keeps-value,
  narrow-one-byte, narrow-high, proto-no-al, cond-reads-zf,
  carry-passes-any, inc-writes-cf, thunk-other-ignored, call-reads-ah);
  the fold follows no immediate on ARM64 (`mov x10, #16` gives no
  value), so in a file loaded anywhere only the values at a side's start
  can be one (fold-abs-pic, fold-abs-imm, fold-abs-disp: fold_x86_64.S
  has the cases).
- Both: no instruction the fold allows on a skipped side writes a vector
  register (proto-no-vector); keep_libc_vector_argument in fold.S is
  there for when one does.
- ARM64: no load is guarded (read-guard: deflat_x86_64.S has the case,
  with vmaskmovps). Both: the exits of a block to one place run the same
  loads before them, so taking what all of them read (propagate.py,
  reads) has no mutation.
- Both: no case has an indirect jump in the flow of what a rewrite may
  leave changed (deflat.py, _taint), where every byte is then taken as
  changed everywhere (_poison): that has no mutation.
- Both, stack slots: no case is a block entered from an unknown state
  with addresses in the frame already out (stack-other-roots,
  stack-unknown-edge: that needs a jump table or code angr cannot run);
  a value made at a block cannot reach that block's entry on every way in
  (stack-made-here: the first way in to be merged comes from outside the
  loop, as for registers); the ways into a block cannot have stack
  pointers in two frames and a slot (stack-bound-other-frame: a slot's
  address is an offset from one frame's start, which no register holds
  on the way in from the other function). The limit on how often a bound
  rises (RAISES in stack.py) has no mutation: it is not a soundness rule,
  and without it keep_stack_sp_rises would not end.
- ARM64, jumps: angr resolves none of the jumps of the cases but some of
  libtables.so, so relying on what it resolves changes nothing in the
  other files (jump-trust-angr; on x86-64 it reads a table in .data as
  the file has it).
- ARM64, returns: the return address is in x30, so no store moves it
  (return-store-ignored); no case jumps to a function that moves its
  return, or has a branch to fold after a call to one (return-tail-ignored,
  return-fold: jumps_x86_64.S has both).
- x86-64, returns: a return's address is on the stack, not in a register
  the function started with, so the check of returns has nothing to
  compare it with (return-ret-ignored: the store into it is what is
  checked); angr resolves the jump of a PLT stub to the library's
  definition, so the rule for jumps to the start of such a function finds
  the stubs without the rule for the PLT (return-plt-ignored). The
  analysis starts again when a later round finds such a function (_Moved
  in bcf.py); no case needs that, as the first propagation finds every
  one of them.
- x86-64, jumps: angr decodes no code after a jump it does not resolve,
  so with one build the jumps of keep_jump_table_chain have targets where
  no block starts and are given up (jump-one-pass: only opaque_* patches
  are lost, in libindirect.so and libtables.so); it does not decode the
  code after a return that nothing leads to, so it makes no function of
  it (tail-at-angr-function).
- ARM64, threading: no red zone (red-zone, red-zone-edge,
  thread-slot-freed-red-zone: the cases are in deflat_x86_64.S and
  stack_x86_64.S); the nops after a jump are room only on x86-64
  (fork-padding-entered).
- x86-64, threading: no platform register (platform-free).
- Both, threading: the bytes a walk stores are in its own function's
  frame (_walk_store), and the search of slots_dead does not leave the
  function, so it never meets a second frame (the single base, the
  "other frame" reason); it reaches no code the graph does not know
  ("unknown code"), as a function that has some has no jump to thread
  (_candidate); no case stores under a condition, which a store must not
  be to count as a kill; the bound on the search (LIMIT) only makes it
  give up. None of these has a mutation. The code after a system call starts
  with the frame escaped (propagate.py takes the call as one it knows
  nothing of), so keep_thread_slot_syscall stays without the rule for
  edges other than jumps, calls and returns (thread-slot-edges), and is
  threaded only without slots_dead as a whole (thread-slots-dead).
- Both, threading: a select's rewrite never lands on the bytes it
  replaces in the cases (the `avoid` ranges of Threader.thread_select and
  Threader._tail_at have no mutation: the rewrite would move instruction
  boundaries on x86-64).

Usage: mutate.py [LIB.so ...]   (default: the libfold.so, libstack.so,
libpaths.so, libjumps.so, libselect.so, libdeflat.so, libedges.so,
libindirect.so, libbase.so, libtimeout.so, libassume.so, table and
data fixtures)
"""

import os
import subprocess
import sys
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
CASES = os.path.join(ROOT, "tests", "fixtures", "native", "cases")
LIBS = [os.path.join(CASES, d, f"lib{n}.so")
        for n in ("fold", "stack", "paths", "jumps", "select", "deflat",
                  "edges", "indirect", "base", "timeout", "assume", "tables",
                  "tables_pads", "tables_below", "tables_uninit",
                  "tables_one_way", "tables_any_slot", "tables_past_caller",
                  "tables_loose", "tables_loose_out", "tables_stale_arg",
                  "tables_call_pointer", "data", "counters")
        for d in ("", "x86_64")] + [os.path.join(CASES, d, "data_exec")
                                    for d in ("", "x86_64")]
# Run with the assumption on standard C functions (libc_pointers).
ASSUME = "libassume.so"
# Run with the assumption on tables of addresses (private_tables).
TABLES = ("libtables.so", *(f"libtables_{c}.so" for c in (
    "pads", "below", "uninit", "one_way", "any_slot", "past_caller", "loose",
    "loose_out", "stale_arg", "call_pointer")))
# Run with the assumption on private data (private_data).
DATA = ("libdata.so", "data_exec", "libcounters.so")
# Executed in this order: a module takes names from the ones before it.
MODULES = ("libc", "arch", "common", "bits", "jumps", "stack", "liveness",
           "propagate", "paths", "bcf", "relations", "deflat", "private")

# name -> [(module, old source text, new)] or [("attr", class, name, added)]
MUTATIONS = {
    "none": [],
    # A PLT call to a local definition: x8/al decided without reading the
    # definition, for any call, or every register decided by it.
    "plt-any": [("liveness",
                 "        reads = self.arch.call_reads\n",
                 ("        reads = self.arch.call_reads - "
                  "self.arch.by_definition\n"))],
    "plt-skip-def": [("liveness",
                      ("                and not self.live(self.plt_local"
                       "[target], by_def,\n"
                       "                                  callee + 1)):"),
                      "                ):")],
    "plt-full": [("liveness",
                  ("        if target in self.local_funcs and callee < "
                   "self.depth:\n"),
                  ("        target = self.plt_local.get(target, target)\n"
                   "        if target in self.local_funcs and callee < "
                   "self.depth:\n"))],
    "no-call-reads": [("liveness", "        return bool(pending & reads)",
                       "        return False")],
    "no-ret-reads": [("liveness",
                      ("if not callee and pending & (self.units(\n"
                       "                        self.arch.ret_reads) - "
                       "unread):"),
                      "if False:")],
    "any-load": [("liveness",
                  ("        if base is None or (base[0] == \"abs\" and "
                   "self.pic):\n            return False\n"),
                  "        return None\n")],
    # In a file loaded anywhere (analysed at address 0): an immediate
    # taken for an address in the file, from a `mov r64, imm` or a
    # `[disp32]` on the side, or from the propagation's constants at the
    # side's start; the values at a block's start kept where the ways in
    # disagree, or across a call in a register the callee may write.
    "fold-abs-pic": [("liveness",
                      ("        if base is None or (base[0] == \"abs\" and "
                       "self.pic):\n"),
                      "        if base is None:\n")],
    "fold-abs-imm": [("liveness",
                      "                        (\"abs\", ops[1].imm & (2**64 - 1)))\n",
                      ("                        (\"const\", ops[1].imm & "
                       "(2**64 - 1)))\n"))],
    "fold-abs-disp": [("liveness", "            base = (\"abs\", 0)\n",
                       "            base = (\"const\", 0)\n")],
    "fold-abs-entry": [("bcf",
                        ("        known = lv.entries(graph) if lv.pic else "
                         "None\n"),
                        "        known = None\n"),
                       ("liveness",
                        "                vals[r] = (\"abs\", v.concrete_value)\n",
                        ("                vals[r] = (\"const\", "
                         "v.concrete_value)\n"))],
    "fold-entries-join": [("liveness",
                           ("                       {r: v for r, v in "
                            "cur.items() if inc.get(r) == v})\n"),
                           "                       {**inc, **cur})\n")],
    "fold-entries-call": [("liveness",
                           ("                    inc = {r: v for r, v in "
                            "vals.items()\n"
                            "                           if r in "
                            "self.arch.callee_saved}\n"),
                           "                    inc = dict(vals)\n")],
    "kill-at-call": [("liveness",
                      ("            # After a call every pending register "
                       "may still hold its value.\n"),
                      ("            if kind == \"call\":\n"
                       "                continue\n"))],
    "store-allowed": [
        ("liveness",
         "            if (eff.exits or eff.mem == \"store\" or",
         "            if (eff.exits or"),
        ("liveness",
         ("            if eff.mem is not None:\n                return False\n"
          "            return self._value_arm64(i, vals)"),
         "            return self._value_arm64(i, vals)"),
        ("liveness", "        if eff.mem != \"load\" or len(mems) != 1:",
         "        if len(mems) != 1:"),
        ("attr", "Arm64", "pure", {"str"})],
    "flags-ignored": [("liveness", "frozenset(reads | freads)",
                       "frozenset(reads)")],
    "callee-as-convention": [("liveness",
                              ("        if target in self.local_funcs and "
                               "callee < self.depth:\n"
                               "            return self.live(target, "
                               "pending, callee + 1, unread, calls)\n"),
                              "")],
    "callee-reads-ignored": [("liveness",
                              ("            return self.live(target, "
                               "pending, callee + 1, unread, calls)\n"),
                              "            return False\n")],
    "trap-allowed": [("liveness",
                      "            if (eff.exits or eff.mem == \"store\"",
                      "            if (False or eff.mem == \"store\""),
                     ("attr", "Amd64", "pure", {"div", "idiv"})],
    # A partial write at the join taken for a whole one; on a side, not
    # counted as a change; or keeping the value known for the register.
    "partial-as-write": [("liveness",
                          "            pending = pending - eff.writes\n",
                          ("            pending = pending - self.units("
                           "frozenset(self.names(eff.writes)))\n"))],
    "partial-side-ignored": [("liveness", "            writes |= eff.changes",
                              ("            writes |= {u for u in eff.changes"
                               " if not isinstance(u, int) or self.units("
                               "frozenset({self.arch.base[u][0]})) <= "
                               "eff.changes}"))],
    "partial-keeps-value": [("liveness",
                             "            for r in changed:\n",
                             ("            for r in [n for n in changed if "
                              "self.units(frozenset({n})) <= "
                              "eff.changes]:\n"))],
    # A get narrowed (64to8): taken to keep one byte, its high bytes, or
    # any other use of a get taken to read nothing.
    "narrow-one-byte": [("liveness",
                         "used[e.tmp] |= set(got[:k] if k else got)",
                         "used[e.tmp] |= set(got[:1])")],
    "narrow-high": [("liveness", "used[e.tmp] |= set(got[:k] if k else got)",
                     "used[e.tmp] |= set(got[-k:] if k else got)")],
    "get-other-use-ignored": [("liveness",
                               "used[e.tmp] |= set(got[:k] if k else got)",
                               "used[e.tmp] |= set(got[:k] if k else ())")],
    # x86-64 flags (Amd64.flag_effects): a condition taken to read ZF only;
    # every carry read taken for inc's (kept, not read); inc taken to write
    # CF; a use of the thunk other than a condition or a carry ignored.
    "cond-reads-zf": [("arch",
                       "reads |= self.COND_FLAGS.get(cond.con.value, every)",
                       "reads |= {\"zf\"}")],
    "carry-passes-any": [("arch",
                          ("            if (isinstance(op, Const) and "
                           "op.con.value in self.INC_DEC"),
                          ("            if True or (isinstance(op, Const) "
                           "and op.con.value in self.INC_DEC"))],
    "inc-writes-cf": [("arch",
                       ("                writes, changes = writes - {\"cf\"}, "
                        "changes - {\"cf\"}"),
                       "                changes = changes - {\"cf\"}")],
    "thunk-other-ignored": [("arch",
                             ("                    if e.tmp in held:\n"
                              "                        reads |= every"),
                             ("                    if False:\n"
                              "                        reads |= every"))],
    # Standard library calls (libc.py): one argument fewer, a variadic call
    # taken to read its named arguments only, without al, or without the
    # vector argument registers.
    "proto-one-short": [("arch", "set(self.args[:n_args])",
                         "set(self.args[:n_args - 1])")],
    "proto-variadic-named": [("arch",
                              ("            return self.prototype_base | "
                               "set(self.args) | self.variadic_reads"),
                              ("            return self.prototype_base | "
                               "set(self.args[:2]) | self.variadic_reads"))],
    "proto-no-al": [("arch", "set(self.args) | self.variadic_reads",
                     "set(self.args)")],
    # A call taken to read the rest of rax but not al (x86-64).
    "call-reads-ah": [("arch",
                       ('    call_reads = frozenset({"rdi", "rsi", "rdx", '
                        '"rcx", "r8", "r9", "al",'),
                       ('    call_reads = frozenset({"rdi", "rsi", "rdx", '
                        '"rcx", "r8", "r9", "ah",'))],
    "proto-no-vector": [
        ("arch",
         ('    prototype_base = frozenset({"x18", "sp"} | {f"v{i}" for i in '
          'range(8)})'),
         '    prototype_base = frozenset({"x18", "sp"})'),
        ("arch",
         ('    prototype_base = frozenset({"rsp", "d", "fs"}\n'
          '                               | {f"zmm{i}" for i in range(8)})'),
         '    prototype_base = frozenset({"rsp", "d", "fs"})')],
    # Stack slots (stack.py). Slots kept across a call; below the stack
    # pointer; at a store at an unknown offset in the frame.
    "stack-call-keeps": [("stack",
                          ("            return self.call_escapes(values, "
                           "slots), {}, False, False\n"),
                          ("            return self.call_escapes(values, "
                           "slots), slots, False, False\n"))],
    "stack-below-sp": [("stack",
                        ("        if s.globals[\"escaped\"] or not "
                         "s.globals[\"slots\"]:\n            return\n"
                         "        top = self.upper(s.regs.sp)"),
                        ("        return\n"
                         "        top = self.upper(s.regs.sp)"))],
    "stack-unknown-offset": [("stack",
                              ("                           if top is None "
                               "or k[0] != top[0]\n"
                               "                           or k[1] < "
                               "top[1] + n])"),
                              ("                           if top is not "
                               "None and (k[0] != top[0]\n"
                               "                           or k[1] < "
                               "top[1] + n)])"))],
    # A merged stack pointer (its bound). The slots below it kept; a store
    # at an address with a bound reaching no slot, or only those below
    # its first byte; the bound of the stack pointer plus a constant taken
    # for that of the stack pointer; the lowest of the ways in instead of
    # the highest; the blocks that read a bound not run again when it
    # rises.
    "stack-bound-below-sp": [("stack",
                              "        top = self.upper(s.regs.sp)\n",
                              ("        top = self.upper(s.regs.sp)\n"
                               "        if top is not None and "
                               "split(s.regs.sp)[0] not in self.bases:\n"
                               "            return\n"))],
    "stack-bound-store": [("stack",
                           ("                           if top is None "
                            "or k[0] != top[0]\n"
                            "                           or k[1] < "
                            "top[1] + n])"),
                           "                           if top is None])")],
    "stack-bound-store-size": [("stack",
                                "or k[1] < top[1] + n])",
                                "or k[1] < top[1]])")],
    "stack-bound-no-offset": [("stack",
                               ("        return None if bound is None else "
                                "(bound[0], bound[1] + off)"),
                               "        return bound")],
    "stack-bound-lowest": [("stack",
                            ("        elif bound[1] <= old[1]:\n"
                             "            return False\n"),
                            ("        elif True:\n"
                             "            self.bounds[name] = (old[0], "
                             "min(old[1], bound[1]))\n"
                             "            return False\n"))],
    "stack-bound-no-rerun": [("propagate",
                              ("            stale, self.frames.stale = "
                               "self.frames.stale, set()\n"),
                              ("            stale, self.frames.stale = "
                               "set(), set()\n"))],
    # The bound of a merged slot (the pointer in a slot that is read where
    # two ways meet), and of the load through an address with a bound. No
    # bound for the merged slot; the lowest of the ways in instead of the
    # highest; a way that is no address in a frame (an argument, say) makes
    # it unknown; a load through such an address reads every slot, none
    # that holds an address in a frame, or the slots below its first byte
    # only (the pointer at the bound is missed).
    "stack-slotphi-no-bound": [("stack",
                                ("            for v in ways:\n"
                                 "                self.cover_way(name, v)\n"),
                                ("            self.bounds[name] = None\n"
                                 "            self.raised[name] = 0\n"))],
    "stack-slotphi-lowest": [("stack",
                              "        self.cover(name, value)\n",
                              ("        b = None if value is None else "
                               "self.upper(value)\n"
                               "        old = self.bounds.get(name, False)\n"
                               "        self.bounds[name] = (\n"
                               "            b if old is False or old is None "
                               "or b is None\n"
                               "            else (old[0], min(old[1], "
                               "b[1])))\n"))],
    "stack-slotphi-plain-way": [("stack",
                                 ("        if value is None or not "
                                  "self.derived(value):\n"
                                  "            return\n"),
                                 ("        if value is None:\n"
                                  "            return\n"
                                  "        if not self.derived(value):\n"
                                  "            self.cover(name, None)\n"
                                  "            return\n"))],
    "stack-load-no-bound": [("stack",
                             ("            top = self.upper(address)\n"
                              "            if any(self.derived(v)\n"),
                             ("            top = None\n"
                              "            if any(self.derived(v)\n"))],
    "stack-load-no-slots": [("stack",
                             ("                   and (top is None or k[0] "
                              "!= top[0] or k[1] < top[1] + n)\n"),
                             "                   and False\n")],
    "stack-load-size": [("stack",
                         ("                   and (top is None or k[0] "
                          "!= top[0] or k[1] < top[1] + n)\n"),
                         ("                   and (top is None or k[0] "
                          "!= top[0] or k[1] < top[1])\n"))],
    # Slots above the frame (the caller's).
    "stack-track-above": [
        ("stack",
         ("            if off + n > 0 or not (condition is None or "
          "condition.is_true()):"),
         "            if not (condition is None or condition.is_true()):"),
        ("stack",
         ("            if off + n > 0:  # above the frame: no slot there\n"
          "                return symbol(\"ld_\")\n"), "")],
    # The extraction of part of a slot taken from the wrong end.
    "stack-endianness": [("stack", "                    return v[lo + n * "
                          "8 - 1:lo]",
                          ("                    return v[v.size() - lo - 1:"
                           "v.size() - lo - n * 8]"))],
    # Merges: two values kept as one.
    "stack-merge-keeps": [("stack", "out[k] = a if same(a, b) else phi(",
                           "out[k] = a if True else phi(")],
    # Escapes: an address in the frame stored outside it (elsewhere, or
    # above the frame), passed to a call in a register or a slot, in a
    # slot that is dropped (or overwritten in part); and the values that
    # may be such an address: a merge of registers or of slots, a slot on
    # one way only, a load at an unknown offset or across slots.
    "stack-escape-store": [("stack",
                            ("        elif derived:\n            "
                             "self._escape(s)\n\n    def load"),
                            ("        elif derived:\n            pass\n\n"
                             "    def load"))],
    "stack-escape-above": [("stack",
                            ("                self._kill(s, hit)\n"
                             "                if derived:\n"
                             "                    self._escape(s)\n"
                             "                return\n"),
                            ("                self._kill(s, hit)\n"
                             "                return\n"))],
    "stack-escape-call-regs": [("stack",
                                ("        return any(self.derived(v) for r, "
                                 "v in values.items()"),
                                ("        return False and any(self.derived("
                                 "v) for r, v in values.items()"))],
    "stack-escape-call-slots": [("stack",
                                 ("        if any(self.derived(v) for v in "
                                  "slots.values()):\n            return True\n"
                                  "        return any("),
                                 "        return any(")],
    "stack-kill-escapes": [("stack",
                            ("        if any(self.derived(slots[k]) for k in "
                             "keys):\n            self._escape(s)"),
                            "        if False:\n            self._escape(s)")],
    "stack-partial-escape": [("stack",
                              ("            self._kill(s, [k for k in hit\n"
                               "                           if k[1] < off or "
                               "off + n < k[1] + _size(slots[k])])"),
                              ("            s.globals[\"slots\"] = {\n"
                               "                k: v for k, v in "
                               "slots.items() if k not in hit\n"
                               "                or off <= k[1] and k[1] + "
                               "_size(v) <= off + n}"))],
    "stack-fphi-regs": [("propagate",
                         "        prefix = \"fphi_\" if derived else \"phi_\"",
                         "        prefix = \"phi_\"")],
    "stack-fphi-slots": [("stack",
                          ("                    \"fphi_\" if derived else "
                           "\"phi_\", k, a.size(), a, b)"),
                          "                    \"phi_\", k, a.size(), a, b)")],
    "stack-merge-one-way": [("stack",
                             ("            elif derived:\n"
                              "                # Recorded on one way only"),
                             ("            elif False:\n"
                              "                # Recorded on one way only"))],
    "stack-fld-unknown": [("stack",
                           ("            return symbol(\"fld_\")\n"
                            "        return symbol(\"ld_\")"),
                           ("            return symbol(\"ld_\")\n"
                            "        return symbol(\"ld_\")"))],
    "stack-fld-across": [("stack",
                          ("                return symbol(\"fld_\" if "
                           "derived else \"ld_\")"),
                          "                return symbol(\"ld_\")")],
    # Expected to have no effect (see above).
    "stack-other-roots": [
        ("propagate",
         "                self.escaped[n.addr] = n.addr not in "
         "self.frame_starts\n"
         "                if n.addr in self.frame_starts:",
         "                self.escaped[n.addr] = False\n"
         "                if True:")],
    "stack-unknown-edge": [("propagate",
                            "or (top, {}, True))",
                            "or (top, {}, False))")],
    "stack-made-here": [("propagate",
                         "if v.depth > MAX_DEPTH or made_here(v) else v)",
                         "if v.depth > MAX_DEPTH else v)")],
    "stack-bound-other-frame": [("stack",
                                 ("        if bound is None or bound[0] != "
                                  "old[0]:\n"),
                                 "        if bound is None:\n")],
    # A load symbol's address kept from an earlier way into its block (the
    # path prover then lists a jump with the target that address gives:
    # keep_data_stale_load, libdata.so with its assumption; the table of
    # keep_jump_stale_load is read-only, so its load gives the one symbol
    # of its bytes, whose address is always the same); a jump to any function angr makes taken for a
    # tail call (the fold).
    "load-address-stale": [("propagate",
                            ("                for other in (\"ld_\", "
                             "\"fld_\"):\n"
                             "                    self.load_address.pop("
                             "f\"{other}{ins:x}_{k}\", None)\n"), "")],
    "tail-at-angr-function": [("bcf", "    tails = graph.sure | {",
                               "    tails = graph.func_starts | {")],
    # Indirect jumps (jumps.py, Graph in bcf.py). Memory the program can
    # write read as the file has it; angr's targets relied on; a jump
    # whose targets are not listed taken to go nowhere, or to leave the
    # code around it provable; a target where no block starts dropped, at
    # once or when the CFG is not built again; the jumps checked once.
    "jump-table-writable": [("jumps",
                             "                seg is None or "
                             "seg.is_writable\n",
                             "                seg is None\n")],
    "jump-trust-angr": [("jumps",
                         ("    return {a: n for a, n in sites.items() if "
                          "not in_plt(a, n)}\n"),
                         ("    trusted = {ij.ins_addr for ij in "
                          "cfg.indirect_jumps.values() if "
                          "ij.resolved_targets and not any("
                          "t.entries_guessed for t in ij.jumptables)}\n"
                          "    return {a: n for a, n in sites.items() if "
                          "not in_plt(a, n) and a not in trusted}\n"))],
    "jump-unknown-nowhere": [("bcf",
                              "            found = targets(node)\n",
                              ("            found = targets(node) or "
                               "frozenset()\n"))],
    "jump-not-unprovable": [("bcf",
                             ("        if node.function_address in "
                              "self.unsafe:\n            return True\n"),
                             "        return False\n")],
    "jump-target-inside-block": [("bcf",
                                  ("            elif self.memory.executable("
                                   "t):\n                return None\n"),
                                  "")],
    "jump-last-build-drops": [("bcf",
                               ("                if final and (found is None "
                                "or last):\n"
                                "                    self.unresolved.add(a)"
                                "\n                    changed = True\n"
                                "                continue\n"),
                               ("                if final and found is None:"
                                "\n                    self.unresolved.add("
                                "a)\n                    changed = True\n"
                                "                if not (final and last and "
                                "found is not None):\n"
                                "                    continue\n"
                                "                self.missing.pop(a)\n"
                                "                blocks = [m for m in map("
                                "self.cfg.model.get_any_node, found) if m "
                                "is not None]\n"))],
    # Building the CFG again checks the jumps again too, so that goes
    # with the second check on one graph; so does the check, in the loop,
    # of the jumps listed by the propagation before (the jumps are then
    # checked twice: before it and after it).
    "jump-one-pass": [("bcf",
                       ("        if not graph.resolve(paths.targets, "
                        "last=last) and not moved:\n"
                        "            graph.settled = not graph.missing\n"),
                       ("        graph.resolve(paths.targets, last=last)\n"
                        "        if not moved:\n"
                        "            graph.settled = True\n")),
                      ("bcf", ("        if graph.resolve(paths.targets, "
                               "final=False):\n"
                               "            paths.cache.clear()\n"
                               "            log(\"indirect jumps listed; "
                               "propagating again\")\n"),
                       ("        if False:\n"
                        "            log(\"indirect jumps listed; "
                        "propagating again\")\n")),
                      ("bcf", "BUILDS = 16\n", "BUILDS = 1\n")],
    # A function symbol that a jump lists taken for a case of its table.
    "jump-case-any-start": [("bcf",
                             ("                if (n is None or t not in "
                              "self.func_starts\n"
                              "                        or t in self.sure):"
                              "\n"),
                             ("                if (n is None or t not in "
                              "self.func_starts):\n"))],
    # A branch or a select proven in code that a jump given up may enter
    # at any instruction.
    "branch-in-unprovable": [("bcf",
                              ("            if (last.address in patches or "
                               "node.addr not in graph.live\n"
                               "                    or graph.unprovable("
                               "node)):\n"),
                              ("            if (last.address in patches or "
                               "node.addr not in graph.live):\n"))],
    "select-in-unprovable": [("bcf",
                              ("            if (sel.address in patches or "
                               "node.addr not in graph.live\n"
                               "                    or graph.unprovable("
                               "node)):\n"),
                              ("            if (sel.address in patches or "
                               "node.addr not in graph.live):\n"))],
    # Returns that may go elsewhere than after their call (Graph.
    # move_returns in bcf.py): a store into the return address (x86-64)
    # or a return to an address other than the x30 of the function's
    # start (ARM64) not seen; a stub of the PLT for such a function, or a
    # function that jumps to the start of one, not counted; a fold in the
    # bytes such a return may go to.
    "return-store-ignored": [("stack",
                              "            self.moved.add(loc[0])\n",
                              "            pass\n")],
    "return-ret-ignored": [("propagate",
                            "                        self._check_return(n, "
                            "s)\n",
                            "                        pass\n")],
    "return-plt-ignored": [("bcf",
                            ("            grew = bool(stubs - "
                             "self.moved_returns)\n"
                             "            self.moved_returns |= stubs\n"),
                            "            grew = False\n")],
    "return-tail-ignored": [("bcf",
                             ("                    self.moved_returns.add(f)"
                              "\n                    grew = True\n"),
                             "                    pass\n")],
    "return-fold": [("bcf",
                     ("            if (last.address in patches or node.addr "
                      "not in graph.live\n"
                      "                    or graph.returned_into(node)):\n"),
                     ("            if (last.address in patches or node.addr "
                      "not in graph.live):\n"))],
    # Jumps threaded past a dispatcher (deflat.py): a branch on the way
    # taken though both sides are feasible; an instruction that is not
    # known to write registers alone or store one skipped; a store skipped
    # that is not at a known offset in the frame, above the frame's start
    # or below the stack pointer, or counted as one byte; a load that may
    # fault skipped (from any address, a constant one, one below the stack
    # pointer or one above the function's start); what the skipped code
    # writes not checked dead, or the register of a select that becomes a
    # branch; a jump that an unknown jump may reach threaded.
    "thread-undecided": [("deflat",
                          "        if len(live) != 1:\n",
                          "        if not live:\n")],
    "thread-impure": [("deflat",
                       ("                raise _Stop(f\"{i.mnemonic} is not "
                        "pure\")\n"),
                       "                pass\n")],
    "thread-store-known": [("deflat",
                            ("        if (loc is None or loc[1] + n > 0 or "
                             "top is None\n"),
                            ("        if loc is None:\n"
                             "            frames.store(s, address, data, n, "
                             "condition)\n"
                             "            return\n"
                             "        if (loc[1] + n > 0 or top is None\n"))],
    "thread-store-above": [("deflat",
                            ("        if (loc is None or loc[1] + n > 0 or "
                             "top is None\n"),
                            "        if (loc is None or top is None\n")],
    "thread-store-below-sp": [("deflat",
                               ("                or top[0] != loc[0]\n"
                                "                or loc[1] < top[1] - "
                                "self.arch.red_zone):\n"),
                               "                or top[0] != loc[0]):\n")],
    "thread-store-bytes": [("deflat",
                            "            (loc[0], loc[1] + k) for k in range(n)}\n",
                            "            (loc[0], loc[1] + k) for k in range(1)}\n")],
    "thread-load-any": [("deflat",
                         ("            if not self._safe_load(s, n, "
                          "address):\n"),
                         "            if False:\n")],
    "thread-load-constant": [("deflat",
                              ("        if not address.symbolic:\n"
                               "            return False\n"),
                              ("        if not address.symbolic:\n"
                               "            return True\n"))],
    "thread-load-below-sp": [("deflat",
                              ("        return (top is not None and top[0] == "
                               "loc[0]\n"
                               "                and loc[1] >= top[1] - "
                               "self.arch.red_zone)\n"),
                              ("        return top is not None and top[0] == "
                               "loc[0]\n"))],
    # The red zone of x86-64 taken larger than 128 bytes (any, or by one
    # byte).
    "red-zone": [("arch", "    red_zone = 128\n", "    red_zone = 4096\n")],
    "red-zone-edge": [("arch", "    red_zone = 128\n",
                       "    red_zone = 129\n")],
    "thread-load-above": [("deflat",
                           "        if loc is None or loc[1] + n > 0:\n",
                           "        if loc is None:\n")],
    "thread-live": [("deflat",
                     "            return not lv.live(pos, changed)\n",
                     "            return True\n")],
    "thread-select-live": [("deflat",
                            ("            found.append(self._walk(st, after, "
                             "[*guards, c], eff.changes,\n"),
                            ("            found.append(self._walk(st, after, "
                             "[*guards, c], frozenset(),\n"))],
    # A select in a shared tail: the branch put before it not checked to
    # test the select's condition (the flags may change between), what
    # the replaced tail writes not counted, a load in it that may fault
    # skipped.
    "thread-tail-flags": [("deflat",
                           ("        if (len(taken) != 1\n"
                            "                or may_hold(new_solver(guards), "
                            "taken[0] != cond[0])):\n"),
                           "        if len(taken) != 1:\n")],
    "thread-tail-live": [("deflat",
                          "        changed = changes | eff.changes\n",
                          "        changed = eff.changes\n")],
    "thread-tail-load": [("deflat",
                          ("        if at.globals.get(\"unsafe\") or "
                           "at.regs.pc.concrete_value != target:\n"),
                          ("        if at.regs.pc.concrete_value != target:"
                           "\n"))],
    # The stack slots a walk stores (-O0 code): not checked dead where it
    # ends, or dead though read there, read in part after a store of one
    # byte, read through an address the frame escaped by, read at an
    # offset not known, read by a call (that may take stack arguments, or
    # is variadic) or by a function jumped to before the frame is freed.
    "thread-slots-dead": [("deflat",
                           ("        if not self.slots_dead(pos, "
                            "st.globals[\"written\"]):\n"
                            "            return None\n"),
                           "")],
    "thread-slot-read": [("deflat",
                          "                return \"read\"\n",
                          "                pass\n")],
    "thread-slot-kill-bytes": [("deflat",
                                "                pending = pending - hit\n",
                                ("                pending = pending - {off + k "
                                 "for k in range(8)}\n"))],
    "thread-slot-escaped": [("deflat",
                             ("        if escaped:\n"
                              "            return \"escaped\"\n"),
                             ("        if False:\n"
                              "            return \"escaped\"\n"))],
    "thread-slot-index": [("deflat",
                           ("        if unknown:\n"
                            "            return \"unknown offset\"\n"),
                           ("        if False:\n"
                            "            return \"unknown offset\"\n"))],
    # A load through an address with a bound (a merged pointer in a slot)
    # reads the bytes below the bound plus its size
    # (keep_thread_slot_bound): not none of them, nor only those below the
    # bound.
    "thread-slot-bound": [("deflat",
                           "                    return \"read below a bound\"\n",
                           "                    pass\n")],
    "thread-slot-bound-size": [("deflat",
                                "if any(o < off + n for o in pending):",
                                "if any(o < off for o in pending):")],
    "thread-slot-call": [("deflat",
                          ("        if pending and not all(self._no_stack_"
                           "arguments(t) for t in calls):\n"),
                          "        if False:\n")],
    "thread-slot-variadic": [("deflat",
                              ("        return n is not None and n is not "
                               "False and n <= len(self.arch.args)\n"),
                              ("        return n is not False and (n is None "
                               "or n <= len(self.arch.args))\n"))],
    "thread-slot-tail": [("deflat",
                          "                        if sp != (base, 0):\n",
                          "                        if False:\n")],
    # An escape at a drop of slots taken for a free of the frame, with the
    # frame still there (keep_thread_slot_dropped), or with its bytes in
    # the red zone (keep_thread_slot_red_zone_freed).
    "thread-slot-freed-anywhere": [("stack",
                                    ("        if (s.globals[\"escaped\"] and "
                                     "loc is not None\n"
                                     "                and loc[1] >= "
                                     "self.red_zone):\n"),
                                    "        if s.globals[\"escaped\"]:\n")],
    "thread-slot-freed-red-zone": [("stack",
                                    ("                and loc[1] >= "
                                     "self.red_zone):\n"),
                                    "                and loc[1] >= 0):\n")],
    # An exit is left out of the propagation only where its guard is false
    # (keep_edges_late), and its target is still entered by another exit
    # that goes there (keep_edges_same_target).
    "edges-unsure": [("propagate", "if c.is_false() or (",
                      "if not c.is_true() or (")],
    "edges-same-target": [("propagate",
                           "if m.addr in never and m.addr not in out:",
                           "if m.addr in never:")],
    # A register's set at a merge is the union of its ways' sets, not the
    # first's (keep_set_union; the latest's alone would not settle in a
    # loop), none past VALUES values (keep_set_bound) or where a way has
    # none (keep_set_unknown); on an exit, it is narrowed under the guards
    # of every exit to the same place (keep_set_both_exits); the flags'
    # thunk, rebuilt at a merge, has no set (keep_set_flags).
    "set-first": [("propagate",
                   "ns = None if old is None or vs is None else old | vs",
                   "ns = None if old is None or vs is None else old")],
    "set-truncate": [("propagate",
                      ("                if ns is not None and len(ns) > VALUES:\n"
                       "                    ns = None\n"),
                      ("                if ns is not None and len(ns) > VALUES:\n"
                       "                    ns = frozenset(sorted(ns)[:VALUES])\n"))],
    "set-unknown": [("propagate",
                     "ns = None if old is None or vs is None else old | vs",
                     ("ns = old if vs is None else (\n"
                      "                    None if old is None else old | vs)"))],
    "set-one-guard": [("propagate",
                       "c = gs[0] if len(gs) == 1 else claripy.Or(*gs)",
                       "c = gs[-1]")],
    "thunk-sets": [("propagate",
                    ("            if r.name in THUNK:\n"
                     "                vs = None\n"),
                    "")],
    # The path prover takes an edge that two exits of a block take (a
    # branch to the next instruction) under either guard
    # (keep_set_both_exits): as it was, the last exit's alone.
    "paths-one-exit": [("paths",
                        ("            if len(to) > 1:\n"
                         "                raise Unknown(\"two exits to one block\")\n"),
                        "")],
    # The bytes read on every way since the last call (propagate.read,
    # libdeflat.so): the union of the ways' lists (keep_thread_read_one_way),
    # a list kept across a call (keep_thread_read_call), a load of more
    # bytes than were read (keep_thread_read_wider) or of bytes before them
    # (keep_thread_read_below), a guarded load taken as run
    # (keep_thread_read_masked, x86-64: vmaskmovps), and an offset from the
    # read taken as 0 where the solver does not show it is one
    # (keep_thread_read_scaled).
    "read-union": [("propagate",
                    "read = {k: v for k, v in self.read[node.addr].items() if k in read}",
                    "read = {**self.read[node.addr], **read}")],
    "read-call": [("propagate",
                   "out[\"call\"] = (*self._out(s), self._callee(n, s))",
                   ("out[\"call\"] = (*self._out(s), self._callee(n, s))\n"
                    "                        reads[\"call\"] = s.globals.get(\"read\", {})")),
                  ("propagate", "sets, read = None, None",
                   "sets, read = None, reads.get(\"call\")")],
    "read-size": [("propagate", "if 0 <= off and off + n <= m:",
                   "if 0 <= off:")],
    "read-below": [("propagate", "if 0 <= off and off + n <= m:",
                    "if off + n <= m:")],
    "read-guard": [("propagate",
                    ("    if cond is not None and not (cond.concrete and cond.is_true()):\n"
                     "        return\n"),
                    "")],
    "read-offset-unproven": [("propagate",
                              "got = solutions(new_solver(), address - a, 2)",
                              "got = [0]")],
    # A load of bytes the program cannot write gives their one symbol
    # (jumps.StaticMemory.fixed, libedges.so): not one of bytes in a
    # writable segment (keep_rom_writable), and one named by their address
    # (keep_rom_other).
    "rom-writable": [("jumps",
                      "        if (seg is None or seg.is_writable\n",
                      "        if (seg is None\n")],
    "rom-address": [("jumps", 'f"rom_{a:x}_{n}"', 'f"rom_{n}"')],
    # A register byte the threaded jump's walk writes is no change where it
    # holds the value it holds at the jump, for every execution
    # (keep_thread_same_other); a byte that an earlier rewrite of the pass
    # may have left changed is not known there (keep_thread_same_dead):
    # one by a jump (keep_thread_same_dead), by any other rewrite (a
    # select: keep_thread_same_select), and on from where it goes, past a
    # call (keep_thread_same_call).
    "same-any": [("deflat", "            vn = st.registers.load(r.name)\n",
                  "            vn = vo\n")],
    "same-dead": [("deflat",
                   "            units = dead.get(r.name, frozenset()) & dirty\n",
                   "            units = frozenset()\n")],
    "same-skip-jump": [("deflat",
                        "        self._record(slot.address, code, (to,), "
                        "found.changed)\n",
                        "        self._record(slot.address, code, (to,), "
                        "frozenset())\n")],
    "same-skip-other": [("deflat",
                         "        units = self._gpr_units if skips is None "
                         "else skips & self._gpr_units\n",
                         "        units = frozenset() if skips is None "
                         "else skips & self._gpr_units\n")],
    "same-taint-flow": [("deflat",
                         "            work.extend((b, d) for b in nxt)\n",
                         "")],
    "same-taint-call": [("deflat",
                         "            if kind in (\"return\", \"tail\"):\n",
                         "            if kind in (\"return\", \"tail\", "
                         "\"call\"):\n")],
    # A load that may fault, past which a jump is rewritten, is made by a
    # copy of its instruction in the new code: from the same address
    # (keep_thread_copy_address), and only where it runs on every way the
    # new code goes, before the walk forks (keep_thread_copy_side).
    "copy-address": [("deflat", "if n != m or may_hold(solver, a != b):",
                      "if n != m:")],
    "copy-side": [("deflat",
                   "                    # A load on one side only is not "
                   "copied.\n"
                   "                    s.globals[\"copy\"] = False\n",
                   "")],
    # A later pass keeps the roots of the pass before (keep_root_later):
    # code outside the file still enters a block no edge goes to, though
    # such a block is no new root.
    "roots-before": [("bcf",
                      "                      or (before is not None and n.addr in before)\n",
                      "")],
    "thread-slot-edges": [("deflat",
                           ("                elif kind not in (\"Ijk_Call\", "
                            "\"Ijk_Ret\"):\n"),
                           "                elif False:\n")],
    # A store after an instruction that may trap (keep_thread_slot_trap),
    # counted as made.
    "thread-slot-trap": [("deflat",
                          "        if exits and self._may_exit(node, addrs):\n",
                          "        if False:\n")],
    # The assumption on standard C functions (libassume.so): a function
    # that copies memory, given an address in the frame while a slot holds
    # one; a slot that holds one, dropped, kept with its value, or every
    # slot kept; the result of a function of RETURNS; the stack arguments
    # of a variadic function; the functions of KEEPS and of MAKES taken
    # as under it; a call given an address in the frame, for the
    # threading.
    "libc-copies": [("stack",
                     "        if passed and kept and name in COPIES:\n",
                     "        if False:\n")],
    "libc-drop-derived": [("stack",
                           ("        after = {k: self.phi_symbol(\"fld_\", "
                            "site, k, v.size())\n"
                            "                 for k, v in kept.items()}\n"),
                           "        after = {}\n")],
    "libc-keep-derived": [("stack",
                           ("        after = {k: self.phi_symbol(\"fld_\", "
                            "site, k, v.size())\n"
                            "                 for k, v in kept.items()}\n"),
                           "        after = kept\n")],
    "libc-keep-slots": [("stack",
                         ("        after = {k: self.phi_symbol(\"fld_\", "
                          "site, k, v.size())\n"
                          "                 for k, v in kept.items()}\n"),
                         "        after = dict(slots)\n")],
    "libc-returns": [("stack",
                      ("        return False, after, passed and name in "
                       "RETURNS, passed\n"),
                      "        return False, after, False, passed\n")],
    "libc-stack-args": [("stack",
                         ("        passed = (any(self.derived(values[r]) for "
                          "r in regs)\n"
                          "                  or (stack and bool(kept)))\n"),
                         ("        passed = any(self.derived(values[r]) for "
                          "r in regs)\n"))],
    "libc-keeps": [("libc", "            and f.name not in KEEPS | MAKES}",
                    "            and f.name not in MAKES}")],
    "libc-makes": [("libc", "            and f.name not in KEEPS | MAKES}",
                    "            and f.name not in KEEPS}")],
    "thread-slot-passed": [("deflat",
                            ("        if pending and passed:\n"
                             "            return \"passed to a call\"\n"),
                            ("        if False:\n"
                             "            return \"passed to a call\"\n"))],
    "thread-unprovable": [("deflat",
                           ("                    or node.addr not in g.live "
                            "or g.unprovable(node)\n"),
                           "                    or node.addr not in g.live\n")],
    # The rewrite of an indirect jump (libindirect.so): a branch whose
    # condition is not the jump's choice (keep_thread_ind_cond), a unit
    # live where the jump goes left with another value
    # (keep_thread_ind_live), other stores (keep_thread_ind_store), a load
    # that may fault dropped (keep_thread_ind_fault).
    "ind-any-branch": [("deflat",
                        "                if self._equivalent(solver, g, c):\n",
                        "                if True:\n"),
                       ("deflat",
                        ("            if not self._equivalent(solver, "
                         "guard.get(t, claripy.false()), c):\n"),
                        "            if False:\n")],
    "ind-live-ignored": [("deflat",
                          "            if units and lv.live(t, frozenset(units)):\n",
                          "            if False:\n")],
    "ind-stores-ignored": [("deflat",
                            ("            a, b = old.globals[\"stores\"], "
                             "s.globals[\"stores\"]\n"),
                            "            a, b = (), ()\n")],
    "ind-drop-faulting": [("deflat", "        drop -= unsafe\n", "")],
    # Forks (deflat.py, rewrite_fork; libdeflat.so): a compare of the
    # function copied whatever its flags say (keep_fork_compare; the
    # check in _compare_codes only sorts out codes before the full one,
    # _indirect_same, so both go), the
    # register bytes and flags dead where the block starts, and not
    # written before the new code, taken to hold the propagation's values
    # (keep_fork_dead: a fork of the same pass skips a write; the forks of
    # a function wait only for its other threads), the nops after a jump
    # taken as room though code may enter them (keep_fork_padding, x86-64:
    # both checks go, as rewrite_fork checks all of its room again and
    # _padding_end only keeps the room short of such nops), the platform
    # register
    # taken as not kept by a function that reads the value it was entered
    # with (keep_flat_x18, ARM64).
    "fork-compare-any": [("deflat",
                          ("                            and self._equivalent("
                           "solver, taken[0],\n"
                           "                                                 "
                           "conds[to])):\n"),
                          "                            and True):\n"),
                         ("deflat",
                          ("            if not self._equivalent(solver, "
                           "guard.get(t, claripy.false()), c):\n"),
                          "            if False:\n")],
    "fork-dead-known": [("deflat",
                         "        st = self._unknown_dead(st, node, p)\n",
                         "")],
    "fork-padding-entered": [("deflat",
                              ("        if nxt <= end or nxt - end > 64 or "
                               "self._entered(end - 1, nxt):\n"),
                              "        if nxt <= end or nxt - end > 64:\n"),
                             ("deflat",
                              "            if self._entered(p, end):\n",
                              ("            if self._entered(p, end if jump "
                               "is None\n"
                               "                             else "
                               "jump.address + jump.size):\n"))],
    "platform-free": [("deflat",
                       ("        return node.addr not in "
                        "self._reads_platform\n"),
                       "        return True\n")],
    # Relations between registers (relations.py; libdeflat.so): at a
    # merge, those of the first way in kept rather than those every way
    # has (keep_flat_relation_merge), one kept past a block that writes a
    # register it reads (the same case), relations kept past a call
    # (keep_flat_relation_call).
    "rel-merge": [("relations",
                   ("                    new = {r: e for r, e in cur.items()\n"
                    "                           if r in inc and same(inc[r], "
                    "e)}\n"),
                   "                    new = cur\n")],
    "rel-written": [("relations",
                     ("               if r not in written\n"
                      "               and not any(v[len(PREFIX):] in written "
                      "for v in e.variables\n"
                      "                           if v.startswith(PREFIX))}\n"),
                     "               if r not in written}\n")],
    "rel-call": [("relations",
                  ("                if kind != \"Ijk_Boring\" or effs is "
                   "None:\n"),
                  ("                if (kind not in (\"Ijk_Boring\", "
                   "\"Ijk_FakeRet\")\n"
                   "                        or effs is None):\n")),
                 ("relations",
                  ("                    eff = effs.get(m.addr) or "
                   "effs.get(\"jump\")\n"),
                  ("                    eff = (effs.get(m.addr) or "
                   "effs.get(\"jump\")\n"
                   "                           or effs.get(\"call\"))\n"))],
    # A file loaded anywhere taken to be at 0, where angr loads it
    # (libbase.so): an address made from the code's own compared with a
    # constant (keep_addr_cmp), a jump to a constant (keep_addr_jump), a
    # load from one (keep_addr_load).
    "base-zero": [("common",
                   ("        if getattr(proj.loader.main_object, \"pic\", "
                    "True):\n"),
                   "        if False:\n")],
    # Indirect jumps found by VEX's target alone: one to a constant it
    # folds is taken for a direct jump (keep_addr_jump).
    "jump-folded-direct": [("jumps",
                            ("        if (isinstance(vex.next, "
                             "pyvex.expr.Const)\n"
                             "                and not (insns and "
                             "arch.is_jump_register(insns[-1].insn))):\n"),
                            ("        if isinstance(vex.next, "
                             "pyvex.expr.Const):\n"))],
    # A solver query out of time taken to be unsatisfiable: a side that
    # only factoring shows may run is taken never to
    # (keep_timeout_branch, keep_timeout_select).
    "timeout-proves": [("common",
                        ("    except claripy.errors."
                         "ClaripySolverInterruptError:\n"
                         "        return True\n"),
                        ("    except claripy.errors."
                         "ClaripySolverInterruptError:\n"
                         "        return False\n"))],
    # Precision, not soundness (each shows as an opaque_* patch lost): the edges
    # of the jumps listed after a propagation not added before any jump is given
    # up (and so no roots found fewer before it: without that, the flag of the
    # check before stays set, and the loop does not end).
    "jump-resolve-early": [("bcf",
                            "        if graph.resolve(paths.targets, "
                            "final=False):\n"
                            "            paths.cache.clear()\n"
                            '            log("indirect jumps listed; '
                            'propagating again")\n'
                            "            continue\n",
                            "        graph.fewer_roots = False\n")],
    # Targets that grow with no new edge (a CFG built again has them) not looked
    # at again: a start that only listed jumps lead to stays a root.
    "jump-targets-grow": [("bcf",
                           "            ts = self.targets.get(a, frozenset()) "
                           "| found\n"
                           "            if ts != self.targets.get(a):\n"
                           "                # Even with no new edge (a CFG "
                           "built again has them): a\n"
                           "                # start that only listed jumps "
                           "lead to is a case, not a\n"
                           "                # root (_cases).\n"
                           "                self.targets[a] = ts\n"
                           "                listed = True\n",
                           "            self.targets[a] = self.targets.get(a, "
                           "frozenset()) | found\n")],
    # Private tables: a run that an exported symbol covers taken as a candidate
    # (keep_table_exported).
    "tab-exported": [("private",
                      "        if not exported:\n",
                      "        if True:\n")],
    # Private tables: a run's object only the run, not the symbols that cover it
    # (keep_table_struct).
    "tab-symbol-cover": [("private",
                          "                lo, hi = min(lo, s.rebased_addr), "
                          "max(hi, end)\n",
                          "                pass\n")],
    # Private tables: a relocation that points into a candidate ignored
    # (keep_table_reloc).
    "tab-reloc": [("private",
                   ("    for at, v in relocation_values(proj):\n"
                    "        for i in c.at(v, exact=True):\n"),
                   ("    for at, v in ():\n"
                    "        for i in c.at(v, exact=True):\n"))],
    # Private tables: no address just past an object taken to reach it
    # (keep_table_store_end).
    "tab-one-past-end": [("private",
                          "                         if lo <= c < hi or (c == "
                          "hi and not (\n",
                          "                         if lo <= c < hi or (False "
                          "and not (\n")],
    # Private tables: a store at a constant address into a slot ignored
    # (keep_table_store).
    "tab-store-exact": [("private",
                         '                self.drop(hit, f"stored into at '
                         '{insn:#x}")\n',
                         "                pass\n")],
    # Private tables: a store through an address that may be in a table ignored
    # (keep_table_store_index, keep_table_struct and the stale cases).
    "tab-store-tainted": [("private",
                           '                self.drop(self.tables_of(a), '
                           'f"may be stored into at "\n'
                           '                                             '
                           'f"{insn:#x}")\n',
                           "                pass\n")],
    # Private tables: a table's address stored outside a frame slot ignored
    # (keep_table_stored).
    "tab-stored-elsewhere": [("private",
                              '                self.drop(dt, f"its address is '
                              'stored at {insn:#x}")\n',
                              "                pass\n")],
    # Private tables: a frame byte not written read as no address
    # (keep_table_uninit).
    "tab-stale-read": [("private",
                        "        got = [slots.get((frame, off + k), (STALE, "
                        "None, None))\n",
                        "        got = [slots.get((frame, off + k), (CLEAN, "
                        "None, None))\n")],
    # Private tables: a frame byte written on one way into a block only read as
    # what that way wrote (keep_table_one_way).
    "tab-stale-merge": [("private",
                         "                    va = a[0] if a else STALE\n"
                         "                    vb = b[0] if b else STALE\n",
                         "                    va = a[0] if a else CLEAN\n"
                         "                    vb = b[0] if b else CLEAN\n")],
    # Private tables: a store under a condition taken as made.
    "tab-store-sure": [("private",
                        "                    if not sure:\n"
                        "                        new = (self.join(d, old[0]), "
                        "None, None)\n",
                        "")],
    # Private tables: the slots below the stack pointer kept past a call
    # (keep_table_below).
    "tab-below-call": [("private",
                        "                sl = {k: v for k, v in sl.items()\n"
                        '                      if sp[0] == "sp" and not (k[0] '
                        '== sp[1]\n'
                        "                                                and "
                        "k[1] < sp[2])}\n",
                        "")],
    # Private tables: a load from a frame at an offset not known read as no
    # address (keep_table_any_slot).
    "tab-load-any-slot": [("private",
                           '                v = self.all_slots(s.globals["slots"])\n',
                           "                v = CLEAN\n")],
    # Private tables: a function's stack arguments read as no address
    # (keep_table_stack_arg).
    "tab-outgoing": [("private",
                      "                t |= self.outgoing.get((c, j), NONE)\n",
                      "                pass\n")],
    # Private tables: a stack argument past the caller's frame read as its slots
    # only (keep_table_past_caller).
    "tab-past-caller": [("private",
                         "                if k + n > depth:  # past the "
                         "caller's frame\n",
                         "                if False:\n")],
    # Private tables: a stack argument the caller did not write read as no
    # address (keep_table_stale_arg).
    "tab-stale-arg": [("private",
                       "                if any(j not in written for j in "
                       "range(k, min(k + n, depth))):\n",
                       "                if False:\n")],
    # Private tables: a callee of a call with the stack pointer not known taken
    # to read only what callers with a known one pass (keep_table_loose).
    "tab-loose-callee": [("private",
                          "            if c in self.loose_callees:\n",
                          "            if False:\n")],
    # Private tables: the slots of a frame at a call whose stack pointer is not
    # known left out of its stack arguments (keep_table_loose_out).
    "tab-loose-slots": [("private",
                         "        return frozenset(self.at_calls).union(*[\n"
                         "            self.tables_of(v) for v, _, _ in "
                         "slots.values()])\n",
                         "        return frozenset(self.at_calls)\n")],
    # Private tables: the callers of a function that jumps to a callee not taken
    # as the callee's.
    "tab-tail-callers": [("private",
                          "            for g in self.tails.get(todo.pop(), "
                          "()):\n",
                          "            for g in ():\n")],
    # Private tables: registers a call may read ignored (keep_table_call).
    "tab-call-reads": [("private",
                        '                    args, what = self.reads, "a '
                        'call"\n',
                        '                    args, what = set(), "a call"\n')],
    # Private tables: registers a system call reads ignored (keep_table_syscall).
    "tab-syscall-reads": [("private",
                           '                    args, what = '
                           'self.syscall_args, "a system call"\n',
                           '                    args, what = set(), "a system '
                           'call"\n')],
    # Private tables: registers x86-64's int 0x80 reads ignored
    # (keep_table_int80).
    "tab-int80-reads": [("private",
                         '                    args, what = set(r) - '
                         '{self.sp}, "a system call"\n',
                         '                    args, what = set(), "a system '
                         'call"\n')],
    # Private tables: a frame's address passed to a call not taken to get out
    # (keep_table_frame).
    "tab-call-escape": [("private",
                         "                for a in args:\n"
                         "                    if self.stack_of(r.get(a, "
                         "CLEAN)):\n"
                         "                        self.escape_frame(r[a])\n",
                         "")],
    # Private tables: a table's address in the stack pointer at a call ignored
    # (keep_table_sp).
    "tab-sp-at-call": [("private",
                        "                self.drop(self.tables_of(r[self.sp]),\n",
                        "                self.drop(NONE,\n")],
    # Private tables: what a call passes on the stack to a callee not analysed
    # ignored (keep_table_stack_out).
    "tab-stack-out": [("private",
                       '            self.drop(area, f"passed on the stack to '
                       'a call at {last:#x} "\n',
                       '            self.drop(NONE, f"passed on the stack to '
                       'a call at {last:#x} "\n')],
    # Private tables: registers at a call whose target is not known ignored
    # (keep_table_call_pointer).
    "tab-call-pointer": [("private",
                          "                    self.drop(self.tainted(r, "
                          "{}),\n"
                          '                              f"live at a call at '
                          '{last:#x} whose target is "\n'
                          '                              "not known")\n',
                          "")],
    # Private tables: landing pads ignored (keep_table_saved,
    # keep_table_pad_frame).
    "tab-landing-pads": [("private",
                          '        with open(proj.loader.main_object.binary, '
                          '"rb") as f:\n',
                          "        return False\n"
                          '        with open(proj.loader.main_object.binary, '
                          '"rb") as f:\n')],
    # Private tables: callee-saved registers live at a call that may throw
    # ignored (keep_table_saved).
    "tab-pad-registers": [("private",
                           "                    self.drop(self.tainted(\n"
                           "                        after, {}, "
                           "set(self.arch.callee_saved) - {self.sp}),\n"
                           "                        why)\n",
                           "")],
    # Private tables: the frame at a call that may throw ignored
    # (keep_table_pad_frame).
    "tab-pad-frame": [("private",
                       "                    self.drop(self.area(r, sl), why)\n",
                       "")],
    # Private tables: a call to code not analysed followed as if analysed
    # (keep_table_call_undecoded).
    "tab-call-not-analysed": [("private",
                               '                        self.leave(r, sl, '
                               'f"live at a call at {last:#x} to "\n',
                               '                        (lambda *a: None)(r, '
                               'sl, f"live at a call at {last:#x} to "\n')],
    # Private tables: a call whose callee returns elsewhere taken to return after
    # it (keep_table_moved).
    "tab-moved": [("private",
                   "                if last in moved_calls:\n",
                   "                if False:\n")],
    # Private tables: a call whose return is not analysed ignored.
    "tab-return-not-analysed": [("private",
                                 '                    self.leave(after, sl, '
                                 'f"live at a call at {last:#x} "\n',
                                 '                    (lambda *a: '
                                 'None)(after, sl, f"live at a call at '
                                 '{last:#x} "\n')],
    # Private tables: registers a caller may read after a return ignored
    # (keep_table_returned).
    "tab-results": [("private",
                     "                self.drop(self.tainted(r, sl, "
                     "set(self.results)),\n",
                     "                self.drop(NONE,\n")],
    # Private tables: traps ignored (keep_table_trap, keep_table_undecoded and
    # the inherited cases).
    "tab-trap": [("private",
                  '                self.leave(r, sl, f"live at a trap at '
                  '{last:#x} ({kind})")\n',
                  '                (lambda *a: None)(r, sl, f"live at a trap '
                  'at {last:#x} ({kind})")\n')],
    # Private tables: a jump whose targets are not listed ignored
    # (keep_table_jumped).
    "tab-unlisted": [("private",
                      '                self.leave(r, sl, f"live at a jump at '
                      '{last:#x} whose "\n',
                      '                (lambda *a: None)(r, sl, f"live at a '
                      'jump at {last:#x} whose "\n')],
    # Private tables: registers a tail call may read ignored
    # (keep_table_tail_call).
    "tab-tail-call": [("private",
                       "                    self.drop(self.tainted(r, sl, "
                       "set(self.reads)),\n"
                       '                              f"passed to a tail call '
                       'at {last:#x}")\n',
                       "")],
    # Private tables: a jump to code not analysed ignored
    # (keep_table_to_undecoded).
    "tab-jump-not-analysed": [("private",
                               '                    self.leave(r, sl, f"live '
                               'at a jump at {last:#x} to code "\n',
                               '                    (lambda *a: None)(r, sl, '
                               'f"live at a jump at {last:#x} to code "\n')],
    # Private tables: a frame left at a way out not taken to get out
    # (keep_table_trap_frame).
    "tab-leave-escape": [("private",
                          "            if self.stack_of(v):\n"
                          "                self.escape_frame(v)\n",
                          "            pass\n")],
    # Private tables: what a frame whose addresses get out held kept
    # (keep_table_frame, keep_table_trap_frame).
    "tab-frame-escape": [("private",
                          "        for f in self.escaped:\n",
                          "        for f in ():\n")],
    # Private tables: tables callers leave in a function's registers not there at
    # its start (keep_table_trap_callee, keep_table_trap_tail,
    # keep_table_trap_later).
    "tab-inherited": [("private",
                       '                    regs[INHERITED] = ("t", '
                       'self.inherited.get(n.addr, NONE),\n'
                       "                                       False)\n",
                       "")],
    # Private tables: what a call leaves in the callee's registers ignored
    # (keep_table_trap_callee, keep_table_trap_later).
    "tab-inherit-call": [("private",
                          "                    self.inherit(s.regs.pc.concrete_value, r)\n",
                          "                    pass\n")],
    # Private tables: what a tail call leaves in the callee's registers ignored
    # (keep_table_trap_tail).
    "tab-inherit-tail": [("private",
                          "                        self.inherit(d, r)\n",
                          "")],
    # Private tables: what callers left in a function's registers dropped at a
    # call it makes (keep_table_trap_later).
    "tab-inherited-call": [("private",
                            "                             or k == INHERITED "
                            "else CLEAN)\n",
                            "                             else CLEAN)\n")],
    # Private tables: a block angr cannot run ignored.
    "tab-not-run": [("private",
                     "                    self.drop(self.tainted(regs, "
                     "slots),\n"
                     '                              f"in a block angr cannot '
                     'run, {addr:#x}")\n',
                     "")],
    # Private tables: a function's frame pointer at its start taken as no frame's
    # address.
    "tab-root-fp": [("private",
                     '                    regs[self.fp] = ("t", NONE, True)  '
                     '# the caller\'s\n',
                     "")],
    # Private tables: callee-saved registers at code entered in a way the graph
    # does not show taken as no frame's address.
    "tab-root-saved": [("private",
                        '                    regs = {r.name: (("t", NONE, '
                        'True)\n',
                        "                    regs = {r.name: (CLEAN\n")],
    # Private tables: ARM64: adrp and adr in code not analysed ignored
    # (keep_table_hidden).
    "tab-scan-arm": [("private",
                      "                for i in hit:\n",
                      "                for i in ():\n")],
    # Private tables: x86-64: offsets from an instruction's end in code not
    # analysed ignored (keep_table_hidden).
    "tab-scan-x86": [("private",
                      "                        if t.lo <= t_addr <= t.hi:\n",
                      "                        if False:\n")],
    # Private tables: a load from a table returns no entries, so none
    # leaves the code (keep_table_entry_call).
    "tab-entries": [("private",
                     "                v = (\"t\", self.tables_of(v) | "
                     "{-1 - i for i in read},\n",
                     "                v = (\"t\", self.tables_of(v),\n")],
    # What the file fixes (jumps.StaticMemory, written): bytes the
    # dynamic linker writes with no relocation taken as the file has them
    # (keep_data_dynamic, keep_data_pltgot), a copy relocation taken to
    # write 8 bytes (keep_data_copy in data_exec), and any bytes read as
    # the file has them (keep_data_store, keep_data_dynamic).
    "written-runtime": [("jumps",
                         "    runtime = runtime_written(obj.binary)\n",
                         "    runtime = []\n")],
    "written-copy": [("jumps",
                      "            n = max(n, r.symbol.size or 0)\n",
                      "            pass\n")],
    "memory-any": [("jumps",
                    "        if not self._private(a, n) and (\n",
                    "        if False and (\n")],
    # Private data: a store at a constant address into the object seen
    # only where it writes a slot, as for a table (keep_data_store); an
    # object that a relocation writes (keep_data_reloc) or that an
    # exported symbol names (keep_data_exported) taken as a candidate;
    # candidates in a file linked where it runs (keep_data_store and
    # keep_data_index in data_exec).
    "data-store-slots": [("private",
                          "                if any(t.data and a[1] < t.hi "
                          "and t.lo < a[1] + n\n",
                          "                if any(False and a[1] < t.hi "
                          "and t.lo < a[1] + n\n")],
    "data-relocated": [("private",
                        "        return not any(a < hi and lo < b for a, b "
                        "in written + exported)\n",
                        "        return not any(a < hi and lo < b for a, b "
                        "in exported)\n")],
    "data-exported": [("private",
                       "        return not any(a < hi and lo < b for a, b "
                       "in written + exported)\n",
                       "        return not any(a < hi and lo < b for a, b "
                       "in written)\n")],
    "data-pic": [("private",
                  "    if not getattr(obj, \"pic\", False):\n"
                  "        return []\n", "")],
    # Counters (Check.kept_bits): every bit of a byte a store writes kept
    # (keep_counter_high, _odd, _unknown, _chain, _init, _exported); the
    # bits of each byte of a store taken from its value's first byte
    # (keep_counter_wide); a load of bytes outside the objects of data
    # reading the file's (keep_counter_exported); the file's bits taken
    # as 0 (keep_counter_init); the graph not settled again with the
    # bits the check keeps (keep_counter_high); the provers reading an
    # object that keeps some bits as the file holds all of them
    # (keep_counter_high, keep_counter_wide); every load of a byte that
    # keeps some bits reading the same symbol (keep_counter_twice).
    "counter-all-bits": [("private",
                          "        if not may_hold(solver, byte & mask != "
                          "init & mask):\n            return mask\n",
                          "        return mask\n")],
    "counter-byte-offset": [("private",
                             "self._same_bits(data[8 * k + 7:8 * k], "
                             "init(b), m)",
                             "self._same_bits(data[7:0], init(b), m)")],
    "counter-loads-any": [("private",
                           "                if owner(b) is None:\n"
                           "                    continue\n"
                           "                m = masks.get(b, 0xff)\n",
                           "                m = masks.get(b, 0xff)\n")],
    "counter-init-zero": [("private",
                           "            return memory.load(b, 1)[0]\n",
                           "            return 0\n")],
    "counter-settle": [("bcf",
                        "        fewer = {i: b for i, b in bits.items()\n"
                        "                 if i not in bad and b != "
                        "tables[i].bits}\n",
                        "        fewer = {}\n")],
    "counter-reads-all": [("jumps",
                           "        if kept is not None and kept[0] != "
                           "(1 << (8 * n)) - 1:\n            return None\n",
                           "")],
    "counter-one-symbol": [("jumps",
                            "claripy.BVS(f\"kept_{a:x}\", n * 8)",
                            "claripy.BVS(f\"kept_{a:x}\", n * 8, "
                            "explicit_name=True)")],
    # Known bits across blocks (bits.py): the propagation keeps those of
    # the first way into a block, not those every way holds; follows
    # them through the flags' thunk, which a merge rebuilds; reads a load
    # of a counter as the file holds all of its bits.
    "bits-first-way": [("propagate",
                        "kb = kbits.join(cur_bits.get(r.name, kbits.NONE), "
                        "kb)",
                        "kb = cur_bits.get(r.name, kbits.NONE)")],
    "bits-thunk": [("propagate",
                    "kb = (kbits.NONE if v is TOP or r.name in THUNK",
                    "kb = (kbits.NONE if v is TOP")],
    # A sum that holds a term twice is twice that term (x + x, bits.py):
    # any two terms taken as the same, or every term on its own.
    "bits-add-same": [("bits", "            if same(t[0], x):",
                       "            if True:")],
    # Each term of a sum on its own (a rule of precision).
    "bits-add-terms": [("bits", "            for x, c in _terms(args):",
                        "            for x, c in [(x, 1) for x in args]:")],
    # angr's references that are only numbers (bcf.numbers): one whose
    # block makes the load base plus it (keep_counter_made); one that no
    # instruction holds as an immediate, a displacement or a shifted
    # immediate added to a base made before (keep_counter_disp); and, a
    # rule of precision, every reference kept (opaque_counter_number).
    "numbers-made": [("bcf",
                      "            if insn is None or not immediate(insn, t) "
                      "or t in m[0]:",
                      "            if insn is None or not immediate(insn, t):"
                      )],
    "numbers-immediate": [("bcf",
                           "            if insn is None or not "
                           "immediate(insn, t) or t in m[0]:",
                           "            if insn is None or t in m[0]:")],
    "numbers-none": [("bcf", "    return {t for t in targets if number(t)}",
                      "    return set()")],
    "bits-load-all": [("jumps",
                       "        return kept if kept is not None and kept[0] "
                       "else None\n",
                       "        return None if kept is None else (\n"
                       "            (1 << (8 * n)) - 1, int.from_bytes(\n"
                       "                self.proj.loader.memory.load(a, n), "
                       "\"little\"))\n")],
    # The check of the stores: the bits of the first way into a block;
    # every register kept across a call; a block entered from outside
    # the file known from the ways the graph shows.
    "check-bits-first-way": [("private",
                              "                if cur is not None:\n"
                              "                    out = {",
                              "                if cur is not None:\n"
                              "                    continue\n"
                              "                    out = {")],
    "check-bits-call": [("private",
                         "self._flow(node, ret, s, self.arch.callee_saved)",
                         "self._flow(node, ret, s)")],
    "check-bits-roots": [("private",
                          "        entry = {a: {} for a in roots}\n"
                          "        work = list(roots)\n",
                          "        entered = {d for fl in self.flows.values()"
                          " for d, _, _ in fl}\n"
                          "        entry = {a: {} for a in roots\n"
                          "                 if a not in entered}\n"
                          "        work = list(entry)\n")],
    # Code that the graph shows no way into (Check._entered): a landing
    # pad entered by its ways only, in the check's values
    # (keep_counter_pad: the constant 2) and in its bits; the unwinder
    # taken to resume a function whose LSDA is not read only at no pad
    # (keep_counter_lsda); a store past a reference into the middle of
    # its block storing what the block computed (keep_counter_inside);
    # the block after such a block entered by its ways only, in the
    # values and in the bits (keep_counter_next).
    "check-entered-values": [("private",
                              "n.addr not in g.roots and n.addr not in "
                              "self.entered_roots",
                              "n.addr not in g.roots")],
    "check-bits-entered": [("private",
                            "        roots = self.root_blocks | "
                            "self.entered_roots | self.after_inside\n",
                            "        roots = self.root_blocks | "
                            "self.after_inside\n")],
    "check-bits-lsda": [("private",
                         "        pads, ranges = unwinder_entries(self.proj)\n",
                         "        pads, ranges = unwinder_entries(self.proj)"
                         "[0], []\n")],
    "check-bits-inside": [("private",
                           "if self.inside.get(block, insn + 1) <= insn:",
                           "if False:")],
    "check-after-inside-values": [("private",
                                   "\n                        and n.addr not "
                                   "in self.after_inside)",
                                   ")")],
    "check-bits-after-inside": [("private",
                                 "self.entered_roots | self.after_inside\n",
                                 "self.entered_roots\n")],
    # Ways that the bits kept make impossible (Check.register_bits): taken
    # where the bits do not decide their guard (keep_counter_maybe); a
    # store that no way reaches skipped before a reference into its
    # block (keep_counter_within); and, a rule of precision, every way
    # taken (opaque_counter_side kept).
    "check-guard-undecided": [("private",
                               "if guard is not None and k.boolean(guard) "
                               "is False:",
                               "if guard is not None and k.boolean(guard) "
                               "is not True:")],
    "check-unreached-first": [("private",
                               "                if self.inside.get(block, "
                               "insn + 1) <= insn:\n"
                               "                    data = claripy.BVS("
                               "\"inside\", n * 8)\n"
                               "                elif block not in regs:\n"
                               "                    continue\n",
                               "                if block not in regs:\n"
                               "                    continue\n"
                               "                if self.inside.get(block, "
                               "insn + 1) <= insn:\n"
                               "                    data = claripy.BVS("
                               "\"inside\", n * 8)\n")],
    "check-every-way": [("private",
                         "if guard is not None and k.boolean(guard) "
                         "is False:",
                         "if False:")],
    # Private data: in a pass after another, the code that the patches
    # before cut off scanned as code not analysed (a rule of precision:
    # opaque_counter_later not patched).
    "check-cut-off": [("private",
                       "    analysed = c.analysed | c.cut_off()\n",
                       "    analysed = c.analysed\n")],
    # Private data: in a pass after another, the code that the check of
    # the pass before ran left out of the scan even where a block that a
    # way reaches now holds it.
    "check-cut-off-reached": [("private",
                               "            if i < 0 or far[i] <= a:\n",
                               "            if True:\n")],
    # Private tables: targets of a quiet table that code outside may enter
    # taken as entered by its jumps only, where another relocation points
    # to them (keep_table_entry_reloc), angr saw code refer to them
    # (keep_table_entry_adr), code not analysed may make their address
    # (keep_table_entry_unanalysed) or jump to them
    # (keep_table_entry_branch), or the unwinder may resume at a landing
    # pad (keep_table_entry_pad in libtables_pads.so).
    "tab-target-reloc": [("private",
                          "        if v in quiet and at not in slots:\n",
                          "        if False:\n")],
    "tab-target-xref": [("private",
                         "            if x.ins_addr is not None and "
                         "x.ins_addr not in loads:\n",
                         "            if False:\n")],
    "tab-target-made": [("private",
                         "    def hit(t, a):\n"
                         "        if t in targets and t not in out:\n",
                         "    def hit(t, a):\n"
                         "        if False:\n")],
    "tab-target-jump": [("private",
                         "    def go(t, a):\n"
                         "        if t in targets and t not in out:\n",
                         "    def go(t, a):\n"
                         "        if False:\n")],
    "tab-target-pads": [("private",
                         "    if quiet and landing_pads(proj):\n",
                         "    if False:\n")],
    # Every relocation that writes a code address not a reference
    # (Graph.referenced): angr misses some, into the middle of a function
    # (keep_jump_reloc_target).
    # Precision: the cases of jumps listed on a CFG built again with
    # their edges stay roots (so the propagation knows nothing there),
    # and, once they are no longer roots, the targets listed before are
    # computed again from paths that may stop earlier (cJSON's x86-64
    # build then lists the targets of several tables for one jump).
    "jump-cases-stale-roots": [("bcf",
                                "        if changed or listed:\n"
                                "            self._set_roots()\n",
                                "        if changed:\n"
                                "            self._set_roots()\n")],
    "jump-roots-clear-cache": [("bcf",
                                "            paths.forget_unproven()\n"
                                "            log(\"cases of listed jumps found; "
                                "propagating again\")\n",
                                "            paths.cache.clear()\n"
                                "            log(\"cases of listed jumps found; "
                                "propagating again\")\n")],
    "jump-reloc-roots": [("bcf",
                          "                           | set(cfg.kb.xrefs."
                          "xrefs_by_dst) | relocated)\n",
                          "                           | set(cfg.kb.xrefs."
                          "xrefs_by_dst))\n")],
    # Paths read the frame's slots (paths.py): stores on the path ignored,
    # slots below the stack pointer kept, slots kept past a call, the
    # frame not escaped at a call that is passed an address in it.
    "paths-frame-store": [("paths",
                           ("            st = blank_state(self.proj, "
                            "path[0].addr, values, load,\n"
                            "                             frames.store, "
                            "frames.below_sp)\n"),
                           ("            st = blank_state(self.proj, "
                            "path[0].addr, values, load,\n"
                            "                             None, "
                            "frames.below_sp)\n"))],
    "paths-frame-below-sp": [("paths",
                              ("                             frames.store, "
                               "frames.below_sp)\n"),
                              ("                             "
                               "frames.store)\n"))],
    "paths-call-slots": [("paths",
                          "            s.globals[\"slots\"] = {}\n", "")],
    "paths-call-escape": [("paths",
                           ("            s.globals[\"escaped\"] = (\n"
                            "                s.globals[\"escaped\"]\n"
                            "                or self.frames.call_escapes("
                            "values, s.globals[\"slots\"]))\n"), "")],
    # Precision: paths without the frame (opaque_paths_frame_slot lost).
    "paths-no-frames": [("paths",
                         ("        self.frames = copy.copy(prop.frames)\n"
                          "        self.frames.moved, self.frames.readers = "
                          "set(), {}\n"
                          "        self.frames.reading, self.frames.stale = "
                          "None, set()\n"),
                         "        self.frames = None\n")],
    # Precision, not soundness: the targets of quiet tables still taken as
    # entered from anywhere (opaque_table_entries is not patched).
    "tab-quiet-ignored": [("bcf",
                           "        self.referenced -= set(quiet)\n",
                           "")],
}


# keep_* functions with a branch that a pass after the first proves.
LATER = {"keep_stack_two_ways", "keep_stack_one_way_address",
         "keep_stack_sp_store", "keep_jump_mid_block",
         "keep_thread_same_dead", "keep_thread_same_call",
         "keep_thread_same_select", "keep_thread_read_one_way",
         "keep_thread_load_constant"}
# keep_* functions with selects that are constant (their branch is kept):
# not counted.
CONSTANT_SELECTS = {"keep_paths_guard_on_one_way"}
# Jumps of keep_* functions threaded or rewritten, checked by hand, by
# kind (tests/test_native.py, THREADS and thread_kind).
_READS = {"keep_thread_read_one_way": ["fork"],
          **{f"keep_thread_read_{k}": ["fork", "fork"]
             for k in ("call", "wider", "below", "scaled")}}
_THREADS = {**_READS, "keep_stack_two_ways": ["jump"],
            "keep_jump_mid_block": ["jump", "fork"],
            "keep_stack_sp_late_way": ["jump", "jump"],
            "keep_stack_sp_store": ["fork"],
            "keep_stack_sp_two_ways": ["fork"],
            "keep_stack_one_way_address": ["jump"],
            "keep_jump_table_chain": ["indirect"],
            "keep_jump_table_deep": ["indirect"],
            **{f"keep_thread_tail_{k}": ["fork"]
               for k in ("flags", "live", "store", "load")},
            "keep_flat_relation_merge": ["jump"],
            "keep_flat_relation_call": ["jump"],
            "keep_fork_dead": ["fork"],
            "keep_thread_same_dead": ["jump"],
            "keep_thread_same_call": ["jump"],
            "keep_thread_same_select": ["select", "jump"]}
# Jumps through kept tables of two entries, rewritten into a branch and a
# jump, and on ARM64 the cset that picks the entry (tests/test_native.py,
# ENTRY_THREADS).
_ENTRIES = ("keep_table_entry_adr", "keep_table_entry_branch",
            "keep_table_entry_call", "keep_table_entry_reloc",
            "keep_table_entry_unanalysed", "keep_table_entry_pad")
THREADS = {"AArch64": {**_THREADS, "keep_flat_x18": ["jump"],
                       "keep_edges_late": ["fork"],
                       **{f: ["indirect", "select"] for f in _ENTRIES}},
           "x86-64": {**_THREADS, "keep_stack_sp_offset": ["fork"],
                      "keep_thread_read_masked": ["fork", "fork"],
                      "keep_thread_load_constant": ["fork"],
                      **{f: ["indirect"] for f in _ENTRIES}}}


def thread_kind(p):
    """The kind of a record of report["threaded"], as tests/test_native.py
    names it."""
    if "kind" in p:
        return p["kind"]
    if "select" in p:
        return "tail"
    return "select" if "else" in p else "jump"


def run_one(name, lib, out):
    sys.path.insert(0, os.path.join(ROOT, "src"))
    from deopt.native import (
        arch,
        bcf,
        bits,
        common,
        deflat,
        jumps,
        libc,
        liveness,
        paths,
        private,
        propagate,
        relations,
        stack,
    )

    modules = {"libc": libc, "arch": arch, "common": common, "bits": bits,
               "jumps": jumps,
               "liveness": liveness,
               "stack": stack, "propagate": propagate, "paths": paths,
               "bcf": bcf, "relations": relations, "deflat": deflat,
               "private": private}
    srcs = {}
    for m in MUTATIONS[name]:
        if m[0] == "attr":
            continue
        mod, old, new = m
        if mod not in srcs:
            with open(modules[mod].__file__) as f:
                srcs[mod] = f.read()
        src = srcs[mod]
        if src.count(old) != 1:
            raise SystemExit(f"{name}: the code to mutate is not there: "
                             f"{old!r}")
        srcs[mod] = src.replace(old, new)
    # A module after a changed one takes names from it again.
    changed = [m for m in MODULES if m in srcs]
    for mod in MODULES[MODULES.index(changed[0]):] if changed else ():
        if mod not in srcs:
            with open(modules[mod].__file__) as f:
                srcs[mod] = f.read()
        exec(compile(srcs[mod], modules[mod].__file__, "exec"),  # noqa: S102
             modules[mod].__dict__)
    for m in MUTATIONS[name]:
        if m[0] == "attr":
            cls = getattr(arch, m[1])
            setattr(cls, m[2], getattr(cls, m[2]) | m[3])
    r = bcf.deobfuscate_so(lib, out,
                           libc_pointers=os.path.basename(lib) == ASSUME,
                           private_tables=os.path.basename(lib) in TABLES,
                           private_data=os.path.basename(lib) in DATA)
    # A branch of a keep_* function patched (but those a later pass
    # proves past a jump of the first, checked by hand in
    # tests/test_native.py, LATER_BRANCHES).
    keep = sorted({p["function"] for p in r["patched"]
                   if (p["function"] or "").startswith("keep_")
                   and not (p["function"] in LATER and p["pass"] > 1
                            and p["kind"] == "branch")
                   and not (p["function"] in CONSTANT_SELECTS
                            and p["kind"] == "select")})
    # Jumps of a keep_* function threaded or rewritten beyond those checked
    # by hand in tests/test_native.py (THREADS).
    threads = {}
    for p in r["threaded"]:
        if (p["function"] or "").startswith("keep_"):
            threads.setdefault(p["function"], Counter())[thread_kind(p)] += 1
    keep += sorted(f"{f} (thread)" for f, n in threads.items()
                   if n - Counter(THREADS[r["arch"]].get(f, [])))
    done = sum(1 for p in r["patched"] + r["threaded"]
               if (p["function"] or "").startswith(("fold_", "opaque_")))
    print(f"{name:24} keep_* patched: {', '.join(keep) or '-'}; "
          f"fold_* and opaque_* patches: {done}", flush=True)


def main():
    if len(sys.argv) == 5 and sys.argv[1] == "--one":
        run_one(*sys.argv[2:])
        return
    import tempfile
    libs = sys.argv[1:] or LIBS
    with tempfile.TemporaryDirectory() as tmp:
        for lib in libs:
            print(f"== {os.path.relpath(lib, ROOT)}", flush=True)
            for name in MUTATIONS:
                subprocess.run([sys.executable, __file__, "--one", name, lib,
                                os.path.join(tmp, "out.so")], check=True,
                               stderr=subprocess.DEVNULL)


if __name__ == "__main__":
    main()
