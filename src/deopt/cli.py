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
            "xrefs", "rename", "export", "suggest-names")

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
  deoptfuscator suggest-names APK [TARGET ...] [--model opus|sonnet|ID]
                              [--dry-run] [--yes] [--no-write] [--json] ...
      Ask Claude for the original names of obfuscated classes, methods and
      fields (deoptfuscator suggest-names --help for the options). The code
      it sends is Deoptfuscator's output: APK is deobfuscated first.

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
    s = sub.add_parser(
        "suggest-names", description=SUGGEST_HELP,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    s.add_argument("apk")
    s.add_argument("targets", nargs="*", metavar="TARGET",
                   help="a class (itself and its obfuscated members), method "
                        "or field to name; default: every identifier whose "
                        "name looks obfuscated")
    s.add_argument("--targets-file", metavar="FILE",
                   help="more targets, one per line (UTF-8): for callers "
                        "whose arguments cannot carry non-ASCII names")
    s.add_argument("--model", default=os.environ.get("DEOPTFUSCATOR_MODEL"),
                   help="opus or sonnet (the newest model of that line), or a "
                        "model id; default: $DEOPTFUSCATOR_MODEL, else opus "
                        "(a dry run without one estimates both lines)")
    s.add_argument("--effort", default="medium",
                   choices=("low", "medium", "high", "xhigh", "max"))
    s.add_argument("--dry-run", action="store_true",
                   help="write the prompts and estimate the cost; send "
                        "nothing")
    s.add_argument("--yes", action="store_true",
                   help="send without asking, whatever the estimate")
    s.add_argument("--no-write", action="store_true",
                   help="print the suggestions without writing them to the "
                        "names file")
    s.add_argument("--all-names", action="store_true",
                   help="also ask about names that do not look obfuscated")
    s.add_argument("--cache-dir",
                   help="where deobfuscated copies and answers are kept "
                        "(default: $DEOPTFUSCATOR_CACHE or the user's cache "
                        "folder)")
    s.add_argument("--prompts-dir",
                   help="where --dry-run writes the prompts")
    s.add_argument("--workers", type=int, default=4,
                   help="requests sent at a time")
    s.add_argument("--price", nargs=2, type=float, metavar=("IN", "OUT"),
                   help="USD per million input and output tokens, for the "
                        "estimate")
    s.add_argument("--json", action="store_true",
                   help="print the result as one JSON object")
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
        "suggest-names": lambda: suggest(ws, args),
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


SUGGEST_HELP = """\
Ask Claude for the original names of an app's obfuscated classes, methods
and fields, from how the code uses them (DeGuard's idea, with Claude as the
model). One request per class family shows its declarations and bytecode.

The code comes from Deoptfuscator's output: APK is deobfuscated first
(needs redex-all; the result is cached), and the requests show the
deobfuscated copy whenever counter fields were removed. The suggestions are
written to the names file next to APK, marked with the model, and appear in
the other commands and in the ProGuard export; names recorded before are
never replaced.

The model is opus by default, which named more identifiers correctly than
sonnet in the README's measurements; --model sonnet costs about half as
much.

The code of the families is sent to the Claude API. Credentials: the
ANTHROPIC_API_KEY variable, or an `ant auth login` profile. Requests
estimated above $0.50 are sent only after you confirm (or with --yes).
Needs the anthropic package: pip install 'deoptfuscator[llm]'."""


def suggest(ws, args):
    from .suggest import format_result, suggest_names
    from .tools import ToolError

    def ask(text):
        print(text, "[y/N] ", end="", file=sys.stderr, flush=True)
        return input().strip().lower() in ("y", "yes")

    # Ask in a terminal; elsewhere (scripts, the jadx plugin) --yes is needed
    # for requests that would ask.
    interactive = sys.stdin.isatty() and sys.stderr.isatty() and not args.json
    confirm = ask if interactive else None
    targets = list(args.targets)
    if args.targets_file:
        try:
            with open(args.targets_file, encoding="utf-8-sig") as f:
                targets += [line.strip() for line in f if line.strip()]
        except (OSError, UnicodeDecodeError) as e:
            raise ToolError(f"cannot read {args.targets_file}: "
                            f"{getattr(e, 'strerror', None) or e}") from None
    r = suggest_names(
        ws, args.apk, targets, model=args.model, effort=args.effort,
        dry_run=args.dry_run, yes=args.yes, confirm=confirm,
        all_names=args.all_names, write=not args.no_write,
        cache_dir=args.cache_dir, prompts_dir=args.prompts_dir,
        workers=args.workers, price=tuple(args.price) if args.price else None,
        log=lambda text: print(text, file=sys.stderr, flush=True))
    return json.dumps(r, ensure_ascii=False) if args.json else \
        format_result(r)


def deobfuscate(ws, args):
    if not args.json:
        return ws.deobfuscate(args.apk, args.output, args.config)
    r = ws.run_deobfuscate(args.apk, args.output, args.config)
    del r["removed_fields"]  # in the report file
    return json.dumps(r, ensure_ascii=False)
