# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Added
- Project page: an [AI Catalog](https://ai-catalog.io/) at
  `/.well-known/ai-catalog.json` (spec 0.9) that lists the MCP server by its
  MCP Registry `server.json`, for directories that index catalogs, such as
  PulseMCP. The catalog's known MCP type is for remote servers' Server
  Cards; this server runs locally over stdio, so its entry uses its own
  type, `application/mcp-registry-server+json`.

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
