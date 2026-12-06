#!/usr/bin/env python3
"""Tests of deobfuscate-so (src/deopt/native) on tests/fixtures/native/.

- cases: hand-written soundness cases. No branch of a keep_* function may
  be patched; the opaque predicates in opaque_* must be (at -O2), and the
  branches of fold_* (fold.S) folded as dead computations.
- cjson: cJSON with O-LLVM bogus control flow on every block, against the
  same source built without it. Checked against cjson/expected.json with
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
NOP = 0xD503201F


def changed_words(a, b):
    with open(a, "rb") as f:
        x = f.read()
    with open(b, "rb") as f:
        y = f.read()
    assert len(x) == len(y)
    return {i for i in range(0, len(x), 4) if x[i:i + 4] != y[i:i + 4]}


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
    def check(self, lib):
        src, out, report = self.run_on("cases", lib)
        patched = {}
        for p in report["patched"]:
            patched.setdefault(p["function"], []).append(p)
        for func, ps in patched.items():
            self.assertFalse((func or "").startswith("keep_"),
                             f"{lib}: data-dependent branch patched in "
                             f"{func}: {ps}")
        # Only the patched words changed, each to b or nop.
        obj = __import__("angr").Project(
            src, auto_load_libs=False,
            main_opts={"base_addr": 0}).loader.main_object
        offsets = {obj.addr_to_offset(int(p["addr"], 16))
                   for p in report["patched"]}
        self.assertEqual(changed_words(src, out), offsets)
        for p in report["patched"]:
            word = int(p["word"], 16)
            self.assertTrue(word == NOP or word >> 26 == 0b000101, p)
        return patched

    def test_O0_patches_nothing_data_dependent(self):
        self.check("libcases.O0.so")

    def test_O2_patches_the_opaque_predicates_only(self):
        patched = self.check("libcases.O2.so")
        for func in ("opaque_bcf", "opaque_across_call"):
            self.assertIn(func, patched)
            self.assertEqual({p["verdict"] for p in patched[func]},
                             {"not-taken"}, patched[func])

    def test_fold_only_dead_computations(self):
        patched = self.check("libfold.so")
        folds = {f for f in patched if f.startswith("fold_")}
        self.assertEqual(folds, {"fold_dead_mul", "fold_overwritten",
                                 "fold_got_load", "fold_callee_ignores",
                                 "fold_plt_local_ignores_x8"})
        for func in folds:
            self.assertEqual({p["by"] for p in patched[func]},
                             {"dead-computation"}, patched[func])


@unittest.skipIf(os.environ.get("DEOPT_NATIVE_QUICK"), "DEOPT_NATIVE_QUICK")
class CJsonTest(NativeTestCase):
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(FIXTURES, "cjson", "expected.json")) as f:
            cls.expected = json.load(f)

    def test_bcf(self):
        src, out, report = self.run_on("cjson", "libcjson.bcf.so")
        before, after = metrics(src)["total"], metrics(out)["total"]
        exp = self.expected["bcf"]
        print(f"\nbcf: {before} -> {after}; {len(report['patched'])} "
              f"patched in {report['seconds']} s", file=sys.stderr)
        self.assertEqual(before, exp["before"])
        # Every junk block (a self-loop once compiled) is unreachable.
        self.assertEqual(after["self_loops"], 0)
        for k in ("conditional_branches", "instructions"):
            self.assertLessEqual(after[k], exp["after"][k], k)

    def test_plain(self):
        src, _, report = self.run_on("cjson", "libcjson.plain.so")
        exp = self.expected["plain"]
        self.assertEqual(metrics(src)["total"], exp["before"])
        # The build without the obfuscator has only the branches that are
        # constant on every path into them; they were checked by hand.
        got = sorted(p["addr"] for p in report["patched"])
        self.assertEqual(got, exp["patched"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
