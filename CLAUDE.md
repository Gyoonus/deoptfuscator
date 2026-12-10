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
| `pyproject.toml` | Python package `deoptfuscator` (packs the driver as `deopt/driver.py`) |
| `.claude-plugin/`, `plugin/` | Claude Code marketplace and plugin: the MCP server (`uvx deoptfuscator mcp`, from PyPI) and the `analyze-apk` skill |
| `jadx-plugin/` | jadx plugin (Java 11, Gradle): runs the `deoptfuscator` command on each APK before jadx loads it, and in jadx-gui adds "Suggest names with Claude" (`deoptfuscator suggest-names`) to the code's context menu; its jar is attached to releases (`release.yml`) |
| `config/` | Redex configs (`default.json`, `aggressive.json`) and keep rules (`keep-all.pro`) |
| `site/` | Project page on GitHub Pages (`pages` workflow): `index.html`, `og.png` (social preview), `logo.png` (400 × 400 logo, for directories that list the MCP server), `cfg-data.js` (made by `scripts/make_cfg.py`) and `cfg-native.js` (made by `scripts/make_cfg_native.py`) |
| `scripts/` | `build_redex.sh` (build), `package_release.sh` (release tarball; the Windows zip in MSYS2), `make_demo.py` (README's `docs/demo.gif`), `make_cfg.py` (the project page's control-flow graphs), `make_cfg_native.py` (its native study's shrinking graphs, from `research/native`'s `deobfuscate-so` output), `make_dex039_fixture.py` (the dex 039 fixture, with smali) |
| `tests/` | `dexmetrics.py`, `test_golden.py`, `test_agent.py`, `smoke_package.py` (installed wheel), `jadx_e2e.py` (the jadx plugin in a real jadx-cli), fixtures |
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
