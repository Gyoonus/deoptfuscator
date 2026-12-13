#!/usr/bin/env python3
"""Tests of the agent tools (src/deopt): the tools on the 2buntu fixture
(and on the dex 039 one), renaming rules, the names file, the driver's
checks of the input, and the MCP server over stdio.

Needs androguard and mcp (pip install -e .); deobfuscate also needs
redex-all (on PATH or $REDEX) and is skipped without it. Nothing is
executed: the fixture is only parsed.
Run: python3 tests/test_agent.py
"""

import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "src"))

try:
    from deopt.names import Names, names_path
    from deopt.tools import ToolError, Workspace
except ImportError as e:  # androguard or mcp missing
    raise unittest.SkipTest(f"agent tools not importable: {e}") from e

FIXTURE = os.path.join(HERE, "fixtures", "2buntu", "obfuscated.apk")
# No counter-based predicates (Obfuscapk's are of another kind).
NO_COUNTERS = os.path.join(HERE, "fixtures", "obfuscapk", "ringdroid",
                           "obfuscated.apk")
# Dex 039: default methods, call sites and method handles (README there).
DEX039 = os.path.join(HERE, "fixtures", "dex039", "obfuscated.apk")
FIXTURE_PKG = "Lorg/deoptfuscator/fixture/"
HELPER = "Lo/ˎˎ;"  # SQLiteOpenHelper of the "twobuntu" database
PROVIDER = "Lo/ˏˏ;"  # the manifest's ContentProvider
LISTENER = "Lo/ˋᐝ$if;"  # interface implemented by ArticleListActivity
REDEX = os.environ.get("REDEX") or shutil.which("redex-all")


class ToolsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="deopt-agent-test-")
        self.apk = os.path.join(self.tmp, "app.apk")
        shutil.copyfile(FIXTURE, self.apk)
        self.ws = Workspace()
        self.p, _, _ = self.ws.open(self.apk)

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def id_of(self, desc, member=None):
        k = self.p.classes[desc]
        if member is None:
            return k.id
        return next(m.id for m in (*k.methods.values(), *k.fields.values())
                    if m.key == f"{desc}->{member}")

    def test_overview(self):
        text = self.ws.overview(self.apk)
        self.assertIn("package: com.nsr.story", text)
        self.assertIn(f"provider {self.id_of(PROVIDER)} {PROVIDER}", text)
        self.assertIn("(launcher)", text)

    def test_ids_are_stable(self):
        again, _, _ = Workspace().open(self.apk)
        self.assertEqual({k: v.id for k, v in self.p.classes.items()},
                         {k: v.id for k, v in again.classes.items()})

    def test_show_tags_references_and_overrides(self):
        k = self.p.classes[HELPER]
        on_create = k.methods[("onCreate",
                               "(Landroid/database/sqlite/SQLiteDatabase;)V")]
        text = self.ws.show(self.apk, on_create.id)
        self.assertIn("CREATE TABLE article", text)
        # The opaque predicates read the class's counter fields.
        counter = next(f for f in k.fields.values() if f.desc == "I")
        self.assertIn(f"# {counter.id}", text)
        if self.p.platform.jar:
            self.assertIn("overrides Landroid/database/sqlite/"
                          "SQLiteOpenHelper;", text)

    def test_targets_by_id_descriptor_and_java_name(self):
        cid = self.id_of(HELPER)
        for target in (cid, HELPER, "o.ˎˎ"):
            self.assertTrue(self.ws.show(self.apk, target, outline=True)
                            .startswith(f"class {cid} "), target)
        with self.assertRaises(ToolError):
            self.ws.show(self.apk, "com.example.Nope")

    def test_search_and_xrefs(self):
        text = self.ws.search(self.apk, "CREATE TABLE", kind="string")
        self.assertIn("CREATE TABLE article", text)
        text = self.ws.xrefs(self.apk, LISTENER)
        self.assertIn("Lcom/nsr/story/ArticleListActivity;", text)

    def test_rename_class_and_inner_classes(self):
        outer = "Lo/ˋᐝ;"
        self.ws.rename(self.apk, outer, "com.twobuntu.ui.ArticleListFragment")
        self.ws.rename(self.apk, LISTENER, "ArticleSelectedListener")
        text = self.ws.show(self.apk, LISTENER, outline=True)
        self.assertIn("Lcom/twobuntu/ui/ArticleListFragment$"
                      "ArticleSelectedListener;", text)
        # A simple name keeps the package given before.
        self.ws.rename(self.apk, outer, "ArticleList")
        self.assertIn("Lcom/twobuntu/ui/ArticleList;",
                      self.ws.show(self.apk, outer, outline=True))
        # Names are shared with the deobfuscated copy.
        copy = os.path.join(self.tmp, "app_deobfuscated.apk")
        shutil.copyfile(self.apk, copy)
        self.assertIn("Lcom/twobuntu/ui/ArticleList;",
                      self.ws.show(copy, outer, outline=True))

    def test_rename_method_renames_its_family(self):
        mid = self.id_of(LISTENER, "ॱ(J)V")
        impl = self.id_of("Lcom/nsr/story/ArticleListActivity;", "ॱ(J)V")
        message = self.ws.rename(self.apk, mid, "onArticleSelected")
        self.assertIn(impl, message)
        self.assertIn("onArticleSelected(J)V",
                      self.ws.show(self.apk, impl, max_lines=2))
        self.ws.rename(self.apk, impl, "")
        self.assertNotIn("onArticleSelected",
                         self.ws.show(self.apk, LISTENER))

    def test_rename_refusals(self):
        if self.p.platform.jar:
            on_create = self.id_of(PROVIDER, "onCreate()Z")
            with self.assertRaisesRegex(ToolError, "fixed by the platform"):
                self.ws.rename(self.apk, on_create, "init")
        self.ws.rename(self.apk, PROVIDER, "ArticleProvider")
        with self.assertRaisesRegex(ToolError, "already a class"):
            self.ws.rename(self.apk, HELPER, "ArticleProvider")
        with self.assertRaisesRegex(ToolError, "not a valid"):
            self.ws.rename(self.apk, HELPER, "class")
        fields = [f for f in self.p.classes[HELPER].fields.values()]
        self.ws.rename(self.apk, fields[0].id, "counter")
        with self.assertRaisesRegex(ToolError, "already named"):
            self.ws.rename(self.apk, fields[1].id, "counter")

    def test_rename_takes_java_identifiers(self):
        # Java allows '$' (javac's synthetic names have it) and contextual
        # keywords as member names; agents use both.
        fields = list(self.p.classes[HELPER].fields.values())
        self.ws.rename(self.apk, fields[0].id, "this$0")
        self.ws.rename(self.apk, fields[1].id, "record")
        with self.assertRaisesRegex(ToolError, "not a valid"):
            self.ws.rename(self.apk, PROVIDER, "record")
        # An inner class given as Outer$Inner is told to give Inner only.
        with self.assertRaisesRegex(ToolError, "without '\\$'"):
            self.ws.rename(self.apk, LISTENER, "ArticleListFragment$Listener")

    def test_parallel_renames_are_all_kept(self):
        # Agents call tools in parallel; no rename may be lost.
        fields = [*self.p.classes[HELPER].fields.values(),
                  *self.p.classes[PROVIDER].fields.values()]
        with ThreadPoolExecutor(8) as pool:
            list(pool.map(lambda f: self.ws.rename(self.apk, f.id,
                                                   f"field_{f.id}"), fields))
        saved = Names(names_path(self.apk)).data["fields"]
        self.assertEqual(len(saved), len(fields))

    def test_unreadable_file(self):
        bad = os.path.join(self.tmp, "bad.apk")
        with open(bad, "wb") as f:
            f.write(b"PK\x03\x04 not really a zip")
        with self.assertRaisesRegex(ToolError, "bad.apk"):
            self.ws.overview(bad)

    def test_native_tools_without_angr(self):
        # Without the [native] extra each native tool says how to get it,
        # although the modules that do the work import angr when loaded.
        # A child process, with angr made unimportable, keeps this one's
        # modules as they are.
        code = (
            "import sys\n"
            "sys.modules['angr'] = None\n"
            "sys.path.insert(0, sys.argv[2])\n"
            "from deopt.tools import ToolError, Workspace\n"
            "ws = Workspace()\n"
            "lib, out = sys.argv[1], sys.argv[3]\n"
            "for call in (lambda: ws.deobfuscate_so(lib, out),\n"
            "             lambda: ws.check_branch(lib, '0x0'),\n"
            "             lambda: ws.check_block(lib, '0x0')):\n"
            "    try:\n"
            "        call()\n"
            "    except ToolError as e:\n"
            "        print(e)\n")
        lib = os.path.join(HERE, "fixtures", "native", "cases",
                           "libcases.O2.so")
        out = os.path.join(self.tmp, "lib_deobfuscated.so")
        r = subprocess.run([sys.executable, "-c", code, lib,
                            os.path.join(ROOT, "src"), out],
                           capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines(),
                         ["native support needs angr: pip install "
                          "'deoptfuscator[native]'"] * 3)
        self.assertFalse(os.path.exists(out))

    def test_export_proguard(self):
        self.ws.rename(self.apk, HELPER, "com.twobuntu.db.ArticleHelper")
        text = self.ws.export_names(self.apk)
        path = os.path.join(self.tmp, "app.mapping.txt")
        self.assertIn(path, text)
        with open(path, encoding="utf-8") as f:
            self.assertIn("com.twobuntu.db.ArticleHelper -> o.ˎˎ:", f.read())

    @unittest.skipUnless(REDEX, "needs redex-all")
    def test_deobfuscate(self):
        os.environ.setdefault("REDEX", REDEX)
        self.ws.rename(self.apk, HELPER, "ArticleHelper")
        text = self.ws.deobfuscate(self.apk)
        out = os.path.join(self.tmp, "app_deobfuscated.apk")
        self.assertIn(f"wrote {out} (unsigned", text)
        self.assertIn("counter fields removed: 146", text)
        self.assertTrue(os.path.exists(
            os.path.join(self.tmp, "app_deobfuscated.report.json")))
        q, _, _ = self.ws.open(out)
        on_create = q.classes[HELPER].methods[
            ("onCreate", "(Landroid/database/sqlite/SQLiteDatabase;)V")]
        code = self.ws.show(out, on_create.id)
        self.assertNotIn("if-", code)  # the opaque predicates are gone
        self.assertIn("Lo/ArticleHelper;", code)

    @unittest.skipUnless(REDEX, "needs redex-all")
    def test_deobfuscate_command(self):
        # The tool is also a subcommand, for agents that only have a shell.
        import contextlib
        import io

        from deopt.cli import main

        os.environ.setdefault("REDEX", REDEX)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(main(["deobfuscate", self.apk]), 0)
        self.assertIn("counter fields removed: 146", out.getvalue())
        self.assertTrue(os.path.exists(
            os.path.join(self.tmp, "app_deobfuscated.apk")))

    @unittest.skipUnless(REDEX, "needs redex-all")
    def test_deobfuscate_command_json(self):
        os.environ.setdefault("REDEX", REDEX)
        code, out, _ = run_cli(["deobfuscate", self.apk, "--json"])
        self.assertEqual(code, 0)
        result = json.loads(out)
        self.assertEqual(result["output"],
                         os.path.join(self.tmp, "app_deobfuscated.apk"))
        self.assertFalse(result["signed"])
        self.assertEqual(result["summary"]["counter_fields_removed"], 146)
        self.assertEqual(result["summary"]["opaque_predicates_resolved"],
                         585)
        with open(result["report"], encoding="utf-8") as f:
            self.assertEqual(len(json.load(f)["removed_fields"]), 146)

    @unittest.skipUnless(REDEX, "needs redex-all")
    def test_driver_json_and_report(self):
        # deoptfuscator APK ... is the driver (deoptfuscator.py).
        report = os.path.join(self.tmp, "pass-report.json")
        out_apk = os.path.join(self.tmp, "out.apk")
        code, out, err = run_cli([self.apk, "-o", out_apk, "--no-sign",
                                  "--redex", REDEX, "--json",
                                  "--report", report])
        self.assertEqual(code, 0, err)
        result = json.loads(out)  # stdout holds the JSON object only
        self.assertEqual(result["output"], out_apk)
        self.assertEqual(result["report"], report)
        self.assertEqual(result["summary"]["counter_fields_removed"], 146)
        self.assertIn("[1/3] redex", err)  # progress goes to stderr
        with open(report, encoding="utf-8") as f:
            self.assertEqual(len(json.load(f)["removed_fields"]), 146)

    @unittest.skipUnless(REDEX, "needs redex-all")
    def test_deobfuscate_without_counters(self):
        os.environ.setdefault("REDEX", REDEX)
        apk = os.path.join(self.tmp, "ringdroid.apk")
        shutil.copyfile(NO_COUNTERS, apk)
        text = self.ws.deobfuscate(apk)
        self.assertIn("counter fields removed: 0", text)
        self.assertIn("No counter field was removed", text)

    def test_json_errors(self):
        missing = os.path.join(self.tmp, "missing.apk")
        code, out, err = run_cli(["deobfuscate", missing, "--json"])
        self.assertEqual(code, 1)
        self.assertIn("error", json.loads(out))
        self.assertIn("error:", err)
        no_redex = os.path.join(self.tmp, "no-redex-all")
        code, out, _ = run_cli([self.apk, "--no-sign", "--json", "--redex",
                                no_redex])
        self.assertEqual(code, 1)
        # The path is named on Windows too, whose own message does not.
        self.assertIn(no_redex, json.loads(out)["error"])
        # The agent tools also say where to get redex-all.
        from unittest import mock
        with mock.patch.dict(os.environ, REDEX=no_redex):
            code, out, _ = run_cli(["deobfuscate", self.apk, "--json"])
        self.assertEqual(code, 1)
        error = json.loads(out)["error"]
        self.assertIn(no_redex, error)
        self.assertIn("scripts/build_redex.sh", error)

    def test_json_on_a_code_page_stdout(self):
        # Windows writes pipes in its ANSI code page, which lacks most
        # characters obfuscators use (U+02BC is not in cp1252): the JSON the
        # jadx plugin reads must still come out, as UTF-8.
        import subprocess
        env = dict(os.environ, PYTHONIOENCODING="cp1252",
                   PYTHONPATH=os.path.join(ROOT, "src"))
        missing = os.path.join(self.tmp, "oʼ.apk")
        no_redex = os.path.join(self.tmp, "redex-all-ʼ")
        for argv, name in [(["deobfuscate", missing, "--json"], missing),
                           ([self.apk, "--no-sign", "--json", "--redex",
                             no_redex], no_redex)]:
            proc = subprocess.run(
                [sys.executable, "-c",
                 "import sys; from deopt.cli import main; "
                 "sys.exit(main(sys.argv[1:]))", *argv],
                env=env, capture_output=True, check=False)
            self.assertEqual(proc.returncode, 1, proc.stderr)
            self.assertIn(name, json.loads(proc.stdout.decode("utf-8"))["error"])

    @unittest.skipIf(os.name == "nt", "a shell script stands in for "
                     "redex-all")
    def test_macos_quarantine_hint(self):
        # A release tarball downloaded with a browser: macOS kills redex-all.
        from unittest import mock

        from deopt.tools import load_driver
        driver = load_driver()
        bundle = os.path.join(self.tmp, "deoptfuscator macos")
        os.makedirs(os.path.join(bundle, "bin"))
        os.makedirs(os.path.join(bundle, "lib"))
        open(os.path.join(bundle, "lib", "libjsoncpp.dylib"), "w").close()
        redex = os.path.join(bundle, "bin", "redex-all")
        with open(redex, "w") as f:
            f.write("#!/bin/sh\nkill -9 $$\n")
        os.chmod(redex, 0o755)
        fix = f"xattr -dr com.apple.quarantine '{bundle}'"
        for platform, marked, hinted in [("darwin", True, True),
                                         ("darwin", False, False),
                                         ("linux", True, False)]:
            with mock.patch.object(driver.sys, "platform", platform), \
                    mock.patch.object(driver, "quarantined",
                                      lambda path, m=marked: m), \
                    self.assertRaises(driver.Error) as cm:
                driver.deobfuscate(self.apk, os.path.join(self.tmp, "out.apk"),
                                   redex=redex, sign=False,
                                   log=lambda *a: None)
            self.assertEqual(fix in str(cm.exception), hinted,
                             (platform, marked, str(cm.exception)))


class Dex039Test(unittest.TestCase):
    """The tools and the driver's input checks on dex 038 and 039 input."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="deopt-agent-test-")
        self.apk = os.path.join(self.tmp, "app.apk")
        shutil.copyfile(DEX039, self.apk)
        self.ws = Workspace()
        self.p, _, _ = self.ws.open(self.apk)

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def code(self, cls):
        k = self.p.classes[FIXTURE_PKG + cls + ";"]
        return self.ws.show(self.apk, k.id)

    def member(self, cls, name):
        k = self.p.classes[FIXTURE_PKG + cls + ";"]
        return next(m for m in (*k.methods.values(), *k.fields.values())
                    if m.name == name)

    def test_shows_the_new_instructions(self):
        # androguard alone shows const-method-handle's operand as the method
        # with the handle's index, and the others as None or numbers.
        c = self.member("Handles", "c")
        self.assertIn("const-method-handle v0, static-get@"
                      f"{FIXTURE_PKG}Handles;->c:I  # {c.id}",
                      self.code("Handles"))
        boot = self.member("Sites", "boot")
        sites = self.code("Sites")
        self.assertIn(
            'invoke-custom v1, call_site_0("square", (I)I, 7)@'
            f"{FIXTURE_PKG}Sites;->boot(Ljava/lang/invoke/MethodHandles$Lookup;"
            "Ljava/lang/String;Ljava/lang/invoke/MethodType;I)"
            f"Ljava/lang/invoke/CallSite;  # {boot.id}", sites)
        self.assertIn(
            "invoke-polymorphic v1, v2, Ljava/lang/invoke/MethodHandle;->"
            "invokeExact([Ljava/lang/Object;)Ljava/lang/Object;, (I)I", sites)
        self.assertIn("const-method-type v0, (I)I", sites)
        describe = self.member("Shape", "describe")
        self.assertIn(f"invoke-super v2, {FIXTURE_PKG}Shape;->describe()"
                      f"Ljava/lang/String;  # {describe.id}",
                      self.code("Square"))

    def test_xrefs_of_handles_and_call_sites(self):
        # The getter handle reads c when it is invoked; the call site calls
        # its bootstrap method.
        c = self.member("Handles", "c")
        text = self.ws.xrefs(self.apk, c.id)
        self.assertRegex(text, r"read in: 1\n  m\d+ \S+->counter\(\)")
        boot = self.member("Sites", "boot")
        self.assertIn("->run(I)I", self.ws.xrefs(self.apk, boot.id))

    @unittest.skipUnless(REDEX, "needs redex-all")
    def test_deobfuscate(self):
        os.environ.setdefault("REDEX", REDEX)
        text = self.ws.deobfuscate(self.apk)
        self.assertIn("1 dex file(s), dex 039)", text)
        self.assertIn("passes left out (the code uses features of dex 037 "
                      "or later, which redex-all does not let them run on): "
                      "LocalDcePass, DedupBlocksPass, ReduceGotosPass; "
                      "dead constants, moves and arithmetic are still "
                      "removed", text)
        self.assertIn("counter fields removed: 2;", text)
        self.assertIn("1 x named by a method handle", text)

    def test_driver_reads_the_dex_version(self):
        from deopt.tools import load_driver
        driver = load_driver()
        dex = {}
        for name, apk in (("dex039", DEX039), ("2buntu", FIXTURE)):
            dex[name] = os.path.join(self.tmp, name + ".dex")
            with zipfile.ZipFile(apk) as zf, open(dex[name], "wb") as f:
                f.write(zf.read("classes.dex"))
        self.assertEqual(driver.input_dex_version([dex["dex039"]]), 39)
        self.assertEqual(driver.input_dex_version([dex["2buntu"]]), 35)
        with self.assertRaises(driver.Error) as cm:
            driver.input_dex_version([dex["2buntu"], dex["dex039"]])
        self.assertIn("different versions (2buntu.dex 035, dex039.dex 039)",
                      str(cm.exception))
        # An APK with a dex version redex-all cannot read fails before
        # redex-all runs, and says which versions it reads.
        newer = os.path.join(self.tmp, "newer.apk")
        with zipfile.ZipFile(newer, "w") as zf:
            zf.writestr("classes.dex", b"dex\n040\0" + bytes(104))
        with self.assertRaises(driver.Error) as cm:
            driver.deobfuscate(newer, os.path.join(self.tmp, "out.apk"),
                               redex=os.path.join(self.tmp, "no-redex-all"),
                               sign=False, log=lambda *a: None)
        self.assertEqual(str(cm.exception), "classes.dex is dex 040; "
                         "redex-all reads dex 035, 037, 038, 039")

    @unittest.skipIf(os.name == "nt", "a shell script stands in for "
                     "redex-all")
    def test_driver_runs_again_without_unsupported_passes(self):
        # The stand-in stops as redex-all does at a pass that does not
        # support the code's dex 039 features, and copies the dex otherwise.
        from deopt.tools import load_driver
        driver = load_driver()
        redex = os.path.join(self.tmp, "redex-all")
        configs = os.path.join(self.tmp, "configs")
        with open(redex, "w") as f:
            f.write(f"""#!/bin/sh
if [ "$1" = --show-passes ]; then
  printf '30: DeoptfuscatorDeadValuesPass\\n31: DeoptfuscatorPass\\n'
  exit 0
fi
while [ $# -gt 0 ]; do
  case "$1" in
    --config) config=$2; shift 2 ;;
    --proguard-config) shift 2 ;;
    --outdir) out=$2; shift 2 ;;
    *) dex=$1; shift ;;
  esac
done
cat "$config" >> '{configs}'
if grep -q LocalDcePass "$config"; then
  echo "Input APK has dex39 features that this pass LocalDcePass doesn't \\
support" >&2
  exit 134
fi
cp "$dex" "$out/classes.dex"
""")
        os.chmod(redex, 0o755)
        logged = []
        result = driver.deobfuscate(self.apk,
                                    os.path.join(self.tmp, "out.apk"),
                                    redex=redex, sign=False,
                                    log=logged.append)
        self.assertEqual(result["skipped_passes"],
                         ["LocalDcePass", "DedupBlocksPass",
                          "ReduceGotosPass"])
        self.assertIn("      the code uses dex 039 features, which "
                      "LocalDcePass does not support; running again with "
                      "only the passes that support them", logged)
        self.assertIn("      DeoptfuscatorDeadValuesPass runs in place of "
                      "LocalDcePass", logged)
        with open(configs, encoding="utf-8") as f:
            self.assertEqual(f.read().count('"passes"'), 2)
        # Another failure is reported as it is.
        with open(redex, "w") as f:
            f.write("#!/bin/sh\necho 'no space left' >&2\nexit 1\n")
        with self.assertRaises(driver.Error) as cm:
            driver.deobfuscate(self.apk, os.path.join(self.tmp, "out.apk"),
                               redex=redex, sign=False, log=lambda *a: None)
        self.assertNotIsInstance(cm.exception, driver.NewDexFeatures)
        self.assertIn("no space left", str(cm.exception))

    @unittest.skipIf(os.name == "nt", "a shell script stands in for "
                     "redex-all")
    def test_driver_refuses_an_older_redex_all_on_dex_039(self):
        # v2.4's redex-all has no DeoptfuscatorDeadValuesPass, and runs every
        # pass on dex 039 code instead of stopping.
        from deopt.tools import load_driver
        driver = load_driver()
        redex = os.path.join(self.tmp, "redex-all")
        ran = os.path.join(self.tmp, "ran")
        with open(redex, "w") as f:
            f.write(f"""#!/bin/sh
if [ "$1" = --show-passes ]; then
  echo '31: DeoptfuscatorPass'
  exit 0
fi
touch '{ran}'
exit 1
""")
        os.chmod(redex, 0o755)
        with self.assertRaises(driver.Error) as cm:
            driver.deobfuscate(self.apk, os.path.join(self.tmp, "out.apk"),
                               redex=redex, sign=False, log=lambda *a: None)
        self.assertIn("is older than this script (it has no "
                      "DeoptfuscatorDeadValuesPass)", str(cm.exception))
        self.assertFalse(os.path.exists(ran))

    @unittest.skipIf(os.name == "nt", "a shell script stands in for "
                     "redex-all")
    def test_driver_prefers_its_own_redex_all(self):
        # In the release tarball, bin/redex-all comes before one on PATH,
        # which may be another release's; $REDEX or --redex comes first.
        from unittest import mock

        from deopt.tools import load_driver
        driver = load_driver()
        root, other = (os.path.join(self.tmp, d) for d in ("pkg", "path"))
        for d in (os.path.join(root, "bin"), other):
            os.makedirs(d)
            path = os.path.join(d, "redex-all")
            with open(path, "w") as f:
                f.write("#!/bin/sh\n")
            os.chmod(path, 0o755)
        bundled = os.path.join(root, "bin", "redex-all")
        with mock.patch.object(driver, "ROOT", root), \
                mock.patch.dict(os.environ, {"PATH": other}):
            self.assertEqual(driver.find_tool("redex-all"), bundled)
            self.assertEqual(driver.find_tool("redex-all", "/x/redex-all"),
                             "/x/redex-all")
            os.remove(bundled)
            self.assertEqual(driver.find_tool("redex-all"),
                             os.path.join(other, "redex-all"))

    def test_driver_config_for_dex_039(self):
        from deopt.tools import load_driver
        driver = load_driver()
        default = os.path.join(driver.ROOT, "config", "default.json")
        self.assertEqual(driver.config_for_version(default, 35, self.tmp),
                         (default, []))
        with open(default, encoding="utf-8") as f:
            passes = json.load(f)["redex"]["passes"]
        # First the whole config: redex-all checks whether the code uses
        # the features of dex 037 and later.
        path, skipped = driver.config_for_version(default, 39, self.tmp)
        self.assertEqual(skipped, [])
        with open(path, encoding="utf-8") as f:
            config = json.load(f)
        self.assertEqual(config["redex"]["passes"], passes)
        self.assertEqual(config["support_dex_version"], 39)
        # Then, if it does, the passes that support them.
        path, skipped = driver.config_for_version(default, 39, self.tmp,
                                                  new_features=True)
        self.assertEqual(skipped, ["LocalDcePass", "DedupBlocksPass",
                                   "ReduceGotosPass"])
        with open(path, encoding="utf-8") as f:
            config = json.load(f)
        # DeoptfuscatorDeadValuesPass takes LocalDcePass's places.
        self.assertEqual(config["redex"]["passes"], [
            "DeoptfuscatorPass", "ConstantPropagationPass",
            "DeoptfuscatorDeadValuesPass", "CopyPropagationPass",
            "ConstantPropagationPass", "DeoptfuscatorDeadValuesPass",
            "RegAllocPass", "ClassReorderingPass"])
        self.assertEqual(config["support_dex_version"], 39)
        # A config of one's own gets ClassReorderingPass, which redex-all
        # requires for dex 037 and later input, and loses the other passes.
        own = os.path.join(self.tmp, "own.json")
        with open(own, "w", encoding="utf-8") as f:
            json.dump({"redex": {"passes": ["DeoptfuscatorPass",
                                            "PeepholePass"]}}, f)
        path, _ = driver.config_for_version(own, 37, self.tmp)
        with open(path, encoding="utf-8") as f:
            config = json.load(f)
        self.assertEqual(config["redex"]["passes"],
                         ["DeoptfuscatorPass", "PeepholePass",
                          "ClassReorderingPass"])
        path, skipped = driver.config_for_version(own, 37, self.tmp,
                                                  new_features=True)
        with open(path, encoding="utf-8") as f:
            config = json.load(f)
        self.assertEqual(skipped, ["PeepholePass"])
        self.assertEqual(config["redex"]["passes"],
                         ["DeoptfuscatorPass", "ClassReorderingPass"])
        self.assertEqual(config["support_dex_version"], 37)


class FakeClaude:
    """Stands in for anthropic.Anthropic: lists models, and answers each id a
    request lists with `answer(id)` (or declines when `refuse(question)`)."""

    MODELS = (("test-sonnet-old", "sonnet", "active", 2025),
              ("test-sonnet-new", "sonnet", "active", 2026),
              ("test-sonnet-retiring", "sonnet", "deprecated", 2027),
              ("test-opus", "opus", "active", 2026))

    def __init__(self, answer=None, refuse=None):
        import datetime
        import types

        self.calls = []
        self.answer = answer or (lambda i: ("Recovered" if i[0] == "c"
                                            else "recovered") + i.upper())
        self.refuse = refuse or (lambda question: False)
        models = [types.SimpleNamespace(
            id=i, line=line, lifecycle=state,
            created_at=datetime.datetime(year, 1, 1,
                                         tzinfo=datetime.timezone.utc))
            for i, line, state, year in self.MODELS]
        self.models = types.SimpleNamespace(list=lambda: iter(models))
        self.beta = types.SimpleNamespace(
            messages=types.SimpleNamespace(create=self.create))

    def create(self, **kw):
        import types

        self.calls.append(kw)
        question = kw["messages"][0]["content"][1]["text"]
        usage = types.SimpleNamespace(input_tokens=1000, output_tokens=100,
                                      cache_read_input_tokens=0,
                                      cache_creation_input_tokens=0)
        if self.refuse(question):
            return types.SimpleNamespace(
                model=kw["model"], stop_reason="refusal", content=[],
                stop_details=types.SimpleNamespace(category="cyber"),
                usage=usage)
        ids = question.split(": ", 1)[1].split(", ")
        names = [{"id": i, "name": self.answer(i), "reason": f"uses of {i}"}
                 for i in ids]
        return types.SimpleNamespace(
            model=kw["model"], stop_reason="end_turn", usage=usage,
            content=[types.SimpleNamespace(type="thinking", thinking=""),
                     types.SimpleNamespace(type="text", text=json.dumps(
                         {"names": names}))])


class SuggestTest(unittest.TestCase):
    """suggest-names (src/deopt/suggest.py), with a stand-in for the Claude
    API: nothing is sent. The fixture's code is read as Deoptfuscator's
    result says: a cached result.json with no counter field removed stands
    in for running redex-all (except in test_uses_the_deobfuscated_copy)."""

    def setUp(self):
        from deopt import suggest

        self.s = suggest
        self.tmp = tempfile.mkdtemp(prefix="deopt-suggest-test-")
        self.apk = os.path.join(self.tmp, "app.apk")
        shutil.copyfile(FIXTURE, self.apk)
        self.cache = os.path.join(self.tmp, "cache")
        self.ws = Workspace()
        self.p, _, _ = self.ws.open(self.apk)

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def fake_result(self, removed=0):
        """A cached Deoptfuscator result for the fixture (as the jadx plugin
        writes it)."""
        from deopt import __version__

        work = os.path.join(self.cache, f"{self.s.sha256_file(self.apk)}-"
                                        f"{__version__}")
        os.makedirs(work, exist_ok=True)
        with open(os.path.join(work, "result.json"), "w") as f:
            json.dump({"counter_fields_removed": removed,
                       "opaque_predicates_resolved": 0,
                       "candidates_kept": 0}, f)
        return work

    def suggest(self, targets=(), **kw):
        kw.setdefault("cache_dir", self.cache)
        return self.s.suggest_names(self.ws, self.apk, targets, **kw)

    def test_dry_run(self):
        self.fake_result()
        prompts = os.path.join(self.tmp, "prompts")
        r = self.suggest(dry_run=True, prompts_dir=prompts)
        self.assertGreater(r["requests"], 10)
        self.assertEqual(r["code"], self.apk)
        files = sorted(os.listdir(prompts))
        self.assertEqual(len(files), r["requests"])
        text = read_all(prompts)
        asked = set(re.findall(r"[cmf]\d+", " ".join(
            re.findall(r"^Name these ids: (.*)$", text, re.MULTILINE))))
        k = self.p.classes[PROVIDER]
        by_name = {m.name: m.id for m in (*k.methods.values(),
                                          *k.fields.values())}
        self.assertIn(k.id, asked)
        self.assertIn(by_name["ˏ"], asked)  # obfuscated field
        self.assertNotIn(by_name["query"], asked)  # platform's name
        self.assertNotIn(by_name["<init>"], asked)
        self.assertNotIn("  # m", text)  # no reference comments
        est = r["estimate"]
        # No model given: both lines, the default first.
        self.assertEqual(list(est["cost_usd"]), ["opus", "sonnet"])
        self.assertEqual(r["default_model"], "opus")
        self.assertGreater(est["cost_usd"]["opus"], est["cost_usd"]["sonnet"])
        self.assertFalse(os.path.exists(names_path(self.apk)))
        self.assertIn("nothing was sent", self.s.format_result(r))
        self.assertIn("with opus (the default)", self.s.format_result(r))
        r = self.suggest(dry_run=True, prompts_dir=prompts, model="sonnet")
        self.assertEqual(list(r["estimate"]["cost_usd"]), ["sonnet"])
        self.assertNotIn("default_model", r)
        # The fixture's classes named after Windows devices are asked about.
        self.assertIn(self.p.classes["Lo/AUX;"].id, asked)

    def test_eval_script(self):
        # tests/eval_suggest.py, with the stand-in: it answers every class
        # with its expected name and every member wrongly.
        import collections
        import contextlib
        import io
        from unittest import mock

        sys.path.insert(0, HERE)
        import eval_suggest as ev

        expected = ev.load_expected()
        self.assertEqual(collections.Counter(k for k, _ in expected),
                         {"class": 36, "method": 73, "field": 69})
        truth = {}
        for (kind, key), name in expected.items():
            x = (self.p.classes[key] if kind == "class"
                 else ev._member(self.p, kind, key))
            truth[x.id] = name
        self.fake_result()
        api = FakeClaude(answer=lambda i: truth.get(i, "Other").upper()
                         if i[0] == "c" else "wrongName")
        out = os.path.join(self.tmp, "eval.json")
        argv = ["--model", "sonnet", "--yes", "--cache-dir", self.cache,
                "--out", out]
        with mock.patch.object(self.s, "make_client", return_value=api), \
                contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(ev.main(argv), 0)
        with open(out, encoding="utf-8") as f:
            res = json.load(f)
        s = res["summary"]
        self.assertEqual(s["all"]["n"], 178)
        self.assertEqual(s["class"]["asked"], 36)  # Lo/AUX; included
        self.assertEqual(s["class"]["exact"], 36)  # case is ignored
        self.assertEqual(s["method"]["asked"], 72)  # one is synthetic
        self.assertEqual(s["method"]["exact"], 0)
        self.assertEqual(res["answered_by"], {"test-sonnet-new":
                                              res["requests"]})
        self.assertEqual(res["requests"], len(api.calls))
        self.assertIsNotNone(res["cost_usd"])
        self.assertFalse(os.path.exists(names_path(self.apk)))

    def test_reads_a_cached_copy_as_it_is(self):
        # jadx loads the plugin's copy in place of the APK: suggest-names on
        # that copy must not deobfuscate it again.
        from unittest import mock

        work = self.fake_result(removed=3)
        copy = os.path.join(work, "app.apk")
        shutil.copyfile(self.apk, copy)
        with mock.patch.object(self.ws, "run_deobfuscate",
                               side_effect=AssertionError("ran redex-all")):
            r = self.s.suggest_names(self.ws, copy, [PROVIDER], dry_run=True,
                                     cache_dir=os.path.join(self.tmp, "x"))
        self.assertEqual(r["code"], copy)
        self.assertEqual(r["counter_fields_removed"], 3)
        self.assertTrue(r["prompts"].startswith(work))
        # A file that only looks like one is deobfuscated as usual.
        with open(os.path.join(work, "result.json"), "w") as f:
            json.dump({"counter_fields_removed": 0}, f)
        self.assertIsNone(self.s._cached_copy(copy))

    def test_obfuscated_names(self):
        ob = self.s.obfuscated
        for name in ("a", "ab", "ˏ", "ॱॱ", "new", "int", "while"):
            self.assertTrue(ob(name), name)
        for name in ("Con", "aUX", "nul", "COM1", "lpt9"):
            self.assertTrue(ob(name, cls=True), name)
            self.assertFalse(ob(name), name)  # a field may be called con
        for name in ("abc", "query", "Console", "COM0", "News", "Integer"):
            self.assertFalse(ob(name, cls=True), name)

    def test_writes_names_with_their_source(self):
        self.fake_result()
        api = FakeClaude()
        field = f"{PROVIDER}->ˏ:{HELPER}"
        r = self.suggest([LISTENER, field], model="sonnet", client=api,
                         yes=True)
        listener = self.p.classes[LISTENER]
        method = next(iter(listener.methods.values()))
        self.assertEqual(len(api.calls), 2)  # two families
        kw = api.calls[0]
        self.assertEqual(kw["model"], "test-sonnet-new")  # newest active
        self.assertEqual(kw["fallbacks"], "default")
        self.assertEqual(kw["output_config"]["format"]["schema"],
                         self.s.SCHEMA)
        family = kw["messages"][0]["content"][0]
        self.assertNotIn("cache_control", family)  # see Request.content
        questions = sorted(c["messages"][0]["content"][1]["text"]
                           for c in api.calls)
        field_id = self.p.classes[PROVIDER].fields[("ˏ", HELPER)].id
        self.assertEqual(questions, sorted([
            f"Name these ids: {listener.id}, {method.id}",
            f"Name these ids: {field_id}"]))
        self.assertEqual(r["written"], 3)
        self.assertEqual({s["status"] for s in r["suggestions"]}, {"written"})
        self.assertEqual(sorted(s["descriptor"] for s in r["suggestions"]),
                         sorted([LISTENER, method.key, field]))
        self.assertEqual(r["answered_by"], {"test-sonnet-new": 2})
        n = Names(names_path(self.apk))
        self.assertEqual(n.data["classes"][LISTENER]["name"],
                         "Recovered" + listener.id.upper())
        entry = n.data["methods"][method.key]
        self.assertEqual(entry["source"], "test-sonnet-new")
        self.assertEqual(entry["note"], f"uses of {method.id}")
        shown = self.ws.show(self.apk, method.id)
        self.assertIn("suggested by test-sonnet-new", shown)
        # A person's rename replaces the suggestion and its note.
        self.ws.rename(self.apk, method.id, "onArticleSelected")
        entry = Names(names_path(self.apk)).data["methods"][method.key]
        self.assertEqual(entry, {"name": "onArticleSelected"})

    def test_names_recorded_before_are_kept(self):
        self.fake_result()
        listener = self.p.classes[LISTENER]
        method = next(iter(listener.methods.values()))
        self.ws.rename(self.apk, method.id, "onArticleSelected")
        with self.assertRaises(ToolError) as cm:
            self.suggest([method.id], model="sonnet", client=FakeClaude(),
                         yes=True)
        self.assertIn("already named", str(cm.exception))
        api = FakeClaude()
        self.suggest([LISTENER], model="sonnet", client=api, yes=True)
        question = api.calls[0]["messages"][0]["content"][1]["text"]
        self.assertEqual(question, f"Name these ids: {listener.id}")
        self.assertIn("onArticleSelected",
                      api.calls[0]["messages"][0]["content"][0]["text"])
        # Constructors and platform overrides (known from android.jar) are
        # refused as targets.
        k = self.p.classes[PROVIDER]
        for name in ("<init>", "query") if self.p.platform.jar else \
                ("<init>",):
            m = next(x for x in k.methods.values() if x.name == name)
            with self.assertRaises(ToolError):
                self.suggest([m.id], model="sonnet", client=api, yes=True)

    def test_answers_are_cached(self):
        self.fake_result()
        api = FakeClaude()
        first = self.suggest([PROVIDER], model="opus", client=api, yes=True,
                             write=False)
        self.assertEqual(len(api.calls), 1)
        self.assertEqual({s["status"] for s in first["suggestions"]},
                         {"suggested"})
        again = self.suggest([PROVIDER], model="opus", client=api, yes=True,
                             write=False)
        self.assertEqual(len(api.calls), 1)
        self.assertEqual(again["cached"], 1)
        self.assertEqual(first["suggestions"], again["suggestions"])
        self.assertFalse(os.path.exists(names_path(self.apk)))

    def test_asks_before_spending(self):
        self.fake_result()
        api = FakeClaude()
        dear = (1000.0, 1000.0)  # USD per million tokens
        with self.assertRaises(ToolError) as cm:
            self.suggest([PROVIDER], model="opus", client=api, price=dear)
        self.assertIn("--yes", str(cm.exception))
        asked = []
        with self.assertRaises(ToolError):
            self.suggest([PROVIDER], model="opus", client=api, price=dear,
                         confirm=lambda text: asked.append(text) or False)
        self.assertIn("Claude API", asked[0])
        self.assertEqual(api.calls, [])
        # An unknown price asks too; a cheap request does not.
        with self.assertRaises(ToolError):
            self.suggest([PROVIDER], model="claude-unknown-x", client=api)
        self.suggest([PROVIDER], model="opus", client=api, write=False)
        self.assertEqual(len(api.calls), 1)
        # No model chosen: the newest opus, whose answer is cached by now.
        r = self.suggest([PROVIDER], client=api)
        self.assertEqual((r["model"], r["cached"]), ("test-opus", 1))
        self.assertEqual(len(api.calls), 1)

    def test_refusals_and_bad_names(self):
        self.fake_result()
        api = FakeClaude(answer=lambda i: "class" if i[0] == "f" else
                         "Ok" + i)
        k = self.p.classes[PROVIDER]
        field = next(f for f in k.fields.values() if f.name == "ˏ")
        r = self.suggest([LISTENER, field.id], model="sonnet", client=api,
                         yes=True)
        statuses = {s["id"]: s["status"] for s in r["suggestions"]}
        self.assertIn("not a valid Java", statuses[field.id])
        listener = self.p.classes[LISTENER]
        self.assertEqual(statuses[listener.id], "written")
        # A class gets a simple name: a package or '$' is not taken.
        api = FakeClaude(answer=lambda i: "com.x.Thing" if i[0] == "c" else
                         "ok" + i)
        r = self.suggest([PROVIDER], model="sonnet", client=api, yes=True)
        provider = self.p.classes[PROVIDER].id
        self.assertEqual({s["id"]: s["status"] for s in r["suggestions"]}
                         [provider], "not written: not a simple class name")
        # A declined request is reported and not retried from the cache.
        api2 = FakeClaude(refuse=lambda q: True)
        r = self.suggest([PROVIDER], model="sonnet", client=api2, yes=True)
        self.assertEqual(r["problems"][0]["refusal"], "cyber")
        self.assertEqual({s["status"] for s in r["suggestions"]},
                         {"no answer"})

    def test_missing_credentials(self):
        self.fake_result()
        api = FakeClaude()

        def no_auth():
            raise TypeError('"Could not resolve authentication method. ..."')
        api.models.list = no_auth
        with self.assertRaises(ToolError) as cm:
            self.suggest([PROVIDER], model="sonnet", client=api, yes=True)
        self.assertIn("ANTHROPIC_API_KEY", str(cm.exception))

    def test_needs_deoptfuscator(self):
        # No cached result and no redex-all: no suggestions, even dry runs.
        from unittest import mock
        no_redex = os.path.join(self.tmp, "no-redex-all")
        with mock.patch.dict(os.environ, REDEX=no_redex):
            code, out, _ = run_cli(["suggest-names", self.apk, "--dry-run",
                                    "--cache-dir", self.cache, "--json"])
        self.assertEqual(code, 1)
        error = json.loads(out)["error"]
        self.assertIn("redex-all", error)
        self.assertIn("scripts/build_redex.sh", error)

    def test_command(self):
        self.fake_result()
        code, out, err = run_cli(["suggest-names", self.apk, PROVIDER,
                                  "--dry-run", "--cache-dir", self.cache,
                                  "--json"])
        self.assertEqual(code, 0, err)
        r = json.loads(out)
        self.assertEqual(r["requests"], 1)
        self.assertIn("estimate", r)
        # Targets in a file (the jadx plugin's way), with the arguments'.
        listing = os.path.join(self.tmp, "targets.txt")
        field = f"{PROVIDER}->ˏ:{HELPER}"
        with open(listing, "w", encoding="utf-8") as f:
            f.write(f"{field}\n\n{LISTENER}\n")
        code, out, err = run_cli(["suggest-names", self.apk, PROVIDER,
                                  "--targets-file", listing, "--dry-run",
                                  "--cache-dir", self.cache, "--json"])
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["requests"], 2)  # two families
        code, out, err = run_cli(["suggest-names", self.apk, "--targets-file",
                                  listing + ".missing", "--dry-run",
                                  "--cache-dir", self.cache, "--json"])
        self.assertEqual(code, 1)
        self.assertIn("cannot read", json.loads(out)["error"])
        from unittest import mock
        env = {k: v for k, v in os.environ.items()
               if k != "DEOPTFUSCATOR_MODEL"}
        dry = ["suggest-names", self.apk, PROVIDER, "--dry-run",
               "--cache-dir", self.cache, "--json"]
        with mock.patch.dict(os.environ, env, clear=True):
            code, out, err = run_cli(dry)
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["default_model"], "opus")
        with mock.patch.dict(os.environ, {**env,
                                          "DEOPTFUSCATOR_MODEL": "sonnet"},
                             clear=True):
            code, out, err = run_cli(dry)
        self.assertEqual(code, 0, err)
        self.assertEqual(list(json.loads(out)["estimate"]["cost_usd"]),
                         ["sonnet"])

    def test_real_sdk_request(self):
        # The request the anthropic package builds from suggest-names'
        # arguments, over a mock transport (nothing leaves this process).
        try:
            import anthropic
            import httpx2
        except ImportError:
            self.skipTest("needs the anthropic package (deoptfuscator[llm])")
        self.fake_result()
        seen = []

        def handler(request):
            seen.append(request)
            if request.url.path == "/v1/models":
                return httpx2.Response(200, json={
                    "data": [{"id": "test-opus", "type": "model",
                              "display_name": "Test", "line": "opus",
                              "lifecycle": "active",
                              "created_at": "2026-01-01T00:00:00Z"}],
                    "has_more": False, "first_id": "test-opus",
                    "last_id": "test-opus"})
            body = json.loads(request.content)
            ids = body["messages"][0]["content"][1]["text"].split(": ")[1]
            names = [{"id": i, "name": "recovered" + i.upper(), "reason": "r"}
                     for i in ids.split(", ")]
            return httpx2.Response(200, json={
                "id": "msg_test", "type": "message", "role": "assistant",
                "model": body["model"], "stop_reason": "end_turn",
                "stop_sequence": None,
                "content": [{"type": "text",
                             "text": json.dumps({"names": names})}],
                "usage": {"input_tokens": 10, "output_tokens": 5}})

        client = anthropic.Anthropic(
            api_key="test-key-not-real", max_retries=0,
            http_client=anthropic.DefaultHttpxClient(
                transport=httpx2.MockTransport(handler)))
        field = f"{PROVIDER}->ˏ:{HELPER}"
        r = self.suggest([field], model="opus", client=client, yes=True)
        self.assertEqual(r["model"], "test-opus")
        self.assertEqual([s["status"] for s in r["suggestions"]], ["written"])
        message = seen[-1]
        self.assertIn(self.s.FALLBACK_BETA, message.headers["anthropic-beta"])
        body = json.loads(message.content)
        self.assertEqual(body["fallbacks"], "default")
        self.assertEqual(body["output_config"]["effort"], "medium")
        self.assertEqual(body["output_config"]["format"]["type"],
                         "json_schema")
        self.assertNotIn("cache_control", json.dumps(body))

    @unittest.skipUnless(REDEX, "needs redex-all")
    def test_uses_the_deobfuscated_copy(self):
        from unittest import mock
        os.environ.setdefault("REDEX", REDEX)
        code, counts, work = self.s.ensure_deobfuscated(self.ws, self.apk,
                                                       self.cache)
        self.assertGreater(counts["counter_fields_removed"], 0)
        self.assertEqual(code, os.path.join(work, "app.apk"))
        self.assertTrue(os.path.isfile(os.path.join(work, "report.json")))
        self.assertEqual(sorted(f for f in os.listdir(work)
                                if f.startswith("partial-")), [])
        # Reused, as the jadx plugin reuses its results.
        with mock.patch.object(self.ws, "run_deobfuscate",
                               side_effect=AssertionError("ran again")):
            again = self.s.ensure_deobfuscated(self.ws, self.apk, self.cache)
        self.assertEqual(again[0], code)
        r = self.suggest(dry_run=True)
        self.assertEqual(r["code"], code)
        # The requests show the copy, without the removed counter fields;
        # targets and results use app.apk's ids, which the removed fields
        # shift in the copy.
        copy = self.ws.open(code)[0]
        mine = self.p.classes[PROVIDER].fields[("ˏ", HELPER)]
        theirs = copy.classes[PROVIDER].fields[("ˏ", HELPER)]
        self.assertNotEqual(mine.id, theirs.id)
        counter = self.p.classes[HELPER].fields[("ˎ", "I")]
        self.assertNotIn(("ˎ", "I"), copy.classes[HELPER].fields)
        self.assertIn(f"field {theirs.id} ", read_all(r["prompts"]))
        api = FakeClaude()
        r = self.suggest([mine.id], model="sonnet", client=api, yes=True,
                         write=False)
        self.assertEqual(api.calls[0]["messages"][0]["content"][1]["text"],
                         f"Name these ids: {theirs.id}")
        self.assertEqual([(s["id"], s["target"]) for s in r["suggestions"]],
                         [(mine.id, mine.key)])
        with self.assertRaises(ToolError) as cm:
            self.suggest([counter.id], model="sonnet", client=api, yes=True)
        self.assertIn("not in Deoptfuscator's output", str(cm.exception))


def read_all(folder):
    """The text of the files in `folder`, in name order."""
    out = []
    for name in sorted(os.listdir(folder)):
        with open(os.path.join(folder, name), encoding="utf-8") as f:
            out.append(f.read())
    return "".join(out)


def run_cli(argv):
    """The deoptfuscator command: (exit status, stdout, stderr)."""
    import contextlib
    import io

    from deopt.cli import main

    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(argv)
    return code, out.getvalue(), err.getvalue()


class PluginTest(unittest.TestCase):
    """The Claude Code plugin: the marketplace entry finds it, and it starts
    the server the README documents."""

    def test_plugin_matches_readme(self):
        def load(*path):
            with open(os.path.join(ROOT, *path), encoding="utf-8") as f:
                return json.load(f)

        entry, = load(".claude-plugin", "marketplace.json")["plugins"]
        plugin = os.path.normpath(entry["source"])
        self.assertEqual(
            load(plugin, ".claude-plugin", "plugin.json")["name"],
            entry["name"])
        server = load(plugin, ".mcp.json")["mcpServers"]["deoptfuscator"]
        with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as f:
            readme = f.read()
        self.assertIn(" ".join([server["command"], *server["args"]]), readme)
        self.assertIn(f"/plugin install {entry['name']} --marketplace "
                      "Gyoonus/deoptfuscator", readme)
        skill = os.path.join(ROOT, plugin, "skills", "analyze-apk",
                             "SKILL.md")
        with open(skill, encoding="utf-8") as f:
            self.assertTrue(f.read().startswith("---\nname: analyze-apk\n"))

    def test_registry_entry(self):
        # server.json is the MCP Registry entry, published by pypi.yml. The
        # registry looks for "mcp-name: <name>" in the package's PyPI
        # description, which is the README.
        from deopt import __version__

        def load(*path):
            with open(os.path.join(ROOT, *path), encoding="utf-8") as f:
                return f.read()

        entry = json.loads(load("server.json"))
        self.assertIn(f"<!-- mcp-name: {entry['name']} -->", load("README.md"))
        self.assertLessEqual(len(entry["description"]), 100)
        package, = entry["packages"]
        self.assertEqual(entry["version"], __version__)
        self.assertEqual(package["version"], __version__)
        # It starts the server the way the plugin does.
        server = json.loads(load("plugin", ".mcp.json"))["mcpServers"]
        self.assertEqual(
            [package["runtimeHint"], package["identifier"],
             *(a["value"] for a in package["packageArguments"])],
            [server["deoptfuscator"]["command"],
             *server["deoptfuscator"]["args"]])


class ServerTest(unittest.TestCase):
    """The MCP server over stdio, as an agent's client sees it."""

    def test_stdio_session(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        tmp = tempfile.mkdtemp(prefix="deopt-agent-test-")
        self.addCleanup(shutil.rmtree, tmp)
        apk = os.path.join(tmp, "app.apk")
        shutil.copyfile(FIXTURE, apk)
        env = dict(os.environ, PYTHONPATH=os.path.join(ROOT, "src"))
        params = StdioServerParameters(
            command=sys.executable, args=["-m", "deopt", "mcp"], env=env)

        async def session():
            async with stdio_client(params) as (read, write), \
                    ClientSession(read, write) as s:
                await s.initialize()
                tools = {t.name for t in (await s.list_tools()).tools}
                ok = await s.call_tool("show", {"apk": apk, "target": HELPER})
                bad = await s.call_tool("show", {"apk": apk,
                                                 "target": "c99999"})
                return tools, ok, bad

        tools, ok, bad = asyncio.run(session())
        self.assertEqual(tools, {"overview", "deobfuscate", "deobfuscate_so",
                                 "check_branch", "check_block",
                                 "list_classes", "show", "search", "xrefs",
                                 "rename", "export_names"})
        self.assertIn("CREATE TABLE article", ok.content[0].text)
        self.assertTrue(getattr(bad, "is_error", getattr(bad, "isError",
                                                         None)))
        # The agent sees why, not only that the call failed.
        self.assertIn("there is no c99999", bad.content[0].text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
