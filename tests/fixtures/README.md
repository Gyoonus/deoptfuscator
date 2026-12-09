# Test fixtures

All fixtures are used for static analysis only: they are rewritten by
Deoptfuscator and disassembled with `dexdump`, never executed.

## `2buntu/`: counter-based control-flow obfuscation

| File | What it is |
|---|---|
| `obfuscated.apk` | The 2buntu Android app (`com.nsr.story`, version 1.1.7), protected with counter-based control-flow obfuscation |
| `v1-deobfuscated.apk` | Output of Deoptfuscator v1 (ART-based) for that APK, 2020-04-06 |
| `expected-names.json` | Original names of 178 Universal Image Loader classes, methods and fields in the app (36, 73, 69), keyed by their descriptors in Deoptfuscator v2's output |

- Source: provided by the maintainer from the 2020 Deoptfuscator
  experiments. The app is
  [2buntu/2buntu-android-app](https://github.com/2buntu/2buntu-android-app).
  Its version and its own classes match commit `4b05f1b`. The APK's
  package name differs from the source's.
- License: the app is MIT (`LICENSE`). The bundled Universal Image Loader,
  Commons IO and support library code are Apache-2.0 (`LICENSE.Apache-2.0`),
  and the bundled Ubuntu fonts are under the Ubuntu Font Licence.
  `NOTICE.txt` gives the details and what is still unknown (TODO: who built
  the APK and from which commit, the Commons IO version, the font licence
  text).
- Used by `GoldenTest` in [../test_golden.py](../test_golden.py).
- `expected-names.json` comes from the research branch's symbol recovery
  experiment: `experiments/symbol_recovery/libnames.py` matched the app's
  copy of Universal Image Loader with the library's source
  (`results/libnames_v2.pairs.json` on
  [research/experiments](https://github.com/Gyoonus/deoptfuscator/tree/research/experiments/experiments/symbol_recovery)).
  It keeps the identifiers `llmnames.py` scores: no merged class, no
  anonymous class, no constructor, no `access$` method, no name with a
  `$`, no name the obfuscator left unchanged, and method names without
  the library build's `$xxxxxxxx` suffix. Used by
  [../eval_suggest.py](../eval_suggest.py), which measures
  `suggest-names`. The matching was not checked by hand. One entry looks
  doubtful: `Lo/ˎ;->ˋ()I`, expected to be `getMaxFileCount`, is a static
  synthetic method that returns the constant 1 (TODO: check the
  matching). It is kept, so that the set is the experiment's.

## `dex039/`: counter-based predicates in a dex 039 file

| File | What it is |
|---|---|
| `src/org/deoptfuscator/fixture/*.smali` | The sources: four small classes written for this fixture |
| `obfuscated.apk` | `classes.dex` (dex 039) assembled from them, and a binary `AndroidManifest.xml` (`minSdkVersion` 28); not signed |

- Source: our own code, under this repository's MIT license. Nothing in it
  comes from an app or an obfuscator: the counters and parity tests are
  written in the technique's shape (`x = (y + k) % 128`, then a test of
  `x % 2`), as in the 2buntu fixture.
- What it holds, besides the predicates: what the dex format allows only
  from dex 037 (an interface method with code, `Shape.describe()`, and an
  `invoke-super` of it), dex 038 (`invoke-custom`, `invoke-polymorphic`)
  and dex 039 (`const-method-handle`, `const-method-type`). The method
  handle names the counter `Handles.c`, which Deoptfuscator must keep:
  a field handle reads its field without a field instruction.
- Made by [scripts/make_dex039_fixture.py](../../scripts/make_dex039_fixture.py)
  with smali 2.5.2 (`--api 28`, which writes dex 039); the script's
  docstring says how to fetch smali from Maven Central. The same sources
  and smali version give the same APK.
- Used by `Dex039FixtureTest` in [../test_golden.py](../test_golden.py) and
  `Dex039Test` in [../test_agent.py](../test_agent.py).

## `obfuscapk/`: Obfuscapk control-flow obfuscation

Made by [scripts/make_fixtures.sh](../../scripts/make_fixtures.sh) from the
apps listed in [scripts/fixtures/apps.tsv](../../scripts/fixtures/apps.tsv).
Each app is built from source at a pinned commit, obfuscated with
[Obfuscapk](https://github.com/ClaudiuGeorgiu/Obfuscapk) (MIT; checked out at
`8ac7cf4`), and processed with v2. Obfuscators used:

- control flow: `ArithmeticBranch`, `Goto`, `Reorder`;
- needed for a valid APK: `Rebuild`, `NewAlignment`, `NewSignature`.

Each fixture directory holds:
- `original.apk` and `obfuscated.apk`;
- `expected.json`: metrics recorded when the fixture was made, the baseline
  for `ObfuscapkFixturesTest`;
- `LICENSE` and `NOTICE.txt`: the upstream license text, and where the APKs
  come from and how they were changed.

| App | Repository | Commit | License (checked in) | Build | Status |
|---|---|---|---|---|---|
| ringdroid | [google/ringdroid](https://github.com/google/ringdroid) | `955039d6` | Apache-2.0 (`README.txt`; header in every source file; no LICENSE file upstream) | manual | **done**, committed |
| connectbot | [connectbot/connectbot](https://github.com/connectbot/connectbot) | `16d54eab` | Apache-2.0 (`LICENSE`) | gradle | **not built** |
| sunflower | [android/sunflower](https://github.com/android/sunflower) | `2a357a31` | Apache-2.0 (`LICENSE`; artwork under `ASSETS_LICENSE`, not reviewed) | gradle | **not built** |
| uamp | [android/uamp](https://github.com/android/uamp) | `9498d991` | Apache-2.0 (`LICENSE`) | gradle | **not built** |
| architecture-samples | [android/architecture-samples](https://github.com/android/architecture-samples) | `ee66e152` | Apache-2.0 (`LICENSE`) | gradle | **not built** |

Full commit hashes are in `apps.tsv`.

### How far this got

- **Done.** All five repositories were cloned at the pinned commits and
  their licenses checked. ringdroid was built, obfuscated, deobfuscated and
  measured; its fixture and the comparison table are committed
  ([obfuscapk/RESULTS.md](obfuscapk/RESULTS.md)).
- **Not done.** The four Gradle-based apps were not built: their builds need
  the Android SDK (`ANDROID_HOME`) and dependencies from Google Maven, which
  were not available where the fixtures were made. `make_fixtures.sh` marks
  them "not built"; rerun it where a Gradle build works.
- **TODO for the Gradle apps:**
  - pick the APK variant per app (connectbot has build flavors);
  - review sunflower's `ASSETS_LICENSE` before committing its APKs.
- **ringdroid build details.** It has no library dependencies, so it is
  built with aapt, javac and dx against the API 23 `android.jar` (Ubuntu
  package `android-sdk-platform-23`). Two references to
  `Build.VERSION_CODES.N` / `N_MR1`, constants missing from that SDK, are
  replaced by their values 24 / 25. javac inlines these constants anyway.

### Notes

- Obfuscapk inserts random constants, so regenerating a fixture changes its
  APKs and `expected.json`. Regenerate and commit them together.
- Obfuscapk's control-flow obfuscators use local constants and gotos, not
  static counter fields. Redex's standard passes (constant propagation,
  dead code elimination, goto cleanup) remove them, and
  `DeoptfuscatorPass` resolves no predicates here ("counter predicates" is 0
  in the results). These fixtures guard v2's cleanup pipeline. The
  counter-based technique is covered by `2buntu/` (and, in dex 039, by
  `dex039/`).
- With Python ≥ 3.12, Obfuscapk's pinned Yapsy 1.12.2 needs `imp` and
  `distutils`. `make_fixtures.sh` adds minimal shims for exactly what it
  uses (`scripts/fixtures/compat/`), plus a placeholder for
  `BundleDecompiler`. Obfuscapk only checks that it exists; it is needed for
  `.aab` inputs only.
