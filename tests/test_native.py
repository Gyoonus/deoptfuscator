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
  jumps_x86_64.S) have indirect jumps through tables: no branch they may
  reach is patched, but the function after them has one that is.
- cjson: cJSON with O-LLVM bogus control flow on every block, against the
  same source built without it. Checked against expected.json with
  tests/elfmetrics.py (static; nothing is executed). Takes minutes; set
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
STACK = {"opaque_stack_spill", "opaque_stack_other_memory",
         "opaque_stack_frame_pointer", "opaque_stack_slot_part"}


def changed_bytes(a, b):
    with open(a, "rb") as f:
        x = f.read()
    with open(b, "rb") as f:
        y = f.read()
    assert len(x) == len(y)
    return {i for i in range(len(x)) if x[i] != y[i]}


def patch_kind(arch, addr, code):
    """"jump" if code starts with an unconditional direct jump, "nop" if
    it is only nops, else None."""
    import capstone
    md = (capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64)
          if arch == "x86-64"
          else capstone.Cs(capstone.CS_ARCH_ARM64, capstone.CS_MODE_ARM))
    insns = list(md.disasm(code, addr))
    if sum(i.size for i in insns) != len(code):
        return None
    if (insns[0].mnemonic in ("b", "jmp")
            and insns[0].op_str.lstrip("#").startswith("0x")):
        return "jump"
    if all(i.mnemonic == "nop" for i in insns):
        return "nop"
    return None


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

    def run_on(self, *parts):
        src = os.path.join(FIXTURES, *parts)
        out = os.path.join(self.tmp, os.path.basename(src))
        report = deobfuscate_so(src, out)
        check_errors(self, report)
        return src, out, report


class CasesTest(NativeTestCase):
    def check(self, arch, lib):
        src, out, report = self.run_on("cases", ARCHS[arch], lib)
        self.assertEqual(report["arch"], arch)
        patched = {}
        for p in report["patched"]:
            patched.setdefault(p["function"], []).append(p)
        for func, ps in patched.items():
            self.assertFalse((func or "").startswith("keep_"),
                             f"{lib}: data-dependent branch patched in "
                             f"{func}: {ps}")
        # Only the patched instructions changed, each to a jump or nops of
        # the same length.
        obj = __import__("angr").Project(
            src, auto_load_libs=False,
            main_opts={"base_addr": 0}).loader.main_object
        ranges = set()
        for p in report["patched"]:
            off = obj.addr_to_offset(int(p["addr"], 16))
            code = bytes.fromhex(p["bytes"])
            ranges |= set(range(off, off + len(code)))
            self.assertTrue(patch_kind(report["arch"], int(p["addr"], 16),
                                       code), p)
        changed = changed_bytes(src, out)
        self.assertLessEqual(changed, ranges)
        for p in report["patched"]:
            off = obj.addr_to_offset(int(p["addr"], 16))
            n = len(bytes.fromhex(p["bytes"]))
            self.assertTrue(changed & set(range(off, off + n)), p)
        return patched

    def test_O0_patches_nothing_data_dependent(self):
        for arch in ARCHS:
            with self.subTest(arch=arch):
                self.check(arch, "libcases.O0.so")

    def test_O2_patches_the_opaque_predicates_only(self):
        for arch in ARCHS:
            with self.subTest(arch=arch):
                patched = self.check(arch, "libcases.O2.so")
                for func in ("opaque_bcf", "opaque_across_call",
                             "opaque_volatile_stack"):
                    self.assertIn(func, patched)
                    self.assertEqual({p["verdict"] for p in patched[func]},
                                     {"not-taken"}, patched[func])

    def test_fold_only_dead_computations(self):
        for arch in ARCHS:
            with self.subTest(arch=arch):
                patched = self.check(arch, "libfold.so")
                folds = {f for f in patched if f.startswith("fold_")}
                self.assertEqual(folds, FOLDS[arch])
                for func in folds:
                    self.assertEqual({p["by"] for p in patched[func]},
                                     {"dead-computation"}, patched[func])

    def test_stack_slots(self):
        for arch in ARCHS:
            with self.subTest(arch=arch):
                patched = self.check(arch, "libstack.so")
                self.assertEqual(set(patched), STACK)
                for func in STACK:
                    self.assertEqual(
                        [(p["verdict"], p["by"]) for p in patched[func]],
                        [("not-taken", "propagation")], patched[func])

    def test_unresolved_jumps(self):
        for arch in ARCHS:
            with self.subTest(arch=arch):
                patched = self.check(arch, "libjumps.so")
                self.assertEqual(set(patched), {"opaque_after_jumps"})

    def test_paths_start_from_propagated_values(self):
        for arch in ARCHS:
            with self.subTest(arch=arch):
                patched = self.check(arch, "libpaths.so")
                self.assertEqual(set(patched), {"opaque_paths_sub_or"})
                self.assertIn(("not-taken", "paths"),
                              [(p["verdict"], p["by"])
                               for p in patched["opaque_paths_sub_or"]])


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
