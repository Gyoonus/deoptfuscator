#!/usr/bin/env python3
"""Static metrics of an ARM64 ELF file, independent of the deobfuscator.

For every function symbol (.symtab, else .dynsym), the instructions and
conditional branches reachable from its entry by recursive descent: direct
branches are followed, calls fall through, indirect jumps and returns stop,
and branches out of the symbol (tail calls) are not followed. Also counts
reachable self-loops (`b .`), which is what O-LLVM's bogus blocks become
once compiled. Nothing is executed.

Usage: python3 tests/elfmetrics.py LIB.so [LIB2.so ...]
"""

import json
import sys

import capstone
from elftools.elf.elffile import ELFFile

COND = {"cbz", "cbnz", "tbz", "tbnz"}
STOP = {"ret", "retaa", "retab", "br", "braa", "brab", "braaz", "brabz",
        "brk", "udf", "hlt"}


def functions(elf):
    for name in (".symtab", ".dynsym"):
        sec = elf.get_section_by_name(name)
        if not sec:
            continue
        syms = {}
        for s in sec.iter_symbols():
            if (s["st_info"]["type"] == "STT_FUNC" and s["st_value"]
                    and s["st_size"] and s["st_shndx"] != "SHN_UNDEF"):
                syms.setdefault(s["st_value"], (s.name, s["st_size"]))
        if syms:
            return syms
    return {}


def walk(md, base, code, start, size):
    seen, work = set(), [start]
    cond = selfloop = 0
    while work:
        pc = work.pop()
        while start <= pc < start + size and pc not in seen:
            seen.add(pc)
            insn = next(md.disasm(code[pc - base:pc - base + 4], pc), None)
            if insn is None:
                break
            m = insn.mnemonic
            if m.startswith("b.") or m in COND:
                cond += 1
                work.append(insn.operands[-1].imm)
                pc += 4
            elif m == "b":
                t = insn.operands[0].imm
                selfloop += t == pc
                work.append(t)
                break
            elif m in STOP:
                break
            else:
                pc += 4
    return {"instructions": len(seen), "conditional_branches": cond,
            "self_loops": selfloop}


def metrics(path):
    with open(path, "rb") as f:
        elf = ELFFile(f)
        text = elf.get_section_by_name(".text")
        base, code = text["sh_addr"], text.data()
        md = capstone.Cs(capstone.CS_ARCH_ARM64, capstone.CS_MODE_ARM)
        md.detail = True
        per = {name: walk(md, base, code, addr, size)
               for addr, (name, size) in sorted(functions(elf).items())
               if base <= addr < base + len(code)}
    total = {k: sum(v[k] for v in per.values())
             for k in ("instructions", "conditional_branches", "self_loops")}
    total["functions"] = len(per)
    return {"total": total, "functions": per}


if __name__ == "__main__":
    print(json.dumps({p: metrics(p)["total"] for p in sys.argv[1:]},
                     indent=1))
