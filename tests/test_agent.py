#!/usr/bin/env python3
"""Tests of the agent tools (src/deopt): the tools on the 2buntu fixture,
renaming rules, the names file, and the MCP server over stdio.

Needs androguard and mcp (pip install -e .); deobfuscate also needs
redex-all (on PATH or $REDEX) and is skipped without it. Nothing is
executed: the fixture is only parsed.
Run: python3 tests/test_agent.py
"""

import asyncio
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
