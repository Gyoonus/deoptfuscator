# Deoptfuscator

[![CI](https://github.com/Gyoonus/deoptfuscator/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/Gyoonus/deoptfuscator/actions/workflows/ci.yml)
[![Latest release](https://img.shields.io/github/v/release/Gyoonus/deoptfuscator)](https://github.com/Gyoonus/deoptfuscator/releases/latest)

Deoptfuscator removes a specific control-flow obfuscation technique from
Android apps: opaque predicates driven by static counter fields (see
[How it works](#how-it-works)). It was selected for
[BlackHat Arsenal USA 2020](https://www.blackhat.com/us-20/arsenal/schedule/#deoptfuscator-automated-deobfuscation-of-android-bytecode-using-compilation-optimization-19958)
and is described in the IEEE Access paper
"[Deoptfuscator: Defeating Advanced Control-flow Obfuscation Using Android Runtime (ART)](https://ieeexplore.ieee.org/document/9791370)".

> **v2** is a re-implementation on top of [Redex](https://github.com/facebook/redex).
> It needs no AOSP checkout, no prebuilt ART libraries and no Git LFS, and it
> builds and runs on current Linux. The original ART-based implementation (v1)
> that the paper describes is kept at tag
> [`v1`](https://github.com/Gyoonus/deoptfuscator/tree/v1).

## Quick start (Docker)

```sh
docker build -t deoptfuscator .
docker run --rm -v "$PWD:/work" deoptfuscator app.apk
# -> app_deobfuscated.apk, zipaligned and signed with a debug key
```

Options:

```
deoptfuscator.py APK [-o OUT.apk] [-c CONFIG] [-k KEEP_RULES]
                     [--keystore KS --ks-pass pass:...]
                     [--no-sign] [--keep-workdir] [-v]
```

* `config/default.json` (default) removes the opaque predicates and cleans up
  method bodies only: constant propagation, dead code elimination, copy
  propagation, block deduplication and register allocation. Classes and
  methods stay as they are.
* `config/aggressive.json` additionally runs the Redex optimizations the v1
  pipeline used (inlining, CSE, peephole, ...), for smaller, easier-to-read
  code that is further from the original structure.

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

1. Candidates are non-final, non-volatile `private static int` fields.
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
   the junk branches.

Redex's IR type checker runs after every pass, so a broken transformation
aborts the run instead of producing an invalid APK.

The pass writes a report of the fields it removed (and of the candidates it
kept, with the reason) to `out/meta/deoptfuscator-report.json` in the work
directory; run with `--keep-workdir` to look at it.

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
| instructions    |     19,940 |    13,406 |      7,345 |         7,010 |
| methods         |        437 |       437 |        437 |           380 |

`opaque branches` counts `rem-int ..., 2` results that decide an `if-eqz` /
`if-nez`, and `counter updates` counts `rem-int ..., 128` counter updates.
v2 proves all 585 predicates safe to fold and leaves one candidate field
alone, a real program field.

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

* Only the counter-based opaque predicates described above are handled.
  Other control-flow obfuscation techniques, identifier renaming, string
  encryption, class encryption and layout obfuscation are not.
* The safety argument covers bytecode only: code that reads the counter fields
  through reflection or JNI would see them gone.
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
