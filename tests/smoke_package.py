#!/usr/bin/env python3
"""Smoke test of an installed deoptfuscator package (a wheel from PyPI or
from `python -m build`), not of the source tree: it runs the `deoptfuscator`
command found next to this Python, or on PATH, on a copy of the 2buntu
fixture, and talks to `deoptfuscator mcp` over stdio as an agent's client
does. `deobfuscate` is checked too when redex-all is on PATH or in $REDEX,
and `deobfuscate-so` on a native fixture (or its message when the [native]
extra is not installed). Nothing is executed: the fixtures are only parsed.

Run: python -m pip install dist/*.whl && python tests/smoke_package.py
"""

import asyncio
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
FIXTURE = os.path.join(HERE, "fixtures", "2buntu", "obfuscated.apk")
NATIVE = os.path.join(HERE, "fixtures", "native", "cases", "libcases.O2.so")
HELPER = "Lo/ˎˎ;"  # SQLiteOpenHelper of the "twobuntu" database


def command():
    local = os.path.join(os.path.dirname(sys.executable), "deoptfuscator")
    found = local if os.path.exists(local) else shutil.which("deoptfuscator")
    if not found:
        sys.exit("no deoptfuscator command: install the package first")
    return found


def run(cmd, *args):
    # The command writes UTF-8 (obfuscated names), whatever the locale.
    out = subprocess.run([cmd, *args], capture_output=True, encoding="utf-8",
                         check=False)
    if out.returncode:
        sys.exit(f"deoptfuscator {' '.join(args)} failed "
                 f"({out.returncode}):\n{out.stderr}")
    return out.stdout


def expect(text, needle, what):
    if needle not in text:
        sys.exit(f"{what}: {needle!r} not in the output:\n{text[:2000]}")
    print(f"ok   {what}")


async def mcp_session(cmd, apk):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    params = StdioServerParameters(command=cmd, args=["mcp"],
                                   env=dict(os.environ))
    async with stdio_client(params) as (read, write), \
            ClientSession(read, write) as s:
        await s.initialize()
        tools = {t.name for t in (await s.list_tools()).tools}
        shown = await s.call_tool("show", {"apk": apk, "target": HELPER})
        return tools, shown.content[0].text


def main():
    cmd = command()
    print(f"command: {cmd}")
    tmp = tempfile.mkdtemp(prefix="deopt-smoke-")
    try:
        apk = os.path.join(tmp, "app.apk")
        shutil.copyfile(FIXTURE, apk)
        expect(run(cmd, "--version"), ".", "--version")
        expect(run(cmd, "overview", apk), "package: com.nsr.story",
               "overview")
        expect(run(cmd, "show", apk, HELPER), "CREATE TABLE article", "show")
        run(cmd, "rename", apk, HELPER, "com.twobuntu.db.ArticleHelper")
        expect(run(cmd, "show", apk, HELPER, "--outline"),
               "Lcom/twobuntu/db/ArticleHelper;", "rename")
        # The wheel has suggest-names (sending needs deoptfuscator[llm]).
        expect(run(cmd, "suggest-names", "--help"), "--dry-run",
               "suggest-names --help")
        tools, text = asyncio.run(mcp_session(cmd, apk))
        expect(" ".join(sorted(tools)), "deobfuscate_so", "mcp: tools listed")
        expect(text, "CREATE TABLE article", "mcp: show")
        if os.environ.get("REDEX") or shutil.which("redex-all"):
            expect(run(cmd, "deobfuscate", apk), "counter fields removed: 146",
                   "deobfuscate")
            out = os.path.join(tmp, "app_deobfuscated.apk")
            on_create = run(cmd, "show", out, HELPER)
            expect(on_create, "Lcom/twobuntu/db/ArticleHelper;",
                   "deobfuscated copy keeps the names")
        else:
            print("skip deobfuscate (no redex-all)")
        lib = os.path.join(tmp, "libcases.so")
        shutil.copyfile(NATIVE, lib)
        out = subprocess.run([cmd, "deobfuscate-so", lib], capture_output=True,
                             text=True, check=False)
        if out.returncode == 0:
            expect(out.stdout, "patched", "deobfuscate-so")
        else:
            expect(out.stderr, "pip install 'deoptfuscator[native]'",
                   "deobfuscate-so without the [native] extra")
    finally:
        shutil.rmtree(tmp)
    print("all ok")


if __name__ == "__main__":
    main()
