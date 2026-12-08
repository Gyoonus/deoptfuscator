#!/usr/bin/env python3
"""Measure how much counter-based control-flow obfuscation is left in an APK.

Disassembles every classes*.dex with `dexdump -d` and counts:

  instructions     all bytecode instructions (switch/array payloads excluded)
  methods          methods with code
  switches         packed-switch / sparse-switch instructions
  opaque_branches  `rem-int ... 2` whose result directly decides an if-eqz /
                   if-nez, the parity test used by the opaque
                   predicates
  counter_updates  `rem-int ... 128`, the step that updates the
                   counter fields
  branches         conditional branches (if-*)
  method_size_mean / method_size_median / method_size_max
                   instructions per method with code

Usage: dexmetrics.py APK_OR_DEX [APK_OR_DEX ...]   (prints JSON)
"""

import json
import os
import statistics
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile

METHOD_RE = re.compile(r"\|\[[0-9a-f]+\] (\S+)$")
INSN_RE = re.compile(r"\|[0-9a-f]{4,}: (\S+)(?: (.*?))?(?: //.*)?$")
REM_RE = re.compile(r"(v\d+), v\d+, #int (-?\d+)")
DEST_RE = re.compile(r"(v\d+)\b")
PAYLOADS = ("packed-switch-data", "sparse-switch-data", "array-data")


def dex_files(path, tmpdir):
    if not zipfile.is_zipfile(path):
        return [path]
    out = []
    with zipfile.ZipFile(path) as apk:
        for name in apk.namelist():
            if re.fullmatch(r"classes\d*\.dex", name):
                target = os.path.join(tmpdir, name)
                with open(target, "wb") as f:
                    f.write(apk.read(name))
                out.append(target)
    return sorted(out)


def method_bodies(dex):
    listing = subprocess.run(
        [shutil.which("dexdump") or "dexdump", "-d", dex], check=True,
        capture_output=True, text=True, errors="replace").stdout
    name, body = None, []
    for line in listing.splitlines():
        m = METHOD_RE.search(line)
        if m:
            if name is not None:
                yield name, body
            name, body = m.group(1), []
            continue
        if name is None:
            continue
        m = INSN_RE.search(line)
        if m:
            body.append((m.group(1), m.group(2) or ""))
    if name is not None:
        yield name, body


def opaque_branches(body):
    count = 0
    for i, (op, args) in enumerate(body):
        if not op.startswith("rem-int"):
            continue
        m = REM_RE.match(args)
        if not m or m.group(2) != "2":
            continue
        reg = m.group(1)
        for op2, args2 in body[i + 1:]:
            if op2.startswith("goto") or op2 == "nop":
                continue
            if op2 in ("if-eqz", "if-nez") and args2.startswith(reg + ","):
                count += 1
            break
    return count


def measure(path):
    totals = dict(instructions=0, methods=0, switches=0, opaque_branches=0,
                  counter_updates=0, branches=0)
    sizes = []
    with tempfile.TemporaryDirectory() as tmpdir:
        for dex in dex_files(path, tmpdir):
            for _, body in method_bodies(dex):
                totals["methods"] += 1
                size = 0
                for op, args in body:
                    if op in PAYLOADS:
                        continue
                    totals["instructions"] += 1
                    size += 1
                    if op.startswith("if-"):
                        totals["branches"] += 1
                    if op in ("packed-switch", "sparse-switch"):
                        totals["switches"] += 1
                    if op.startswith("rem-int"):
                        m = REM_RE.match(args)
                        if m and m.group(2) == "128":
                            totals["counter_updates"] += 1
                totals["opaque_branches"] += opaque_branches(body)
                sizes.append(size)
    totals["method_size_mean"] = round(statistics.mean(sizes), 1) if sizes else 0
    totals["method_size_median"] = statistics.median(sizes) if sizes else 0
    totals["method_size_max"] = max(sizes) if sizes else 0
    return totals


def main(argv):
    if len(argv) < 2:
        print(__doc__, file=sys.stderr)
        return 2
    print(json.dumps({p: measure(p) for p in argv[1:]}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
