# Native bogus control flow: ground truth and recall

Research notes for `deoptfuscator deobfuscate-so` (src/deopt/native/). The
question: of the branches an obfuscator inserted, how many does the tool
remove, and does it touch anything else?

Everything here is static: libraries are disassembled and symbolically
executed, never run.

## Ground truth

[groundtruth.py](groundtruth.py) labels each reachable conditional branch
of an O-LLVM-style build. O-LLVM's pass, and Pluto's, read two global
ints, `x.N` and `y.N`, in every predicate they insert, and the program
never reads them. A branch whose condition depends on a value loaded from
one of these globals is the obfuscator's (*tainted*); any other branch is
the program's own (*clean*). The label comes from a taint analysis that is
independent of the provers: it follows register values (including GOT
pointers hoisted out of loops, and across jump tables) through the
control-flow graph, and treats calls as the calling convention does
(AAPCS64 or the System V AMD64 ABI). It follows values through the
stack slots of a function's frame (stores and loads at a known offset from
the stack pointer at the function's start), but through no other memory:
any other load gives a value as tainted as its address.

Check on the soundness cases (`tests/fixtures/native/cases/libcases.O2.so`
and `cases/x86_64/libcases.O2.so`, with `--globals '^g_[xy]$'`): on both,
the 3 branches of `opaque_bcf` and `opaque_across_call` are tainted and
no `keep_*` branch is. On ARM64, in `keep_one_path_changes`, angr cannot
lift one block: its branch is not labelled, and the 2 branches after it
are unknown.

[evaluate.py](evaluate.py) runs it on the input and on the tool's output
(same addresses) and splits the input's branches by what the tool did.
*Recall* below is the share of tainted branches that are patched or no
longer reachable.

## Builds

All from cJSON v1.7.18 (`cJSON.c`), clang 18, `-O2`, bogus control flow
on every basic block of every function, with the plugins of
[lich4/ollvm-pass](https://github.com/lich4/ollvm-pass) at `592f215`:

| Build | Plugin | Conditional branches | Tainted |
|---|---|---:|---:|
| ARM64 plain | none | 694 | 0 |
| ARM64 O-LLVM (`tests/fixtures/native/cjson/libcjson.bcf.so`) | `obfuscator` | 1,901 | 1,275 |
| ARM64 Pluto | `pluto` (`{"enable-bcf": true}`) | 2,827 | 2,334 |
| ARM64 Hikari | `hikari` (`bcf_prob` 100, `bcf_cond_compl` 3) | 676 | n/a |
| x86-64 plain | none | 577 | 0 |
| x86-64 O-LLVM (`tests/fixtures/native/cjson/x86_64/libcjson.bcf.so`) | `obfuscator` | 1,841 | 1,345 |

Hikari's predicates load private globals that nothing writes. LLVM's
optimizer, which runs after the plugin, folds those loads to constants, so
at `-O2` the Hikari build has fewer branches than the plain one: the
compiler has already removed the bogus control flow. The Pluto plugin
needs `-include queue` to build with LLVM 18.

## Results

Tainted branches of the input that are still reachable in the output
(lower is better), and conditional branches reachable from the function
symbols after the tool (tests/elfmetrics.py):

| Build | Version | Tainted left | Removed | Branches after | Patched |
|---|---|---:|---:|---:|---:|
| ARM64 O-LLVM | `1bf4035` (provers, same-destination fold) | 222 of 1,275 | 82.6% | 778 | 1,008 |
| ARM64 O-LLVM | `5a9b95f` (dead-computation fold) | 6 of 1,275 | 99.5% | 562 | 1,280 |
| ARM64 O-LLVM | `c5d9769` (x8 from the library's definition) | 4 of 1,275 | 99.7% | 560 | 1,286 |
| ARM64 O-LLVM | `8570ef9` (standard C prototypes) | 1 of 1,275 | 99.9% | 557 | 1,289 |
| ARM64 Pluto | dead-computation fold, before following local calls | 106 of 2,334 | 95.5% | 589 | 2,235 |
| ARM64 Pluto | `5a9b95f` (dead-computation fold) | 55 of 2,334 | 97.6% | 538 | 2,289 |
| ARM64 Pluto | `c5d9769` (x8 from the library's definition) | 22 of 2,334 | 99.1% | 505 | 2,324 |
| ARM64 Pluto | `8570ef9` (standard C prototypes) | 9 of 2,334 | 99.6% | 492 | 2,337 |
| x86-64 O-LLVM | `671ade5` (x86-64 port) | 185 of 1,345 | 86.2% | 691 | 1,125 |
| x86-64 O-LLVM | `8570ef9` (standard C prototypes) | 181 of 1,345 | 86.5% | 687 | 1,132 |

The x86-64 rows use the ground truth as fixed in `c1590df` (it now
follows jump tables and treats a load through an unknown pointer as
unknown; before, 62 x86-64 branches that look exactly like the
obfuscator's were labelled clean). The fix changes no ARM64 or Pluto
count above.

Since `6276158`, the ground truth also follows stack slots. It labels 18
more branches of the Pluto build as the obfuscator's, and 2 more of the
x86-64 build (none of the ARM64 O-LLVM build). With it:

| Build | Version | Tainted left | Removed | Branches after | Patched |
|---|---|---:|---:|---:|---:|
| ARM64 O-LLVM | `8570ef9` (standard C prototypes) | 1 of 1,275 | 99.9% | 557 | 1,289 |
| ARM64 O-LLVM | `f112565` (stack slots) | 1 of 1,275 | 99.9% | 557 | 1,289 |
| ARM64 O-LLVM | `fdf122b` (register bytes, flags) | **1** of 1,275 | **99.9%** | **557** | 1,289 |
| ARM64 Pluto | `8570ef9` (standard C prototypes) | 22 of 2,352 | 99.1% | 492 | 2,337 |
| ARM64 Pluto | `f112565` (stack slots) | 18 of 2,352 | 99.2% | 487 | 2,342 |
| ARM64 Pluto | `fdf122b` (register bytes, flags) | **18** of 2,352 | **99.2%** | **487** | 2,342 |
| x86-64 O-LLVM | `8570ef9` (standard C prototypes) | 183 of 1,347 | 86.4% | 687 | 1,132 |
| x86-64 O-LLVM | `f112565` (stack slots) | 179 of 1,347 | 86.7% | 683 | 1,136 |
| x86-64 O-LLVM | `fdf122b` (register bytes, flags) | **170** of 1,347 | **87.4%** | **674** | 1,145 |

Branches of the program itself (clean) that the tool patched: 15 in the
ARM64 O-LLVM build, 10 in the Pluto build and 5 in the x86-64 O-LLVM
build, the same in every version of the first table. With the ground
truth of `6276158`, the Pluto build has 5 (`8570ef9`) and 6 (`f112565`,
`fdf122b`).
Each is sound like every patch (a proven constant or two equivalent
sides). One of the 6 is the obfuscator's all the same, checked by hand:
0x650f4 in `parse_hex4`, whose predicate reads a global through a page
address (`adrp`) computed many blocks earlier. The ground truth carries
only the addresses of the obfuscator's globals across blocks, not page
addresses, so it loses the global (TODO: carry constants across blocks).
On the plain builds the tool patches the same 14 (ARM64) and 10 (x86-64)
branches in every version of the first table, all checked by hand. With
`6d9b972` it patches 12 on x86-64: the 2 more, `0x49c4` in
`buffer_skip_whitespace` and `0x7e64` in `parse_object`, are the inlined
`if (buffer->offset == buffer->length)` that follows the loop, reached
when the loop left on a byte that is not whitespace. The loop goes on
only while the offset is below the length, so the test never holds
there (checked by hand on the disassembly). At `6d9b972` the tool also
patches 15 clean branches of the x86-64 O-LLVM build (5 with `8570ef9`,
not attributed to one change), 6 of the Pluto build and 15 of the ARM64
O-LLVM build. The x86-64 ones are checked by hand too: 14 are inlined
copies of the same test, in `parse_array`, `parse_object` and
`cJSON_ParseWithLengthOpts`, and the other, `0xa381` in `get_object_item`,
is a repeat of `cmp esi, edi`, reached only by jumps that are taken when
the same compare found the two different (`je` never holds there).

`fdf122b` follows register bytes and the x86-64 flags in the fold's
liveness, and reads only al, not the rest of rax, at x86-64 calls (see
CHANGELOG). On x86-64 it removes 9 more of the obfuscator's branches: 3
where `setb` writes one byte of a register after the sides meet (rcx in
`cJSON_GetArrayItem`, twice, and r8 in `cJSON_InsertItemInArray`), 4
where `inc` or `dec` keeps CF after the sides meet (`minify_string`,
`parse_array`, `parse_object`, `print_object`), and 2 where a call to
`cJSON_Delete` could read only the upper bytes of rax (`parse_array`,
`parse_object`). 7 branches that the path prover proved before are now
folded first, hence 10 by paths instead of 17. The ARM64 builds get
exactly the same patches as with `f112565`, compared branch by branch:
ARM64 has no partial register writes and writes its flags whole (they
were run at `77e2f15`, which differs from `fdf122b` only in x86-64's
register sets).

Times for `fdf122b` on a 2.1 GHz Xeon (another machine): 904 s for the
ARM64 O-LLVM build, alone, and 1,576 s for x86-64 while two other runs
shared the four cores. The new liveness costs nothing measurable: under
cProfile on the ARM64 O-LLVM build, `fdf122b` and `f112565` take 1,630 s
and 1,623 s, and the fold's liveness about 4 s of either.

Times for `f112565` on a 2.3 GHz Xeon while other runs shared its four
cores: 662 s for the ARM64 O-LLVM build, 1,067 s for x86-64 and 507 s
for Pluto. For `8570ef9`, on one core of the same machine: 685 s and
1,177 s; 682 s for Pluto with other runs. (Earlier versions: 654 s and
515 s on one core of a 2.1 GHz Xeon.)

### Since `fdf122b`

Three changes came after: every indirect jump is checked and constant
selects are patched (`2c5893a`), and a merged stack pointer and a merged
pointer in a slot get a bound (`2824b96`, `6d9b972`); see "Indirect jumps,
selects and stack bounds" below. Measured at `6d9b972`. `3df7ca4` only
adds the report of the kept selects; its patches were compared instruction
by instruction with those of `6d9b972` on the four CTF binaries and on the
`bcf-sub` build below, and are the same.

| Build | Version | Tainted left | Removed | Branches after | Patched branches | Patched selects |
|---|---|---:|---:|---:|---:|---:|
| ARM64 O-LLVM | `6d9b972` | **1** of 1,275 | **99.9%** | **557** | 1,289 | 23 |
| ARM64 Pluto | `6d9b972` | **18** of 2,352 | **99.2%** | **487** | 2,342 | 735 |
| x86-64 O-LLVM | `fdf122b` | 170 of 1,347 | 87.4% | 674 | 1,145 | 0 |
| x86-64 O-LLVM | `a2f2091` | 160 of 1,347 | 88.1% | 658 | 1,165 | 0 |
| x86-64 O-LLVM | `6d9b972` | **155** of 1,347 | **88.5%** | **653** | 1,170 | 0 |

Self-loops (`b .`, `jmp .`) reachable from the symbols: 210 before and 0
after on ARM64 O-LLVM, 208 before and 5 after on x86-64 (11 with
`fdf122b`); instructions after: 7,916 and 8,110. The tool took 421 s
(ARM64 O-LLVM), 516 s (Pluto) and 1,186 s (x86-64), with up to four runs
sharing four cores.

On x86-64, the 10 fewer branches left between `fdf122b` and `a2f2091` are
not attributed to one of the changes in between (they were not run
apart). The 5 fewer since are in `parse_string`, after the bound on a
pointer in a slot, and the ground truth labels all 5 as the obfuscator's.
The selects
patched on ARM64 are described in "Selects" below; the 5 selects of the
x86-64 build are not the obfuscator's and all stay.

What keeps the branches that are left (ARM64: `fdf122b`, ground truth
of `6276158`; x86-64: recounted at `b441b6e`):

- ARM64 O-LLVM, 1: the computation writes x1, which reaches a return,
  where it may be part of the return value.
- ARM64 Pluto, 18. In 9, the other side does more than write registers
  (a store, a call, a load that may fault, or more than 16 instructions),
  or a register it writes is read later. In the other 9, the predicate's
  value went through a stack slot that the prover drops before the load:
  at a call (8, in `cJSON_Compare`, whose loops call `get_object_item`
  and `cJSON_Compare`: a diagnostic run that keeps slots across calls,
  unsound in general, proves all 8), or at a store into a local array at
  an index it does not know (1, in `parse_number`: the copy into
  `number_c_string`; that run does not prove it).
- x86-64 O-LLVM, 155 (recounted at `b441b6e`, whose analysis is that of
  `6d9b972` apart from moving the rounds into `_analyse`; the ground truth
  labels all 155 as the obfuscator's). The compiler puts the junk
  computation mostly in ecx, edx, esi and eax, registers that the System V
  ABI passes to callees (rcx, rdx, rsi, al) or returns (rax, rdx); on
  ARM64 it uses w8-w15, and only x8 of those is passed. Counted with a
  diagnostic script (not in the repository) that asks the fold why each
  direction of each branch failed. The fold needs one direction whose
  side is only register writes that nothing reads before the sides meet;
  all 155 fail in both directions. The tool's own reasons for keeping
  them: 111 "both sides feasible (paths up to 3 blocks back)" and 44
  "function entry; both sides feasible from an unknown state".
  - 119: in one direction the side is only register writes, but one it
    writes is read afterwards, and the other direction does more than
    write registers (49 a store or a call, 43 another conditional branch
    before the sides meet, 21 an instruction such as `pop` or `ret`, 6 a
    store by `mov`). The registers that are read:
    - 54 by the next call, which goes through a function pointer or
      reaches one (15 directly; 39 call `cJSON_New_Item`, which calls
      cJSON's allocator hook), and may read rcx and al;
    - 23 by another call that may read them (mostly argument registers at
      PLT calls to cJSON's own exported functions, where an interposing
      definition is assumed to match the library's only in reading al);
    - 36 by a return of an exported function, whose return type the
      binary does not show (rax or rdx);
    - 6 by an instruction after the sides meet (`test` or `add`). Not
      checked by hand: the path that reads it may not run;
  - 36: neither direction is only register writes (a store, a load that
    may fault, another conditional branch before the sides meet in 31,
    `pop`, or more than 16 instructions).
  Against `fdf122b` (170): the groups of 54, 23 and 6 have the same
  counts, the return group has 1 fewer (37) and the last has 14 fewer
  (50). The changes in between were not run apart, so the 15 are not
  attributed to one of them. This file said before that the ones
  examined in the last group had the predicate spilled to the stack;
  following stack slots removed only 4 (in `cJSON_ParseWithLengthOpts`)
  of the 51 then. TODO: find what keeps the 36 of the last group, and look
  at the 74 branches (43 and 31 above) where a direction runs another
  conditional branch before the sides meet (not read by hand: whether
  that branch is a second test of the same junk, which the fold does not
  follow, or the program's own).

Next:

- Keep stack slots across a call that takes no stack arguments: a call
  through the PLT to a standard C function with at most 8 (ARM64) or 6
  (x86-64) integer arguments, by its prototype (libc.py), or a call to
  one of the library's functions whose code reads and writes nothing
  above its own frame (through the PLT, if an interposing definition
  takes the same arguments, as assumed for x8 and al). 8 of the Pluto
  branches left need this.
- In the ground truth, carry constants across blocks (see 0x650f4
  above).

## What the misses were, and the fix

With the first version (commit `1bf4035`), 222 of the 1,275 tainted
branches of the O-LLVM build stayed reachable. 172 of them were the
`y < 10` half of `y < 10 || x * (x - 1) % 2 == 0`. The provers had proven
the other half constant, but this half is not constant: it only stops
mattering once the other half is patched. Its two sides then reach the
same instruction, one directly and one after `mvn`/`mul` (sometimes also
a load of `x`) whose results nothing reads. The same-destination fold
needed the sides to reach the join through nops and `b` only.

The *dead-computation* fold (src/deopt/native/liveness.py) also accepts a
side that runs instructions that only write registers, if those registers
are dead at the join. Liveness comes from VEX: capstone 5.0.7's
`regs_access()` reports `cmp w8, #10` as writing w8 and reading nothing,
which would make live registers look dead. Calls and returns follow
AAPCS64, and calls to the library's own functions are followed to see
what they read. A load may be skipped only if it cannot fault: from a
constant address inside the library, or from the object a GOT slot points
to. A shared library or a PIE is analysed at address 0 and runs
elsewhere: there an address counts only if the code made it from its own
(`adrp`, `adr`, `lea rip`, a literal or rip-relative load), not from an
immediate (`mov r64, imm`, a `[disp32]` operand), and the values a
skipped side starts with come from a pass over the function that follows
only those (`Liveness.entries`), not from the propagation prover, whose
constants do not say how they were made. Before, an immediate such as 16
passed for an address in the file (`keep_load_absolute` in both files,
and `keep_load_absolute_side` and `keep_load_absolute_disp` in
`fold_x86_64.S`). `tests/fixtures/native/cases/fold.S` (and `fold_x86_64.S` since the
x86-64 port) has a `keep_*` case for each of these rules; each one fails
if its rule is removed from the code, which [mutate.py](mutate.py)
checks by removing the rules one at a time.

## Indirect jumps, selects and stack bounds (`61b9875` to `6d9b972`)

### Indirect jumps

On libyaml, built without any obfuscation (see "Other libraries"), the tool
patched two branches that are not constant: `0x26a20` and `0x26d84`, in
`yaml_parser_fetch_flow_scalar`. In a double-quoted string they go the
other way on the path of a `\x` escape (found by reading the
disassembly). The function picks the escape through a `switch` that the
compiler made a table of 16-bit offsets (`adr`, `ldrh`, `add … lsl #2`,
`br`). angr does not resolve that kind of jump, and it started a function
of its own at the table's base, with the cases in it. The tool treated
"a function with an unresolved jump" as code that may be entered anywhere
and proved nothing in it, but those blocks were, for angr, in another
function, and one case enters a block with a value that the provers never
saw.

`61b9875` gave up everything between the entry before an unresolved jump
and the next entry (function symbols and targets of direct calls). That
left the tool relying on angr for the jumps it does resolve, and angr
reads a table in writable memory as the file has it, looks only a few
blocks back for the bound of an index, and makes functions of cases. So
`2c5893a` stopped trusting angr's targets: they are a hint, and every
indirect jump outside the PLT is checked (`jumps.py`, `PathProver.targets`).
The path prover lists where a jump goes, running the paths that end at it
with loads that return what the file fixes (`StaticMemory`):

- a constant;
- an entry of a table in memory the program cannot write, when the guards
  along every path bound the index;
- the pointer that the dynamic linker stores in a GOT slot: the address of a
  symbol, which is a function's start.

The jumps are checked again on the graph that has all the edges found so
far, until nothing is added. On that final graph, take an execution and
the first time it leaves the graph: only an indirect jump can do that
(calls enter functions, which are roots, and returns follow calls). Until
then it followed the graph, so it is one of those that the provers covered
when they listed the targets of that jump on that graph; the target is
listed and its edge is in the graph. A target that is not the start of a
block (a case that the case before it falls into) makes the CFG be built
again with the targets given to angr, at most 4 times; then the jump is
given up. Code that a given-up jump may reach is found by address, between
the entries that are surely functions (function symbols, `.eh_frame`,
targets of direct calls), and no branch or select there is proven.
Liveness (the fold) had the same hole, a jump to any function angr found
counted as a tail call; now only a surely-function entry or a PLT stub does.

Cases: `cases/jumps.S` and `cases/jumps_x86_64.S` (a table in writable
memory, a jump into the middle of a block, a table of functions, chains of
tables that need the checks and the builds repeated, branches that must be
proven next to a jump). angr no longer enumerates up to 256 values of each
symbolic jump target (`NO_SYMBOLIC_JUMP_RESOLUTION`); the prover asks for
a range first, and `libjumps.so` takes 8 s instead of 125 s.

### Selects

A flattened function's bogus control flow ends in a select of the next
state (`csel` and its family on ARM64, `cmovcc` between registers on
x86-64) where a non-flattened one has a branch. A select whose condition
is proven constant, by propagation or on every path, is patched into the
move it always is: the proof asks whether the destination can take each
operand, with the operands replaced by two distinct values; the test
checks every such patch against the select with VEX. A select from memory
or of 16 bits is left alone. The report lists the selects that were not
patched, with the reason (`kept_selects`), as it lists the branches.

The ground truth labels selects (`c0a1a86`): a select has the taint of the
flags where it stands. By that label, all 23 selects patched on the ARM64
O-LLVM build of cJSON are the obfuscator's, and 731 of the 735 patched on
the Pluto build; the other 4 are labelled clean, but they depend on the
global through a page address, which the ground truth loses (as for
`parse_hex4` above), so they are the obfuscator's too. The tainted selects
that stay are `cset`s of `y < 10`, which is not constant: 6 of 29 on the
ARM64 O-LLVM build, 85 of 816 on Pluto, and 103 of 360 on the
substitution variant below (all `cset`; 27 more are in code that is
unreachable once the proven branches are patched). It is the other half of
the predicate that is constant, and the consumers of those `cset`s are
patched. The x86-64 build has 5 selects, none the obfuscator's.

### Stack bounds

Where the ways into a block have different stack pointers, the propagation
prover merges them into a symbol at no known offset, and every stack slot
was dropped from there on. An obfuscator's bogus control flow on a
function's first block moves the allocas out of it, and flattening then
puts them in the dispatcher's loop, so this is the common case in code
built without optimization (hardCpp, Reverse-ezre: see "CTF challenges").
A merged stack pointer now has a bound, the highest offset from the
frame's start of the values merged so far; the slots at or above the
bound stay, and a store at such a symbol plus a constant drops only the
slots up to its last byte. A bound only rises; the blocks that read it run
again when it does, and after 8 rises it is given up (a loop that frees
more than it allocates). `6d9b972` does the same for a pointer kept in a
slot: the merged value gets a bound covering only the ways that are frame
addresses (an argument or a number is left out, as frame addresses come
only from the stack pointer's symbol), every place that makes such a
symbol covers the values it takes, and a load through an address with a
bound reads only the slots that start below the bound plus its size. The
report states the one thing this needs: a frame does not wrap around the
address space.

Cases (both architectures, `cases/stack.S`, `cases/stack_x86_64.S`):
`opaque_stack_alloca_loop` and five `keep_stack_sp_*` cases for the stack
pointer (`two_ways`, `offset`, `store`, `late_way`, `rises`),
`opaque_stack_ptr_slot_loop`, `_load` and `_plain_way`, and
`keep_stack_ptr_slot_high`, `_load` and `_rises` for slot pointers.
`mutate.py` removes each rule (12 mutations: `stack-bound-*`,
`stack-slotphi-*` and `stack-load-*`) and each is caught on both
instruction sets: nine by a `keep_*` branch or select that gets patched
without the rule, and three by a lost `opaque_*` patch, as they are rules
of precision (without the bound of a merged slot, `stack-slotphi-no-bound`
loses `opaque_stack_ptr_slot_loop` and `_plain_way`; without its plain
way, `stack-slotphi-plain-way` loses `_plain_way`; without the bound of a
load, `stack-load-no-bound` loses `opaque_stack_ptr_slot_load`).

## CTF challenges

The cJSON builds are mine: I chose the compiler, the plugin and its
options. To see what the tool does on code that someone else built, it
ran on four binaries from public CTF repositories. Nothing was executed,
for these or for anything else here; the tool only reads the files. All
four are x86-64 and carry the compiler's identification string in
`.comment` (the first three `Obfuscator-LLVM clang version 4.0.1`).

| Binary | Source | SHA-256 | Obfuscation |
|---|---|---|---|
| `chall` of Reverse-ezre | [CTF-Archives/2023-qwbs7](https://github.com/CTF-Archives/2023-qwbs7) at `7d202ec`, release asset `Reverse-ezre.zip` (`6e2aab5d…693b05`) | `9cc3fa3e…253cf8` | flattening and bogus control flow, by the shape of the code; stripped |
| `ezre` of Vanguard-ezre | the same repository, asset `Vanguard-ezre.zip` | `67f28afd…6c972` | flattening only |
| `hardCpp` | [team-su/SUCTF-2019](https://github.com/team-su/SUCTF-2019) at `0fdb5ea`, `Rev/hardCpp/题目文件/hardCpp` | `beda580d…7141f6` | the repository's build note: `-mllvm -fla -mllvm -split_num=3 -mllvm -sub_loop=3 -mllvm -bcf` |
| `polyre` | [berTrAM888/RoarCTF-Writeup-some-Source-Code](https://github.com/berTrAM888/RoarCTF-Writeup-some-Source-Code) at `748090b`, `Reverse/polyre/附件/polyre`; `.comment`: `Obfuscator-LLVM clang version 7.0.1 (https://github.com/heroims/obfuscator.git 66f7aab…)` | `90b54c2c…c75df6` | flattening and bogus control flow (the author's notes) |

Results of `6d9b972` (`deoptfuscator deobfuscate-so`, no options):

| Binary | Conditional branches | Conditional selects | Patched | Seconds |
|---|---:|---:|---|---:|
| Reverse-ezre `chall` | 212 | 90 | 2 branches, 58 selects | 118 |
| Vanguard-ezre `ezre` | 110 | 34 | 4 branches | 54 |
| `hardCpp` | 49 | 21 | 5 branches, 17 selects | 20 |
| `polyre` | 106 | 36 | 5 branches, 30 selects | 60 |

(Seconds with four runs sharing four cores. `3df7ca4`, which adds
`kept_selects` to the report, patches the same instructions on `hardCpp`,
`polyre`, `chall` and `ezre`; it was run on those four and on the
hard-bcf-sub build below.)

There is no ground truth for these: the globals the obfuscator reads are
not named in a stripped file. What the table can be checked against is
the shape of the predicate. O-LLVM's bogus control flow computes
`y < 10 || x * (x - 1) % 2 == 0` and branches on it; in a file that is
flattened too, the compiler leaves it ending in a `cmov` that picks the
next state of the flattening, not in a branch. A script that is not in
the repository (`predsel2.py`) takes every select that the report lists
(patched, or kept with its reason) and asks whether an `or` and a `test
r, 1` come in the 8 instructions before it. By that shape:

| Binary | Predicate selects in the graph | Patched | Left | Not in the graph |
|---|---:|---:|---|---|
| Reverse-ezre | 59 | 58 | `0x1d74` (below) | `0x45b3` |
| `hardCpp` | 17 | 17 | none | `0x400fe3` |
| `polyre` | 30 | 30 | none | none |
| Vanguard-ezre | 0 | 0 | | |

"Not in the graph": the instruction has the predicate's shape, but no edge
of angr's graph leads to its block, so the tool never saw it (and, as it
patches only what it proved in the graph, it leaves it alone). The other
selects pick the next state of the flattening, and the tool keeps them,
as nothing says which way they go: 31 more in Reverse-ezre, 34 in
Vanguard-ezre, 4 in `hardCpp` and 6 in `polyre`. The challenge author's
own rule for `polyre` (after each read of the obfuscator's global, the
next `jnz` is the predicate's branch, applied to selects too) finds the
same 30; for `hardCpp` it finds 18, of which 3 are `je` that compare the
dispatcher's state with a constant, which the rule mistakes for
predicates (`0x401374`, `0x401546`, `0x401726`). The 11 branches
patched are all in code that the toolchain adds
(`deregister_tm_clones`, `register_tm_clones`, `__libc_csu_init`,
`init`): the predicates of these files are selects, not branches, and the
flattened functions are not simpler for it (that needs deflattening),
but the bogus half of every predicate is now a plain move.

Deflattening was the next step for these files. It turned out not to
need an assumption about the state variable (that it takes only the
values the blocks assign): the propagation prover already carries the
state a block sets to the block's jump into the dispatcher, so the tool
now runs the dispatcher from there and threads the jump where every
branch on the way is decided (`deflat.py`; README, "Flattened code").
At `a7e38c7` it threaded no jump of these four files: their dispatchers
store the state, and its difference with the case's constant, into the
frame before each compare (`mov dword ptr [rbp - 0x28], eax` and
`mov dword ptr [rbp - 0x2c], ecx` before a `je`), and a walk stopped at
a store. The version that skips such stores where their bytes are dead
at the target (`df60836`, CHANGELOG) threads 10 in Vanguard-ezre (7
jumps and 3 selects, in the functions at `0x401980` and `0x401d10`; the
first calls nothing and keeps its locals below the stack pointer, in the
red zone), 2 in Reverse-ezre (`0x14d5`,
`0x34a8`), 1 in `hardCpp` (`0x401460`, in a lambda of `main`) and none
in `polyre`. One of them was read by hand (`0x401e04` in Vanguard-ezre,
to `0x401e09`). Of each file's direct jumps that the threading looks at,
by a script that is not in the repository (`why.py`):

| Binary | Jumps | Threaded | Frame escaped at the jump | No place found | Other |
|---|---:|---:|---:|---:|---|
| Reverse-ezre `chall` | 385 | 2 | 339 | 44 | |
| Vanguard-ezre `ezre` | 216 | 7 | 170 | 36 | 3 (a call or return on the way) |
| `hardCpp` | 79 | 1 | 53 | 25 | |
| `polyre` | 201 | 0 | 199 | 2 | |
| WaniCTF `home` (below) | 48 | 0 | 46 | 2 | |

"Frame escaped": an address in the frame was passed to a call or stored
outside the frame on some way to the jump, so any code may write the
frame, and nothing in it is known. At `-O0` a local buffer is enough:
`polyre`'s `main` passes one to `memset` and to `scanf` (198 jumps),
WaniCTF's `constructFlag` an array to `memcpy` before its dispatcher (42)
and its `main` a buffer to `getcwd` (4). The dispatcher's loop then
carries the escape to every case. "No place found": the walk reached no
block where what it changed is dead, after a branch it decided (not
looked at one by one). A callee that writes only the objects its
arguments point to (C11 bounds what `memcpy` and `memset` write;
`scanf`'s `%s` writes as many bytes as the input has) would keep the
rest of the frame known. That is an assumption, made only when asked
(`--assume-libc-pointers`; `LIBC` in `bcf.py`, `Frames.after_call` in
`stack.py`, cases in `cases/assume.S` and `assume_x86_64.S`): a standard
C function of `libc.py` called through the PLT, but `strtok`, `qsort`,
`bsearch`, `atexit` and the `strto*` functions, reads and writes the
caller's frame only through the pointers passed to it and keeps none.
With it, by the same script:

| Binary | Jumps | Threaded | Frame escaped at the jump | No place found | Other |
|---|---:|---:|---:|---:|---|
| Reverse-ezre `chall` | 385 | 2 | 339 | 44 | |
| Vanguard-ezre `ezre` | 216 | 13 | 105 | 95 | 3 (a call or return on the way) |
| `hardCpp` | 79 | 1 | 53 | 25 | |
| `polyre` | 201 | 0 | 199 | 2 | |
| WaniCTF `home` | 48 | 8 | 4 | 36 | |

In all, `ezre` gets 16 threaded (13 jumps and 3 selects, 6 more than
without the assumption, all in the function at `0x401250`) and `home`
8, all in `constructFlag`, whose frame no longer escapes at `memcpy`.
On these five files, L3HCTF `obfuscate` and CPCTF `Fortune_Teller`
(below), the branches and selects patched are the same with and without
it, and so are the jumps threaded without it. Where the frame no longer
escapes, most jumps still have no place found: the search of where the
dispatcher's stores are dead stops at a load of one of their bytes
(1,890 times in `ezre`, 123 in `home`; not looked at one by one). The other frames still escape where the assumption says
nothing: `chall` passes addresses in its frame to `ptrace` and `wait`
(POSIX functions, not in `libc.py`), `hardCpp` to its own C++ functions,
`home`'s `main` to `getcwd`, and `ezre` to its own functions and to
`strncpy` and `sscanf` (which copy memory while a slot holds an address
in the frame, and so let it escape). `polyre`'s `main` escapes at a store
through a pointer to a local array at a computed index (`&buf[i]`, kept
in a slot), which may overwrite the slot that holds that pointer.
Keeping such a slot as an address that may be in the frame, instead of
letting the frame escape, was tried and changed nothing on `polyre`,
`ezre`, `home`, `chall` and `hardCpp`: `polyre`'s frame then escapes at a
store of a value loaded from a local array at a computed index, which
may be the pointer (TODO: bounds of array indexes). On the cJSON
fixtures (bogus control flow) the assumption changes nothing: on ARM64,
1,266 branches and 23 selects patched and 12 jumps threaded with it and
without it; on x86-64, 1,158 branches and 9 jumps.

Two changes to the tool came from these binaries, each with its soundness
cases (`cases/stack.S`, `cases/stack_x86_64.S`) and mutations:

- `hardCpp` and Reverse-ezre are built without optimization. The
  bogus control flow moves their `alloca`s from the first block into the
  dispatcher's loop, so the stack pointer and the pointers kept in
  slots are, in the blocks that read them, one of several values. Before
  `2824b96` every slot was dropped there, and 3 of `hardCpp`'s 17
  predicate selects stayed; before `6d9b972`, 2 of Reverse-ezre's. A
  merged stack pointer, and a merged pointer in a slot, now have a bound:
  the highest offset of the ways merged so far (see "Stack bounds"
  above). The report states what that needs: a frame does not wrap
  around the address space.
- The predicate select that is left in Reverse-ezre, at `0x1d74`, is a
  real limit. The function allocates an array with `alloca`, passes its
  address to `memset` and to a callee, and reads the predicate's inputs
  from the array afterwards. A frame address passed to a call is an
  escape (the callee may write anywhere in the array), so the slots are
  dropped, as they must be without knowing what the callee does. An
  assumption that would unblock it (a callee writes only the objects its
  arguments point to) is not made.

How the binaries were found. The release assets of the events in
[CTF-Archives](https://github.com/CTF-Archives) for 2023 to 2026 were
searched, file by file and through nested archives (3 deep), for the
identification strings of O-LLVM-family compilers (`Obfuscator-LLVM`,
`ollvm`, `Hikari`, `goron`, `Armariris`, `Pluto`,
`clang version 4.0.1`). 12 of the events had assets that could be
downloaded; for the others no asset could be found or reached. Besides
the two Qiangwang 2023 binaries, the hits were HikariCP (a Java
connection pool) in the jars of Spring applications; `goron` in a
Windows executable and in one x86-64 pwn binary (`bad_puppet`, not
looked at further); and `oLLVM` in the `libark_jsruntime.so` of two
HarmonyOS challenges, which is the ArkTS runtime, not the challenge's
code. The two 2019 binaries are from public repositories of
challenges whose notes say that they use O-LLVM.

DEF CON: the scan above found no challenge; CTF-Archives keeps the files
of Chinese-language events. The second scan below covers the DEF CON
challenges that sajjadium/ctf-archives files under a category (2020 and
later), and two whose names suggest obfuscation; none is built with an
O-LLVM-family compiler. TODO: DEF CON 2018 and 2019 Quals, whose files
that archive does not put under a category, and the files on DEF CON's
own hosts.

### A second scan: sajjadium/ctf-archives

[sajjadium/ctf-archives](https://github.com/sajjadium/ctf-archives) at
`6267f61` keeps the files of 503 events. Its tree was filtered to the
files under a category named `rev`, `reverse`, `reversing`, `re`, `misc`,
`mobile` or `android` (865 event years) that have no extension or that of
an executable, a library or an archive: 7,402 files, 14.8 GB. The 6,761 of
them up to 5 MB (2.1 GB) were downloaded at that commit and unpacked (zip,
apk, jar, tar, xz; 3 deep). In every x86-64 and AArch64 ELF file, a script
that is not in the repository looked for the identification strings
above, and for the shape of O-LLVM's predicate: windows of 20
instructions that hold a compare with 9 or 10, a multiply, and an `and`
or `test` with 1. Seven challenges whose names suggest obfuscation were
fetched whole, whatever their size.

The hits, and what they are (paths under `ctfs/` at that commit):

| Challenge | File | SHA-256 | What it is |
|---|---|---|---|
| WaniCTF 2024 `home` | `WaniCTF/2024/rev/home/rev-home.zip`: `rev-home/chal_home` | `ef6a6235…8db617c9` | x86-64; `Obfuscator-LLVM clang version 4.0.1`; flattening and bogus control flow (the file names the globals `x` and `y`) |
| L3HCTF 2025 `obfuscate` | `L3HCTF/2025/rev/obfuscate/_media_file_task_5e8f84b5-b557-4954-9a28-8cf07739d9d9.zip`: `main` | `a336f0f2…1275a3ce` | x86-64, stripped; clang with no identification string; 31 windows of the shape; bogus control flow, and calls that hide code (below) |
| THEMCTF 2026 `Petty` | `THEMCTF/2026/rev/Petty/petty_pty` | `cdca4c7c…be4c7423` | x86-64, stripped, no `.comment`; 302 windows of the shape |
| CPCTF 2025 `Fortune_Teller` | `CPCTF/2025/rev/Fortune_Teller/rev-fortune_teller.zip`: `files/chall` | `f70831f1…e4ca5d9d` | x86-64; `Obfuscator-LLVM clang version 4.0.1`; flattening, no predicate |
| AAA 2023 `bad_flash` | `AzureAssassinAlliance/2023/rev/bad_flash/flashSrv.elf` | `61776cc1…17922743` | AArch64; clang 12.0.1 with header paths under `Pluto-Obfuscator-main`; flattening, no window of the shape |
| RCTF 2022 `CheckYourKey` | `RCTF/2022/rev/CheckYourKey/CheckYourKey.apk`: `lib/arm64-v8a/libCheckYourKey.so` | `28899e0a…03481560` | AArch64; `Obfuscator-LLVM clang version 8.0.0`; encrypted strings (`datadiv_decode…`), no window of the shape |

The other hits: `ollvm` in the path of the compiler that built a Mono
runtime library of a Unity game (pingCTF 2023 `ping_arcade`), which is
not the challenge's code; and 31 files with 1 to 10 windows of the shape
and no identification string, in code from rustc, GCC and TinyGo among
others, not looked at further. The challenges fetched by name are not
built by an O-LLVM-family compiler: DEF CON 2024 Quals `hikarrro`
(`thinkingharder`, `2750bd7f…9e199fc0`: GCC 11.4 and clang 9.0.1 in
`.comment`, 1,292 instructions and 1.5 MB of `.data`, no window of the
shape), DEF CON 2026 Quals `mapllvm` (a pwn challenge about LLVM: an
object built by GCC), corCTF 2021 `generic-obfuscator` (GCC), HICyberCon
2026 `Obfuscated_Flow` (GCC 16.2); PwnMe 2025 `Flattened_Vyper` and ASIS
2024 `Shellerev` have no ELF file. Hack.lu 2021 `ollvm`
(`Hack.lu/2021/rev/ollvm/ollvm`, `7225d6d2…65929843`, 125,389
instructions) has neither the strings nor a window of the shape.

Results with the check of returns described below (`bd79104`):

| Binary | Conditional branches | Conditional selects | Patched | Seconds |
|---|---:|---:|---|---:|
| WaniCTF `home` | 34 | 9 | 3 branches, 6 selects | 14 |
| L3HCTF `obfuscate` | 71 | 0 | 32 branches | 60 |
| CPCTF `Fortune_Teller` | 40 | 2 | 12 branches | 14 |
| THEMCTF `Petty` | | | not finished (below) | |
| AAA `bad_flash` | | | not finished (below) | |
| RCTF `CheckYourKey` | 3,483 | 440 | 41 branches | 2,062 |

- WaniCTF `home`: the 6 predicates (one per read of `x` and of `y`) end
  in a `cmovne` that picks the next state, and all 6 are patched. The 3
  selects kept are the loop conditions (`i < 44`, `j < 44`), one of
  them read from a byte the block before stored. The 3 branches patched
  are in `deregister_tm_clones`, `register_tm_clones` and
  `__libc_csu_init`.
- L3HCTF `obfuscate`: 31 predicates by the compare of a global with 10
  (`y < 10 || x * (x + 1) % 2 == 0`, the `x + 1` sometimes written
  `x - c + 1 + c`). 30 of them end in a branch that is patched (26 in the
  function at `0x1250`, 4 in the one at `0x1e80`); the other 2 branches
  patched are in the toolchain's code. The 31st is in code that the
  challenge hides from a disassembler: 64 small functions add a constant
  to their return address (`add qword ptr [rsp], 0x1e` and the like,
  among junk instructions), so the bytes after a call to one are never
  run, and the code runs from an address inside what a disassembler
  decodes there. The tool assumed that a call returns to the instruction
  after it, and patched a branch decoded from such bytes (`0x3d00`); it
  was harmless there, as nothing runs it, but outside the assumptions. It
  now checks the return address (see the CHANGELOG): the 64 functions
  are listed in the report (`moved_returns`), the 15 branches in the code
  of their callers are kept for that reason, and nothing is patched in
  the bytes after such a call.
- CPCTF `Fortune_Teller` is flattened only, at `-O2`: the 7 branches
  patched in `main` compare the state, just set to a constant, with the
  first bound of the dispatcher's search (`mov eax, 0xb377023f; cmp eax,
  0xd1756cc3; jg`). They are constant, and patching them skips one
  comparison of the dispatcher. The other 5 are in the toolchain's code.
  The threading that came after (`13146c5`) sends 8 of the 11 jumps into
  the dispatcher straight to their case (CHANGELOG).
- THEMCTF `Petty` and AAA `bad_flash`: no result yet. In the run at
  `a7e38c7`, angr was still building the graph of each file after more
  than 45 minutes of processor time when this was written; a run at
  `bd79104` had been stopped at the same step (TODO: let it finish, and
  find where the time goes).
- RCTF `CheckYourKey`: its obfuscation is the encryption of strings,
  which the tool does not undo; the 41 branches patched have not been
  read (TODO).

The four binaries of the first scan get as many patches of each kind
with this change as in the table of the first scan.

## Other libraries

cJSON is one library. To see what the tool does on others, three
libraries were built for ARM64 with the same compiler and flags (clang 18,
`-O2`, `-g0`), at pinned tags, by [build_more.sh](build_more.sh): zlib
v1.3.1, lz4 v1.10.0 and libyaml 0.2.5. Each was built without
obfuscation; zlib and libyaml also with the O-LLVM plugin's bogus control
flow on every block (`bcf_prob` 100, once) and with Pluto's. lz4 with
bogus control flow gives a 7.5 MB object for `lz4.c` alone, so lz4 is
measured without it only. Nothing was run; the libraries were compiled
and read.

Measured at `6d9b972`. "Obfuscator's" is the ground truth's count and
"left" how many of those are still reachable after the tool. Branches are
those reachable from the function symbols (`tests/elfmetrics.py`):

| Build | Branches | Obfuscator's | Left | Removed | Branches after | Self-loops | Patched (branches + selects) | Seconds |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| zlib, plain | 1,565 | 0 | | | 1,559 | 0 | 8 + 1 | 1,591 |
| libyaml, plain | 2,504 | 0 | | | 2,494 | 0 | 12 + 0 | 1,306 |
| lz4, plain | 3,538 | 0 | | | 3,463 | 0 | 77 + 0 | 4,473 |
| zlib, O-LLVM | 3,683 | 2,335 | 22 | 99.1% | 1,320 | 486 → 0 | 2,522 + 106 | 3,998 |
| libyaml, O-LLVM | 8,255 | 5,616 | 55 | 99.0% | 2,575 | 780 → 4 | 5,892 + 160 | 3,047 |
| libyaml, Pluto | 15,260 | 12,565 | 124 | 99.0% | 3,103 | 0 → 0 | 12,537 + 4,424 | 5,389 |

Seconds are with up to four runs sharing four cores. The count of branches
after can be below the plain build's (zlib: 1,320 against 1,565): the
obfuscated builds are compiled on their own, so they are not the same code
as the plain build, and the number to read is "left". zlib built with
Pluto's bogus control flow has no row: the run was stopped after 6 hours,
still in its second round (the first had found 4,904 branches proven
constant, 1,948 with equivalent sides and 2,427 constant selects; with
another run sharing the four cores for part of the time). yaml-Pluto, the
largest build that finished, took 5,389 s. TODO: find where the second
round spends the time, then measure zlib-Pluto.

One change to the tool came out of these libraries, the check of every
indirect jump (see above), found on libyaml built without obfuscation;
nothing else was changed for them.

The plain builds show how often the tool patches a branch of the program
itself. zlib: of 8 branches, 6 are labelled clean and 2 are in
`tm_clones` (not in the ground truth); libyaml: of 12, 8 clean, 2 in
`tm_clones` and 2 in code angr could not lift; lz4: of 77, 67 clean, 8 in
code angr could not lift (`UnsupportedIROpError`, 21 blocks) and 2 in
`tm_clones`. Each is a proof, as every patch is, but they have not been
read as the cJSON ones were. TODO: read them (a listing of the 78 patches
of an earlier version on lz4, with the guards before each, was made and
not finished).

On libyaml, plain, the two branches that were patched wrongly before the
indirect jumps were checked, `0x26a20` and `0x26d84` in
`yaml_parser_fetch_flow_scalar`, are kept. The report lists 7 indirect
jumps for it: 5 with a list of targets (18 to 24 each) and 2 with an empty
list (the `tm_clones` ones). zlib has 3 (the 2, and one in `inflate` that
is given up) and lz4 6 (2 listed, 2 empty and 2 given up: in
`LZ4F_freeCDict` and `LZ4F_decompress`). libyaml with Pluto's has 5 (the 2
empty ones and 3 listed, with 18, 23 and 21 targets); its report keeps
3,156 branches: 3,140 because both sides are feasible, 14 because the
proven branches make them unreachable and 2 at function entries.

Of the program's own branches (the ground truth labels them clean), the
tool also patched some in the obfuscated builds: 10 in zlib with O-LLVM's
(5 as dead computations, 3 by the paths, 2 with both sides at the same
place), 13 in libyaml with O-LLVM's (all by the paths) and 8 in libyaml
with Pluto's (2 by the paths, 6 by propagation); and, where the ground
truth cannot label a branch (code angr cannot lift), 23 in zlib and 104 in
libyaml with O-LLVM's. Each is a proof, as every patch is, and none has
been read (TODO).

## Harder variants

The O-LLVM bogus control flow alone is the easy case: every predicate is
the same one. [build_more.sh](build_more.sh) also builds cJSON (ARM64,
`-O2`) with the bogus control flow and another pass. Measured at
`6d9b972`, with the same ground truth:

| Variant | Passes | Obfuscator's | Left | Removed | Branches after | Self-loops | Patched (branches + selects) | Seconds |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| `bcf-sub` | O-LLVM bogus control flow, instruction substitution | 1,521 | 22 | 98.6% | 582 | 283 → 3 | 1,509 + 257 | 637 |
| `bcf-x2` | O-LLVM bogus control flow applied twice | 1,273 | 1 | 99.9% | 520 | 301 → 0 | 1,285 + 1 | 381 |
| `pluto-bcf-mba` | Pluto's bogus control flow, mixed boolean-arithmetic | 2,339 | 27 | 98.8% | 504 | 0 → 0 | 2,323 + 735 | 521 |
| `pluto-bcf-sub-mba` | Pluto's, substitution and mixed boolean-arithmetic | 2,278 | 39 | 98.3% | 531 | 5 → 1 | 2,280 + 747 | 663 |
| `bcf-fla` | O-LLVM bogus control flow, flattening | see below | | | 6,532 | 0 → 0 | 2 + 2,330 | 4,355 |

In the two builds with Pluto, the ground truth cannot label some branches
(it follows the code angr can run): 14 in `pluto-bcf-mba` (all of them
still reachable) and 59 in `pluto-bcf-sub-mba` (6 patched), so "left" is
counted without them. The builds are not byte-reproducible: the plugins
choose their junk at random, so a rebuilt library gives numbers that
differ a little (TODO: seed them, and pin the hashes).

`bcf-x2` has about as many bogus branches as the build with one round (the
second round's predicates are not more: not examined why).

**Flattening.** The ground truth cannot score `bcf-fla`. Every branch
of the flattened code depends, through the state variable, on a select
that depends on the obfuscator's globals, so it labels all but one of the
6,532 branches as the obfuscator's, and the tool, which did not undo
flattening when this was measured, removes none of them (0 of 6,531). The number to read is the
selects. The predicates of the bogus control flow end in a select of the
next state, and the tool patched 2,330 of the 2,575 that the ground truth
labels as the obfuscator's (90.5%); the 1,002 it labels clean (the
program's own and the flattening's) all stay. Of the 245 that stay, 135
are `cset`s of `y < 10` (not constant) and 110 are `csel`s, not looked at
one by one (TODO). This is the same result as on the CTF binaries above:
what is removed is the bogus half of every predicate, and the dispatcher
stays. The threading of jumps past the dispatcher (`deflat.py`) came
after this measurement. With it (`13146c5`; the run was of a copy whose
`deflat.py` differs from that commit's in how its code is split into
functions, not in what it threads), on the same file: 3,508 jumps
threaded, and 643 of the 1,247 selects that are not constant made a
branch to where each of their sides goes; 2 branches and 2,330 selects
patched, as many as above; the conditional branches reachable from the
function symbols go from 6,532 to 4,175, and the instructions from 82,089
to 65,438, in 4,800 s. What is left of the dispatcher serves the jumps
that are not threaded.

**Substitution.** `bcf-sub` was the build that needed the path prover to
start from the propagation prover's values (a predicate whose two halves
`a & b` and `a ^ !b` are computed in different blocks). Of the 20 branches
that the tool patched and the ground truth labels clean, all were read: 13
are the inlined `if (offset == length)` after the whitespace loop (the
first of them in full, the other 12 by the two instructions before them),
2 are the same check in another form (read in full), `0x1f424` in
`parse_string` is a second `cmp x14, x13; b.hs` whose two ways in were
both taken on the same compare, `0x21150` in `utf16_literal_to_utf8` tests
a value that is below 2^20 plus `0x10000`, so it is below `0x110000`, and
3 are folds (the two sides lead to the same instruction). Of the 360
tainted selects in code that is still reachable, 257 were patched and 103
are `cset`s of `y < 10`, which are not constant (the other half of the
predicate is, and the consumers of the `cset`s are patched); 27 more are
in code that is unreachable after the patches.

The 22 tainted branches left in `bcf-sub` were looked at one by one (a
script that is not in the repository prints what the path prover and the
propagation prover see at each). At the ones examined, the propagation
prover has the block's registers as `phi_<block>_<reg>` symbols, that is,
as values that came from a merge. Two changes to the propagation prover
were tried on this build only, each in a copy of the source (not in the
repository):

- processing the blocks in reverse postorder instead of first in, first
  out: 4 more branches patched, all the obfuscator's (`0x1dbec`,
  `0x1dbf4`, `0x1f53c`, `0x21940`), none lost, 551 s against 648 s;
- keeping the latest value of each way into a block, and merging them
  again each time one changes (a phi stays a phi): 3 of those 4, and
  nothing else.

The first would leave 18 of 1,521. It is not in the tool: it changes the
order for every build, and the rest would have to be measured again
(TODO: run it on every build above, adopt it if no patch is lost, and
run the tests and the mutations with it).

## One small function

[flat.c](../../tests/fixtures/native/cases/flat.c) is one function, the
steps of the Collatz sequence: a `while (n != 1)` loop with an `if (n %
2 == 0)` in it. `scripts/make_native_fixtures.sh` builds it at `-O0`
with O-LLVM's flattening only, for both instruction sets
(`tests/fixtures/native/cases/libflat.O0.so` and
`cases/x86_64/libflat.O0.so`). The flattening puts each block of the
function behind a dispatcher that compares a state in the frame with 6
random constants (`mov dword ptr [rbp - 0xc], 0x305654b1` and the like);
the plugin draws them at each build, so the fixtures are kept as built.
After `deobfuscate-so` (each in under 6 s):

| | Blocks from the entry, before | After | Dispatcher's blocks no longer reached | Conditional branches reachable, after | Passes | Patched | Threaded |
|---|---:|---:|---:|---:|---:|---|---|
| ARM64 | 21 | 9 | 14 | 2 | 1 | none in the function | 4 jumps, 2 selects |
| x86-64 | 21 | 9 | 14 | 2 | 2 | 6 branches (pass 2) | 3 jumps and 2 selects (pass 1), 1 jump (pass 2) |

The two branches left are the source's: the selects of the next state
(`cmovne`/`cmove`, `csel`) on `n != 1` and on `n % 2 == 0` become
branches to the cases they pick, and every case's jump into the
dispatcher goes to the case its state selects. The ARM64 entry jumps into
the dispatcher with its state, and that jump is threaded in the first
pass. The x86-64 entry falls into the dispatcher; once the first pass
has threaded the jumps of the cases, the entry is the only way left into
it, so the second pass proves its 6 compares (5 not taken, 1 taken) and
threads the jump that follows. `tests/test_native.py`
(`test_flattened_function`) checks that two branches are left on each
instruction set. [cfgdraw.py](cfgdraw.py) draws the graph before and
after (grey: no longer reached; green: the jumps threaded):
[x86-64](pictures/flat_x86_64.svg), [ARM64](pictures/flat_arm64.svg).
What stays in the cases is the state's stores (`mov dword ptr [rbp -
0xc], 0x44702826`), which nothing reads any more; the tool does not
remove instructions.

Two changes came from this function. On x86-64, the case for an even
`n` divides by 2 with `idiv`, which traps when its divisor is 0, so a
store after it did not count as made on every way and the jump that
skips the dispatcher's store was not threaded; the solver now shows that
the divisor is 2 (`opaque_flat_o0_div`, and `keep_thread_slot_trap`,
where it is an argument). And the passes: without the second, the
x86-64 dispatcher stayed on the way from the entry
(`opaque_flat_entry`, on both instruction sets).

At `-O2` (`build_more.sh`, `libflat.O2.so`, x86-64) 1 jump is threaded:
the one after `steps++`, to the case that moves the next state from
`r9d`. The compiler hoists the two `cmove`s that pick the next state to
the loop's head (`0x15ff`, `0x160c`), before the dispatcher, whose
compares overwrite their flags, and the cases do `mov esi, r8d` (or
`r9d`) and jump into the dispatcher; the threading can turn a select
into a branch only where its flags are still there (TODO: test the
select's operands again, where the registers it reads are unchanged).

The second pass also changes Vanguard-ezre (CTF challenges above): 17
jumps threaded instead of 10 (23 instead of 16 with
`--assume-libc-pointers`), and 12 branches patched instead of 4, the 8
new ones and the 7 new jumps all in the function at `0x401980`. From that
function's entry, the dispatcher's 8 compares were reachable before and
none is now; 3 conditional branches are, which the first pass made of
the function's 3 selects (not read by hand). The other six binaries of
that section get the same patches and threads as before.

## One function, many obfuscations

[build_variants.sh](build_variants.sh) builds the same function,
`collatz_steps` of [flat.c](../../tests/fixtures/native/cases/flat.c),
with each obfuscation of the four families that the ollvm-pass plugins
port to LLVM 18, and with all of a family's at once (`-all`): O-LLVM's
bogus control flow, flattening, substitution and split; Pluto's bogus
control flow, flattening, mixed boolean-arithmetic and substitution;
Hikari's bogus control flow, flattening, indirect branches (with and
without encrypted targets), substitution, split and constant encryption;
Arkari's flattening and indirect branches. Each at `-O0` and `-O2`, for
ARM64 and x86-64: 88 files in `build/native-variants/` (the plugins draw
their constants at random, so a new build differs). Arkari's flattening
reads a module option named after O-LLVM's (`has_fla`), which its
policy sets.

[variants.py](variants.py) runs `deobfuscate-so` on each and counts, from
the function's entry, following direct jumps and branches (a call is
counted, not followed), the conditional branches and the indirect jumps.
The source has 2 conditional branches (the loop's and the if's), so a
file counts as solved (✅) when 2 are left and no indirect jump. Cells:
conditional branches before → after (`+ 1 ind.`: an indirect jump). A
count can grow: where a jump is threaded past a select of the next state,
the select becomes a conditional branch and a jump (two such in
`pluto-all` at `-O0` on ARM64, so 28 → 30). Measured with `variants.py -j 1`,
while mutation tests shared the machine's four cores: every file takes
less than 186 s, most a few seconds, but `pluto-all.O0.aarch64.so`,
1174 s (before solver queries had
a time limit it ran for more than an hour, when it was stopped, one query
on Pluto's mixed boolean-arithmetic alone for more than six minutes;
CHANGELOG). Measured again once the path prover read what the file fixes
about memory (CHANGELOG), with `-j 2` while other runs of the prover
shared the four cores: every cell is the same, and so is the number of
patches of each file (every file in less than 376 s but
`pluto-all.O0.aarch64.so`, 1297 s). Measured again once a jump could be
rewritten where its walk forks (CHANGELOG), with `-j 2` while mutation
tests ran two at a time on the four cores: the flattening of O-LLVM and
Pluto at `-O2` goes from 7 → 7 to 7 → 3 on both instruction sets, and
`pluto-all` at `-O2` from 39 → 41 to 39 → 2 on ARM64 and from 39 → 39 to
39 → 41 on x86-64 (below); every other cell is the same (every file in
less than 528 s but `pluto-all.O0.aarch64.so`, 2024 s). Measured again
once the propagation kept sets of values, with the walks on the graph's
blocks and the roots of a pass kept in the next (CHANGELOG), with `-j 1`,
one instruction set after the other, while mutation tests and the test
shared the four cores: Arkari's flattening at `-O2` on x86-64 goes from
9 → 11 to 9 → 3 (below), and every other cell is the same (every file
in less than 387 s but `pluto-all.O0.aarch64.so`, which ran out of the
hour it is given; run again with a longer limit, it took 2,797 s, with
two cJSON runs on the machine for its first 20 minutes and none after,
and its cell is the same, 28 → 30). With the sets alone, before the
other two changes,
O-LLVM's and Pluto's whole sets at `-O2` on ARM64 kept 4 branches
(CHANGELOG). The
instructions reachable from the function's entry change in five files
whose cells stay: one fewer in `arkari-cff` and `hikari-cff` at `-O2`
on ARM64 (50 → 49, 41 → 40) and in `pluto-fla` at `-O2` on x86-64
(33 → 32), and more in two. In `ollvm-fla.O2.x86_64.so` (33 → 35, the
same with the sets alone) the entry, which falls into the dispatcher,
becomes a jump to the block of the loop's test, where before it copied
that test, and keeps a compare whose flags nothing reads. In
`pluto-fla.O2.aarch64.so` (44 → 48) the third pass proves the
dispatcher's first branch, which only the entry's jump still reaches,
and that jump no longer forks on the loop's test: a fork needs a decided
branch that is still a conditional branch (`deflat.py`), so the
dispatcher's compares stay on the entry's way (without the roots kept
across passes the third pass does not prove that branch and forks the
jump; TODO: let a branch proven in the pass of the fork count).

Measured again once a walk could read bytes that every way to the jump
read since the last call, and a register byte left as it was is no
change, with up to 8 passes (CHANGELOG), with `-j 2` while the test ran
on the other cores: O-LLVM's whole set at `-O2` on x86-64 goes from
159 → 117 to 159 → 2, in 5 passes, and every other cell is the same
(every file in less than 898 s but `pluto-all.O0.aarch64.so`, 2,753 s),
and cJSON's two builds with bogus control flow (the test) get the same
metrics as before.
In that build each case ends with a jump to a block that compares a
global of the bogus control flow, read through the GOT (`cmpl $0xa,
(%rcx)` at `0x1670`), and selects the next state into edx (`cmovl %esi,
%edx`), before the dispatcher. The function's entry read the same
bytes (`mov (%rcx), %esi` at `0x1648`), so the walks now go past the
compare. The cases put the same state in esi and edx, so the select
leaves edx as it was, which matters on the way to the return, which may
read rdx. With at most 4 passes it kept 5 branches. The 2 left are the
source's, each in place of a jump that forked (read by hand): `cmp $0x1,
%edx` and `je` at `0x1e9c`, the loop's test, and `cmpl $0x0,
-0x30(%rbp)` and `jne` at `0x1bc5`, the `if`.

Measured again once a load of bytes the program cannot write gave one
symbol for them wherever it runs, a load through a merged pointer in a
slot read only the bytes below its bound, and a walk ran up to 256
blocks (CHANGELOG), with `-j 1` while the test and mutation tests ran
on the other cores: O-LLVM's whole set at `-O0` goes from 80 → 81 to
80 → 2 on both instruction sets (863 s on ARM64, 1,100 s on x86-64).
The other cells are those of the run before (in particular `pluto-all`
at `-O0` on x86-64 goes from 28 → 30 to 28 → 2), but `pluto-all` at
`-O0` on ARM64, which ran out of the hour. Measured again once a
rewrite of the threading asked the solver each question once and no
more after 3 queries out of time (CHANGELOG), with `-j 2`: the 68
builds other than Pluto's have the same cells (O-LLVM's whole set at
`-O0` in 777 s and 1,048 s), and `pluto-all` at `-O0` on ARM64, run by
itself (with three or four other runs on the same cores), goes from 28
to 30 in 5,418 s (three passes; the fourth threads nothing); Pluto's
other 19 builds have the same cells too. Measured again once a division
or a remainder by a power of two is written as the shifts and masks it
equals (CHANGELOG), with `-j 2` while the test ran on the other cores:
87 cells are the same, and `pluto-all` at `-O0` on ARM64 goes from 28
to 2 in 468 s (three passes), as on x86-64. Measured again once a walk
may go past a load that may fault where the new code makes it again
(CHANGELOG), with `-j 2` while the cases and mutation tests ran on the
other cores: 87 cells are the same, and `pluto-all` at `-O2` on x86-64
goes from 39 → 41 to 39 → 2 in 86 s (four passes, 32 jumps threaded).
The walks with copies take time: O-LLVM's whole set at `-O0` took
1,472 s on ARM64 and 2,111 s on x86-64 there (927 s and 1,272 s in the
run before). Run beside the code before the copies on the same cores,
the x86-64 build took 1,715 s against 1,353 s, and 1,582 s against
1,423 s once `thread()` walks again with copies only after a load
stopped its first walk (CHANGELOG), with the same output byte for byte.
In those builds the dispatcher is a row of 80 compares, so a walk from
a case to the next runs some 160 blocks: with at most 64 the walks
stopped before (with both rules and 64 steps, 81 on both instruction
sets; with 256 steps alone, 82 on both). Each block of a case loads `x`
and `y` again through their slots of the GOT (`-O0`), and the walk took
each load of a slot as a new value, so the load through it as one of
bytes no way had read, which may fault (x86-64, `mov 0x22b5(%rip),
%rax; mov (%rax), %ecx` at `0x1f04`); the slots are in the part of the
data made read-only after relocation, so they now hold one value, and
the walk reads `x` at the address every way read it. The cases also
read their locals through addresses kept in slots (ARM64, `ldur x8,
[x29, #-0x28]; ldr w8, [x8]` at `0x122e4`), which made the dispatcher's
stores of the state (`stur w8, [x29, #-0xe8]`) live there, as reads at
an offset not known; those addresses are below the state's slot. With
the one symbol of fixed bytes and 256 steps, but no rule of bounds, both
builds kept 82 (on ARM64 the walks went on past the case's start, where
those slots were live, and stopped at its division, which a walk does
not run: `udiv`, `sdiv`). The 2 left are the source's: `b.ne` at
`0x11794` and `0x11b84` on ARM64, `jne` at `0x2165` and `0x23dd` on
x86-64, each a test of the byte where `-O0` keeps `n != 1` or `n % 2
== 0` (read by hand).

| Variant | ARM64 -O0 | ARM64 -O2 | x86-64 -O0 | x86-64 -O2 |
|---|---|---|---|---|
| plain | ✅ 2 → 2 | ✅ 2 → 2 | ✅ 2 → 2 | ✅ 2 → 2 |
| arkari-all | ❌ 0 + 1 ind. → 0 + 1 ind. | ❌ 0 + 1 ind. → 0 + 1 ind. | ❌ 0 + 1 ind. → 0 + 1 ind. | ❌ 0 + 1 ind. → 0 + 1 ind. |
| arkari-cff | ✅ 11 → 2 | ✅ 9 → 2 | ✅ 11 → 2 | ❌ 9 → 3 |
| arkari-indbr | ❌ 0 + 1 ind. → 0 + 1 ind. | ❌ 0 + 1 ind. → 0 + 1 ind. | ❌ 0 + 1 ind. → 0 + 1 ind. | ❌ 0 + 1 ind. → 0 + 1 ind. |
| hikari-all | ❌ 0 + 1 ind. → 0 + 1 ind. | ❌ 0 + 1 ind. → 0 + 1 ind. | ❌ 0 + 1 ind. → 0 + 1 ind. | ❌ 0 + 1 ind. → 0 + 1 ind. |
| hikari-bcf | ❌ 16 → 6 | ✅ 2 → 2 | ❌ 16 → 4 | ✅ 2 → 2 |
| hikari-cff | ✅ 11 → 2 | ✅ 10 → 2 | ✅ 11 → 2 | ✅ 9 → 2 |
| hikari-constenc | ✅ 2 → 2 | ✅ 2 → 2 | ✅ 2 → 2 | ✅ 2 → 2 |
| hikari-indibran | ❌ 0 + 1 ind. → 0 + 1 ind. | ❌ 0 + 1 ind. → 0 + 1 ind. | ❌ 0 + 1 ind. → 0 + 1 ind. | ❌ 0 + 1 ind. → 0 + 1 ind. |
| hikari-indibran-enc | ❌ 0 + 1 ind. → 0 + 1 ind. | ❌ 0 + 1 ind. → 0 + 1 ind. | ❌ 0 + 1 ind. → 0 + 1 ind. | ❌ 0 + 1 ind. → 0 + 1 ind. |
| hikari-split | ✅ 2 → 2 | ✅ 2 → 2 | ✅ 2 → 2 | ✅ 2 → 2 |
| hikari-sub | ✅ 2 → 2 | ✅ 2 → 2 | ✅ 2 → 2 | ❌ 3 → 3 |
| ollvm-all | ✅ 80 → 2 | ✅ 115 → 2 | ✅ 80 → 2 | ✅ 159 → 2 |
| ollvm-bcf | ✅ 30 → 2 | ✅ 3 → 2 | ✅ 16 → 2 | ✅ 4 → 2 |
| ollvm-fla | ✅ 6 → 2 | ❌ 7 → 3 | ✅ 6 → 2 | ❌ 7 → 3 |
| ollvm-split | ✅ 2 → 2 | ✅ 2 → 2 | ✅ 2 → 2 | ✅ 2 → 2 |
| ollvm-sub | ✅ 2 → 2 | ✅ 2 → 2 | ✅ 2 → 2 | ✅ 2 → 2 |
| pluto-all | ✅ 28 → 2 | ✅ 39 → 2 | ✅ 28 → 2 | ✅ 39 → 2 |
| pluto-bcf | ✅ 30 → 2 | ✅ 18 → 2 | ✅ 16 → 2 | ❌ 17 → 3 |
| pluto-fla | ✅ 6 → 2 | ❌ 7 → 3 | ✅ 6 → 2 | ❌ 7 → 3 |
| pluto-mba | ✅ 2 → 2 | ✅ 2 → 2 | ✅ 2 → 2 | ✅ 2 → 2 |
| pluto-sub | ✅ 2 → 2 | ✅ 2 → 2 | ✅ 2 → 2 | ✅ 2 → 2 |

59 of the 88 have the source's 2 branches left, the 4 plain builds
included. Substitution, split, mixed boolean-arithmetic and constant
encryption add no branch to this function, and nothing is patched in
them. Bogus control flow is removed in O-LLVM's 4 builds and in 3 of
Pluto's (not at `-O2` on x86-64); Hikari's is folded by the compiler at
`-O2` (2 → 2) and stays at `-O0` (below). Flattening is undone at `-O0`
for every family on both
instruction sets, and at `-O2` for Hikari's on both and Arkari's on
ARM64: there the flattened loop keeps its state in a register, and the
dispatcher is proven once the infeasible edges are left out of the
propagation (CHANGELOG). O-LLVM's and Pluto's at `-O2` (7 → 3 on both
instruction sets) are undone too: the compiler merges the ends of their
cases, so a case's jump meets the source's test before the next case,
and it becomes a branch on that test and a jump, where the walk forks
(CHANGELOG). The dispatcher is then no longer reached; the 3 branches
left are the source's: the loop's test, which the compiler rotated so
that it is there twice, and the `if` (read by hand; built without
obfuscation, the compiler makes the `if` a select). Arkari's at `-O2`
on x86-64 (9 → 3) is undone once the propagation keeps sets of values
(CHANGELOG): the compiler merged the case that adds 1 to the step count
with the switch's default into one block, which reads the flags of the
dispatcher's last compare (`cmp r11, rdx; jae` to `sete bl`, `cmove
r11, rsi`) and which two states enter, so the state there, and at the
dispatcher, was not a constant. With the sets the dispatcher's branches
are proven, and the jumps into it from the function's entry and from
that block fork on the source's loop test; the 3 branches left are the
same as O-LLVM's and Pluto's (read by hand). The case that falls into
the dispatcher, with no room for a jump, still runs its compares, now
followed by jumps. O-LLVM's four passes together go from 80 branches
to 2 at `-O0` on both instruction sets, and at `-O2` from 115 to 2 on
ARM64 and from 159 to 2 on x86-64; Pluto's go from 28 to 2 at `-O0` and
from 39 to 2 at `-O2`, on both instruction sets. At `-O0` Pluto's states
are mixed boolean-arithmetic of constants in its private data, which the
tool takes as unknown, and the solver proves what the dispatcher's
compares need of them; on ARM64 only once a remainder by 2 is written as
a mask: clang computes the parity of Pluto's predicates there with
`udiv` and `msub`, and the path prover's query on the select at
`0x121e4` ran for more than two minutes (5 s is the limit), against
0.02 s with the mask (CHANGELOG; before, 28 → 30). In
`pluto-all.O2.x86_64` the block before the dispatcher compares a global
of the bogus control flow read through the GOT (`cmpl $0xa, (%rdi)`),
then selects the next state, the same one either way. No way there
reads that global before (`y.6`, its GOT slot at `0x3618` loaded just
before the jump), and the load may fault, so the walks stopped there
(39 → 41, two jumps forked); they now go on past it where the new code
makes the load again, after the instructions it keeps (CHANGELOG), and
the 2 branches left are the source's (`0x207c`, `0x221f`; read by hand).

What is left:

- Indirect branches (Hikari's `indibran`, Arkari's `indbr`, and the
  `-all` builds of both): the function jumps through a table of
  addresses in writable data (Arkari's are stored minus a key). The tool
  takes writable memory as unknown, so the jump's targets are not listed
  and nothing near it is proven, but with `--assume-private-tables`
  (below).
- Hikari's bogus control flow at `-O0` (16 → 6 on ARM64, 16 → 4 on
  x86-64): its predicates read private globals in writable data, which
  are unknown for the same reason (at `-O2` the compiler sees that
  nothing writes them and folds them), but with `--assume-private-data`
  (below).
- Hikari's substitution at `-O2` on x86-64 (3 → 3): nothing obfuscated
  is left; the compiler rotated the loop, so its test is there twice
  (read by hand).
- Pluto's bogus control flow at `-O2` on x86-64 (17 → 3): the branch
  left besides the source's two is the first compare of the last
  predicate, before the return (`0x1f4c`, `cmpl $0xa, (%rdx); jl`, on
  `y.26`, read through the GOT). Its two sides go to the return, the
  other one through the second compare, which is proven, but they leave
  different values in rdx: the address of `y.26` on one side, the value
  of `x.25` on the other. The convention may return a value in rdx too
  (the upper half of a 128-bit one), and the file does not say the
  function's type, so the side's changes are not dead and the branch is
  not folded. Run without rdx among the registers a return reads, the
  tool folds it (by dead computation) and leaves the source's 2; that
  is not sound in general. The predicate before it, on `y.24`, is
  folded, as rdx is written again where its sides meet. Pluto's globals
  are exported (in `.dynsym`), so `--assume-private-data` does not read
  them: another module may write them (read by hand).

### With `--assume-private-tables`

The same run with the assumption on private tables (`variants.py
--assume-private-tables`, which writes to `results-tables/`), on the
five variants whose function jumps through a table: Hikari's indirect
branches with and without encrypted targets, Arkari's, and the `-all`
builds of both (20 files; the others have no such table). Measured with
`variants.py -j 1`, while mutation tests shared the four cores: every
file takes less than 127 s, but `hikari-all.O0.aarch64.so`, 454 s.

| Variant | ARM64 -O0 | ARM64 -O2 | x86-64 -O0 | x86-64 -O2 |
|---|---|---|---|---|
| arkari-indbr | ✅ 0 + 1 ind. → 2 | ❌ 0 + 1 ind. → 3 | ✅ 0 + 1 ind. → 2 | ❌ 0 + 1 ind. → 3 |
| hikari-indibran | ✅ 0 + 1 ind. → 2 | ❌ 0 + 1 ind. → 3 | ❌ 0 + 1 ind. → 0 + 1 ind. | ❌ 0 + 1 ind. → 3 |
| hikari-indibran-enc | ✅ 0 + 1 ind. → 2 | ❌ 0 + 1 ind. → 3 | ❌ 0 + 1 ind. → 0 + 1 ind. | ❌ 0 + 1 ind. → 3 |
| arkari-all | ❌ 0 + 1 ind. → 11 | ❌ 0 + 1 ind. → 11 + 1 ind. | ❌ 0 + 1 ind. → 11 | ❌ 0 + 1 ind. → 0 + 1 ind. |
| hikari-all | ❌ 0 + 1 ind. → 0 + 1 ind. | ❌ 0 + 1 ind. → 0 + 1 ind. | ❌ 0 + 1 ind. → 0 + 1 ind. | ❌ 0 + 1 ind. → 0 + 1 ind. |

Without the assumption every one of these keeps its indirect jump (the
table above). With it, no indirect jump is left in 10 of the 12 builds of
the first three variants, and 4 are solved:

- At `-O2` (6 builds) 3 conditional branches are left and no indirect
  jump. In the three ARM64 builds (read by hand) they are the source's
  tests: the compiler rotated the loop, so the test of `n != 1` is there
  twice (at the entry and after the even step; after `3n + 1` the jump
  back is direct), and the parity test is a `tbz` or `tbnz`, where the
  plain build has a `csinc`. The table's address is still computed
  (`adrp`, `add`), its result unused. The three x86-64 builds were not
  read (TODO).
- Hikari's at `-O0` on x86-64 (both): every jump of the function is
  listed, and the table is dropped all the same, as "returned at 0x1784"
  (0x1743 with encrypted targets): rdx holds 0x3a10, in the same run of
  slots, from the function's first block (`lea`), and a caller may read
  rdx after a return (the second half of a 16-byte result), as the
  function's prototype is not known (TODO). angr starts no block after
  an indirect jump, so each level of jumps that only lead to each other
  takes a build of the CFG: five here, where the ARM64 builds take one
  (angr's first graph has those blocks). With at most four builds, as
  before, the two last jumps were given up, and with them the others,
  so the function's start could be jumped to and its frame was not known
  there: the table was dropped earlier, as "its address is stored at
  0x16cb" (`mov [rbp-0x8], rcx`, in that frame).
- The `-all` builds: in Arkari's at `-O0` (both instruction sets) the
  function's first jump is listed, and 11 conditional branches are left;
  at `-O2` on ARM64, 11 and another indirect jump (0x109bc); at `-O2` on
  x86-64 its table is kept (the CFG is built 11 times in each round) and
  its first jump listed with two targets (0x1897 and 0x19c0) but not
  rewritten into a branch. None of these read yet (TODO). Hikari's keep
  their jump: the table is dropped at `-O0` as its address is stored (at
  0x1447c on ARM64, 0x53aa on x86-64; TODO), at `-O2` as it is live at an
  indirect jump whose targets are not listed (0x15a94 on ARM64, 0x62be
  on x86-64). Each of the eight drops a run of slots that a relocation
  points into.

Measured again once the path prover read what the file fixes about
memory (CHANGELOG): every cell is the same.

### With `--assume-private-data`

The same run with the assumption on private data (`variants.py
--assume-private-data`, which writes to `results-data/`), on the 88
files, `-j 1` while other runs of the prover shared the four cores. Two
cells change:

| Variant | ARM64 -O0 | ARM64 -O2 | x86-64 -O0 | x86-64 -O2 |
|---|---|---|---|---|
| hikari-bcf | ✅ 16 → 2 | ✅ 2 → 2 | ✅ 16 → 2 | ✅ 2 → 2 |

Hikari's bogus control flow at `-O0` compares private globals (no
symbol; 112 bytes of `.data` that look random), which the code never
writes: the run of `.data` after `__dso_handle` (whose word a
relocation writes) is kept (0x30e88 to 0x30ef7 on ARM64, 0x3b58 to
0x3bc7 on x86-64), and the 16 conditional branches go to the source's
2. All 16 are patched, 6 by the path prover on ARM64 and 3 on x86-64
(10 and 13 by the propagation); without the assumption 12 and 14 are
patched, none by the path prover. The other object kept
is lld's padding after the part made read-only (`.relro_padding`,
which nothing reads), and the one-byte `.bss` object of the C runtime
(`completed.0`) is dropped, as `__do_global_dtors_aux` stores into it
(with the counters it keeps bits 1 to 7: see "Counters").
In one other file the tool patches more: in `pluto-all.O0.aarch64.so`
the path prover proves 6 more selects of the next state (three `cset`
that are never set and three `csel` that always take their first
operand, at 0x12128 to 0x13234), and 2 more jumps are threaded past the
dispatcher, as the run of `.data` that holds Pluto's globals is kept;
the count from the entry was the same then (28 → 30). Run again with
the assumption once fixed bytes were read as one symbol (CHANGELOG), it
went to 28 → 2 (1,971 s, by itself); with a remainder by 2 written as a
mask too, it is 28 → 2 with or without the assumption (849 s with it).
Every other file has the same patches as without the assumption.
With both assumptions (`--assume-private-tables
--assume-private-data`, `results-tables-data/`), on the five variants
with a table and on Hikari's bogus control flow: Hikari's is solved as
above, and every other cell is the one of the table with
`--assume-private-tables` alone; in particular each `hikari-all` build
keeps its indirect jump, as its table is dropped, for the reason given
above, but at `-O0` on ARM64, where the first one found is now that an
address in it is returned at 0x1707c (TODO: read). In `hikari-all` at
`-O0` the run of `.data` between the word at its start, which a
relocation writes, and the table is dropped, as its address is stored
(at 0x13b50 on ARM64, 0x4a68 on x86-64; TODO: read which global).

## Counters

Deoptfuscator's pass removes, from Android apps, opaque predicates on
`private static int` counters ([How it works](../../README.md#how-it-works)):
it proves, over every store into a counter in the whole program, that
the counter keeps the parity of its first value, and lets constant
propagation fold the branches that test it. `--assume-private-data` now
does the same on machine code. An object of private data (writable, with
no exported symbol and no byte that something but the code writes) that
the code stores into, at an address it made from its own plus a
constant, used to be dropped; it now keeps the bits of the file that
every such store writes again (`Check.kept_bits` in `private.py`):

- each byte of a store is its value's byte at the same offset (little
  endian on both instruction sets);
- the solver shows, bit by bit, that the store writes the file's bit for
  every value of its inputs, where a load in the store's block (the data
  the store writes may come from it) reads the bits its bytes keep and
  any value in the others, and a load from anywhere else any value; a
  query out of time keeps no bit;
- the store's guard is not used (a store that may run is a store), so a
  counter that only some ways write is still checked against each of
  them;
- the bits are taken away until every store keeps them (a greatest fixed
  point, as the pass takes the parities of its candidates together), and
  the graph is settled again with the bits left and checked again until
  the check keeps the bits it was settled with (`bcf._prepare`): a
  store's data may come from a branch the bits proved before;
- an object with no bit kept is dropped as before, and a store at an
  address not known still drops every object it may write.

The provers read a byte that keeps some bits as a symbol of its own for
each load, with those bits as the file holds them (`StaticMemory.value`):
two loads need not read the same value, as code may store between them
(another thread too), and a load of a byte that keeps no bit is not
known. A byte that keeps every bit is read as the file holds it, as
before. The report lists, for each kept object that the code stores
into, the bytes that keep only some bits (`private_data.bits`, mask of
the bits kept).

The cases are in `cases/counters.S` and `cases/counters_x86_64.S`
(`libcounters.so`, in `DATA_CASES`); the x86-64 ones store with an
instruction that reads and writes memory (`add dword ptr [rip+...], 2`)
where ARM64 loads, adds and stores:

| Case | Counter (first value) | Stores into it | Bits not kept |
|---|---|---|---|
| `opaque_counter_even` | `cnt_even` (4) | `+= 2` | bits 1 to 7 of byte 0, bytes 1 to 3 |
| `opaque_counter_chain` | `cnt_a` (0), `cnt_b` (1) | `b = (a + 15) & 127`, `a = b + b` | bits 1 to 7 of `a`'s byte 0, bits 1 to 6 of `b`'s (the README's example) |
| `opaque_counter_low` | `cnt_pair` (0, 8 bytes) | `+= 1 << 32` | bytes 4 to 7 |
| `opaque_counter_byte` | `cnt_byte` (4) | an argument's byte into byte 1 | byte 1 |
| `keep_counter_high` | `cnt_even` | | tests bit 1 |
| `keep_counter_twice` | `cnt_even` | | compares two loads of bit 1 |
| `keep_counter_wide` | `cnt_pair` | | tests bit 0 of byte 4 |
| `keep_counter_odd` | `cnt_odd` (4) | `+= 1` | all: dropped |
| `keep_counter_unknown` | `cnt_arg` (4) | an argument | all: dropped |
| `keep_counter_chain` | `cnt_c` (0), `cnt_d` (0) | `c = d`, `d += 1` | all of both: dropped (the fixed point) |
| `keep_counter_init` | `cnt_init` (1) | `&= ~1` | bit 0 of byte 0 |
| `keep_counter_exported` | `cnt_from` (0) | `= counter_src` (exported) | all: dropped |

With the assumption, both `libcounters.so` get the four `opaque_*`
branches patched and no `keep_*` one; without it, none. `dat_store` of
`cases/data.S`, which the code stores two bytes of an argument into, is
now kept with those two bytes at mask 0 (its case still has no branch
patched). The mutations are below.

[counters.c](counters.c) writes the README's example in C: three
counters (`a` = 0, `b` = 1, `c` = 2), `step()` sets `b = (a + 15) % 128`,
branches on `(a + 15) % 2` and sets `a = (b + c) * 2`; `half()` sets
`c = c + b + 1` and branches on `b % 2` and on `c % 2`; `collatz()`
calls them in a loop; the side a branch never takes calls `junk()`.
Built without an obfuscator for ARM64 and x86-64 at `-O0` and `-O2`
(clang 18, as the variants), and run with the code of this section:

| Build | Without | With `--assume-private-data` |
|---|---|---|
| ARM64 -O0 | none | `step` 0x107f4, `half` 0x10894 and 0x108c4 (path prover) |
| x86-64 -O0 | none | `step` 0x16f6, `half` 0x1771 and 0x1798 (path prover) |
| ARM64 -O2 | none | `step` 0x107a8, `half` 0x107fc and 0x10800, and the copies clang inlines into `collatz`, 0x1089c, 0x108c4 and 0x108d4 (path prover) |
| x86-64 -O2 | none | `step` 0x1697, `half` 0x16d9 and 0x16e3, and in `collatz` 0x1740, 0x1746 and 0x1778 (path prover) |

(of 12 conditional branches at `-O0` and 16 at `-O2`; the two of the C
runtime's `deregister_tm_clones` and `register_tm_clones`, patched in
every build, are left out). Each run took 4 to 7 s without the
assumption and 9 to 27 s with it, while other runs shared the cores.
Each counter keeps bit 0 of its first byte, its parity, and no other
(`b = (a + 15) % 128` is negative when `a + 15` is, as far as the check
knows), and the C runtime's `completed.0`, which
`__do_global_dtors_aux` sets to 1, keeps bits 1 to 7. The branches on
`x` are left (read by hand at `-O2`).

On the 88 builds of one function (above), run again with
`--assume-private-data` and the code of this section (`-j 2` while two
runs of the test shared the four cores; 7,333 s of runs in all), every
cell is the one of the table with the assumption above: only Hikari's
bogus control flow at `-O0` differs from the table without it. In each
of the 88 files the one object that was dropped for a store into it,
the C runtime's one-byte `completed.0` (`__do_global_dtors_aux` stores
1 into it), is now kept with bits 1 to 7; every other object is kept or
dropped as before, and the branches patched in the C runtime's
functions are the same.

### Known bits across blocks

The check above knew nothing of a register at the start of a store's
block: a counter loaded in one block and stored, plus 2, in the next
was dropped (the store's data was any value). And the propagation read
a load of a counter as a symbol with no bits, so a counter carried in a
register round a loop lost its parity at the loop's head, where its phi
knows nothing. Both now carry known bits across blocks, as LLVM's
`computeKnownBits` does ([bits.py](../../src/deopt/native/bits.py)):

- a value's known bits are a mask and the bits under it. The rules are
  LLVM's: an add or a sub from both operands' bits and the carry
  (`KnownBits::computeForAddCarry`), where a term that a sum holds c
  times is c times that term (a shift left where c is a power of two,
  as LLVM's InstCombine writes `x + x`; claripy flattens `(x + y) +
  (x + y)` into `x + y + x + y`), a product its trailing zeros and
  the low bits both operands know, the bitwise operations bit by bit,
  shifts and rotates by a known amount, extracts, concatenations,
  extensions and byte reversals, a remainder or a quotient by a power of
  two, and an if-then-else the bits both sides agree on unless the known
  bits decide its condition; any other operation knows no bit;
- a join keeps the bits on which both ways agree;
- each rule is checked against Z3 (`KnownBitsTest`: 400 random
  expressions of 8-bit values over three symbols, with random known
  bits for each; 12,000 more with other seeds while it was written, none
  wrong).

In the propagation (`propagate.py`) a register holds, at a block's
entry, the bits its value has on every way in: from the bits of the
phis the value names (at their blocks) and of the loads of bytes of
private data that keep some bits (`StaticMemory.kept`: whatever
execution of the load the symbol names, it read them), joined over the
ways in, a greatest fixed point like the values. The flags' thunk has
none: a merge rebuilds it, and its bits would be those of another
operation. The queries at a block assume the bits that its registers'
expressions do not give by themselves (`Propagator.assumptions`). The
sets of values on a block's exits (`_narrow`) are still listed only for
the registers whose symbols the sets at its entry name: a symbol that
only bits constrain has far more values than a set holds, and listing
them anyway, at every exit of every block that a counter flows through,
was most of the time of a run on the cJSON counter build: 85 of 120
samples of the stack (one every 5 s) in the first 10 minutes on ARM64
at `-O2`, 21 of 108 once left out. With the limit a whole run takes
10,461 s on ARM64 and 11,991 s on x86-64 (results below); no run
without it was let finish.

In the check of the stores (`Check.register_bits` in `private.py`), a
word register at the start of a store's block holds the bits it holds
on every way in: from each block's last run in the check, the ways the
graph shows (a call's return keeps only the callee-saved registers'
bits, a system call's too) and the bits that each block's loads keep. A
root (a block that code outside the file may enter) and a block that a
block angr cannot run leads to know none. The bits are computed again
at each step of the fixed point of the stores, from the bits left.

The check also takes no way that the bits kept make impossible, as the
propagation takes no edge whose guard is false: where the bits of a
block's registers and loads make the guard of one of its exits false
(an equality or its negation that a known bit decides,
`Known.boolean`), nothing passes along it, and a store in a block that
no way reaches and that is not a root is left out (but a store past a
reference into its block, which may store anything). LLVM needs this
on the cJSON build below. At `-O2` it copies a counter's update into
the side of a predicate that the counter's parity never takes, and
writes it there for that parity: at 0x17a6c on ARM64, where `w8` holds
`ctr.1`, odd, the side where it is even adds `ctr.1 + 1` to `ctr.2` as
`orr w8, w8, #1` and stores an odd `ctr.2` at 0x17a7c. With the known
bits but without this, that store was the one that took the last bit of
`ctr.2` (a run of the check alone that names every store that takes a
bit).

Code may also be entered where the graph shows no way, and the check
takes three such ways from the file (`Check._entered`):

- the unwinder resumes a function at the landing pads that its LSDA
  lists (`unwinder_entries` reads the LSDAs that `.eh_frame` names, in
  GCC's format, which LLVM writes too): a landing pad is entered as a
  root is, with no register's value or bit known, even where a branch
  also goes to it;
- where an LSDA is in a form the check does not read (an LPStart of its
  own, a call site's encoding with a modifier, a table that does not end
  where its length says) or its pointers are absolute in a file loaded
  anywhere, the unwinder may resume the function at any instruction:
  each of its blocks is entered as a root, and a store after a block's
  first instruction may store anything (tables that cannot be read make
  the whole file such a function);
- a reference into the middle of a block (`Graph.referenced`: angr's
  references and the code addresses that relocations write, where angr
  starts no block): a store past it in the block may store anything,
  and the blocks after it are entered as roots. (`Graph.roots` already
  has the blocks that a reference goes to the start of.)

angr's references are not all addresses. CFGFast takes every constant
of a block that falls in the file's memory for a reference to it, also
a number that only compares or computes: on the cJSON counter build
below at `-O2` on x86-64, the code points 0xd800, 0xdbff, 0xdc00,
0xdfff and 0xe000 (`cmp r15d, 0xd800`) and 0x10000 that cJSON's UTF-16
decoder compares with and adds, and the pass's 0x5a5a, all fall in
`.text`. 0xd800 is in the middle of a block that leads to the store
of `ctr.1` at 0xd838: the check entered the blocks after it as roots,
with no bit known, and dropped `ctr.1`; 0xdbff and 0xe000 are in the
function that stores `ctr.2` at 0xe1d0, which it dropped too. In a shared library or PIE such a constant
is a number (`numbers` in `bcf.py`): every reference angr has to it is
from an instruction that holds it as an immediate operand, in a block
that makes no value equal to the load base plus it (in a temporary, a
register or the target at an exit, or a load's or a store's address or
data, where `common.blank_state` puts the base). Such a number is the
same wherever the file is loaded, and the file is never loaded at 0
(the kernel maps page 0 only when asked for that address, which the
dynamic linker never does), so it is not an address in the file, as a
word that no relocation writes is not. A displacement or a shifted
immediate (`lea rax, [rcx + 0x80d5]`, `add x0, x8, #9, lsl #12`) is not
one: the register it is added to may hold the base, made in another
block. An immediate that the code adds to its load base in another
block is assumed not to be entered from outside the file (`ENTRY`);
angr misses such references anyway, as it does an `adrp` and an `add`
that LLVM puts in different blocks (`numbers` keeps the reference it
has to the `add`'s sum, which no immediate holds; TODO: references that
the propagation's values make, across blocks). On ARM64 at `-O2` the
rule finds no number in the cJSON counter build, on x86-64 the seven
above (in 7 to 10 s).

These ways were missing before the known bits too, an unsoundness of
the counters above: the check carries an absolute constant in a
register from block to block (to find the addresses the code makes),
and took it from the graph's ways only, and a store's data from its
block's start. The code before this change (`aa9f3ce`), run on the new
`libcounters.so` with `--assume-private-data`, gets all four of
`keep_counter_pad`, `_lsda`, `_inside` and `_next` patched on both
instruction sets.

Why it is sound: the induction of the check covers the registers too.
Every block entered by a way the graph shows holds what that way's
block computed from what it was entered with and what it loaded, and a
load of a kept byte read the bits kept, as every store that ran wrote
them again. A register's bits hold for every value it may hold, so,
unlike the propagation's values, they need no store to take them away.
And while every store that ran kept the bits, an exit whose guard the
bits make false is not taken: the first store that would change them
cannot be in a block that only such exits reach.

In a pass after another (`PASSES` in `bcf.py`), the check dropped
every object of the cJSON counter build (below) at first: the first
pass's patches cut off the sides that its branches never take, where
LLVM had put the `adrp` of the counters' page for the store into
`ctr_sink`, and the scan of code not analysed (`scan`) found those
`adrp`s in code that no way reaches any more ("an address in it is made
at 0x12e70, in code not analysed", on ARM64 at `-O2`). Such code does
not run: for the same reason a later pass takes no new root at a block
with no known way in (`Graph.roots_before`). So the scan of a later
pass leaves out the instructions that the check of the pass before ran
and that no block a way reaches now holds (`Check.cut_off`,
`Graph.analysed_before`), whether angr decodes them now or not (on
x86-64 it does not scan the code after a return). Code that no way
reached in the pass before either is still scanned, as in a first pass,
and so are the bytes of a block that a way reaches, which angr may not
be able to run and where the threading writes new instructions.
`check-cut-off-reached`, which leaves those bytes out too, changes
nothing in the case files (TODO: a case, if one can be made: a block
that angr could run in the pass before it runs now).

The cases are in `cases/counters.S` and `cases/counters_x86_64.S`
(`libcounters.so`, in `DATA_CASES`):

| Case | What it does | With the assumption |
|---|---|---|
| `opaque_counter_loop` | loads `cnt_even`, adds 2 round a loop, never stores it, and tests bit 0 after the loop | patched (by the propagation) |
| `keep_counter_loop` | the same with 1 | not patched |
| `keep_counter_far` | loads `cnt_even` and tests bit 1 in the next block | not patched |
| `keep_bits_flags` (x86-64) | two ways into a `jc` leave a `cmp` and an `add` of `cnt_even` in the flags | not patched |
| `opaque_counter_across` | `bump_across` stores what it loaded in an earlier block, plus 2 on one way | patched; `cnt_across` keeps bit 0 |
| `keep_counter_split` | `bump_split` adds 1 on one way | not patched; `cnt_split` dropped |
| `opaque_counter_saved` | `set_saved` keeps `cnt_saved` in a callee-saved register (w19, ebx) across a call | patched |
| `keep_counter_call` | `set_call` keeps `cnt_call` in x9 (rcx), which the callee writes | not patched; `cnt_call` dropped |
| `keep_counter_rootloop` | `set_rootloop` stores a register at a label that its start and its loop enter with 2, and code outside the file with any value (its address is in `rootloop_at`) | not patched; `cnt_root` dropped |
| `keep_counter_pad` | `bump_pad` stores 2 at a block that a branch goes to and that is also the landing pad of its call (its LSDA names it) | not patched; `cnt_pad` dropped |
| `keep_counter_lsda` | `set_lsda` stores 2 in a function whose LSDA has an LPStart of its own | not patched; `cnt_lsda` dropped |
| `keep_counter_inside` | `set_inside` stores 2, and a word of data (`inside_at`) holds the address of the store, in the middle of its block | not patched; `cnt_inside` dropped |
| `keep_counter_next` | the same, with the store in the next block | not patched; `cnt_next` dropped |
| `opaque_counter_side` | `set_side` adds 1 to `cnt_side` only on the side of a branch that its bit 0, 0, never takes, and 2 on the other | patched; `cnt_side` keeps bit 0 (`set_side`'s branch is patched too) |
| `keep_counter_maybe` | `set_maybe` adds 1 to `cnt_maybe` where its argument is 0 | not patched; `cnt_maybe` dropped |
| `keep_counter_within` | `set_within` is `set_side` with a reference (in `inside_at`) into the side never taken, before its store | not patched; `cnt_within` dropped |
| `opaque_counter_later` | loads `cnt_later` (0), keeps its first bit in w9 (eax) and goes round a loop that the first pass threads (`deflat.py`); in the second only the entry's way is left, with w9 0 | patched in the second pass |
| `opaque_counter_cut` | `cnt_later` is 0: its branch skips a store of 0 into it, whose `adrp` (offset from `rip`) the patch cuts off | patched; `cnt_later` kept |
| `opaque_counter_double` | `bump_double` stores into `cnt_double`, in the block after, a sum that holds a term twice (`add w9, w9, w9`, `add ecx, ecx`) | patched; `cnt_double` keeps bit 0 |
| `keep_counter_sum` | `bump_sum` stores, in the block after, the sum of a load and an argument | not patched; `cnt_sum` dropped |
| `opaque_counter_number` | `number_cmp` compares its argument with the address of `set_number`'s store of 2, in the middle of its block (`abs_code` is at 0x8000) | patched; `cnt_number` keeps all bits but the second |
| `keep_counter_made` | `leak_made` returns the address of `set_made`'s store, which its block makes from the same immediate and the load base | not patched; `cnt_made` dropped |
| `keep_counter_disp` | `leak_disp` adds the address of `set_disp`'s store, as a displacement (x86-64) or a shifted immediate (ARM64), to the load base made in the block before | not patched; `cnt_disp` dropped |

With the assumption, both `libcounters.so` get all twelve `opaque_*`
branches patched and no `keep_*` one; without it, none. The mutations
(each on both `libcounters.so`, with the assumption; the unmutated run
patches no `keep_*` function; all run at `78b2c27`):

| Mutation | What it removes | ARM64 | x86-64 |
|---|---|---|---|
| `bits-first-way` | the join (the bits of the first way in) | `keep_counter_loop` | `keep_counter_loop` |
| `bits-thunk` | the flags' thunk left out | none | `keep_bits_flags` (and a jump of it threaded) |
| `bits-add-same` | any two terms of a sum taken as the same | `keep_counter_sum`, `keep_counter_loop`, `keep_counter_split` | the same |
| `bits-add-terms` | each term of a sum on its own (a rule of precision) | none; `opaque_counter_double` not patched | the same |
| `numbers-made` | a reference from an immediate a number even where its block makes the load base plus it | `keep_counter_made` | `keep_counter_made` |
| `numbers-immediate` | a reference a number though no instruction holds it as an immediate | `keep_counter_disp` | `keep_counter_disp` |
| `numbers-none` | every reference of angr's an address (a rule of precision) | none; `opaque_counter_number` not patched | the same |
| `bits-load-all` | a load of a counter read with all its bits | `keep_counter_far` | `keep_counter_far` (and a jump of `keep_bits_flags` threaded) |
| `check-bits-first-way` | the check's join | `keep_counter_split` | `keep_counter_split` |
| `check-bits-call` | every register kept across a call | `keep_counter_call` | `keep_counter_call` |
| `check-bits-roots` | the roots that a way of the graph also enters know the bits of that way | `keep_counter_rootloop`, `keep_counter_pad`, `keep_counter_next` | `keep_counter_rootloop`, `keep_counter_pad`, `keep_counter_next` |
| `check-entered-values` | a landing pad entered by its ways only, in the check's values | `keep_counter_pad` | `keep_counter_pad` |
| `check-bits-entered` | the same, in the bits | `keep_counter_pad` | `keep_counter_pad` |
| `check-bits-lsda` | a function whose LSDA is not read resumed at no pad | `keep_counter_lsda` | `keep_counter_lsda` |
| `check-bits-inside` | a store past a reference into its block storing what the block computed | `keep_counter_inside`, `keep_counter_lsda`, `keep_counter_within`, `keep_counter_made`, `keep_counter_disp` | the same |
| `check-after-inside-values` | the block after one entered in its middle entered by its ways only, in the check's values | `keep_counter_next` | `keep_counter_next` |
| `check-bits-after-inside` | the same, in the bits (not roots of the bits) | `keep_counter_next` | `keep_counter_next` |
| `check-guard-undecided` | a way taken only where the bits make its guard true | `keep_counter_maybe`, `keep_counter_split`, `keep_counter_sum` | the same |
| `check-unreached-first` | a store that no way reaches left out before a reference into its block | `keep_counter_within` | `keep_counter_within` |
| `check-every-way` | every way taken (a rule of precision) | none; `opaque_counter_side` not patched | the same |
| `check-cut-off` | in a later pass, the code that the patches before cut off scanned as code not analysed (a rule of precision) | none; `opaque_counter_later` not patched | the same |
| `check-cut-off-reached` | the code that the check of the pass before ran left out of the scan even where a block that a way reaches holds it | none | none |

`bits-thunk` changes nothing in ARM64's `libcounters.so`; it gets
`keep_set_flags` of `libedges.so` patched on both instruction sets (in
the run of the other case files, "Mutation tests" below).
A block that a block angr cannot run leads to has no case (TODO: no
case file has such a block; it knows no bit, as a root). Frame slots do
not carry bits (TODO): a counter spilled to the stack in one block and
reloaded in another is any value.

[counters.c](counters.c), run again with this code, gets the same
branches patched in each of its four builds as above, with the same
bits kept (`--assume-private-data`; none without). At `-O2` two of the
six are now proven by the propagation, which knows a counter's parity
past a merge: `half` 0x10800 and `collatz` 0x108d4 on ARM64, `half`
0x16e3 and `collatz` 0x1746 on x86-64.

#### A counter pass on cJSON

To see what the counters bring on a whole library, `counterpass/`
holds an LLVM 18 pass plugin of our own (`CounterBCF.cpp`; it names no
obfuscator) that adds opaque predicates on counters, in the way of the
apps Deoptfuscator was written for. It adds four internal globals
`ctr.0` to `ctr.3` (0, 1, 2 and 3) and a `ctr_sink`, and splits every
block (after its phis, and after the allocas in the entry block) with
one of three updates, chosen by a generator seeded with the function's
name:

- step: `t = ctr0 + 15; ctr1 = t % 128`, a branch on `t % 2 != 0`, then
  `ctr0 = (ctr1 + ctr2) * 2`;
- half: `ctr2 += ctr1 + 1`, a branch on `ctr2 % 2 == 0` or `ctr1 % 2 ==
  0`;
- mix: `ctr3 = ctr1 ^ ctr2`, a branch on its parity.

The side the branch never takes `xor`s 0x5a5a into `ctr_sink` with a
volatile store and goes back to the block's rest. Built into
`clang-18` with `-fpass-plugin` (`clang++-18 -shared -fPIC
$(llvm-config-18 --cxxflags) CounterBCF.cpp -o CounterBCF.so`), the
pass adds 1,104 predicates in cJSON's 112 functions at `-O0` and 1,123
at `-O2`. At `-O2` GlobalOpt removes `ctr.3`, which is only stored.

The results at `-O2` (scored with `evaluate.py --globals
'^ctr\.[0-3]$' --constants`, and in parentheses without
`--constants`: on ARM64 the ground truth then misses an `adrp` of the
counters' page that LLVM hoisted out of the block that loads, and finds
575 predicates instead of 962; on x86-64 both find 875). The runs of
`78b2c27` and the ARM64 one of `f2c4779` run the same code on these
files: `numbers` finds no number in the ARM64 build.

| Build | Code | `--assume-private-data` | Predicates left | Recall | Patched | Threaded | Passes run | Time |
|---|---|---|---|---|---|---|---|---|
| ARM64 | before the known bits (`aa9f3ce`) | yes | 952 of 962 (568 of 575) | 0.0104 (0.0122) | 12 | 4 | 1 | 3,702 s |
| ARM64 | `f2c4779` | yes | 2 of 962 (2 of 575) | 0.9979 (0.9965) | 953 | 119 | 4 | 10,461 s |
| ARM64 | `78b2c27` | no | 934 of 962 (551 of 575) | 0.0291 (0.0417) | 30 | 4 | 2 | 3,569 s |
| x86-64 | before the known bits (`aa9f3ce`) | yes | 870 of 875 | 0.0057 | 7 | 0 | 1 | 3,404 s |
| x86-64 | `78b2c27` | yes | 13 of 875 | 0.9851 | 903 | 97 | 2 | 11,991 s |
| x86-64 | `78b2c27` | no | 853 of 875 | 0.0251 | 25 | 0 | 1 | 3,204 s |

With the assumption, `ctr.0`, `ctr.1` and `ctr.2` keep bit 0 on both
instruction sets (0x40368, 0x40248 and 0x4024c on ARM64, 0x14000,
0x13ee8 and 0x13eec on x86-64); `ctr_sink` is dropped (stored into at
0x1e124 and 0xf9d0, with a value that keeps no bit). Before `numbers`
the x86-64 check dropped `ctr.1` and `ctr.2` (above). Of the branches the
ground truth does not mark (with `--constants`), the propagation
patches 3 on ARM64 and 2 on x86-64, which test a register that the ways
in set to a constant: `mov w5, #1` (`mov ebx, 1`) before the `cbnz`
(`jne`) at 0x1d1a8 (0xe932) in `cJSON_Minify`, `mov w10, #1` (`xor
edx, edx`) before the `cbz` (`je`) at 0x1ea00 (0x109ea) in
`parse_string`, and `mov w9, wzr` before the `tbnz` at 0x1e6b4 in
`parse_string` (in the fourth pass). Without `--constants` the ARM64
ground truth leaves 383 more of the patched predicates unmarked.
The ARM64 output has two conditional branches where the input has
none: selects of cJSON's own conditions (`cset w10, lo` at 0x1c408 in
`cJSON_CreateStringArray`, `cset w10, ne` at 0x1daac in
`cJSON_Compare`) that the threading turned into a branch past the
counters' blocks.

What is left:

- in `cJSON_malloc` and `cJSON_free` (0x1e114 and 0x13d2c on ARM64,
  0xf9c9 and 0x4e09 on x86-64), one predicate each: the functions end
  in a jump through `global_hooks`, a pointer the program writes
  (`cJSON_InitHooks`), whose targets cannot be listed, so every
  instruction of the function may be entered from anywhere;
- on x86-64, eight branches that test a byte (`test sil, sil`) that a
  `setcc` (or `mov sil, 1`) writes on one way in and an `xor` clears on
  the other: cJSON's own `a && b` conditions (get_array_item's loop at
  0x94eb, for one), which the ground truth marks because it follows a
  whole register, whose other bytes hold a counter's value (0x45d7,
  0x94eb, 0x9ac4, 0xd1db, 0xd563, 0xd92a, 0xf4b8, 0xfc78);
- on x86-64, two predicates on a counter's parity that no prover
  decides (`test al, 1` at 0x501d in `cJSON_ParseWithLengthOpts`, `test
  r15b, 1` at 0x82e9 in `print_value`), and a `test dl, dl` at 0xff7e
  in `parse_string` (TODO: read why; in 0x501d's block `eax ^ edi` is
  odd for every value the counters keep, `ctr.2` being even, computed
  over five blocks with a signed remainder by 128 in a `cmovns`).

The conditional selects that the ground truth marks (395 of 426 on
ARM64, 374 of 374 on x86-64) are left: they compute the counters'
signed remainders by 128 (`csneg`, `cmovns`), whose values are not
constant, and are no predicates.

Without the assumption the code of `78b2c27` still patches 28 (ARM64)
and 22 (x86-64) predicates, more than the code before with it: LLVM
keeps a counter that a function stored in a register for the next
update in the same function, and the propagation knows that register's
bits across blocks (`tbnz w26, #0` at 0x14674 in `parse_value`: w26,
kept across a call to `strncmp`, is the remainder by 128 of `w23 + 15`,
where w23 is twice a sum, the value that an update in a block before
stored into `ctr.0`).

At `-O0` (code `78b2c27`; the ground truth finds the pass's 1,104
predicates, with and without `--constants`):

| Build | `--assume-private-data` | Predicates left | Recall | Patched | Threaded | Passes run | Time |
|---|---|---|---|---|---|---|---|
| ARM64 | yes | 0 of 1,104 | 1.0 | 1,106 | 2 | 2 | 3,020 s |
| ARM64 | no | 1,104 of 1,104 | 0.0 | 2 | 2 | 2 | 3,012 s |
| x86-64 | yes | 79 of 1,104 | 0.9284 | 1,027 | 1 | 2 | 2,411 s |
| x86-64 | no | 1,104 of 1,104 | 0.0 | 2 | 1 | 2 | 1,441 s |

Each run also patches the branches of `deregister_tm_clones` and
`register_tm_clones`, as every build does. With the assumption all four
counters keep bit 0 (`ctr.3` too, which GlobalOpt does not remove at
`-O0`: `ctr.1 ^ ctr.2` is odd, as its 3 is), and the path prover proves
the predicates (1,104 on ARM64, 1,025 on x86-64): at `-O0` each update
loads its counters and stores them back in its own block, so a path
needs only the bits they keep. Without it none is proven: no counter
stays in a register from one update to the next. On x86-64, 79 are
left, all in the eight functions that take an address in their frame
(`lea rdi, [rbp - 0x60]`; no other function has a `lea` from `rbp`):

- 42 in `parse_string`, whose `switch` on an escaped character jumps
  through a table (`jmp rax` at 0x141d6) with an index it loads again
  from a frame slot after the bound check: its targets are not listed,
  so nothing in the function is proven (ARM64 lists them);
- 37 `step` updates, which store `t` into a frame slot and load it again
  for `t % 2`, in `cJSON_ParseWithLengthOpts`, `print`, `print_number`,
  `parse_number`, `cJSON_Minify`, `cJSON_PrintBuffered` and
  `cJSON_PrintPreallocated`. The 12 other `step` updates of these
  functions are proven, and so are the other 307 `step` updates and
  every `half` and `mix` update, which load nothing back from the frame.

A frame may change once an address in it leaves the function (ENTRY),
and a load from it then reads any value, which would explain both
(TODO: confirm with `check-branch` on 0x583c and on the table's jump).

### Parity before the solver (measured, not used)

The pass decides its branches by evaluating parities, not with a
solver, and a parity can decide some conditions faster. `parity.py`
evaluates a condition over the low K bits of its variables (K = 1, the
parity; a truth table over every assignment of those bits at once, at
most 12 bits), and decides it when those bits alone decide it for every
assignment: the low bits of a sum, a difference, a product and of the
bitwise operations come from the low bits of their operands only, and
an `and` with a known 0 is 0. On 10,000 random conditions of 8-bit
values (`parity.py 10000 11`) it decided 2,688, none wrongly against
Z3, in 0.70 s, where Z3 took 0.74 s on the same 2,688.
`parity_shadow.py` runs `deobfuscate-so` with the evaluator beside every
satisfiability query of the provers (the solver's answer is used):

| File | Queries | Decided by parity | Z3 on those | Z3 on all | Parity | Run |
|---|---|---|---|---|---|---|
| `ollvm-bcf.O0.aarch64.so` | 199 | 35 | 0.02 s | 0.19 s | 0.07 s | 11.9 s |
| `hikari-bcf.O0.x86_64.so` | 284 | 16 | 0.02 s | 1.45 s | 1.69 s | 17.4 s |
| `hikari-all.O0.aarch64.so` | 521 | 7 | 0.01 s | 0.38 s | 0.01 s | 54.7 s |
| `ollvm-all.O2.x86_64.so` | 9,021 | 276 | 0.18 s | 42.7 s | 6.6 s | 220.2 s |
| `pluto-all.O0.aarch64.so` | 4,574 | 1,424 | 2.33 s | 11.4 s | 63.4 s | 529.6 s |

(each without the assumption; the time of the queries of `may_hold`,
which are nearly all of them; in `pluto-all.O0.aarch64.so` 6 of the
1,424 needed the path's constraints too). No answer disagreed with the
solver's, and no query out of time (3 in `ollvm-all.O2.x86_64.so`) was
one that parity decides. The queries parity decides are the ones the
solver answers fastest, and the solver is a small part of a run: on
`hikari-all.O0.aarch64.so` under `cProfile` (127.5 s), `may_hold` took
0.44 s and the solutions of the threading 7.55 s, where angr's stepping
of blocks took about 68 s and the graph about 35 s. So the evaluator is
not used; what Deoptfuscator's analysis brings to native code is the
invariant over every store, above, not a faster solver.

## Mutation tests

[mutate.py](mutate.py) removes one rule of the code at a time, in memory
(by replacing the text of a module), and runs `deobfuscate-so` on the
four case libraries of both instruction sets (`libfold.so`, `libstack.so`,
`libjumps.so`, `libselect.so`: eight files). A rule is covered when a
`keep_*` branch or select gets patched without it. 72 mutations and an
unmutated control make 73 runs of each of the eight files, 584 runs, two
at a time in 45 minutes at `44ca3d3` (the prover's decisions are those of
`6d9b972`; the commits after it only add fields to the report), while
two other runs of the prover shared the machine's four cores. The control
patched no `keep_*` function, and its `fold_*` and `opaque_*` patches
(6, 8, 3 and 22 on ARM64; 11, 8, 4 and 29 on x86-64, in the order above)
are the baseline of the others.

| | ARM64 | x86-64 |
|---|---|---|
| a `keep_*` branch or select is patched without the rule | 51 | 61 |
| `opaque_*` patches are lost, no `keep_*` patched (rules of precision) | 3 | 3 |
| no effect | 18 | 8 |

The three rules of precision are the bound of a merged slot
(`stack-slotphi-no-bound`), a way into the slot that is no address in the
frame (`stack-slotphi-plain-way`) and the bound of a load through such an
address (`stack-load-no-bound`): each loses its own `opaque_stack_ptr_slot_*`
case (2, 1 and 1 patches of the 8 of `libstack.so`) on both instruction
sets, and none makes the prover patch more.

The mutations with no effect are the ones the header of `mutate.py`
expects to have none, and they are the same ones in this run:

- ARM64 (18): 12 about what only x86-64 has (a division that traps,
  writes of part of a register, the flags as separate bits, `al` read by
  a call: `trap-allowed`, `partial-*`, `narrow-*`, `proto-no-al`,
  `cond-reads-zf`, `carry-passes-any`, `inc-writes-cf`,
  `thunk-other-ignored`, `call-reads-ah`); `jump-trust-angr`, as angr
  resolves none of the jumps of the cases; and five that have no effect on
  either instruction set: `proto-no-vector` and the four stack rules that
  need a block entered from an unknown state or from another frame
  (`stack-other-roots`, `stack-unknown-edge`, `stack-made-here`,
  `stack-bound-other-frame`).
- x86-64 (8): those five, and three about what angr does not decode there
  (`tail-at-angr-function`, `jump-last-build-drops`, `jump-one-pass`).

That is a statement about the cases, not about the rules: for these 18 and
8 mutations no case of the repository fails if the rule goes. Two of the
mutations had gone stale when `6d9b972` changed the code they replace
(`stack-fphi-slots`, `stack-unknown-edge`: the run stopped with "the code
to mutate is not there"); `796839e` updates them, and both were run again.

The mutations added since were run on the case files they are about, not
on all eight:

- The fold in a file loaded anywhere (`8e92fd1`), on both `libfold.so`:
  each of `fold-abs-entry`, `fold-entries-join` and `fold-entries-call`
  gets its `keep_*` case patched on both instruction sets, and
  `fold-abs-pic`, `fold-abs-imm` and `fold-abs-disp` on x86-64 (ARM64
  has no such immediate for the fold to follow).
- The threading past stores into the frame (`df60836`), on both
  `libdeflat.so`: each `thread-store-*` and `thread-slot-*` mutation
  gets a `keep_thread_*` jump threaded on both instruction sets, but
  `thread-slot-edges` (after a system call the propagation prover has
  the frame as escaped, so the edge is never what keeps a byte live;
  `keep_thread_slot_syscall` is threaded without `slots_dead` as a
  whole); the other `thread-*` mutations, run again on x86-64, each
  still get theirs. `red-zone` gets two `keep_thread_*` jumps threaded
  and five `keep_stack_*` branches patched; `red-zone-edge` gets
  `keep_stack_red_zone_edge` patched. On ARM64 neither has an effect.
- The x86-64 stack cases that had to have a slot below the stack pointer
  now put it past the red zone; the 33 `stack-*` mutations were run
  again on that file: 26 get a `keep_stack_*` branch patched, the 3 rules
  of precision above lose their `opaque_*` patches, and the 4 that need a
  block entered from an unknown state or from another frame have no
  effect, as before.
- The assumption on standard C functions (`--assume-libc-pointers`), on
  both `libassume.so`, run with it: on both instruction sets
  `libc-copies` gets `keep_libc_copies` and `keep_libc_stack_copy`
  patched, `libc-drop-derived` `keep_libc_pointer_slot`,
  `libc-keep-derived` `keep_libc_pointer_written` (and
  `keep_libc_pointer_slot`, the right way), `libc-keep-slots` both and
  `keep_libc_written`, `libc-returns` `keep_libc_returns`,
  `libc-stack-args` `keep_libc_stack_copy`, `libc-keeps`
  `keep_libc_strtok` and `libc-makes` `keep_libc_strtol`, and
  `thread-slot-passed` gets `keep_thread_libc_passed` threaded; the
  unmutated run patches only `opaque_libc_passed` and threads only
  `opaque_libc_deflat`. Without the assumption it patches and threads
  nothing in that file.
- The store after a division that cannot trap, with the passes ("One
  small function"): `thread-slot-trap` gets `keep_thread_slot_trap`
  patched and its jump threaded on x86-64, and has no effect on ARM64
  (no division traps there) or on either `libstack.so`. `stack-made-here`,
  run again on the same four files, still has none. The other mutations
  were not run again with the passes (TODO). `mutate.py` leaves out the
  branches of `LATER_BRANCHES` (`tests/test_native.py`), which a later
  pass proves in every run.
- The entries of private tables and the code addresses that relocations
  write (`--assume-private-tables`), on the `libtables.so`,
  `libtables_pads.so` and `libjumps.so` of both instruction sets:
  `tab-entries` gets `keep_table_entry_call` patched,
  `tab-target-reloc` `keep_table_entry_reloc`, `tab-target-xref`
  `keep_table_entry_adr`, `tab-target-made`
  `keep_table_entry_unanalysed`, `tab-target-jump`
  `keep_table_entry_branch`, `tab-target-pads` `keep_table_entry_pad`,
  and `jump-reloc-roots` `keep_table_entry_branch`, `_call`, `_reloc`
  and `_unanalysed` (`libtables.so`) and `keep_jump_reloc_target`
  (`libjumps.so`), on both. `tab-scan-arm` gets `keep_table_hidden`
  patched and threaded on ARM64 and `tab-scan-x86` on x86-64; neither
  has an effect on the other. `tab-quiet-ignored` is a rule of
  precision: without it the `opaque_*` patches of `libtables.so` go from
  7 to 6 on ARM64 and to 5 on x86-64, and no `keep_*` is patched.
- The cases of listed jumps, and the targets kept when only roots go
  away, on the `libjumps.so`, `libindirect.so` and `libtables.so` of
  both instruction sets: `jump-cases-stale-roots` and
  `jump-roots-clear-cache` have no effect on any of them. Both rules are
  of precision, and no case file shows them yet (TODO): without the
  first, Arkari's indirect branches at `-O2` on x86-64 keep their jump
  (measured on that build); computing every target again, in place of
  the second, lost 115 of the 1,155 patches of cJSON's x86-64 build in a
  trial.
- Private data (`--assume-private-data`) and what the file fixes about
  memory, on the `libdata.so`, `data_exec` and `libcounters.so` of both
  instruction sets, with the assumption. The unmutated run patches no
  `keep_*` branch: 4 `opaque_*` branches in each `libdata.so`, 1 in each
  `data_exec`, and in each `libcounters.so` the twelve of the table
  above and the jump of `opaque_counter_later` threaded (13).
  Each rule of the counters shows on both `libcounters.so` (run again
  with the numbers' cases, at `78b2c27`): `counter-all-bits` (every bit
  kept, without the solver) gets 21 of the 22 `keep_counter_*` cases patched
  (all but `keep_counter_loop`, whose register changes round a loop),
  `counter-byte-offset` (each byte of a store taken from its value's
  first) `keep_counter_wide`, `counter-loads-any` (a load from outside
  the objects reads the file's bits) `keep_counter_exported`,
  `counter-init-zero` (the file's bits taken as 0) `keep_counter_init`
  (and `opaque_counter_chain` is no longer patched), `counter-settle`
  (the graph not settled again with the bits kept) and
  `counter-reads-all` (a byte that keeps some bits read as the file
  holds it) `keep_counter_far`, `_high`, `_init`, `_twice` and `_wide`,
  and `counter-one-symbol` (one symbol for every load of a byte)
  `keep_counter_twice`. `data-store-slots` (a store into an object not
  counted) gets the same 21 patched, `data-exported`
  `keep_counter_exported`, `rom-writable` `keep_counter_twice`
  (writable bytes read as one symbol), and `memory-any` and
  `jump-table-writable` the 16 whose counter is dropped
  (`keep_counter_call`, `_chain`, `_disp`, `_exported`, `_inside`,
  `_lsda`, `_made`, `_maybe`, `_next`, `_odd`, `_pad`, `_rootloop`,
  `_split`, `_sum`, `_unknown` and `_within`). On x86-64 `counter-all-bits`,
  `data-store-slots`, `counter-byte-offset` and `counter-settle` also
  thread a jump of `keep_bits_flags`. `data-relocated`, `data-pic`,
  `written-runtime`, `written-copy` and `rom-address` change neither
  `libcounters.so`. The rules of the known bits and of the check of the
  stores are in the table of "Known bits across blocks".
  On `libdata.so` and `data_exec`, run before the cut-off and the sums
  (at `9ed5baf`): `counter-all-bits`, `counter-settle`,
  `counter-reads-all` and `data-store-slots` get `keep_data_store`
  patched in both `libdata.so`, `data-exported` `keep_data_exported`,
  `data-relocated` `keep_data_reloc` and `keep_data_dynamic` (and
  `keep_data_pltgot` on ARM64), `written-runtime` `keep_data_dynamic`
  (and `keep_data_pltgot` on ARM64: on x86-64 the words at DT_PLTGOT are
  in writable memory), `data-pic` `keep_data_index`, `keep_data_reloc`
  and `keep_data_store` in both `data_exec`, and `written-copy`
  `keep_data_copy`. `memory-any` gets `keep_data_copy`, `_exported`,
  `_index`, `_reloc` and `_store` patched in both `data_exec`, and
  `keep_data_dynamic`, `_exported`, `_index`, `_passed`, `_pltgot` and
  `_reloc` in both `libdata.so`; `jump-table-writable` gets
  `keep_data_exported`, `_index`, `_reloc` and `_store` in both
  `data_exec`, and `keep_data_exported`, `_index` and `_passed` in both
  `libdata.so`. These two do not get `keep_data_store` patched in
  `libdata.so`: its object keeps two of its bytes, and
  `StaticMemory.constant` turns away a load of bytes that keep only some
  bits before the rules the two mutations remove (the counter mutations
  above show that object). The other mutations change none of these
  four files. With the current code, the unmutated run, `check-cut-off`,
  `check-cut-off-reached`, `bits-add-same` and `bits-add-terms` patch
  the same branches of the four as above and no `keep_*` one.
- The same mutations on the other 44 case files (`libpaths.so`,
  `libdeflat.so`, `libedges.so`, `libindirect.so`, `libbase.so`,
  `libtimeout.so`, `libassume.so`, `libfold.so`, `libjumps.so`,
  `libselect.so`, `libstack.so` and the 11 `libtables*.so`, on each
  instruction set), at `9ed5baf`: those of what the file fixes about
  memory and of the propagation's bits on all 44, those of private data,
  of the counters and of the check's bits on the 22 `libtables*.so` (run
  with the assumption on private tables). The unmutated run patches no
  `keep_*` function in any of them. `bits-first-way` gets 23 `keep_*`
  functions of `libdeflat.so` patched or threaded on ARM64 and 24 on
  x86-64 (among them `keep_thread_live`, `keep_fork_dead` and
  `keep_root_later`: a state register's bits taken from the first way
  into a dispatcher), `keep_edges_late`, `keep_edges_same_target`,
  `keep_set_both_exits`, `keep_set_bound`, `keep_set_union` and
  `keep_set_unknown` in both `libedges.so`, `keep_jump_mid_block`,
  `keep_jump_table_chain`, `_deep` and `_split` in both `libjumps.so`,
  and `keep_select_one_way` in both `libselect.so`; `bits-thunk` gets
  `keep_set_flags` (`libedges.so`) on both. `memory-any` gets
  `keep_rom_other` and `keep_rom_writable` (`libedges.so`) and
  `keep_select_after_jump` (`libselect.so`) on both,
  `keep_jump_table_writable` (`libjumps.so`) on both and
  `keep_jump_into_block` on ARM64, and threads
  `keep_jump_to_code_after_return` (`libfold.so`) on ARM64; with it
  every `libtables*.so` loses all its patches (the tables are no longer
  read). `jump-table-writable` gets the same `libjumps.so`, `libselect.so`
  and `libfold.so` functions. `rom-address` gets `keep_rom_other` and
  `rom-writable` `keep_rom_writable` (`libedges.so`) on both.
  `written-copy`, `written-runtime`, `bits-load-all` and the mutations of
  private data, of the counters and of the check change none of these
  files (the check's twelve were run on the 22 `libtables*.so` only).
  With the current code (`f2c4779`), the unmutated run, `bits-add-same`
  and `bits-add-terms` were run on all 44, and `check-cut-off` and
  `check-cut-off-reached` on the 22 `libtables*.so`. The unmutated run
  patches no `keep_*` function. `bits-add-same` threads
  `keep_flat_relation_merge` of `libdeflat.so` on both instruction sets
  (57 patches and threads where the unmutated run has 55 on ARM64, 62
  for 59 on x86-64): two different terms of a sum taken as one. The
  other three change no file: each has the unmutated run's count of
  patches in every one of them.

The full chain (`mutate.py`: 194 mutations then, without the two
above; 22 case files on each instruction set, `libpaths.so`,
`libdeflat.so`, `libedges.so`, `libindirect.so`, `libbase.so`,
`libtimeout.so`, `libassume.so` and the 11 `libtables*.so` with the four
above) was started again with the current code but its last change (the
cases of listed jumps and the targets kept) and stopped for lack of
time: the unmutated control
patched no `keep_*` function in any of the 44 files; the 17 mutations
that finished on both instruction sets (the `plt-*`, `fold-*` and
`callee-*` ones, `no-call-reads`, `no-ret-reads`, `any-load`,
`kill-at-call`, `store-allowed`, `flags-ignored`) each got a `keep_*`
case patched on both, but `fold-abs-pic` and `fold-abs-imm` on ARM64 (no
effect on any of the 22 files, as before), and `fold-abs-disp`, which
finished on x86-64 only, did there. The other mutations were not run
again with that code, nor any with the current code (TODO).

The 22 mutations of indirect jumps and returns (`jump-*`, `return-*`,
`tail-at-angr-function`, `branch-in-unprovable`, `select-in-unprovable`)
were run again after the CFG was built again while targets grow, on the
22 case files of each instruction set, each until a case caught it
(`libjumps.so` first). Each got a `keep_*` case patched on both
instruction sets, but:

- `jump-last-build-drops` is caught by the new `keep_jump_into_literal`
  (ARM64) and `keep_jump_mid_insn` (x86-64); the chain of
  `keep_jump_table_deep`, which showed it before on ARM64, is now listed.
- `jump-one-pass` had changed nothing since `c9e92d0`, which checks the
  jumps the propagation listed in the loop as well; it now takes out both
  checks, and gets `keep_jump_table_chain` patched on ARM64. On x86-64 no
  `keep_*` is patched; `libindirect.so` loses an `opaque_*` patch (3 to
  2) and `libtables.so` two (7 to 5).
- `jump-trust-angr`: on ARM64 only `libtables.so`, where angr resolves
  some of the jumps, gets `keep_*` cases patched (26 `keep_table_*`).
- `tail-at-angr-function`: ARM64 only (`keep_jump_to_code_after_return`,
  `libfold.so`), as the header of `mutate.py` expects.
- `return-store-ignored`, `return-tail-ignored` and `return-fold` on
  ARM64, and `return-ret-ignored` and `return-plt-ignored` on x86-64, have
  no effect, as the header of `mutate.py` expects.
- `jump-cases-stale-roots` and `jump-roots-clear-cache` have no effect
  on any of the 44 files (rules of precision, above).
- `jump-resolve-early` did not end on x86-64's `libindirect.so`: with
  this code it ran for more than 45 minutes and was killed for lack of
  memory, with `c9e92d0`'s it was stopped after 13 minutes, past 2 GB.
  Without the check in the loop, the
  flag of roots found fewer that an earlier check set stays set, and the
  loop can propagate again without end. The mutation now clears the flag;
  so changed, it ends in 11 s there and has no effect on any of the 44
  files: a rule of precision that no case file shows yet (TODO).
- `jump-targets-grow` had never run: the code it replaces had changed
  in `c9e92d0`, the commit that added it (a run stopped with "the code to
  mutate is not there"). Updated, it has no effect on any of the 44
  files: a rule of precision that no case file shows yet (TODO).

Once jumps could be rewritten where their walk forks (CHANGELOG), the
mutations of the threading were run again on `libdeflat.so` (34 on
both instruction sets: the `thread-*`, `fork-*` and `rel-*` ones and
`platform-free`; `red-zone` and `red-zone-edge` on x86-64), with an
unmutated control, the 4
`ind-*` ones on `libindirect.so`, `thread-slot-freed-*` on
`libdeflat.so`, `edges-*` on `libedges.so`, `thread-slot-passed` on
`libassume.so` (with its assumption), the liveness mutations whose code
changed (`no-ret-reads`, `no-call-reads`, `callee-*`, `plt-*`,
`kill-at-call`) on `libfold.so`, and those of `arch.py` (flags and
prototypes) on the x86-64 `libfold.so`. The controls patch no `keep_*`
function. Each mutation gets a `keep_*` case patched, or a jump of one
threaded beyond those the test checks by hand, on both instruction
sets, but those the header of `mutate.py` expects to have no effect on
one of them (`fork-padding-entered` on ARM64, `platform-free` on
x86-64, `thread-slot-trap` and
`thread-slot-freed-red-zone` on ARM64) and `thread-slot-edges`, which
has none on either, as before. Two had no effect at first:
`fork-dead-known`, as the forks of a function wait for a pass that
threads nothing else in it, so `keep_fork_dead` no longer had a jump
threaded and a fork in the same pass (it now has two forks, which
still share a pass), and `fork-padding-entered` on x86-64, as
`rewrite_fork` checks all of its room for ways in again (the mutation
now takes the padding out of both checks). `red-zone-edge` is caught by
`libstack.so` (x86-64), not by `libdeflat.so`.

On x86-64 a branch proven constant is nops and then a jump, and the
threading first looked for that jump at the branch's address, where the
nops now are: it was threaded only by the next pass, where the branch it
passes is a jump and decides nothing. cJSON's x86-64 build showed it (7
of its jumps went less far, 3 of them to a block of a compare and a
jump that is no longer reached with the fix), and
`opaque_patched_jump` in `cases/deflat_x86_64.S` fails without the fix.
The x86-64 runs of the mutations above on `libdeflat.so`,
`libindirect.so` and `libedges.so` (with their controls) were then run
again: each of the 43 gets the same `keep_*` functions as before, and the
x86-64 builds of `cases/flat.c` have the same conditional branches (two
have fewer instructions: Arkari's and Hikari's flattening at `-O0`, 81 to
71 and 66 to 63).

Once the propagation kept sets of values (CHANGELOG), all 216 mutations
were run on `libedges.so` of both instruction sets, which has the cases
of the sets. The unmutated control patches no `keep_*` function and
both `opaque_*` branches, and every mutation keeps both. The same 10
get a `keep_*` case patched, or a jump of one threaded, on both
instruction sets: the six new ones (`set-first`, `set-truncate`,
`set-unknown`, `set-one-guard` and `thunk-sets`, each by its case, and
`paths-one-exit` by `keep_set_both_exits`), `edges-unsure` and
`edges-same-target` as before, `thread-store-known` and
`ind-any-branch`. Two of the new ones had to change before a case
showed them. `set-one-guard` had no effect at first: the block that
ends with the branch to the next instruction first runs with w8 = 1,
before its other way in reaches it, and passes 1 on then, so a guard
that drops 1 lost nothing; the case now compares w8 with 2, the value
that comes later. A first `set-first` took the latest way's set alone,
which does not settle in `opaque_set_loop` (the set at the loop's head
goes from {1} to {2} and back), and it was stopped; it now keeps the
first way's. The other mutations were not run again on the other case
files with the sets (TODO); the test, which runs every case file, patches
no `keep_*` branch.

With the walks on the graph's blocks and the roots of a pass kept in the
next (CHANGELOG), the mutations those changes may bear on were run
again, on both instruction sets, on the case files that showed them,
each file with an unmutated control: the 35 of `deflat.py`, the 3 of
`relations.py`, `thread-slot-freed-*`, `tail-at-angr-function`,
`no-ret-reads` and the new `roots-before` on `libdeflat.so` (and
`red-zone` on x86-64's), the 4 `ind-*` on `libindirect.so`, the 17 of
indirect jumps and returns in `bcf.py` on `libjumps.so`, the sets',
`paths-one-exit` and `edges-*` on `libedges.so`, `thread-slot-passed`
on `libassume.so` (with its assumption), `tail-at-angr-function` on
ARM64's `libfold.so`, `select-in-unprovable` on `libselect.so` and
`red-zone-edge` on x86-64's `libstack.so`. The controls patch no
`keep_*` function. `roots-before` gets `keep_root_later` patched on
both instruction sets, and every other mutation gets a `keep_*` case
patched, or a jump of one threaded beyond those the test checks by hand,
on the file and instruction set where it did before; those with no
effect are the ones above: `thread-slot-edges` on both,
`fork-padding-entered`, `thread-slot-trap`, `thread-slot-freed-red-zone`,
`return-tail-ignored` and `return-fold` on ARM64, `platform-free`,
`return-plt-ignored` and `jump-one-pass` on x86-64, and
`jump-resolve-early`, `jump-targets-grow`, `jump-cases-stale-roots` and
`jump-roots-clear-cache` on both (rules of precision). Without the cut
of VEX's block at the graph's, `opaque_flat_merged` on ARM64 gets one
jump threaded instead of three (the test fails); it is a rule of
precision, so no mutation shows it.

With a load of bytes the program cannot write as one symbol, the bound
in the liveness of frame bytes and walks of up to 256 blocks
(CHANGELOG), the mutations those changes may bear on were run again on
both instruction sets, each file with an unmutated control: the
threading's (`thread-*`, `red-zone*`, `read-*`, `same-*`, `fork-*`,
`rel-*`, `roots-before`, `platform-free` and the new `rom-*`,
`thread-slot-bound` and `thread-slot-bound-size`) on `libdeflat.so`;
`edges-*`, `set-*`, `thunk-sets`, `paths-one-exit` and `rom-*` on
`libedges.so`; `ind-*` on `libindirect.so`; `base-zero` on
`libbase.so`; `written-*`, `memory-any` and `data-*` on `libdata.so`
and `data_exec` (with the assumption); `jump-*` and `return-*` on
`libjumps.so`; and `stack-*` and `paths-*` on `libstack.so` and
`libpaths.so`. The controls patch no `keep_*` function. On both
instruction sets `rom-writable` gets `keep_rom_writable` patched and
`rom-address` `keep_rom_other`, and `thread-slot-bound` and
`thread-slot-bound-size` get the jump of `keep_thread_slot_bound`
threaded; every other mutation gets what it got before. Those with no
effect are the ones with none before: `red-zone`, `red-zone-edge`,
`thread-slot-freed-red-zone`, `read-guard`, `thread-slot-trap` and
`fork-padding-entered` on ARM64's `libdeflat.so`, `platform-free` and
`red-zone-edge` on x86-64's (the latter shows on `libstack.so`), and
`thread-slot-edges` and `thread-slot-passed` on both (the latter shows
on `libassume.so` with its assumption, where it was not run again).
`load-address-stale`
no longer showed on `libjumps.so`: its case, `keep_jump_stale_load`,
reads a read-only table, whose load is now one symbol. The new
`keep_data_stale_load` reads private data instead, and with
`--assume-private-data` the mutation gets it patched on both
instruction sets.

With copies of the loads that may fault in the new code of a jump
(CHANGELOG), the mutations of the threading were run again on
`libdeflat.so` of both instruction sets (the new `copy-address` and
`copy-side`, `thread-*` but `thread-slot-freed-*`, `read-*`, `same-*`,
`fork-*`, `red-zone*`, `rom-*`, `ind-*`, `roots-before` and
`platform-free`; not the `rel-*` ones), the `ind-*` ones on
`libindirect.so` and the `rom-*` ones on `libedges.so`, each file with
an unmutated control. The controls patch no `keep_*` function.
`copy-address` gets the jump of `keep_thread_copy_address` threaded
(and those of `keep_thread_load`, and on ARM64 `keep_thread_load_above`,
`_below_sp` and `_constant`, whose loads it then copies from another
address), and `copy-side` that of `keep_thread_copy_side`;
every other mutation gets a `keep_*` case patched, or a jump of one
threaded beyond those the test checks by hand, on the file where it did
before, but those with none before: `thread-slot-edges` and
`thread-slot-passed` on both, `read-guard`, `thread-slot-trap`,
`fork-padding-entered`, `red-zone` and `red-zone-edge` on ARM64's
`libdeflat.so`, `platform-free` and `red-zone-edge` on x86-64's, and on
`libdeflat.so` the `rom-*` ones (they show on `libedges.so`),
`ind-drop-faulting` and, on x86-64, `ind-stores-ignored` (none either
on the code before the copies; they show on `libindirect.so`). The
`copy-*`, `ind-*` and `rom-*` ones and the controls were run on the
code with the first two limits of time of the CHANGELOG, the others on
the code before them, none on the code with the last (`thread()`
walks again only after a load stopped it): they turn away only
candidates that are never found the same and walks that go the same
way as one before.

## Reproduce

```sh
pip install -e '.[native]'
python3 experiments/native_bcf/groundtruth.py tests/fixtures/native/cjson/libcjson.bcf.so
deoptfuscator deobfuscate-so tests/fixtures/native/cjson/libcjson.bcf.so -o /tmp/out.so
python3 experiments/native_bcf/evaluate.py \
    tests/fixtures/native/cjson/libcjson.bcf.so /tmp/out.so /tmp/out.report.json
```

For x86-64, use `tests/fixtures/native/cjson/x86_64/libcjson.bcf.so`.
The libraries and the harder variants are built by `build_more.sh`
(`--fetch` first, with the network; then offline; run
`scripts/make_native_fixtures.sh --fetch` before, as it builds the
plugins); the objects are in `build/native-more/`. Each is run with
`deoptfuscator deobfuscate-so` and scored with `evaluate.py` as above (the
ground truth is for the obfuscated builds only).

The mutation tests (`mutate.py`, see above) run on the case libraries
of both instruction sets (`LIBS` in `mutate.py`; ten when the full run
above took 45 minutes with two at a time). With no argument they run one
after the other. One
mutation on one library can be run alone:
`mutate.py --one NAME LIB OUT.so`.

The builds of one function under every obfuscation (above):
`build_variants.sh` (after `scripts/make_native_fixtures.sh --fetch`,
which fetches the plugins' source; it builds the Pluto, Hikari and Arkari
plugins it needs), then `variants.py -j 3`, or `variants.py --table` to
print the table again from `build/native-variants/results/`. With
`--assume-private-tables`, `--assume-private-data` or both, the results
go to `results-tables/`, `results-data/` or `results-tables-data/`; put
the directory before `--only`, which takes every word after it.

The counters in C (above): build `counters.c` with the commands in its
header, then run `deoptfuscator deobfuscate-so --assume-private-data`
on each. The counter pass on cJSON (above): build `CounterBCF.so` with
the command in `counterpass/CounterBCF.cpp`, build cJSON with
`clang-18 --target=aarch64-linux-gnu` (or `x86_64-linux-gnu`) `-fPIC
-shared -fuse-ld=lld -O0` (or `-O2`) `-fpass-plugin=CounterBCF.so`, and
score the output of `deobfuscate-so --assume-private-data` with
`evaluate.py ... --globals '^ctr\.[0-3]$'`. The parity evaluator: `parity.py N SEED` checks it on N random
conditions against Z3, and `parity_shadow.py FILE OUT [JSON]` runs
`deobfuscate-so` on FILE with it beside the solver.

The Pluto and Hikari builds are not fixtures yet. Build the plugins from
the same checkout as `scripts/make_native_fixtures.sh` does, add
`-include queue` for Pluto, and use the policies in the table above.
