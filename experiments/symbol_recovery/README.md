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
| 4 | [llmnames.py](llmnames.py) | Can a model name the code, and do v2 and step 3 help it? |
| 5 | [agentnames.py](agentnames.py) | How many names does an agent recover on its own with Deoptfuscator's MCP server, with and without deobfuscation, and with other models? |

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

Results: [results/libnames.json](results/libnames.json), ProGuard-style
mappings `results/libnames_<variant>.mapping.txt` (original → obfuscated,
with the evidence for each line), and the same mappings as JSON,
`results/libnames_<variant>.pairs.json` (the input of step 4).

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
  absorbed the two factory calls. Not handled;
- **classes merged:** `o.ˊ` holds `StorageUtils`' two static methods, and
  also implements `FileNameGenerator` (`o.ˏ`, the type of
  `BaseDiscCache.fileNameGenerator`) with
  `String.valueOf(uri.hashCode())`, which is the code of UIL's
  `HashCodeFileNameGenerator.generate`. It also has a static field that
  `<clinit>` sets to one of two nested implementations, chosen by
  `SDK_INT`; which class that came from is not known (TODO). Step 3 names
  `o.ˊ` `StorageUtils` and maps its two `StorageUtils` methods. The
  `.pairs.json` files mark it `"merged"`, because it implements more of the
  app's interfaces than its reference class does. It is the only mapped
  class that does. Found while checking step 4's prompts.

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

## Step 4: names from a model ([llmnames.py](llmnames.py))

**Run on 2026-12-05**: one model, effort `medium`, one request per class
family and condition. Results:
[results/llmnames.json](results/llmnames.json), which records the model ID,
the scores, every scored answer (`items`) and the names proposed for the
families that cannot be scored.

The library code that step 3 named is the test set: its original names are
known, so a model's proposals can be scored. Each request shows one class
family (an app class and the classes nested in it) as smali-like bytecode.
Its classes, methods and fields carry ids (`c1`, `m1`, `f1`, ...), and the
model gives the original name for each id. Answers are JSON (structured
outputs). The same identifiers are asked about in three conditions:

| Condition | Code shown |
|---|---|
| obfuscated | the obfuscated app |
| v2 | the app after Deoptfuscator v2 |
| v2+context | v2, with step 3's names substituted for the other mapped families; the family under test keeps its obfuscated names |

Obfuscated against v2 measures what removing the opaque predicates does for
the model. v2 against v2+context measures what step 3's names add.

Scoring, per identifier: exact match (ignoring case) and sub-token F1
(camelCase split), as in DeGuard and code2vec. ProGuard's suffixes on
reference names (`open$4a3fe704`) are stripped. Not scored:

- constructors;
- names renaming kept (overrides);
- synthetic names (`access$...`, `this$0`);
- anonymous classes;
- merged classes (`o.ˊ`, above). Their names are also not substituted in
  v2+context, but their mapped methods are scored.

With `--name-rest`, the 33 families that contain no mapped class (the app's
own code and the other libraries in it) are named too, with the full
context. Those proposals are stored but cannot be scored.

The requests (`--dry-run` writes the same prompts without calling the
API). Tokens are per condition, summed from the cached responses;
`results/llmnames.json` has the totals.

| | obfuscated | v2 | v2+context | rest |
|---|---|---|---|---|
| requests (one per family) | 29 | 29 | 29 | 33 |
| scored classes / methods / fields | 36 / 73 / 69 | 36 / 73 / 69 | 36 / 73 / 69 | - |
| prompt characters | 565,007 | 290,952 | 321,112 | 164,073 |
| input tokens | 318,170 | 169,129 | 180,399 | 88,157 |
| output tokens (thinking included) | 22,676 | 17,374 | 16,881 | 6,455 |

For the same families, v2's prompts are about half the size of the
obfuscated ones (47% fewer input tokens): the counter updates, opaque
branches and dead code that v2 and Redex remove.

The prompts were checked for two defects found while writing them: every
branch target is the offset of an instruction in the same method (5,816
branches), and line breaks in string constants are escaped, so each
instruction is on one line.

### Results

Exact matches ignore case. F1 is the mean over all `n` identifiers.

| Condition | Kind | n | answered | exact | exact % | sub-token F1 |
|---|---|---|---|---|---|---|
| obfuscated | class | 36 | 36 | 28 | 77.8 | 0.896 |
| | method | 73 | 73 | 66 | 90.4 | 0.957 |
| | field | 69 | 69 | 62 | 89.9 | 0.930 |
| v2 | class | 36 | 36 | 29 | 80.6 | 0.883 |
| | method | 73 | 73 | 63 | 86.3 | 0.939 |
| | field | 69 | 69 | 67 | 97.1 | 0.988 |
| v2+context | class | 36 | 36 | 32 | 88.9 | 0.967 |
| | method | 73 | 73 | 70 | 95.9 | 0.977 |
| | field | 69 | 69 | 68 | 98.6 | 0.993 |

Over all 178 identifiers: obfuscated 156 exact (87.6%), v2 159 (89.3%),
v2+context 170 (95.5%). 150 are exact in all three conditions. These include
names that are hard to derive from the code alone, such as
`ImageLoaderEngine.initExecutorsIfNeed` (UIL's own wording),
`DiskLruCache.trimToFileCount` and
`LoadAndDisplayImageTask.tryCacheImageOnDisk`. This suggests that even on
the obfuscated code the model recalls the library's names, not only
infers them; the run cannot separate the two (see the caveat below).

**Obfuscated against v2: no clear difference.** v2 gets 9 identifiers right
that the obfuscated condition got wrong, and 6 wrong that it got right. By
family, 5 do better in v2, 2 worse and 22 the same. Two requests account for
most of the change:

- `ImageLoaderConfiguration` and its `Builder` (`o.ʼ`). On the obfuscated
  code the model put names on the wrong types: the fields of type
  `DiskCache` became `memoryCache`, and those of type `DisplayImageOptions`
  became `decoder`. It gave `diskCache` and `defaultDisplayImageOptions` to
  fields of the memory-cache and decoder types, which step 3 did not map. On
  v2, all 9 scored names in the family are right.
- `ImageSizeUtils` (`o.ˈ`). On the obfuscated code all 5 scored names are
  right (the class, `computeImageSampleSize`, `computeMinImageSampleSize`,
  `computeImageScale`, `maxBitmapSize`). On v2 the model named all of them
  differently: `DownsampleStrategy`, `calculateSampleSize`,
  `calculateMinSampleSize`, `calculateScale`, `MAX_TEXTURE_SIZE`.

Each request was sent once, and one answer decides all the names of its
family (up to 36 here). With one sample per request, the run cannot tell an
effect of v2 apart from the variation between samples. It also does not
show why the model swapped those field names on the obfuscated code or
chose other names for `o.ˈ` on v2 (TODO: repeat the requests to measure the
variation). With 87.6% already exact on the obfuscated code, this library
leaves little room for v2 to show an effect. What v2 measurably changes is
the cost: the same identifiers take 47% fewer input tokens.

**v2 against v2+context: step 3's names help recall.** v2+context gets 11
identifiers right that v2 got wrong, and none wrong that v2 got right. 4
families do better, none worse. In each of them the substituted names point
to a UIL type:

- `LruMemoryCache` (`o.ॱॱ`) now implements
  `com/nostra13/universalimageloader/cache/memory/MemoryCache`: `get`, `put`
  and `remove`, where v2 gave `getBitmap`, `putBitmap` and `removeBitmap`.
- `ImageDecoder` (`o.ॱˎ`, an interface whose only method now takes an
  `ImageDecodingInfo`): `ImageDecoder` and `decode`, where v2 gave
  `BitmapTransformation` and `transform`.
- `ImageSizeUtils` (`o.ˈ`), whose parameters are now `ImageSize`: all 5
  names right again.
- UIL's logger `L` (`o.ʿ`), where v2 gave `Logger`.

This is recall of the library's names once the context says which library
it is: v2+context shows the package `com.nostra13.universalimageloader`.
On code the model has not seen, recovered names can only help through what
they mean. How much that is has not been measured (TODO, with a test set
like the one described below).

**Wrong in v2+context** (8 of 178; the first 7 are wrong in all three
conditions):

- `BaseDiscCache` and `LruDiscCache`: the model wrote `Disk`, while UIL
  spells it `Disc` (sub-token F1 0.67 each).
- `ImageSize` became `Size`.
- `BlockingDeque` became `LinkedBlockingDeque`. In the app, `o.ॱˊ` is an
  interface with no members left. The prompts do not show access flags,
  though, so its header (`class c1 Lo/ॱˊ; extends Ljava/lang/Object;
  implements Ljava/util/Queue;, Ljava/util/concurrent/BlockingQueue;`) reads
  like a class's. TODO: mark interfaces and abstract classes in the next
  run.
- `ImageLoader.emptyListener` became `defaultListener`.
- `DiskLruCache$1.call()` became `doCall`. The class also has the bridge
  `call()Ljava/lang/Object;`, which kept its name as an override, so the
  model gave the real method a different name.
- `DiskLruCache.getMaxFileCount()` became `access$getValueCount`
  (obfuscated), `getValueCount` (v2) and `access$1800` (v2+context). The
  app method is static, returns the constant 1, and is called only from
  `Editor` and `Entry`. Step 3 named it by its descriptor alone (it is the
  app class's only `()I` method), with no independent check. Whether step 3's
  name is right is not known (TODO). If it is wrong, this counts a step-3
  error against the model.
- `FuzzyKeyMemoryCache.put` became `putBitmap` (v2) and `putInternal`
  (v2+context). It was right on the obfuscated code.

### Cost and problems

The 120 requests used 755,855 input and 63,386 output tokens (thinking
included). At $4 / $20 per million input / output tokens that is $4.29
($3.02 input, $1.27 output). The dry-run estimate was about 450K input
tokens and $9, from two guesses. The text came to 1.8 characters per
token, not the guessed 3. The answers came to about 530 output tokens per
request, not 3,000.

`problems` is empty: there were no refusals, no incomplete answers and no
HTTP or connection errors, so nothing was retried. All 120 responses
report the requested model, so no fallback model served a request. Every
scored identifier got an answer. In the 33 unscored families the model
left out 15 of 249 identifiers, all constructors, static initializers or
overrides whose names renaming kept.

What a run does:

- Requests go to the Claude API with the key in `ANTHROPIC_API_KEY`, or in
  the variable that `--api-key-env` names. They send the fixture's code
  (the app and UIL, as bytecode) to that API. The model only reads it;
  nothing is executed.
- Server-side refusal fallbacks are on. Refusals and incomplete answers are
  counted in `problems`; HTTP and connection errors are not cached, so a
  rerun retries them.
- Answers are cached in `--cache-dir` (keyed by model, effort, system prompt
  and prompt), so an interrupted run resumes without paying twice.

UIL is a widely used open-source library, so the model has probably seen
its source. Scores on it are then an upper bound for code the model has
not seen. v2+context also shows the package
(`com.nostra13.universalimageloader`), which makes recall easier still. A
test set the model cannot know, such as an app written after its training
data and obfuscated by the maintainer, is not available yet (TODO).

### The app's own code ([appnames.py](appnames.py))

The 2buntu app's source is public:
[2buntu/2buntu-android-app](https://github.com/2buntu/2buntu-android-app),
MIT license. Its last commit (`4b05f1b`, 2015-12-05) is version 1.1.7
(versionCode 14), the fixture's version, with the fixture's API URL
(`https://2buntu.com/api/1.2/articles/?min=`). The fixture is that app
under another package name: `com.nsr.story` instead of the source's
`com.twobuntu.twobuntu`. The names the model proposed for the families
without a UIL class (`proposals_unmapped`, asked with step 3's names
substituted, as in v2+context) can therefore be scored on the app's own
classes without new requests.

`appnames.py` compiles the source with javac against `android.jar`, with
stubs for the calls it makes into UIL, commons-io and the support library.
It maps the compiled classes and members to v2's and scores the proposals.
The mapping is conservative:

- classes: kept names, interfaces of mapped classes, and a unique match of
  platform supertypes and overridden methods. Two activities match equally
  on those and are told apart by the classes they refer to;
- methods and fields: inside each class pair, the only one with a
  consistent descriptor or type.

Two checks that the mapping does not use agree with it. All 7 manifest
components have the same kind on both sides. Of the literals that occur in
one class on each side, 34 fall in mapped pairs and none in other pairs; the
other 5 belong to `Article` (below).

16 of the source's 17 classes are mapped. `Article` has no counterpart: its
only method, which turns the API's JSON into `ContentValues`, is in `o.ˎ$1`,
UIL's `DiskLruCache$1` (another merged class). Also not mapped:
`ArticleProvider`'s `CONTENT_URI` and `CONTENT_LOOKUP_URI`, two `Uri` fields
with the same value, and the source's compile-time constants, which javac
inlines and the app no longer has.

Results: [results/appnames.json](results/appnames.json) (the mapping with
the evidence for each pair, the checks, and every scored answer).

| Kind | n | answered | exact | exact % | sub-token F1 |
|---|---|---|---|---|---|
| class | 12 | 12 | 9 | 75.0 | 0.847 |
| method | 3 | 3 | 2 | 66.7 | 0.889 |
| field | 15 | 15 | 5 | 33.3 | 0.600 |

Over the 30 identifiers, 16 are exact (53%). On UIL in the same setting
(v2+context) it is 95.5%.

- **Classes**, 9 of 12. The kept name `ArticleListActivity` shows the
  app's naming pattern, and `ArticleListFragment`, `ArticleDetailFragment`
  and `SettingsActivity` follow it. Wrong: `ArticleHelper` (proposed
  `DatabaseHelper`), `TwobuntuApplication` (`App`), and
  `ArticleCommentsActivity` (`ArticleDetailActivity`, the name also given
  to the real `ArticleDetailActivity`). Each family is a separate request,
  so nothing keeps two families from getting the same name.
- **Fields**, 5 of 15. Most misses are plausible names that are not the
  author's: `mDbHelper` for `mHelper` (sub-token F1 0.8), `PROJECTION` for
  `mColumns` (twice), `articleId` and `articleUrl` for `mID` and `mURL`,
  `mActivatedPosition` for `mCurrentArticle`, `TO` for `mViews`.
- **Methods**, 2 of 3: `processArticles`, and the interface method
  `onArticleSelected`. Its implementation in `ArticleListActivity` got
  `onItemSelected`: the two are in different families, so the model saw
  them in different requests.

So on the app's own code the model recovers what each class is more
often than the author's names for its fields. The numbers are small (30
identifiers, one condition, one sample per request). The source has been
public since 2013, so it may be in the model's training data too; whether
the model recalls any of it is not known. This is not the unseen test set
above.

## Step 5: an agent with the MCP server ([agentnames.py](agentnames.py))

**Run on 2026-12-05**: the same model and effort (`medium`) as step 4, one
session. Results: [results/agentnames.json](results/agentnames.json)
(settings, usage, tool calls, scores, every scored answer with the agent's
note, and its final message), the names it recorded with their notes
([results/agentnames.names.json](results/agentnames.names.json)), and one
entry per turn with its tool calls and token counts
([results/agentnames.trace.json](results/agentnames.trace.json)).

Step 4 sent one request per class family, with the code already
deobfuscated and rendered by this experiment, and asked for one name per
listed id. Here the model got only the obfuscated APK and the eight tools
of Deoptfuscator's MCP server (`deoptfuscator mcp`, at commit `7564b2f` of
the main repository): `overview`, `deobfuscate`, `list_classes`, `show`,
`search`, `xrefs`, `rename` and `export_names`. It decided itself what to
read and what to name. The names it recorded with `rename` were scored on
step 4's test sets: the 178 UIL identifiers (the items of step 4's `v2`
condition) and the 30 identifiers of the app's own code that appnames.py
maps to the public source. The scoring is step 4's. An identifier the
agent did not name counts as not answered.

The harness is a plain tool-use loop over the Claude API. It is not
Claude Code, which would need the API key in `ANTHROPIC_API_KEY`. The
system prompt is one paragraph saying that the tools are the only ones and
that the analysis is static, followed by the MCP server's own
instructions, as an MCP client gives them. The task, in full (`WORK` is
the absolute path of the work directory, which holds a copy of the
fixture):

> WORK/app.apk is an obfuscated Android app. Use the deoptfuscator tools to
> find out what it does and to recover the original names of its
> obfuscated classes, methods and fields. Record every name you can work
> out with rename, with a short note on the evidence. Cover the whole app,
> including any libraries bundled in it. When you are done, reply with a
> short summary of the app and of what you named.

The settings:

- server-side refusal fallbacks on;
- prompt caching on the system prompt and on the end of the conversation;
- server-side clearing of old tool results once a request passes 150K
  input tokens, keeping the last 20 tool uses and the results of `rename`;
- a system message asking the agent to wrap up at $20, and a hard stop at
  $25;
- tool calls may only name files in the run's work directory.

### What the agent did

It ended on its own after 68 turns (18 minutes). No budget message was
needed, there were no refusals or API errors, and every turn was served by
the requested model.

- It called `overview`, then `deobfuscate`, and from then on read only
  `app_deobfuscated.apk`.
- It read with `show`: 123 calls, of which 82 showed a whole class, 24 a
  class outline and 17 a single method. It recorded names in batches of up
  to 41 `rename` calls per turn.
- It used `xrefs` once and `search` never.
- It named every class in package `o` (82, plus the 12 anonymous classes
  there) and all 182 obfuscated methods that do not override platform
  methods.
- It named 301 of the 314 obfuscated fields. The 13 it left are synthetic
  outer-instance fields: the server had refused `this$0` (below).
- It ended with `export_names` and a summary. The summary identifies the
  app as a 2buntu.com news reader and names the bundled libraries:
  Universal Image Loader, parts of Apache Commons IO, and Android support
  code.

537 of the 545 `rename` calls were recorded. The server refused the other
8. Five were javac's synthetic names: `this$0`, `val$failType`, `$VALUES`,
`$SwitchMap$android$widget$ImageView$ScaleType` and
`access$getTypeface`. The server's identifier check rejected `$`,
although Java identifiers may contain it. The other three gave an inner
class as `Outer$Inner` and got the same "not a valid Java class name"
message, which hid the hint to give only the inner name. The agent then
gave the inner names alone (`CancelRunnable`, `FailRunnable`). Both
problems are fixed in the main repository (commit `9437905`), after this
run. Step 4 does not score synthetic names, so the refusals do not change
the scores below.

### Results

| Test set | Kind | n | answered | exact | exact % | sub-token F1 |
|---|---|---|---|---|---|---|
| library | class | 36 | 36 | 36 | 100.0 | 1.000 |
| | method | 73 | 73 | 67 | 91.8 | 0.967 |
| | field | 69 | 69 | 69 | 100.0 | 1.000 |
| app | class | 12 | 12 | 11 | 91.7 | 0.958 |
| | method | 3 | 3 | 3 | 100.0 | 1.000 |
| | field | 15 | 15 | 7 | 46.7 | 0.636 |

Exact matches over each test set:

| | library (178) | app (30) |
|---|---|---|
| step 4, obfuscated | 156 (87.6%) | - |
| step 4, v2 | 159 (89.3%) | - |
| step 4, v2+context (step 3's names given) | 170 (95.5%) | 16 (53%) |
| step 5, agent | **172 (96.6%)** | **21 (70%)** |

On the library, the agent got right all 159 identifiers that step 4's v2
condition got right, plus 13 more. Against v2+context, it got 5 right that
v2+context got wrong and 3 wrong that v2+context got right.

The 13 identifiers that only the agent got right:

- `BaseDiscCache` and `LruDiscCache` (step 4: `Disk`). The agent's note for
  `BaseDiscCache` quotes the class's own error message, `cacheDir argument
  must be not null`.
- `ImageSizeUtils` and its 4 scored members, which step 4 named
  `DownsampleStrategy`, `calculateSampleSize`, and so on on v2.
- `ImageDecoder` and `decode` (v2: `BitmapTransformation`, `transform`).
- `ImageSize` (v2: `Size`).
- `ImageLoader.emptyListener` (v2: `defaultListener`).
- UIL's logger `L` (v2: `Logger`).
- `BlockingDeque` (v2: `LinkedBlockingDeque`). `show` marks interfaces
  (`public interface abstract`), and step 4's prompts did not (the TODO in
  step 4). The agent's note: "interface extending Queue+BlockingQueue
  implemented by LinkedBlockingDeque".

**How much of this is recall.** Step 4's v2+context condition told the
model the library's package; here nobody did. The agent identified
Universal Image Loader from the code, and its summary says it matched the
classes "against UIL's real source". It had no source, only the tools, so
that is the model's memory of the library. Its notes cite evidence from the
code (strings, types, call targets). Yet the names follow UIL's own
wording, including the spelling `Disc` that step 4 never produced. As in
step 4, the run cannot separate recall from inference, and on this library
the scores are an upper bound.

**Wrong on the library** (6 of 178, all methods):

- **4 cannot get the expected name**: `LruMemoryCache.get`, `put` and
  `remove`, and `FuzzyKeyMemoryCache.put`. In the app, each of these
  classes has two methods with the same descriptor for each operation:
  - a public synthetic one, which implements the `MemoryCache` interface
    method;
  - a private one, which has the body.

  Step 3 gave the expected name to the private one. The agent named the
  interface methods `get`, `put` and `remove`, and with them the
  implementing synthetic methods. The names file then refuses the same name
  for the private method, which has the same descriptor in the same class
  (checked: `m435 ... is already named 'get' with the same descriptor`). So
  the agent named the private methods `getInternal`, `putInternal` and
  `removeInternal`. Step 4 had no such check, and its v2+context condition
  got 3 of these 4 right.
- `DiskLruCache.getMaxFileCount()` became `accessValueCount` (note:
  "synthetic, constant 1"). Step 4 also missed it, and whether step 3's
  name is right is not known (see step 4).
- `DiskLruCache$1.call()` became `callInternal`, next to the bridge
  `call()Ljava/lang/Object;` that kept its name. Step 4 made the same kind
  of error (`doCall`). The server would have accepted `call` here: the
  descriptors differ.

**On the app's own code**, 21 of 30, against step 4's 16:

- `ArticleHelper` (step 4: `DatabaseHelper`) and `ArticleCommentsActivity`
  are now right. Step 4 had given `ArticleDetailActivity` to both that
  class and the real `ArticleDetailActivity`. Here one session saw both,
  and the server refuses a second class with the same name.
- The implementation of `onArticleSelected` in `ArticleListActivity` is now
  right: `rename` names a method together with the method it implements.
  Step 4 asked about the two in different requests.
- Of the fields, `mHelper` in `ArticleProvider` and `mURL` (as `mUrl`) are
  now right.
- Still wrong:
  - `TwobuntuApplication`, named `StoryApplication` after the APK's
    package `com.nsr.story`. The note marks it as a guess.
  - 8 fields. These are mostly the plausible names step 4 also gave:
    `PROJECTION` for `mColumns` (twice), `sUriMatcher`, `mActivatedPosition`,
    `TO`. The others are `EXTRA_NOTIFICATIONS` for `ARG_NOTIFICATIONS`,
    `mArticleId` for `mID`, and `mHelper` for `UpdateService.mDatabase`.

The 30 identifiers are few, and this is one session with one sample (as in
step 4, TODO: repeat to measure the variation). The app's source has been
public since 2013, so recall cannot be ruled out here either.

### Cost

68 requests. All costs below are at $4 / $20 per million input / output
tokens, $5 per million tokens written to the cache and $0.20 per million
read from it:

| | tokens | USD |
|---|---|---|
| uncached input | 528 | 0.00 |
| written to the cache | 1,133,771 | 5.67 |
| read from the cache | 7,920,156 | 1.58 |
| output (thinking included) | 118,675 | 2.37 |
| **total** | | **9.63** |

Step 4 cost $4.29 for 120 requests over its three conditions. Most of
step 5's cost is cache writes. Every tool result is written to the cache
once. Each time the server clears old tool results, the rest of the
conversation is written again; that happened 5 times (turns 29, 38, 41, 54
and 57, 85 results and 170K tokens in all). The largest request was 240K
tokens, above the 150K at which clearing starts. TODO: why the clearing
did not keep requests nearer 150K has not been looked into; the last 20
tool uses, which it keeps, include large `show` results.

What a run does:

- The model reads the fixture's code through the tools and sends it to
  the Claude API.
- The MCP server only parses the APK, and `deobfuscate` runs `redex-all`
  on its dex files. Nothing is installed or executed.
- The harness passes the server a minimal environment, without the API
  key, and refused no call: every call named a file in the work
  directory.
- The conversation is saved after every turn (`--resume` continues an
  interrupted run). The saved state, the APKs and the names file stay in
  the work directory, outside git.

### Control: the same run without `redex-all`

**Run on 2026-12-05**: the same model, effort, harness, task and server,
one session, but with no `redex-all` in the server's environment. The
agent's `deobfuscate` call failed with the server's message (`'redex-all'
not found. ... the other tools work without it`), and the agent read the
obfuscated APK for the rest of the session. Its summary says: "All the
analysis was done on the original, still-obfuscated bytecode; I read the
real logic around the junk branches." Results:
[results/agentnames_noredex.json](results/agentnames_noredex.json), with
its `.names.json` and `.trace.json`. Its coverage is counted against the
first run's `app_deobfuscated.apk`. Names are stored per member, so they
apply to both files, and the 146 counter fields that DeoptfuscatorPass
removes are counted in neither run.

| | with `redex-all` | without |
|---|---|---|
| turns (minutes) | 68 (18) | 69 (14) |
| cost (USD) | 9.63 | 7.15 |
| of which cache writes | 5.67 | 3.35 |
| context clearings | 5 | 3 |
| `show` calls (of which cut at 400 lines) | 123 (2) | 145 (27) |
| characters of `show` output | 440K | 439K |
| classes named, of 82 | 82 | 82 |
| methods named, of 182 | 182 | 153 |
| fields named, of 314 | 301 | 265 |
| library: exact (answered), of 178 | 172 (178) | 170 (175) |
| app: exact (answered), of 30 | 21 (30) | 20 (30) |

- **Coverage.** With the deobfuscated APK the agent named all 182 methods
  and 301 fields. Without it, the agent named 153 methods and 265 fields.
  Both runs read about the same amount of `show` output and ended on
  their own. Without deobfuscation, `show` cut 27 of 145 listings at its
  default of 400 lines, against 2 of 123 with it. The predicates make
  methods longer, so the same amount of reading covers less code. TODO:
  whether the methods left unnamed are the ones in cut listings has not
  been checked.
- **Accuracy.** About the same on what each run answered: 172 of 178 and
  170 of 175 on the library, 21 and 20 of 30 on the app. The model reads
  past the predicates.
- **Cost.** Deobfuscation did not make the run cheaper: the control cost
  $2.48 less, mostly in cache writes, because its context was cleared 3
  times instead of 5. When clearing happens depends on how fast tool
  results pile up, so one pair of runs cannot say whether the difference
  comes from the deobfuscation.

In this pair of runs, Deoptfuscator added coverage: 29 more methods and 36
more fields named for about the same amount of reading. It did not add
accuracy, and it did not lower the cost. TODO: repeat both runs to
measure the variation.

### Other models

**Run on 2026-12-05**: three other models, with the same harness, task,
server (commit `7564b2f`) and `redex-all`, one session per row. Each
results file records the model of every request (`model`, `served_by`,
and per turn in the trace). Here the models are called by letter. Every
run ended on its own (`end_turn`) and was served by the requested
model on every turn. No request was refused, and the harness refused no
tool call.

| Model | USD per million tokens: input / output / cache write / cache read | default effort | results |
|---|---|---|---|
| A (steps 4 and 5) | 4 / 20 / 5 / 0.20 | medium | [agentnames.json](results/agentnames.json) |
| B | 2 / 10 / 2.50 / 0.10 | high | [medium](results/agentnames_b.json), [high](results/agentnames_b-high.json) |
| C | 0.10 / 0.50 / 0.125 / 0.01, all ×5 for a request whose prompt is above 100K tokens | medium | [medium](results/agentnames_c.json), [high](results/agentnames_c-high.json) |
| D | 8 / 40 / 10 / 0.20 | high | [medium](results/agentnames_d.json) |

The default efforts are those in the API documentation. C has no
server-side refusal fallback, so its runs were sent without one
(`--no-fallbacks`).

| Model | effort | turns | minutes | USD | library: exact (answered), of 178 | app: exact (answered), of 30 | named: classes / methods / fields |
|---|---|---|---|---|---|---|---|
| A | medium | 68 | 18 | 9.63 | 172 (178) | 21 (30) | 82 / 182 / 301 |
| B | medium | 15 | 3 | 0.51 | 32 (36) | 6 (13) | 68 / 4 / 1 |
| B | high | 79 | 19 | 5.18 | 160 (173) | 9 (30) | 82 / 143 / 305 |
| C | medium | 23 | 5 | 0.19 | 32 (39) | 13 (29) | 78 / 13 / 15 |
| C | high | 45 | 11 | 0.93 | 71 (81) | 8 (30) | 66 / 103 / 42 |
| D | medium | 31 | 20 | 23.97 | 157 (158) | 26 (30) | 82 / 131 / 246 |

The last column counts names among the 82 classes, 182 methods and 314
fields, as in step 5.

- **Effort decides how far B and C go.** At medium they named mostly
  classes and stopped after 15 and 23 turns. Their summaries say that
  they left most methods and fields unnamed. At high, B named almost as
  much as A, and C named about half the methods. Effort levels are
  calibrated per model, and B's default is high, so B at medium ran below
  its default. D also ran below its default.
- **Library.** A, B at high and D are close on what they answered: 172 of
  178, 160 of 173, and 157 of 158. D answered fewer because the budget
  stopped it (below). Its one wrong answer is `FuzzyKeyMemoryCache`. The
  app's shrinker merged that class with the methods of UIL's
  `DefaultConfigurationFactory`, and D named the class after the latter.
  Step 5's recall caveat applies to every model.
- **The app's own code.** D got 26 of 30: all 12 classes, the 3 methods
  and 11 of 15 fields. A got 21. B and C at high got 9 and 8, with no
  field exactly right. Their sub-token F1 on fields is 0.46 and 0.35,
  against 0.64 for A and 0.86 for D. Most of their misses are plausible
  names in another style:
  - no `m` prefix (`twoPane`, `adapter`, `listener` and `typeface`, where
    the app has `mTwoPane` and so on);
  - `dbHelper` and `uriMatcher`;
  - `CommentsActivity` and `ArticleActivity` for
    `ArticleCommentsActivity` and `ArticleDetailActivity`.

  Exact matching counts these as wrong.
- **Recall.** D's names for the app follow the original source's own
  spelling where other names would fit as well: `mID`, `mURL`, `mViews`,
  `ARG_NOTIFICATIONS`. Its notes cite only evidence in the code ("article_id
  argument", "adapter view ids"). The source has been public since 2013,
  so whether this is recall is not known. `TwobuntuApplication`, which A
  missed, was also given by C at medium. The code suggests that name: the
  database is called `twobuntu`, the provider's authority is
  `com.twobuntu.articleprovider`, and `com.twobuntu.service.BootReceiver`
  kept its name.
- **Cost.**
  - C at high cost $0.93, B at high $5.18, A $9.63 and D $23.97.
  - Cache writes were $17.74 of D's cost (74%). Its context was cleared
    in 9 of its 31 turns, and each clearing wrote the rest of the
    conversation to the cache again.
  - D passed $20 at turn 30 and got the wrap-up message. It ended at turn
    31, so its coverage (131 methods, 246 fields) was set by the budget,
    not by the model.
  - TODO: why D's clearings came so often has not been looked into. At
    turns 10, 11, 15 and 16 the count of cleared tool uses rose by one
    each time.
- One turn of C at high and one of D hit the 16K output limit. The harness
  told the model to repeat the calls that were cut off and to continue.

One session per row, so the differences between neighbouring rows may be
within the variation of a single model (TODO: repeat).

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
- Step 4's test set is public library code (see above), and its scores
  come from one model at one effort, with one sample per request. Its
  expected names are step 3's, so a step-3 error counts against the model
  (`getMaxFileCount`, above). The app's own code adds only 30 scored
  identifiers, in one condition.
- Step 5 is one session per model, effort and condition. Its library
  scores come with the same recall caveat, stronger because the agent named
  the library itself. Four of the first run's six misses are names that the
  names file cannot give, because they would clash (above).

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

Step 4 also needs the Python package anthropic, and an API key unless
`--dry-run` is given. Inside a Claude Code session, keep the key out of
`ANTHROPIC_API_KEY`, which Claude Code can also read for its own login: put
it in another variable and pass `--api-key-env NAME`.

```sh
python3 llmnames.py --apk obfuscated=../../tests/fixtures/2buntu/obfuscated.apk \
    --apk v2=v2.apk --pairs results/libnames_v2.pairs.json --model MODEL \
    --name-rest --cache-dir llm-cache --out results/llmnames.json [--dry-run]
```

Scoring the app's own code needs a JDK (`javac`, `javap`) and the app's
source; it makes no requests:

```sh
git clone https://github.com/2buntu/2buntu-android-app APP_SRC  # 4b05f1b
python3 appnames.py --source APP_SRC --apk v2.apk \
    --pairs results/libnames_v2.pairs.json --llm results/llmnames.json \
    --work APP_WORK --out results/appnames.json
```

Step 5 needs Deoptfuscator's MCP server and the Python packages anthropic
and mcp, and scores against `results/llmnames.json` and
`results/appnames.json`. The server needs `redex-all` for `deobfuscate`.
The run sends requests to the Claude API; `--score-only` rescores a
finished run without requests:

```sh
pip install anthropic "deoptfuscator @ git+https://github.com/Gyoonus/deoptfuscator@7564b2f"
python3 agentnames.py --apk ../../tests/fixtures/2buntu/obfuscated.apk \
    --work AGENT_WORK --model MODEL --api-key-env NAME --redex "$REDEX" \
    --out results/agentnames.json [--dry-run | --resume | --score-only]
```

The control leaves `redex-all` out of the server's reach: no `--redex`,
`$REDEX` unset and no `redex-all` on `PATH`. Its coverage is counted on
the first run's output:

```sh
env -u REDEX python3 agentnames.py --apk ../../tests/fixtures/2buntu/obfuscated.apk \
    --work AGENT_WORK_NOREDEX --model MODEL --api-key-env NAME \
    --condition "without redex-all" --coverage-apk AGENT_WORK/app_deobfuscated.apk \
    --out results/agentnames_noredex.json
```

For another model, give its prices so that the cost is right, and its
effort. For a model without server-side refusal fallbacks, add
`--no-fallbacks`. If the model's prices go up for long prompts, add
`--long-above` and `--long-factor`. Model C's high-effort run, for
example:

```sh
python3 agentnames.py --apk ../../tests/fixtures/2buntu/obfuscated.apk \
    --work AGENT_WORK_C_HIGH --model MODEL --effort high --api-key-env NAME \
    --redex "$REDEX" --price-in 0.1 --price-out 0.5 --price-cache-write 0.125 \
    --price-cache-read 0.01 --long-above 100000 --long-factor 5 --no-fallbacks \
    --out results/agentnames_c-high.json
```
