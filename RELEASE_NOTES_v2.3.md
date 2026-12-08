# Deoptfuscator v2.3

Sound deobfuscation for AI agents, now on Windows. The DeoptfuscatorPass,
its Redex configs and its results are the same as in v2.2 (see the
README's results table); this release adds a Windows build and fixes what
only Windows showed.

Native code is the project's next target: a research prototype on the
[`research/native`](https://github.com/Gyoonus/deoptfuscator/tree/research/native#native-libraries-research-prototype)
branch removes O-LLVM-style bogus control flow from ARM64 and x86-64 `.so`
libraries. It is not in this release.

## Highlights

- **Windows (x86-64).** `deoptfuscator-v2.3-windows-x86_64.zip` holds
  `redex-all.exe` with the pass, built with MSYS2's MinGW-w64 toolchain (a
  build Redex calls experimental) and statically linked, so it needs no
  other files. On GitHub's Windows runner, outside MSYS2, it gives the same
  results as on Linux: on the 2buntu fixture, 146 counter fields removed
  and 585 opaque predicates resolved.
- **jadx on Windows.** With jadx-cli 1.5.7 on that runner, the plugin takes
  the 2buntu fixture's output from 15,433 to 6,481 lines of Java, as on
  Linux. On Windows the plugin also looks for `deoptfuscator.exe` in pip's
  `Scripts` folders, which python.org's installer leaves off `PATH`.
- **Agent tools on Windows.** The `deoptfuscator` command and its MCP
  server pass their tests there, `deobfuscate` with `redex-all.exe`
  included.

## Fixed

These only showed on Windows:

- `--json` output: the driver and the CLI write UTF-8 whatever the locale.
  Windows writes pipes in its ANSI code page, where printing an obfuscated
  name raised `UnicodeEncodeError`, so the jadx plugin got no result.
- The jadx plugin did not extend the command's `PATH`, because Windows
  names the variable `Path`.
- Error messages name the path: a `redex-all` that cannot be started is
  reported as `cannot run PATH: reason`, and a missing file as
  `path: reason`, without doubled backslashes.

## Getting it

- **jadx** (1.5.1 or later):
  `jadx plugins --install "github:Gyoonus:deoptfuscator:jadx-deoptfuscator"`,
  with the `deoptfuscator` command installed: Homebrew on a Mac, or pip
  with `redex-all` on `PATH`. On Windows, `pip install deoptfuscator` and
  set `REDEX` to `redex-all.exe` from the zip with `setx`, as its
  `INSTALL.txt` shows.
- **Claude Code:**
  `/plugin install deoptfuscator --marketplace Gyoonus/deoptfuscator`
- **Other MCP clients:** `uvx deoptfuscator mcp`, or
  `pip install deoptfuscator`. Needs Python 3.10 or later.
- **Homebrew** (Apple silicon, macOS 15 or later):
  `brew install gyoonus/tap/deoptfuscator`
- **Downloads:**
  - `deoptfuscator-v2.3-linux-x86_64.tar.gz` (Ubuntu 24.04 libraries, see
    `INSTALL.txt`)
  - `deoptfuscator-v2.3-macos-arm64.tar.gz` (Apple silicon, macOS 15 or
    later; download with `curl` or `gh`, or run
    `xattr -dr com.apple.quarantine` on the extracted directory after a
    browser download)
  - `deoptfuscator-v2.3-windows-x86_64.zip` (x86-64; see `INSTALL.txt`)
  - `jadx-deoptfuscator-2.3.0.jar` (the jadx plugin, which jadx installs
    itself)
- **Docker** (linux/amd64):
  `docker run --rm -v "$PWD:/work" ghcr.io/gyoonus/deoptfuscator:v2.3 app.apk`

## Known limitations

- Only counter-based opaque predicates are removed. Control-flow
  flattening, identifier renaming, string and class encryption and packing
  are not undone.
- Runtime equivalence has not been checked on a device or emulator.
  Correctness rests on the per-field proofs and Redex's IR type checker.
- The Windows build has been tested on GitHub's Windows runner only: not
  yet on a Windows PC, in jadx-gui on Windows, or on Windows on ARM.
- The jadx plugin has been tested on Linux (jadx-cli and jadx-gui) and on
  that Windows runner (jadx-cli), not yet on macOS.
