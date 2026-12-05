# Releasing

The steps that make Deoptfuscator easy to install, and where each one stands.

## 0. GitHub Actions has to run first

None of the workflows (`ci`, `macos`, `release`, `pypi`) has run. GitHub
rejects every job before it starts: "The job was not started because your
account is locked due to a billing issue." The lock is lifted in the
account's billing settings on GitHub. Until then, the CI badge in the README
shows failing, and the steps below that rely on Actions cannot run.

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

While Actions is locked, the package can be uploaded by hand with a PyPI
API token:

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
packaged binary. It has never run (step 0).

- TODO: once the workflow passes, have `release.yml` call it
  (`workflow_call` with `ref` and `version`, which `macos.yml` already
  accepts) and attach the macOS tarball to the release.
- TODO: a Homebrew tap that installs from that tarball.

Until then, `deobfuscate` needs Linux (the tarball or Docker). The other
tools are plain Python and work on macOS from the package.
