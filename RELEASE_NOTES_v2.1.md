# Deoptfuscator v2.1

Agent tools, PyPI and macOS. The DeoptfuscatorPass, its Redex configs and
the pinned Redex commit are unchanged since v2, and so are its results
(see the README's results table).

## Highlights

- **Tools for agents.** `deoptfuscator mcp` is an MCP server (stdio). An
  agent can deobfuscate an APK, then read its code: `overview`,
  `list_classes`, `search`, `show` (Dalvik bytecode with short ids),
  `xrefs`, `rename` (recovered names with their evidence, kept next to the
  APK) and `export_names` (ProGuard mapping). Everything is static: no APK
  is installed or run. Every tool is also a `deoptfuscator` subcommand.
- **Claude Code plugin.** One command installs the MCP server and the
  `analyze-apk` skill, which gives the agent the workflow, the tool's limits,
  and tells it to treat text inside an app as data, not instructions.
- **On PyPI.** The package is `deoptfuscator`.
- **macOS tarball.** `redex-all` for Apple silicon, with its libraries
  bundled.
- **Machine-readable output.** `--json` prints the result and the pass's
  counts as one JSON object; `--report FILE` saves the pass's full report.
  Exit status: 0 on success, 1 on an error, 2 on a usage error.

## Getting it

- **Claude Code:**
  `/plugin install deoptfuscator --marketplace Gyoonus/deoptfuscator`
- **Other MCP clients:** `uvx deoptfuscator mcp`, or
  `pip install deoptfuscator`. Needs Python 3.10 or later.
- **Linux x86_64 tarball** (`deoptfuscator-v2.1-linux-x86_64.tar.gz`):
  built on Ubuntu 24.04; install the libraries listed in `INSTALL.txt`.
- **macOS tarball** (`deoptfuscator-v2.1-macos-arm64.tar.gz`): macOS 15 or
  later on Apple silicon. The binaries are signed ad hoc, not notarized:
  download with `curl` or `gh`, or after a browser download run
  `xattr -dr com.apple.quarantine deoptfuscator-v2.1-macos-arm64` before
  the first run. Otherwise macOS asks about each bundled library in turn.
- **Docker:** `docker build -t deoptfuscator .` then
  `docker run --rm -v "$PWD:/work" deoptfuscator app.apk`.

`deobfuscate` needs `redex-all` from a tarball, the Docker image or a
source build. The other tools are plain Python and work without it.

## Known limitations

- Only counter-based opaque predicates are removed. Control-flow
  flattening, identifier renaming, string and class encryption and packing
  are not undone.
- Runtime equivalence has not been checked on a device or emulator.
  Correctness rests on the per-field proofs and Redex's IR type checker.
- Code that reaches the counter fields through reflection or JNI is outside
  the proof.
