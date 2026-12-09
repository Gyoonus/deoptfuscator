"""The instruction sets deobfuscate-so supports: ARM64 and x86-64.

The provers and the folds work on angr's VEX lifting, which does not
depend on the instruction set. What does is here: which instructions are
conditional branches and how to patch them, which instructions only write
registers, and the calling convention (which registers a call keeps, and
which ones a callee or a caller may read).

Register names in the sets below are canonical: one name per register,
whatever part of it an instruction uses (x0 for w0, v0 for q0/d0/s0, rax
for eax/al/ah), but for a part that a set holds alone (al: a call reads al,
not the rest of rax). Liveness follows the registers byte by byte (their
VEX offsets, see Arch.bytes_of) and the flags as Arch.flag_units.
"""

import collections
import types
from types import MappingProxyType

# VEX's flag thunk: the flags are computed from an operation and its
# operands when they are read.
FLAGS = ("cc_op", "cc_dep1", "cc_dep2", "cc_ndep")

# A conditional select (`csel` and its family on ARM64, `cmovcc` between
# registers on x86-64): the instruction at address writes `width` bits of
# register dst, zero-extended. If its condition holds, they are those of
# register if_true (None: zero). `always` and `never` are the bytes of the
# unconditional instruction that does the same when the condition always
# or never holds. if_false is the register the other value comes from.
Select = collections.namedtuple(
    "Select", "address size dst if_true if_false width always never")

# How an instruction uses its own address (Arch.pc_relative), for a file
# loaded anywhere (common.load_base): dest is the register it writes an
# address made from it into (adrp, adr, lea rip; the return address of an
# ARM64 call), and size its bytes; memory, whether its memory accesses at
# a constant address are at one made from it (lea's operand is not an
# access; a literal load, rip-relative operands); pushes, whether it
# stores its return address (an x86-64 call).
PcRelative = collections.namedtuple("PcRelative", "dest size memory pushes")


class Arch:
    name = ""        # in reports
    angr_name = ""   # proj.arch.name
    max_insn = 4     # bytes to read to decode one instruction
    ret_sp = 0       # bytes a return adds to the stack pointer of the call
    sp = ""          # canonical name of the stack pointer
    lr = None        # of the link register, if any
    gpr = frozenset()
    callee_saved = frozenset()   # angr names, kept across a call
    call_reads = frozenset()     # what a callee may read
    ret_reads = frozenset()      # what a caller may read after a return
    # A register the platform may reserve, and a caller then read after a
    # return (deflat.py, Threader._clobber_only).
    platform = frozenset()
    by_definition = frozenset()  # call_reads a function's definition decides
    args = ()                    # integer argument registers, in order
    result = None                # register of an integer or pointer result
    # Read by any call with a prototype: the vector argument registers, the
    # stack pointer and the like; and by a variadic call besides its
    # arguments.
    prototype_base = frozenset()
    variadic_reads = frozenset()
    pure = frozenset()           # mnemonics that only write registers
    # Mnemonics that store one register (or an immediate) and do nothing
    # else, without writeback: the stores a walk of deflat.py may skip.
    STORES = frozenset()
    # Bytes below the stack pointer that a signal handler leaves as they
    # are (the System V AMD64 ABI's red zone; AAPCS64 has none).
    red_zone = 0
    flag_units = ("flags",)      # the flags, as liveness follows them
    calling_convention = ""      # the assumption, for reports
    prototype_assumption = ""    # of calls to standard library functions
    decoding = None              # an assumption on instruction decoding
    lifter = ""
    # angr's CFGFast also decodes the gaps between the code it finds (its
    # complete and smart scans).
    complete_scan = True

    # Sizes (branch, jump) branch_and_jump tries, smallest first.
    BRANCH_JUMP_SIZES = ()

    def branch_and_jump(self, form, address, to, other, room):
        """room bytes at address: nops, then the branch form to `to` and a
        jump to other, at the end (see taken); None if they do not fit
        or reach."""
        for size, jsize in self.BRANCH_JUMP_SIZES:
            a = address + room - size - jsize
            if a < address:
                continue
            try:
                branch = self.branch_form(form, a, to, size)
                jump = self.taken(types.SimpleNamespace(address=a + size,
                                                        size=jsize), other)
            except ValueError:
                continue
            if len(branch) == size:
                return self.nops(a - address) + branch + jump
        return None
    def __init__(self, arch):
        """arch: angr's arch. Builds the canonical register names."""
        self.base = {}    # VEX byte offset -> (canonical name, offset, size)
        self.canon = {}   # any register name (angr, capstone) -> canonical
        self.thunk = {}   # FLAGS name -> VEX offset
        bytes_of = {}     # canonical name -> its VEX byte offsets
        parts = {}        # name of part of a register (al) -> its bytes
        for r in arch.register_list:
            if not r.size:
                continue
            name = self.rename(r.name)
            if name in FLAGS:
                self.thunk[name] = r.vex_offset
            for b in range(r.vex_offset, r.vex_offset + r.size):
                if b not in self.base:
                    self.base[b] = (name, r.vex_offset, r.size)
                    bytes_of.setdefault(name, set()).add(b)
            for n in (r.name, *r.alias_names,
                      *(s[0] for s in r.subregisters)):
                self.canon.setdefault(n, name)
            for n, off, size in r.subregisters:
                parts.setdefault(n, frozenset(range(r.vex_offset + off,
                                                    r.vex_offset + off
                                                    + size)))
        self.bytes_of = {n: frozenset(b) for n, b in bytes_of.items()}
        for n, b in parts.items():
            self.bytes_of.setdefault(n, b)
        self.thunk_offsets = frozenset(self.thunk.values())

    def rename(self, name):
        return name

    def flag_effects(self, irsb):
        """(reads, writes, changes) of the flags by one lifted instruction,
        in flag_units. Here the flags are one unit: a read of the thunk
        reads them, a write of all of it writes them, and a write of part
        of it changes them and reads them (the rest is kept)."""
        gets = any(e.tag == "Iex_Get" and e.offset in self.thunk_offsets
                   for st in irsb.statements for e in st.expressions)
        puts = {st.offset for st in irsb.statements
                if st.tag == "Ist_Put" and st.offset in self.thunk_offsets}
        every = frozenset(self.flag_units)
        none = frozenset()
        whole = puts == self.thunk_offsets
        return (every if gets or (puts and not whole) else none,
                every if whole else none,
                every if puts else none)

    def prototype_reads(self, n_args):
        """What a callee with a known prototype may read: n_args integer
        arguments (None: variadic, see libc.py)."""
        if n_args is None:
            return self.prototype_base | set(self.args) | self.variadic_reads
        return self.prototype_base | set(self.args[:n_args])

    def register(self, cs_name):
        """The canonical name of a capstone register name, or None."""
        return self.canon.get(cs_name.lower()) if cs_name else None

    def select(self, insn):
        """The Select that insn is, or None."""
        return None

    def pc_relative(self, insn):
        """The PcRelative of insn, or None if it does not use its own
        address but to fall through or branch."""
        return None

    def is_jump_register(self, insn):
        """Whether insn is an indirect jump (not a call or a return)."""
        return False

    @staticmethod
    def fall(insn):
        return insn.address + insn.size

    @staticmethod
    def target(insn):
        return insn.operands[-1].imm


class Arm64(Arch):
    name = "AArch64"
    angr_name = "AARCH64"
    max_insn = 4
    sp = "sp"
    lr = "x30"
    NOP = 0xD503201F
    COND = frozenset({"cbz", "cbnz", "tbz", "tbnz"})
    CALLS = frozenset({"bl", "blr", "blraa", "blrab", "blraaz", "blrabz"})
    RETURNS = frozenset({"ret", "retaa", "retab"})
    STOPS = frozenset({"br", "braa", "brab", "braaz", "brabz", "eret"})
    gpr = frozenset(f"x{i}" for i in range(31))
    # AAPCS64: a call returns with these as they were. The compiler that
    # made the code relied on it as well; the rest is unknown after a call.
    callee_saved = frozenset({f"x{i}" for i in range(19, 30)} | {"xsp"})
    call_reads = frozenset({f"x{i}" for i in range(9)} | {"x18", "sp"}
                           | {f"v{i}" for i in range(8)})
    ret_reads = frozenset({f"x{i}" for i in range(8)}
                          | {f"x{i}" for i in range(18, 31)} | {"sp"}
                          | {f"v{i}" for i in range(16)})
    # x18: the platform register (AAPCS64), a temporary on Linux.
    platform = frozenset({"x18"})
    # x8 carries the address of a returned structure: only a function that
    # returns one reads it.
    by_definition = frozenset({"x8"})
    args = tuple(f"x{i}" for i in range(8))
    result = "x0"
    prototype_base = frozenset({"x18", "sp"} | {f"v{i}" for i in range(8)})
    # No memory access, no system registers, cannot trap.
    pure = frozenset({
        "mov", "movz", "movn", "movk", "mvn", "adr", "adrp", "add", "sub",
        "neg", "mul", "mneg", "madd", "msub", "smull", "umull", "smulh",
        "umulh", "and", "orr", "eor", "orn", "eon", "bic", "lsl", "lsr",
        "asr", "ror", "ubfx", "sbfx", "ubfiz", "sbfiz", "bfi", "bfxil",
        "sxtb", "sxth", "sxtw", "uxtb", "uxth", "csel", "csinc", "csinv",
        "csneg", "cset", "csetm", "cinc", "cinv", "cneg", "nop", "cmp",
        "cmn", "tst", "ccmp", "ccmn", "adds", "subs", "ands", "negs"})
    LOADS = MappingProxyType({
        "ldr": None, "ldur": None, "ldrb": 1, "ldurb": 1, "ldrsb": 1,
        "ldursb": 1, "ldrh": 2, "ldurh": 2, "ldrsh": 2, "ldursh": 2,
        "ldrsw": 4, "ldursw": 4})  # access size; None: the register's
    STORES = frozenset({"str", "stur", "strb", "sturb", "strh", "sturh"})
    calling_convention = (
        "Calls follow AAPCS64: a call returns to the instruction after it "
        "(the prover checks a return whose address it knows: one that is "
        "not the x30 of the function's start makes the code of the "
        "callers unprovable, like that of an indirect jump whose targets "
        "are not listed) "
        "with x19-x29 and sp as they were; a callee reads no register but "
        "its arguments (x0-x8, v0-v7), sp and x18; after a return, the "
        "caller reads no register the callee wrote but x0-x7, v0-v15, "
        "x19-x29, sp and x18.")
    by_definition_assumption = (
        "A call through the PLT to a function this library defines reads x8 "
        "(the indirect result register) only if the library's definition "
        "does: a definition that interposes it at load time has the same "
        "prototype.")
    prototype_assumption = (
        "A call through the PLT to a function named like a C11 standard "
        "library function (or like one of the glibc functions listed in "
        "libc.py) has that function's prototype, as C11 7.1.3 reserves "
        "these names: it reads its integer arguments and no other of x0-x8 "
        "(none of them returns a structure in memory).")
    lifter = "angr's VEX lifter models the ARM64 instructions correctly."

    def rename(self, name):
        if name in ("xsp", "wsp", "sp"):
            return "sp"
        if name[0] == "q" and name[1:].isdigit():
            return "v" + name[1:]
        return name

    def register(self, cs_name):
        if not cs_name:
            return None
        n = cs_name.lower()
        if n[0] in "wx" and n[1:].isdigit():
            return "x" + n[1:]
        if n[0] in "bhsdqv" and n[1:].isdigit():
            return "v" + n[1:]
        return {"sp": "sp", "wsp": "sp", "fp": "x29", "lr": "x30",
                "x29": "x29", "x30": "x30"}.get(n)

    def is_cond(self, insn):
        return insn.mnemonic.startswith("b.") or insn.mnemonic in self.COND

    def is_call(self, insn):
        return insn.mnemonic in self.CALLS

    def is_jump_register(self, insn):
        return insn.mnemonic in self.STOPS and insn.mnemonic != "eret"

    def call_target(self, insn):
        """The target of a direct call, else None."""
        return insn.operands[0].imm if insn.mnemonic == "bl" else None

    def jump_target(self, insn):
        """The target of a direct unconditional jump, else None."""
        return insn.operands[0].imm if insn.mnemonic == "b" else None

    def is_nop(self, insn):
        return insn.mnemonic == "nop"

    def is_compare(self, insn):
        """Whether insn only sets the flags from registers and an
        immediate (cmp, cmn, tst): a copy of it runs the same anywhere."""
        from capstone.arm64 import ARM64_OP_IMM, ARM64_OP_REG
        return (insn.mnemonic in ("cmp", "cmn", "tst")
                and all(op.type in (ARM64_OP_REG, ARM64_OP_IMM)
                        for op in insn.operands))

    def flow(self, insn):
        """(kind, next addresses) for liveness: kind is "next", "call",
        "return" or "unknown" (indirect jump, trap)."""
        m = insn.mnemonic
        if m in self.CALLS:
            return "call", [self.fall(insn)]
        if m in self.RETURNS:
            return "return", []
        if m in self.STOPS:
            return "unknown", []
        if self.is_cond(insn):
            return "next", [self.target(insn), self.fall(insn)]
        return "next", [self.fall(insn)]

    def nops(self, n):
        """n bytes of nops (n a multiple of 4)."""
        return self.NOP.to_bytes(4, "little") * (n // 4)

    def taken(self, insn, target):
        """Bytes that replace insn (an address and a size) with a jump to
        target, at its end: nops before it, if there is room (they run
        and do nothing), so that no byte is left after the jump that
        nothing runs (a later pass would take it for a way in)."""
        a = insn.address + insn.size - 4
        off = (target - a) >> 2
        if not -(1 << 25) <= off < (1 << 25):
            raise ValueError(f"b from {a:#x} cannot reach {target:#x}")
        return (self.nops(insn.size - 4)
                + (0x14000000 | (off & 0x3FFFFFF)).to_bytes(4, "little"))

    def not_taken(self, insn):
        return self.NOP.to_bytes(4, "little")

    BRANCH_ON_ROOM = 8  # the least room branch_on needs
    BRANCH_JUMP_SIZES = ((4, 4),)

    def branch_on(self, insn, target, other, room):
        """Bytes for room bytes from the select insn: nops, then a branch
        to target on the condition the select moves its first operand on
        (b.cond) and a jump to other, at the end (branch_and_jump)."""
        cc = int.from_bytes(insn.bytes, "little") >> 12 & 0xF
        code = self.branch_and_jump(("cc", cc), insn.address, target, other,
                                    room)
        if code is None:
            raise ValueError(f"no room for a b.cond and a b at "
                             f"{insn.address:#x}, or too far")
        return code

    # Conditional branches an indirect jump may become (deflat.py,
    # Threader.indirect): on the flags (b.cond, every condition but al and
    # nv), on a register being zero (cbz, cbnz: of all 64 bits or of the
    # low 32) and on one of its bits (tbz, tbnz).
    def branch_forms(self):
        forms = [("cc", c) for c in range(14)]
        for r in range(31):
            for wide in (True, False):
                forms += [("cbz", r, wide, nz) for nz in (False, True)]
            for b in range(64):
                forms += [("tbz", r, b, nz) for nz in (False, True)]
        return forms

    @staticmethod
    def form_guard(form, regs):
        """The condition of a branch form of x0..x30 (regs, angr
        expressions), but for flag forms (None: run the branch)."""
        from angr import claripy
        if form[0] == "cbz":
            _, r, wide, nz = form
            v = regs[r] if wide else regs[r][31:0]
            return v != 0 if nz else v == 0
        if form[0] == "tbz":
            _, r, b, nz = form
            return regs[r][b] == (1 if nz else 0)
        return None

    def branch_form(self, form, address, target, room):
        """Bytes at address for room bytes: the branch form to target,
        then nops; ValueError if it cannot reach target."""
        off = (target - address) >> 2
        if form[0] == "tbz":
            _, r, b, nz = form
            if not -(1 << 13) <= off < (1 << 13):
                raise ValueError(f"tbz from {address:#x} cannot reach "
                                 f"{target:#x}")
            w = ((b >> 5) << 31 | (0x37000000 if nz else 0x36000000)
                 | (b & 31) << 19 | (off & 0x3FFF) << 5 | r)
        else:
            if not -(1 << 18) <= off < (1 << 18):
                raise ValueError(f"branch from {address:#x} cannot reach "
                                 f"{target:#x}")
            if form[0] == "cc":
                w = 0x54000000 | (off & 0x7FFFF) << 5 | form[1]
            else:
                _, r, wide, nz = form
                w = ((1 << 31 if wide else 0)
                     | (0x35000000 if nz else 0x34000000)
                     | (off & 0x7FFFF) << 5 | r)
        if room < 4:
            raise ValueError(f"no room for a branch at {address:#x}")
        return (w.to_bytes(4, "little")
                + self.NOP.to_bytes(4, "little") * ((room - 4) // 4))

    # Loads from a label (literal): the address is the instruction's plus
    # an offset.
    LITERAL = frozenset({"ldr", "ldrsw", "prfm"})

    def pc_relative(self, insn):
        from capstone.arm64 import ARM64_OP_IMM, ARM64_OP_MEM
        m, ops = insn.mnemonic, insn.operands
        if m in ("adr", "adrp"):
            return PcRelative(insn.reg_name(ops[0].reg), 8, False, False)
        if m in self.CALLS:
            return PcRelative("x30", 8, False, False)
        if (m in self.LITERAL and ops and ops[-1].type == ARM64_OP_IMM
                and not any(op.type == ARM64_OP_MEM for op in ops)):
            return PcRelative(None, 0, True, False)
        return None

    def select(self, insn):
        """csel, csinc, csinv, csneg and their aliases (cset, csetm, cinc,
        cinv, cneg): Rd = cond ? Rn : f(Rm), where register 31 is zero."""
        w = int.from_bytes(insn.bytes, "little")
        if w & 0x3FE00800 != 0x1A800000:
            return None
        sf = w & 0x80000000
        negate, inc = (w >> 30) & 1, (w >> 10) & 1
        rm, rn, rd = (w >> 16) & 31, (w >> 5) & 31, w & 31
        if rd == 31:
            return None  # only the flags matter, and it sets none
        always = sf | 0x2A0003E0 | rn << 16 | rd       # mov rd, rn
        if not negate and not inc:
            never = sf | 0x2A0003E0 | rm << 16 | rd    # mov rd, rm
        elif not negate and rm == 31:
            never = sf | 0x52800020 | rd               # mov rd, #1
        elif not negate:
            never = sf | 0x11000400 | rm << 5 | rd     # add rd, rm, #1
        elif not inc:
            never = sf | 0x2A2003E0 | rm << 16 | rd    # mvn rd, rm
        else:
            never = sf | 0x4B0003E0 | rm << 16 | rd    # neg rd, rm

        def name(r):
            return None if r == 31 else f"x{r}"
        return Select(insn.address, 4, name(rd), name(rn), name(rm),
                      64 if sf else 32, always.to_bytes(4, "little"),
                      never.to_bytes(4, "little"))


class Amd64(Arch):
    name = "x86-64"
    STORES = frozenset({"mov"})  # with a memory operand: a store
    red_zone = 128
    angr_name = "AMD64"
    max_insn = 15
    ret_sp = 8  # the call pushed the return address, the return pops it
    sp = "rsp"
    lr = None
    JCC = frozenset({"jo", "jno", "jb", "jae", "je", "jne", "jbe", "ja",
                     "js", "jns", "jp", "jnp", "jl", "jge", "jle", "jg"})
    STOPS = frozenset({"hlt", "ud2", "ud1", "ud0", "int3", "int", "int1",
                       "into", "syscall", "sysenter", "iret", "iretq",
                       "ljmp", "lcall", "loop", "loope", "loopne", "jrcxz",
                       "jecxz"})
    gpr = frozenset({"rax", "rcx", "rdx", "rbx", "rsp", "rbp", "rsi", "rdi",
                     *(f"r{i}" for i in range(8, 16))})
    # System V AMD64 ABI.
    callee_saved = frozenset({"rbx", "rbp", "r12", "r13", "r14", "r15",
                              "rsp"})
    # Arguments, al (the number of vector registers a variadic call
    # passes; not the rest of rax), r10 (static chain), the direction flag
    # and fs (TLS).
    call_reads = frozenset({"rdi", "rsi", "rdx", "rcx", "r8", "r9", "al",
                            "r10", "rsp", "d", "fs"}
                           | {f"zmm{i}" for i in range(8)})
    ret_reads = frozenset({"rax", "rdx", "zmm0", "zmm1", "rbx", "rbp",
                           "r12", "r13", "r14", "r15", "rsp", "d", "fs"})
    # al is read only by a variadic function.
    by_definition = frozenset({"al"})
    args = ("rdi", "rsi", "rdx", "rcx", "r8", "r9")
    result = "rax"
    prototype_base = frozenset({"rsp", "d", "fs"}
                               | {f"zmm{i}" for i in range(8)})
    variadic_reads = frozenset({"al"})
    # No store, cannot trap (no division). A memory operand is a load,
    # allowed only where it cannot fault (liveness.py).
    pure = frozenset({
        "mov", "movabs", "movzx", "movsx", "movsxd", "lea", "add", "sub",
        "adc", "sbb", "and", "or", "xor", "not", "neg", "inc", "dec",
        "imul", "mul", "shl", "sal", "shr", "sar", "rol", "ror", "shld",
        "shrd", "cmp", "test", "bt", "bswap", "cdqe", "cwde", "cbw", "cdq",
        "cqo", "cwd", "nop", "endbr64",
        *(f"set{c}" for c in ("o", "no", "b", "ae", "e", "ne", "be", "a",
                              "s", "ns", "p", "np", "l", "ge", "le", "g")),
        *(f"cmov{c}" for c in ("o", "no", "b", "ae", "e", "ne", "be", "a",
                               "s", "ns", "p", "np", "l", "ge", "le",
                               "g"))})
    calling_convention = (
        "Calls follow the System V AMD64 ABI: a call returns to the "
        "instruction after it (the prover checks the stores it can place: "
        "one into the return address makes the code of the callers "
        "unprovable, like that of an indirect jump whose targets are not "
        "listed) with rbx, rbp, r12-r15 and rsp as they were; "
        "a callee reads no register but its arguments (rdi, rsi, rdx, rcx, "
        "r8, r9, xmm0-xmm7), al, r10, rsp, fs and the direction flag; after "
        "a return, the caller reads no register the callee wrote but rax, "
        "rdx, xmm0, xmm1, rbx, rbp, r12-r15, rsp, fs and the direction "
        "flag.")
    by_definition_assumption = (
        "A call through the PLT to a function this library defines reads al "
        "(the number of vector registers of a variadic call) only if the "
        "library's definition does: a definition that interposes it at "
        "load time has the same prototype.")
    prototype_assumption = (
        "A call through the PLT to a function named like a C11 standard "
        "library function (or like one of the glibc functions listed in "
        "libc.py) has that function's prototype, as C11 7.1.3 reserves "
        "these names: it reads its integer arguments and no other of rdi, "
        "rsi, rdx, rcx, r8, r9 and r10, and al only if it is variadic.")
    decoding = (
        "Instructions do not overlap: the code runs the instructions angr "
        "decodes from function starts, references and branch targets. A "
        "block that overlaps another at a different instruction boundary is "
        "not patched, and the blocks it leads to are treated as entered "
        "from anywhere.")
    lifter = "angr's VEX lifter models the x86-64 instructions correctly."
    flag_units = ("cf", "pf", "af", "zf", "sf", "of")
    # The flags amd64g_calculate_condition tests, by condition (VEX's
    # AMD64Condcode: O, NO, B, NB, Z, NZ, BE, NBE, S, NS, P, NP, L, NL, LE,
    # NLE).
    COND_FLAGS = MappingProxyType({
        c: frozenset(f) for c, f in enumerate((
            {"of"}, {"of"}, {"cf"}, {"cf"}, {"zf"}, {"zf"}, {"cf", "zf"},
            {"cf", "zf"}, {"sf"}, {"sf"}, {"pf"}, {"pf"}, {"sf", "of"},
            {"sf", "of"}, {"sf", "of", "zf"}, {"sf", "of", "zf"}))})
    # The thunk operations that take CF from cc_ndep and the other flags
    # from their result (AMD64G_CC_OP_INCB to _DECQ).
    INC_DEC = range(21, 29)
    # Scanning the gaps (alignment padding) decodes from the middle of
    # instructions: decode only from symbols, references and branch
    # targets.
    complete_scan = False

    def flag_effects(self, irsb):
        """As Arch.flag_effects, flag by flag. A condition (jcc, setcc,
        cmovcc) reads the flags it tests and a carry (adc, sbb, inc, dec)
        reads CF; any other use of the thunk reads every flag. A write of
        the whole thunk writes every flag, but inc and dec keep CF: they
        put the carry they read into cc_ndep, and with their operation CF
        comes from there. When that is all they do with it, they neither
        read nor change CF."""
        from pyvex.expr import CCall, Const, Get, RdTmp
        every = frozenset(self.flag_units)
        held = set()    # temporaries holding part of the thunk
        carries = {}    # temporary holding CF, from the thunk -> statements
        reads, puts = set(), {}
        for st in irsb.statements:
            data = getattr(st, "data", None)
            if (st.tag == "Ist_WrTmp" and isinstance(data, Get)
                    and data.offset in self.thunk_offsets):
                held.add(st.tmp)
                continue
            if (st.tag == "Ist_WrTmp" and isinstance(data, CCall)
                    and data.args and all(isinstance(x, RdTmp)
                                          and x.tmp in held
                                          for x in data.args[1:])):
                cond = data.args[0]
                if (data.cee.name == "amd64g_calculate_condition"
                        and isinstance(cond, Const)):
                    reads |= self.COND_FLAGS.get(cond.con.value, every)
                    continue
                if (data.cee.name == "amd64g_calculate_rflags_c"
                        and isinstance(cond, RdTmp) and cond.tmp in held):
                    carries[st.tmp] = []
                    continue
            for e in st.expressions:
                if isinstance(e, RdTmp):
                    if e.tmp in held:
                        reads |= every
                    if e.tmp in carries:
                        carries[e.tmp].append(st)
            if st.tag == "Ist_Put" and st.offset in self.thunk_offsets:
                puts[st.offset] = data
        writes = changes = frozenset()
        if puts:
            changes = every
            if set(puts) == self.thunk_offsets:
                writes = every
            else:
                reads |= every  # a write of part of the thunk keeps the rest
        op = puts.get(self.thunk["cc_op"])
        for uses in carries.values():
            if (isinstance(op, Const) and op.con.value in self.INC_DEC
                    and len(uses) == 1 and uses[0].tag == "Ist_Put"
                    and uses[0].offset == self.thunk["cc_ndep"]):
                writes, changes = writes - {"cf"}, changes - {"cf"}
            else:
                reads.add("cf")
        return frozenset(reads), writes, changes

    def is_cond(self, insn):
        return insn.mnemonic in self.JCC

    def is_call(self, insn):
        return insn.mnemonic == "call"

    def is_jump_register(self, insn):
        return insn.mnemonic == "jmp" and self._imm(insn) is None

    def _imm(self, insn):
        from capstone.x86 import X86_OP_IMM
        ops = insn.operands
        if len(ops) == 1 and ops[0].type == X86_OP_IMM:
            return ops[0].imm
        return None

    def call_target(self, insn):
        return self._imm(insn) if insn.mnemonic == "call" else None

    def jump_target(self, insn):
        return self._imm(insn) if insn.mnemonic == "jmp" else None

    def is_nop(self, insn):
        return insn.mnemonic == "nop"

    def is_compare(self, insn):
        """Whether insn only sets the flags from registers and an
        immediate (cmp, test): a copy of it runs the same anywhere."""
        from capstone.x86 import X86_OP_IMM, X86_OP_REG
        return (insn.mnemonic in ("cmp", "test")
                and all(op.type in (X86_OP_REG, X86_OP_IMM)
                        for op in insn.operands))

    def flow(self, insn):
        m = insn.mnemonic
        if m == "call":
            return "call", [self.fall(insn)]
        if m in ("ret", "retq"):
            return "return", []
        if m in self.STOPS or (m == "jmp" and self.jump_target(insn) is None):
            return "unknown", []
        if self.is_cond(insn):
            return "next", [self.target(insn), self.fall(insn)]
        return "next", [self.fall(insn)]

    # Recommended multi-byte nops, 1 to 9 bytes.
    NOPS = (b"", b"\x90", b"\x66\x90", b"\x0f\x1f\x00", b"\x0f\x1f\x40\x00",
            b"\x0f\x1f\x44\x00\x00", b"\x66\x0f\x1f\x44\x00\x00",
            b"\x0f\x1f\x80\x00\x00\x00\x00",
            b"\x0f\x1f\x84\x00\x00\x00\x00\x00",
            b"\x66\x0f\x1f\x84\x00\x00\x00\x00\x00")

    def nops(self, n):
        out = b""
        while n > 0:
            k = min(n, 9)
            out += self.NOPS[k]
            n -= k
        return out

    def taken(self, insn, target):
        """jmp rel8 or rel32 to target at the end of insn (an address and
        a size), nops before it (they run and do nothing), so that no
        byte is left after the jump that nothing runs (a later pass would
        take it for a way in)."""
        n = insn.size
        rel = target - (insn.address + n)
        if n >= 2 and -128 <= rel < 128:
            code = b"\xeb" + (rel & 0xFF).to_bytes(1, "little")
        elif n >= 5:
            code = b"\xe9" + (rel & 0xFFFFFFFF).to_bytes(4, "little")
        else:
            raise ValueError(f"jmp from {insn.address:#x} cannot reach "
                             f"{target:#x} in {n} bytes")
        return self.nops(n - len(code)) + code

    def not_taken(self, insn):
        return self.nops(insn.size)

    BRANCH_ON_ROOM = 4  # jcc and jmp rel8; rel32 needs up to 11
    BRANCH_JUMP_SIZES = ((2, 2), (2, 5), (6, 2), (6, 5))

    def branch_on(self, insn, target, other, room):
        """Bytes for room bytes from the cmov insn: nops, then a jcc to
        target on the cmov's condition and a jmp to other, at the end
        (branch_and_jump)."""
        b = bytes(insn.bytes)
        cc = b[2 if 0x40 <= b[0] <= 0x4F else 1] - 0x40
        code = self.branch_and_jump(("cc", cc), insn.address, target, other,
                                    room)
        if code is None:
            raise ValueError(f"no room for a jcc and a jmp at "
                             f"{insn.address:#x}")
        return code

    REGS64 = ("rax", "rcx", "rdx", "rbx", "rsp", "rbp", "rsi", "rdi",
              "r8", "r9", "r10", "r11", "r12", "r13", "r14", "r15")

    # Conditional branches an indirect jump may become (deflat.py,
    # Threader.indirect): jcc, on the flags.
    def branch_forms(self):
        return [("cc", c) for c in range(16)]

    @staticmethod
    def form_guard(form, regs):
        return None

    def branch_form(self, form, address, target, room):
        """Bytes at address for room bytes: jcc to target (rel8, else
        rel32), then nops; ValueError if there is no room."""
        cc = form[1]
        rel8 = target - (address + 2)
        if -128 <= rel8 < 128:
            code = bytes([0x70 + cc, rel8 & 0xFF])
        else:
            code = (bytes([0x0F, 0x80 + cc])
                    + ((target - (address + 6)) & 0xFFFFFFFF).to_bytes(
                        4, "little"))
        if room < len(code):
            raise ValueError(f"no room for a jcc at {address:#x}")
        return code + self.nops(room - len(code))

    def pc_relative(self, insn):
        from capstone.x86 import X86_OP_MEM, X86_REG_RIP
        ops = insn.operands
        rip = any(op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP
                  for op in ops)
        call = insn.mnemonic == "call"
        if insn.mnemonic == "lea" and rip:
            return PcRelative(insn.reg_name(ops[0].reg), ops[0].size, False,
                              False)
        if rip or call:
            return PcRelative(None, 0, rip, call)
        return None

    def select(self, insn):
        """cmovcc between two 32-bit or 64-bit registers. Not from memory
        (the load may fault whatever the condition), and not 16-bit (it
        keeps the rest of the destination)."""
        b = bytes(insn.bytes)
        rex = b[0] if 0x40 <= b[0] <= 0x4F else 0
        i = 1 if rex else 0
        if len(b) != i + 3 or b[i] != 0x0F or not 0x40 <= b[i + 1] <= 0x4F:
            return None
        modrm = b[i + 2]
        if modrm >> 6 != 3:
            return None
        dst = (modrm >> 3) & 7 | (rex & 4) << 1
        src = modrm & 7 | (rex & 1) << 3
        pre = bytes([rex]) if rex else b""
        always = pre + bytes([0x8B, modrm]) + b"\x90"  # mov dst, src
        if rex & 8:
            never = self.nops(len(b))
        else:
            # A 32-bit cmov clears the upper half of dst even when it
            # does not move: mov dst, dst.
            high = 5 if dst >= 8 else 0
            never = ((bytes([0x40 | high]) if rex else b"")
                     + bytes([0x8B, 0xC0 | (dst & 7) << 3 | dst & 7])
                     + b"\x90")
        return Select(insn.address, len(b), self.REGS64[dst],
                      self.REGS64[src], self.REGS64[dst],
                      64 if rex & 8 else 32, always, never)


ARCHS = {a.angr_name: a for a in (Arm64, Amd64)}


def arch_of(proj):
    """The Arch of an angr project, or None if not supported."""
    cls = ARCHS.get(proj.arch.name)
    return cls(proj.arch) if cls else None
