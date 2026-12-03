# Symbol recovery after deobfuscation: keys, fake keys and library names

Deoptfuscator v2 removes counter-based opaque predicates, but names stay
obfuscated (`o.ˎ.ˋ(...)`). Recovering names, whether with a statistical
model as in DeGuard (Bichsel et al., CCS 2016) or with an LLM, means
reading evidence that renaming cannot touch. This directory measures that
evidence ("keys") in the 2buntu fixture, and recovers the names of the
library code in it by matching it against the library's published build.

| Step | Script | Question |
|---|---|---|
| 1 | [keys.py](keys.py) | Which keys does the control-flow obfuscation fake, and does v2 remove them? |
| 2 | [keys.py](keys.py) | Which real keys are left in v2, and for how many methods? |
| 3 | [libnames.py](libnames.py) | How much of the embedded library gets its original names back? |
| 4 | - | Names for the remaining code from a model (TODO: not done) |

[apkinfo.py](apkinfo.py) is the shared static model: classes, methods,
fields and per-method references parsed with androguard, resolved against
the app's class hierarchy and against `android.jar` (API 23, read with a
minimal class-file parser). Nothing is executed.

## Inputs

All variants are the same app (`tests/fixtures/2buntu`); method names are
the same in all of them, so methods are compared by signature.

| Variant | How it was made |
|---|---|
| obfuscated | `tests/fixtures/2buntu/obfuscated.apk` |
| v1 | `tests/fixtures/2buntu/v1-deobfuscated.apk` (2020 output) |
| redex-only | `deoptfuscator.py -c experiments/symbol_recovery/redex-only.json`: the v2 pipeline without DeoptfuscatorPass |
| v2 | `deoptfuscator.py --no-sign --keep-workdir` with `config/default.json` |

The v2 run's report (`out/meta/deoptfuscator-report.json`) lists the 146
counter fields DeoptfuscatorPass proved removable.

## Step 1: fake keys

A key is an edge from a method to something renaming leaves alone (a
platform API, a string, a resource) or to another method or field (which a
model uses to propagate names). Results: [results/keys.json](results/keys.json).

| | obfuscated | v1 | redex-only | v2 |
|---|---|---|---|---|
| methods with code | 437 | 437 | 437 | 437 |
| methods touching counter fields | 327 | 327 | 327 | **0** |
| method-to-counter-field edges | 654 | 654 | 654 | **0** |
| method pairs sharing a counter field | 3,182 | 3,182 | 3,182 | **0** |
| method pairs sharing another field | 1,841 | 1,829 | 1,829 | 1,829 |
| platform call edges | 1,031 | 1,031 | 1,098 | 961 |
| platform type edges | 247 | 245 | 381 | 247 |
| string edges | 268 | 267 | 417 | 267 |
| methods with a platform key | 311 | 311 | 325 | 289 |

What the obfuscation adds, and v2 removes:

- **Counter fields.** 327 of 437 methods read and write the 146 counters, so
  3,182 method pairs appear related through a shared field. Genuine shared
  fields relate only 1,829 pairs. A model that propagates names along
  field accesses (DeGuard does) sees mostly fake relations.
- **Junk-branch platform calls.** The never-taken branches call
  `Object.hashCode()` on a null constant
  (`const/4 v1, 0; invoke-super {v1}, Ljava/lang/Object;->hashCode()I`).
  v2 removes all 70 of these edges. For 22 methods they were the only
  platform key, e.g. `o.AUx.available()`: obfuscated, it is junk plus
  counter updates; in v2, `iget; return`.
- **Strings and types** are not faked: v2 differs from the input by one
  string, which redex-only and v1 also drop (Redex's and v1's own cleanup,
  not DeoptfuscatorPass).

**v1 removes none of the fake keys.** It keeps all 654 counter edges and
all 70 `hashCode` edges; its changes are elsewhere (33 app call edges
removed, 31 added).

**Redex without the pass adds fake keys.** Its constant propagation rewrites
the null receivers in junk branches into synthesized
`throw new NullPointerException(...)`, adding 137 platform call edges, 134
type edges and 150 string edges (`"hashCode"`, `"array-length"`). The
predicates have to be proven and folded first; a generic optimizer makes
the junk look more meaningful.

## Step 2: real keys in v2

Per-class and per-method profiles: [results/key_profiles_v2.json](results/key_profiles_v2.json).

- **Overrides keep their names.** 103 of 295 non-constructor methods
  override or implement a platform method (`run`, `read`, `onCreateView`,
  ...). Most are in `Fragment` (10), `Writer` (10), `InputStream` (9),
  `ContentProvider` (7), `AbstractCollection` (7) and `BlockingQueue` (7)
  subclasses.
- **Other kept names:** enum `values`/`valueOf`, `readObject`/`writeObject`
  (serialization), and `values$<hash>()[I`. That last one is what remains of
  an enum whose constants the app's build turned into `int`s: `o.Con` still
  extends `Enum`, but its constants are `int` fields, and `values$5154797e()`
  returns a copy of an `int[]`.
- **Classes:** 44 of 96 classes have a platform supertype. 7 are manifest
  components. Their names are renamed except 2 (`ArticleListActivity`,
  `BootReceiver`), but the kind (activity, service, receiver, provider) is
  a key.
- **Resources:** entry names are stripped from the resource table
  (`@com.nsr.story:layout/`), but types remain: `id`, `layout`, `menu`,
  `drawable`, `string`, `xml`. Only constants that name a resource-table
  entry count (`Integer.MAX_VALUE` is in the 0x7f range but is not one).

Coverage over the 464 methods (with or without code):

| Methods with | obfuscated | v2 |
|---|---|---|
| a platform API reference | 311 | 289 |
| an override name | 103 | 103 |
| a string | 91 | 91 |
| a resource type | 13 | 14 |
| a class with a platform supertype | 257 | 257 |
| no key at all | 88 | 96 |

The obfuscated column looks richer only because of the fake `hashCode`
edges. For 8 methods a fake call was the only key, so they have none in
v2.

## Step 3: library names ([libnames.py](libnames.py))

The app embeds Universal Image Loader (UIL) 1.9.3. Where an app method is
the same code as a UIL method, it can take that method's original name
directly, with no model guessing. Reference: UIL 1.9.3 and, as a control,
gson 2.8.9 (not in the app). Both are built as in
[../oss_matching](../oss_matching/README.md)'s best setting: ProGuard
(`proguard-library.pro`), then dx, then the v2 Redex pipeline. They are
matched together, so gson competes with UIL for every app method.

1. **Seeds.** For every reference method with 5..200 blocks, the app methods
   whose CFG matches with similarity ≥ 0.8. This is MCS matching with a
   one-sided θ = 0.6 (`cfgmatch.py`). Seeds are dropped when either side is
   compiler-generated (synthetic methods, and synthetic classes such as enum
   switch maps, which look alike in every program), or when the descriptors
   cannot have the same shape.
2. **Classes.** Each seed votes for its (reference class, app class) pair.
   Pairs are assigned one-to-one, strongest vote first, and interfaces only
   map to interfaces. A seed becomes a method pair only when each side is
   the other's unique best match. Identical CFGs (`putFirst`/`putLast`) are
   left for step 3.
3. **Propagation**, until nothing changes:
   - classes, from the types a mapped method pair's descriptors align, and
     from the superclass and interfaces of mapped classes;
   - methods, inside each mapped class pair: the only candidate with a
     descriptor consistent with the class mapping. With several
     candidates, the one whose calls and field accesses match the mapped
     calls and fields ("context"), then the best CFG similarity normalized
     by the larger CFG (≥ 0.6);
   - fields, inside each mapped class pair: the only field of a consistent
     type.

Ground truth comes from what renaming keeps:

- **String anchors:** a reference method and an app method sharing a
  literal that occurs in exactly one method on each side. A mapped pair is
  checkable when either side is anchored.
- **Kept names:** a pair in which either side overrides a platform method
  must have equal names.
- **Platform supertypes:** renaming cannot change them, so a mapped class
  pair must have the same ones.
- **gson:** any gson name given is a false positive.

None of these checks is used by the matcher.

Results: [results/libnames.json](results/libnames.json), and ProGuard-style
mappings `results/libnames_<variant>.mapping.txt` (original → obfuscated,
with the evidence for each line).

| | obfuscated | v1 | v2 |
|---|---|---|---|
| UIL methods with a CFG seed (≥ 0.8) | 8 | 18 | 60 |
| **UIL classes named** | 7 | 17 | **39** |
| **UIL methods named** | 22 | 67 | **147** |
| **UIL fields named** | 12 | 34 | **76** |
| gson classes / methods named | 0 / 0 | 0 / 0 | 0 / 0 |
| class anchors: correct / checkable | 3 / 3 | 5 / 5 | 10 / 10 |
| method anchors: correct / checkable | 7 / 7 | 14 / 14 | 25 / 26 ¹ |
| kept names: correct / checkable | 2 / 2 | 11 / 11 | 23 / 23 |
| platform supertypes: equal / checkable | 1 / 1 | 6 / 6 | 10 / 10 |
| anchored UIL methods named | 7 / 45 | 14 / 44 | 25 / 44 |

¹ The one conflict is an inlining artifact, not a wrong name. v2 maps
`ImageLoaderEngine.<init>(ImageLoaderConfiguration)` to `o.ʽ.<init>(o.ʼ)`.
The string anchor points that app constructor at
`DefaultConfigurationFactory.createTaskDistributor()`. The reference
constructor calls `createTaskDistributor()`, which holds the string
`"uil-pool-d-"` and calls `createThreadFactory`. The app constructor holds
`"uil-pool-d-"` itself and constructs the thread factory class (`o.aUx$If`)
directly: both calls were inlined.

In v2, the 147 methods break down by evidence as follows: CFG seed 35,
unique descriptor 90, descriptor + context 13, descriptor + CFG 9.
The 39 classes break down as: seed votes 21, descriptor types 12,
interfaces 6. The deobfuscated CFGs give 7.5× the seeds, and propagation
turns them into 6.7× the names.

### What the app's build changed

These were found while checking mismatches. The matcher handles the first
three, marked as non-exact matches in `methods_with_loose_types`:

- **parameter types narrowed** to a platform subtype:
  `StrictLineReader(InputStream, ...)` became `o.IF(FileInputStream, ...)`;
- **enums replaced by `int`:** `ViewScaleType` parameters of
  `ImageSizeUtils.computeImageScale` and `ImageDecodingInfo.<init>`;
- **instance methods made static:** `BaseImageDecoder.defineExifOrientation`;
- **static methods moved to another class, with their helper types
  re-nested:** `IoUtils.copyStream` is in `DisplayBitmapTask`'s class, and
  `IoUtils$CopyListener` became its inner type. A first version mapped outer
  classes from inner ones and named `DisplayBitmapTask`'s class `IoUtils`, so
  nesting is not used. Moved static methods are only mapped when their seed
  is unique both ways (none in this app);
- **unused parameters removed:**
  `getStreamFromNetwork(String, Object)` became `(String)`. Not handled;
- **inlining:** `put` absorbed `putLast`, and `ImageLoaderEngine.<init>`
  absorbed the two factory calls. Not handled.

Which tool in the app's build made these changes is not known (TODO).

### Errors in earlier versions of the matcher

These are kept here because the checks above found them:

| Error | Caught by | Fix |
|---|---|---|
| gson's `TypeAdapters$34` (an enum switch map) mapped to the app's switch map, then its outer class | gson control | ignore compiler-generated code as seeds |
| `ImageLoaderConfiguration` mapped to an app `ViewBinder` from one seed whose descriptor could not match | (found by inspection) | descriptor shape filter before voting |
| `putFirst` took `put` (identical CFGs) | kept names | seeds must be mutually unique |
| `IoUtils` named from its re-nested inner type | class anchors | no nesting evidence |
| one-block `add` matched a 12-block method with similarity 1.0 | kept names | tie-break normalized by the larger CFG |

## Limitations

- One app and one library. The number of UIL classes present in the app is
  not known (TODO): the app has 96 classes in total, and UIL 1.9.3 has 104
  before the app's shrinker removed and merged some. Recall is therefore
  reported against string anchors only.
- The checks cover a minority of the names: 26 of 147 methods by anchors and
  23 by kept names, 10 of 39 classes by anchors and 10 by supertypes.
  Methods named only by a unique descriptor inside a class pair have no
  independent check beyond these.
- The reference is built with ProGuard, which renames methods whose
  parameters it removes (`open$4a3fe704`, `access$502$5cf72870`; not in the
  Maven jar). The mappings show these reference names as they are.
- CFG matching has a 0.5 s limit per method pair, so on a much slower
  machine the seeds, and everything after them, can differ.

## Reproduce

From this directory. Needs the Python packages networkx and androguard,
`proguard`, `dalvik-exchange`, the Android SDK's API 23 `android.jar` and
`$REDEX`:

```sh
python3 ../../deoptfuscator.py ../../tests/fixtures/2buntu/obfuscated.apk \
    -o v2.apk --no-sign --keep-workdir     # prints the work directory
python3 ../../deoptfuscator.py ../../tests/fixtures/2buntu/obfuscated.apk \
    -o redex-only.apk --no-sign -c redex-only.json

python3 keys.py \
    --variant obfuscated=../../tests/fixtures/2buntu/obfuscated.apk \
    --variant v1=../../tests/fixtures/2buntu/v1-deobfuscated.apk \
    --variant redex-only=redex-only.apk --variant v2=v2.apk \
    --report WORKDIR/out/meta/deoptfuscator-report.json \
    --out results/keys.json --profiles results/key_profiles_v2.json

python3 libnames.py --cache JAR_CACHE \
    --target obfuscated=../../tests/fixtures/2buntu/obfuscated.apk \
    --target v1=../../tests/fixtures/2buntu/v1-deobfuscated.apk \
    --target v2=v2.apk --out results/libnames.json --mapping-dir results
```

`libnames.py` downloads the two Maven jars into `JAR_CACHE` when they are
not there. It takes about 40 s on 4 cores.
