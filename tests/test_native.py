#!/usr/bin/env python3
"""Tests of deobfuscate-so (src/deopt/native) on tests/fixtures/native/.

Each test runs on the ARM64 fixtures and on the x86-64 ones (in x86_64/
subdirectories).

- cases: hand-written soundness cases. No branch of a keep_* function may
  be patched; the opaque predicates in opaque_* must be (at -O2), and the
  branches of fold_* (fold.S, fold_x86_64.S) folded as dead computations.
  The stack cases (stack.S, stack_x86_64.S) have one branch in each
  opaque_* function, decided by a stack slot. The path cases (paths.S,
  paths_x86_64.S) have one, decided by a value carried through a loop and
  the guard of an earlier branch. The jump cases (jumps.S,
  jumps_x86_64.S) have indirect jumps through tables: a branch is proven
  only where every jump that may reach it has its targets listed; and
  calls to functions that change their return address, after which
  nothing is patched. The deflattening cases (deflat.S,
  deflat_x86_64.S) have jumps into a dispatcher: in the opaque_* ones the
  values at each jump decide the dispatcher, and the jump goes past it
  (also at -O0, where the dispatcher stores into the frame); no jump of
  a keep_* one is threaded. The edge cases (edges.S, edges_x86_64.S)
  have a block that only a branch never taken enters, and a loop whose
  state only a set of values decides: the opaque_* ones must be patched
  by the propagation, which passes nothing along such a branch, and
  knows the set. The indirect cases (indirect.S, indirect_x86_64.S) have jumps
  through tables in read-only memory with one or two targets: those of
  the opaque_* functions become a jump, or a branch and a jump, after
  the instructions before them that are kept; no keep_* one is
  rewritten. The load address cases (base.S, base_x86_64.S) compare an
  address made from the code's own with a constant, and jump to or load
  from a constant address: no branch there is proven, as the file is not
  loaded at 0 where it runs. The
  select cases (select.S, select_x86_64.S) have conditional selects
  (csel, cmov): those with a constant condition become the instruction
  they always are, which is checked against the select with VEX. The
  assumption cases (assume.S, assume_x86_64.S) run with and without the
  assumption on standard C functions (libc_pointers): their opaque_*
  branch and jump change only with it, and no keep_* one with it. The
  table cases (tables.S, tables_apart.S and their x86-64 versions) run
  with and without the assumption on tables of addresses
  (private_tables): with it, the jumps of the opaque_* functions through
  a table the file only reads are threaded and their branch patched,
  and each other table is dropped for its own reason (TABLE_CASES). The
  data cases (data.S, data_x86_64.S; libdata.so, and data_exec built as
  an executable linked where it runs) run with and without the
  assumption on private data (private_data): the opaque_* branches on an
  object of data the file only reads are patched with it, the one on
  read-only data without it too, no keep_* one, and each object is kept
  or dropped for its own reason (DATA_CASES). So do the counter cases
  (counters.S, counters_x86_64.S; libcounters.so): with the assumption,
  the opaque_* branches on a bit that every store into its object writes
  again are patched, and each object keeps the bits listed.
- cjson: cJSON with O-LLVM bogus control flow on every block, against the
  same source built without it. Checked against expected.json with
  tests/elfmetrics.py (static; nothing is executed). Takes about 2 hours
  on 4 cores (test_bcf 86 minutes, test_plain 43); set
  DEOPT_NATIVE_QUICK=1 to skip it.

Needs angr (pip install -e '.[native]'); skipped without it.
Run: python3 tests/test_native.py
"""

import json
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, HERE)

try:
    import angr  # noqa: F401
except ImportError as e:
    raise unittest.SkipTest(f"angr not installed: {e}") from e

from elfmetrics import metrics

from deopt.native import deobfuscate_so

FIXTURES = os.path.join(HERE, "fixtures", "native")
# Report name of the instruction set -> subdirectory of its fixtures.
ARCHS = {"AArch64": "", "x86-64": "x86_64"}
FOLDS = {
    "AArch64": {"fold_dead_mul", "fold_overwritten", "fold_got_load",
                "fold_callee_ignores", "fold_plt_local_ignores_x8",
                "fold_libc_prototype"},
    "x86-64": {"fold_dead_mul", "fold_overwritten", "fold_got_load",
               "fold_callee_ignores", "fold_plt_local_ignores_rax",
               "fold_libc_prototype", "fold_long_jcc",
               "fold_side_on_target", "fold_partial_write",
               "fold_inc_keeps_carry", "fold_call_reads_al"},
}
_STACK = {"opaque_stack_spill", "opaque_stack_other_memory",
          "opaque_stack_frame_pointer", "opaque_stack_slot_part",
          "opaque_stack_alloca_loop", "opaque_stack_ptr_slot_loop",
          "opaque_stack_ptr_slot_load", "opaque_stack_ptr_slot_plain_way"}
# x86-64 has a red zone (AAPCS64 has none).
STACK = {"AArch64": _STACK, "x86-64": _STACK | {"opaque_stack_red_zone"}}


# The functions of the jump cases with a branch to patch, and those with
# a jump that is given up (a target where angr makes no block: in a
# literal on ARM64, in the middle of an instruction on x86-64).
GIVEN_UP = {
    "AArch64": {"keep_jump_table_writable", "keep_jump_into_block",
                "keep_jump_stale_load", "keep_jump_into_literal"},
    "x86-64": {"keep_jump_table_writable", "keep_jump_into_block",
               "keep_jump_stale_load", "keep_jump_mid_insn"},
}
# Functions that change their return address (jumps.S, jumps_x86_64.S),
# and on x86-64 the one that jumps to one; their PLT stubs have the same
# names.
MOVED = {
    "AArch64": {"skip_word"},
    "x86-64": {"skip1", "skip3", "tail_skip3"},
}
JUMPS = {
    "AArch64": {"opaque_after_jumps", "opaque_in_jump_case",
                "opaque_after_got_jump"},
    "x86-64": {"opaque_after_jumps", "opaque_in_jump_case",
               "opaque_after_got_jump", "opaque_in_jump_loop"},
}
# The instructions the constant selects of each function become, in the
# order of their addresses (on x86-64 nops fill the rest of the cmov).
SELECTS = {
    "AArch64": {
        "opaque_select_csel": ["mov w0, w1", "mov x3, x5", "mov w6, wzr",
                               "mov x7, xzr"],
        "opaque_select_csinc": ["add w0, w2, #1", "mov x3, x4",
                                "mov w6, #1", "mov x7, xzr",
                                "add x9, x10, #1"],
        "opaque_select_csinv": ["mvn w0, w2", "mov x3, x4", "mvn x6, xzr",
                                "mov w7, w9"],
        "opaque_select_csneg": ["neg w0, w2", "mov x3, x4", "neg x6, x7"],
        "opaque_select_in_place": ["mov w0, w1", "add w2, w2, #1",
                                   "neg x4, x4"],
        # The x half of the predicate is a select too (cset).
        "opaque_select_bcf": ["mov w9, #1", "mov w0, w11"],
        "opaque_select_paths": ["mov w0, w1"],
    },
    "x86-64": {
        "opaque_select_cmov": ["mov eax, esi", "mov rdx, rdi",
                               "mov ebx, ebx", "nop"],
        "opaque_select_cmov_r8": ["mov r10d, r8d", "mov r9, rdi",
                                  "mov eax, r11d", "mov r11d, r11d", "nop"],
        "opaque_select_cmov_conditions": [
            "mov eax, eax", "mov eax, esi", "mov eax, eax", "mov eax, esi",
            "mov eax, esi", "mov eax, eax", "mov eax, esi", "mov eax, eax",
            "mov eax, eax", "mov eax, esi", "mov eax, esi", "mov eax, eax",
            "mov eax, eax", "mov eax, esi", "mov eax, esi", "mov eax, eax"],
        "opaque_select_in_place": ["mov eax, eax", "mov rdx, rdx"],
        "opaque_select_bcf": ["mov ecx, edx"],
        "opaque_select_paths": ["mov eax, esi"],
    },
}
# Jumps threaded past a dispatcher (deflat.S, deflat_x86_64.S): three in
# each opaque_* function (in opaque_flat_cond, a select and the jump
# after it are one; in opaque_flat_entry, one in the second pass), none
# in a keep_thread_* one. opaque_flat_red_zone stores into the red zone,
# which ARM64 does not have; opaque_flat_o0_div divides, which does not
# trap on ARM64. opaque_flat_o0_freed frees a frame that holds its own
# address, which on x86-64 the red zone would keep. In
# opaque_patched_jump the jump is a branch proven constant, which only
# x86-64 makes nops and then a jump. In opaque_flat_merged the jumps go
# past a branch proven in the same pass, now nops, into the case. In
# opaque_thread_read the two jumps go past a load of bytes read before; in
# opaque_thread_rom, past a load through a slot of the GOT, which the
# program cannot write; in opaque_thread_same, past a select that leaves a
# register the return reads as it was. In opaque_thread_slot_bound the
# jump of state 1 goes past the dispatcher's stores, below which the case
# reads through a merged pointer. In opaque_thread_copy and
# opaque_thread_copy_rom the entry's jump goes past a load that may fault,
# after a copy of it (COPIES), and the case's past the same load, which
# its way read.
_DEFLAT = {"opaque_flat", "opaque_flat_entry", "opaque_flat_slot",
           "opaque_flat_select", "opaque_flat_cond", "opaque_flat_tail",
           "opaque_flat_o0", "opaque_fork", "opaque_fork_fall",
           "opaque_flat_relation", "opaque_flat_merged",
           "opaque_thread_read", "opaque_thread_rom", "opaque_thread_same",
           "opaque_thread_slot_bound", "opaque_thread_copy",
           "opaque_thread_copy_rom"}
DEFLAT = {"AArch64": _DEFLAT | {"opaque_flat_o0_freed", "opaque_flat_x18"},
          "x86-64": _DEFLAT | {"opaque_flat_red_zone", "opaque_flat_o0_div",
                               "opaque_fork_padding",
                               "opaque_patched_jump"}}
# Jumps of other keep_* functions that are threaded, checked by hand:
# their branch depends on the way in, but not on the way of the jump. In
# keep_stack_two_ways the jump comes from the way that stores 3, and goes
# to the return of 1; in keep_jump_mid_block from case 0, whose 10 makes
# the shared tail's x * ~x & 1 zero, and goes to the return of 10. In
# keep_stack_sp_late_way the jumps of the two ways that move the stack
# pointer down skip the store of 3 into the slot, which is then above the
# stack pointer, and its load, to the return of 1 (the slot's bytes are
# dead there); the way that moves it up, past the slot, is not threaded.
# keep_stack_one_way_address's jump comes from the way where the pointer
# in the frame is the slot's own address, so the slot holds 5 at the
# compare, and goes to the return of 2: the slot's bytes are dead there.
# (The return frees the frame with its own address in a slot; on ARM64,
# which has no red zone, the slot is dropped and the address let out,
# into memory below the stack pointer: stack.py, below_sp.)
# By kind (thread_kind). In the deflat.S cases: the first way's jump of
# each keep_thread_tail_* forks past the select, on the flags of its
# second cmp (or its only one), to case 1 or the return, and becomes a
# branch on them after the instructions kept; in keep_flat_relation_merge
# and keep_flat_relation_call case 4's jump goes to case 3, past the
# dispatcher, which it decides; in keep_flat_x18 the first way's jump
# goes to case 1, and in keep_fork_dead it forks to case 1's two blocks
# (on bit 0 of w4; on x86-64, on r8d being 0). In keep_jump_mid_block (jumps.S) the
# block of case 1 is a fork with one place: it falls into the test that
# case 2 lands on, past which it goes to the return of 20, and becomes a
# jump there (the test stays, for case 2); so does the block of
# keep_stack_sp_store that moves the stack pointer (stack.S), to the
# return of 1, and that of keep_stack_sp_two_ways that moves it down (on
# x86-64 also that of keep_stack_sp_offset, where the slot stays in the
# red zone). On ARM64 the entry of keep_edges_late (edges.S) forks on w0:
# cbz w0 to the return of 4, b to that of 3. The entry's jump of
# keep_thread_same_dead and keep_thread_same_call goes to case 3f, past
# the dispatcher, whose write is dead there; in keep_thread_same_select
# the select becomes a branch to 4f and a jump to 3f, and 4f's jump goes
# to 3f (none of them needs a value to be the same). The jumps of the
# keep_thread_read_* cases go past the load that may fault after a copy
# of it, which loads from the same address (the argument as the way
# leaves it), to where the state goes; in keep_thread_read_one_way only
# the case's, as the entry's jump is a block of its own, with no room for
# the copy. On x86-64 so does the jump of keep_thread_load_constant's
# case 3f, into the nops after it (its copy loads from 0x10, as the
# load did); the entry's has no room for the copy.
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
# The last jump of keep_jump_table_chain goes to entry 0 or 1 of its
# table by bit 0 of the second argument. On ARM64 it becomes tbz w1, #0 to
# .Lxc0 and b to .Lxc1, after the mov w8, #1 that both read (x10 is dead at
# both). On x86-64 the and r9d, 1 before it leaves ZF set for entry 0: the
# add r10, rax, mov r8d, 1 and jmp r10 become mov r8d, 1, je .Lxc0 and jmp
# .Lxc1 (r10 and the flags are written again at both before any read).
# The same holds for the last jump of keep_jump_table_deep (on ARM64,
# tbz w1, #0 to .Ldd0 and b to .Ldd1; on x86-64, je .Ldd0 and jmp .Ldd1).
# The branches the cases keep are not touched.
# The jumps of the keep_table_entry_* cases (tables.S, tables_apart.S),
# through kept tables of two entries: rewritten into a branch and a jump,
# and on ARM64, in the second pass, the cset that picks the entry
# threaded too: on the jump's own way in w8 is 9 at the entry, so the
# cset becomes a branch past the entry's test, which stays for code
# outside the file.
ENTRY_THREADS = {"AArch64": ["indirect", "select"], "x86-64": ["indirect"]}
ENTRY_CASES = ("keep_table_entry_adr", "keep_table_entry_branch",
               "keep_table_entry_call", "keep_table_entry_reloc",
               "keep_table_entry_unanalysed", "keep_table_entry_pad")
THREADS = {arch: {**_THREADS, **{f: ENTRY_THREADS[arch] for f in ENTRY_CASES}}
           for arch in ("AArch64", "x86-64")}
THREADS["AArch64"].update(keep_flat_x18=["jump"], keep_edges_late=["fork"])
THREADS["x86-64"].update(keep_stack_sp_offset=["fork"],
                         keep_thread_read_masked=["fork", "fork"],
                         keep_thread_load_constant=["fork"])
# The jumps of the indirect cases that are rewritten: the instructions
# the new code ends with (on x86-64 nops may follow).
INDIRECT = {
    "AArch64": {"opaque_ind_cset": ["mov w8, wzr", "b.eq #0x103f8",
                                    "b #0x10400"],
                "opaque_ind_bit": ["tbnz w0, #0, #0x10424", "b #0x1042c"],
                "opaque_ind_one": ["b #0x10454"]},
    "x86-64": {"opaque_ind_cset": ["mov r8d, 0", "je 0x13ff", "jmp 0x1404"],
               "opaque_ind_bit": ["jne 0x142a", "jmp 0x1430"],
               "opaque_ind_one": ["jmp 0x145c"]},
}
# Where the threaded jumps of DEFLAT go (their first instruction).
_ARM = ["str w0, [x1]", "str w0, [x1, #4]", "ret"]
_X86 = ["mov dword ptr [rsi], edi", "mov dword ptr [rsi + 4], edi", "ret"]
TARGETS = {
    "AArch64": {"opaque_flat": _ARM, "opaque_flat_select": _ARM,
                "opaque_flat_merged": _ARM,
                "opaque_flat_entry": [_ARM[1], _ARM[2], _ARM[0]],
                "opaque_flat_slot": [*_ARM[:2], "add sp, sp, #0x10"],
                "opaque_flat_cond": [*_ARM, "ret"],
                "opaque_flat_tail": [*_ARM[:2], "ret", "ret", _ARM[0]],
                "opaque_flat_o0": [*_ARM[:2], "mov w0, wzr"],
                "opaque_flat_o0_freed": [*_ARM[:2], "mov w0, wzr"],
                "opaque_fork": [*_ARM[:2], _ARM[1], "ret"],
                "opaque_fork_fall": [*_ARM[:2], _ARM[1], "ret"],
                "opaque_flat_relation": [*_ARM[:2], *_ARM[:2], _ARM[1]],
                "opaque_flat_x18": [_ARM[0], "ret"],
                "opaque_thread_read": [_ARM[0], "ret"],
                "opaque_thread_rom": [_ARM[0], "ret"],
                "opaque_thread_same": [_ARM[0], "ret"],
                "opaque_thread_slot_bound": ["ldr x10, [sp, #0x10]"],
                "opaque_thread_copy": [_ARM[0], "ret"],
                "opaque_thread_copy_rom": [_ARM[0], "ret"]},
    "x86-64": {"opaque_flat": _X86, "opaque_flat_select": _X86,
               "opaque_flat_merged": _X86,
               "opaque_flat_entry": [_X86[1], "xor eax, eax", _X86[0]],
               "opaque_flat_o0_div": [_X86[0], "mov eax, edi",
                                      "xor eax, eax"],
               "opaque_flat_slot": [*_X86[:2], "add rsp, 0x18"],
               "opaque_flat_cond": [*_X86, "ret"],
               "opaque_flat_tail": [*_X86[:2], "ret", "ret", _X86[0]],
               "opaque_flat_o0": [*_X86[:2], "xor eax, eax"],
               "opaque_flat_red_zone": [*_X86[:2], "xor eax, eax"],
               "opaque_fork": [*_X86[:2], _X86[1], "ret"],
               "opaque_fork_fall": [*_X86[:2], _X86[1], "ret"],
               "opaque_fork_padding": ["mov eax, ecx", _X86[1]],
               "opaque_flat_relation": [*_X86[:2], *_X86[:2]],
               "opaque_patched_jump": [_X86[0]],
               "opaque_thread_read": [_X86[0], "ret"],
               "opaque_thread_rom": [_X86[0], "ret"],
               "opaque_thread_same": [_X86[0], "ret"],
               "opaque_thread_slot_bound": ["mov rax, qword ptr [rbp - 0x20]"],
               "opaque_thread_copy": [_X86[0], "ret"],
               "opaque_thread_copy_rom": [_X86[0], "ret"]},
}
# The copy of the load that may fault, last before the jump, in the
# rewritten jumps of the copy cases (the instructions kept come before).
COPIES = {
    "AArch64": {"opaque_thread_copy": "ldr w11, [x0]",
                "opaque_thread_copy_rom": "ldr w11, [x10]"},
    "x86-64": {"opaque_thread_copy": "mov r8d, dword ptr [rdi]",
               "opaque_thread_copy_rom": "cmp dword ptr [r10], 0xa"},
}
# Branches of keep_* functions that a later pass proves (checked by hand):
# a jump of the first pass goes past them, from the way where the compare
# is decided, so the code that still reaches them comes only from the
# other way, where it is decided too. keep_stack_two_ways' compare of 3
# is then reached only where the slot holds 4;
# keep_stack_one_way_address's, only where the pointer in the slot is the
# argument or what the call left there, not the frame's address, so the
# store through it leaves 3 in the slot; keep_stack_sp_store's, only
# where the stack pointer did not move (the way that moves it falls into
# the join, which becomes a jump to the return of 1), so the store
# through it writes 5 into the slot. The behaviour is the original's:
# the first branch of the function decides what the compare did. In
# keep_jump_mid_block the jump of case 0 and the block of case 1 go past
# the test that case 2 lands on, which then sees only case 2's 1. In
# keep_thread_same_dead, keep_thread_same_call and keep_thread_same_select
# only the jump of case 3f still enters the dispatcher, with state 2: its
# compares of 1 (and 3) are never taken. In keep_thread_read_one_way (and
# on x86-64 keep_thread_load_constant) only the entry's jump still does,
# with state 1, after the case's way was rewritten with a copy of the
# load: its compare of 1 is always taken.
_SAME = {"keep_thread_same_dead": ["nop"], "keep_thread_same_call": ["nop"],
         "keep_thread_same_select": ["nop", "nop"]}
LATER_BRANCHES = {
    "AArch64": {"keep_stack_one_way_address": ["nop"],
                "keep_stack_two_ways": ["b #0x11028"],
                "keep_stack_sp_store": ["b #0x1121c"],
                "keep_jump_mid_block": ["b #0x10764"],
                "keep_thread_read_one_way": ["b #0x114cc"], **_SAME},
    "x86-64": {"keep_stack_one_way_address": ["nop"],
               "keep_stack_two_ways": ["jmp 0x1fbb"],
               "keep_stack_sp_store": ["jmp 0x212c"],
               "keep_jump_mid_block": ["jmp 0x18a1"],
               "keep_thread_read_one_way": ["jmp 0x2502"],
               "keep_thread_load_constant": ["jmp 0x243d"], **_SAME},
}
# Selects of keep_* functions that are constant (checked by hand): the
# halves macro of the path cases selects on x * ~x & 1, which is 0.
CONSTANT_SELECTS = {
    "AArch64": {"keep_paths_guard_on_one_way": ["mov w14, w12",
                                                "mov w13, wzr"]},
    "x86-64": {"keep_paths_guard_on_one_way": ["mov r10d, r8d"]},
}


def thread_kind(p):
    """What a record of report["threaded"] is: an indirect jump rewritten
    ("indirect"), a jump rewritten into a branch where the walk forks
    ("fork"), a select of the next state in a tail several cases share
    ("tail"), a select of the next state ("select") or a jump retargeted
    ("jump")."""
    if "kind" in p:
        return p["kind"]
    if "select" in p:
        return "tail"
    return "select" if "else" in p else "jump"


def changed_bytes(a, b):
    with open(a, "rb") as f:
        x = f.read()
    with open(b, "rb") as f:
        y = f.read()
    assert len(x) == len(y)
    return {i for i in range(len(x)) if x[i] != y[i]}


def disassemble(arch, addr, code):
    """The instructions of code as text; None if it is not all code."""
    import capstone
    md = (capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64)
          if arch == "x86-64"
          else capstone.Cs(capstone.CS_ARCH_ARM64, capstone.CS_MODE_ARM))
    insns = list(md.disasm(code, addr))
    if sum(i.size for i in insns) != len(code):
        return None
    return [f"{i.mnemonic} {i.op_str}".strip() for i in insns]


# The table cases (tables.S, tables_apart.S and their x86-64 versions),
# run with the assumption TABLES (private_tables): the functions whose
# branches are patched (how many), those whose jump is threaded (how
# often: a jump through a kept table, rewritten into a branch and a jump
# where it has two targets, and the jumps of its two entries, which go
# past the branch after them, proven in the same pass, to the return;
# ENTRY, see ENTRY_THREADS), the kept tables
# whose entries may leave the code ("leave", why), the functions with
# targets of a table that code outside may enter ("referred", why, the
# same for both), and for each table that is a candidate the reason it
# is dropped (a regular expression), or None where it is taken to keep
# its value. reloc_slot holds the relocation that points into tab_reloc:
# nothing reads or writes it.
TRAP = r"^live at a trap at 0x[0-9a-f]+ \(Ijk_SigTRAP\)$"
ENTRY = None
PAD = ("^the unwinder may resume the code at a landing pad that angr "
       "need not know$")
TABLE_KEYS = ("functions", "threaded", "leave", "referred")
TABLE_CASES = {
    "libtables.so": {
        "functions": {"opaque_table_private": 1, "opaque_table_saved": 1,
                      "opaque_table_entries": 2},
        "threaded": {"keep_table_entry_adr": ENTRY,
                     "keep_table_entry_branch": ENTRY,
                     "keep_table_entry_call": ENTRY,
                     "keep_table_entry_reloc": ENTRY,
                     "keep_table_entry_unanalysed": ENTRY,
                     "opaque_table_entries": 1, "opaque_table_private": 3,
                     "opaque_table_saved": 3},
        "leave": {"tab_entry_call": "^passed to a call at 0x[0-9a-f]+$"},
        "referred": {
            "keep_table_entry_reloc": "^the relocation at 0x[0-9a-f]+ "
                                      "points to it$",
            "keep_table_entry_adr": "^the code at 0x[0-9a-f]+ refers to it$",
            "keep_table_entry_unanalysed": "^its address may be made at "
                                           "0x[0-9a-f]+, in code not "
                                           "analysed$",
            "keep_table_entry_branch": "^code not analysed may jump to it "
                                       "at 0x[0-9a-f]+$"},
        "tab_entries": None,
        "tab_entry_call": None,
        "tab_entry_reloc": None,
        "tab_entry_adr": None,
        "tab_entry_unanalysed": None,
        "tab_entry_branch": None,
        "tab_private": None,
        "tab_saved": None,
        "reloc_slot": None,
        "tab_store": "^stored into at ",
        "tab_index": "^may be stored into at ",
        "tab_end": "^may be stored into at ",
        "tab_stored": "^its address is stored at ",
        "tab_call": "^passed to a call at ",
        "tab_tail": "^passed to a tail call at ",
        "tab_returned": "^returned at ",
        "tab_reloc": "^the relocation at 0x[0-9a-f]+ points into it$",
        "tab_frame": "^held in a frame whose addresses leave its function$",
        "tab_stack": "^may be stored into at ",
        "tab_out": "^passed on the stack to a call at 0x[0-9a-f]+ not "
                   "analysed$",
        "tab_moved": "^live at a call at 0x[0-9a-f]+ whose callee returns "
                     "elsewhere$",
        "tab_jumped": "^live at a jump at 0x[0-9a-f]+ whose targets are not "
                      "listed$",
        "tab_syscall": "^passed to a system call at ",
        "tab_trap": TRAP,
        "tab_hidden": "^an address in it (is|may be) made at 0x[0-9a-f]+, "
                      "in code not analysed$",
        "tab_sp": "^the stack pointer may point into it at a call at ",
        "tab_undecoded": r"^live at a trap at 0x[0-9a-f]+ \(Ijk_NoDecode\)$",
        "tab_to_undecoded": "^live at a jump at 0x[0-9a-f]+ to code not "
                            "analysed$",
        "table_struct": "^may be stored into at ",
        "tab_trap_callee": TRAP,
        "tab_trap_tail": TRAP,
        "tab_trap_later": TRAP,
        "tab_trap_frame": "^held in a frame whose addresses leave its "
                          "function$",
        "tab_call_undecoded": "^live at a call at 0x[0-9a-f]+ to code not "
                              "analysed$",
    },
}
# x86-64 only.
TABLE_CASES_X86 = {"libtables.so": {
    "tab_int80": "^passed to a system call at "}}
# tables_apart.S: one file for each case (CASE_NAME), with
# opaque_table_unspilled.
STORED = "^may be stored into at "
for _name, _tables in {
        "pads": {
            "threaded": {"keep_table_entry_pad": ENTRY,
                         "opaque_table_unspilled": 3},
            "referred": {"keep_table_entry_pad": PAD,
                         "opaque_table_unspilled": PAD},
            "tab_entry_pad": None,
            "tab_saved": "^live at a call at 0x[0-9a-f]+ that may throw to a "
                         "landing pad$",
            "tab_pad_frame": "^live at a call at 0x[0-9a-f]+ that may throw "
                             "to a landing pad$"},
        "below": {"tab_below": STORED},
        "uninit": {"tab_uninit": STORED},
        "one_way": {"tab_one_way": STORED},
        "any_slot": {"tab_any_slot": STORED},
        "past_caller": {"tab_past_caller": STORED},
        "loose": {"tab_loose": STORED},
        "loose_out": {"tab_loose_out": "^passed on the stack to a call at "
                                       "0x[0-9a-f]+ not analysed$"},
        "stale_arg": {"tab_stale_arg": STORED},
        "call_pointer": {"tab_call_pointer": "^live at a call at 0x[0-9a-f]+ "
                                             "whose target is not known$"},
        }.items():
    TABLE_CASES[f"libtables_{_name}.so"] = {
        "functions": {"opaque_table_unspilled": 1},
        "threaded": {"opaque_table_unspilled": 3}, "leave": {},
        "referred": {}, "tab_unspilled": None, **_tables}


# The data cases (data.S, data_x86_64.S) and the counter cases
# (counters.S, counters_x86_64.S): the functions whose branch is patched
# (by the path prover), without and with the assumption DATA
# (private_data), and with it, by the name of their first byte (a
# symbol's, or the last one before it plus the offset), the objects of
# data that are kept (None) or dropped (why); objects of other names
# (the sections the linker makes) are not checked. bits: of the kept
# objects that the code stores into, the bytes that keep only some bits
# of the file's, by name, with the mask of those bits (Check.kept_bits).
DATA_CASES = {
    "libdata.so": {
        False: {"opaque_data_rodata"},
        True: {"opaque_data_rodata", "opaque_data_private",
               "opaque_data_local", "opaque_data_bss"},
        "objects": {
            "reloc_before+8": None, "dat_local": None, "dat_bss": None,
            "dat_jtab": None,
            "dat_passed+4": None,
            "dat_store": None,
            "dat_passed": "^passed to a call at ",
            "dat_pad": "^may be stored into at ",
            "dat_index": "^may be stored into at "},
        # set_store writes two bytes of dat_store with an argument.
        "bits": {"dat_store": {"dat_store+2": 0, "dat_store+3": 0}}},
    # Linked where it runs: no object of data is a candidate.
    "data_exec": {False: {"opaque_data_rodata"},
                  True: {"opaque_data_rodata"}, "objects": {}, "bits": {}},
    "libcounters.so": {
        False: set(),
        True: {"opaque_counter_even", "opaque_counter_chain",
               "opaque_counter_low", "opaque_counter_byte",
               "opaque_counter_across", "opaque_counter_saved",
               "opaque_counter_loop", "opaque_counter_side",
               "opaque_counter_double", "opaque_counter_number",
               # Its branch on cnt_side's first bit too.
               "set_side",
               # In the second pass, past code the first cut off
               # (opaque_counter_cut's branch).
               "opaque_counter_later", "opaque_counter_cut"},
        # Proven by the propagation (its known bits at the loop's head),
        # the others by the path prover.
        "by": {"opaque_counter_loop": "propagation"},
        "objects": {
            "cnt_even": None, "cnt_a": None, "cnt_b": None,
            "cnt_byte": None, "cnt_pair": None, "cnt_init": None,
            "cnt_across": None, "cnt_saved": None, "cnt_side": None,
            "cnt_later": None, "cnt_double": None, "cnt_number": None,
            "cnt_sum": "^stored into at ",
            "cnt_made": "^stored into at ", "cnt_disp": "^stored into at ",
            "cnt_odd": "^stored into at ", "cnt_arg": "^stored into at ",
            "cnt_c": "^stored into at ", "cnt_d": "^stored into at ",
            "cnt_from": "^stored into at ", "cnt_split": "^stored into at ",
            "cnt_call": "^stored into at ", "cnt_root": "^stored into at ",
            "cnt_pad": "^stored into at ", "cnt_lsda": "^stored into at ",
            "cnt_inside": "^stored into at ",
            "cnt_next": "^stored into at ",
            "cnt_maybe": "^stored into at ",
            "cnt_within": "^stored into at "},
        "bits": {
            # + 2: the first bit, of the first byte; carries reach the
            # others.
            "cnt_even": {"cnt_even": 1, "cnt_even+1": 0, "cnt_even+2": 0,
                         "cnt_even+3": 0},
            # cnt_b + cnt_b: its first bit is 0, its second is cnt_b's
            # first (1), and its ninth is cnt_b's eighth (0).
            "cnt_a": {"cnt_a": 1},
            # (cnt_a + 15) & 127: its first bit is 1, the eighth 0.
            "cnt_b": {"cnt_b": 0x81},
            "cnt_byte": {"cnt_byte+1": 0},
            "cnt_pair": {"cnt_pair+4": 0, "cnt_pair+5": 0,
                         "cnt_pair+6": 0, "cnt_pair+7": 0},
            "cnt_init": {"cnt_init": 0xfe},
            # + 2 on one way into the store's block.
            "cnt_across": {"cnt_across": 1, "cnt_across+1": 0,
                           "cnt_across+2": 0, "cnt_across+3": 0},
            # + 2 where its first bit is 0, the only side it takes.
            "cnt_side": {"cnt_side": 1, "cnt_side+1": 0, "cnt_side+2": 0,
                         "cnt_side+3": 0},
            # A sum that holds a term twice: its first bit.
            "cnt_double": {"cnt_double": 1, "cnt_double+1": 0,
                           "cnt_double+2": 0, "cnt_double+3": 0},
            # 2 stored into 0: all but the second bit.
            "cnt_number": {"cnt_number": 0xfd}}},
}
# Where data.S and data_x86_64.S read the dynamic section (DYN_INIT_ARRAY).
DYN_INIT_ARRAY = 13


def symbol_names(path):
    """A function from an address (int or hex text) in the ELF file at
    path to the name of the last symbol at or below it."""
    import cle
    obj = cle.Loader(path, auto_load_libs=False).main_object
    syms = sorted((s.relative_addr, s.name) for s in obj.symbols
                  if s.name and s.relative_addr)

    def name(addr):
        addr = int(addr, 16) if isinstance(addr, str) else addr
        return max((s for s in syms if s[0] <= addr), default=(0, None))[1]
    return name


def becomes(arch, patch):
    """The first instruction of a patch that is not a nop, as text, or
    "nop" if it is only nops (a jump comes after the nops that fill the
    room it does not need)."""
    insns = disassemble(arch, int(patch["addr"], 16),
                        bytes.fromhex(patch["bytes"]))
    return next((i for i in insns if i.partition(" ")[0] != "nop"), "nop")


def reachable_branches(path, name):
    """The conditional branches that the function name of the ELF file at
    path can reach from its entry, following direct jumps and branches
    (and stepping over calls), as text. Fails at an indirect jump."""
    import capstone
    proj = __import__("angr").Project(path, auto_load_libs=False,
                                      main_opts={"base_addr": 0})
    x86 = proj.arch.name == "AMD64"
    md = (capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64) if x86
          else capstone.Cs(capstone.CS_ARCH_ARM64, capstone.CS_MODE_ARM))
    md.detail = True
    seen, todo, branches = set(), [
        proj.loader.main_object.get_symbol(name).rebased_addr], []
    while todo:
        addr = todo.pop()
        while addr not in seen:
            seen.add(addr)
            insn = next(md.disasm(proj.loader.memory.load(addr, 16), addr))
            text = f"{insn.address:#x} {insn.mnemonic} {insn.op_str}"
            if insn.group(capstone.CS_GRP_RET):
                break
            if insn.group(capstone.CS_GRP_JUMP):
                target = insn.operands[-1]
                assert target.type == capstone.CS_OP_IMM, text
                todo.append(target.imm)
                if insn.mnemonic in ("jmp", "b"):
                    break
                branches.append(text)
            addr += insn.size
    return sorted(branches)


def patch_kind(arch, addr, code):
    """"jump" if code is nops (or none) and then an unconditional direct
    jump, "nop" if it is only nops, else None."""
    insns = disassemble(arch, addr, code)
    if not insns:
        return None
    real = [i for i in insns if i.partition(" ")[0] != "nop"]
    if not real:
        return "nop"
    mnemonic, _, operand = real[0].partition(" ")
    if (len(real) == 1 and mnemonic in ("b", "jmp")
            and operand.lstrip("#").startswith("0x")):
        return "jump"
    return None


def select_patch_errors(proj, addr, size, verdict, code):
    """What is wrong with code as a replacement of the conditional select
    at addr when its condition always holds (verdict "always") or never
    does: [] if, from every state where the condition has that value, both
    leave the same value in every register and store nothing. Also checks
    Arch.select's two replacements: from every state, the select does
    what one of them does."""
    from angr import claripy

    from deopt.native.arch import arch_of
    from deopt.native.common import (
        blank_state,
        havoc_values,
        registers,
        same,
        select_condition,
    )
    arch = arch_of(proj)
    sel = arch.select(next(proj.arch.capstone.disasm(
        proj.loader.memory.load(addr, size), addr)))
    if sel is None:
        return ["not a select"]
    if code != (sel.always if verdict == "always" else sel.never):
        return ["not the replacement of this select"]
    stores = []
    st = blank_state(proj, addr, havoc_values(proj.arch, "t"),
                     lambda s, n, a: claripy.BVS("mem", n * 8),
                     store=lambda *a: stores.append(a))

    def run(code):
        kw = {"num_inst": 1}
        if code is not None:
            kw = {"insn_bytes": code, "num_inst": len(
                list(proj.arch.capstone.disasm(code, addr)))}
        succs = proj.factory.successors(st.copy(), **kw).all_successors
        if len(succs) != 1 or succs[0].regs.pc.symbolic:
            return None
        return succs[0]

    orig, always, never = run(None), run(sel.always), run(sel.never)
    cond = select_condition(proj, st, sel)
    if None in (orig, always, never, cond):
        return ["not lifted as one instruction"]
    if stores:
        return ["stores"]
    errors = []
    for other, name in ((always, "always"), (never, "never")):
        if other.regs.pc.concrete_value != orig.regs.pc.concrete_value:
            errors.append(f"{name}: ends at another address")

    def differ(other):
        return [claripy.Or(*(
            orig.registers.load(r.name) != other.registers.load(r.name)
            for r in registers(proj.arch)
            if not same(orig.registers.load(r.name),
                        other.registers.load(r.name))), claripy.false())]

    solver = claripy.Solver()
    if solver.satisfiable(extra_constraints=differ(always) + differ(never)):
        errors.append("does neither what always nor what never does")
    if solver.satisfiable(extra_constraints=[cond[0], *differ(always)]):
        errors.append("always differs when the condition holds")
    if solver.satisfiable(extra_constraints=[claripy.Not(cond[0]),
                                             *differ(never)]):
        errors.append("never differs when the condition fails")
    return errors


def check_errors(test, report):
    """Errors from angr itself (code it cannot model) are allowed, and make
    the code unknown; any other exception is a bug in the provers."""
    for prover, errors in report["errors"].items():
        for name in errors:
            test.assertTrue(name.split(".")[0] in ("angr", "claripy", "pyvex",
                                                   "archinfo", "cle"),
                            f"{prover}: {name} {errors[name]} times")


class NativeTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="deopt-native-test-")

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def run_on(self, *parts, libc_pointers=False, private_tables=False,
               private_data=False):
        src = os.path.join(FIXTURES, *parts)
        out = os.path.join(self.tmp, os.path.basename(src))
        report = deobfuscate_so(src, out, libc_pointers=libc_pointers,
                                private_tables=private_tables,
                                private_data=private_data)
        check_errors(self, report)
        # Every conditional select is patched or listed as kept.
        self.assertEqual(
            len(report["kept_selects"]),
            report["conditional_selects"] - report["patched_kinds"].get(
                "select", 0))
        self.assertEqual(len(report["kept"]),
                         report["conditional_branches"]
                         - report["patched_kinds"].get("branch", 0))
        return src, out, report


class CasesTest(NativeTestCase):
    def check(self, arch, lib, libc_pointers=False, private_tables=False,
              private_data=False):
        src, out, report = self.run_on("cases", ARCHS[arch], lib,
                                       libc_pointers=libc_pointers,
                                       private_tables=private_tables,
                                       private_data=private_data)
        self.assertEqual(report["arch"], arch)
        proj = __import__("angr").Project(
            src, auto_load_libs=False, main_opts={"base_addr": 0})
        obj = proj.loader.main_object
        # The function of each patch, from the symbols: angr makes
        # functions of its own of the cases of a jump table.
        starts = sorted((sym.rebased_addr, sym.name) for sym in obj.symbols
                        if sym.is_function and sym.rebased_addr)

        def function(addr):
            return max((s for s in starts if s[0] <= addr),
                       default=(0, None))[1]

        patched = {}
        for p in report["patched"]:
            func = function(int(p["addr"], 16))
            self.assertEqual(p["function"], func, p)
            patched.setdefault(func, []).append(p)
        threaded = {}
        for p in report["threaded"]:
            func = function(int(p["addr"], 16))
            self.assertEqual(p["function"], func, p)
            threaded.setdefault(func, []).append(p)
        constant = CONSTANT_SELECTS[arch]
        for func, ps in patched.items():
            if not (func or "").startswith("keep_"):
                continue
            first = [p for p in ps if p["pass"] == 1]
            later = [p for p in ps if p["pass"] > 1]
            if first:
                self.assertEqual({p["kind"] for p in first}, {"select"},
                                 f"{lib}: data-dependent branch patched "
                                 f"in {func}: {first}")
            self.assertEqual([becomes(arch, p) for p in first] or None,
                             constant.get(func), f"{lib}: {func}: {ps}")
            self.assertEqual([becomes(arch, p) for p in later] or None,
                             LATER_BRANCHES[arch].get(func),
                             f"{lib}: {func}: {ps}")
            for p in later:
                a = int(p["addr"], 16)
                self.assertTrue(any(
                    t["pass"] < p["pass"] and "from" in t
                    and any(int(t["from"], 16) <= a < int(t[k], 16)
                            for k in ("to", "else") if k in t)
                    for t in threaded.get(func, [])),
                    f"{lib}: {func}: no earlier jump past {p}")
        for func, ps in threaded.items():
            if (func or "").startswith("keep_"):
                self.assertEqual(sorted(map(thread_kind, ps)),
                                 sorted(THREADS[arch].get(func, [])),
                                 f"{lib}: jump threaded in {func}: {ps}")
        # Only the patched instructions changed: a branch to a jump or
        # nops of the same length, a select to what it does when its
        # condition has the proven value, a threaded jump to a jump to
        # where it goes now.
        ranges = set()
        for p in report["threaded"]:
            addr, code = int(p["addr"], 16), bytes.fromhex(p["bytes"])
            off = obj.addr_to_offset(addr)
            ranges |= set(range(off, off + len(code)))
            insns = disassemble(arch, addr, code)
            if p.get("kind") in ("indirect", "fork"):
                # The kept instructions, then a branch to "to" and a jump
                # to "else", or a jump to "to"; then nops.
                real = [i for i in insns if i.partition(" ")[0] != "nop"]
                ends = [p["to"]] + ([p["else"]] if p.get("else") else [])
                # A jump of the new code that a later pass threaded on,
                # and its branch, if a later pass proved it never taken
                # (it is a nop now; one always taken is a jump to it).
                then = p.get("then", [])
                moved = {q["insn"].split()[-1].lstrip("#"): q["to"]
                         for q in then if q.get("kind") != "branch"}
                never = {q["insn"].split()[-1].lstrip("#") for q in then
                         if q.get("kind") == "branch"
                         and q["verdict"] == "not-taken"}
                ends = [moved.get(e, e) for e in ends if e not in never]
                self.assertEqual([i.split()[-1].lstrip("#")
                                  for i in real[-len(ends):]], ends, p)
                self.assertTrue(real[-1].startswith(("b ", "jmp ")), p)
                continue
            then = {int(q["addr"], 16): q for q in p.get("then", [])}
            for q in then.values():  # patched by a later pass
                self.assertEqual(q["kind"], "branch", p)
            # The branch put in place of a select (after nops).
            inside = [q for a, q in then.items()
                      if addr <= a < addr + len(code)]
            if inside:
                want = (p["to"] if inside[0]["verdict"] == "taken"
                        else p["else"])
                jump = [i for i in insns if i.partition(" ")[0] != "nop"]
                self.assertEqual(jump[0].split()[-1].lstrip("#"), want, p)
                continue
            real = [i for i in insns if i.partition(" ")[0] != "nop"]
            self.assertEqual(real[0].split()[-1].lstrip("#"), p["to"], p)
            if "else" in p:  # a select: a branch on its condition, a jump
                self.assertEqual(real[1].split()[-1].lstrip("#"),
                                 p["else"], p)
        for p in report["patched"]:
            addr, code = int(p["addr"], 16), bytes.fromhex(p["bytes"])
            off = obj.addr_to_offset(addr)
            ranges |= set(range(off, off + len(code)))
            if p["kind"] == "select":
                self.assertEqual(select_patch_errors(
                    proj, addr, len(code), p["verdict"], code), [], p)
            else:
                self.assertTrue(patch_kind(arch, addr, code), p)
        changed = changed_bytes(src, out)
        self.assertLessEqual(changed, ranges)
        for p in report["patched"]:
            off = obj.addr_to_offset(int(p["addr"], 16))
            n = len(bytes.fromhex(p["bytes"]))
            self.assertTrue(changed & set(range(off, off + n)), p)
        return patched, report

    def test_O0_patches_nothing_data_dependent(self):
        for arch in ARCHS:
            with self.subTest(arch=arch):
                self.check(arch, "libcases.O0.so")

    def test_O2_patches_the_opaque_predicates_only(self):
        for arch in ARCHS:
            with self.subTest(arch=arch):
                patched, _ = self.check(arch, "libcases.O2.so")
                for func in ("opaque_bcf", "opaque_across_call",
                             "opaque_volatile_stack"):
                    self.assertIn(func, patched)
                    self.assertEqual({p["verdict"] for p in patched[func]},
                                     {"not-taken"}, patched[func])

    def test_fold_only_dead_computations(self):
        for arch in ARCHS:
            with self.subTest(arch=arch):
                patched, _ = self.check(arch, "libfold.so")
                folds = {f for f in patched if f.startswith("fold_")}
                self.assertEqual(folds, FOLDS[arch])
                for func in folds:
                    self.assertEqual({p["by"] for p in patched[func]},
                                     {"dead-computation"}, patched[func])

    def test_stack_slots(self):
        for arch in ARCHS:
            with self.subTest(arch=arch):
                patched, _ = self.check(arch, "libstack.so")
                self.assertEqual(set(patched) - set(LATER_BRANCHES[arch]),
                                 STACK[arch])
                for func in STACK[arch]:
                    self.assertEqual(
                        [(p["verdict"], p["by"]) for p in patched[func]],
                        [("not-taken", "propagation")], patched[func])

    def test_indirect_jumps(self):
        for arch in ARCHS:
            with self.subTest(arch=arch):
                patched, report = self.check(arch, "libjumps.so")
                self.assertEqual(set(patched) - set(LATER_BRANCHES[arch]),
                                 JUMPS[arch])
                for func in JUMPS[arch]:
                    self.assertEqual(
                        [(p["kind"], p["verdict"]) for p in patched[func]],
                        [("branch", "not-taken")], patched[func])
                jumps = {}
                for j in report["indirect_jumps"]:
                    jumps.setdefault(j["function"], []).append(j["targets"])
                # Listed: the three cases, both entries of each jump of
                # the chains, no target in this file for the pointer of
                # the GOT. Given up: the table that can change, the
                # target where angr makes no block, and the offset loaded
                # from an argument on one way in.
                for func in ("keep_jump_table_split", "keep_jump_mid_block",
                             "opaque_in_jump_case"):
                    self.assertEqual([len(t) for t in jumps[func]], [3])
                self.assertEqual([len(t) for t in
                                  jumps["keep_jump_table_chain"]], [2, 2, 2])
                self.assertEqual([len(t) for t in
                                  jumps["jump_to_functions"]], [2])
                self.assertEqual(jumps["opaque_after_got_jump"], [[]])
                self.assertEqual({f for f, ts in jumps.items()
                                  if None in ts}, GIVEN_UP[arch])
                self.assertEqual([len(t) for t in
                                  jumps["keep_jump_table_deep"]],
                                 [2, 2, 2, 2])
                moved = {m["function"] for m in report["moved_returns"]}
                self.assertLessEqual(MOVED[arch], moved)
                self.assertFalse({f for f in moved if f and f.startswith(
                    ("keep_", "opaque_"))}, moved)

    def test_paths_start_from_propagated_values(self):
        for arch in ARCHS:
            with self.subTest(arch=arch):
                patched, _ = self.check(arch, "libpaths.so")
                self.assertEqual({f for f in patched
                                  if not f.startswith("keep_")},
                                 {"opaque_paths_sub_or",
                                  "opaque_paths_frame_slot"})
                self.assertIn(("not-taken", "paths"),
                              [(p["verdict"], p["by"])
                               for p in patched["opaque_paths_sub_or"]])
                # The flag kept in the frame, read on the path that
                # stored it.
                self.assertEqual(
                    [(p["verdict"], p["by"])
                     for p in patched["opaque_paths_frame_slot"]],
                    [("not-taken", "paths")])

    def test_exits_no_execution_takes(self):
        # The opaque_* branches are proven by the propagation alone, in
        # the first pass: nothing is threaded (a store keeps every jump
        # where it is), but the fork of keep_edges_late on ARM64
        # (THREADS). In opaque_rom_same the two loads of a slot of the GOT
        # read its one symbol (jumps.StaticMemory.fixed).
        opaque = ("opaque_edges_loop", "opaque_set_loop", "opaque_rom_same")
        for arch in ARCHS:
            with self.subTest(arch=arch):
                patched, report = self.check(arch, "libedges.so")
                self.assertEqual({f for f in patched
                                  if not f.startswith("keep_")},
                                 set(opaque))
                for f in opaque:
                    self.assertEqual([(p["verdict"], p["by"], p["pass"])
                                      for p in patched[f]],
                                     [("not-taken", "propagation", 1)], f)
                self.assertEqual([p for p in report["threaded"]
                                  if not p["function"].startswith("keep_")],
                                 [])

    def test_rewritten_indirect_jumps(self):
        for arch in ARCHS:
            with self.subTest(arch=arch):
                patched, report = self.check(arch, "libindirect.so")
                self.assertEqual(patched, {})
                got = {}
                for p in report["threaded"]:
                    self.assertEqual(p["kind"], "indirect", p)
                    code = disassemble(arch, int(p["addr"], 16),
                                       bytes.fromhex(p["bytes"]))
                    got[p["function"]] = [
                        i for i in code if i.partition(" ")[0] != "nop"]
                self.assertEqual(got, INDIRECT[arch])

    def test_load_address(self):
        # check() fails on any patch or threaded jump of a keep_* case.
        for arch in ARCHS:
            with self.subTest(arch=arch):
                patched, report = self.check(arch, "libbase.so")
                self.assertEqual(patched, {})
                self.assertEqual(report["threaded"], [])
                self.assertEqual(
                    {j["function"]: j["targets"]
                     for j in report["indirect_jumps"]},
                    {"keep_addr_jump": None, "keep_addr_load": None})

    def test_solver_out_of_time(self):
        # Each branch and select is decided only by factoring a product of
        # two primes, which the solver does not do in its time: a query
        # out of time proves nothing (common.SOLVER_TIMEOUT).
        for arch in ARCHS:
            with self.subTest(arch=arch):
                patched, report = self.check(arch, "libtimeout.so")
                self.assertEqual(patched, {})
                self.assertEqual(
                    {k["function"] for k in [*report["kept"],
                                             *report["kept_selects"]]},
                    {"keep_timeout_branch", "keep_timeout_select"})

    def test_threaded_jumps(self):
        def first(proj, addr):  # the instruction at addr, as text
            code = proj.loader.memory.load(int(addr, 16), 16)
            insn = next(proj.arch.capstone.disasm(code, 0))
            return f"{insn.mnemonic} {insn.op_str}".strip()

        for arch, sub in ARCHS.items():
            with self.subTest(arch=arch):
                _, report = self.check(arch, "libdeflat.so")
                got = {}
                for p in report["threaded"]:
                    got.setdefault(p["function"], []).append(p)
                # Those of keep_* functions: check(), THREADS.
                self.assertEqual({f for f in got if not f.startswith("keep_")},
                                 DEFLAT[arch])
                proj = __import__("angr").Project(
                    os.path.join(FIXTURES, "cases", sub, "libdeflat.so"),
                    auto_load_libs=False, main_opts={"base_addr": 0})
                for func in DEFLAT[arch]:
                    # Where each state goes, in the order of the jumps
                    # (and to, else of a select or a fork): 1 to the
                    # store after the first jump, 2 to the store 4 bytes
                    # further, 3 to the end.
                    where = []
                    for p in got[func]:
                        where += [first(proj, p["to"])]
                        if "else" in p:
                            where += [first(proj, p["else"])]
                    self.assertEqual(where, TARGETS[arch][func], func)
                for func, copy in COPIES[arch].items():
                    forks = [p for p in got[func] if p.get("kind") == "fork"]
                    self.assertEqual(len(forks), 1, func)
                    real = [i for i in disassemble(
                        arch, int(forks[0]["addr"], 16),
                        bytes.fromhex(forks[0]["bytes"]))
                        if i.partition(" ")[0] != "nop"]
                    self.assertEqual(real[-2], copy, func)

    def test_flattened_function(self):
        """cases/flat.c's function, flattened at -O0: from its entry, the
        only conditional branches left are the source's two (the loop's
        and the if's), none of the dispatcher's."""
        for arch, sub in ARCHS.items():
            with self.subTest(arch=arch):
                self.check(arch, "libflat.O0.so")
                before = reachable_branches(
                    os.path.join(FIXTURES, "cases", sub, "libflat.O0.so"),
                    "collatz_steps")
                after = reachable_branches(
                    os.path.join(self.tmp, "libflat.O0.so"),
                    "collatz_steps")
                self.assertGreater(len(before), 2, before)
                self.assertEqual(len(after), 2, after)

    def test_libc_assumption(self):
        from deopt.native.bcf import LIBC

        for arch in ARCHS:
            for assume in (False, True):
                with self.subTest(arch=arch, libc_pointers=assume):
                    patched, report = self.check(arch, "libassume.so",
                                                 assume)
                    self.assertEqual(LIBC in report["assumptions"], assume)
                    threaded = [p["function"] for p in report["threaded"]]
                    if not assume:  # the frame escapes at the calls
                        self.assertEqual((patched, threaded), ({}, []))
                        continue
                    self.assertEqual(set(patched), {"opaque_libc_passed"})
                    self.assertEqual(
                        [(p["verdict"], p["by"])
                         for p in patched["opaque_libc_passed"]],
                        [("not-taken", "propagation")])
                    self.assertEqual(threaded, ["opaque_libc_deflat"])

    def test_private_tables(self):
        from deopt.native.private import TABLES

        for arch in ARCHS:
            for lib, tables in TABLE_CASES.items():
                if arch == "x86-64":
                    tables = {**tables, **TABLE_CASES_X86.get(lib, {})}
                # Without the assumption no table is a candidate: once is
                # enough.
                for assume in ((False, True) if lib == "libtables.so"
                               else (True,)):
                    with self.subTest(arch=arch, lib=lib,
                                      private_tables=assume):
                        patched, report = self.check(
                            arch, lib, private_tables=assume)
                        self.assertEqual(TABLES in report["assumptions"],
                                         assume)
                        threaded = sorted(p["function"]
                                          for p in report["threaded"])
                        if not assume:
                            self.assertEqual((patched, threaded), ({}, []))
                            self.assertNotIn("private_tables", report)
                            continue
                        opaque = sorted(t for t in tables
                                        if t not in TABLE_KEYS
                                        and tables[t] is None)
                        self.assertEqual(
                            {f: [p["by"] for p in ps]
                             for f, ps in patched.items()},
                            {f: ["propagation"] * n
                             for f, n in tables["functions"].items()})
                        self.assertEqual(threaded, sorted(
                            f for f, n in tables["threaded"].items()
                            for _ in range(len(ENTRY_THREADS[arch])
                                           if n is ENTRY else n)))
                        src = os.path.join(FIXTURES, "cases", ARCHS[arch],
                                           lib)
                        name = symbol_names(src)
                        found = report["private_tables"]
                        for key, field in (("leave", "entries_leave"),
                                           ("referred", "targets_referred")):
                            by = {}
                            for addr, why in found[field].items():
                                by.setdefault(name(addr), []).append(why)
                            self.assertEqual(sorted(by),
                                             sorted(tables[key]), key)
                            for t, whys in by.items():
                                for why in whys:
                                    self.assertRegex(why, tables[key][t], t)
                        # Each table is kept, or dropped by its own rule.
                        got = {}
                        for addr in found["kept"]:
                            got[name(addr)] = None
                        for addr, why in found["dropped"].items():
                            got[name(addr)] = why
                        self.assertEqual(sorted(got), sorted(
                            t for t in tables if t not in TABLE_KEYS))
                        for t, why in got.items():
                            want = tables[t]
                            if want is None or why is None:
                                self.assertEqual(why, want, t)
                            else:
                                self.assertRegex(why, want, t)
                        self.assertEqual(
                            sorted(t for t, w in got.items() if w is None),
                            opaque)

    def test_private_data(self):
        from elftools.elf.elffile import ELFFile

        from deopt.native.private import DATA

        for arch in ARCHS:
            # What the keep_data_dynamic and keep_data_pltgot cases read.
            with open(os.path.join(FIXTURES, "cases", ARCHS[arch],
                                   "libdata.so"), "rb") as f:
                elf = ELFFile(f)
                tags = list(elf.get_section_by_name(".dynamic").iter_tags())
                self.assertEqual(tags[DYN_INIT_ARRAY].entry.d_tag,
                                 "DT_INIT_ARRAY")
                if arch == "AArch64":
                    end = [sym["st_value"] for sym in
                           elf.get_section_by_name(".symtab").iter_symbols()
                           if sym.name == "data_end"]
                    self.assertEqual(end, [t.entry.d_val for t in tags
                                           if t.entry.d_tag == "DT_PLTGOT"])
            for lib, want in DATA_CASES.items():
                for assume in (False, True):
                    with self.subTest(arch=arch, lib=lib,
                                      private_data=assume):
                        patched, report = self.check(
                            arch, lib, private_data=assume)
                        self.assertEqual(DATA in report["assumptions"],
                                         assume)
                        self.assertEqual(
                            {f: [p["by"] for p in ps]
                             for f, ps in patched.items()},
                            {f: [want.get("by", {}).get(f, "paths")]
                             for f in want[assume]})
                        if not assume:
                            self.assertNotIn("private_data", report)
                            continue
                        src = os.path.join(FIXTURES, "cases", ARCHS[arch],
                                           lib)
                        syms = sorted(
                            (sym.relative_addr, sym.name) for sym in
                            __import__("cle").Loader(
                                src, auto_load_libs=False)
                            .main_object.symbols
                            if sym.name and sym.relative_addr)

                        def name(lo):
                            a, n = max(x for x in syms if x[0] <= lo)
                            return n if a == lo else f"{n}+{lo - a}"
                        found = report["private_data"]
                        got = {name(int(k.split("-")[0], 16)): None
                               for k in found["kept"]}
                        for k, why in found["dropped"].items():
                            got[name(int(k.split("-")[0], 16))] = why
                        got = {k: v for k, v in got.items()
                               if k.startswith(("dat_", "reloc_", "cnt_"))}
                        self.assertEqual(sorted(got),
                                         sorted(want["objects"]))
                        for k, why in got.items():
                            if want["objects"][k] is None:
                                self.assertIsNone(why, k)
                            else:
                                self.assertRegex(why, want["objects"][k], k)
                        bits = {name(int(k.split("-")[0], 16)):
                                {name(int(b, 16)): m for b, m in v.items()}
                                for k, v in found["bits"].items()}
                        self.assertEqual(
                            {k: v for k, v in bits.items()
                             if k.startswith(("dat_", "reloc_", "cnt_"))},
                            want["bits"])

    def test_constant_selects(self):
        for arch in ARCHS:
            with self.subTest(arch=arch):
                patched, report = self.check(arch, "libselect.so")
                got = {func: [becomes(arch, p) for p in ps]
                       for func, ps in patched.items()}
                self.assertEqual(got, SELECTS[arch])
                self.assertEqual({p["kind"] for p in report["patched"]},
                                 {"select"})
                self.assertEqual(
                    [p["by"] for p in patched["opaque_select_paths"]],
                    ["paths"])


class SelectTest(unittest.TestCase):
    """Arch.select on every kind of conditional select, without a
    fixture: each replacement is checked against the instruction."""

    def check(self, arch, code):
        proj = angr.load_shellcode(code, arch, load_address=0x1000,
                                   start_offset=0)
        errors = [e for verdict in ("always", "never")
                  for e in select_patch_errors(
                      proj, 0x1000, len(code), verdict,
                      self.replacement(proj, code, verdict))]
        self.assertEqual(errors, [], code.hex())

    @staticmethod
    def replacement(proj, code, verdict):
        from deopt.native.arch import arch_of
        sel = arch_of(proj).select(
            next(proj.arch.capstone.disasm(code, 0x1000)))
        return getattr(sel, verdict)

    def test_arm64(self):
        # csel, csinc, csinv, csneg; 32 and 64 bits; register 31 (zero)
        # as either operand, and one register in several places.
        for op in (0x1A800000, 0x1A800400, 0x5A800000, 0x5A800400):
            for sf in (0, 0x80000000):
                for rd, rn, rm in ((0, 1, 2), (3, 31, 4), (5, 6, 31),
                                   (7, 31, 31), (8, 8, 9), (10, 11, 10),
                                   (12, 13, 13), (14, 14, 14), (30, 29, 28)):
                    for cond in (0, 11):  # eq, lt
                        word = sf | op | rm << 16 | cond << 12 | rn << 5 | rd
                        with self.subTest(word=f"{word:#010x}"):
                            self.check("aarch64", word.to_bytes(4, "little"))

    def test_x86_64(self):
        # cmovcc r, r: 32 and 64 bits, with and without the prefix that
        # the registers from r8 need, and one register in both places.
        for cc in (0x4, 0xC):  # e, l
            for w in (0, 8):
                for dst, src in ((0, 6), (3, 3), (5, 12), (10, 0), (15, 9),
                                 (4, 1), (11, 11)):
                    rex = 0x40 | w | (dst >> 3) << 2 | src >> 3
                    modrm = 0xC0 | (dst & 7) << 3 | src & 7
                    code = bytes([0x0F, 0x40 | cc, modrm])
                    for full in ([bytes([rex]) + code] if rex != 0x40
                                 else [code, bytes([rex]) + code]):
                        with self.subTest(code=full.hex()):
                            self.check("amd64", full)

    def test_not_selects(self):
        # A destination of register 31 on ARM64 (no effect), a cmov from
        # memory (it reads whatever the condition) and a 16-bit one (it
        # keeps the rest of the destination) are left alone.
        from deopt.native.arch import arch_of
        for arch, code in (("aarch64", (0x1A82003F).to_bytes(4, "little")),
                           ("amd64", bytes.fromhex("0f4506")),
                           ("amd64", bytes.fromhex("660f45d7"))):
            proj = angr.load_shellcode(code, arch, load_address=0x1000,
                                       start_offset=0)
            insn = next(proj.arch.capstone.disasm(code, 0x1000))
            self.assertIsNone(arch_of(proj).select(insn), code.hex())


DIVISIONS = {"__floordiv__", "__mod__", "SDiv", "SMod"}  # claripy's


def ast_ops(e):
    """The operations of the expression e and of all its operands."""
    out, todo, seen = set(), [e], set()
    while todo:
        a = todo.pop()
        if not hasattr(a, "op") or a.hash() in seen:
            continue
        seen.add(a.hash())
        out.add(a.op)
        todo.extend(a.args)
    return out


class KnownBitsTest(unittest.TestCase):
    """bits.py: the bits it says an expression holds, from the bits of
    its symbols, hold for every value of those symbols that agrees with
    them (a solver with no limit of time), on random expressions of 8
    bits over three symbols with every operation it has a rule for."""

    OPS = ("add", "sub", "mul", "and", "or", "xor", "not", "neg", "shl",
           "lshr", "ashr", "rol", "ror", "extract", "zext", "sext", "if",
           "urem", "srem", "udiv", "concat", "reverse", "twice", "thrice",
           "sum")

    def expression(self, rng, vs, depth):
        from angr import claripy
        if depth == 0 or rng.random() < 0.2:
            return (rng.choice(vs) if rng.random() < 0.75
                    else claripy.BVV(rng.getrandbits(8), 8))
        op = rng.choice(self.OPS)
        a = self.expression(rng, vs, depth - 1)
        b = self.expression(rng, vs, depth - 1)
        s = claripy.BVV(rng.randrange(0, 10), 8)
        two = claripy.BVV(1 << rng.randrange(0, 8), 8)
        if a.concrete:  # claripy folds an operation of constants
            a = a + vs[0]
        return {
            "add": lambda: a + b, "sub": lambda: a - b, "mul": lambda: a * b,
            "and": lambda: a & b, "or": lambda: a | b, "xor": lambda: a ^ b,
            "not": lambda: ~a, "neg": lambda: -a, "shl": lambda: a << s,
            "lshr": lambda: a.LShR(s), "ashr": lambda: a >> s,
            "rol": lambda: claripy.RotateLeft(a, s),
            "ror": lambda: claripy.RotateRight(a, s),
            "extract": lambda: claripy.ZeroExt(5, a[6:4]),
            "zext": lambda: claripy.ZeroExt(4, a[3:0]),
            "sext": lambda: claripy.SignExt(4, a[3:0]),
            "if": lambda: claripy.If(rng.choice(
                [a == b, a != b, a[0:0] == 1, claripy.ULT(a, b)]), a, b),
            "urem": lambda: a % two, "srem": lambda: a.SMod(two),
            "udiv": lambda: a // two,
            "concat": lambda: claripy.Concat(a[3:0], b[3:0]),
            "reverse": lambda: claripy.Concat(a, b).reversed[11:4],
            # Terms that a sum holds more than once (claripy flattens
            # (a + b) + (a + b) into a + b + a + b).
            "twice": lambda: (a + b) + (a + b), "thrice": lambda: a + b + a + a,
            "sum": lambda: a + b + vs[0] + vs[1] + vs[0],
        }[op]()

    def test_random(self):
        import random

        from angr import claripy

        from deopt.native import bits
        rng = random.Random(7)
        names = ("a", "b", "c")
        vs = [claripy.BVS(x, 8, explicit_name=True) for x in names]
        known = 0
        for _ in range(400):
            env = {}
            for x in names:
                m = rng.getrandbits(8)
                env[x] = (m, rng.getrandbits(8) & m)
            e = self.expression(rng, vs, rng.randrange(1, 5))
            kb = bits.known(e, env)
            if not kb[0]:
                continue
            known += 1
            solver = claripy.Solver()
            for v, x in zip(vs, names):
                solver.add(v & env[x][0] == env[x][1])
            self.assertFalse(solver.satisfiable(
                extra_constraints=[e & kb[0] != kb[1]]), (e, env, kb))
        self.assertGreater(known, 200)

    def test_join(self):
        from deopt.native import bits
        # Bit 0 is 0 on both ways, bit 1 differs, bit 2 is known on one.
        self.assertEqual(bits.join((0b011, 0b000), (0b111, 0b110)),
                         (0b001, 0))


class DivisionTest(unittest.TestCase):
    """common.shifts: what it puts in place of a division or a remainder
    by a constant power of two, of a shift right and back, and of the bits
    of a mask taken away is proven equal to it for every operand (a solver
    with no limit of time)."""

    def proven(self, new, e):
        from angr import claripy
        self.assertFalse(claripy.Solver().satisfiable(
            extra_constraints=[new != e]), (new, e))

    def test_divisions(self):
        from angr import claripy

        from deopt.native.common import shifts
        for n in (8, 32, 64):
            x = claripy.BVS("x", n)
            for j in sorted({0, 1, 2, 3, n // 2, n - 2, n - 1}):
                c = claripy.BVV(1 << j, n)
                for op, e in (("udiv", x / c), ("urem", x % c),
                              ("sdiv", x.SDiv(c)), ("srem", x.SMod(c))):
                    new = shifts(e)
                    with self.subTest(n=n, j=j, op=op):
                        if op[0] == "s" and j == n - 1:  # c is negative
                            self.assertIs(new, e)
                            continue
                        self.assertFalse(ast_ops(new) & DIVISIONS)
                        self.proven(new, e)

    def test_shifts_back(self):
        from angr import claripy

        from deopt.native.common import shifts
        for n in (8, 32, 64):
            v, m = claripy.BVS("v", n), claripy.BVS("m", n)
            for j in sorted({1, 2, n // 2, n - 1}):
                c = claripy.BVV(1 << j, n)
                for e in (claripy.LShR(v, j) * c, c * (v >> j),
                          claripy.LShR(v, j) << j, (v >> j) << j):
                    new = shifts(e)
                    with self.subTest(n=n, j=j, e=str(e)):
                        self.assertEqual(new.op, "__and__")
                        self.proven(new, e)
            for e in (v - (v & m), v - (m & v), v - (v & 0x5A)):
                new = shifts(e)
                with self.subTest(n=n, e=str(e)):
                    self.assertNotIn("__sub__", ast_ops(new))
                    self.proven(new, e)

    def test_left_alone(self):
        from angr import claripy

        from deopt.native.common import shifts
        x, y = claripy.BVS("x", 32), claripy.BVS("y", 32)
        for e in (x / 3, x % 6, x.SDiv(claripy.BVV(-4 & 0xFFFFFFFF, 32)),
                  x / y, x % 0, x + 2, claripy.LShR(x, 1) * 4,
                  (x >> 2) << 1, x - (y & 3), x * 2, claripy.LShR(x, y) << 1):
            self.assertIs(shifts(e), e, e)

    def test_vex(self):
        # What angr makes of a division by 2 on each instruction set
        # (ARM64's udiv and sdiv, then msub for the remainder; x86-64's
        # div and idiv; 32 and 64 bits) comes out of a state of
        # blank_state with no division left, and ARM64's remainders with
        # no product either.
        from angr import claripy

        from deopt.native.common import blank_state
        a = claripy.BVS("a", 64)
        w = a[31:0]
        two = claripy.BVV(2, 32)
        for arch, code, regs in (
                # mov w14, #2; udiv w12, w11, w14; sdiv w10, w8, w14;
                # mov x14, #4; udiv x1, x2, x14; sdiv x3, x4, x14
                ("aarch64", "4e0080526c09ce1a0a0dce1a8e0080d24108ce9a830cce9a",
                 {"x12": None, "x10": None, "x1": None, "x3": None}),
                # mov w2, #2; udiv w1, w0, w2; msub w3, w1, w2, w0;
                # sdiv w4, w0, w2; msub w5, w4, w2, w0
                ("aarch64", "420080520108c21a2380021b040cc21a8580021b",
                 {"x3": w % two, "x5": w.SMod(two)}),
                # mov ecx, 2; xor edx, edx; div ecx; mov ecx, 4; cdq;
                # idiv ecx; mov rcx, 8; xor edx, edx; div rcx
                ("amd64", "b90200000031d2f7f1b90400000099f7f948c7c10800000031d248f7f1",
                 {"rax": None, "rdx": None})):
            code = bytes.fromhex(code)
            proj = angr.load_shellcode(code, arch, load_address=0x1000,
                                       start_offset=0)
            n = len(list(proj.arch.capstone.disasm(code, 0x1000)))
            first = "x0" if arch == "aarch64" else "rax"
            st = blank_state(proj, 0x1000, {first: a},
                             lambda s, k, a: claripy.BVS("m", k * 8))
            out = proj.factory.successors(st, num_inst=n).all_successors[0]
            for r, want in regs.items():
                e = out.registers.load(r)
                with self.subTest(arch=arch, reg=r):
                    self.assertFalse(ast_ops(e) & DIVISIONS, e)
                    if want is not None:
                        self.assertNotIn("__mul__", ast_ops(e), e)
                        self.proven(e[31:0], want)


class QueryTest(NativeTestCase):
    """check_branch (src/deopt/native/query.py) on the path cases: a branch
    that depends on an argument (keep_paths_guard_on_one_way), one proven
    by the paths (opaque_paths_sub_or) and a select proven by propagation.
    Registers named in the facts are the first argument's, and r9's."""

    # Per instruction set: the register of the facts (the second argument,
    # tested by the branch), another one the branch is not decided by, and
    # the index of the select in opaque_paths_sub_or that is constant.
    SETUP = {"AArch64": ("w1", "w9", 1), "x86-64": ("esi", "r9d", 0)}

    @classmethod
    def setUpClass(cls):
        from deopt.native import analyse, prepare
        cls.fronts, cls.analyses = {}, {}
        for arch, sub in ARCHS.items():
            lib = os.path.join(FIXTURES, "cases", sub, "libpaths.so")
            cls.fronts[arch] = (lib, prepare(lib))
            cls.analyses[arch] = analyse(lib)

    def nth(self, front, func, index, select=False):
        graph = front.graph
        if select:
            xs = [sel.address for n, _insn, sel in front.selects
                  if graph.function_name(n) == func]
        else:
            xs = [last.address for n, last in front.branches
                  if graph.function_name(n) == func]
        return xs[index]

    def ask(self, arch, address, facts=(), claim=None):
        from deopt.native import check_branch
        lib, front = self.fronts[arch]
        return check_branch(lib, address, facts, claim, front=front)

    def test_a_branch_that_depends_on_an_argument(self):
        for arch in ARCHS:
            reg, _other, _sel = self.SETUP[arch]
            front = self.fronts[arch][1]
            a = self.nth(front, "keep_paths_guard_on_one_way", 1)
            with self.subTest(arch=arch):
                r = self.ask(arch, a)
                self.assertEqual((r["verdict"], r["side"]), ("open", None))
                self.assertEqual(r["facts"], [])
                r = self.ask(arch, a, [f"{reg} = 0"])
                self.assertEqual((r["verdict"], r["side"], r["by"]),
                                 ("assumed", "taken", "paths with facts"))
                self.assertEqual(r["facts"], [f"{reg} = 0"])
                r = self.ask(arch, a, [f"{reg} in 1..0xffffffff"])
                self.assertEqual((r["verdict"], r["side"]),
                                 ("assumed", "not-taken"))
                r = self.ask(arch, a, [f"{reg} in 3, 9..20"])
                self.assertEqual((r["verdict"], r["side"]),
                                 ("assumed", "not-taken"))
                # A fact that leaves both sides open is no answer; nor is
                # one that does not hold anywhere.
                r = self.ask(arch, a, [f"{reg} in 0, 5"])
                self.assertEqual(r["verdict"], "open")
                r = self.ask(arch, a, [f"{reg} = 0", f"{reg} = 5"])
                self.assertEqual((r["verdict"], r["side"]),
                                 ("contradicted", None))
                # Claims: the right one is assumed, the wrong one refuted
                # (by the facts), and with no facts the claim stays open.
                r = self.ask(arch, a, [f"{reg} = 0"], "taken")
                self.assertEqual(r["verdict"], "assumed")
                r = self.ask(arch, a, [f"{reg} = 0"], "not taken")
                self.assertEqual((r["verdict"], r["side"]),
                                 ("refuted", "taken"))
                r = self.ask(arch, a, [], "taken")
                self.assertEqual(r["verdict"], "open")

    def test_a_proven_branch(self):
        for arch in ARCHS:
            _reg, other, _sel = self.SETUP[arch]
            front = self.fronts[arch][1]
            b = self.nth(front, "opaque_paths_sub_or", 2)
            with self.subTest(arch=arch):
                r = self.ask(arch, b)
                self.assertEqual((r["verdict"], r["side"], r["by"]),
                                 ("proven", "not-taken", "paths"))
                self.assertTrue(r["assumptions"])
                self.assertEqual(self.ask(arch, b, [], "not-taken")
                                 ["verdict"], "proven")
                r = self.ask(arch, b, [], "taken")
                self.assertEqual((r["verdict"], r["side"]),
                                 ("refuted", "not-taken"))
                # Facts change nothing about a proof; a fact that cannot
                # hold there is said so (r9 is 0 where the block starts).
                r = self.ask(arch, b, [f"{other} = 0"])
                self.assertEqual(r["verdict"], "proven")
                self.assertEqual(r["note"], "the facts were not needed")
                r = self.ask(arch, b, [f"{other} = 7"])
                self.assertEqual(r["verdict"], "proven")
                self.assertIn("cannot hold", r["note"])

    def test_a_select(self):
        for arch in ARCHS:
            _reg, _other, index = self.SETUP[arch]
            front = self.fronts[arch][1]
            c = self.nth(front, "opaque_paths_sub_or", index, select=True)
            with self.subTest(arch=arch):
                r = self.ask(arch, c)
                self.assertEqual(r["kind"], "select")
                self.assertEqual(r["verdict"], "proven")
                holds = r["side"]
                self.assertIn(holds, ("holds", "fails"))
                other = "fails" if holds == "holds" else "holds"
                self.assertEqual(self.ask(arch, c, [], holds)["verdict"],
                                 "proven")
                r = self.ask(arch, c, [], other)
                self.assertEqual((r["verdict"], r["side"]),
                                 ("refuted", holds))

    def test_proven_is_what_deobfuscate_so_patches(self):
        # No branch of a keep_* function is proven (a select may be: the
        # bogus half of the predicates is), and everything proven is
        # patched (the other way round is not asked: a later round proves
        # what an earlier patch decides).
        for arch, sub in ARCHS.items():
            lib, front = self.fronts[arch]
            report = deobfuscate_so(lib, os.path.join(self.tmp, "o.so"))
            patched = {int(p["addr"], 16) for p in report["patched"]}
            addresses = ([last.address for _n, last in front.branches]
                         + [sel.address for _n, _i, sel in front.selects])
            with self.subTest(arch=arch):
                proven = set()
                for a in addresses:
                    r = self.ask(arch, a)
                    if r["verdict"] == "proven":
                        proven.add(a)
                        self.assertFalse(
                            r["kind"] == "branch"
                            and r["function"].startswith("keep_"), r)
                self.assertTrue(proven)
                self.assertLessEqual(proven, patched)

    def test_a_block_that_cannot_run(self):
        from deopt.native import NativeError, check_block
        for arch in ARCHS:
            lib, front = self.fronts[arch]
            graph = front.graph
            last = [(n, i) for n, i in front.branches
                    if graph.function_name(n) == "opaque_paths_sub_or"][2][1]
            analysis = self.analyses[arch]
            junk, kept = front.arch.target(last), front.arch.fall(last)
            with self.subTest(arch=arch):
                r = check_block(lib, junk, analysis=self.analyses[arch])
                self.assertEqual(r["verdict"], "unreachable")
                self.assertEqual(r["block"], f"{junk:#x}")
                self.assertEqual(r["function"], "opaque_paths_sub_or")
                self.assertEqual(len(r["why"]), 1)
                self.assertIn(f"the branch at {last.address:#x} is proven "
                              "never taken", r["why"][0]["because"])
                # An address in the middle of the block is the block's.
                r = check_block(lib, junk + 1,
                                analysis=self.analyses[arch])
                self.assertEqual((r["verdict"], r["block"]),
                                 ("unreachable", f"{junk:#x}"))
                # The other side may run: a path from the function's start.
                r = check_block(lib, kept, analysis=self.analyses[arch])
                self.assertEqual(r["verdict"], "may-run")
                via = r["via"]
                self.assertEqual(via[0]["entry"], "function entry")
                self.assertEqual(via[-1]["block"], f"{kept:#x}")
                self.assertTrue(all(s["function"] == "opaque_paths_sub_or"
                                    for s in via))
                # No block is both: every block of the graph that is not
                # live is unreachable, the others may run.
                for node in analysis.cfg.model.nodes():
                    if node.block is None or not node.size:
                        continue
                    if node.addr in analysis.graph.conflicted:
                        continue
                    want = ("may-run" if node.addr in analysis.graph.live
                            else "unreachable")
                    self.assertEqual(check_block(
                        lib, node.addr, analysis=analysis)["verdict"],
                        want, hex(node.addr))
                with self.assertRaises(NativeError):
                    check_block(lib, 0x10, analysis=self.analyses[arch])

    def test_wrong_questions(self):
        from deopt.native import NativeError
        for arch in ARCHS:
            reg, _other, _sel = self.SETUP[arch]
            front = self.fronts[arch][1]
            a = self.nth(front, "keep_paths_guard_on_one_way", 1)
            with self.subTest(arch=arch):
                for address, facts, claim in (
                        (a + 1, [], None),  # not an instruction
                        (a, ["nonsense"], None),
                        (a, ["rip = 1" if arch == "x86-64" else "pc = 1"],
                         None),  # not a general register
                        (a, [f"{reg} = 0x1ffffffff"], None),  # too wide
                        (a, [f"{reg} in 5..2"], None),  # empty range
                        (a, [f"{reg} = 1, 2"], None),  # needs `in`
                        (a, [], "sometimes")):
                    with self.assertRaises(NativeError, msg=(address, facts,
                                                            claim)):
                        self.ask(arch, address, facts, claim)


class QueryToolTest(unittest.TestCase):
    """check_branch as an agent calls it: over MCP (stdio), and from the
    command line."""

    LIB = os.path.join(FIXTURES, "cases", "libpaths.so")

    def address(self):
        from deopt.native import prepare
        front = prepare(self.LIB)
        return [last.address for n, last in front.branches
                if front.graph.function_name(n)
                == "keep_paths_guard_on_one_way"][1]

    def test_over_mcp(self):
        import asyncio

        try:
            from mcp import ClientSession, StdioServerParameters
            from mcp.client.stdio import stdio_client
        except ImportError as e:
            self.skipTest(f"mcp not installed: {e}")
        address = f"{self.address():#x}"
        params = StdioServerParameters(
            command=sys.executable, args=["-I", "-m", "deopt", "mcp"],
            env=dict(os.environ, PYTHONPATH=os.path.join(ROOT, "src")))

        async def session():
            async with stdio_client(params) as (read, write), \
                    ClientSession(read, write) as s:
                await s.initialize()
                args = {"path": self.LIB, "address": address}
                out = []
                for extra in ({}, {"assume": ["w1 = 0"], "claim": "taken"},
                              {"address": "0x10561"}):
                    out.append(await s.call_tool("check_branch",
                                                 {**args, **extra}))
                for block in ("0x104c0", "0x104b8"):
                    out.append(await s.call_tool(
                        "check_block", {"path": self.LIB, "address": block}))
                return out

        open_, assumed, bad, junk, runs = asyncio.run(session())
        self.assertIn("unreachable", junk.content[0].text)
        self.assertIn("0x104b4 is proven never taken", junk.content[0].text)
        self.assertIn("may-run", runs.content[0].text)
        self.assertIn("function entry", runs.content[0].text)
        self.assertIn("open", open_.content[0].text)
        self.assertIn("assumed, taken side only", assumed.content[0].text)
        self.assertIn("facts (assumed at the start of block",
                      assumed.content[0].text)
        self.assertTrue(getattr(bad, "is_error", getattr(bad, "isError",
                                                         None)))
        self.assertIn("no conditional branch", bad.content[0].text)

    def test_command_line(self):
        import contextlib
        import io

        from deopt.cli import main
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(["check-branch", self.LIB, f"{self.address():#x}",
                         "--assume", "w1 = 0", "--claim", "not-taken"])
        self.assertEqual(code, 0, err.getvalue())
        self.assertIn("refuted, taken side only", out.getvalue())
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(["check-branch", self.LIB, "0x10561"])
        self.assertEqual(code, 1)
        self.assertIn("no conditional branch", err.getvalue())
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(["check-block", self.LIB, "0x104c1"])
        self.assertEqual(code, 0, err.getvalue())
        self.assertIn("(the block starts at 0x104c0)", out.getvalue())
        self.assertIn("unreachable", out.getvalue())


@unittest.skipIf(os.environ.get("DEOPT_NATIVE_QUICK"), "DEOPT_NATIVE_QUICK")
class CJsonTest(NativeTestCase):
    @classmethod
    def setUpClass(cls):
        cls.expected = {}
        for arch, d in ARCHS.items():
            with open(os.path.join(FIXTURES, "cjson", d,
                                   "expected.json")) as f:
                cls.expected[arch] = json.load(f)

    def test_bcf(self):
        for arch, d in ARCHS.items():
            with self.subTest(arch=arch):
                src, out, report = self.run_on("cjson", d, "libcjson.bcf.so")
                before, after = metrics(src)["total"], metrics(out)["total"]
                exp = self.expected[arch]["bcf"]
                print(f"\n{arch} bcf: {before} -> {after}; "
                      f"{len(report['patched'])} patched in "
                      f"{report['seconds']} s", file=sys.stderr)
                self.assertEqual(before, exp["before"])
                # Junk blocks (self-loops once compiled) left reachable:
                # none on ARM64; on x86-64, some predicates guard calls
                # through function pointers, which may read the registers
                # the predicate wrote (see the README).
                for k in ("conditional_branches", "instructions",
                          "self_loops"):
                    self.assertLessEqual(after[k], exp["after"][k], k)

    def test_plain(self):
        for arch, d in ARCHS.items():
            with self.subTest(arch=arch):
                src, _, report = self.run_on("cjson", d, "libcjson.plain.so")
                exp = self.expected[arch]["plain"]
                self.assertEqual(metrics(src)["total"], exp["before"])
                # The build without the obfuscator has only the branches
                # that are constant on every path into them; they were
                # checked by hand.
                got = sorted(p["addr"] for p in report["patched"])
                self.assertEqual(got, exp["patched"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
