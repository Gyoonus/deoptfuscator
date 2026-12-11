"""The `deoptfuscator` command.

    deoptfuscator app.apk [options]     deobfuscate, as deoptfuscator.py does
    deoptfuscator mcp                   serve the tools to agents over MCP
    deoptfuscator show app.apk c12      run one tool and print its text
"""

import argparse
import os
import sys

from . import __version__

COMMANDS = ("mcp", "deobfuscate", "deobfuscate-so", "check-branch",
            "check-block", "overview", "classes", "show", "search", "xrefs", "rename",
            "export")

HELP = f"""\
Deoptfuscator {__version__}: undo counter-based control-flow obfuscation in
Android apps and read their code. Nothing is installed or run.

  deoptfuscator APK [-o OUT] [--config FILE] [--no-sign] ...
      Deobfuscate APK (deoptfuscator APK --help for the options).
  deoptfuscator mcp
      Serve the tools below to an agent over MCP (stdio).
  deoptfuscator deobfuscate APK [-o OUT] [--config default|aggressive|FILE]
      As the agent's tool: writes APK_deobfuscated.apk (unsigned) and a
      report next to APK, and prints a summary.
  deoptfuscator deobfuscate-so LIB.so [-o OUT] [--depth N]
                                [--assume-libc-pointers]
                                [--assume-private-tables]
                                [--assume-private-data]
      Native code (ARM64 or x86-64 ELF, research prototype; needs
      deoptfuscator[native]):
      patches the conditional branches it proves constant (O-LLVM-style
      bogus control flow) into LIB_deobfuscated.so, with a report, and
      sends jumps into a flattening dispatcher to the block it picks,
      where that is the same for every input. --assume-libc-pointers also
      assumes that the standard C functions keep no pointer to the
      caller's frame; --assume-private-tables, that a table of addresses
      the dynamic linker fills, which only this file's code reads (as
      Hikari's and Arkari's indirect branches use), keeps those addresses;
      --assume-private-data, that data with no exported symbol and no
      relocation, whose address does not leave the file's code (as
      Hikari's opaque predicates read), keeps the file's bytes, or, where
      that code stores into it, the bits of them that every such store
      writes again (counters, as Deoptfuscator proves of fields) (each
      listed in the report's assumptions).
  deoptfuscator check-branch LIB.so ADDRESS [--assume FACT]... [--claim C]
      Is the branch or select at ADDRESS constant: proven, assumed (if the
      facts hold at the start of its block: "x8 = 5", "w9 in 1, 2, 3"),
      refuted (the claim "taken" or "not-taken" is false), or open.
  deoptfuscator check-block LIB.so ADDRESS [--depth N]
      Can the block that contains ADDRESS run? Runs the analysis of
      deobfuscate-so: "unreachable" with the branches proven to go the other
      way, or "may-run" with a path of blocks from an entry to it.
  deoptfuscator overview APK
  deoptfuscator classes APK [QUERY]
  deoptfuscator show APK TARGET [--outline]
  deoptfuscator search APK QUERY [--kind KIND]
  deoptfuscator xrefs APK TARGET
  deoptfuscator rename APK TARGET NEW_NAME [--note TEXT]
  deoptfuscator export APK [--format proguard|json] [-o OUT]
      Run one tool and print its text. TARGET is an id printed by the tools
      (c12, m345, f6), a descriptor or a Java name.
"""


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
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
    s = sub.add_parser("deobfuscate-so")
    s.add_argument("lib")
    s.add_argument("-o", "--output")
    s.add_argument("--depth", type=int, default=3,
                   help="blocks the path prover goes back (default 3)")
    s.add_argument("--assume-libc-pointers", action="store_true",
                   help="assume that a standard C function keeps no pointer "
                   "it is given after it returns (not strtok, qsort, "
                   "bsearch, atexit, strto*); the report lists it")
    s.add_argument("--assume-private-tables", action="store_true",
                   help="assume that a table of addresses the dynamic "
                   "linker fills keeps them, where a check finds that no "
                   "code writes it and no address in it leaves the code; "
                   "the report lists the tables")
    s.add_argument("--assume-private-data", action="store_true",
                   help="assume that data with no exported symbol and no "
                   "relocation (in a shared library or PIE) keeps the "
                   "file's bytes, or the bits of them that every store of "
                   "the code writes again, where the same check finds that "
                   "no address in it leaves the code; the report lists the "
                   "objects")
    s = sub.add_parser("check-branch")
    s.add_argument("lib")
    s.add_argument("address", help="of the branch or select instruction")
    s.add_argument("--assume", action="append", default=[], metavar="FACT",
                   help="a fact about a register at the start of the block "
                        "(x8 = 5, w9 in 1, 2, 3, rax in 0x10..0x20); "
                        "repeatable")
    s.add_argument("--claim", help="taken or not-taken (for a select: "
                                   "holds or fails)")
    s.add_argument("--depth", type=int, default=3,
                   help="blocks the path prover goes back (default 3)")
    s = sub.add_parser("check-block")
    s.add_argument("lib")
    s.add_argument("address", help="any address inside the block")
    s.add_argument("--depth", type=int, default=3,
                   help="blocks the path prover goes back (default 3)")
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
        "deobfuscate": lambda: ws.deobfuscate(args.apk, args.output,
                                              args.config),
        "deobfuscate-so": lambda: ws.deobfuscate_so(
            args.lib, args.output, args.depth, args.assume_libc_pointers,
            args.assume_private_tables, args.assume_private_data),
        "check-branch": lambda: ws.check_branch(args.lib, args.address,
                                                args.assume, args.claim,
                                                args.depth),
        "check-block": lambda: ws.check_block(args.lib, args.address,
                                              args.depth),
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
        return 1
    except BrokenPipeError:  # piped into head: stop quietly
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
    return 0
