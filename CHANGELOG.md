# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Added
- Native libraries (research prototype): `deoptfuscator deobfuscate-so` and the
  MCP tool `deobfuscate_so` remove O-LLVM-style bogus control flow from
  ARM64 ELF files (`src/deopt/native/`). A conditional branch is patched
  to `b` or `nop` only when angr proves, from a state that assumes nothing
  about registers or memory, that it goes one way on every path; the
  report lists every branch with its proof or the reason it was kept, and
  the assumptions. On cJSON with bogus control flow on every block, 1,008
  of 1,901 conditional branches are patched and no junk block stays
  reachable. Needs the new `[native]` extra (angr).
- deobfuscate-so folds branches whose sides differ only in registers
  nothing reads afterwards (`src/deopt/native/liveness.py`), such as the
  `y < 10` half of O-LLVM's predicate once the other half is proven. On
  the cJSON fixture, conditional branches left go from 778 to 562.
  Liveness comes from VEX: capstone's `regs_access()` is wrong for `cmp`.
  The report lists two more assumptions (AAPCS64 register use at calls and
  returns, GOT loads do not fault). `tests/fixtures/native/cases/fold.S`
  has a soundness case for each rule.
- deobfuscate-so supports x86-64 ELF files (not 32-bit x86). What depends
  on the instruction set is in `src/deopt/native/arch.py`: branches and
  their patches (a `jcc` becomes a `jmp` of the same length or nops),
  instructions that only write registers, and the calling convention
  (System V AMD64 ABI). angr's gap scans are off on x86-64, as they decode
  from the middle of instructions; a block that overlaps another is not
  patched (a new assumption in the report). On cJSON with bogus control
  flow, x86-64 conditional branches go from 1,841 to 687, and 86.5% of the
  obfuscator's branches are removed; 12 junk blocks stay reachable, as the
  junk computation writes argument and return registers that calls
  through function pointers and returns may read. Fixtures in
  `tests/fixtures/native/*/x86_64/` and `cases/fold_x86_64.S`.
- deobfuscate-so reads the library's own definition at a PLT call to it
  for x8 (ARM64) or al (x86-64), and gives calls to standard C library
  functions their C11 prototype (`src/deopt/native/libc.py`): they read
  only their arguments. The report lists both as assumptions. On the ARM64
  cJSON fixture, 1 of the obfuscator's 1,275 branches is left (99.9%
  removed; 557 conditional branches); on a Pluto build, 9 of 2,334.
- deobfuscate-so follows stack slots in the propagation prover
  (`src/deopt/native/stack.py`): a value that a function stores in its
  own frame, at a known offset from the stack pointer at its start, keeps
  its expression when loaded again. That holds only while no address in
  the frame leaves the function's registers and slots (stored elsewhere,
  or passed to a call); slots are dropped below the stack pointer (a
  signal handler may write there), at calls, and at stores at an unknown
  offset in the frame. The report lists the new assumption.
  `tests/fixtures/native/cases/stack.S` and `stack_x86_64.S` have a
  soundness case for each rule, and `mutate.py` removes each rule in turn.
  On the cJSON fixtures, 4 more x86-64 branches are patched (683
  conditional branches left) and none more on ARM64; on a Pluto build, 5
  more. The ground truth follows stack slots too.
- deobfuscate-so follows registers byte by byte, and the x86-64 flags one
  by one, in the liveness of the dead-computation fold
  (`src/deopt/native/liveness.py`, `Arch.flag_effects`). A write of part
  of a register (`setb cl`) no longer counts as a read of the rest, a get
  that VEX narrows (`64to8`) reads only the bytes it keeps, a condition
  reads only the flags it tests, and `inc` and `dec` keep CF. x86-64 calls
  read al, as the calling convention assumption already said, not all of
  rax. On the x86-64 cJSON fixture, 9 more of the obfuscator's branches
  are removed (170 of 1,347 left, 674 conditional branches); the ARM64
  builds get the same patches as before. `cases/fold_x86_64.S` has three
  more folding cases and four more `keep_*` cases, and `mutate.py` a
  mutation for each new rule.
- deobfuscate-so checks every indirect jump outside the PLT
  (`src/deopt/native/jumps.py`). angr's targets are a hint: the path prover
  lists where each jump goes (a constant, an entry of a table in memory the
  program cannot write when the guards on every path bound the index, or a
  GOT slot's symbol), the jumps are checked again on the graph that has all
  the edges found so far until nothing is added, and the CFG is built again
  with the targets of a jump that lands where angr starts no block (while
  each build lists a target the builds before were not given, at most 16
  times). Code that a jump with no list may reach is found by address,
  between the entries that are surely functions, and no branch or select in
  it is proven. This fixes two patches on libyaml, built without
  obfuscation, that were not constant (a table of 16-bit offsets that angr
  leaves open, and a function it makes of the table's base).
  `cases/jumps.S` and `cases/jumps_x86_64.S` have the cases.
- deobfuscate-so patches conditional selects (`csel` and its family on
  ARM64, `cmovcc` between registers on x86-64) whose condition is proven
  constant, into the move they always are. Flattened code ends the
  obfuscator's predicates in a select of the next state instead of a
  branch. The report lists the selects that were kept with the reason
  (`kept_selects`), the tool's summary counts them, and the ground truth
  and the scorer label them. On the cJSON build with Pluto's bogus control
  flow it patches 735 selects (731 of them the obfuscator's, by the ground
  truth; the other 4 depend on the global through a page address, which
  the ground truth loses); on the ARM64 O-LLVM build, 23.
  `cases/select.S` and `cases/select_x86_64.S`, and `test_native.py` checks
  each patch against the select with VEX.
- deobfuscate-so keeps a function's stack slots where the ways into a block
  have different stack pointers, which is what bogus control flow and
  flattening make of code built without optimization: a merged stack
  pointer has a bound (the highest offset of the values merged so far) and
  so does a merged pointer kept in a slot, and the slots above the bound
  stay. The report states the assumption that a frame does not wrap around
  the address space. On a 2019 challenge, SUCTF `hardCpp`, all 17 predicate
  selects are patched (3 were not before), and on the 2023 Qiangwang
  challenge `Reverse-ezre`, 58 of 59 (see experiments/native_bcf/README.md,
  "CTF challenges").
- deobfuscate-so checks that calls return to the instruction after them,
  where it can see the return: a function that stores into its return
  address (x86-64), or returns to an address other than the x30 it
  started with (ARM64), is listed in the report (`moved_returns`), with
  the PLT stubs and the functions that jump to it. The code of its callers
  is treated like that of an indirect jump whose targets are not listed:
  no branch or select there is proven, and nothing is patched in the
  bytes after the call, not even by a fold, as the return may land inside
  an instruction. A 2025 challenge, L3HCTF `obfuscate`, hides code this
  way (a callee adds to its return address, so the bytes after the call
  are junk that a disassembler decodes); deobfuscate-so patched one branch
  decoded from those bytes before, and keeps it now, with the 32
  predicates still patched. `cases/jumps.S` and `cases/jumps_x86_64.S`
  have the cases, and `mutate.py` a mutation for each rule.
- deobfuscate-so threads jumps past a flattening dispatcher
  (`src/deopt/native/deflat.py`). After the branches are patched, it runs
  the code at the target of each direct jump from the values the
  propagation prover has for the jump's block; if each conditional branch
  on the way has one feasible side (at least one), and the code stores
  nothing, loads only from the frame above the stack pointer and writes
  only registers and flags that are dead where it arrives, the jump goes
  there. A select of the next state at the end of a block becomes a
  conditional branch and a jump to the two places it leads to. The
  report lists them (`threaded`). Where the compiler has merged the
  selects of several blocks into one tail, the jump of each block into
  it, with the instructions before it that the room needs, becomes such
  a branch and jump; the solver checks that the branch, which tests the
  flags where it is put, goes the way the select would. Static only;
  nothing is threaded where the state is computed from input.
  `cases/deflat.S` and `cases/deflat_x86_64.S` have flattened functions
  (state in a register, in a stack slot, selected by a predicate, by a
  real comparison, in a shared tail) and a `keep_*` case for each rule,
  and `mutate.py` a mutation for each. On a 2025 CTF challenge (CPCTF
  `Fortune_Teller`, x86-64), 8 of the 11 jumps into the dispatcher that
  can run are threaded. Of the other 3, one's state is computed from
  input, and two end tails that two blocks share each. The jumps of those
  blocks into the tails are not threaded: the instruction before each
  jump sets ecx, which a variadic call (`printf`, `scanf`) on a later
  path may read, so it has to stay, and the tool does not yet keep an
  instruction of the tail it replaces in front of the branch (TODO).
- The fold no longer takes an immediate for an address in the file. A
  shared library or a PIE is analysed at address 0 but runs elsewhere, so
  a load from 16 (`mov r10d, 16`, or `[16]`) faults where the analysis
  saw the file's first segment; deobfuscate-so folded the branch around
  such a load as if it could not fault, so the patched code skipped a
  fault the original has on that path. In such a file, an address
  now counts only if the code made it from its own (`adrp`, `lea rip`),
  and the values a skipped side starts with come from a pass over the
  function that follows only those (`Liveness.entries()`), not from the
  propagation prover. `cases/fold.S` and `cases/fold_x86_64.S` have the
  cases (`keep_load_absolute*`, `keep_got_load_across_call`), and
  `mutate.py` a mutation for each rule. On the cJSON fixtures the fold
  patches fewer branches, with as many or fewer left: on ARM64, 1,289
  patched instead of 1,312 (258 dead computations instead of 281), and
  the same 7,916 instructions and 557 conditional branches left; on
  x86-64, 1,158 instead of 1,170 (489 instead of 501), and 8,100
  instructions and 651 branches left instead of 8,106 and 652.
- deobfuscate-so threads jumps past the dispatchers of code built at
  `-O0`, which keeps the state, and what the dispatcher computes from it,
  in slots of the frame. The code a jump skips may now store a register
  into the frame, at an offset known from the frame's start and between
  the stack pointer and that start, if each byte it stores is dead where
  the jump goes: on every way from there, stored again before anything
  may read it, or the function returns. A load at an unknown offset, a
  call (but to a standard C function whose arguments fit in registers;
  others may read stack arguments, which are in the caller's frame), a
  jump to another function before the frame is freed, and any code once
  the frame has escaped (an address in it passed to a call or stored
  elsewhere) count as reading every byte. On x86-64 the 128 bytes below
  the stack pointer (the System V ABI's red zone, which signal handlers
  leave alone) count as part of the frame, here and for the stack slots
  of the propagation prover: leaf functions at `-O0` keep their locals
  there. `cases/deflat.S` and `cases/deflat_x86_64.S` have flattened
  functions at `-O0` (one in the red zone) and a `keep_*` case for each
  rule, `cases/stack_x86_64.S` the red zone's edge, and `mutate.py` a
  mutation for each. On the CTF challenges built at `-O0`, where nothing
  was threaded before: 10 in Qiangwang 2023 `Vanguard-ezre` (7 jumps and
  3 selects), 2 in `Reverse-ezre` and 1 in SUCTF `hardCpp`; none in
  RoarCTF `polyre` and WaniCTF `home`, where a local buffer passed to a
  call (`memset`, `scanf`, `memcpy`, `getcwd`) lets the frame escape,
  the dispatcher's loop carries that to every case, and nothing in the
  frame is known there (see
  experiments/native_bcf/README.md). CPCTF `Fortune_Teller` (`-O2`) keeps
  its 8.
- `deoptfuscator deobfuscate-so --assume-libc-pointers` (the MCP tool's
  `assume_libc_pointers`): an assumption that is off by default and
  listed in the report when made. A call through the PLT to a standard C
  function of `libc.py`, but `strtok`, `qsort`, `bsearch`, `atexit` and
  the `strto*` functions, reads and writes the caller's frame only
  through the pointers passed to it, and keeps none of them. A local
  buffer passed to `memset`, `strlen` or `scanf` then no longer lets the
  frame escape: the slots are dropped at the call, as at any call, but
  the code after it keeps the slots it stores. A slot that holds an
  address in the frame keeps that it may, the result of a function that
  returns a pointer it was given (`memcpy`, `strchr`, `fgets`) may be
  one, a function that copies memory (`memcpy`, `sprintf`, `sscanf`)
  lets the frame escape if a slot holds an address in it, and for the
  threading a call given an address in the frame reads all of it
  (`Frames.after_call` in `stack.py`). `cases/assume.S` and
  `cases/assume_x86_64.S` have a `keep_*` case for each rule and
  `mutate.py` a mutation for each. With it, 6 more jumps of Vanguard-ezre
  and 8 of WaniCTF `home` are threaded; `polyre`, `hardCpp` and
  Reverse-ezre gain none (their frames escape at a store through a
  pointer to a local array, at calls to POSIX functions such as `ptrace`,
  or at calls to their own functions), and the cJSON fixtures do not
  change.
- deobfuscate-so runs again on its own output while a pass threads a
  jump (3 passes at most, `PASSES` in `bcf.py`), as a compiler runs its
  passes again. Each pass keeps the behaviour of the file it reads. Once
  the first pass has threaded the jumps of the cases, a dispatcher that
  only the function's entry still falls into (code built at `-O0`) is
  entered with one state: the second pass proves its compares like any
  other branch and threads the jump past them. A branch proven constant
  on the way now counts as decided for the threading. A store after an
  instruction that may trap (a division) counts as made, for the
  liveness of frame bytes, only when the solver shows that no execution
  traps (a division by 2). The report gives `passes`, and the pass of
  each patch and thread; a patch of a later pass inside the bytes an
  earlier one threaded (a branch put in place of a select) goes into
  that thread's record (`then`). `tests/fixtures/native/cases/flat.c` is
  one small function (the steps of the Collatz sequence: a loop and an
  `if`), flattened by O-LLVM at `-O0` (`libflat.O0.so`, both instruction
  sets): from its entry, 21 blocks before and 9 after, 14 of the
  dispatcher's no longer reached, and the only conditional branches left
  are the source's two (`test_flattened_function`; ARM64 in one pass,
  x86-64 in two). New cases `opaque_flat_entry`, `opaque_flat_o0_div` and
  `keep_thread_slot_trap`, and the mutation `thread-slot-trap`. In
  `keep_stack_two_ways` (both instruction sets) and
  `keep_stack_one_way_address` (x86-64), the second pass proves the
  compare that a jump of the first goes past from the other way (checked
  by hand: `LATER_BRANCHES` in `tests/test_native.py`). On the CTF
  challenges, Vanguard-ezre gets 17 jumps threaded instead of 10 (23
  instead of 16 with `--assume-libc-pointers`) and 8 more branches
  patched, all in the function at `0x401980`, from whose entry none of
  the dispatcher's 8 compares is reached any more; the other six
  binaries do not change. At `-O2` (`build_more.sh`, `libflat.O2.so`) 1
  jump is threaded: the `cmove`s that pick the next state are hoisted to
  the loop's head, before the dispatcher, whose compares overwrite their
  flags (TODO).
- The threading takes the frame's bytes as dead past a free of the frame:
  when the stack pointer goes back to the frame's start (on x86-64, past
  its red zone, so never there) and slots that hold addresses in the
  frame are dropped below it, which lets the frame escape, nothing it
  held before can be read any more (`stack.py`, `below_sp`; the prover
  still lets it escape). Code flattened at `-O0` by Hikari keeps
  the address of the state's slot in another slot and stores the state
  through it, so its return made the frame escape and no jump to it was
  threaded: on `cases/flat.c` flattened by Hikari for ARM64, from the
  function's entry, 11 conditional branches before and the source's 2
  after (131 instructions before, 66 after; 6 jumps threaded, one pass).
  New cases `opaque_flat_o0_freed` and `keep_thread_slot_dropped`
  (`deflat.S`) and `keep_thread_slot_red_zone_freed`
  (`deflat_x86_64.S`), mutations `thread-slot-freed-anywhere` and
  `thread-slot-freed-red-zone`. `keep_stack_one_way_address` now gets its
  jump threaded and its compare proven by the second pass on ARM64 too,
  as on x86-64 (checked by hand: `THREADS` and `LATER_BRANCHES` in
  `tests/test_native.py`).
- The propagation prover passes nothing along an exit whose guard is
  false for the values at its block's entry (`propagate.py`), as
  conditional constant propagation does: a block that only such exits
  enter gets no values, and a dispatcher that only one way still enters,
  with one state, no longer gets the states of the cases that way never
  reaches. The block runs again when its entry changes, and its exits are
  looked at again. Flattening at `-O2` keeps the state in a register and
  the latch jumps back into the dispatcher; once the first pass has
  threaded the jumps of the cases, the second proves the dispatcher on
  the way from the entry. On `cases/flat.c` (`build_variants.sh`, below),
  from the function's entry, conditional branches left after
  deobfuscate-so: Hikari's flattening at `-O2` 10 → 2 on ARM64 (12 without
  this) and 9 → 2 on x86-64 (11 without), Arkari's at `-O2` on ARM64
  9 → 2 (11 without). New cases `cases/edges.S` and
  `cases/edges_x86_64.S` (`libedges.so`; `test_exits_no_execution_takes`)
  and mutations `edges-unsure` and `edges-same-target`.
- Soundness: the provers took a shared library or PIE to run where angr
  loads it, at address 0. A branch that compares an address the code
  makes from its own (`adr`, `adrp`, `lea rip`) with a constant was
  proven, as was the code after a jump to a constant address or after a
  load from one. Such an address is now the symbol `base` (any page
  below 2**63) plus its address at 0 (`common.load_base`; the return
  address of a call too), the file is read only at `base` plus a constant
  (`common.rebase`), a jump goes to `base` plus its target, and the
  blocks are lifted without VEX's optimizations, which would put the
  constant into the instructions that read it. An indirect jump is found
  by its instruction, as VEX makes a constant of a target computed from
  constants. New cases `cases/base.S` and `cases/base_x86_64.S`
  (`libbase.so`, built with a section at a fixed address;
  `test_load_address`) and mutations `base-zero` and
  `jump-folded-direct`.
- `keep_jump_stale_load` (`cases/jumps.S`, `cases/jumps_x86_64.S`): the
  mutation `load-address-stale` had no case left since the fold stopped
  reading loads in a file loaded anywhere; the path prover still uses
  the address of a load to list where a jump goes, and the case's jump
  is given up without it.
- deobfuscate-so rewrites an indirect jump that the path prover lists with
  one or two targets (`deflat.py`, `Threader.rewrite_indirect`): the jump,
  and as few instructions before it as the room needs, become those of
  them that are kept, moved up, then a jump, or a conditional branch (on
  the flags; on ARM64 also `cbz`, `tbz`) and a jump. The solver checks
  that the branch goes to its target exactly when the jump does, that the
  stores are the same and that every register byte and flag live at a
  target holds the same value; nothing dropped stores, leaves the block or
  may fault. Hikari and Arkari hide a branch this way, with a table and a
  flag, but their tables are in writable data, which the tool takes as
  unknown: their jumps are listed only with `--assume-private-tables`
  (below). New cases
  `cases/indirect.S` and `cases/indirect_x86_64.S` (`libindirect.so`;
  `test_rewritten_indirect_jumps`) and mutations `ind-any-branch`,
  `ind-live-ignored`, `ind-stores-ignored` and `ind-drop-faulting`. The
  last jump of `keep_jump_table_chain` is rewritten into `tbz` and `b` on
  ARM64, `je` and `jmp` on x86-64, and on x86-64 that of
  `keep_jump_table_deep` too (checked by hand: `THREADS` in
  `tests/test_native.py`); their branches are kept. `mutate.py` now counts
  a jump threaded or rewritten in any `keep_*` function beyond those
  `THREADS` lists.
- Every solver query of deobfuscate-so has a time limit (5 s,
  `common.SOLVER_TIMEOUT`): Pluto's mixed boolean-arithmetic kept Z3 on
  one query for more than six minutes, and deobfuscate-so on a 21 KB file
  (`pluto-all.O0.aarch64.so`, below) for more than an hour, when it was
  stopped. A query out of time proves nothing (`common.may_hold`,
  `common.solutions`), so the result stays sound but may depend on the
  machine's speed. angr no longer asks its own solver, which has no limit,
  whether each successor can run (`LAZY_SOLVES`): the provers read every
  successor and decide that themselves. New cases `cases/timeout.S` and
  `cases/timeout_x86_64.S` (`libtimeout.so`; `test_solver_out_of_time`): a
  branch and a select on whether the product of two arguments is that of
  two primes, which only factoring shows may hold. Mutation
  `timeout-proves`.
- `deoptfuscator deobfuscate-so --assume-private-tables` (the MCP tool's
  `assume_private_tables`) adds an assumption that is off by default and
  listed in the report when made, with the tables it kept and why it
  dropped the others (`src/deopt/native/private.py`). Hikari's and
  Arkari's indirect branches jump through a private table of code
  addresses in writable data, which the dynamic linker fills
  (`R_*_RELATIVE`) and only the function that jumps reads; the provers
  take writable memory as unknown, so those jumps were never listed. As
  LLVM's GlobalOpt does for a private global that nothing writes, the
  assumption takes such a table as constant, where a check over the whole
  graph finds that no store may write into it and no address in it
  leaves the code (stored outside a frame, passed to a call or a system
  call, returned, live at a jump or call the tool cannot follow, at a
  trap, or where the unwinder may resume); a table that an exported
  symbol covers is no candidate. The addresses in a kept table are
  followed the same way: one that may leave the code lets code outside
  enter where it points. The slots of a kept table whose entries do not
  leave are no longer a reference to the code they point to (angr took
  each as a way in from anywhere), unless something else refers to that
  code: another relocation, an instruction other than a load from the
  table, code not analysed that may make the address or jump there, or
  a landing pad the unwinder may resume at. New cases
  `cases/tables.S`, `cases/tables_x86_64.S`, `cases/tables_apart.S` and
  `cases/tables_apart_x86_64.S` (`libtables*.so`, one build of the
  second pair for each case that needs a file of its own;
  `test_private_tables`, run with and without the assumption) and the
  `tab-*` mutations. On `cases/flat.c` (`build_variants.sh`, below),
  with the assumption, Hikari's indirect branches (with and without
  encrypted targets) and Arkari's, 12 builds: no indirect jump is left
  from the function's entry in 10, and in 4 of them (`-O0`, but Hikari's
  on x86-64) the source's 2 conditional branches are all that is left;
  without it, every one keeps its indirect jump.
- The path prover starts each path from the stack slots that the
  propagation carried to its first block, and follows loads and stores in
  the frame by the same rules (`PathProver.seed`, `stack.Frames`): at a
  call on the path every slot is dropped, and the frame escapes if the
  call may read an address in it. An `-O0` build keeps the address of a
  table of jump targets in its frame, so the jump through it was not
  listed. New cases in `cases/paths.S` and `cases/paths_x86_64.S` and
  mutations `paths-frame-store`, `paths-frame-below-sp`,
  `paths-call-slots`, `paths-call-escape` and `paths-no-frames`.
- Soundness: a code address that a relocation writes into data (a table
  of addresses, a function pointer) is a way in from anywhere, even where
  angr has no block starting there (the middle of a function); angr's
  graph left such an address out, and the code after it was proven from
  the way in that angr saw only. New case `keep_jump_reloc_target`
  (`cases/jumps.S`, `cases/jumps_x86_64.S`) and mutation
  `jump-reloc-roots`.
- Each build of angr's graph has a knowledge base of its own. CFGFast
  starts from what the project's knowledge base holds, so a build after
  another depended on the builds before it: on a build of Hikari's
  encrypted indirect branches at `-O2`, the second build left an
  instruction out of every block, and the jump through it was not listed.
- Once an indirect jump is listed, the code that only its targets lead
  to, and that angr took for a function's start, is a case of the jump
  and no longer a root (`Graph._cases`), also when a CFG built again
  already has the jump's edges; the propagation then carries values
  there. The jumps of Arkari's indirect branches at `-O2` on x86-64 lead
  to each other, and one is listed only so. Taking roots away adds no
  way into a block, so the targets listed before are kept and only the
  jumps not listed are looked at again (computing every target again,
  from paths that stop earlier, lost 115 of the 1,155 patches of cJSON's
  x86-64 build in a trial: one jump got the targets of several tables,
  and was given up after four builds of the CFG). Mutations
  `jump-cases-stale-roots` and `jump-roots-clear-cache`, of precision; no
  case file shows either yet (TODO).
- The CFG is built again as long as each build lists a target of an
  indirect jump that the builds before were not given, at most 16 times
  (it was 4 times at most): on x86-64 angr starts no block after an
  indirect jump, so each level of jumps that only lead to each other
  takes a build. The targets given are those of every build before (angr
  names a jump after the last instruction of its block, which changes
  when it merges the block with a target, so a jump's name may alternate
  between builds). A target a build was given that still starts no block
  no longer makes the build skip its propagation: angr makes no block in
  a literal or inside an instruction, and the jumps that only the
  propagation lists then waited for the last build, which gives up those
  with a target where no block starts. Cases `keep_jump_into_literal`
  (`jumps.S`, a target on a word that `ldr` reads) and
  `keep_jump_mid_insn` (`jumps_x86_64.S`, a target inside a `movabs`):
  each jump is given up after a build that lists nothing new, and the
  branch it leads to is kept; without the rule that the last build gives
  up a jump with a target where no block starts
  (`jump-last-build-drops`), the branch is patched.
  `keep_jump_table_deep` is now listed on ARM64 too (five builds), and
  its last jump rewritten into a branch. The mutation
  `jump-one-pass` also takes out the check, in the loop, of the jumps
  the propagation listed before (since `c9e92d0` it replaced only the
  final one and changed nothing). `jump-targets-grow` had never run (the
  code it replaces had changed before it was committed), and
  `jump-resolve-early` did not end on x86-64's `libindirect.so` (a flag
  set by an earlier check stayed set); both are fixed, and have no effect
  on any case file (rules of precision; TODO). With
  `--assume-private-tables`, the jumps of Arkari's `-all` build at `-O0`
  on x86-64 are listed (11 conditional branches left, as on ARM64), and
  so are those of Hikari's indirect branches at `-O0` on x86-64 (five
  builds), whose table is then dropped as an address in it is in rdx at
  the return, which a caller may read (the function's prototype is not
  known; experiments README). cJSON's results are unchanged on both
  instruction sets, and so are those of the 88 builds of
  `build_variants.sh` without the assumption; with it, only Arkari's
  `-all` build at `-O0` on x86-64 changes.
- Soundness: what the file fixes about memory (`jumps.StaticMemory`,
  which jump targets read) took as constant the dynamic section when it
  is in the part made read-only after relocation (PT_GNU_RELRO): cle
  shows that part read-only, but glibc adds the load address to the
  section's pointers in place, before it protects it. It also took a
  copy relocation (`R_*_COPY`) as writing 8 bytes, where it writes the
  copied object (lld puts such objects in `.bss.rel.ro`), and the three
  words at DT_PLTGOT, which the dynamic linker writes for lazy binding
  without a relocation, as unwritten when they are read-only. Bytes that
  the dynamic linker may write so (`jumps.written`) are no longer
  constant. New cases `keep_data_dynamic`, `keep_data_pltgot`
  (`cases/data.S`, `cases/data_x86_64.S`) and `keep_data_copy` (the same
  files built into an executable, `data_exec`) and mutations
  `written-runtime` and `written-copy`.
- The path prover reads, at a constant address in the file, what the
  file fixes there (`jumps.StaticMemory`) when it proves a branch or a
  select, as it did only for the targets of a jump: a
  comparison with a constant in `.rodata` is proven. Any other load is
  still a fresh symbol. Case `opaque_data_rodata` and mutation
  `memory-any` (which reads every byte of the file as constant, and gets
  `keep_data_*` cases patched).
- `deoptfuscator deobfuscate-so --assume-private-data` (the MCP tool's
  `assume_private_data`) adds an assumption that is off by default and
  listed in the report when made, with the objects it kept and why it
  dropped the others (`src/deopt/native/private.py`). Hikari's bogus
  control flow compares private globals (LLVM's private linkage, no
  symbol) whose values are in the file and that the code never writes;
  at `-O0` the compiler does not fold them, and the provers take
  writable memory as unknown. As LLVM's GlobalOpt does for a private
  global that nothing writes, the assumption takes as constant an object
  of writable data, in a shared library or PIE, with no exported symbol
  and no byte that a relocation or the dynamic linker writes, where the
  check of private tables over the whole graph finds that no store may
  write any of its bytes and no address in it leaves the code. An object
  is what a symbol with a size covers, or else a run of bytes between
  where a symbol starts, a section starts or ends and something but the
  code writes. New cases in `cases/data.S` and `cases/data_x86_64.S`
  (`libdata.so`, and `data_exec`, an executable, which has no candidate:
  its code can make an address in an object from any number;
  `test_private_data`, run with and without the assumption) and
  mutations `data-store-slots`, `data-relocated`, `data-exported` and
  `data-pic`. On `cases/flat.c` (`build_variants.sh`, below), Hikari's
  bogus control flow at `-O0` goes from 16 conditional branches to the
  source's 2 on both instruction sets with the assumption (6 left on
  ARM64 and 4 on x86-64 without it); one other build, with all of
  Pluto's obfuscations at `-O0` on ARM64, gets 6 more selects patched
  and 2 more jumps threaded, with the same branches left; the others
  have the same patches. With both assumptions, the 24 builds with a
  table or with Hikari's bogus control flow have the results of
  `--assume-private-tables` alone, but Hikari's bogus control flow,
  solved as above (experiments README). Without it, the 88 builds and
  cJSON's have the same patches as before.
- deobfuscate-so undoes flattening built at `-O2`
  (`src/deopt/native/deflat.py`, `rewrite_fork`). There the state is in
  a register and the
  compiler merges the ends of the cases, so the walk from a case's jump
  meets a branch on the program's values before the next case. Such a
  jump is rewritten where its walk forks: the walk goes on along both
  sides of the one branch with two feasible sides, and when each side
  ends somewhere (a branch decided before the fork or on one side), the
  jump and as few of the instructions before it as the room needs (16 at
  most) become those of them that are kept, a conditional branch to the
  first side's place and a jump to the other's. The solver checks, as
  for a rewritten indirect jump, that the branch goes to the first place
  exactly when the walk takes the first side. The branch may test a
  compare copied from the function (`cmp`, `cmn`, `tst`, `test` of
  registers and an immediate), whose flags must then be dead at both
  places. A block that falls into the dispatcher, with no jump, is
  rewritten the same way (or into a jump where its walk does not fork),
  and on x86-64 the nops after a jump are room when nothing may enter
  them. Relations between registers that hold on every way into a block
  (`src/deopt/native/relations.py`: a register equal to the same
  expression of others; none at a root, past a call or after code not
  analysed) are guards of the walks. A jump threaded before in the same
  pass may skip the write of a register byte or flag dead at its new
  place, so each such byte, dead where the new code's block starts and
  not written before the new code, is a fresh symbol in its check. On
  ARM64 a skipped write of x18 (the platform register) is not taken as
  read at a return where every root that reaches the block writes x18
  before it reads it. Every rewrite that ends in a jump now puts its
  nops before the jump: a byte after it that nothing runs would be a
  block with no predecessor, which a later pass takes for a way in, with
  nothing known; the jump of a branch proven constant is then the last
  instruction of its patch (`Threader._last`), and is threaded in the
  same pass (`opaque_patched_jump` on x86-64: the next pass would find
  only a jump where the branch it passes was). Two rules keep a fork
  from taking a place a later pass
  would use better (soundness needs neither): the decided branch must
  still be a conditional branch, not one patched before, and the forks
  of a function wait for a pass that threads nothing else in it, so a
  dispatcher whose cases fork takes one more pass (`PASSES` goes from 3
  to 4). New cases in `cases/deflat.S` and `cases/deflat_x86_64.S`
  (`opaque_fork`, `opaque_fork_fall`, `opaque_flat_relation`,
  `opaque_flat_x18` on ARM64 and `opaque_fork_padding` on x86-64, and
  `keep_fork_compare`, `keep_fork_dead`, `keep_flat_relation_merge`,
  `keep_flat_relation_call`, `keep_flat_x18` on ARM64 and
  `keep_fork_padding` on x86-64) and mutations `fork-compare-any`,
  `fork-dead-known`, `fork-padding-entered`, `platform-free`,
  `rel-merge`, `rel-written` and `rel-call`. Jumps of other `keep_*`
  cases are now rewritten into forks; the test lists each threaded jump
  of a `keep_*` function by kind (`THREADS`), and the branches a later
  pass proves past them (`LATER_BRANCHES`: `keep_stack_sp_store` and
  `keep_jump_mid_block`), checked by hand. On `cases/flat.c`
  (`build_variants.sh`), O-LLVM's and Pluto's flattening at `-O2` go
  from 7 conditional branches to 3 on both instruction sets: the
  dispatcher is no longer reached, and the 3 are the source's loop test,
  which the compiler rotated so that it is there twice, and its `if`
  (read by hand). All of Pluto's obfuscations at `-O2` go from 39 to 2
  on ARM64 (41 before) and from 39 to 41 on x86-64 (39 before: two jumps
  fork, each adding a branch, and the dispatcher is still reached); the
  other 82 builds have the same counts as before (experiments README).
  On cJSON the same 1,291 (ARM64) and 1,155 (x86-64) branches are
  patched, and the same 1 and 153 of the obfuscator's are left; 15 and
  6 jumps fork, each on a test of the program (the taint analysis labels
  every branch they add the program's), which stays for the other ways
  into it: 559 conditional branches are reachable on ARM64 (555 before)
  and 653 on x86-64 (650). The instructions go from 7,855 to 7,841 and
  from 8,056 to 8,100: on x86-64 the nops before the jumps of patched
  branches now run, and are counted (250 nops, 201 before; the other
  instructions go from 7,855 to 7,850).
- deobfuscate-so's propagation keeps a set of values for a register at a
  block's entry, of at most 16 (`VALUES` in `src/deopt/native/propagate.py`):
  the union of the sets of its ways in, each narrowed on its exit under
  the guards of every exit to that place and the sets of the block it
  leaves. A way whose values the solver does not list (an unknown, more
  than 16, a query out of time, a call's return) leaves no set, and the
  registers of the flags' thunk, which a merge rebuilds as a copy of an
  unknown word, have none. A set of one value is that constant, an exit
  whose guard the sets make false passes nothing on, and the proofs at a
  block and the threading's walks from it assume its sets
  (`Propagator.assumptions`). In Arkari's flattening at `-O2` on x86-64
  the compiler merged the case that adds 1 to the step count with the
  switch's default into one block, which two states enter: with the
  sets, the states there and in the dispatcher are known, the
  dispatcher's 5 branches and the block's select are proven (in the
  second and third passes), and the jumps into the dispatcher from the
  function's entry and from that block become a branch on the source's
  loop test and a jump, where their walk forks (`cases/flat.c`: 9
  conditional branches to 3, 11 before; the 3 are the source's loop
  test, there twice, and its `if`, read by hand; the case that falls
  into the dispatcher, with no room for a jump, still runs its compares,
  now followed by jumps). New cases in `cases/edges.S` and
  `cases/edges_x86_64.S` (`opaque_set_loop`, `keep_set_union`,
  `keep_set_bound`, `keep_set_unknown`, `keep_set_both_exits`,
  `keep_set_flags`) and mutations `set-first`, `set-truncate`,
  `set-unknown`, `set-one-guard` and `thunk-sets`.
  `opaque_select_paths` (`cases/select.S`, `cases/select_x86_64.S`) now
  needs two registers whose sum is the same on each way in: the set of
  the one register it tested proved it in the propagation, not in the
  path prover it is a case of. On the 88 builds of `cases/flat.c` no
  other cell changes (experiments/native_bcf/README.md), but
  `pluto-all.O0.aarch64.so` takes longer: 2,890 s with the sets (1,174
  to 2,024 s before, each while other runs shared the machine), and with
  the walks on the graph's blocks and the roots kept across passes
  (below) it ran out of the hour `variants.py` gives a file. Run again
  with a longer limit it took 2,797 s, in 2 passes, with the same cell
  (two cJSON runs shared the machine for its first 20 minutes, none
  after; TODO: where the time goes).
- Soundness: the path prover took an edge that two exits of a block take
  (a branch to the next instruction) under the guard of the last of them,
  so a path through it kept that exit's values alone; in
  `keep_set_both_exits` it patched the branch after such a branch, before
  the change above too. It now gives such a path up (`PathProver._walk`;
  mutation `paths-one-exit`). None of the files measured here has a
  conditional branch to the next instruction (cJSON's fixtures and the 88
  builds of `cases/flat.c`, read with capstone), so none of their results
  depends on it.
- With those sets, O-LLVM's obfuscations all together at `-O2` on ARM64
  (`ollvm-all`, `cases/flat.c`) kept 4 conditional branches, 2 before,
  for two
  reasons. The second pass proved branches of the dispatcher, which
  became nops in that pass, and VEX lifted the nops with the block after
  them as one: the walk of a threaded jump went past the start of the
  block where it was to end. The walk now runs the blocks of the graph
  (`Threader._block` in `src/deopt/native/deflat.py` cuts VEX's block
  where another block of the graph starts; case `opaque_flat_merged` in
  `cases/deflat.S` and `cases/deflat_x86_64.S`, whose jumps go past
  such nops into a case). And the third pass took the dispatcher's
  blocks that those patches cut off for roots, as blocks with no
  predecessor and as starts of functions that angr guessed, with
  nothing known there, so the loop they reach lost its constants. A
  pass after another now keeps the roots of the pass before (code
  outside the file enters the output where it entered the input) and
  takes no new root of either kind; a function symbol, an unwinding
  entry and a call's target still are (`Graph.roots_before` in
  `src/deopt/native/bcf.py`; case `keep_root_later`: a block after a
  return, which no edge reaches, and which a later pass that dropped the
  first pass's roots would not take for one; mutation `roots-before`).
  The build is back to 2
  branches, in 4 passes (107 s; 2 passes and 68 s with the sets
  alone, 207 s before the sets; each while other runs shared the
  machine). So is Pluto's whole set at `-O2` on ARM64 (39 → 2; 4 with
  the sets alone). In the cases, the jumps of both entries
  of `opaque_table_private`, `opaque_table_saved` and
  `opaque_table_unspilled` (`cases/tables*.S`, with the assumption on
  tables) now go past the compare after them, whose branch the same
  pass proves, to the return, on both instruction sets; and in
  `opaque_flat_relation` on ARM64 the second pass, which no longer
  takes the dispatcher the first one cut off for a root, proves the
  branch it put in case 3 (only case 1, with an odd w0, enters it) and
  sends case 1's jump on to case 2 (`tests/test_native.py`; read by
  hand against the source of each case). With the sets and these two
  changes, cJSON's fixtures keep their conditional branches (559 and
  653) and lose instructions, 7,841 to 7,808 on ARM64 and 8,100 to 8,098
  on x86-64 (`expected.json`), and among the 88 builds of `cases/flat.c`
  five whose cells stay change their instructions by one to four; in
  `pluto-fla.O2.aarch64.so` (44 to 48) the entry's jump no longer forks,
  as the third pass now proves the dispatcher's branch the fork needed
  (experiments/native_bcf/README.md; TODO).
- Threading: a load on a walk may also read bytes that every way to the
  jump read since the last call or system call: that load did not fault,
  and nothing has unmapped them since (`Propagator.read` in
  `src/deopt/native/propagate.py`: at each block, the loads that ran on
  every way in, the intersection of the ways' lists, empty at a root and
  after a call; a guarded load, which may not run, adds nothing;
  `Threader._safe_load` in `deflat.py` takes a load those bytes cover, at
  an offset the solver finds the same for every execution). O-LLVM's
  obfuscations all together at `-O2` on x86-64 end every case with a jump
  to a block that compares a global read through the GOT (`cmpl $0xa,
  (%rcx)`) before the dispatcher, at the address the function's entry
  loaded from already (`mov (%rcx), %esi`): the walks stopped there. New
  cases `opaque_thread_read` and `keep_thread_read_one_way`, `_call`,
  `_wider`, `_below`, `_scaled` (and `_masked` on x86-64, with
  `vmaskmovps`) in `cases/deflat.S` and `cases/deflat_x86_64.S`;
  mutations `read-union`, `read-call`, `read-size`, `read-below`,
  `read-guard`, `read-offset-unproven`. `keep_thread_load`,
  `keep_thread_load_below_sp` and `keep_thread_load_above` now load at an
  address that depends on the state, so that no way into them reads the
  same bytes twice (with the same address on both ways, the case's jump
  is threaded, soundly).
- Threading: a register byte that a jump's walk writes is no change where
  it holds the value it held at the jump, for every execution
  (`Threader._unchanged`). That build's latch selects the state into edx
  when edx holds it already (`cmovl %esi, %edx`, esi equal to edx), on
  the way to a return, which may read rdx (the second half of a 128-bit
  result). The value at the jump is the propagation's but where a rewrite
  made before in the same pass may have skipped a write on a way there:
  what each rewrite may leave changed where it goes (for a jump, what its
  walk changed and did not find the same; for any other rewrite, every
  general-purpose register) flows on from there until written, past
  calls (`_taint`), and a byte that reaches the jump's block so and is
  dead where it starts is unknown (`_start`); an indirect jump on the
  way makes every byte unknown everywhere. New cases
  `opaque_thread_same`, `keep_thread_same_other`, `_dead`, `_select` and
  `_call`; mutations `same-any`, `same-dead`, `same-skip-jump`,
  `same-skip-other`, `same-taint-flow`, `same-taint-call`. `PASSES` in
  `bcf.py` goes from 4 to 8 (a limit of time: a pass that threads
  nothing ends the run): with both rules the build takes 5. It goes from
  159 conditional branches to 2, the source's (117 before; 5 with 4
  passes); the 2 left are the loop's test and the `if`, each a branch
  that a jump forked into (read by hand). The other 87 builds of
  `variants.py` keep their cells, and cJSON's two builds with bogus
  control flow get the same metrics (experiments/native_bcf/README.md).
- A load of bytes in a segment the program cannot write (the part of
  the data made read-only after relocation, PT_GNU_RELRO, included), at
  an address the code made from its own, gives one symbol for those
  bytes wherever it runs, in the propagation and in the threading's
  walks (`jumps.StaticMemory.fixed`, `propagate.fixed_load`): whatever
  the dynamic linker wrote there as it loaded the file, they hold one
  value while the code runs. So a slot of the GOT loaded again in each
  case and in the dispatcher holds the same address everywhere, and a
  load through it in a walk reads bytes that every way read before. The
  path prover replaces the symbol with what the file fixes there, as it
  did the load's. New cases `opaque_rom_same`, `keep_rom_other` and
  `keep_rom_writable` (`cases/edges.S`, `cases/edges_x86_64.S`) and
  `opaque_thread_rom` (`cases/deflat.S`, `cases/deflat_x86_64.S`);
  mutations `rom-writable`, `rom-address`. The case of the rule that a
  load's address is that of its latest execution, `keep_jump_stale_load`,
  read a read-only table on one way, whose load is now that one symbol,
  so `load-address-stale` no longer showed on it: the new
  `keep_data_stale_load` (`cases/data.S`, `cases/data_x86_64.S`) reads
  private data, with `--assume-private-data`, and the mutation gets it
  patched on both instruction sets.
- Threading: in the liveness of frame bytes, a load through an address
  with a bound (a merged pointer in a slot, as `-O0` keeps the address
  of a local: `ldur x8, [x29, #-0x28]; ldr w8, [x8]`) reads only the
  bytes below the bound plus its size (`Frames.upper`), not every byte
  of the frame. New cases `opaque_thread_slot_bound` and
  `keep_thread_slot_bound`; mutations `thread-slot-bound`,
  `thread-slot-bound-size`. `STEPS` in `deflat.py`, the blocks a walk
  runs from a jump's target, goes from 64 to 256 (a limit of time):
  O-LLVM's flattening at `-O0` with its other passes makes a dispatcher
  of 80 compares in a row. With both rules and 256 steps, O-LLVM's four
  passes together at `-O0` go from 80 conditional branches to 2 on both
  instruction sets (81 before, and with 64 steps on both), the
  source's: the loop's `n != 1` and the `if`'s `n % 2 == 0`, each read
  from the byte where `-O0` keeps it (read by hand). And Pluto's whole
  set at `-O0` on x86-64 goes from 28 to 2 (30 before). Every other
  build of `flat.c` keeps its count, and cJSON's two builds get the same
  metrics in the test.
- Threading: where a jump forks (`rewrite_fork`), a candidate branch
  whose condition names no variable that the old code's condition or
  the walk's guards name, and that may be either true or false, is not
  the same branch, and the solver is not asked (`Threader._equivalent`):
  some assignment of its own variables makes it differ. Such are the
  branches on flags that are dead where the new code goes, fresh symbols
  there (`_unknown_dead`). Against the states of Pluto's flattening,
  mixed boolean-arithmetic of its private data, each such query ran out
  of the solver's time (5 s), once for each condition code and for each
  compare of the function copied before it, and `pluto-all.O0.aarch64.so`
  ran for more than two hours. And a search asks the solver each such
  question once (`Threader._asked`): a branch on flags that hold
  constants there is always or never taken, whatever its condition code,
  so each of those candidates asked again whether the old code's
  condition always or never holds, and ran out of time again. And once
  3 of its queries ran out of time (`LATE`), a rewrite asks no more,
  and tries no other place to start: from each it walks the same way
  and holds its candidates against the same conditions (one such
  attempt took 227 s there), and a query out of time proves nothing.
  Rules of time: they turn down only candidates, and the outputs of
  O-LLVM's whole set at `-O0` are the same, byte for byte, on both
  instruction sets. `pluto-all.O0.aarch64.so` now ends in 5,418 s (three
  passes, with three or four other runs on the same four cores), at 28
  → 30 as before; the test passes and the mutations of the threading's
  rewrites show on the same cases.
- Provers: each temporary of VEX is written without a division or a
  remainder by a constant power of two, and without a shift right and
  back or the bits of a mask taken away (`common.shifts`, in
  `blank_state`): shifts and masks that equal them. clang at `-O0`
  computes `x % 2` on ARM64 with `udiv` then `msub`, `x - (x / 2) * 2`
  (on x86-64 with no division), so Pluto's predicates, the parity of a
  product of mixed boolean-arithmetic, made Z3 build the whole product:
  in `pluto-all.O0.aarch64.so` the path prover's query on the select at
  `0x121e4` ran for more than two minutes as it was (5 s is the limit),
  and takes 0.02 s with the remainder as `x & 1`. That build now goes
  from 28 conditional branches to the source's 2 in 466 s (three passes,
  with three other runs on the same four cores), as on x86-64: the
  dispatcher's selects are proven and every case is threaded past it.
  Identities: each is proven for every operand in the test
  (`DivisionTest`, also on what angr makes of ARM64's `udiv`, `sdiv` and
  `msub` and x86-64's `div` and `idiv`). Measured again on the 88 builds
  of `flat.c` (`-j 2`): the other 87 cells are the same (468 s for that
  build there); cJSON's builds keep their counts, and the test passes
  (6,221 s, with the 88 builds on the other cores).
- Threading: a walk goes on past a load that may fault, before any fork,
  when the new code can make that load itself: from a jump with no place
  to go short of the load (`thread()`) or where the walk forks
  (`rewrite_fork`). The walk notes each such load (`_End.faults`), and
  the new code puts a copy of its instruction after the instructions it
  keeps (`Threader._copies`: one that only loads, with no exit in VEX).
  The check (`_indirect_same`) finds that the copies load as many bytes
  from the same addresses as the walk's loads, in order, for every
  execution, so the new code faults where the old code would; the flags
  and registers a copy writes are dead where the new code goes, as the
  walk wrote them too. A load on one side of the fork only is not copied
  (the new code would make it on both ways). In the old and the new code
  a load of bytes the program cannot write gives their one symbol, so a
  kept load of a slot of the GOT and a copy that loads through it read
  the same address. Pluto's whole set at `-O2` on x86-64 compares, before
  its dispatcher, a global of the bogus control flow read through the GOT
  (`cmpl $0xa, (%rdi)`) that no way there read before: that build now
  goes from 39 conditional branches to the source's 2 (it went to 41).
  New cases `opaque_thread_copy`, `opaque_thread_copy_rom`,
  `keep_thread_copy_address` and `keep_thread_copy_side` in
  `cases/deflat.S` and `cases/deflat_x86_64.S`; mutations `copy-address`
  and `copy-side`. The jumps of `keep_thread_read_*` (and of
  `keep_thread_load_constant` on x86-64) are now threaded with a copy of
  their load, soundly (read by hand), and the test lists those threads.
  Limits of time: a fork whose condition tests what a copied load read
  is not rewritten (the copy reads another symbol in the check, so no
  branch is found the same), and a compare of the function is tried
  before the new branch with each condition code only if its flags,
  where it is put, name a variable of the condition or of the guards
  (`_may_test`): other branches are never found the same
  (`_equivalent`). In `ollvm-all.O2.x86_64.so` 14 forks past a copied
  load found no branch, and at each place they tried, the 119 compares
  of the function ran each form for some 34 s: that build took 1,146 s
  (164 s before the copies), and takes 205 s with `_may_test`, with the
  same output byte for byte (and `pluto-all.O2.x86_64.so` 96 s), with
  two or three other runs on the same four cores. And `thread()` walks
  again with copies only once its first walk stopped at a load that may
  fault before any fork: else the second walk goes the same way to the
  same end. In `ollvm-all.O0.x86_64.so`, run beside the code before the
  copies on the same cores, that build took 1,715 s against 1,353 s,
  and takes 1,582 s against 1,423 s with it, with the same output byte
  for byte; most of what is left is the forks past a copied load that
  find no new code (244 s against 116 s).
  The full native test passes on this code (33 tests; cJSON's 1,291
  patches on ARM64 and 1,155 on x86-64, in 1,652 s and 1,752 s while
  other runs shared the four cores).
- Counters under `--assume-private-data`: Deoptfuscator's analysis of
  counter fields, on machine code. An object of private data that the
  code stores into, at an address it made from its own plus a constant,
  is no longer dropped: it keeps the bits of the file that every such
  store writes again (`Check.kept_bits` in `private.py`), as the pass
  keeps the parity of a counter on Android. Each byte of a store is its
  value's byte at the same offset; the solver shows, bit by bit, that the
  store writes the file's bit for every value of its inputs, where a
  load in the store's block reads the bits its bytes keep and any value
  elsewhere (a timeout keeps no bit). The bits are taken away until
  every store keeps them, and the graph is settled again with what is
  left, and checked again, until the check keeps the bits it was settled
  with (`bcf._prepare`). The provers read a byte that keeps some bits as
  a symbol of its own for each load, with those bits as the file holds
  them (`StaticMemory.value`): two loads need not read the same value,
  as code may store between them, in another thread too. The report
  lists, for each kept object that the code stores into, the bytes that
  keep only some bits (`private_data.bits`). New cases in
  `cases/counters.S` and `cases/counters_x86_64.S` (`libcounters.so`:
  four opaque branches, a counter that steps by 2, two counters updated
  from each other, a byte that no store writes, and eight `keep_*`
  ones), in `DATA_CASES`; mutations `counter-all-bits`,
  `counter-byte-offset`, `counter-loads-any`, `counter-init-zero`,
  `counter-settle`, `counter-reads-all` and `counter-one-symbol`, and
  `data-store-slots` changes the code where it now is. `dat_store` of
  `cases/data.S` (two of its bytes stored with an argument) is now kept
  with the other two. `experiments/native_bcf/counters.c` writes the
  example of Deoptfuscator's README in C (three counters, three branches
  on their parity, in two functions that a loop calls): built for ARM64
  and x86-64 at `-O0` and `-O2`, the three branches are patched with the
  assumption in all four files, and at `-O2` the three copies that clang
  inlines into the loop too; none is without it, and the branches on the
  loop's value are left (read by hand at `-O2`). On the 88 builds of
  experiments/native_bcf/build_variants.sh with the assumption, every
  count is the same as before; the C runtime's `completed.0`, the one
  object dropped before for a store into it, now keeps bits 1 to 7.
  The CLI's and the MCP tool's descriptions of the assumption, and the
  tool's summary, say so.
- Known bits across blocks (`src/deopt/native/bits.py`, LLVM's
  `computeKnownBits` over claripy's expressions: add and sub with the
  carry, products, bitwise operations, shifts and rotates by a known
  amount, extracts, extensions, concatenations, byte reversals,
  remainders and quotients by a power of two, if-then-else; each rule
  checked against Z3 in `KnownBitsTest`). The propagation keeps, at a
  block's entry, the bits each register holds on every way in (from the
  phis its value names and the loads of private data that keep some
  bits; none for the flags' thunk) and its queries assume them: a
  counter carried round a loop in a register keeps its parity at the
  loop's head. The check of the stores of private data
  (`Check.register_bits`) knows the bits a word register holds on every
  way into a store's block (a call keeps only the callee-saved
  registers', a root and a block after one angr cannot run know none),
  computed again at each step of its fixed point: a counter loaded in
  one block and stored, plus 2, in the next is kept. New cases in
  `cases/counters.S` and `cases/counters_x86_64.S` (`opaque_counter_loop`,
  `_across` and `_saved`; `keep_counter_loop`, `_far`, `_split`, `_call`,
  `_rootloop`, and `keep_bits_flags` on x86-64), mutations `bits-first-way`,
  `bits-thunk`, `bits-load-all`, `check-bits-first-way`,
  `check-bits-call` and `check-bits-roots`.
  Fixed with it, an unsoundness of the counters under the assumption:
  the check took the constants of its registers, and a store's data,
  from the graph's ways in only. It now enters as a root (no value and
  no bit known) the landing pads that the LSDAs name (`unwinder_entries`
  reads them), every block of a function whose LSDA it cannot read, and
  the blocks after a reference into the middle of a block, and a store
  past such a reference or in such a function after a block's first
  instruction may store anything (`Check._entered`). The code before
  got the new `keep_counter_pad`, `_lsda`, `_inside` and `_next` patched
  on both instruction sets; mutations `check-entered-values`,
  `check-bits-entered`, `check-bits-lsda`, `check-bits-inside`,
  `check-after-inside-values` and `check-bits-after-inside`.
  The check also takes no way whose guard the bits of its block make
  false, and leaves out the stores of a block that no way reaches (but
  one past a reference into its block): while every store keeps the
  bits, no execution takes such a way. LLVM at `-O2` copies a counter's
  update into the side of a predicate that the counter's parity never
  takes, written for that parity (`ctr.2` of the cJSON counter build on
  ARM64 kept no bit without this). Cases `opaque_counter_side`,
  `keep_counter_maybe` and `keep_counter_within`, mutations
  `check-guard-undecided`, `check-unreached-first` and `check-every-way`.
  An object that keeps no bit is reported with the store that took its
  last bit, not its first.
  The propagation lists the values on a block's exits only for the
  registers whose symbols the sets at its entry name, as before the
  bits: with them it listed every register computed from a counter, at
  every exit, which was most of the time of a run on the cJSON counter
  build.
  In a pass after another, the scan of code not analysed leaves out the
  instructions that the check of the pass before ran and that no block a
  way reaches now holds (`Check.cut_off`): the patches before cut them
  off. Before, the `adrp`s on the sides that the first pass's patches
  cut off dropped every counter of the cJSON counter build in its second
  pass. Cases `opaque_counter_later` and `opaque_counter_cut`, mutations
  `check-cut-off` and `check-cut-off-reached`.
  A sum that holds a term more than once (claripy flattens `(x + y) +
  (x + y)`, which x86-64 at `-O2` computes with `add ecx, ecx`) has the
  bits of that term times its count (`opaque_counter_double`,
  `keep_counter_sum`; mutations `bits-add-same` and `bits-add-terms`).
  In a shared library or PIE, a reference of angr's that only
  instructions holding it as an immediate operand make, in blocks that
  do not make the load base plus it, is a number, not an address
  (`numbers` in `bcf.py`): the file is never loaded at 0. cJSON's UTF-16
  code points (0xd800 to 0xe000) fall in the x86-64 counter build's
  `.text`, and the check entered the blocks after them as roots and
  dropped `ctr.1` and `ctr.2`. A displacement or a shifted immediate is
  not one. Cases `opaque_counter_number`, `keep_counter_made` and
  `keep_counter_disp` (`abs_code` at 0x8000), mutations `numbers-made`,
  `numbers-immediate` and `numbers-none`; the report's assumption on
  where code is entered says so.
  `experiments/native_bcf/groundtruth.py` and `evaluate.py` take
  `--constants`, which follows any constant across blocks (an ARM64
  `adrp` hoisted out of the block that loads), off by default.
  `experiments/native_bcf/counterpass/` holds an LLVM 18 pass plugin of
  our own that adds opaque predicates on four internal counters to every
  block, to measure the counters on a whole library. On cJSON at `-O2`
  with `--assume-private-data`, 2 of its 962 predicates are left on
  ARM64 (952 before the known bits) and 13 of 875 on x86-64 (870
  before), of which 8 are cJSON's own branches that the ground truth
  marks through a byte register; the runs take 10,461 s and 11,991 s.
  Without the assumption 934 and 853 are left. At `-O0`, with it, none
  of the 1,104 is left on ARM64 and 79 on x86-64, all in functions
  that take an address in their frame; without it, all of them
  (results in experiments/native_bcf/README.md, "A counter pass on
  cJSON").
- experiments/native_bcf/parity.py: the parity of a condition, as the
  pass takes the parity of its counters (the low bits of its variables,
  over every assignment of them at once), and parity_shadow.py, which
  runs deobfuscate-so with it beside every query of the solver. Measured
  on five of the variants, it decides 1 to 31 % of the queries, never
  against the solver, and those are the ones the solver answers fastest;
  the solver is a small part of a run. It is not used
  (experiments/native_bcf/README.md, "Counters").
- experiments/native_bcf/build_variants.sh builds `cases/flat.c` (one
  function, the steps of the Collatz sequence) with each obfuscation of
  O-LLVM, Pluto, Hikari and Arkari (the plugins of ollvm-pass), and with
  all of a family's at once, at `-O0` and `-O2`, for ARM64 and x86-64
  (88 files); experiments/native_bcf/variants.py runs deobfuscate-so on
  each and counts, from the function's entry, the conditional branches
  and indirect jumps left (results in experiments/native_bcf/README.md).
- The mutation `stack-call-keeps` changes the code where it now is
  (`Frames.after_call` in `stack.py`, since the assumption on standard C
  functions moved it there); it named code that was no longer in
  `propagate.py`, so `mutate.py` stopped there. `keep_stack_call` catches
  it on both instruction sets.
- experiments/native_bcf/build_more.sh builds zlib, lz4 and libyaml, and
  cJSON with substitution, flattening, a second round or Pluto's mixed
  boolean-arithmetic, for ARM64, from pinned sources; the results are in
  experiments/native_bcf/README.md.
- `deoptfuscator check-branch` and the MCP tool `check_branch` ask whether
  one conditional branch or select of an ARM64 or x86-64 file is constant,
  optionally with facts the caller assumes about registers at the start of
  its block and a claim ("taken", "not-taken"): proven (the proof
  `deobfuscate-so` patches with), assumed (only if the facts hold), refuted,
  open or contradicted (`src/deopt/native/query.py`; the MCP server keeps
  the file's analysis between questions). Static only.
- `deoptfuscator check-block` and the MCP tool `check_block` ask whether a
  block can run once the branches `deobfuscate-so` proves constant are
  known: unreachable, with the branches proven to go the other way, or
  may-run, with a path of blocks from an entry to it.
- `experiments/native_bcf/mutate.py` removes each rule of the
  dead-computation fold in turn and lists the `keep_*` cases that fail.
- `experiments/native_bcf/`: a ground truth for O-LLVM-style builds (taint
  from the pass's globals) and a scorer. On the cJSON fixture, 6 of the
  1,275 branches the obfuscator inserted are left (99.5% removed); on a
  build with Pluto's bogus control flow, 55 of 2,334 (97.6%).
- `tests/fixtures/native/`: cJSON v1.7.18 built for ARM64 with and without
  the O-LLVM bogus control flow pass, and `cases.c`, soundness cases whose
  data-dependent branches must never be patched. Built by
  `scripts/make_native_fixtures.sh` from pinned sources.
- `tests/test_native.py` and `tests/elfmetrics.py` (static ARM64 metrics
  with capstone).

## [v2.5] - 2026-12-10

### Added
- Dex 037, 038 and 039 input, which d8 writes for apps with a higher
  `minSdkVersion` (dex 039 from 28). v2.4 stopped on it: `redex-all` read
  only dex 035, and its passes abort on code that uses the newer formats'
  features (interface methods with code, `invoke-super` of an interface
  method, call sites, method handles). Now the configs let `redex-all` read
  dex 035 to 039. For dex 037 and later the driver runs the whole config
  first. If `redex-all` stops because the code uses those features, it runs
  again with only the passes that Redex lets run on them:
  `DeoptfuscatorPass`, constant and copy propagation, register allocation
  and `ClassReorderingPass`. It says which passes it left out
  (`skipped_passes` and `dex_version` in `--json` output). Code that uses
  none of them gets every pass: the 2buntu fixture with its dex magic
  changed to 039 gives the same output as dex 035. An unknown dex version,
  or dex files of different versions, is an error that says so before
  `redex-all` runs.
- `DeoptfuscatorDeadValuesPass`, which the driver runs in place of
  `LocalDcePass` in that second run. It removes only constants, moves and
  integer arithmetic (no division or remainder) whose results are never
  read, so the predicates' constant loads go with their branches. On the
  dex 039 fixture, the output has 46 instructions instead of 56; other
  input does not run it.
- `tests/fixtures/dex039/`: counter predicates in our own smali, assembled
  as dex 039 next to a default method, an `invoke-super` of it, call sites
  and a method handle that names a counter, and
  `scripts/make_dex039_fixture.py`, which builds it.

### Changed
- Redex is built at `0b99e95` (2026-12-08), whose constant propagation,
  copy propagation, register allocation and class reordering declare dex
  039 support. On the 2buntu fixture, `config/aggressive.json` now leaves
  7,019 instructions instead of 7,010; the default config's numbers and
  the Obfuscapk fixture's are unchanged.
- `DeoptfuscatorPass` declares dex 039 support. It keeps a counter that a
  method handle names: a field handle reads or writes its field without a
  field instruction, which its analysis does not see.
- Both configs end with `ClassReorderingPass`, which puts each class after
  its superclass and interfaces, as the dex format requires.

### Fixed
- The agent tools showed `const-method-handle` with another member (the
  method with the handle's index), and `invoke-custom`, `invoke-polymorphic`
  and `const-method-type` without their references: androguard does not
  read the call site and method handle sections. They now read them from
  the dex file, and cross-references count a handle's target and a call
  site's bootstrap method.
- The driver of the release tarball used a `redex-all` on `PATH` before its
  own `bin/redex-all`, so on a Mac with Homebrew's v2.4 it ran that older
  engine without saying so. Now `bin/redex-all` comes first (after
  `--redex` and `$REDEX`). For dex 037 and later input, the driver also
  refuses a `redex-all` without `DeoptfuscatorDeadValuesPass` (asked with
  `--show-passes`): v2.4's does not stop at the passes that do not support
  such code (on the dex 039 fixture, it failed in the IR type checker
  instead).

## [v2.4] - 2026-12-09

### Added
- `deoptfuscator suggest-names APK [TARGET ...] [--model opus|sonnet|ID]`
  asks Claude, without an agent, for the original names of obfuscated
  classes, methods and fields (DeGuard's idea, with Claude as the model):
  one request per class family, with its declarations and bytecode,
  answered as JSON. It always reads Deoptfuscator's output: the APK is
  deobfuscated first (needs `redex-all`; cached by the APK's SHA-256 in the
  jadx plugin's layout). A name looks obfuscated when it is non-ASCII,
  one or two characters long or a Java keyword, or for a class a Windows
  device name in any letter case (`Con`, `aUX`: the 2buntu fixture has
  16). The names go to the names file, marked with the model, and never
  replace names recorded before. `--dry-run` writes the
  prompts and estimates the cost without sending anything; requests
  estimated above $0.50 need a confirmation or `--yes`. Needs the
  `anthropic` package: `pip install 'deoptfuscator[llm]'`. On 178
  library identifiers of the 2buntu fixture, `--model opus` gave 94.4% of
  the original names exactly ($1.31 at list prices) and `--model sonnet`
  81.5% ($0.59), one run each, so `opus` is the default. Those runs wrote
  every family to the prompt cache and read none back, so requests no
  longer use it: at the same token counts, $1.14 and $0.51.
- jadx plugin: **Suggest names with Claude** in jadx-gui's context menu
  for a class, method or field. It runs `deoptfuscator suggest-names` on
  the code jadx shows (Deoptfuscator's output): a dry run first, then a
  dialog with the estimated cost per model (choose Opus, the default, or
  Sonnet, or cancel), then the suggestions with their reasons; checked
  ones become jadx renames. Options `deoptfuscator.model` and
  `deoptfuscator.effort`.
  `suggest-names` reads a copy the plugin made as it is, takes targets from
  a UTF-8 file (`--targets-file`, since a JVM whose system encoding is not
  UTF-8 cannot pass non-ASCII names as arguments), and gives each
  suggestion's `descriptor` in its JSON result.
- CI: an `agent-tools` job runs `tests/test_agent.py` on Linux.
- `tests/eval_suggest.py` measures `suggest-names` on 178 Universal Image
  Loader identifiers in the 2buntu fixture
  (`tests/fixtures/2buntu/expected-names.json`, from the research
  branch's symbol recovery experiment): exact matches and sub-token F1,
  tokens and cost. `suggest-names`' JSON result says which model answered
  (`answered_by`), since another model can answer when one declines.

### Changed
- Project page: shows the jadx plugin. The hero names it, the results
  have the README's jadx table for the 2buntu fixture, the install
  section starts with it (from jadx's plugin list, or `jadx plugins
  --install`), and the footer links jadx's plugin list. Its agents
  section introduces `suggest-names` and the jadx action with the
  measured accuracy.

### Fixed
- Deobfuscating an APK that does not exist reports the missing file, not
  a missing `redex-all`: the input is checked before the tools.

## [v2.3] - 2026-12-08

### Added
- Windows (x86-64): releases attach `deoptfuscator-<tag>-windows-x86_64.zip`
  with `redex-all.exe`, built with MSYS2's MinGW-w64 toolchain (a build
  Redex calls experimental) and statically linked. The `windows` workflow
  builds it and runs the golden test with the packaged binary outside
  MSYS2, the jadx plugin in jadx-cli 1.5.7 (`tests/jadx_e2e.py`), and the
  agent tools' tests with the package installed by pip.
- jadx plugin: on Windows it also looks for `deoptfuscator.exe` in pip's
  `Scripts` folders, which python.org's installer leaves off `PATH`.

### Fixed
- `--json` output on Windows: the driver and the CLI write UTF-8 whatever
  the locale. Windows writes pipes in its ANSI code page, where printing an
  obfuscated name such as U+02BC raised `UnicodeEncodeError`, so the jadx
  plugin got no result. The driver also reads its report as UTF-8.
- jadx plugin on Windows: the command's `PATH` was not extended, because
  Windows names the variable `Path`.
- Error messages on Windows name the path: a `redex-all` that cannot be
  started is reported as `cannot run PATH: reason` (Windows' own message
  does not name it), and a missing file as `path: reason` instead of
  Python's quoted form, which doubles a Windows path's backslashes.

## [v2.2] - 2026-12-08

### Added
- jadx plugin (`jadx-plugin/`): jadx runs the `deoptfuscator` command on
  each APK it opens and loads the deobfuscated copy in its place, when the
  pass removed at least one counter field. Install it with
  `jadx plugins --install "github:Gyoonus:deoptfuscator:jadx-deoptfuscator"`
  (jadx 1.5.1 or later); releases attach its jar. On the 2buntu fixture,
  jadx 1.5.6's output goes from 15,433 to 6,481 lines of code and from 14
  errors to none. (First published as 18,524 lines, a count that included
  the stack traces jadx writes for the methods it fails on.)
- Homebrew tap, [Gyoonus/homebrew-tap](https://github.com/Gyoonus/homebrew-tap):
  `brew install gyoonus/tap/deoptfuscator` installs the macOS tarball,
  with `redex-all` on `PATH` and a `deoptfuscator` command that runs the
  PyPI package. Brew downloads are not quarantined. The README's quick
  start shows it.
- Project page in `site/`, published to GitHub Pages by the new `pages`
  workflow. Its control-flow graphs are real methods of the 2buntu
  fixture before and after deobfuscation, drawn by `scripts/make_cfg.py`
  (androguard and Graphviz), which also marks the blocks that no path
  reaches once the counters hold their initial values. Its native study
  animates three cJSON functions shrinking as `deobfuscate-so` (on
  `research/native`) patches their bogus control flow, drawn by
  `scripts/make_cfg_native.py` (capstone, pyelftools and Graphviz).

### Changed
- Tagline "Sound deobfuscation for AI agents" on the README, the
  project page's title and previews, the PyPI and plugin descriptions and
  the MCP Registry entry. The registry description now contains the word
  "deobfuscation", which registry searches match on; it reaches the
  registry with the next release. More PyPI and plugin keywords.
- Introductions say that native libraries are next, and point to the
  research prototype on `research/native`: the README, the project page,
  `docs/`, the PyPI, plugin and MCP Registry descriptions, and CLAUDE.md,
  which now asks every introduction to cover native code.
- The project page's footer, the release guide (`docs/releasing.md`) and
  CLAUDE.md's branch table mention native code too. CLAUDE.md's list of
  introductions adds release notes, the Homebrew tap's README, the
  repository's description and directory listings.
- README: links the project page.
- README: the server is listed in the MCP Registry
  (`io.github.Gyoonus/deoptfuscator`, from v2.1.1).
- README and project page: link the server's listing on
  [Glama](https://glama.ai/mcp/servers/Gyoonus/deoptfuscator).

## [v2.1.1] - 2026-12-06

Packaging only: the MCP Registry entry, and the PyPI page's install
commands. The package's code is the same as 2.1.0.

### Added
- MCP Registry entry, `server.json` (`io.github.Gyoonus/deoptfuscator`).
  The `pypi` workflow publishes it after the PyPI upload, with GitHub's
  OIDC token (no secret). The README carries the `mcp-name:` line the
  registry looks for in the PyPI description. `tests/test_agent.py` checks
  that the entry starts the server as the plugin does and names the
  package's version.

### Changed
- The plugin and the README install the MCP server from PyPI
  (`uvx deoptfuscator mcp`) instead of from GitHub. A first start with an
  empty cache took 2.3 s instead of 11 s and fills 155 MB of cache instead
  of 531 MB (most of it was the repository's history).
- README: the quick start runs the published image,
  `ghcr.io/gyoonus/deoptfuscator`, instead of building it first.
- Release workflow: when the release already exists with empty notes (for
  example, created on the web), it sets them from `RELEASE_NOTES_<tag>.md`.

## [v2.1] - 2026-12-06

Agent tools, PyPI and macOS. The DeoptfuscatorPass, its configs and the
pinned Redex commit are unchanged since v2, and so are its results.

### Added
- Claude Code plugin and marketplace (`.claude-plugin/`, `plugin/`):
  `/plugin install deoptfuscator --marketplace Gyoonus/deoptfuscator`
  installs the MCP server and the `analyze-apk` skill (workflow, limits,
  app text treated as data). `tests/test_agent.py` checks that it starts
  the server the README documents.
- `--json` for `deoptfuscator deobfuscate` and for the driver
  (`deoptfuscator APK`, `deoptfuscator.py`): the result as one JSON object
  with the pass's counts. `--report FILE` saves the pass's report from the
  driver. The exit status (0, 1 on errors, 2 on usage errors) is documented.
- The `deobfuscate` tool says when no counter field was removed, and the MCP
  server's instructions list what Deoptfuscator does not undo.
- On macOS, when `redex-all` fails and the bundle is quarantined (a browser
  download), the error gives the `xattr` command that unblocks it. The
  macOS tarball's `INSTALL.txt` now starts with it.
- README: what to do when the MCP server's first start takes too long.
- MCP server for agents, `deoptfuscator mcp` (`src/deopt/`): `deobfuscate`,
  `overview`, `list_classes`, `search`, `show` (bytecode with ids and
  recovered names), `xrefs`, `rename` (names kept in `app.names.json`,
  applied to overriding methods together, refused for platform overrides
  and clashes) and `export_names` (ProGuard mapping). Each tool is also a
  `deoptfuscator` subcommand (`deoptfuscator deobfuscate APK` included).
  `tests/test_agent.py` covers them.
- PyPI packaging: the `pypi` workflow publishes the package for each `v2*`
  tag with trusted publishing (see `docs/releasing.md`). The `package` job in `ci` builds the wheel and
  runs `tests/smoke_package.py` on it. The README is rewritten for PyPI at
  build time (relative links to GitHub).
- `tests/fixtures/2buntu/`: `LICENSE` (the app's MIT license),
  `LICENSE.Apache-2.0` and `NOTICE.txt` (the upstream source, bundled
  libraries and fonts, and what is still unknown).
- README: results on the Obfuscapk fixture. Redex's own cleanup removes
  every branch that `ArithmeticBranch`, `Goto` and `Reorder` insert, and
  the Limitations section now says so.
- README: an animated demo on the first screen (`docs/demo.gif`), made from
  real output by `scripts/make_demo.py`. The agent setup now comes first in
  the quick start.
- `pyproject.toml`: the `deoptfuscator` Python package and command,
  installable with `uvx --from git+https://github.com/Gyoonus/deoptfuscator`.
- `macos` workflow: builds and packages `redex-all` on Apple silicon and runs
  the golden test with the packaged binary (first passed on 2026-12-05).
- `CLAUDE.md` with the project's scope of work, build and test notes.
- `scripts/sandbox/`: scripts for an isolated KVM analysis VM whose egress is
  limited to `api.anthropic.com` (not yet run; see its README).
- `RELEASE_NOTES_v2.md`; README badges for CI and the latest release.
- `scripts/make_fixtures.sh`: builds open-source apps at pinned commits,
  obfuscates them with Obfuscapk's control-flow obfuscators and records
  metrics. Adds the ringdroid fixture (Apache-2.0); four Gradle-based apps
  are listed but not yet built. `test_golden.py` covers these fixtures.
- `tests/dexmetrics.py`: branch count and method size (mean, median, max).

### Changed
- `deoptfuscator.py`: the work is in `deobfuscate()`, which returns the
  output path and the pass's report. With `-v`, the output of `redex-all`,
  `zipalign` and `apksigner` now goes to stderr, so stdout only carries the
  result.
- `scripts/build_redex.sh` and `scripts/package_release.sh` also work on
  macOS; tarballs are named after the platform.
- Release workflow: can be run by hand for an existing tag
  (`workflow_dispatch`), lowercases the GHCR image name, uses
  `RELEASE_NOTES_<tag>.md` for new releases when present. It also builds
  the macOS (Apple silicon) tarball with the `macos` workflow and attaches
  it to the release.

## [v2] - 2026-12-01

A re-implementation; the command line and output are new.

### Changed
- **Reimplemented as a Redex pass.** `DeoptfuscatorPass` replaces the ART
  (Android 9) based analysis tools and the dex byte patcher of v1. It is
  compiled into `redex-all`, built from source at the commit in
  `REDEX_COMMIT`.
- **Rewrites are proven safe instead of assumed.** v1 replaced counter reads
  with their initial values on the assumption that both sides of every
  opaque branch are equivalent; they are not (the junk side differs, e.g. it
  divides by zero). v2 proves with a whole-program parity analysis that every
  write keeps each counter's initial parity, that branches only test parity,
  and that no read precedes initialization. Fields it cannot prove are left
  alone and reported.
- New driver (`deoptfuscator.py`): swaps the dex files in a copy of the APK,
  then zipaligns and signs it; no apktool. Options for the Redex config, keep
  rules, keystore, `--no-sign` and `--keep-workdir`.
- Results on the obfuscated 2buntu app: opaque branches 585 → 0 (v1 left
  56), instructions 19,940 → 7,345 (v1: 13,406).

### Added
- Dockerfile (multi-stage: Redex build, then a runtime image with the driver,
  zipalign, apksigner and dexdump).
- Golden test (`tests/test_golden.py`) on the 2buntu fixture, comparing v2
  with v1's 2020 output via `tests/dexmetrics.py`.
- Redex configs `config/default.json` (method bodies only) and
  `config/aggressive.json`, and keep-everything rules `config/keep-all.pro`.
- Per-run report `meta/deoptfuscator-report.json` (removed fields, kept
  candidates with reasons).
- `scripts/build_redex.sh`, `scripts/package_release.sh`, CI and release
  workflows. The release ships a Linux x86_64 tarball (built on Ubuntu 24.04).

### Removed
- The AOSP ART source tree, prebuilt 32-bit ART libraries and analysis
  binaries (`android/`), and with them the AOSP build and i386 runtime
  requirements.
- Git LFS: no large binaries are stored in the repository any more.
- The prebuilt `redex-all`, the bundled apktool and `launch.sh`.

## [v1] - 2022-06-16

The ART-based implementation described in "Deoptfuscator: Defeating Advanced
Control-flow Obfuscation Using Android Runtime (ART)", IEEE Access 10 (2022),
and shown at BlackHat Arsenal USA 2020. Kept at tag `v1`; its Git LFS
objects are no longer downloadable.

[Unreleased]: https://github.com/Gyoonus/deoptfuscator/compare/v2.5...HEAD
[v2.5]: https://github.com/Gyoonus/deoptfuscator/compare/v2.4...v2.5
[v2.4]: https://github.com/Gyoonus/deoptfuscator/compare/v2.3...v2.4
[v2.3]: https://github.com/Gyoonus/deoptfuscator/compare/v2.2...v2.3
[v2.2]: https://github.com/Gyoonus/deoptfuscator/compare/v2.1.1...v2.2
[v2.1.1]: https://github.com/Gyoonus/deoptfuscator/compare/v2.1...v2.1.1
[v2.1]: https://github.com/Gyoonus/deoptfuscator/compare/v2...v2.1
[v2]: https://github.com/Gyoonus/deoptfuscator/compare/v1...v2
[v1]: https://github.com/Gyoonus/deoptfuscator/tree/v1
