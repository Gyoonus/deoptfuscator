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
  (at most 4 times) with the targets of a jump that lands where angr starts
  no block. Code that a jump with no list may reach is found by address,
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
- MCP server for agents, `deoptfuscator mcp` (`src/deopt/`): `deobfuscate`,
  `overview`, `list_classes`, `search`, `show` (bytecode with ids and
  recovered names), `xrefs`, `rename` (names kept in `app.names.json`,
  applied to overriding methods together, refused for platform overrides
  and clashes) and `export_names` (ProGuard mapping). Each tool is also a
  `deoptfuscator` subcommand (`deoptfuscator deobfuscate APK` included).
  `tests/test_agent.py` covers them.
- PyPI packaging: the `pypi` workflow publishes the package for a `v2*` tag
  with trusted publishing (not run yet: Actions is locked for the account;
  see `docs/releasing.md`). The `package` job in `ci` builds the wheel and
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
  the golden test with the packaged binary (not run yet: Actions is locked
  for the account).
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
  output path and the pass's report; the command line is unchanged.
- `scripts/build_redex.sh` and `scripts/package_release.sh` also work on
  macOS; tarballs are named after the platform.
- Release workflow: can be run by hand for an existing tag
  (`workflow_dispatch`), lowercases the GHCR image name, uses
  `RELEASE_NOTES_<tag>.md` for new releases when present.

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

[Unreleased]: https://github.com/Gyoonus/deoptfuscator/compare/v2...HEAD
[v2]: https://github.com/Gyoonus/deoptfuscator/compare/v1...v2
[v1]: https://github.com/Gyoonus/deoptfuscator/tree/v1
