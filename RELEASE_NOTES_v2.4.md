# Deoptfuscator v2.4

Sound deobfuscation for AI agents, now with name suggestions from Claude.
The DeoptfuscatorPass, its Redex configs and its results are the same as
in v2.3 (see the README's results table). This release asks Claude for
the original names of obfuscated classes, methods and fields, from the
command line and from jadx-gui. It always does so on Deoptfuscator's
output.

Native code is the project's next target: a research prototype on the
[`research/native`](https://github.com/Gyoonus/deoptfuscator/tree/research/native#native-libraries-research-prototype)
branch removes O-LLVM-style bogus control flow from ARM64 and x86-64 `.so`
libraries. It is not in this release.

## Highlights

- **`deoptfuscator suggest-names APK [TARGET ...]`** asks Claude for
  names from how the code uses them: DeGuard's idea, with Claude in place
  of its statistical model.
  - **Requests.** Each request shows one class family's declarations and
    bytecode, and the answer is JSON. The APK is deobfuscated first, so
    the requests show code without the opaque predicates.
  - **Names file.** The names go to the APK's names file, marked with the
    model that made them, and never replace names recorded before.
  - **Cost.** `--dry-run` writes the prompts and estimates the cost
    without sending anything. Requests estimated above $0.50 need a
    confirmation or `--yes`.
  - **Credentials.** It uses your own: `ANTHROPIC_API_KEY`, or a sign-in
    with `ant auth login`. Install it with
    `pip install 'deoptfuscator[llm]'`.
- **Opus by default.** On 178 library identifiers of the 2buntu fixture,
  one run each at effort `medium`:

  | | `--model opus` | `--model sonnet` |
  |---|---:|---:|
  | Exact names (case ignored) | 168 (94.4%) | 145 (81.5%) |
  | Sub-token F1 (mean) | 0.966 | 0.884 |
  | Cost at list prices, as measured | $1.31 | $0.59 |

  Most of Opus's misses are near ones, such as `BaseDiskCache` for the
  library's `BaseDiscCache`. The library is open source, so a model may
  remember it: take these numbers as an upper bound for an app's own
  code. `--model sonnet` costs about half as much, and
  `DEOPTFUSCATOR_MODEL` sets another default.
- **jadx-gui: Suggest names with Claude.** Right-click a class, method or
  field in the code view. A dialog shows the estimated cost for each
  model, with Opus first and preselected. Then the suggestions are
  listed with Claude's reasons; you can edit them, and the checked ones
  become jadx renames. Options: `deoptfuscator.model` and
  `deoptfuscator.effort`.
- **Measuring it.** `tests/eval_suggest.py` scores suggest-names against
  the 178 expected names (`tests/fixtures/2buntu/expected-names.json`).
  It sends requests and costs money; `--dry-run` sends nothing.

## Changed

- **Prompt cache.** Requests no longer mark the family's code for the
  prompt cache. In the measured runs nothing was read back, and the
  premium for cache writes was a cost with no return. At the same token
  counts, the runs above would cost $1.14 and $0.51 (computed, not
  measured).
- **More names count as obfuscated.** Class names that are Windows
  device names, such as `Con` or `aUX` (16 in the 2buntu fixture), and
  Java keywords now count as obfuscated, so suggest-names asks about them.

## Fixed

- Deobfuscating an APK that does not exist reports the missing file, not
  a missing `redex-all`.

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
  - `deoptfuscator-v2.4-linux-x86_64.tar.gz` (Ubuntu 24.04 libraries, see
    `INSTALL.txt`)
  - `deoptfuscator-v2.4-macos-arm64.tar.gz` (Apple silicon, macOS 15 or
    later; download with `curl` or `gh`, or run
    `xattr -dr com.apple.quarantine` on the extracted directory after a
    browser download)
  - `deoptfuscator-v2.4-windows-x86_64.zip` (x86-64; see `INSTALL.txt`)
  - `jadx-deoptfuscator-2.4.0.jar` (the jadx plugin, which jadx installs
    itself)
- **Docker** (linux/amd64):
  `docker run --rm -v "$PWD:/work" ghcr.io/gyoonus/deoptfuscator:v2.4 app.apk`

## Known limitations

- Only counter-based opaque predicates are removed. Control-flow
  flattening, identifier renaming, string and class encryption and packing
  are not undone. Name suggestions are guesses from the code, not
  recovered facts.
- Name suggestions send the code of the classes asked about to the Claude
  API. The accuracy above was measured once per model, on library code.
- The jadx action was tested in jadx-gui 1.5.6 on Linux, with a stand-in
  for the API call. The requests themselves were measured through the
  command's code in `tests/eval_suggest.py`.
- Runtime equivalence has not been checked on a device or emulator.
  Correctness rests on the per-field proofs and Redex's IR type checker.
- The Windows build has been tested on GitHub's Windows runner only: not
  yet on a Windows PC, in jadx-gui on Windows, or on Windows on ARM.
- The jadx plugin has been tested on Linux (jadx-cli and jadx-gui) and on
  that Windows runner (jadx-cli), not yet on macOS.
