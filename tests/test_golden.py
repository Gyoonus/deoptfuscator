#!/usr/bin/env python3
"""Golden test: v2 must remove at least as much obfuscation as v1 did.

tests/fixtures/2buntu/obfuscated.apk is the 2buntu app protected with
counter-based control-flow obfuscation; v1-deobfuscated.apk is what the
original ART-based Deoptfuscator (v1) produced from it in 2020. This test
runs v2 on the obfuscated APK and compares the three with dexmetrics.py.

Needs redex-all (on PATH or $REDEX), zipalign, apksigner and dexdump.
Run: python3 tests/test_golden.py
"""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

import dexmetrics  # noqa: E402

FIXTURES = os.path.join(HERE, "fixtures", "2buntu")
OBFUSCATED = os.path.join(FIXTURES, "obfuscated.apk")
V1_OUTPUT = os.path.join(FIXTURES, "v1-deobfuscated.apk")


class GoldenTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmpdir = tempfile.mkdtemp(prefix="deoptfuscator-test-")
        cls.metrics = {
            "obfuscated": dexmetrics.measure(OBFUSCATED),
            "v1": dexmetrics.measure(V1_OUTPUT),
        }
        for config in ("default", "aggressive"):
            out = os.path.join(cls.tmpdir, f"v2-{config}.apk")
            subprocess.run(
                [sys.executable, os.path.join(ROOT, "deoptfuscator.py"),
                 OBFUSCATED, "-o", out, "--config",
                 os.path.join(ROOT, "config", f"{config}.json")],
                check=True)
            cls.metrics[f"v2-{config}"] = dexmetrics.measure(out)
        cls.print_table()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmpdir, ignore_errors=True)

    @classmethod
    def print_table(cls):
        keys = ["opaque_branches", "switches", "counter_updates",
                "instructions", "methods"]
        names = list(cls.metrics)
        print()
        print(f"{'':16}" + "".join(f"{n:>14}" for n in names))
        for key in keys:
            print(f"{key:16}" +
                  "".join(f"{cls.metrics[n][key]:>14}" for n in names))

    def test_outputs_are_signed(self):
        for config in ("default", "aggressive"):
            apk = os.path.join(self.tmpdir, f"v2-{config}.apk")
            subprocess.run(["apksigner", "verify", apk], check=True)

    def test_not_worse_than_v1(self):
        v1 = self.metrics["v1"]
        for config in ("default", "aggressive"):
            v2 = self.metrics[f"v2-{config}"]
            with self.subTest(config=config):
                self.assertLessEqual(v2["opaque_branches"],
                                     v1["opaque_branches"])
                self.assertLessEqual(v2["switches"], v1["switches"])
                self.assertLessEqual(v2["counter_updates"],
                                     v1["counter_updates"])

    def test_removes_every_opaque_predicate(self):
        # Regression guard: v2 resolves all 585 predicates of this app.
        for config in ("default", "aggressive"):
            v2 = self.metrics[f"v2-{config}"]
            with self.subTest(config=config):
                self.assertEqual(v2["opaque_branches"], 0)
                self.assertEqual(v2["counter_updates"], 0)

    def test_keeps_all_methods(self):
        # The default config only cleans up method bodies.
        self.assertEqual(self.metrics["v2-default"]["methods"],
                         self.metrics["obfuscated"]["methods"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
