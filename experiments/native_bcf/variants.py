#!/usr/bin/env python3
"""Run deobfuscate-so on the builds of build_variants.sh (one function,
flat.c's collatz_steps, under many obfuscations) and table the result.

For each file, from the function's entry, before and after: the
instructions reachable by following direct jumps and branches (a call is
counted, not followed), the conditional branches among them and the
indirect jumps. The source has 2 conditional branches (the loop's and the
if's), so a build counts as solved when 2 are left and no indirect jump:
every way through the function that is left is the source's. Nothing is
executed: the disassembly is static (capstone).

    experiments/native_bcf/variants.py [-j 3] [--timeout S]
        [--assume-private-tables] [--assume-private-data]
        [--only NAME...] [DIR]
    experiments/native_bcf/variants.py --table [DIR]   # from the results

DIR defaults to build/native-variants. Writes DIR/results/FILE.json (the
metrics, and the report as FILE.report.json) and prints a Markdown table;
a file that takes more than --timeout seconds (default 3600) is given up.
With --assume-private-tables, the run makes that assumption (private.py)
and writes to DIR/results-tables; with --assume-private-data, to
DIR/results-data; with both, to DIR/results-tables-data. --only runs the
variants named (plain, hikari-indibran, ...).
"""

import argparse
import concurrent.futures
import json
import os
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))
FUNCTION = "collatz_steps"
COLUMNS = [(o, t) for t in ("aarch64", "x86_64") for o in ("O0", "O2")]


def reach(path, name=FUNCTION):
    """The metrics of name in the ELF file at path (see above)."""
    import capstone
    from elftools.elf.elffile import ELFFile

    with open(path, "rb") as f:
        elf = ELFFile(f)
        x86 = elf["e_machine"] == "EM_X86_64"
        start = next(s["st_value"] for s in elf.get_section_by_name(".symtab")
                     .iter_symbols() if s.name == name)
        segs = [(s["p_vaddr"], s["p_filesz"], s.data())
                for s in elf.iter_segments()
                if s["p_type"] == "PT_LOAD" and s["p_flags"] & 1]
    md = (capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64) if x86
          else capstone.Cs(capstone.CS_ARCH_ARM64, capstone.CS_MODE_ARM))
    md.detail = True

    def code(a):
        for lo, n, data in segs:
            if lo <= a < lo + n:
                return data[a - lo:a - lo + 16]
        return b""

    seen, todo = set(), [start]
    insns, cond, indirect = 0, [], []
    while todo:
        a = todo.pop()
        while a not in seen:
            seen.add(a)
            i = next(md.disasm(code(a), a), None)
            if i is None:
                indirect.append(f"{a:#x} (not code)")
                break
            insns += 1
            if i.group(capstone.CS_GRP_RET):
                break
            if i.group(capstone.CS_GRP_JUMP):
                op = i.operands[-1]
                if op.type != capstone.CS_OP_IMM:
                    indirect.append(f"{i.address:#x} {i.mnemonic}")
                    break
                todo.append(op.imm)
                if i.mnemonic in ("jmp", "b"):
                    break
                cond.append(f"{i.address:#x} {i.mnemonic}")
            a += i.size
    return {"instructions": insns, "conditional": len(cond),
            "indirect": len(indirect), "branches": cond,
            "indirect_jumps": indirect}


def run_one(path, out, private_tables=False, private_data=False):
    """Metrics before and after deobfuscate-so on path (a subprocess)."""
    sys.path.insert(0, os.path.join(ROOT, "src"))
    from deopt.native.bcf import deobfuscate_so

    res = {"file": os.path.basename(path), "before": reach(path)}
    t = time.time()
    try:
        r = deobfuscate_so(path, out, private_tables=private_tables,
                           private_data=private_data)
    except Exception as e:  # noqa: BLE001  reported in the table
        res["error"] = f"{type(e).__name__}: {e}"
    else:
        res["after"] = reach(out)
        res["passes"] = r["passes"]
        res["patched"] = r["patched_kinds"]
        res["threaded"] = len(r["threaded"])
        if private_tables:
            res["private_tables"] = r["private_tables"]
        if private_data:
            res["private_data"] = r["private_data"]
        with open(out + ".report.json", "w") as f:
            json.dump(r, f, indent=1, default=str)
    res["seconds"] = round(time.time() - t, 1)
    return res


def cell(res):
    if res is None:
        return "not run"
    if "error" in res:
        return "timeout" if res["error"] == "timeout" else "error"
    b, a = res["before"], res["after"]

    def count(m):
        return str(m["conditional"]) + (f" + {m['indirect']} ind."
                                        if m["indirect"] else "")
    solved = a["conditional"] == 2 and not a["indirect"]
    return (f"{'✅' if solved else '❌'} {count(b)} → {count(a)}")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("dir", nargs="?",
                    default=os.path.join(ROOT, "build", "native-variants"))
    ap.add_argument("-j", type=int, default=3)
    ap.add_argument("--timeout", type=float, default=3600)
    ap.add_argument("--table", action="store_true",
                    help="print the table of the results already there")
    ap.add_argument("--assume-private-tables", action="store_true")
    ap.add_argument("--assume-private-data", action="store_true")
    ap.add_argument("--only", nargs="+", metavar="NAME")
    ap.add_argument("--one", nargs=2, metavar=("SO", "OUT"),
                    help=argparse.SUPPRESS)
    args = ap.parse_args()
    if args.one:
        print(json.dumps(run_one(*args.one, args.assume_private_tables,
                                 args.assume_private_data)))
        return
    results = os.path.join(args.dir, "results" + "".join(
        f"-{k}" for k, on in (("tables", args.assume_private_tables),
                              ("data", args.assume_private_data)) if on))
    os.makedirs(results, exist_ok=True)
    files = sorted(f for f in os.listdir(args.dir) if f.endswith(".so")
                   and (not args.only or f.split(".")[0] in args.only))
    flag = ((["--assume-private-tables"] if args.assume_private_tables
             else [])
            + (["--assume-private-data"] if args.assume_private_data
               else []))

    def one(f):
        out = os.path.join(results, f)
        try:
            p = subprocess.run([sys.executable, __file__, "--one",
                                os.path.join(args.dir, f), out, *flag],
                               capture_output=True, text=True, check=False,
                               timeout=args.timeout)
        except subprocess.TimeoutExpired:
            res = {"file": f, "error": "timeout", "seconds": args.timeout}
        else:
            try:
                res = json.loads(p.stdout.strip().splitlines()[-1])
            except (IndexError, ValueError):
                res = {"file": f, "error": p.stderr.strip()[-300:]}
        with open(out + ".json", "w") as fh:
            json.dump(res, fh, indent=1)
        return f, res

    got = {}
    if args.table:
        for f in files:
            try:
                with open(os.path.join(results, f + ".json")) as fh:
                    got[f] = json.load(fh)
            except OSError:
                pass
    else:
        with concurrent.futures.ThreadPoolExecutor(args.j) as ex:
            for f, res in ex.map(one, files):
                got[f] = res
                print(f"{f}: {cell(res)} ({res.get('seconds', '?')} s)",
                      file=sys.stderr, flush=True)
    names = sorted({f.split(".")[0] for f in files},
                   key=lambda n: (n != "plain", n))
    print("| Variant | " + " | ".join(
        f"{'ARM64' if t == 'aarch64' else 'x86-64'} -{o}"
        for o, t in COLUMNS) + " |")
    print("|---|" + "---|" * len(COLUMNS))
    for n in names:
        print(f"| {n} | " + " | ".join(
            cell(got.get(f"{n}.{o}.{t}.so")) for o, t in COLUMNS) + " |")


if __name__ == "__main__":
    main()
