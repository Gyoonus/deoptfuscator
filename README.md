# Deoptfuscator

<!-- mcp-name: io.github.Gyoonus/deoptfuscator -->

[![CI](https://github.com/Gyoonus/deoptfuscator/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/Gyoonus/deoptfuscator/actions/workflows/ci.yml)
[![Latest release](https://img.shields.io/github/v/release/Gyoonus/deoptfuscator)](https://github.com/Gyoonus/deoptfuscator/releases/latest)
[![Gyoonus/deoptfuscator MCP server](https://glama.ai/mcp/servers/Gyoonus/deoptfuscator/badges/score.svg)](https://glama.ai/mcp/servers/Gyoonus/deoptfuscator)

**Sound deobfuscation for AI agents.**

**[Project page](https://gyoonus.github.io/deoptfuscator/)**: real
control-flow graphs from the test app, before and after deobfuscation,
with the results and the research.

Deoptfuscator removes a specific control-flow obfuscation technique from
Android apps: opaque predicates driven by static counter fields (see
[How it works](#how-it-works)). It was selected for
[BlackHat Arsenal USA 2020](https://www.blackhat.com/us-20/arsenal/schedule/#deoptfuscator-automated-deobfuscation-of-android-bytecode-using-compilation-optimization-19958)
and is described in the IEEE Access paper
"[Deoptfuscator: Defeating Advanced Control-flow Obfuscation Using Android Runtime (ART)](https://ieeexplore.ieee.org/document/9791370)".
Coding agents can use it too: an MCP server lets them deobfuscate an APK,
read its code and record the names they work out. Everything is static,
and no APK is installed or run.

Native code is next. A research prototype on the
[`research/native`](https://github.com/Gyoonus/deoptfuscator/tree/research/native#native-libraries-research-prototype)
branch removes O-LLVM-style bogus control flow from ARM64 and x86-64
`.so` libraries, with the same rule: it changes only the branches it
proves go the same way for every input. It is not in the release yet.

![The deoptfuscator command on the obfuscated 2buntu fixture: a method full of opaque predicates, the same method after deobfuscate, and a recorded class name](docs/demo.gif)

<sub>This is real output on the obfuscated test fixture. It shows one method with its opaque predicates (the
counter field accesses are highlighted), the same method after
`deobfuscate`, and a recorded name. The animation is made with
[scripts/make_demo.py](scripts/make_demo.py).</sub>

## Quick start

For agents in Claude Code, install the plugin: the MCP server and a skill
that tells the agent how to use it ([more clients and the tools](#use-with-agents-mcp)):

```
/plugin install deoptfuscator --marketplace Gyoonus/deoptfuscator
```

To deobfuscate an APK from the command line, use the Docker image
(linux/amd64), which has every tool:

```sh
docker run --rm -v "$PWD:/work" ghcr.io/gyoonus/deoptfuscator app.apk
# -> app_deobfuscated.apk, zipaligned and signed with a debug key
```

On a Mac with Apple silicon (macOS 15 or later), use Homebrew:

```sh
brew install gyoonus/tap/deoptfuscator
deoptfuscator app.apk --no-sign
# -> app_deobfuscated.apk; signing needs the Android SDK's build tools
```

Or build the image yourself with `docker build -t deoptfuscator .` and run
`deoptfuscator` instead of `ghcr.io/gyoonus/deoptfuscator`. Without Docker
or Homebrew, use the
[release tarball](https://github.com/Gyoonus/deoptfuscator/releases/latest)
for Linux or macOS, or the zip for Windows (x86-64, attached to releases
from v2.3 on).

Options:

```
deoptfuscator.py APK [-o OUT.apk] [-c CONFIG] [-k KEEP_RULES]
                     [--keystore KS --ks-pass pass:...]
                     [--no-sign] [--report FILE] [--json]
                     [--keep-workdir] [-v]
```

* `config/default.json` (default) removes the opaque predicates and cleans up
  method bodies only: constant propagation, dead code elimination, copy
  propagation, block deduplication and register allocation. Classes and
  methods stay as they are.
* `config/aggressive.json` additionally runs the Redex optimizations the v1
  pipeline used (inlining, CSE, peephole, ...), for smaller, easier-to-read
  code that is further from the original structure.
* Dex 035 to 039 are read; d8 writes 037 to 039 for apps with a higher
  `minSdkVersion` (039 from 28). The driver runs the whole config on them
  first. Redex runs only some of its passes on code that uses those formats'
  features (interface methods with code, call sites, method handles) and
  stops at the first other one; then the driver runs again, with either
  config, with `DeoptfuscatorPass`, constant and copy propagation, register
  allocation and `ClassReorderingPass`, and says which passes it left out.
  In place of Redex's dead code elimination it runs our
  `DeoptfuscatorDeadValuesPass`, which removes only constants, moves and
  integer arithmetic whose results are never read, so the predicates'
  constant loads go with their branches: the dex 039 fixture goes from 66
  instructions to 46 (56 without it). Calls whose results are unused,
  duplicate blocks and redundant gotos are left as they are. Code that uses
  none of those features gets every pass: the 2buntu fixture with its dex
  magic changed to 039 gives the same output as dex 035.

> **v2** is a re-implementation on top of [Redex](https://github.com/facebook/redex).
> It needs no AOSP checkout, no prebuilt ART libraries and no Git LFS, and it
> builds and runs on current Linux. The original ART-based implementation (v1)
> that the paper describes is kept at tag
> [`v1`](https://github.com/Gyoonus/deoptfuscator/tree/v1).

## Use in jadx

A [jadx](https://github.com/skylot/jadx) plugin runs Deoptfuscator on each
APK that jadx opens, before jadx decompiles it, so jadx shows the
deobfuscated code. It needs jadx 1.5.1 or later, and is in jadx's plugin
list: in jadx-gui, open Plugins > Manage plugins, select Deoptfuscator
under Available and press Install. Or, from the command line:

```sh
jadx plugins --install "github:Gyoonus:deoptfuscator:jadx-deoptfuscator"
```

jadx installs the plugin's jar from the latest release; releases carry it
from v2.2 on. The plugin runs the `deoptfuscator` command, so install that
too: `brew install gyoonus/tap/deoptfuscator` on a Mac, or
`pip install deoptfuscator` with `redex-all` from the
[release tarball](https://github.com/Gyoonus/deoptfuscator/releases/latest)
on `PATH`. On Windows, `pip install deoptfuscator` and take
`redex-all.exe` from the Windows zip (releases from v2.3 on); put it on
`PATH`, or set the `REDEX` environment variable to it with `setx` (as the
zip's `INSTALL.txt` shows), which jadx-gui started from the Start menu
sees too. The plugin looks for
the command on `PATH`, in `~/.local/bin`, in `/opt/homebrew/bin` and
`/usr/local/bin` (jadx-gui started from the macOS Finder gets a short
`PATH`), on Windows in pip's `Scripts` folders (which python.org's
installer leaves off `PATH`), or where the option `deoptfuscator.path`
says.

- jadx loads the deobfuscated copy in place of the APK only when the
  DeoptfuscatorPass removed at least one counter field. An app without this
  obfuscation opens unchanged.
- The copy keeps the APK's file name and is not signed. It is kept, with
  the pass's counts, in jadx's cache directory (`plugins-data/deoptfuscator`),
  so the same APK is deobfuscated once per Deoptfuscator version.
- When the command is missing or fails, jadx opens the original APK and its
  log says why.
- Options (`-P<name>=<value>` with jadx-cli): `deoptfuscator.enable`
  (default `yes`), `deoptfuscator.path`, `deoptfuscator.timeout` (seconds,
  default 600), and two for name suggestions (below).

On the 2buntu fixture, decompiled with jadx 1.5.6 (`jadx --no-res`), with
the plugin's own source in [jadx-plugin/](jadx-plugin/):

| | Without the plugin | With the plugin |
|---|---:|---:|
| Lines of Java | 15,433 | 6,481 |
| `JADX WARN` comments | 370 | 36 |
| Methods marked "Code decompiled incorrectly" | 8 | 1 |
| Errors jadx reports at the end | 14 | 0 |

The lines of Java leave out the stack traces jadx writes into the error
comments of methods it fails on. Without the plugin, a `StackOverflowError`
in jadx's region maker adds 2,000 to 3,100 more, depending on the run; with
the plugin there are none.

### Name suggestions in jadx-gui

Right-click a class, method or field in jadx-gui's code view and choose
**Suggest names with Claude**. The plugin runs
[`deoptfuscator suggest-names`](#name-suggestions-without-an-agent) on the
code jadx shows, which is Deoptfuscator's output:

1. A dry run estimates the cost; nothing is sent yet.
2. A dialog shows the estimate for each model: pick Opus (the default,
   preselected) or Sonnet, or cancel. A class asks for itself and its
   obfuscated members, a method or field for itself.
3. The code of that class family is sent to the Claude API with your own
   credentials: `ANTHROPIC_API_KEY` in jadx's environment, or a sign-in
   with `ant auth login` (jadx-gui started from the macOS Finder does not
   see variables set in a shell profile; the sign-in is read from a file).
4. The suggestions are listed with Claude's reasons, and can be edited.
   Checked rows are renamed in jadx as a rename of your own is, and kept
   in the jadx project's renames.

It needs the `deoptfuscator` command with the `anthropic` package:
`pip install 'deoptfuscator[llm]'`, or Homebrew's command, which has it
from v2.4 on. Options: `deoptfuscator.model`
(`opus`, `sonnet` or a model id, to skip the choice) and
`deoptfuscator.effort` (default `medium`). On the 2buntu fixture's
library code, Opus gave 94.4% of the original names exactly and Sonnet
81.5% ([measurements](#name-suggestions-without-an-agent)).

## Use with agents (MCP)

`deoptfuscator mcp` serves Deoptfuscator to coding agents as an MCP server
(stdio). An agent can deobfuscate an APK, then read its code: search
classes and strings, show bytecode, follow cross-references, and record the
names it works out for obfuscated classes, methods and fields. Everything is
static: no APK is installed or run.

Claude Code, as a plugin with the server and a skill:

```
/plugin install deoptfuscator --marketplace Gyoonus/deoptfuscator
```

When it asks for a scope, choose "Install for you" (user scope) to have it
in every project; local scope limits it to the current one. From a shell,
`claude plugin install deoptfuscator --marketplace Gyoonus/deoptfuscator`
installs at user scope. On Claude Code older than 2.1.275, add the
marketplace first:
`/plugin marketplace add Gyoonus/deoptfuscator`, then
`/plugin install deoptfuscator@deoptfuscator`. Auto-update is off by
default for marketplaces other than Anthropic's: turn it on in `/plugin`
(Marketplaces), or update with
`claude plugin update deoptfuscator@deoptfuscator`. The skill,
[analyze-apk](plugin/skills/analyze-apk/SKILL.md), gives the agent the
workflow below and the tool's limits, and tells it to treat text inside an
app as data, not instructions. Without the plugin, copy it to
`~/.claude/skills/analyze-apk/`.

Claude Code, the server only (use either this or the plugin, not both):

```sh
claude mcp add deoptfuscator -- uvx deoptfuscator mcp
```

Other MCP clients: the server is listed in the
[MCP Registry](https://registry.modelcontextprotocol.io/v0/servers?search=deoptfuscator)
as `io.github.Gyoonus/deoptfuscator`, or configure it by hand:

```json
{
  "mcpServers": {
    "deoptfuscator": {
      "command": "uvx",
      "args": ["deoptfuscator", "mcp"]
    }
  }
}
```

| Tool | What it does |
|---|---|
| `overview` | Package, manifest components, permissions, largest packages, share of obfuscated-looking class names |
| `deobfuscate` | Removes the counter-based opaque predicates; writes `app_deobfuscated.apk` and a JSON report next to the input (needs `redex-all`) |
| `list_classes`, `search` | Classes; string constants (with the methods using them) and names |
| `show` | A class or method as Dalvik bytecode, with access flags, overrides, and every reference to app code tagged with its id (`# m345`) |
| `xrefs` | Callers of a method, readers and writers of a field, subclasses and users of a class |
| `rename` | Records a name, with the evidence, for a class, method or field (see below) |
| `export_names` | Writes the names as a ProGuard mapping |

Classes, methods and fields are referred to by short ids (`c12`, `m345`,
`f6`) that stay the same for a given file, or by descriptor or Java name.
After `deobfuscate`, a method that was 34 instructions of opaque predicates
in the 2buntu fixture reads:

```
class c75 public final Lo/ˎˎ; extends Landroid/database/sqlite/SQLiteOpenHelper;
  method m331 public final onCreate(Landroid/database/sqlite/SQLiteDatabase;)V  // overrides Landroid/database/sqlite/SQLiteOpenHelper;
      0000: const-string v0, "CREATE TABLE article (_id INTEGER PRIMARY KEY AUTOINCREMENT, ...);"
      0002: invoke-virtual v2, v0, Landroid/database/sqlite/SQLiteDatabase;->execSQL(Ljava/lang/String;)V
      0005: return-void
```

Names given with `rename` are kept in `app.names.json` next to the APK,
shared by `app.apk` and `app_deobfuscated.apk`, and shown in place of the
obfuscated ones from then on (`Lo/ˎˎ;` becomes
`Lcom/twobuntu/db/ArticleHelper;`; inner classes follow their outer class's
name). A method
is renamed together with the methods it overrides or is overridden by;
methods that override Android platform methods keep their names, and names
that would clash are refused. The APK itself is never modified.

Requirements: Python 3.10 or later. `uvx` installs the
[`deoptfuscator` package](https://pypi.org/project/deoptfuscator/) from
PyPI with `androguard` and `mcp`, and a newer Python if yours is older.
If the first start takes longer than the client waits (`/mcp` shows the
server failed or still reconnecting), run `uvx deoptfuscator --version`
once in a terminal, then reconnect.
`deobfuscate` also needs `redex-all` on `PATH` or in `$REDEX`. On a Mac
with Apple silicon, `brew install gyoonus/tap/deoptfuscator` puts it on
`PATH`. Otherwise take it from the
[release tarball](https://github.com/Gyoonus/deoptfuscator/releases/latest)
for Linux x86_64 or macOS (Apple silicon, macOS 15 or later), the zip for
Windows x86-64 (releases from v2.3 on; `redex-all.exe`), or
[build it from source](#building-without-docker). The macOS binaries are
not notarized: download the tarball with `curl` or `gh`, or after a browser
download run `xattr -dr com.apple.quarantine` on the extracted directory.
Platform overrides are recognized with the Android SDK's `android.jar`,
found through `ANDROID_HOME` (without it, only `java.lang.Object`'s
methods are known).

Every tool is also a command, for agents that only have a shell
(`pip install deoptfuscator`, or prefix each command with `uvx`):

```sh
deoptfuscator overview app.apk
deoptfuscator deobfuscate app.apk      # app_deobfuscated.apk, unsigned, and a report
deoptfuscator show app_deobfuscated.apk m331
deoptfuscator rename app.apk c75 com.twobuntu.db.ArticleHelper --note "SQLiteOpenHelper of the twobuntu database"
```

For scripts, `deoptfuscator deobfuscate APK --json` and
`deoptfuscator APK --json` print the result as one JSON object: the output
APK, the report's path, and the counts (opaque predicates resolved,
counter fields removed, candidates kept, by reason).
`deoptfuscator APK --report FILE` writes the pass's full report. The
commands exit with 0 on success, 1 on an error (the message goes to
stderr, and with `--json` also to stdout as `{"error": ...}`) and 2 on a
usage error.

### Example: an agent on the 2buntu fixture

An agent got only `tests/fixtures/2buntu/obfuscated.apk`, these tools and
a one-paragraph task: find out what the app does, and recover the
original names of its obfuscated classes, methods and fields. One session
took 68 turns, 18 minutes and $9.63 of API use. In it, the agent did the
following:

- It called `deobfuscate` first and read only the deobfuscated APK after
  that.
- It named all 82 obfuscated classes and all 182 obfuscated methods that
  do not override platform methods. It also named 301 of the 314 fields.
  The other 13 are synthetic `this$0` fields, a name that the server
  refused at the time; it accepts them now.
- It described the app correctly as a news reader for 2buntu.com, and
  named the bundled libraries: Universal Image Loader, parts of Apache
  Commons IO, and Android support code.

Checked against the original names, it got 172 of 178 right in the
bundled image loader and 21 of 30 in the app's own code. Both are public
open source, so some of this may be the model remembering them rather
than reading the code. For code a model has never seen, take these
numbers as an upper bound.

The same session without `redex-all`, where the agent read the
obfuscated code throughout, was about as accurate but covered less: 153
methods and 265 fields. The opaque predicates make methods longer, so
`show` cut 27 of its 145 listings at 400 lines, against 2 of 123 after
deobfuscation. Sessions with other models and efforts cost from $0.19 to
$23.97. Effort mattered: at medium effort, the two cheaper models named
mostly classes and then stopped. Each of these results comes from a
single session.
The task, harness, transcripts and scoring are in the experiment's
[write-up](https://github.com/Gyoonus/deoptfuscator/blob/research/experiments/experiments/symbol_recovery/README.md#step-5-an-agent-with-the-mcp-server-agentnamespy).

### Name suggestions without an agent

`deoptfuscator suggest-names` asks Claude directly for the original names
of obfuscated classes, methods and fields, from how the code uses them:
the idea of DeGuard (Bichsel et al., CCS 2016), with Claude in place of
its statistical model. It uses your own Claude API
credentials and the `anthropic` package:

```sh
pip install 'deoptfuscator[llm]'
export ANTHROPIC_API_KEY=...                           # or: ant auth login
deoptfuscator suggest-names app.apk --dry-run            # prompts and a cost estimate; sends nothing
deoptfuscator suggest-names app.apk                      # every identifier whose name looks obfuscated
deoptfuscator suggest-names app.apk m252 --model sonnet  # one method; a class stands for itself and its members
```

- It always reads Deoptfuscator's output. The APK is deobfuscated first,
  so `redex-all` is needed (the result is cached), and the requests show
  the deobfuscated code whenever counter fields were removed. In the
  research prototype on the 2buntu fixture, deobfuscated code took 47%
  fewer input tokens and gave slightly more exact names: 89.3% against
  87.6% of 178 library identifiers, one run each
  ([write-up](https://github.com/Gyoonus/deoptfuscator/blob/research/experiments/experiments/symbol_recovery/README.md)).
- One request per class family (a class and the classes nested in it)
  shows the family's declarations and bytecode, and the answer is JSON.
  Names already recorded are shown in the code and never replaced.
- The model is `opus` (the newest Opus model) by default, the more
  accurate in the measurements below; `--model sonnet` costs about half
  as much, and `--model` also takes a model id. `DEOPTFUSCATOR_MODEL`
  sets another default.
- Suggestions are written to `app.names.json`, marked with the model that
  made them (`show` prints `// suggested by ...`), and are exported like
  any other names. A later `rename` replaces a suggestion. `--no-write`
  only prints them.
- The families' code is sent to the Claude API. Requests estimated above
  $0.50 are sent only after you confirm, or with `--yes`. For the 2buntu
  fixture, `--dry-run` estimates 61 requests and about 246K input tokens:
  about $0.92 with `--model sonnet` or $1.84 with `--model opus`, at list
  prices.
- Measured on the same 178 library identifiers of the 2buntu fixture
  (`tests/eval_suggest.py`: 29 requests, the families that hold them;
  effort `medium`; one run each, 2026-12-09):

  | | `--model opus` | `--model sonnet` |
  |---|---:|---:|
  | Exact names (case ignored) | 168 (94.4%) | 145 (81.5%) |
  | Classes / methods / fields exact | 30/36, 72/73, 66/69 | 23/36, 62/73, 60/69 |
  | Sub-token F1 (mean) | 0.966 | 0.884 |
  | Input tokens (169,784 of them written to the prompt cache) | 171,281 | 171,281 |
  | Output tokens | 22,815 | 16,382 |
  | Cost, from the API's token counts at list prices | $1.31 | $0.59 |

  Most of Opus's misses are near: `BaseDiskCache` for the library's
  `BaseDiscCache`, `Logger` for its logger class `L`, `Size` for
  `ImageSize`. One expected method was not asked: suggest-names skips it
  as synthetic, and its expected name looks doubtful
  ([tests/fixtures/README.md](tests/fixtures/README.md)). For comparison,
  the research prototype, whose prompts differ in detail, gave 89.3% with
  Opus on the same identifiers.

  These runs marked each family for the prompt cache, and none was read
  back: each family is sent once, and a repeated request is answered from
  the answer cache on disk. So 169,784 input tokens paid the 25% premium
  for cache writes, and nothing was saved. suggest-names no longer marks
  them. At the same token counts, that costs $1.14 with Opus and $0.51
  with Sonnet (computed, not measured). The dry run estimated $1.12 and
  $0.56.

## How it works

The obfuscation technique Deoptfuscator targets drives opaque predicates with
`private static int` counter fields. Counters are updated from each other with
parity-preserving arithmetic, and the inserted branches test the parity of the
result:

```smali
# <clinit>: a = 0 (even), b = 1 (odd)
sget v1, Lo/AuX;->ॱˎ:I        # a, always even
add-int/lit8 v1, v1, 0xf
rem-int/lit16 v2, v1, 0x80
sput v2, Lo/AuX;->ॱˋ:I        # b = (a + 15) % 128, always odd
rem-int/lit8 v1, v1, 0x2
if-nez v1, :cond_22           # (a + 15) is always odd: always taken
```

Only one side of each branch is the original code; the other side is junk
(in the test app, for example, code that divides by zero). The parity
invariant guarantees that the original side is always taken.

Deoptfuscator fixes each counter to the value its class initializer gives it
and lets an optimizing compiler fold the predicates away. v1 used ART's
optimizing compiler for this and assumed the rewrite was safe. v2 does it in
one Redex pass, `DeoptfuscatorPass` ([redex-pass/](redex-pass/)), and only
rewrites a counter when it can prove that this preserves the app's behaviour:

1. Candidates are non-final, non-volatile `private static int` fields that
   no method handle names (a field handle, from dex 038 on, reads or writes
   its field without a field instruction).
2. Values read from a candidate may only flow through parity-preserving
   integer arithmetic into `if-eqz` / `if-nez` tests of `x % 2` or `x & 1`, or
   into writes to other candidates. Values written to it may only be computed
   from constants and candidates.
3. Every write must keep the parity of the field's initial value. The pass
   checks this by evaluating each written expression over parities, and it
   checks that no read can happen before `<clinit>` stores the initial value.
4. Then the parity is the same at every read, so every read is replaced by the
   initial value and every write is deleted, along with the field. Redex's
   `ConstantPropagationPass` and `LocalDcePass` fold the predicates and drop
   the junk branches. On code that uses the features of dex 037 and later,
   where Redex does not run `LocalDcePass`, our `DeoptfuscatorDeadValuesPass`
   ([redex-pass/DeadValuesPass.cpp](redex-pass/DeadValuesPass.cpp)) removes
   the dead constant loads instead.

Redex's IR type checker runs after every pass, so a broken transformation
aborts the run instead of producing an invalid APK.

The pass writes a report of the fields it removed (and of the candidates it
kept, with the reason). `--report FILE` saves it; the `deobfuscate` tool
and subcommand write it next to the output APK.

Redex is run with [config/keep-all.pro](config/keep-all.pro), which keeps
every class and member, so nothing is removed or renamed just because Redex
cannot see it used (pass your own rules with `--keep-rules`).

## Results

On the obfuscated 2buntu app in
[tests/fixtures/2buntu](tests/fixtures/2buntu), measured with
[tests/dexmetrics.py](tests/dexmetrics.py):

|                 | obfuscated | v1 (2020) | v2 default | v2 aggressive |
|-----------------|-----------:|----------:|-----------:|--------------:|
| opaque branches |        585 |        56 |      **0** |         **0** |
| counter updates |        585 |       577 |      **0** |         **0** |
| switches        |        434 |        11 |          9 |             9 |
| instructions    |     19,940 |    13,406 |      7,345 |         7,019 |
| methods         |        437 |       437 |        437 |           380 |

`opaque branches` counts `rem-int ..., 2` results that decide an `if-eqz` /
`if-nez`, and `counter updates` counts `rem-int ..., 128` counter updates.
v2 proves all 585 predicates safe to fold and leaves one candidate field
alone, a real program field.

On an app obfuscated with [Obfuscapk](https://github.com/ClaudiuGeorgiu/Obfuscapk)'s
control-flow obfuscators (`ArithmeticBranch`, `Goto`, `Reorder`):
ringdroid, in [tests/fixtures/obfuscapk](tests/fixtures/obfuscapk/RESULTS.md):

|                       | original | obfuscated | v2 on original | v2 on obfuscated |
|-----------------------|---------:|-----------:|---------------:|-----------------:|
| conditional branches  |      394 |        592 |            388 |          **388** |
| instructions          |    9,424 |     32,231 |          9,062 |            9,064 |
| mean method size      |     21.8 |       74.4 |           20.9 |             20.9 |

These predicates are not counter-based, so DeoptfuscatorPass resolves none
of them. The rest of the default pipeline removes all 198 inserted
branches: constant propagation, dead code elimination and the other
cleanup passes. The obfuscated app ends with as many branches as
the original one after the same cleanup.

## Building without Docker

You need the Redex build dependencies (Ubuntu 22.04 or later):

```sh
sudo apt-get install cmake ninja-build g++ git python3 \
  binutils-dev libiberty-dev libjemalloc-dev libjsoncpp-dev liblz4-dev \
  liblzma-dev zlib1g-dev libprotobuf-dev protobuf-compiler \
  libboost-filesystem-dev libboost-iostreams-dev libboost-program-options-dev \
  libboost-regex-dev libboost-system-dev libboost-thread-dev \
  zipalign apksigner dexdump

scripts/build_redex.sh              # Redex at the commit in REDEX_COMMIT
export REDEX=$PWD/build/redex-build/redex-all
python3 deoptfuscator.py app.apk
python3 tests/test_golden.py        # golden test against v1's output
```

The first build compiles all of Redex (about an hour on 4 cores); after
changing the pass, re-running the script only recompiles the pass.

## Limitations

* DeoptfuscatorPass handles the counter-based opaque predicates described
  above. Predicates that constant propagation can fold on its own, such as
  Obfuscapk's `ArithmeticBranch`, are removed by the rest of the pipeline
  (see [Results](#results)). Other control-flow obfuscation (for example
  control-flow flattening), identifier renaming, string encryption, class
  encryption and layout obfuscation are not undone. The agent tools help
  recover names, but they do not undo renaming in the APK.
* The safety argument covers bytecode only: code that reads the counter fields
  through reflection or JNI would see them gone. (Counters that a method
  handle names are kept.)
* The output is signed with the debug key in `deoptfuscator.keystore`
  (password `123456`) and is meant for analysis.

## Publication

```bibtex
@article{you2022deoptfuscator,
    title = "Deoptfuscator: Defeating Advanced Control-flow Obfuscation Using Android Runtime (ART)",
    journal = "IEEE Access",
    volume = "10",
    pages = "61426-61440",
    year = "2022",
    issn = "2169-3536",
    doi = "10.1109/ACCESS.2022.3181373",
    url = "https://ieeexplore.ieee.org/document/9791370",
    author = "You, Geunha and Kim, Gyoosik and Han, Sangchul and Park, Minkyu and Cho, Seong-je",
    keywords = "Android app, malicious app, obfuscation, deobfuscation, control-flow obfuscation"
}
```

## Contact

* E-mail: gyoonus at gmail dot com [Gyoosik Kim (김규식)]

## Acknowledgement

This research was supported by Basic Science Research Program through the
National Research Foundation of Korea (NRF) funded by the Ministry of Science
and ICT (no. 2018R1A2B2004830).

![NRF](https://user-images.githubusercontent.com/64211521/80204259-7e798980-8663-11ea-95f1-ff19ccb86a77.jpg)
