#!/usr/bin/env python3
"""Tests of the agent tools (src/deopt): the tools on the 2buntu fixture,
renaming rules, the names file, and the MCP server over stdio.

Needs androguard and mcp (pip install -e .); deobfuscate also needs
redex-all (on PATH or $REDEX) and is skipped without it. Nothing is
executed: the fixture is only parsed.
Run: python3 tests/test_agent.py
"""

import asyncio
import json
import os
import shutil
import sys
import tempfile
import unittest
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
        self.assertEqual(tools, {"overview", "deobfuscate", "list_classes",
                                 "show", "search", "xrefs", "rename",
                                 "export_names"})
        self.assertIn("CREATE TABLE article", ok.content[0].text)
        self.assertTrue(getattr(bad, "is_error", getattr(bad, "isError",
                                                         None)))
        # The agent sees why, not only that the call failed.
        self.assertIn("there is no c99999", bad.content[0].text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
