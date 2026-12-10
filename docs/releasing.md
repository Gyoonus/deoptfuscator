# Releasing

The steps that make Deoptfuscator easy to install, and where each one stands.
They cover the released tool. Its extension to native code
(`deobfuscate-so`, a research prototype on `research/native`) is not
released yet, so nothing here covers it.

## 0. GitHub Actions

Until 2026-12-05, GitHub rejected every job before it started: "The job
was not started because your account is locked due to a billing issue."
The lock was lifted in the account's billing settings that day. Since
then, every workflow has passed: `ci` and `macos` on `main`, and
`release` and `pypi` for v2.1 and v2.1.1 on 2026-12-06.

## 1. PyPI

The package is `deoptfuscator`. That name had no release on PyPI on
2026-12-05. `pyproject.toml` builds it with hatchling. The README is
rewritten for PyPI at build time: relative links point at GitHub, and
images load from raw.githubusercontent.com. `tests/smoke_package.py`
checks an installed wheel: the CLI, an MCP session over stdio, and
`deobfuscate` when `redex-all` is available. The `package` job in `ci` runs
it on every pull request.

Set up once (done on 2026-12-06; v2.1 was the first upload):

1. On PyPI, add a pending trusted publisher (Account settings, Publishing)
   with these values:
   - project `deoptfuscator`;
   - owner `Gyoonus`;
   - repository `deoptfuscator`;
   - workflow `pypi.yml`;
   - environment `pypi`.
2. On GitHub, create the environment `pypi` (Settings, Environments). You
   can make it require an approval before each upload.

Then, for each release:

1. Set `__version__` in `src/deopt/__init__.py` and both versions in
   `server.json` to the release, for example `2.1.0`, and move the
   CHANGELOG's Unreleased entries under it.
2. Commit, tag `v2.1` and push the tag. `release.yml` creates the
   release, with `RELEASE_NOTES_<tag>.md` as its notes. Creating the
   release on the web with a new tag works too (v2.1 was released that way
   from a phone): `release.yml` then fills the notes from that file if
   they are empty. A Claude Code cloud session cannot push tags (HTTP
   403); v2.3's tag was pushed from the maintainer's Mac. Nor can it create
   one through GitHub's API: for v2.4, the refs API and the Releases API
   were refused too (HTTP 403). v2.4 was released on the web, from
   `https://github.com/Gyoonus/deoptfuscator/releases/new?tag=v2.4&target=main&title=Deoptfuscator%20v2.4`
   with the notes left empty, and `release.yml` filled them; so was v2.5
   on 2026-12-10. These sessions cannot use `gh release download` either
   (it goes through GraphQL); `gh api
   repos/Gyoonus/deoptfuscator/releases/assets/<id> -H 'Accept:
   application/octet-stream'` downloads an asset. `pypi.yml`
   checks that the tag matches the version and is not a dev release. It
   then builds the package and runs the smoke test on the wheel. Last, it
   uploads the package with trusted publishing, so no token is stored.
   `release.yml` publishes the Docker image and the Linux tarball for the
   same tag.
3. Done after v2.1: the README and `plugin/.mcp.json` install with
   `uvx deoptfuscator mcp` (`tests/test_agent.py` checks that the two
   match).

Without the workflow, the package can be uploaded by hand with a PyPI API
token:

```sh
python -m pip install build twine
python -m build
twine check --strict dist/*
python -m venv /tmp/deopt-venv && /tmp/deopt-venv/bin/pip install dist/*.whl
/tmp/deopt-venv/bin/python tests/smoke_package.py
twine upload dist/*            # or first: twine upload -r testpypi dist/*
```

PyPI does not accept the same version twice, so a mistake costs a version
number.

After v2.5 was published (2026-12-10), in a cloud session (Linux):

- The four assets' SHA-256 matched the digests GitHub lists for them, and
  the v2.5 Linux tarball's `redex-all --show-passes` listed
  `DeoptfuscatorPass` and `DeoptfuscatorDeadValuesPass`.
- The tarball's own driver, with no `$REDEX`: on the dex 039 fixture,
  `dex_version` 39, `LocalDcePass`, `DedupBlocksPass` and `ReduceGotosPass`
  left out after `redex-all` stopped at the first, 2 counter fields
  removed and 46 instructions left, signed; on the 2buntu fixture, no pass
  left out, 146 counter fields removed (585 predicates, 1 kept), 0 opaque
  branches and 7,345 instructions, as in CI.
- PyPI's `deoptfuscator[llm]` 2.5.0, with `REDEX` set to that tarball's
  `redex-all`: the same on the dex 039 fixture.

## 2. MCP Registry

The official MCP Registry (registry.modelcontextprotocol.io, in preview)
lists the server from `server.json`, as `io.github.Gyoonus/deoptfuscator`.
The `mcp-registry` job of `pypi.yml` publishes it after each PyPI upload,
following the registry's docs (`docs/modelcontextprotocol-io/` in
github.com/modelcontextprotocol/registry, read on 2026-12-06):

- It logs in with GitHub's OIDC token (`mcp-publisher login github-oidc`),
  which grants `io.github.<repository_owner>/*`. The registry compares
  names as they are, so the name must spell the owner `Gyoonus`; the job
  checks this first.
- The registry checks that the PyPI release's description, which is the
  README, contains `mcp-name: io.github.Gyoonus/deoptfuscator`. The README
  carries it in an HTML comment. 2.1.0 was uploaded without it, so 2.1.1
  is the first version that can be listed.
- `mcp-publisher` is pinned (v1.8.1) and its signature is checked with
  cosign, as in the docs' example workflow.
- `server.json`'s versions must equal `__version__`: the `build` job
  refuses the tag otherwise, and `tests/test_agent.py` checks it.

It first ran for v2.1.1 on 2026-12-06: the registry lists
`io.github.Gyoonus/deoptfuscator` 2.1.1 as active. On 2026-12-09 it
listed 2.4.0 as the latest.

If only the `mcp-registry` job fails, re-run that job alone: PyPI refuses a
second upload of the same version. Not checked: whether the registry
accepts the same version twice.

## 3. macOS tarball and Homebrew

The `macos` workflow builds `redex-all` on Apple silicon and packages it
with its Homebrew libraries bundled. It then runs the golden test with the
packaged binary. It first passed on `main` on 2026-12-05 (macOS 15).

`release.yml` calls it for each release tag and attaches
`deoptfuscator-<tag>-macos-arm64.tar.gz` to the release, in a separate job
so that a macOS failure leaves the Linux tarball and the image published.
v2's scripts do not build on macOS; v2.1 (2026-12-06) is the first
release with a macOS tarball.

The binaries are signed ad hoc, not notarized. Tested on a Mac on
2026-12-06 with an artifact of the workflow: downloaded with `gh`, the
tarball runs (DeoptfuscatorPass registered, 2buntu fixture as in CI).
Downloaded with a browser, every file is quarantined, and macOS refused
`redex-all` and then each of the 12 libraries it loads from `lib/`, one
at a time, until each was approved. `xattr -dr com.apple.quarantine <dir>`
clears them all at once. `INSTALL.txt` says so first, and the driver adds that
command to the error when `redex-all` fails on a quarantined bundle. That
hint is tested only with macOS simulated on Linux (`test_agent.py`): the
Mac used for testing no longer shows the dialogs, so it could not be
reproduced there.

The Homebrew tap is [Gyoonus/homebrew-tap](https://github.com/Gyoonus/homebrew-tap):
`brew install gyoonus/tap/deoptfuscator`. Its formula installs the macOS
tarball, puts `redex-all` on `PATH` (where the agent tools find it) and
adds a `deoptfuscator` command that runs the PyPI package at the formula's
version with `uvx`. Brew downloads are not quarantined. For each release,
set the formula's `url`, `version` (the PyPI version) and `sha256` (of the
macOS tarball) and push to the tap's `main`.

Installed on a Mac (macOS 15, Apple silicon) on 2026-12-07: `redex-all`
was on `PATH` with the DeoptfuscatorPass, macOS showed no dialog, and
`deoptfuscator` on the 2buntu fixture removed 146 counter fields (585
predicates, 1 kept), as in CI. That install was v2.1 (PyPI 2.1.0). The
formula pointed at v2.1.1 the same day, and at v2.2 (PyPI 2.2.0) and
v2.3 (PyPI 2.3.0) on 2026-12-08, at v2.4 (PyPI 2.4.0) on 2026-12-09, and
at v2.5 (PyPI 2.5.0) on 2026-12-10, each time with the checksum matching
the release asset's digest. From v2.5 on, `brew test` also checks that
`redex-all` has `DeoptfuscatorDeadValuesPass`, which the driver needs for
dex 037 and later input. From
v2.4 on, the formula's command runs `deoptfuscator[llm]`, so that
`suggest-names` and the jadx plugin's "Suggest names with Claude" have
the `anthropic` package.

v2.3 installed on a Mac mini (Apple silicon, Homebrew 7.0.19) on
2026-12-08: `brew install gyoonus/tap/deoptfuscator` put 2.3.0 in the
Cellar and `redex-all` in `/opt/homebrew/bin`; `deoptfuscator --version`
printed 2.3.0, after uvx fetched PyPI's 2.3.0 on first use; and
`deoptfuscator deobfuscate --json` on the 2buntu fixture removed 146
counter fields (585 predicates resolved, 1 kept), as in CI, in about 3
seconds. Homebrew warned that the Mac's Command Line Tools were outdated,
which did not affect the install.

v2.4 upgraded on the same Mac mini on 2026-12-09:

- `brew update && brew upgrade deoptfuscator` went from 2.3.0 to 2.4.0,
  and its caveats showed the `suggest-names` note. Homebrew's only
  warnings were about the Mac's Command Line Tools, as for v2.3.
- `deoptfuscator --version` printed 2.4.0, after uvx fetched the package
  and its dependencies in about 3 seconds on first use.
- `redex-all --show-passes` listed the DeoptfuscatorPass.
- `deoptfuscator suggest-names --help` ran without error, so the
  `anthropic` package was there.
- On a copy of the 2buntu fixture, `deobfuscate --json` removed 146
  counter fields (585 predicates resolved, 1 kept), as in CI, in about 2
  seconds. `suggest-names 'Lo/ˏˏ;' --dry-run --json`, with no
  credentials in the environment, named opus as the default model and
  estimated 1 request, 5 identifiers and 5,583 input tokens, about $0.03
  with opus or $0.02 with sonnet. It sent nothing and wrote no names
  file.
- `brew test deoptfuscator` passed.

Before v2.5, on a Mac mini (Apple M4, macOS 26.5.2) that had Homebrew's
v2.4, `main`'s macOS tarball (a `macos` workflow artifact) ran Homebrew's
older `redex-all` from `PATH` instead of its own `bin/redex-all`, and the
dex 039 fixture failed in the IR type checker. PR #59 fixed that (the
tarball's `bin/` comes before `PATH`, and the driver refuses a `redex-all`
without `DeoptfuscatorDeadValuesPass` for dex 037 and later input). With
the next artifact (`main` at 27d3cdb), on the same Mac with Homebrew's
v2.4 still on `PATH`: the driver ran its own `bin/redex-all`, and the dex
039 fixture fell back to the passes that support it and removed 2 counter
fields; given Homebrew's `redex-all` with `--redex`, it stopped with the
one-line error, and wrote no APK.

On 2026-12-10, both `macos` jobs of a pull request waited 15 minutes for
a runner and were cancelled ("The job was not acquired by Runner of type
hosted even after multiple attempts"; GitHub noted capacity constraints
on macOS arm64 runners). Re-running them got runners. From v2.5 on,
`macos.yml` and `windows.yml` also run when `redex-pass/` changes; before,
a change to the pass alone was first built on macOS by the release.

v2.5 upgraded on that Mac mini on 2026-12-10, after the release:
`brew upgrade deoptfuscator` went from 2.4.0 to 2.5.0, `deoptfuscator
--version` printed 2.5.0 (about 2 seconds on first use), and `redex-all
--show-passes` listed `DeoptfuscatorDeadValuesPass` and
`DeoptfuscatorPass`.

- TODO: `brew test` has not been run for v2.5.
- TODO: `brew audit` and `brew style` have not been run on the formula
  (only its Ruby syntax was checked). `brew test` passed for v2.4.
- TODO: update the tap from `release.yml`. That needs a token that can
  push to the tap, stored as a secret; none is set up.
- TODO: notarization would remove the dialogs for browser downloads too. It
  needs an Apple Developer account (Developer ID certificate) and its
  credentials as secrets of the `macos` workflow; nothing is set up.

## 4. Claude Code plugin

The marketplace (`.claude-plugin/marketplace.json`) and the plugin
(`plugin/`) are served from the default branch, and the plugin has no
`version`, so it follows `main`'s commits. Its MCP server is the PyPI
package (`uvx deoptfuscator mcp`), so a release needs no step here.

Installed from scratch on a Mac on 2026-12-07, at user scope. Asked to
deobfuscate the 2buntu fixture, the agent loaded the plugin's `analyze-apk`
skill, removed 146 counter fields (585 predicates), as in CI, and went on
to read the code with `list_classes` and `show`. Those calls went to a
server added by hand with the same command (`claude mcp add ... -- uvx
deoptfuscator mcp`), because the plugin's own server was not listed then
(below). Once that server was removed, `/mcp` listed
`plugin:deoptfuscator:deoptfuscator` as connected, with its 8 tools; no
APK was deobfuscated through it afterwards.

The plugin's server was missing in two situations:

- Under a Claude Code configuration with enterprise-managed settings, the
  plugin was installed and enabled, but `claude mcp list` did not show its
  server, and `claude mcp add` of the same command was refused ("not
  allowed by enterprise policy"). The policy is the likely cause for the
  plugin too, but this was not confirmed in the debug log.
- While the server added by hand was there, `/mcp` listed only that one,
  not the plugin's. Removing it brought the plugin's server back. The
  README already says to use one or the other.

## 5. jadx plugin

jadx installs external plugins from GitHub releases: the location id
`github:Gyoonus:deoptfuscator:jadx-deoptfuscator` means the asset of a
release of this repository whose name starts with `jadx-deoptfuscator` and
ends with `.jar` (jadx's `GithubReleaseResolver`). jadx 1.5.6 and 1.5.7
read the version from the jar's name; 1.5.1 shows the release's title
instead. Installs work either way.

- jadx 1.5.1 to 1.5.3 install from the latest release only.
- From 1.5.4 on, jadx reads the **ten latest** releases and installs the
  newest one that is compatible with it. If any of the ten has no such
  asset, the install fails ("Release artifact with prefix
  'jadx-deoptfuscator' not found"). jadx-gui's Install button takes the
  same path. This was checked in the sources of 1.5.4 to 1.5.7 and of
  `master` on 2026-12-08.
- Updates read the latest release only.

`release.yml` builds the jar from the tag and attaches it, from v2.2 on.
v2.2 was published with the jar, but jadx 1.5.6 could not install the
plugin, because v2.1.1, v2.1, v2 and v1 had no jar. On 2026-12-08, v2.2's
jar was attached to those four releases too, and each one's notes say so.
jadx installs v2.2's own jar, the newest. A release without the jar would
break installs with jadx 1.5.4 or later until ten newer releases carry it,
and updates until the next release. If the `jadx-plugin` job fails,
re-run it before anything else.

Its source stays here, in `jadx-plugin/`. jadx itself takes no external
plugins; its "Available" list (the marketplace) is
[jadx-decompiler/jadx-plugins-list](https://github.com/jadx-decompiler/jadx-plugins-list),
where a plugin is added by a pull request with one file,
`list/<category>/<plugin id>.json`, holding the location id. The file name
must be the plugin's id (`deoptfuscator`), and the list's builder resolves
the location id, so the pull request can only pass once a release carries
the jar.

Tested on 2026-12-07 with the jar built from this tree, the real
`deoptfuscator` 2.1.1 and `redex-all`, on Linux:

- jadx-cli 1.5.6 and 1.5.1, on the 2buntu fixture: the plugin removed 146
  counter fields (585 predicates, 1 kept), as in CI, and jadx loaded the
  copy. With 1.5.6 and `--no-res`, the output went from 15,433 to 6,481
  lines of Java, `JADX WARN` comments from 370 to 36, methods marked "Code
  decompiled incorrectly" from 8 to 1, and the errors jadx reports from 14
  to 0. The lines leave out the stack traces jadx writes into the error
  comments of methods it fails on: without the plugin, a
  `StackOverflowError` in jadx's region maker added 3,091 lines in this
  run and 2,068 in a later one (1.5.7). The README and the v2.2 notes
  first gave 18,524 lines, with them.
- jadx-gui 1.5.6 (under Xvfb): the class tree shows the APK under its own
  name, and the 2buntu SQLiteOpenHelper's `onCreate` reads as one `execSQL`
  call instead of being wrapped in counter updates and a bogus `switch`.
- An APK that v2 had already deobfuscated: no counter field removed, so
  jadx opened it unchanged; the second time, from the cache, without
  running the command.
- Without the command on `PATH`: jadx opened the original and logged how to
  install it.

Installed from the releases on 2026-12-08, on Linux, after the jar was
attached to the older releases:

- `jadx plugins --install "github:Gyoonus:deoptfuscator:jadx-deoptfuscator"`
  installed the plugin with jadx 1.5.1, 1.5.6 and 1.5.7, each time the
  same file as v2.2's asset (same SHA-256). jadx 1.5.6 and 1.5.7 list it
  as version 2.2.0; jadx 1.5.1 as "Deoptfuscator v2.2", the release's
  title. `jadx plugins --update` with 1.5.7 found no update.
- The list's builder resolves an entry with `resolveMetadata`. Called from
  jadx 1.5.7's library, it gave plugin id `deoptfuscator` (the file name
  the list requires), version 2.2.0.
- With jadx 1.5.7, PyPI's `deoptfuscator` 2.2.0 and `redex-all` from the
  v2.2 Linux tarball, on the 2buntu fixture with `--no-res`: 146 counter
  fields removed (585 predicates, 1 kept), and the same output as with
  1.5.6 above (15,433 → 6,481 lines of Java, `JADX WARN` 370 → 36,
  "Code decompiled incorrectly" 8 → 1, errors 14 → 0).
- After v2.3 was published: jadx 1.5.7 and 1.5.1 installed v2.3's jar
  (2.3.0, the same SHA-256 as the release asset).
- After v2.4 was published (2026-12-09): jadx 1.5.7, 1.5.6 and 1.5.1
  installed v2.4's jar, the same SHA-256 as the release asset. jadx
  1.5.6 and 1.5.7 list it as 2.4.0, and 1.5.1 as "Deoptfuscator v2.4".
  The v2.4 Linux tarball's `redex-all` with PyPI's `deoptfuscator[llm]`
  2.4.0, on the 2buntu fixture: 146 counter fields removed (585
  predicates, 1 kept), as in CI. `suggest-names --dry-run` on one class
  named opus as the default model and sent nothing.
- After v2.5 was published (2026-12-10): the release's
  `jadx-deoptfuscator-2.5.0.jar` matched its digest, and jadx 1.5.7 on the
  Mac mini of section 3 updated the plugin from 2.4.0 to 2.5.0 with
  `jadx plugins --update`.

The list pull request,
[jadx-decompiler/jadx-plugins-list#28](https://github.com/jadx-decompiler/jadx-plugins-list/pull/28),
was merged on 2026-12-08 without review comments, and the list's release
v27 carries the entry: plugin id `deoptfuscator`, the location id above,
name "Deoptfuscator", and the plugin's description and homepage. In
jadx-gui 1.5.7 the list is under Plugins > Manage plugins, Available,
whose Install installs the location id, as `jadx plugins --install` does
(above).

- TODO: jadx-gui's Available list has not been opened since the merge:
  this repository's cloud sessions cannot fetch the list (their network
  refuses GitHub's API for jadx-decompiler's repositories).
- TODO: not tested on macOS. Windows: see 6.

## 6. Windows zip

`windows.yml` builds `redex-all.exe` on GitHub's `windows-latest` runner
with MSYS2's MinGW-w64 toolchain (MINGW64), the way Redex's own CI builds
it on Windows; Redex calls this build experimental. Redex links it
statically there, so `bin/redex-all.exe` (about 32 MB) is the zip's only
binary, next to the driver, the configs and keep rules, the debug
keystore and `INSTALL.txt`, as in the other tarballs.
`scripts/package_release.sh` checks with `ldd` that the binary needs
nothing outside Windows' own system folder, and would bundle a MinGW DLL
if it did.

The release workflow runs `windows.yml` for each tag and attaches
`deoptfuscator-<tag>-windows-x86_64.zip` (from v2.3 on: earlier tags do
not build on Windows). A failure there leaves the other assets published;
re-run the run's failed jobs to attach the zip.

v2.3 (2026-12-08) was the first release with the zip. Its release run
took 8 minutes, the Windows job 5 of them: tag runs restore the build
directory that `main`'s runs cache (pull request runs cannot, and built
Redex from scratch, in up to 56 minutes). The zip's `INSTALL.txt` sets
`REDEX` with `setx`, so that jadx-gui started from the Start menu sees
it.

Measured on 2026-12-08, in runs of `windows.yml`:

- The first build took 33 minutes with 4 jobs. The build directory is
  cached, even when the build fails, and later runs with the pass unchanged
  took under 30 seconds.
- `ldd redex-all.exe`: only `ntdll`, `KERNEL32`, `KERNELBASE`, `msvcrt`,
  `WS2_32`, `ucrtbase` and `RPCRT4`, all from `C:\Windows\System32`.
- Golden test, from Windows' own Python 3.12 outside MSYS2, with the
  packaged `redex-all.exe` and the runner's Android build-tools
  (`zipalign.exe`, `apksigner.bat`, `dexdump.exe`): all 8 tests pass. On
  2buntu, with both configs: 585 opaque predicates resolved, 146 counter
  fields removed, 1 kept, outputs signed.
- jadx plugin (`tests/jadx_e2e.py`): jadx-cli 1.5.7, the jar built from the
  tree, the `deoptfuscator.exe` that `pip install .` put on `PATH`, and
  `REDEX` set to the packaged binary. On 2buntu with `--no-res`, the same
  as on Linux: 15,433 → 6,481 lines of Java (stack-trace lines 3,091 → 0),
  `JADX WARN` 370 → 36, "Code decompiled incorrectly" 8 → 1, jadx's exit
  status 3 → 0; the plugin reported 146 counter fields removed, 585
  predicates resolved, 1 kept. jadx also logged that it left out 14 zip
  entries of the APK whose obfuscated names hold characters Windows does
  not allow in file names (a tab, a newline); they are resources, which
  `--no-res` does not decode.
- Agent tools, with the same installed package: `tests/test_agent.py`
  passes (22 tests; the macOS quarantine test is skipped, as its stand-in
  for `redex-all` is a shell script), the MCP server over stdio and
  `deobfuscate` with the packaged binary included. `tests/smoke_package.py`
  passes with the `deoptfuscator.exe` in Python's `Scripts` folder: the
  CLI, `deoptfuscator mcp` started as an agent's client starts it, and
  `deobfuscate` (146 counter fields removed).

These runs found bugs that only Windows shows, all fixed before the first
zip: the plugin did not extend the command's `PATH` (Windows names the
variable `Path`, and `ProcessBuilder.environment()` is case-sensitive);
the driver crashed writing `--json` output that names obfuscated classes
to a pipe, which Windows writes in its ANSI code page; and two error
messages lost their path (Windows' message for a program that cannot be
started does not name it, and Python's quoted form of an `OSError`
doubles a Windows path's backslashes).

- TODO: not tested on a Windows PC (only on the runner image), in jadx-gui
  on Windows, on Windows on ARM, or from a checkout with CRLF line endings
  (the workflow turns `core.autocrlf` off).
- TODO: the jadx plugin's unit tests do not run on Windows: their stand-in
  for the command is a shell script. `tests/jadx_e2e.py` covers the plugin
  there instead.
