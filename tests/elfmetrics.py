#!/usr/bin/env python3
"""Static metrics of an ARM64 or x86-64 ELF file, independent of the
deobfuscator.

For every function symbol (.symtab, else .dynsym), the instructions and
conditional branches reachable from its entry by recursive descent: direct
branches are followed, calls fall through, indirect jumps and returns stop,
and branches out of the symbol (tail calls) are not followed. Also counts
reachable self-loops (`b .`, `jmp .`), which is what O-LLVM's bogus blocks
become once compiled. Nothing is executed.

Usage: python3 tests/elfmetrics.py LIB.so [LIB2.so ...]
"""

import json
import sys

import capstone
from elftools.elf.elffile import ELFFile

ARM64_COND = {"cbz", "cbnz", "tbz", "tbnz"}
ARM64_STOP = {"ret", "retaa", "retab", "br", "braa", "brab", "braaz",
              "brabz", "brk", "udf", "hlt"}
X86_COND = {"jo", "jno", "jb", "jae", "je", "jne", "jbe", "ja", "js", "jns",
            "jp", "jnp", "jl", "jge", "jle", "jg", "jrcxz", "jecxz", "loop",
            "loope", "loopne"}
X86_STOP = {"ret", "retq", "hlt", "ud2", "int3", "ljmp", "iret", "iretq"}


def classify(x86, insn):
    """("cond", target), ("jump", target), ("stop", None) or ("next",
    None)."""
    m = insn.mnemonic
    if x86:
        if m in X86_COND:
            return "cond", insn.operands[-1].imm
        if m == "jmp":
            op = insn.operands[0]
            if op.type == capstone.x86.X86_OP_IMM:
                return "jump", op.imm
            return "stop", None
        return ("stop", None) if m in X86_STOP else ("next", None)
    if m.startswith("b.") or m in ARM64_COND:
        return "cond", insn.operands[-1].imm
    if m == "b":
        return "jump", insn.operands[0].imm
    return ("stop", None) if m in ARM64_STOP else ("next", None)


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


def walk(md, x86, base, code, start, size):
    seen, work = set(), [start]
    cond = selfloop = 0
    while work:
        pc = work.pop()
        while start <= pc < start + size and pc not in seen:
            seen.add(pc)
            insn = next(md.disasm(code[pc - base:pc - base + 15], pc), None)
            if insn is None:
                break
            kind, t = classify(x86, insn)
            if kind == "cond":
                cond += 1
                work.append(t)
                pc += insn.size
            elif kind == "jump":
                selfloop += t == pc
                work.append(t)
                break
            elif kind == "stop":
                break
            else:
                pc += insn.size
    return {"instructions": len(seen), "conditional_branches": cond,
            "self_loops": selfloop}


def metrics(path):
    with open(path, "rb") as f:
        elf = ELFFile(f)
        text = elf.get_section_by_name(".text")
        base, code = text["sh_addr"], text.data()
        x86 = elf["e_machine"] == "EM_X86_64"
        if x86:
            md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64)
        elif elf["e_machine"] == "EM_AARCH64":
            md = capstone.Cs(capstone.CS_ARCH_ARM64, capstone.CS_MODE_ARM)
        else:
            raise ValueError(f"{path}: {elf['e_machine']} not supported")
        md.detail = True
        per = {name: walk(md, x86, base, code, addr, size)
               for addr, (name, size) in sorted(functions(elf).items())
               if base <= addr < base + len(code)}
    total = {k: sum(v[k] for v in per.values())
             for k in ("instructions", "conditional_branches", "self_loops")}
    total["functions"] = len(per)
    return {"total": total, "functions": per}


if __name__ == "__main__":
    print(json.dumps({p: metrics(p)["total"] for p in sys.argv[1:]},
                     indent=1))
