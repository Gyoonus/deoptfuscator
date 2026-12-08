#!/usr/bin/env python3
"""End-to-end test of the jadx plugin with a real jadx and deoptfuscator.

Installs the plugin's jar into a jadx with its own (temporary) config, cache
and temp directories, decompiles the APK with the plugin disabled and then
enabled (jadx-cli, --no-res), and compares the Java jadx writes. jadx is a
decompiler: nothing in the APK is executed.

The plugin runs the `deoptfuscator` command it finds on PATH, which needs
redex-all (on PATH or $REDEX). Passes if the plugin removed counter fields
and jadx wrote less Java with it.

Run: python3 tests/jadx_e2e.py --jadx JADX_DIR/bin/jadx \\
         --plugin-jar jadx-plugin/build/libs/jadx-deoptfuscator-VERSION.jar
"""

import argparse
import glob
import json
import os
import re
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
FIXTURE = os.path.join(HERE, "fixtures", "2buntu", "obfuscated.apk")
# jadx writes the stack trace of a pass that failed on a method into that
# method's error comment. Their length varies from run to run (a
# StackOverflowError's trace is as deep as the stack was), so lines of code
# are counted without them.
STACK_RE = re.compile(r"^\s+at \S+\(.*\)$|^\s+\.\.\. \d+ more$|^\s*Caused by: "
                      r"|java\.lang\.StackOverflowError")


def jadx(cmd, env, *args):
    proc = subprocess.run([cmd, *args], env=env, capture_output=True,
                          text=True, errors="replace")
    return proc.returncode, proc.stdout + proc.stderr


def java_metrics(out_dir):
    m = dict.fromkeys(("lines", "stack_trace_lines", "jadx_warn",
                       "incorrect"), 0)
    for path in glob.glob(os.path.join(out_dir, "**", "*.java"),
                          recursive=True):
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                m["stack_trace_lines" if STACK_RE.search(line)
                  else "lines"] += 1
                m["jadx_warn"] += line.count("JADX WARN")
                m["incorrect"] += line.count("Code decompiled incorrectly")
    return m


def show_plugin_files(cache_dir):
    """Print what the plugin left in jadx's cache: the command's output."""
    for path in sorted(glob.glob(os.path.join(cache_dir, "**", "*"),
                                 recursive=True)):
        if not os.path.isfile(path):
            continue
        print(f"--- {path} ({os.path.getsize(path)} bytes)")
        if path.endswith((".json", ".log", ".txt")):
            with open(path, encoding="utf-8", errors="replace") as f:
                print(f.read()[-4000:])


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--jadx", required=True,
                        help="jadx-cli launcher (bin/jadx, or bin/jadx.bat)")
    parser.add_argument("--plugin-jar", required=True)
    parser.add_argument("--apk", default=FIXTURE)
    args = parser.parse_args()

    tmp = tempfile.mkdtemp(prefix="deoptfuscator-jadx-")
    env = dict(os.environ)
    for name in ("CONFIG", "CACHE", "TMP"):
        env[f"JADX_{name}_DIR"] = os.path.join(tmp, name.lower())

    code, out = jadx(args.jadx, env, "plugins", "--install",
                     "file:" + os.path.abspath(args.plugin_jar))
    print(out.strip())
    if code != 0:
        sys.exit(f"jadx plugins --install failed (exit {code})")

    metrics, exits = {}, {}
    for mode in ("no", "yes"):
        out_dir = os.path.join(tmp, "out-" + mode)
        # At info level, jadx shows what the plugin logs.
        exits[mode], out = jadx(args.jadx, env, "--no-res",
                                "--log-level", "info",
                                f"-Pdeoptfuscator.enable={mode}",
                                "-d", out_dir, args.apk)
        print(f"--- plugin enable={mode}: exit {exits[mode]}")
        print("\n".join(line for line in out.splitlines()
                        if "progress:" not in line)[-4000:])
        metrics[mode] = java_metrics(out_dir)

    results = glob.glob(os.path.join(env["JADX_CACHE_DIR"], "**",
                                     "deoptfuscator", "*", "result.json"),
                        recursive=True)
    result = {}
    if results:
        with open(results[0], encoding="utf-8") as f:
            result = json.load(f)
    print()
    print(f"{'':28}{'without plugin':>16}{'with plugin':>14}")
    for key in ("lines", "stack_trace_lines", "jadx_warn", "incorrect"):
        print(f"{key:28}{metrics['no'][key]:>16}{metrics['yes'][key]:>14}")
    print(f"{'jadx exit status':28}{exits['no']:>16}{exits['yes']:>14}")
    print(f"plugin result: {result or 'none'}")

    if not result.get("counter_fields_removed"):
        show_plugin_files(env["JADX_CACHE_DIR"])
        sys.exit("the plugin removed no counter field (see the jadx output "
                 f"and the plugin's files above, under {tmp})")
    if metrics["yes"]["lines"] >= metrics["no"]["lines"]:
        sys.exit("jadx did not write less Java with the plugin")
    print("ok")


if __name__ == "__main__":
    main()
