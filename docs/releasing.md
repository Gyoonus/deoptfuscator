# Releasing

The steps that make Deoptfuscator easy to install, and where each one stands.

## 0. GitHub Actions

Until 2026-12-05, GitHub rejected every job before it started: "The job
was not started because your account is locked due to a billing issue."
The lock was lifted in the account's billing settings that day. Since
then, `ci` and `macos` have passed on `main`. `release` and `pypi` have
not run yet: they run for a new `v2*` tag.

## 1. PyPI

The package is `deoptfuscator`. That name had no release on PyPI on
2026-12-05. `pyproject.toml` builds it with hatchling. The README is
rewritten for PyPI at build time: relative links point at GitHub, and
images load from raw.githubusercontent.com. `tests/smoke_package.py`
checks an installed wheel: the CLI, an MCP session over stdio, and
`deobfuscate` when `redex-all` is available. The `package` job in `ci` runs
it on every pull request.

Set up once:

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

1. Set `__version__` in `src/deopt/__init__.py` to the release, for example
   `2.1.0`, and move the CHANGELOG's Unreleased entries under it.
2. Commit, tag `v2.1` and push the tag. `pypi.yml` checks that the tag
   matches the version and is not a dev release. It then builds the package
   and runs the smoke test on the wheel. Last, it uploads the package with
   trusted publishing, so no token is stored. `release.yml` publishes the
   Docker image and the Linux tarball for the same tag.
3. After the first upload, change the install commands in the README and
   in `plugin/.mcp.json` from
   `uvx --from git+https://github.com/Gyoonus/deoptfuscator deoptfuscator mcp`
   to `uvx deoptfuscator mcp` (`tests/test_agent.py` checks that the two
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

TODO: not done. The official MCP Registry lists a server from a
`server.json` that is published with the registry's `mcp-publisher` tool,
and it checks that the PyPI package belongs to the publisher. Three things
have not been checked against the registry's current documentation:

- the exact `server.json` schema;
- how it checks ownership of a PyPI package (it may need a line in the
  README, which would then have to be in the package before upload);
- the namespace (`io.github.<user>/deoptfuscator`).

The package has to be on PyPI first.

## 3. macOS tarball and Homebrew

The `macos` workflow builds `redex-all` on Apple silicon and packages it
with its Homebrew libraries bundled. It then runs the golden test with the
packaged binary. It first passed on `main` on 2026-12-05 (macOS 15).

`release.yml` calls it for each release tag and attaches
`deoptfuscator-<tag>-macos-arm64.tar.gz` to the release, in a separate job
so that a macOS failure leaves the Linux tarball and the image published.
v2's scripts do not build on macOS, so the first release with a macOS
tarball is the next tag (v2.1).

The binaries are signed ad hoc, not notarized. Tested on a Mac on
2026-12-06 with an artifact of the workflow: downloaded with `gh`, the
tarball runs (DeoptfuscatorPass registered, 2buntu fixture as in CI).
Downloaded with a browser, every file is quarantined, and macOS refused
`redex-all` and then each of the 12 libraries it loads from `lib/`, one
at a time, until each was approved. `xattr -dr com.apple.quarantine <dir>`
clears them all at once. `INSTALL.txt` says so first, and the driver adds that
command to the error when `redex-all` fails on a quarantined bundle.

- TODO: a Homebrew tap that installs from that tarball (brew downloads are
  not quarantined).
- TODO: notarization would remove the dialogs for browser downloads too. It
  needs an Apple Developer account (Developer ID certificate) and its
  credentials as secrets of the `macos` workflow; nothing is set up.

Until a release has the macOS tarball, `deobfuscate` needs Linux (the
tarball or Docker). The other tools are plain Python and work on macOS from
the package.
