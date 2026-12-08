#!/usr/bin/env python3
"""Golden test: v2 must remove at least as much obfuscation as v1 did.

tests/fixtures/2buntu/obfuscated.apk is the 2buntu app protected with
counter-based control-flow obfuscation; v1-deobfuscated.apk is what the
original ART-based Deoptfuscator (v1) produced from it in 2020. This test
runs v2 on the obfuscated APK and compares the three with dexmetrics.py.

ObfuscapkFixturesTest covers the fixtures made by scripts/make_fixtures.sh
(tests/fixtures/obfuscapk/<app>/): open-source apps obfuscated with
Obfuscapk's control-flow obfuscators. v2 must not do worse than the metrics
recorded in each expected.json when the fixture was made.

Needs redex-all (on PATH or $REDEX), zipalign, apksigner and dexdump.
Run: python3 tests/test_golden.py
"""

import glob
import json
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
OBFUSCAPK_FIXTURES = sorted(
    os.path.dirname(p) for p in
    glob.glob(os.path.join(HERE, "fixtures", "obfuscapk", "*", "expected.json")))
OBFUSCATED = os.path.join(FIXTURES, "obfuscated.apk")
V1_OUTPUT = os.path.join(FIXTURES, "v1-deobfuscated.apk")
# On Windows, apksigner is apksigner.bat, which only a PATH search with
# PATHEXT finds.
APKSIGNER = shutil.which("apksigner") or "apksigner"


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
            subprocess.run([APKSIGNER, "verify", apk], check=True)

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


class ObfuscapkFixturesTest(unittest.TestCase):
    """Open-source apps obfuscated with Obfuscapk (scripts/make_fixtures.sh)."""

    @classmethod
    def setUpClass(cls):
        if not OBFUSCAPK_FIXTURES:
            raise unittest.SkipTest(
                "no fixtures in tests/fixtures/obfuscapk "
                "(run scripts/make_fixtures.sh)")
        cls.tmpdir = tempfile.mkdtemp(prefix="deoptfuscator-test-")
        cls.results = {}
        for fixture in OBFUSCAPK_FIXTURES:
            name = os.path.basename(fixture)
            with open(os.path.join(fixture, "expected.json")) as f:
                expected = json.load(f)
            measured = {}
            for kind in ("original", "obfuscated"):
                out = os.path.join(cls.tmpdir, f"{name}-v2-{kind}.apk")
                subprocess.run(
                    [sys.executable, os.path.join(ROOT, "deoptfuscator.py"),
                     os.path.join(fixture, f"{kind}.apk"), "-o", out],
                    check=True)
                measured[f"v2-{kind}"] = dexmetrics.measure(out)
            measured["obfuscated"] = dexmetrics.measure(
                os.path.join(fixture, "obfuscated.apk"))
            cls.results[name] = (expected, measured)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmpdir, ignore_errors=True)

    def test_outputs_are_signed(self):
        for name in self.results:
            for kind in ("original", "obfuscated"):
                apk = os.path.join(self.tmpdir, f"{name}-v2-{kind}.apk")
                with self.subTest(app=name, apk=kind):
                    subprocess.run([APKSIGNER, "verify", apk], check=True)

    def test_not_worse_than_recorded(self):
        for name, (expected, measured) in self.results.items():
            recorded = expected["metrics"]["v2-obfuscated"]
            got = measured["v2-obfuscated"]
            with self.subTest(app=name):
                self.assertLessEqual(got["branches"], recorded["branches"])
                self.assertLessEqual(got["instructions"],
                                     recorded["instructions"])

    def test_no_residual_branches_beyond_recorded(self):
        # Branches left after deobfuscation, compared with v2 run on the
        # unobfuscated original (Redex's own cleanup as the baseline).
        for name, (expected, measured) in self.results.items():
            rec = expected["metrics"]
            recorded = rec["v2-obfuscated"]["branches"] - rec["v2-original"]["branches"]
            got = (measured["v2-obfuscated"]["branches"]
                   - measured["v2-original"]["branches"])
            with self.subTest(app=name):
                self.assertLessEqual(got, recorded)

    def test_keeps_all_methods(self):
        for name, (_, measured) in self.results.items():
            with self.subTest(app=name):
                self.assertEqual(measured["v2-obfuscated"]["methods"],
                                 measured["obfuscated"]["methods"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
