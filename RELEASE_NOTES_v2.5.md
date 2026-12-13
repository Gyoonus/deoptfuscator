# Deoptfuscator v2.5

Sound deobfuscation for AI agents, now for apps built for newer Android
versions. v2.4 stopped on dex 037, 038 and 039 files, which d8 writes for
apps with a higher `minSdkVersion` (dex 039 from 28). v2.5 reads them.
DeoptfuscatorPass keeps its rule: it rewrites a counter only when it
proves that the rewrite preserves the app's behaviour.

Native code is the project's next target: a research prototype on the
[`research/native`](https://github.com/Gyoonus/deoptfuscator/tree/research/native#native-libraries-research-prototype)
branch removes O-LLVM-style bogus control flow from ARM64 and x86-64 `.so`
libraries. It is not in this release.

## Highlights

- **Dex 037 to 039 input.** v2.4's `redex-all` read only dex 035. Redex
  also aborts at a pass that does not declare a newer version when the
  input uses that version's features: interface methods with code,
  `invoke-super` of an interface method, call sites, method handles.
  - **Redex.** `redex-all` is now built at Redex `0b99e95`
    (2026-12-08). Its constant propagation, copy propagation, register
    allocation and class reordering declare dex 039 support.
  - **Driver.** It reads the input's dex version. For dex 037 and later,
    it runs the whole config first: code that uses none of those
    features gets every pass (the 2buntu fixture with its dex magic
    changed to 039 gives the same output as dex 035). Only Redex checks
    whether the code uses them; if it stops, the driver runs again with
    the passes that declare dex 039, with either config:
    `DeoptfuscatorPass`, constant and copy propagation, register
    allocation, and `ClassReorderingPass`, which Redex requires for such
    input. It says which passes it left out: the log, and
    `dex_version` and `skipped_passes` in `--json` output and in the
    agent tools' `deobfuscate`.
  - **Dead values.** Redex does not run its dead code elimination
    (`LocalDcePass`) on code that uses those features yet. In its place,
    in that second run, the driver runs a
    new pass of ours, `DeoptfuscatorDeadValuesPass`, which removes only
    constants, moves and integer arithmetic (no division or remainder)
    whose results are never read. The predicates' constant loads now go
    with their branches: the dex 039 test fixture goes from 66
    instructions to 46, where it would be 56 without the pass. Calls
    whose results are unused, duplicate blocks and redundant gotos are
    left as they are.
  - **Errors.** An unknown dex version, or dex files of different
    versions, is now an error that says so before `redex-all` runs.
- **Method handles.** A field handle (dex 038 and later) reads or writes
  its field without a field instruction, which the pass's analysis does
  not see. The pass now keeps every counter that a method handle names,
  and its report gives the reason `named by a method handle`.
- **New test fixture.** `tests/fixtures/dex039/` is our own smali,
  assembled as dex 039: counter predicates next to a default method, an
  `invoke-super` of it, a call site, an `invoke-polymorphic`, a method
  type and a method handle that names a counter. On it, v2.5 removes the
  2 counters that no handle names and their 2 predicates, keeps the named
  counter and the counter that flows into it, and writes a dex 039 file
  with every newer instruction kept. CI runs it on Linux, macOS and
  Windows.

## Changed

- **Results with the aggressive config.** With the new Redex,
  `config/aggressive.json` leaves 7,019 instructions in the 2buntu
  fixture instead of 7,010. The default config's numbers and the
  Obfuscapk fixture's are unchanged.
- **Configs.** Both configs let `redex-all` read dex 035 to 039 and end
  with `ClassReorderingPass`, which puts each class after its superclass
  and interfaces, as the dex format requires. On the 2buntu fixture, it
  changes nothing.

## Fixed

- **Agent tools.** They showed `const-method-handle` with another member
  (the method with the handle's index), and `invoke-custom`,
  `invoke-polymorphic` and `const-method-type` without their references:
  androguard does not read the call site and method handle sections. The
  tools now read them from the dex file. Cross-references count a
  handle's target, and a call site's bootstrap method.
- **The tarball's own `redex-all`.** The driver used a `redex-all` on
  `PATH` before the one in the tarball's `bin/`, so on a Mac with
  Homebrew's v2.4 it ran that older engine without saying so. Now
  `bin/redex-all` comes first, after `--redex` and `$REDEX`. For dex 037
  and later input, the driver also refuses a `redex-all` older than v2.5
  (one without `DeoptfuscatorDeadValuesPass`): v2.4's does not stop at
  the passes that do not support code using those versions' features (on
  the dex 039 fixture, it failed in the IR type checker instead).

## Getting it

- **jadx** (1.5.1 or later):
  `jadx plugins --install "github:Gyoonus:deoptfuscator:jadx-deoptfuscator"`,
  with the `deoptfuscator` command installed: Homebrew on a Mac, or pip with
  `redex-all` on `PATH`. For name suggestions, the command needs the
  `anthropic` package: `pip install 'deoptfuscator[llm]'`.
- **Claude Code:**
  `/plugin install deoptfuscator --marketplace Gyoonus/deoptfuscator`
- **Other MCP clients:** `uvx deoptfuscator mcp`, or
  `pip install deoptfuscator`. Needs Python 3.10 or later.
- **Homebrew** (Apple silicon, macOS 15 or later):
  `brew install gyoonus/tap/deoptfuscator`
- **Downloads:**
  - `deoptfuscator-v2.5-linux-x86_64.tar.gz` (Ubuntu 24.04 libraries, see
    `INSTALL.txt`)
  - `deoptfuscator-v2.5-macos-arm64.tar.gz` (Apple silicon, macOS 15 or
    later; download with `curl` or `gh`, or run
    `xattr -dr com.apple.quarantine` on the extracted directory after a
    browser download)
  - `deoptfuscator-v2.5-windows-x86_64.zip` (x86-64; see `INSTALL.txt`)
  - `jadx-deoptfuscator-2.5.0.jar` (the jadx plugin, which jadx installs
    itself)
- **Docker** (linux/amd64):
  `docker run --rm -v "$PWD:/work" ghcr.io/gyoonus/deoptfuscator:v2.5 app.apk`

## Known limitations

- Only counter-based opaque predicates are removed. Control-flow
  flattening, identifier renaming, string and class encryption and packing
  are not undone. Name suggestions are guesses from the code, not
  recovered facts.
- Dex 037 to 039 input whose code uses those versions' features gets
  less cleanup than dex 035: Redex's dead code elimination, block
  deduplication, goto cleanup and the aggressive config's optimizations do
  not run on it (see above), and the first run, which stops at them, adds
  to the time. Dex 037 to 039 support was tested on the fixtures above,
  not yet on a real app.
- Name suggestions send the code of the classes asked about to the Claude
  API. Their accuracy was measured once per model, on library code (see
  the v2.4 notes).
- Runtime equivalence has not been checked on a device or emulator.
  Correctness rests on the per-field proofs and Redex's IR type checker.
- The Windows build has been tested on GitHub's Windows runner only: not
  yet on a Windows PC, in jadx-gui on Windows, or on Windows on ARM.
- The jadx plugin has been tested on Linux (jadx-cli and jadx-gui) and on
  that Windows runner (jadx-cli), not yet on macOS.
