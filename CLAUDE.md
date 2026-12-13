# CLAUDE.md

Guidance for Claude (and other contributors) working in this repository.

## Project

Deoptfuscator v2 removes a specific Android control-flow obfuscation
technique: opaque predicates driven by `private static int` counter fields.
It is a [Redex](https://github.com/facebook/redex) pass,
`DeoptfuscatorPass` ([redex-pass/](redex-pass/)), that rewrites a counter only
after proving, with a parity (mod 2) analysis over the whole program, that the
rewrite preserves the app's behaviour. Redex's constant propagation and dead
code elimination then fold the predicates.

Native code (ARM64 and x86-64 `.so`) is the project's next target:
`deobfuscate-so`, a research prototype on `research/native`, removes
O-LLVM-style bogus control flow under the same rule.

The original ART-based implementation described in the IEEE Access 2022 paper
is kept at tag `v1`. Do not reintroduce its dependencies (AOSP build, prebuilt
ART libraries, Git LFS).

| Path | Contents |
|---|---|
| `redex-pass/` | `DeoptfuscatorPass`, and `DeoptfuscatorDeadValuesPass`, the dead-value cleanup the driver runs in place of `LocalDcePass` on code that uses dex 037 to 039 features (C++, compiled into `redex-all`) |
| `deoptfuscator.py` | Driver: swaps the dex files of an APK, runs `redex-all`, zipaligns and signs (`deobfuscate()` for callers) |
| `src/deopt/` | Agent tools: MCP server (`deoptfuscator mcp`) and CLI over an androguard model of the dex files, recovered-names store, name suggestions from the Claude API (`suggest-names`, in `suggest.py`; on Deoptfuscator's output only) |
| `src/deopt/native/` | `deobfuscate-so`: path prover and propagation prover over angr, folds of equivalent sides (`liveness.py`), stack slots (`stack.py`), where indirect jumps go (`jumps.py`), jumps threaded past a flattening dispatcher (`deflat.py`), relations between registers on every way into a block (`relations.py`), the bits an expression holds for every value of its inputs (`bits.py`), what depends on the instruction set and calling convention (`arch.py`), prototypes of standard C functions (`libc.py`), tables of addresses and private data the file only reads (`private.py`), branch patcher, `check-branch` for one branch with facts the caller assumes and `check-block` for whether a block can run (`query.py`) (`[native]` extra) |
| `experiments/native_bcf/` | Ground truth (taint from the obfuscator's globals), scorer for native runs, mutation tests of the rules of the fold, of the stack slots, of the indirect jumps, of the selects, of the threading, of what the file fixes about memory and of the check of tables and of private data (`mutate.py`), builds of other libraries and of harder variants (`build_more.sh`) |
| `pyproject.toml` | Python package `deoptfuscator` (packs the driver as `deopt/driver.py`) |
| `.claude-plugin/`, `plugin/` | Claude Code marketplace and plugin: the MCP server (`uvx deoptfuscator mcp`, from PyPI) and the `analyze-apk` skill |
| `jadx-plugin/` | jadx plugin (Java 11, Gradle): runs the `deoptfuscator` command on each APK before jadx loads it, and in jadx-gui adds "Suggest names with Claude" (`deoptfuscator suggest-names`) to the code's context menu; its jar is attached to releases (`release.yml`) |
| `config/` | Redex configs (`default.json`, `aggressive.json`) and keep rules (`keep-all.pro`) |
| `site/` | Project page on GitHub Pages (`pages` workflow): `index.html`, `og.png` (social preview), `logo.png` (400 × 400 logo, for directories that list the MCP server), `cfg-data.js` (made by `scripts/make_cfg.py`) and `cfg-native.js` (made by `scripts/make_cfg_native.py`) |
| `scripts/` | `build_redex.sh` (build), `package_release.sh` (release tarball; the Windows zip in MSYS2), `make_demo.py` (README's `docs/demo.gif`), `make_cfg.py` (the project page's control-flow graphs), `make_cfg_native.py` (its native study's shrinking graphs, from `research/native`'s `deobfuscate-so` output), `make_dex039_fixture.py` (the dex 039 fixture, with smali), `make_native_fixtures.sh` (native fixtures) |
| `tests/` | `dexmetrics.py`, `elfmetrics.py`, `test_golden.py`, `test_agent.py`, `test_native.py`, `smoke_package.py` (installed wheel), `jadx_e2e.py` (the jadx plugin in a real jadx-cli), fixtures |
| `REDEX_COMMIT` | Pinned Redex commit |

## Scope of work

Work on:

- the code in this repository;
- Android apps whose licenses allow it and that the maintainer obfuscated
  themselves (test fixtures and evaluation data);
- static analysis of publicly available malware samples, **only inside the
  isolated analysis VM** described in [scripts/sandbox/](scripts/sandbox/).

Rules:

- Do not execute any APK, on a device, an emulator or the host. Analysis is
  static only, including for malware samples inside the VM.
- Do not handle malware samples anywhere except inside the isolated analysis
  VM.
- Do not work on anything related to the maintainer's employer (KT): its
  systems, code or data.
- Do not connect to external hosts during a task. Installing required packages
  and tools, and downloading open-source app sources, is fine, but do it
  before starting a task step, not in the middle of one.
- Do not guess when unsure. Leave a `TODO` that says what is unknown.
- Do not name the commercial obfuscator whose output the 2buntu fixture comes
  from in public files of this repository; describe the technique instead.
- Do not commit secrets (keystores other than the bundled debug key, API
  keys, tokens).

## Branches and roles

Development and research run in separate sessions, on separate branches.

| Branch | What it holds |
|---|---|
| `main` | The released tool: the pass, the driver, the agent tools, the plugin, packaging, CI, user docs and tests |
| a branch off `main` (a Claude Code session's own branch is fine) | Development work on the above, merged into `main` by pull request |
| `research/experiments` | Experiments and their write-ups under `experiments/` (formerly `exp/oss-cfg-matching`) |
| `research/native` | Deobfuscation of native code (ARM64 and x86-64 `.so`): `deobfuscate-so` |

- A new research topic gets its own `research/<topic>` branch off `main`.
  Do not create `exp/` branches.
- Changes reach `main` only through pull requests, research code included.
- A session pushes only to its own role's branches. Work for the other role
  goes to it as a note, not a commit: for example, experiment numbers in the
  README that a code change affects, or a tool feature an experiment needs.
- Links from `main` to research work use the `research/` branch names.

## Build

Redex is built from source at the commit in `REDEX_COMMIT`, with the pass
copied in:

```sh
# Dependencies (Ubuntu 22.04 or later): see the Dockerfile for the full list.
scripts/build_redex.sh [SRC_DIR] [BUILD_DIR]   # default build/redex-src, build/redex-build
export REDEX=$PWD/build/redex-build/redex-all
```

- The first build compiles all of Redex (about an hour on 4 cores).
- After changing files in `redex-pass/`, re-running the script only
  recompiles the pass and relinks (seconds).
- Redex adds every `opt/*` directory to the include path, so the pass
  directory must exist before the first configure; the script and the
  Dockerfile take care of this.

Docker builds the same thing: `docker build -t deoptfuscator .`

On Windows, the script runs in an MSYS2 MINGW64 shell (Redex calls this
build experimental, and links `redex-all.exe` statically). The `windows`
workflow builds, packages and tests it there; nobody has built it on a
Windows PC yet.

## Test

```sh
python3 tests/test_golden.py
```

- Needs `redex-all` (on `PATH` or `$REDEX`), `zipalign`, `apksigner` and
  `dexdump`.
- Runs v2 with both configs on `tests/fixtures/2buntu/obfuscated.apk` and
  compares it with the obfuscated input and with v1's 2020 output, using
  `tests/dexmetrics.py` (static `dexdump` disassembly; nothing is executed).
- Expected: all opaque branches and counter updates removed, no methods lost
  with the default config, outputs signed. It also runs the same APK with
  its dex magic changed to 039, which must give the same output (its code
  uses no dex 037 to 039 feature, so every pass runs).
- Also runs v2 on `tests/fixtures/dex039/obfuscated.apk`: counter
  predicates in our own smali, assembled as dex 039 next to default
  methods, call sites and a method handle that names a counter (which must
  be kept). It also checks that `DeoptfuscatorDeadValuesPass` removes the
  predicates' dead constant loads. Regenerate it with
  `scripts/make_dex039_fixture.py`.
- Also runs v2 on the Obfuscapk fixtures in `tests/fixtures/obfuscapk/`
  (open-source apps; see `tests/fixtures/README.md`). It checks them against
  the metrics recorded in each `expected.json`.
- Regenerate those fixtures with `scripts/make_fixtures.sh`: first
  `--fetch` (network), then without it (offline).
- Inside the image: `docker run --rm --entrypoint python3 deoptfuscator
  /opt/deoptfuscator/tests/test_golden.py`
- Agent tools: `python3 tests/test_agent.py` (needs `androguard` and `mcp`,
  e.g. `pip install -e .`; its deobfuscate tests need `redex-all`). It
  parses the 2buntu fixture, checks renaming rules and drives the MCP server
  over stdio. It tests `suggest-names` with a stand-in for the Claude API,
  and the request the `anthropic` package builds over a mock transport
  (`pip install -e '.[llm]'`; skipped without it): nothing is sent.
- `suggest-names` accuracy: `python3 tests/eval_suggest.py --model MODEL`
  scores its suggestions against `tests/fixtures/2buntu/expected-names.json`
  (178 library identifiers). It sends requests to the Claude API and costs
  money: run it with `--dry-run` first, and only with the maintainer's
  go-ahead. Never in CI.
- Plugin: `claude plugin validate .` (the missing `version` is deliberate:
  the plugin and its skill follow the default branch's commits; the MCP
  server it starts is the `deoptfuscator` package from PyPI).
- jadx plugin: `gradle -p jadx-plugin build` (Gradle 8, JDK 11 or later; no
  wrapper is committed). Its tests use a stand-in for the `deoptfuscator`
  command, so they need neither `redex-all` nor Python. The jar's version is
  `__version__` from `src/deopt/__init__.py`. They do not run on Windows,
  where the `windows` workflow runs `tests/jadx_e2e.py` instead: jadx-cli
  with the plugin, the real `deoptfuscator` command and `redex-all`
  (`python3 tests/jadx_e2e.py --jadx JADX/bin/jadx --plugin-jar JAR` runs
  it anywhere).

- Native: `python3 tests/test_native.py` (needs angr: `pip install -e
  '.[native]'`). It runs on the ARM64 fixtures and on the x86-64 ones (in
  `x86_64/` subdirectories). The soundness cases in
  `tests/fixtures/native/cases/` must never have a `keep_*` branch patched
  (but by a later pass, past a jump an earlier one threaded, where the
  test lists it in `LATER_BRANCHES`, checked by hand).
  The cJSON fixtures take about 2 hours on 4 cores (`test_bcf` 86
  minutes, `test_plain` 43, run apart; the rest 31);
  `DEOPT_NATIVE_QUICK=1` skips them. Regenerate the fixtures with `scripts/make_native_fixtures.sh`
  (`--fetch` first).
- Fold, stack, jump and select rules: `python3
  experiments/native_bcf/mutate.py` removes each rule in turn and lists
  the `keep_*` functions that get a branch or a select patched without
  it.

When changing the pass, also check its report (`--report FILE`, or
`--keep-workdir` and then `out/meta/deoptfuscator-report.json`): every
removed field must be justified, and kept candidates must have a reason.

## Conventions

- Commit messages: imperative subject, wrapped body explaining why.
- Every introduction presents the project as covering Android apps and
  native code: the README, the project page, `docs/`, release notes, the
  PyPI, plugin and MCP Registry descriptions, the Homebrew tap's README
  ([Gyoonus/homebrew-tap](https://github.com/Gyoonus/homebrew-tap)), the
  repository's description, directory listings and this file. Until
  native support is on `main`, say what it is: a research prototype on
  `research/native`, linked with that branch name.
  Text that tells users or agents what the released tool does (the skill,
  MCP tool descriptions, `--help`) describes only that.
- Keep the README's results table in sync with `tests/test_golden.py`, and
  the project page (`site/index.html`) in sync with the README's numbers.
  After a change to the pass, re-run `scripts/make_cfg.py`. The page's
  research section quotes the write-ups on the `research/` branches: when
  their numbers change, the research session sends a note and the page is
  updated on `main`, with `scripts/make_cfg_native.py` re-run when
  `deobfuscate-so`'s output changes.
- The DeoptfuscatorPass must stay sound: never rewrite a field the analysis
  cannot prove safe. Prefer leaving a predicate in place over guessing.
- The same holds for the native provers: patch a branch only when every
  execution is covered by the proof. Add a `keep_*` case to
  `tests/fixtures/native/cases/cases.c` for every unsoundness found (or to
  an assembly file there, such as `jumps.S`, when the case needs a layout
  the compiler does not give). angr's graph is a hint, not the program:
  it starts a function at a jump table's base and at code after a return,
  takes the bound of a table's index from the paths it happens to look
  at, and leaves some jumps open. So the path prover checks every
  indirect jump outside the PLT (`jumps.py`, `PathProver.targets`), again
  on the graph that has all the edges found so far, until nothing is
  added, and the graph is built again when a target is not the start of a
  block, while each build lists a target the builds before were not given
  (on x86-64 angr starts no block after an indirect jump, so each level of
  jumps that only lead to each other takes a build; at most `BUILDS`). A
  target a build was given that still starts no block (in a literal,
  inside an instruction) does not stop its propagation (`_settle`), or
  jumps that only the propagation lists would wait for the last build.
  Once a jump is listed, code that only its targets lead to is a
  case, not a root (`Graph._cases`); taking roots away adds no way in, so
  the targets listed before are kept (computing them again from paths
  that stop earlier lost patches on cJSON's x86-64 build).
  Code that a jump whose targets cannot be listed may reach is
  found by address (`Graph.anywhere` in `bcf.py`), between the entries
  that are surely functions (function symbols, `.eh_frame`, targets of
  direct calls), not by angr's function, and no branch or select in it is
  proven. Code outside the file may enter at a function entry and at
  every address that data or code refers to: angr's references, and
  every code address a relocation writes (angr misses some, into the
  middle of a function; `Graph.referenced`), but in a shared library or
  PIE not a number: a reference only from instructions that hold it as
  an immediate operand, in blocks that do not make the load base plus it
  (`numbers` in `bcf.py`; not a displacement or a shifted immediate,
  which may be added to the base: cases `opaque_counter_number`,
  `keep_counter_made`, `keep_counter_disp`, mutations `numbers-*`). A call is not taken to return after it when the function it
  calls stores into its return address (x86-64) or returns to an address
  other than the x30 it started with (ARM64), or jumps to one that does,
  through the PLT or a tail call (`Graph.move_returns`): the callers' code
  is then treated like that of such a jump, and nothing is patched in the
  bytes after the call, not even by a fold, as the return may land inside
  an instruction. For liveness, a jump is a tail call only to such an
  entry or to a PLT stub. Do not use claripy's `identical()` to compare
  expressions: it also holds for distinct symbols of one size (use
  `common.same()`). Every solver query has a time limit
  (`common.SOLVER_TIMEOUT`; mixed boolean-arithmetic can keep Z3 busy
  for hours), and a query out of time proves nothing: a condition may
  hold (`may_hold`), the values are not known (`solutions`). Make solvers
  with `new_solver()`; angr does not ask its own (`LAZY_SOLVES`), as the
  provers read every successor. Its cases are in `cases/timeout.S` and
  `cases/timeout_x86_64.S`, with a mutation. A division or a remainder
  by a constant power of two, a shift right and back and the bits of a
  mask taken away are written as the shifts and masks they equal as
  each of VEX's temporaries is written (`common.shifts`, in
  `blank_state`): Z3 can take far longer over a division or a product
  (ARM64 at `-O0` takes a parity with `udiv` and `msub`). Each identity
  is proven in the test (`DivisionTest`). A rewrite of the threading
  (`rewrite_fork`, `rewrite_indirect`) asks the solver each question once
  in a search for new code, and no more, at any place it may start,
  after `LATE` queries out of time (a limit of time: it only turns
  candidates down).
  Do not use capstone's `regs_access()` for liveness: 5.0.7 reports
  `cmp w8, #10` as writing w8 and reading nothing (use
  `Liveness.effects()`, from VEX).
  A shared library or PIE is analysed at address 0: a load on a folded
  side is from the file only at an address the code made from its own
  (`adrp`, `lea rip`), never from an immediate or the propagation's
  constants (`Liveness.entries()`). In the provers such an address
  (`adrp`, `adr`, `lea rip`, a literal or rip-relative operand, a
  return address) is the symbol `base` (any page below 2**63) plus its
  address at 0 (`common.load_base`, lifted without VEX's optimizations,
  which would fold the constant past the hook), a load reads the file
  only at `base` plus a constant (`common.rebase`), and a jump goes to
  `base` plus its target; a constant address is absolute, not in the
  file. Indirect jumps are found by their instruction
  (`Arch.is_jump_register`), not by VEX's target, which may be a
  constant it folded. Its cases are in `cases/base.S` and
  `cases/base_x86_64.S`, with mutations.
  Each rule of a fold needs a `keep_*` case in `cases/fold.S` (ARM64) or
  `cases/fold_x86_64.S` that fails when the rule is removed, and a mutation
  in `experiments/native_bcf/mutate.py` that shows it. The same holds for
  each rule of `stack.py`, with its cases in `cases/stack.S` and
  `cases/stack_x86_64.S` (the path prover starts each path from the
  propagation's slots at its first block and keeps the frame with the
  same rules, `PathProver.seed`: cases in `cases/paths.S` and
  `cases/paths_x86_64.S`), for each rule of the indirect jumps
  (`cases/jumps.S`, `cases/jumps_x86_64.S`) and for the selects
  (`cases/select.S`, `cases/select_x86_64.S`). A select is patched only
  into the instruction it always is, between registers; the test checks
  each such patch against the select with VEX. Each rule of the
  threading (`deflat.py`) needs a case and a mutation too
  (`cases/deflat.S`, `cases/deflat_x86_64.S`): a jump, or a select of the next state, is
  retargeted only past code that every input takes the same way (at
  least one conditional branch decided, each with one feasible side),
  that loads only from the frame above the stack pointer (on x86-64,
  from its 128-byte red zone up; not from a constant address: the file
  is analysed at base 0, not where it runs) or bytes that every way to
  the jump read since the last call or system call (`Propagator.read`,
  the intersection of the ways' lists; not a guarded load, which may not
  run: a load that ran did not fault; cases `keep_thread_read_*`,
  mutations `read-*`) or, before any branch with both sides feasible,
  any bytes the new code loads again with a copy of the load's
  instruction after those it keeps, which the check finds loading as
  many bytes from the same address, in order, on every execution (cases
  `opaque_thread_copy*`, `keep_thread_copy_*`, mutations `copy-*`),
  stores only into that same
  part of the frame, at an offset known from the frame's start and not
  above it, and whose register,
  flag and frame byte writes are dead at the new target (but a register
  byte a jump's walk writes that holds there, for every execution, the
  value it holds at the jump: `_unchanged`; that value is not known for
  a byte dead where the jump's block starts that an earlier rewrite of
  the pass may have left changed on a way there, `_taint`, from where it
  goes on until written, past calls, every byte for a rewrite that is
  not a jump; cases `keep_thread_same_*`, mutations `same-*`). A frame byte is
  dead where every way from there, on the code before any threading,
  stores it again before it may be read, or returns: escaped frames (but
  for an escape only by freeing the frame: slots that hold addresses in
  it dropped as the stack pointer goes back to its start, past the red
  zone on x86-64), loads at unknown offsets (but one through a merged
  pointer with a bound, `Frames.upper`, reads only the bytes below
  the bound plus its size: `keep_thread_slot_bound`, mutations
  `thread-slot-bound*`), calls (but to a standard C function whose arguments
  fit in registers), tail calls before the frame is freed and unknown code
  read it; a store counts only if nothing before it in its block may
  leave the block (a division traps), unless the solver shows no
  execution does (a division by 2). A branch put in place of a select
  tests the select's condition, checked with the solver where it is not
  the select's own place (a tail several blocks share). An indirect jump
  listed with one or two targets is rewritten into the instructions
  before it that are kept, then a jump, or a branch and a jump
  (`rewrite_indirect`): the branch holds exactly when the jump goes to
  its target (where the code runs), the stores are the same, every
  register byte and flag live at a target holds the same value, and
  nothing dropped stores, leaves the block or may fault. Its cases are in
  `cases/indirect.S` and `cases/indirect_x86_64.S`, with mutations. A
  jump, or a block's way into the next, whose walk meets one branch with
  both sides feasible is rewritten the same way into a branch and a jump
  (`rewrite_fork`) only when each side goes on to a place where the
  changes are dead and a branch is decided before the fork or on one
  side; the branch may test a compare copied from the function, whose
  flags are then dead at both places; on x86-64 nops after a jump are
  room only if nothing may enter them; and every register byte and flag
  dead where the block starts and not written before the new code holds
  a fresh symbol in its check (a jump threaded before may skip its
  write). The relations between registers (`relations.py`: the same
  expression of other registers on every way in, none at a root, past a
  call or after code not analysed) are guards of the walks. On ARM64 a
  skipped write of x18 is not taken as read at a return only where no
  root that reaches the block reads x18 before it writes it. A fork also
  needs a decided branch that is still a conditional branch, not one
  patched before, and while another pass follows, the forks of a
  function wait for a pass that threads nothing else in it
  (`defer_forks`). Their cases
  are in `cases/deflat.S` and `cases/deflat_x86_64.S`, with mutations. A
  pass that
  threads a jump is followed by another on its output (`PASSES` in
  `bcf.py`): a dispatcher only the entry still falls into then has one
  state, and its branches are proven. A walk runs the blocks of the
  graph, not VEX's: a branch proven in the same pass is nops now, which
  VEX runs on into the next block, so its block is cut where another
  block of the graph starts (`opaque_flat_merged`). A later pass keeps
  the roots of the pass before (code outside the file still enters
  there), and takes no new root at a block with no known way in or at a
  start of a function that angr only guesses, as the patches before cut
  those off (`Graph.roots_before`; `keep_root_later`, mutation
  `roots-before`). For the same reason the check of tables and private
  data in a later pass leaves out of its scan of code not analysed the
  instructions that its check in the pass before ran and that no block a
  way reaches now holds (`Check.cut_off`; `opaque_counter_later`,
  mutation `check-cut-off`). The propagation passes nothing
  along an exit whose guard is false for the values at its block's entry
  (as conditional constant propagation does; the block's exits are looked
  at again when its entry changes), unless another exit goes to the same
  place: its cases are in `cases/edges.S` and `cases/edges_x86_64.S`,
  with mutations. A register may also have a set of values at a block's
  entry (at most `VALUES` in `propagate.py`): the union of its ways'
  sets, each narrowed under the guards of every exit to that place and
  the sets of the block the way leaves; a way whose values are not
  listed (an unknown, too many, a solver out of time, a call's return)
  leaves none, and the flags' thunk, which a merge rebuilds, has none. A
  set of one value is that constant, and the queries at a block assume
  its sets (`Propagator.assumptions`, also in the threading's walks).
  Its cases are in the same files, with mutations. The path prover gives
  up a path through an edge that two exits of a block take (a branch to
  the next instruction), as each exit's state holds its own guard
  (`keep_set_both_exits`). Liveness follows
  registers byte by byte (VEX offsets) and the x86-64 flags one by one: a
  partial register write
  (`mov cl, 1`) writes only its bytes, and VEX reads a whole register and
  narrows it (`64to8`), so a read counts only the bytes the narrowing
  keeps; `inc` and `dec` keep CF. On x86-64, do not let CFGFast scan gaps
  (it decodes from the middle of instructions). Add a function to
  `libc.py` only with its C11 prototype (or the one glibc's headers
  declare for a reserved name), and put it in `KEEPS` or `MAKES` if it
  keeps a pointer it is given or stores one through an argument, in
  `RETURNS` if it returns a pointer into what an argument points to, and
  in `COPIES` if it may copy bytes from one argument's object into
  another's. Those lists are for an assumption made only when asked
  (`--assume-libc-pointers`, `LIBC` in `bcf.py`, `Frames.after_call` in
  `stack.py`): a standard function reads and writes the caller's frame
  only through the pointers passed to it and keeps none. Each rule of it
  needs a case (`cases/assume.S`, `cases/assume_x86_64.S`, run with and
  without the assumption) and a mutation too.
  The assumption on tables of addresses (`--assume-private-tables`,
  `TABLES` in `private.py`) reads a run of slots that the dynamic linker
  fills with the load address plus an offset as those values, but only
  for the runs that a taint analysis over the settled graph clears: no
  store may write into one, and no address in one may leave the code
  (stored outside a frame slot, passed to a call, a tail call or a system
  call, returned, live at a trap, at a jump not listed or at code not
  analysed); the graph is then settled again without the others. Each
  rule of that check needs a case (`cases/tables.S`,
  `cases/tables_x86_64.S`, or `cases/tables_apart.S` and
  `cases/tables_apart_x86_64.S` for those that need a file of their own;
  run with and without the assumption, `TABLE_CASES` in the test) and a
  mutation too. A load from a kept table gives its entries, the code
  addresses in it: an entry at one of those ways out lets code outside
  the file enter there (`Check.leaving`). The slots of the other kept
  tables are not a reference to their targets, which are then entered
  only by the jumps that list them, unless another relocation points to
  one, angr saw code other than a load from a table refer to it, code not
  analysed may make its address or jump to it (`scan_targets`), or the
  unwinder may resume at a landing pad (`entered`); the graph is then
  settled again with those as references. A word that no relocation
  writes is a number, not an address (the file is loaded at a base the
  code does not know).
  The provers read memory only where the file fixes it
  (`jumps.StaticMemory`, also in the path prover's branch proofs): bytes
  in a segment the program cannot write that nothing else writes either
  (`jumps.written`: each relocation's, a copy relocation's whole object,
  the dynamic section, which glibc's dynamic linker changes in place
  although cle shows it read-only under PT_GNU_RELRO, and the words at
  DT_PLTGOT). A load of bytes in a segment the program cannot write, at
  an address the code made from its own, gives one symbol for those
  bytes wherever it runs, in the propagation and in the threading's walks
  (`StaticMemory.fixed`): whatever the dynamic linker wrote there, they
  hold one value while the code runs (cases `opaque_rom_same`,
  `keep_rom_*` in `cases/edges.S` and `cases/edges_x86_64.S`,
  `opaque_thread_rom` in the deflat files; mutations `rom-*`). The
  assumption on private data (`--assume-private-data`,
  `DATA` in `private.py`, only in a shared library or PIE) also reads, as
  the file holds them, the objects of writable data with no exported
  symbol and no byte that something but the code writes (a symbol's
  object, or a run of bytes between where a symbol starts, a section
  starts or ends, and where something writes), for those that the same
  check clears. An object that the code stores into at an address it
  made from its own plus a constant keeps only the bits of the file that
  every such store writes again (Deoptfuscator's counters:
  `Check.kept_bits`), each byte of a store being its value's byte at the
  same offset, with a load in the store's block reading the bits kept
  (any value from other memory) and a register what it holds from the
  blocks before (below); the bits are taken away until every store
  keeps them, and the graph is settled again with what is left until the
  check keeps the bits it was settled with (`bcf._prepare`). The provers
  read each load of such a byte as a symbol of its own with those bits
  (`StaticMemory.value`): two loads need not read the same value.
  A register holds, at a block's entry, the bits it holds on every way
  in (`bits.py`, LLVM's known bits, each rule checked against the solver
  in `KnownBitsTest`; a sum that holds a term twice is twice it,
  `opaque_counter_double`, mutation `bits-add-same`): in the propagation, from the phis it names and
  the loads of bytes that keep some bits, not for the flags' thunk, and
  its queries assume them (`Propagator.assumptions`); in the check of
  the stores, for the word registers (`Check.register_bits`), none at a
  root or after a block angr cannot run, and past a call only the
  callee-saved registers'. The check enters as a root, with no value and
  no bit known, the landing pads that the LSDAs name and every
  instruction of a function whose LSDA it cannot read
  (`unwinder_entries`), and a store past a reference into the middle of
  its block may store anything, and the blocks after it are entered as
  roots too (`Check._entered`). It takes no way whose guard the
  bits of its block make false (`Known.boolean`), and leaves out the
  stores of a block that no way reaches, but one past a reference into
  it.
  Each rule needs a case (`cases/data.S`,
  `cases/data_x86_64.S`; `data_exec`, the same built as an executable
  linked where it runs, copies an object of `libdata_lib.so`; counters
  in `cases/counters.S` and `cases/counters_x86_64.S`; run with
  and without the assumption, `DATA_CASES` in the test) and a mutation
  too.
