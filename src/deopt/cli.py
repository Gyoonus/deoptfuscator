"""The `deoptfuscator` command.

    deoptfuscator app.apk [options]     deobfuscate, as deoptfuscator.py does
    deoptfuscator mcp                   serve the tools to agents over MCP
    deoptfuscator show app.apk c12      run one tool and print its text
"""

import argparse
import json
import os
import sys

from . import __version__

COMMANDS = ("mcp", "deobfuscate", "overview", "classes", "show", "search",
            "xrefs", "rename", "export")

HELP = f"""\
Deoptfuscator {__version__}: undo counter-based control-flow obfuscation in
Android apps and read their code. Nothing is installed or run.

  deoptfuscator APK [-o OUT] [--config FILE] [--no-sign] ...
      Deobfuscate APK (deoptfuscator APK --help for the options).
  deoptfuscator mcp
      Serve the tools below to an agent over MCP (stdio).
  deoptfuscator deobfuscate APK [-o OUT] [--config default|aggressive|FILE]
                            [--json]
      As the agent's tool: writes APK_deobfuscated.apk (unsigned) and a
      report next to APK, and prints a summary (with --json, as one JSON
      object: output, report and the counts).
  deoptfuscator overview APK
  deoptfuscator classes APK [QUERY]
  deoptfuscator show APK TARGET [--outline]
  deoptfuscator search APK QUERY [--kind KIND]
  deoptfuscator xrefs APK TARGET
  deoptfuscator rename APK TARGET NEW_NAME [--note TEXT]
  deoptfuscator export APK [--format proguard|json] [-o OUT]
      Run one tool and print its text. TARGET is an id printed by the tools
      (c12, m345, f6), a descriptor or a Java name.

Exit status: 0 on success, 1 on an error (the message goes to stderr, and
with --json also to stdout as {{"error": ...}}), 2 on a usage error.
"""


def utf8_output():
    """Write stdout and stderr as UTF-8, as the driver does (utf8_output()
    there): obfuscated names and code are often outside the locale's
    encoding, which on Windows is the ANSI code page for pipes and files."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        encoding = (getattr(stream, "encoding", None) or "").lower()
        if reconfigure and encoding.replace("-", "") != "utf8":
            reconfigure(encoding="utf-8", errors="backslashreplace")


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    utf8_output()
    if argv in (["-h"], ["--help"], []):
        print(HELP, end="")
        return 0 if argv else 2
    if argv == ["--version"]:
        print(__version__)
        return 0
    if argv[0] not in COMMANDS:
        from .tools import load_driver

        return load_driver().main(argv)

    parser = argparse.ArgumentParser(prog="deoptfuscator")
    sub = parser.add_subparsers(dest="command", required=True)
    s = sub.add_parser("mcp", help="serve the tools over MCP (stdio)")
    s.add_argument("--android-jar",
                   help="android.jar to check platform overrides against "
                        "(default: found in the Android SDK)")
    s = sub.add_parser("deobfuscate")
    s.add_argument("apk")
    s.add_argument("-o", "--output")
    s.add_argument("--config", default="default",
                   help="default, aggressive or a Redex config file")
    s.add_argument("--json", action="store_true",
                   help="print the result as one JSON object")
    s = sub.add_parser("overview")
    s.add_argument("apk")
    s = sub.add_parser("classes")
    s.add_argument("apk")
    s.add_argument("query", nargs="?", default="")
    s.add_argument("--limit", type=int, default=100)
    s.add_argument("--offset", type=int, default=0)
    s = sub.add_parser("show")
    s.add_argument("apk")
    s.add_argument("target")
    s.add_argument("--outline", action="store_true")
    s.add_argument("--max-lines", type=int, default=400)
    s = sub.add_parser("search")
    s.add_argument("apk")
    s.add_argument("query")
    s.add_argument("--kind", default="all",
                   choices=("all", "string", "class", "method", "field"))
    s.add_argument("--limit", type=int, default=50)
    s = sub.add_parser("xrefs")
    s.add_argument("apk")
    s.add_argument("target")
    s.add_argument("--limit", type=int, default=100)
    s = sub.add_parser("rename")
    s.add_argument("apk")
    s.add_argument("target")
    s.add_argument("new_name")
    s.add_argument("--note", default="")
    s = sub.add_parser("export")
    s.add_argument("apk")
    s.add_argument("-o", "--output")
    s.add_argument("--format", default="proguard",
                   choices=("proguard", "json"))
    args = parser.parse_args(argv)

    if args.command == "mcp":
        from .server import main as serve

        serve(args.android_jar)
        return 0

    from .tools import ToolError, Workspace

    ws = Workspace()
    calls = {
        "deobfuscate": lambda: deobfuscate(ws, args),
        "overview": lambda: ws.overview(args.apk),
        "classes": lambda: ws.list_classes(args.apk, args.query, args.limit,
                                           args.offset),
        "show": lambda: ws.show(args.apk, args.target, args.outline,
                                args.max_lines),
        "search": lambda: ws.search(args.apk, args.query, args.kind,
                                    args.limit),
        "xrefs": lambda: ws.xrefs(args.apk, args.target, args.limit),
        "rename": lambda: ws.rename(args.apk, args.target, args.new_name,
                                    args.note),
        "export": lambda: ws.export_names(args.apk, args.output,
                                          args.format),
    }
    try:
        print(calls[args.command]())
    except ToolError as e:
        print(f"error: {e}", file=sys.stderr)
        if getattr(args, "json", False):
            print(json.dumps({"error": str(e)}, ensure_ascii=False))
        return 1
    except BrokenPipeError:  # piped into head: stop quietly
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
    return 0


def deobfuscate(ws, args):
    if not args.json:
        return ws.deobfuscate(args.apk, args.output, args.config)
    r = ws.run_deobfuscate(args.apk, args.output, args.config)
    del r["removed_fields"]  # in the report file
    return json.dumps(r, ensure_ascii=False)
