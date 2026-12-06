#!/usr/bin/env python3
"""Mutation tests of the dead-computation fold's rules.

Each mutation removes one rule from src/deopt/native (by editing the source
text of liveness.py or arch.py in memory) and runs deobfuscate-so on the
folding cases. A rule is covered when some keep_* branch gets patched
without it. Some rules have no effect on one instruction set, and their
mutations are expected to patch nothing there:

- ARM64: division does not trap; no instruction writes part of a general
  register; no call reads al (trap-allowed, partial-as-write,
  partial-side-ignored, partial-keeps-value, proto-no-al).
- Both: no instruction the fold allows on a skipped side writes a vector
  register (proto-no-vector); keep_libc_vector_argument in fold.S is
  there for when one does.

Usage: mutate.py [LIB.so ...]   (default: both libfold.so fixtures)
"""

import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
CASES = os.path.join(ROOT, "tests", "fixtures", "native", "cases")
LIBS = [os.path.join(CASES, "libfold.so"),
        os.path.join(CASES, "x86_64", "libfold.so")]

# name -> [(module, old source text, new)] or [("attr", class, name, added)]
MUTATIONS = {
    "none": [],
    # A PLT call to a local definition: x8/al decided without reading the
    # definition, for any call, or every register decided by it.
    "plt-any": [("liveness",
                 "        reads = self.arch.call_reads\n",
                 ("        reads = self.arch.call_reads - "
                  "self.arch.by_definition\n"))],
    "plt-skip-def": [("liveness",
                      ("                and not self.live(self.plt_local"
                       "[target], by_def,\n"
                       "                                  callee + 1)):"),
                      "                ):")],
    "plt-full": [("liveness",
                  ("        if target in self.local_funcs and callee < "
                   "self.depth:\n"),
                  ("        target = self.plt_local.get(target, target)\n"
                   "        if target in self.local_funcs and callee < "
                   "self.depth:\n"))],
    "no-call-reads": [("liveness", "        return bool(pending & reads)",
                       "        return False")],
    "no-ret-reads": [("liveness",
                      "if not callee and pending & self.arch.ret_reads:",
                      "if False:")],
    "any-load": [("liveness",
                  ("        if base is None:\n            return False\n"
                   "        if base[0] == \"const\":"),
                  "        return None\n        if base[0] == \"const\":")],
    "kill-at-call": [("liveness",
                      ("            # After a call every pending register "
                       "may still hold its value.\n"),
                      ("            if kind == \"call\":\n"
                       "                continue\n"))],
    "store-allowed": [
        ("liveness",
         "            if (eff is None or eff.exits or eff.mem == \"store\"",
         "            if (eff is None or eff.exits"),
        ("liveness",
         ("            if eff.mem is not None:\n                return False\n"
          "            return self._value_arm64(i, vals)"),
         "            return self._value_arm64(i, vals)"),
        ("liveness", "        if eff.mem != \"load\" or len(mems) != 1:",
         "        if len(mems) != 1:"),
        ("attr", "Arm64", "pure", {"str"})],
    "flags-ignored": [("liveness",
                       ("        reads = {\"flags\" if n in FLAGS else n "
                        "for n in reads}"),
                       ("        reads = {n for n in reads if n not in "
                        "FLAGS}"))],
    "callee-as-convention": [("liveness",
                              ("        if target in self.local_funcs and "
                               "callee < self.depth:\n"
                               "            return self.live(target, "
                               "pending, callee + 1)\n"), "")],
    "callee-reads-ignored": [("liveness",
                              ("            return self.live(target, "
                               "pending, callee + 1)\n"),
                              "            return False\n")],
    "trap-allowed": [("liveness",
                      ("            if (eff is None or eff.exits or eff.mem "
                       "== \"store\""),
                      "            if (eff is None or eff.mem == \"store\""),
                     ("attr", "Amd64", "pure", {"div", "idiv"})],
    # A partial write at the join taken for a whole one; on a side, not
    # counted as a change; or keeping the value known for the register.
    "partial-as-write": [("liveness",
                          ("                elif n and n not in written:\n"
                           "                    # A partial write keeps the "
                           "rest, unless the\n"
                           "                    # instruction wrote the whole "
                           "register first (VEX does\n"
                           "                    # for ARM64 writes of "
                           "s0/d0).\n"
                           "                    reads.add(n)"),
                          ("                elif n:\n"
                           "                    writes.add(n)\n"
                           "                    written.add(n)"))],
    "partial-side-ignored": [("liveness", "            writes |= eff.changes",
                              "            writes |= eff.writes")],
    "partial-keeps-value": [("liveness",
                             "            for r in eff.changes:\n",
                             "            for r in eff.writes:\n")],
    # Standard library calls (libc.py): one argument fewer, a variadic call
    # taken to read its named arguments only, without al, or without the
    # vector argument registers.
    "proto-one-short": [("arch", "set(self.args[:n_args])",
                         "set(self.args[:n_args - 1])")],
    "proto-variadic-named": [("arch",
                              ("            return self.prototype_base | "
                               "set(self.args) | self.variadic_reads"),
                              ("            return self.prototype_base | "
                               "set(self.args[:2]) | self.variadic_reads"))],
    "proto-no-al": [("arch", "set(self.args) | self.variadic_reads",
                     "set(self.args)")],
    "proto-no-vector": [
        ("arch",
         ('    prototype_base = frozenset({"x18", "sp"} | {f"v{i}" for i in '
          'range(8)})'),
         '    prototype_base = frozenset({"x18", "sp"})'),
        ("arch",
         ('    prototype_base = frozenset({"rsp", "d", "fs"}\n'
          '                               | {f"zmm{i}" for i in range(8)})'),
         '    prototype_base = frozenset({"rsp", "d", "fs"})')],
}


def run_one(name, lib, out):
    sys.path.insert(0, os.path.join(ROOT, "src"))
    from deopt.native import arch, deobfuscate_so, liveness

    modules = {"arch": arch, "liveness": liveness}
    srcs = {}
    for m in MUTATIONS[name]:
        if m[0] == "attr":
            continue
        mod, old, new = m
        if mod not in srcs:
            with open(modules[mod].__file__) as f:
                srcs[mod] = f.read()
        src = srcs[mod]
        if src.count(old) != 1:
            raise SystemExit(f"{name}: the code to mutate is not there: "
                             f"{old!r}")
        srcs[mod] = src.replace(old, new)
    # arch first: liveness takes names from it.
    for mod in sorted(srcs):
        exec(compile(srcs[mod], modules[mod].__file__, "exec"),  # noqa: S102
             modules[mod].__dict__)
    for m in MUTATIONS[name]:
        if m[0] == "attr":
            cls = getattr(arch, m[1])
            setattr(cls, m[2], getattr(cls, m[2]) | m[3])
    r = deobfuscate_so(lib, out)
    keep = sorted(p["function"] for p in r["patched"]
                  if p["function"].startswith("keep_"))
    fold = sorted(p["function"] for p in r["patched"]
                  if p["function"].startswith("fold_"))
    print(f"{name:22} keep_* patched: {', '.join(keep) or '-'}; "
          f"fold_* folded: {len(fold)}", flush=True)


def main():
    if len(sys.argv) == 5 and sys.argv[1] == "--one":
        run_one(*sys.argv[2:])
        return
    import tempfile
    libs = sys.argv[1:] or LIBS
    with tempfile.TemporaryDirectory() as tmp:
        for lib in libs:
            print(f"== {os.path.relpath(lib, ROOT)}", flush=True)
            for name in MUTATIONS:
                subprocess.run([sys.executable, __file__, "--one", name, lib,
                                os.path.join(tmp, "out.so")], check=True,
                               stderr=subprocess.DEVNULL)


if __name__ == "__main__":
    main()
