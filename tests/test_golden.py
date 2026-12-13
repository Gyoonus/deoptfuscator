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

GoldenTest also runs v2 on the 2buntu app with its dex magic changed to 039:
its code uses no dex 039 feature, so the result must be the same.
Dex039FixtureTest runs v2 on tests/fixtures/dex039 (made by
scripts/make_dex039_fixture.py): counter-based predicates in a dex 039 file
next to an interface default method, invoke-super of it, call sites and a
method handle that names a counter.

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
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

import dexmetrics  # noqa: E402

FIXTURES = os.path.join(HERE, "fixtures", "2buntu")
OBFUSCAPK_FIXTURES = sorted(
    os.path.dirname(p) for p in
    glob.glob(os.path.join(HERE, "fixtures", "obfuscapk", "*", "expected.json")))
OBFUSCATED = os.path.join(FIXTURES, "obfuscated.apk")
DEX039 = os.path.join(HERE, "fixtures", "dex039", "obfuscated.apk")
DEX039_CLASS = "Lorg/deoptfuscator/fixture/{};"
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
        # The same app as dex 039: only the magic changes, which neither the
        # checksum nor the signature covers. The code uses no feature of dex
        # 037 or later, so redex-all runs every pass on it.
        as_039 = os.path.join(cls.tmpdir, "obfuscated-039.apk")
        with zipfile.ZipFile(OBFUSCATED) as src, \
                zipfile.ZipFile(as_039, "w") as dst:
            for info in src.infolist():
                data = src.read(info.filename)
                if info.filename == "classes.dex":
                    data = b"dex\n039\0" + data[8:]
                dst.writestr(info, data)
        cls.as_039 = {}
        for config in ("default", "aggressive"):
            out = os.path.join(cls.tmpdir, f"v2-{config}-039.apk")
            proc = subprocess.run(
                [sys.executable, os.path.join(ROOT, "deoptfuscator.py"),
                 as_039, "-o", out, "--json", "--config",
                 os.path.join(ROOT, "config", f"{config}.json")],
                check=True, capture_output=True, text=True)
            cls.as_039[config] = (json.loads(proc.stdout),
                                  dexmetrics.measure(out))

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

    def test_runs_every_pass_on_dex_039_without_its_features(self):
        # Dex 037 and later input gets the whole config when its code does
        # not use those versions' features, and so the same result.
        for config, (result, metrics) in self.as_039.items():
            with self.subTest(config=config):
                self.assertEqual(result["dex_version"], 39)
                self.assertEqual(result["skipped_passes"], [])
                self.assertEqual(metrics, self.metrics[f"v2-{config}"])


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


class Dex039FixtureTest(unittest.TestCase):
    """Dex 039 input: redex-all must read it, and DeoptfuscatorPass must
    keep a counter that a method handle names."""

    @classmethod
    def setUpClass(cls):
        cls.tmpdir = tempfile.mkdtemp(prefix="deoptfuscator-test-")
        cls.obfuscated = dexmetrics.measure(DEX039)
        cls.runs = {}
        for config in ("default", "aggressive"):
            out = os.path.join(cls.tmpdir, f"v2-{config}.apk")
            report = os.path.join(cls.tmpdir, f"v2-{config}.report.json")
            proc = subprocess.run(
                [sys.executable, os.path.join(ROOT, "deoptfuscator.py"),
                 DEX039, "-o", out, "--json", "--report", report, "--config",
                 os.path.join(ROOT, "config", f"{config}.json")],
                check=True, capture_output=True, text=True)
            with open(report, encoding="utf-8") as f:
                cls.runs[config] = (json.loads(proc.stdout), json.load(f),
                                    dexmetrics.measure(out), out)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmpdir, ignore_errors=True)

    def test_reads_and_writes_dex_039(self):
        for config, (result, _, _, out) in self.runs.items():
            with self.subTest(config=config):
                self.assertEqual(result["dex_version"], 39)
                with zipfile.ZipFile(out) as apk:
                    self.assertEqual(apk.read("classes.dex")[:8],
                                     b"dex\n039\0")
                subprocess.run([APKSIGNER, "verify", out], check=True)

    def test_leaves_out_the_passes_that_do_not_support_its_features(self):
        # The fixture uses them, so redex-all stops at the first pass that
        # does not declare dex 039, and the driver runs the others alone.
        self.assertEqual(self.runs["default"][0]["skipped_passes"],
                         ["LocalDcePass", "DedupBlocksPass",
                          "ReduceGotosPass"])
        self.assertIn("ReBindRefsPass",
                      self.runs["aggressive"][0]["skipped_passes"])

    def test_removes_the_counters_no_handle_names(self):
        square = DEX039_CLASS.format("Square")
        for config, (_, report, metrics, _) in self.runs.items():
            with self.subTest(config=config):
                self.assertEqual(
                    sorted(f["field"] for f in report["removed_fields"]),
                    [f"{square}.a:I", f"{square}.b:I"])
                self.assertEqual(report["parity_tests_resolved"], 2)
                # Handles' predicate stays.
                self.assertEqual(self.obfuscated["opaque_branches"], 3)
                self.assertEqual(metrics["opaque_branches"], 1)
                self.assertEqual(self.obfuscated["counter_updates"], 3)
                self.assertEqual(metrics["counter_updates"], 1)

    def test_keeps_the_counter_a_method_handle_names(self):
        handles = DEX039_CLASS.format("Handles")
        for config, (_, report, _, _) in self.runs.items():
            kept = {f["field"]: f["reason"]
                    for f in report["kept_candidates"]}
            with self.subTest(config=config):
                self.assertEqual(kept[f"{handles}.c:I"],
                                 "named by a method handle")
                self.assertIn(f"{handles}.d:I", kept)

    def test_removes_the_dead_values(self):
        # LocalDcePass does not run on this input; DeoptfuscatorDeadValuesPass
        # removes the constant loads that the folded predicates leave.
        square = "org.deoptfuscator.fixture.Square."
        expected = {
            square + "<clinit>:()V": ["return-void"],
            square + "area:()I": ["iget", "mul-int/2addr", "return"],
            square + "describe:()Ljava/lang/String;": [
                "invoke-super", "move-result-object", "return-object"],
        }
        for config, (_, _, metrics, out) in self.runs.items():
            with self.subTest(config=config):
                self.assertEqual(self.obfuscated["instructions"], 66)
                self.assertEqual(metrics["instructions"], 46)
                with tempfile.TemporaryDirectory() as tmp:
                    dex = os.path.join(tmp, "classes.dex")
                    with zipfile.ZipFile(out) as apk, open(dex, "wb") as f:
                        f.write(apk.read("classes.dex"))
                    bodies = {name: [op for op, _ in body] for name, body
                              in dexmetrics.method_bodies(dex)}
                for name, ops in expected.items():
                    self.assertEqual(bodies[name], ops, name)

    def test_keeps_the_newer_dex_features(self):
        for config, (_, _, metrics, out) in self.runs.items():
            with self.subTest(config=config):
                self.assertEqual(metrics["methods"],
                                 self.obfuscated["methods"])
                with tempfile.TemporaryDirectory() as tmp:
                    dex = os.path.join(tmp, "classes.dex")
                    with zipfile.ZipFile(out) as apk, open(dex, "wb") as f:
                        f.write(apk.read("classes.dex"))
                    ops = {op for _, body in dexmetrics.method_bodies(dex)
                           for op, _ in body}
                self.assertLessEqual(
                    {"invoke-super", "invoke-custom", "invoke-polymorphic",
                     "const-method-handle", "const-method-type"}, ops)


if __name__ == "__main__":
    unittest.main(verbosity=2)
