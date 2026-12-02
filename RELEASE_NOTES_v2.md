# Deoptfuscator v2 — release notes (draft)

Deoptfuscator v2 is a re-implementation on top of
[Redex](https://github.com/facebook/redex). It removes opaque predicates
driven by static counter fields from Android apps, and it does so only where
it can prove that the rewrite preserves the app's behaviour. It needs no AOSP
checkout, no prebuilt ART libraries and no Git LFS, and runs on current Linux.
The ART-based version described in the paper is kept at tag
[`v1`](https://github.com/Gyoonus/deoptfuscator/tree/v1).

## Highlights

- **A Redex pass, `DeoptfuscatorPass`.** It finds the `private static int`
  counters, replaces their reads with their initial values and deletes their
  writes. Redex's constant propagation and dead code elimination then fold
  the predicates.
- **Proof instead of assumption.** v1 assumed that both sides of an opaque
  branch behave the same. They do not: the junk side differs, and in the test
  app one divides by zero. v2 proves, per field, that:
  - the counter's parity never changes;
  - branches only test parity;
  - nothing reads the counter before `<clinit>` initializes it.
  
  Anything it cannot prove stays untouched and is listed in a report.
- **Simple to build and run.** Redex is built from source at a pinned commit
  (`scripts/build_redex.sh` or `docker build`). The driver swaps the dex files
  in the APK, then zipaligns and signs it, without apktool.

## Results

On the obfuscated 2buntu app (`tests/fixtures/2buntu`), measured with
`tests/dexmetrics.py`:

|                 | obfuscated | v1 (2020) | v2 default | v2 aggressive |
|-----------------|-----------:|----------:|-----------:|--------------:|
| opaque branches |        585 |        56 |      **0** |         **0** |
| counter updates |        585 |       577 |      **0** |         **0** |
| switches        |        434 |        11 |          9 |             9 |
| instructions    |     19,940 |    13,406 |      7,345 |         7,010 |
| methods         |        437 |       437 |        437 |           380 |

All 585 predicates were proven safe to fold. One candidate field was left
alone; it is a real program field.

## Getting it

- **Linux x86_64 tarball** (`deoptfuscator-v2-linux-x86_64.tar.gz`, attached
  to this release): built on Ubuntu 24.04. Install the libraries listed in
  `INSTALL.txt`, then run `python3 deoptfuscator.py app.apk`.
- **Docker:** `docker build -t deoptfuscator .` then
  `docker run --rm -v "$PWD:/work" deoptfuscator app.apk`.
  TODO: once the release workflow has run, also point to
  `ghcr.io/gyoonus/deoptfuscator:v2`. It has not been published yet.
- **From source:** see "Building without Docker" in the README.

## Known limitations

- Only counter-based opaque predicates are handled. Other control-flow
  obfuscation techniques, identifier renaming, string encryption, class
  encryption and packing are not.
- Runtime equivalence has not been checked on a device or emulator yet. The
  test app (from 2018) does not start on current Android in any version,
  including the original. Correctness rests on the per-field proofs and
  Redex's IR type checker, which runs after every pass.
- Code that reaches the counter fields through reflection or JNI is outside
  the proof.
- The tarball's `redex-all` needs Ubuntu 24.04's Boost 1.83 and libjsoncpp25.
  On other systems, use Docker or build from source.

## Upgrading from v1

Nothing carries over: v1's `launch.sh`, the `android/` tree and the LFS
binaries are gone. Use the new `deoptfuscator.py` (`--help` lists the
options). Output APKs are signed with the bundled debug key
`deoptfuscator.keystore`, as before.
