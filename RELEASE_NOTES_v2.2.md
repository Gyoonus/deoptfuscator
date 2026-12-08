# Deoptfuscator v2.2

Sound deobfuscation for AI agents, now inside jadx. The DeoptfuscatorPass,
its Redex configs, the driver and the agent tools are the same as in
v2.1.1, and so are the results (see the README's results table).

Native code is the project's next target: a research prototype on the
[`research/native`](https://github.com/Gyoonus/deoptfuscator/tree/research/native#native-libraries-research-prototype)
branch removes O-LLVM-style bogus control flow from ARM64 and x86-64 `.so`
libraries. It is not in this release.

## Highlights

- **jadx plugin.** jadx runs the `deoptfuscator` command on each APK it
  opens and loads the deobfuscated copy in its place, so the opaque
  predicates are gone before jadx decompiles. An app without this
  obfuscation opens unchanged. Results are cached per APK. On the 2buntu
  fixture with jadx 1.5.6, the output goes from 15,433 to 6,481 lines of
  Java, not counting the stack traces jadx writes for the methods it fails
  on, and from 14 errors to none. This release attaches the plugin's jar,
  `jadx-deoptfuscator-2.2.0.jar`.
- **Homebrew.** `brew install gyoonus/tap/deoptfuscator` installs the macOS
  tarball with `redex-all` on `PATH`, and macOS does not ask about each
  library as it does after a browser download.
- **Project page.** https://gyoonus.github.io/deoptfuscator/ shows real
  control-flow graphs of the test app before and after deobfuscation.
- **Descriptions.** The PyPI, plugin and MCP Registry descriptions say what
  the project is ("sound deobfuscation for AI agents") and that native
  libraries are next.

## Getting it

- **jadx** (1.5.1 or later):
  `jadx plugins --install "github:Gyoonus:deoptfuscator:jadx-deoptfuscator"`,
  with the `deoptfuscator` command installed (Homebrew, or pip with
  `redex-all` on `PATH`).
- **Claude Code:**
  `/plugin install deoptfuscator --marketplace Gyoonus/deoptfuscator`
- **Other MCP clients:** `uvx deoptfuscator mcp`, or
  `pip install deoptfuscator`. Needs Python 3.10 or later.
- **Homebrew** (Apple silicon, macOS 15 or later):
  `brew install gyoonus/tap/deoptfuscator`
- **Tarballs:** `deoptfuscator-v2.2-linux-x86_64.tar.gz` (Ubuntu 24.04
  libraries, see `INSTALL.txt`) and `deoptfuscator-v2.2-macos-arm64.tar.gz`
  (Apple silicon, macOS 15 or later; download with `curl` or `gh`, or run
  `xattr -dr com.apple.quarantine` on the extracted directory after a
  browser download).
- **Docker** (linux/amd64):
  `docker run --rm -v "$PWD:/work" ghcr.io/gyoonus/deoptfuscator:v2.2 app.apk`

## Known limitations

- Only counter-based opaque predicates are removed. Control-flow
  flattening, identifier renaming, string and class encryption and packing
  are not undone.
- Runtime equivalence has not been checked on a device or emulator.
  Correctness rests on the per-field proofs and Redex's IR type checker.
- The jadx plugin has been tested on Linux only. There is no `redex-all`
  build for Windows.
