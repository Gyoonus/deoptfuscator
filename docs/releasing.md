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
2. Commit, tag `v2.1` and push the tag. Creating the release on the web
   with a new tag works too (v2.1 was released that way from a phone):
   `release.yml` then fills its notes from `RELEASE_NOTES_<tag>.md` if
   they are empty. `pypi.yml` checks that the tag
   matches the version and is not a dev release. It then builds the package
   and runs the smoke test on the wheel. Last, it uploads the package with
   trusted publishing, so no token is stored. `release.yml` publishes the
   Docker image and the Linux tarball for the same tag.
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
`io.github.Gyoonus/deoptfuscator` 2.1.1 as active.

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
formula pointed at v2.1.1 the same day and at v2.2 (PyPI 2.2.0) on
2026-12-08, its checksum matching the release asset's digest; neither has
been installed on a Mac yet.

- TODO: `brew audit` and `brew style` have not been run on the formula
  (only its Ruby syntax was checked), and neither has `brew test`.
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

- TODO: the list pull request. The location id resolves now (above).
- TODO: not tested on macOS or Windows. On Windows the plugin looks for
  `deoptfuscator.exe`, `.cmd` or `.bat`, but there is no `redex-all` build
  for Windows.
