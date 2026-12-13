# Test fixtures

All fixtures are used for static analysis only: they are rewritten by
Deoptfuscator and disassembled (`dexdump` for apps, capstone for native
libraries), never executed.

## `2buntu/`: counter-based control-flow obfuscation

| File | What it is |
|---|---|
| `obfuscated.apk` | The 2buntu Android app (`com.nsr.story`, version 1.1.7), protected with counter-based control-flow obfuscation |
| `v1-deobfuscated.apk` | Output of Deoptfuscator v1 (ART-based) for that APK, 2020-04-06 |
| `expected-names.json` | Original names of 178 Universal Image Loader classes, methods and fields in the app (36, 73, 69), keyed by their descriptors in Deoptfuscator v2's output |

- Source: provided by the maintainer from the 2020 Deoptfuscator
  experiments. The app is
  [2buntu/2buntu-android-app](https://github.com/2buntu/2buntu-android-app).
  Its version and its own classes match commit `4b05f1b`. The APK's
  package name differs from the source's.
- License: the app is MIT (`LICENSE`). The bundled Universal Image Loader,
  Commons IO and support library code are Apache-2.0 (`LICENSE.Apache-2.0`),
  and the bundled Ubuntu fonts are under the Ubuntu Font Licence.
  `NOTICE.txt` gives the details and what is still unknown (TODO: who built
  the APK and from which commit, the Commons IO version, the font licence
  text).
- Used by `GoldenTest` in [../test_golden.py](../test_golden.py).
- `expected-names.json` comes from the research branch's symbol recovery
  experiment: `experiments/symbol_recovery/libnames.py` matched the app's
  copy of Universal Image Loader with the library's source
  (`results/libnames_v2.pairs.json` on
  [research/experiments](https://github.com/Gyoonus/deoptfuscator/tree/research/experiments/experiments/symbol_recovery)).
  It keeps the identifiers `llmnames.py` scores: no merged class, no
  anonymous class, no constructor, no `access$` method, no name with a
  `$`, no name the obfuscator left unchanged, and method names without
  the library build's `$xxxxxxxx` suffix. Used by
  [../eval_suggest.py](../eval_suggest.py), which measures
  `suggest-names`. The matching was not checked by hand. One entry looks
  doubtful: `Lo/ˎ;->ˋ()I`, expected to be `getMaxFileCount`, is a static
  synthetic method that returns the constant 1 (TODO: check the
  matching). It is kept, so that the set is the experiment's.

## `dex039/`: counter-based predicates in a dex 039 file

| File | What it is |
|---|---|
| `src/org/deoptfuscator/fixture/*.smali` | The sources: four small classes written for this fixture |
| `obfuscated.apk` | `classes.dex` (dex 039) assembled from them, and a binary `AndroidManifest.xml` (`minSdkVersion` 28); not signed |

- Source: our own code, under this repository's MIT license. Nothing in it
  comes from an app or an obfuscator: the counters and parity tests are
  written in the technique's shape (`x = (y + k) % 128`, then a test of
  `x % 2`), as in the 2buntu fixture.
- What it holds, besides the predicates: what the dex format allows only
  from dex 037 (an interface method with code, `Shape.describe()`, and an
  `invoke-super` of it), dex 038 (`invoke-custom`, `invoke-polymorphic`)
  and dex 039 (`const-method-handle`, `const-method-type`). The method
  handle names the counter `Handles.c`, which Deoptfuscator must keep:
  a field handle reads its field without a field instruction.
- Made by [scripts/make_dex039_fixture.py](../../scripts/make_dex039_fixture.py)
  with smali 2.5.2 (`--api 28`, which writes dex 039); the script's
  docstring says how to fetch smali from Maven Central. The same sources
  and smali version give the same APK.
- Used by `Dex039FixtureTest` in [../test_golden.py](../test_golden.py) and
  `Dex039Test` in [../test_agent.py](../test_agent.py).

## `obfuscapk/`: Obfuscapk control-flow obfuscation

Made by [scripts/make_fixtures.sh](../../scripts/make_fixtures.sh) from the
apps listed in [scripts/fixtures/apps.tsv](../../scripts/fixtures/apps.tsv).
Each app is built from source at a pinned commit, obfuscated with
[Obfuscapk](https://github.com/ClaudiuGeorgiu/Obfuscapk) (MIT; checked out at
`8ac7cf4`), and processed with v2. Obfuscators used:

- control flow: `ArithmeticBranch`, `Goto`, `Reorder`;
- needed for a valid APK: `Rebuild`, `NewAlignment`, `NewSignature`.

Each fixture directory holds:
- `original.apk` and `obfuscated.apk`;
- `expected.json`: metrics recorded when the fixture was made, the baseline
  for `ObfuscapkFixturesTest`;
- `LICENSE` and `NOTICE.txt`: the upstream license text, and where the APKs
  come from and how they were changed.

| App | Repository | Commit | License (checked in) | Build | Status |
|---|---|---|---|---|---|
| ringdroid | [google/ringdroid](https://github.com/google/ringdroid) | `955039d6` | Apache-2.0 (`README.txt`; header in every source file; no LICENSE file upstream) | manual | **done**, committed |
| connectbot | [connectbot/connectbot](https://github.com/connectbot/connectbot) | `16d54eab` | Apache-2.0 (`LICENSE`) | gradle | **not built** |
| sunflower | [android/sunflower](https://github.com/android/sunflower) | `2a357a31` | Apache-2.0 (`LICENSE`; artwork under `ASSETS_LICENSE`, not reviewed) | gradle | **not built** |
| uamp | [android/uamp](https://github.com/android/uamp) | `9498d991` | Apache-2.0 (`LICENSE`) | gradle | **not built** |
| architecture-samples | [android/architecture-samples](https://github.com/android/architecture-samples) | `ee66e152` | Apache-2.0 (`LICENSE`) | gradle | **not built** |

Full commit hashes are in `apps.tsv`.

### How far this got

- **Done.** All five repositories were cloned at the pinned commits and
  their licenses checked. ringdroid was built, obfuscated, deobfuscated and
  measured; its fixture and the comparison table are committed
  ([obfuscapk/RESULTS.md](obfuscapk/RESULTS.md)).
- **Not done.** The four Gradle-based apps were not built: their builds need
  the Android SDK (`ANDROID_HOME`) and dependencies from Google Maven, which
  were not available where the fixtures were made. `make_fixtures.sh` marks
  them "not built"; rerun it where a Gradle build works.
- **TODO for the Gradle apps:**
  - pick the APK variant per app (connectbot has build flavors);
  - review sunflower's `ASSETS_LICENSE` before committing its APKs.
- **ringdroid build details.** It has no library dependencies, so it is
  built with aapt, javac and dx against the API 23 `android.jar` (Ubuntu
  package `android-sdk-platform-23`). Two references to
  `Build.VERSION_CODES.N` / `N_MR1`, constants missing from that SDK, are
  replaced by their values 24 / 25. javac inlines these constants anyway.

### Notes

- Obfuscapk inserts random constants, so regenerating a fixture changes its
  APKs and `expected.json`. Regenerate and commit them together.
- Obfuscapk's control-flow obfuscators use local constants and gotos, not
  static counter fields. Redex's standard passes (constant propagation,
  dead code elimination, goto cleanup) remove them, and
  `DeoptfuscatorPass` resolves no predicates here ("counter predicates" is 0
  in the results). These fixtures guard v2's cleanup pipeline. The
  counter-based technique is covered by `2buntu/` (and, in dex 039, by
  `dex039/`).
- With Python ≥ 3.12, Obfuscapk's pinned Yapsy 1.12.2 needs `imp` and
  `distutils`. `make_fixtures.sh` adds minimal shims for exactly what it
  uses (`scripts/fixtures/compat/`), plus a placeholder for
  `BundleDecompiler`. Obfuscapk only checks that it exists; it is needed for
  `.aab` inputs only.

## `native/`: bogus control flow in ARM64 and x86-64 libraries

Made by [scripts/make_native_fixtures.sh](../../scripts/make_native_fixtures.sh)
(`--fetch` downloads the sources, then a run without it builds offline).
Used by [../test_native.py](../test_native.py).

| File | What it is |
|---|---|
| `cjson/libcjson.plain.so` | [cJSON](https://github.com/DaveGamble/cJSON) v1.7.18 (`acc7623`), `cJSON.c` built for ARM64 Linux (glibc) with clang 18, `-O2 -fPIC -shared` |
| `cjson/libcjson.bcf.so` | The same, with bogus control flow on every basic block of every function (`bcf_prob` 100, `bcf_times` 1). It has 102 function symbols in `.text` against the plain build's 90: the compiler inlined differently |
| `cjson/expected.json` | Metrics of both (`tests/elfmetrics.py`) and the results the test holds the tool to |
| `cjson/LICENSE` | cJSON's MIT license |
| `cases/cases.c` | Soundness cases written for this repository (MIT, as the repository) |
| `cases/libcases.O0.so`, `libcases.O2.so` | `cases.c` built at `-O0` and `-O2` |
| `cases/fold.S`, `libfold.so` | Soundness cases for folding sides that differ only in dead registers, in assembly so that the instructions stay where they are (MIT, as the repository) |
| `cases/stack.S`, `libstack.so` | Soundness cases for stack slots (values a function stores in its own frame and loads again): each `opaque_*` branch is decided by a slot, each `keep_*` slot may be written by something else (a callee, a signal handler, a store at an unknown offset, or a store through an address in the frame that escaped). The last cases move the stack pointer in a loop or differently on two ways into a block: the slot of `opaque_stack_alloca_loop` is above every value it has, those of the `keep_stack_sp_*` cases are below one of them, or where a store through it may write. The `*_ptr_slot_*` cases keep a pointer to the new stack pointer in a slot that is read where a loop starts (the pointer is then one of several values, with a bound, as the stack pointer itself): a store or a load through it reaches no slot that is checked (`opaque_*`), or one that is, because the pointer may be the higher of two (`keep_stack_ptr_slot_high`), may hold the address of the checked slot (`keep_stack_ptr_slot_load`) or rises to it (`keep_stack_ptr_slot_rises`). In assembly, so that the loads and stores stay where they are (MIT, as the repository) |
| `cases/paths.S`, `libpaths.so` | Soundness cases for paths that start from the values the propagation prover carried in: the `opaque_*` branch is decided by a value computed before a loop together with the guard of the branch before it (the `or` of O-LLVM's predicate after substitution, `(a & b) | (a ^ b)`); in the `keep_*` cases the loop changes the value, or a second way in skips the guard. A second `opaque_*` branch reads a slot of the frame that the propagation carried in; in its `keep_*` cases the slot is stored again on the path, is below the stack pointer, or is past a call (which may write it, or which is passed an address in the frame). In assembly, so that the compiler cannot fold the `and` and the `xor` back into an `or` (MIT, as the repository) |
| `cases/jumps.S`, `libjumps.so` | Soundness cases for indirect jumps. The tool checks every indirect jump outside the PLT itself (angr's targets are only a hint), so each case is a layout that angr reads one way and the program runs another. The `keep_*` branches are constant on every way in that angr sees, but not on a way through a jump: a table of 16-bit offsets, as clang emits for a switch on ARM64, that splits a shared tail or lands in the middle of a block; a table in writable memory, whose jump is given up; a table of functions; a chain of tables where each one shows a target that needs the graph built again (the deepest chain is given up); code in the middle of a function whose address a word of data holds, which only the relocation that writes it shows. The `opaque_*` branches are decided by their own code and must be patched although an indirect jump is near: after tables whose targets get listed, inside a case of a table, after a jump through the GOT, and on x86-64 in a loop that keeps the table's base in a register. In assembly, so that the layout angr sees is the one described (MIT, as the repository) |
| `cases/select.S`, `libselect.so` | Cases for conditional selects (`csel`, `csinc`, `csinv`, `csneg` and their aliases on ARM64; `cmovcc` between registers on x86-64). Flattening turns a branch into a select of the next state, so a predicate of bogus control flow then ends in a select. Every select of an `opaque_select_*` function has a constant condition and must become the instruction it always is (the test checks each patch against the select with VEX); every select of a `keep_select_*` function depends on an input on some way in: an argument, a value one way in changes, a callee's flags, or a way in through a jump whose table the program may change. On x86-64, a `cmov` that loads from memory or is 16 bits wide is never patched (MIT, as the repository) |
| `cases/edges.S`, `libedges.so` | Soundness cases for the exits of a block that the propagation prover leaves out, as their guard is false for the values at the block's entry: the `opaque_*` branch is never taken, and only it enters the block that would make it look taken; in the `keep_*` cases such an exit is taken once the block is entered again with other values, or another exit of the block goes to the same place. `edges_x86_64.S` has the same cases for x86-64, built into `cases/x86_64/libedges.so` (MIT, as the repository) |
| `cases/indirect.S`, `libindirect.so` | Cases of the rewrite of an indirect jump that the path prover lists with one or two targets, through tables of offsets in read-only memory: the jumps of the `opaque_*` functions become a jump, or a conditional branch (on the flags, a zero or a bit) and a jump, after the instructions before them that are kept; in the `keep_*` cases the only room comes from dropping an instruction whose value is live where the jump goes, that feeds a store, or that is a load that may fault, or no branch tests the choice. `indirect_x86_64.S` has the same cases for x86-64, built into `cases/x86_64/libindirect.so` (MIT, as the repository) |
| `cases/base.S`, `libbase.so` | Soundness cases for a file loaded anywhere, which the tool analyses at address 0: a branch on an address made from the code's own compared with a constant, a jump to a constant address and a load from one. No branch is patched; each is when the file is taken to be loaded at 0. Built with its section `abs_code` at 0x20000, the address its constants name. `base_x86_64.S` has the same cases for x86-64, built into `cases/x86_64/libbase.so` (MIT, as the repository) |
| `cases/timeout.S`, `libtimeout.so` | Soundness cases for solver queries that run out of time: a branch and a select on whether the product of two 32-bit arguments equals a product of two primes, which only factoring shows may hold. Neither is patched; both are when a query out of time is taken to be unsatisfiable. `timeout_x86_64.S` has the same cases for x86-64, built into `cases/x86_64/libtimeout.so` (MIT, as the repository) |
| `cases/assume.S`, `libassume.so` | Cases of the assumption on standard C functions (`--assume-libc-pointers`), run with and without it: a local buffer passed to a standard function through the PLT, and a `keep_*` case for each rule of what such a function may keep, return or copy. `assume_x86_64.S` has the same cases for x86-64 (MIT, as the repository) |
| `cases/tables.S`, `libtables.so` | Cases of the assumption on tables of addresses (`--assume-private-tables`), run with and without it: an `opaque_*` jump through a table of code addresses that the file only reads, which the assumption lets the tool list, and a `keep_*` table for each rule of the check that drops a table (a store into it, its address stored, passed to a call or a system call, returned, live at a trap or at a jump not listed, in code not analysed, and so on). The `*_entry*` cases test the entries at the targets: `opaque_table_entries` has both branches patched, as only its jump enters there; each `keep_table_entry_*` table is kept, but code outside the file may enter its targets (an entry passed to a call, another relocation, code that refers to them, code not analysed that makes their address or jumps to them). `tables_apart.S` holds the cases that drop tables other than their own, each built alone into `libtables_NAME.so` (`-DCASE_NAME`: `pads`, `below`, `uninit`, `one_way`, `any_slot`, `past_caller`, `loose`, `loose_out`, `stale_arg`, `call_pointer`), with `opaque_table_unspilled`, a table never in a frame; `pads` also has a target that is a landing pad. `tables_x86_64.S` and `tables_apart_x86_64.S` have the same cases for x86-64 (MIT, as the repository) |
| `cases/data.S`, `libdata.so`, `data_exec` | Cases of the assumption on private data (`--assume-private-data`), run with and without it, and of what the tool reads as constant without it: each function tests an object against what the file holds. `opaque_data_rodata` (read-only) is patched with and without the assumption; the other `opaque_*` objects (one with no symbol, as Hikari's globals have, one with a local symbol, one in `.bss`) only with it. Each `keep_*` object may change, each by one rule: a store into two of its bytes (which keeps the other two: `dat_store` is kept, and its branch, which tests all four, is not patched), a store at an offset not known, its address passed to a call, a relocation that writes it, an exported symbol, the words at DT_PLTGOT and the dynamic section (which the dynamic linker writes, although the dynamic section is read-only once relocated). `data_exec` is the same code built into an executable linked where it runs (`-DEXEC`), which has no candidate, with `keep_data_copy`, an object that a copy relocation copies from `libdata_lib.so` (`data_lib.S`). `data_x86_64.S` and `data_lib_x86_64.S` have the same cases for x86-64 (MIT, as the repository) |
| `cases/counters.S`, `libcounters.so` | Counters, under the same assumption: objects the code stores into, at an address it made from its own, that keep the bits of the file every such store writes again (what Deoptfuscator's pass proves of a counter field on Android). The `opaque_*` branches test a bit that is kept (a counter that steps by 2, two counters updated from each other with parity-preserving arithmetic, a byte that no store writes) and are patched with the assumption only; each `keep_*` branch tests a bit that is not, each by one rule (a carry, an odd step, an argument stored, a counter stored from one that changes, the file's first bit cleared, an exported object stored, two loads one after the other). Others test the known bits across blocks: a counter carried round a loop in a register, a store of what an earlier block loaded, a store of a sum that holds a term twice and of one of two terms that may differ, a counter kept across a call in a callee-saved register or in one the callee writes, a store at a label that code outside the file may enter, a store at a landing pad that the function's LSDA names, a function whose LSDA the check cannot read, a store past a reference into the middle of its block and a store in the block after such a one, a store on the side of a branch that the counter's parity never takes (left out), one on a side of a branch on an argument, and one on the side never taken past a reference into its block, and on x86-64 the flags after two ways that set them by different operations. One more is proven only in the second pass, past a store that the first pass cut off. Three are in `abs_code`, linked at 0x8000 so that an address in it is a number the code can hold: a comparison with the address of a store in the middle of its block (a number, not a way in), and that address made from the same number and the load base, or added as a displacement to the base made in the block before (ways in). `counters_x86_64.S` has the same cases for x86-64 (MIT, as the repository) |
| `cjson/x86_64/`, `cases/x86_64/` | The same libraries built for x86-64 Linux (glibc), and `cases/fold_x86_64.S`, the folding cases in x86-64 assembly with the rules only x86-64 needs (partial register writes, flags that `inc` and `dec` keep, division traps, `jcc` encodings), built into `cases/x86_64/libfold.so`; `cases/stack_x86_64.S` has the stack cases, built into `cases/x86_64/libstack.so`, `cases/paths_x86_64.S` the path cases, built into `cases/x86_64/libpaths.so`, `cases/jumps_x86_64.S` the jump cases, built into `cases/x86_64/libjumps.so`, and `cases/select_x86_64.S` the select cases, built into `cases/x86_64/libselect.so` |

- The obfuscator is the original O-LLVM bogus control flow pass, as ported
  to LLVM 18's new pass manager by
  [lich4/ollvm-pass](https://github.com/lich4/ollvm-pass) (its
  `obfuscator` plugin, commit `592f215`). It is used as a build tool only;
  none of its code is in this repository. That repository has no license
  file; the pass's source files carry the University of Illinois/NCSA
  header of O-LLVM.
- The pass replaces always-true branches with
  `y < 10 || x * (x - 1) % 2 == 0` over two global `int`s, and adds a
  copy of the block with junk instructions on the never-taken side. After
  `-O2` the junk side usually becomes a self-loop (`b .`), which
  `elfmetrics.py` counts.
- The libraries keep their symbol tables so that reports name functions.
  The tool does not need them: on a copy of `libcjson.bcf.so` stripped
  with `llvm-strip` (no `.symtab`, 78 exported functions left), it
  patched the same 1,008 branches the same way.
- The plugin seeds its random numbers from `/dev/urandom`, but two builds
  gave byte-identical libraries (Ubuntu 24.04, clang 18.1.3).
