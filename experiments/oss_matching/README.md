# Open-source module detection under control-flow obfuscation

Can CFG matching find an open-source library inside an obfuscated Android
app, and does Deoptfuscator v2 help?

This experiment re-implements the method of

> Gyoosik Kim, *Detecting Open Source Software Modules Using Control-Flow
> Graph Matching on Android Platform* (안드로이드 플랫폼에서 제어 흐름 그래프
> 매칭 기반 오픈소스 소프트웨어 모듈 탐지), M.S. thesis, Dankook University, 2017.

and runs it on the obfuscated test app in `tests/fixtures/2buntu`, which embeds
the open-source **Universal Image Loader (UIL)**, renamed and protected with
counter-based control-flow obfuscation. The thesis evaluated string
encryption, class encryption and reflection, but not control-flow obfuscation.

## Method ([cfgmatch.py](cfgmatch.py))

As in the thesis, a method is its simplified CFG (basic blocks, normal edges)
plus the opcode sequence of each block. Two methods are compared by

1. size filters: 5..200 blocks and the node-count ratio
   θ = min(|G1|,|G2|) / max(|G1|,|G2|) ≥ threshold (0.6 .. 1.0);
2. VF2 induced subgraph isomorphism (first 100 mappings);
3. per mapping, the mean of 2·LCS(A,B)/(|A|+|B|) over mapped blocks; the
   method similarity is the best mapping's score.

Differences from the thesis implementation: androguard instead of a modified
dexdump, networkx VF2 instead of Boost, opcode mnemonics instead of opcode
bytes, and a 0.5 s limit per method pair. Optional extensions (off by
default) are evaluated separately:

- subgraph *monomorphism* (extra edges allowed);
- a *one-sided* θ that accepts targets larger than the reference;
- *maximum common subgraph* (MCS) matching instead of subgraph isomorphism
  (section 5).

## Setup ([run_uil.py](run_uil.py))

- **Reference:** UIL 1.9.3 from Maven Central, compiled to dex with dx. 1.9.3
  shares the most string literals with the app (123 of 164; 1.9.2–1.9.5 are
  nearly tied).
- **Control:** gson 2.8.9, which the app does not contain (false positives).
- **Targets:** the obfuscated app, the v1 output from 2020 and the v2 output
  (`config/default.json`).
- **Symmetric mode:** the reference and control are also run through the v2
  Redex pipeline, since the app and the library were built with different
  toolchains.
- **Ground truth:** names are obfuscated, so a reference method and a target
  method are *anchored* when they share a string literal (≥ 6 characters)
  that occurs in exactly one method on each side (28–31 anchored pairs).
- **Metrics** (reference methods with 5..200 blocks, τ = 0.8):
  - *θ pass*: anchored pairs that survive the size filters;
  - *pair sim*: mean similarity of anchored pairs (0 when filtered);
  - *top-1*: anchored references whose best match is the anchor with sim ≥ τ;
  - *detected*: references with some target method at sim ≥ τ;
  - *control FP*: gson methods with some target method at sim ≥ τ.

## Results

### 1. Obfuscation inflates CFGs 5×, so θ rejects almost every method

[block_inflation.py](block_inflation.py), same method in the obfuscated app
vs. the v2 output ([results/block_inflation.json](results/block_inflation.json)):

| | value |
|---|---|
| methods with ≥ 5 blocks | 300 |
| block count changed | 293 |
| basic blocks, obfuscated → v2 | 8,264 → 1,685 |
| median θ | 0.143 |
| methods passing θ ≥ 0.6 / 0.8 / 1.0 | 14 / 12 / 7 of 300 |

With the thesis' loosest setting (θ = 0.6), 95% of the obfuscated methods are
filtered out before VF2 runs.

### 2. Detecting UIL in the app (thesis method)

Symmetric mode ([results/symmetric.json](results/symmetric.json)):

| θ | target | θ pass | pair sim | top-1 | detected | control FP |
|---|---|---|---|---|---|---|
| 0.6 | obfuscated | 6/29 | 0.000 | 0/29 | 5/140 | 0/199 |
| 0.6 | v1 (2020) | 10/28 | 0.063 | 2/28 | 8/140 | 0/199 |
| 0.6 | **v2** | **18/28** | **0.243** | **5/28** | **44/140** | 2/199 |
| 0.8 | obfuscated | 5/29 | 0.000 | 0/29 | 5/140 | 0/199 |
| 0.8 | **v2** | 15/28 | 0.219 | 5/28 | **44/140** | 2/199 |
| 1.0 | obfuscated | 3/29 | 0.000 | 0/29 | 3/140 | 0/199 |
| 1.0 | **v2** | 10/28 | 0.163 | 4/28 | **32/140** | 0/199 |

Without symmetric normalization ([results/asymmetric.json](results/asymmetric.json))
the trend is the same at a lower level: 6/153 detected on the obfuscated app,
25/153 on v2 (θ = 0.6).

### 3. Relaxing the thesis' filters does not rescue the obfuscated app

θ = 0.6, symmetric
([monomorphism](results/symmetric_monomorphism.json),
[+ one-sided θ](results/symmetric_monomorphism_one_sided_theta.json)):

| variant | obfuscated | v1 | v2 | control FP (v2) |
|---|---|---|---|---|
| thesis | 5/140 | 8/140 | 44/140 | 2/199 |
| + monomorphism | 5/140 | 8/140 | 44/140 | 2/199 |
| + monomorphism + one-sided θ | **5/140** | 11/140 | **48/140** | 3/199 |

With the one-sided θ every anchored pair passes the size filter, yet the
obfuscated app still yields 5/140 (anchored pair similarity 0.04): the inserted
blocks break the subgraph isomorphism and the inserted counter arithmetic
dilutes the opcode LCS. The obfuscation defeats every stage of the method, not
only the θ filter; deobfuscation restores the graphs themselves.

### 4. Optimizing the reference like the app's optimizer helps

The library inside the app was optimized by the app's ProGuard-family
optimizer before it was obfuscated, so the reference should be too. With
`--ref-proguard proguard-library.pro`, UIL (and gson) are first optimized with
ProGuard 6.2.2 against the API 23 `android.jar` (public API kept, the Android
SDK's `proguard-android-optimize.txt` optimization filter, 5 passes), then
compiled with dx and normalized with Redex as before
([results/symmetric_proguard.json](results/symmetric_proguard.json),
[+ extensions](results/symmetric_proguard_monomorphism_one_sided_theta.json)):

| θ = 0.6, target v2 | Redex only | ProGuard + Redex |
|---|---|---|
| θ pass (anchored) | 18/28 | **21/27** |
| pair sim | 0.243 | **0.367** |
| top-1 | 5/28 | **7/27** |
| detected | 44/140 (31%) | **48/134 (36%)** |
| control FP | 2/199 | 2/191 |
| + monomorphism + one-sided θ: detected / pair sim / top-1 | 48/140 / 0.353 / 6 | **50/134 / 0.433 / 8** |

The obfuscated app stays at 5/134 whatever the reference preparation; v1 rises
to 10/134. Normalizing the reference with Redex's inlining config instead
(`--redex-config config/aggressive.json`,
[results](results/symmetric_redex_aggressive.json)) barely changes anything
(45/140), because Deoptfuscator's keep-everything rules stop Redex from
inlining and removing library-internal methods.

### 5. Tolerant matching: maximum common subgraph

Exact subgraph isomorphism scores 0 as soon as one edge differs, even between
CFGs of equal size. For example, `StrictLineReader.readLine()` has 24 blocks
and 30 edges in the reference and 24 blocks and 29 edges in v2.
With `--mcs`, the matcher instead looks for the common induced subgraph of
the two CFGs with the largest total block similarity. It scores that
subgraph like the thesis scores a mapping, normalized by the size of the
smaller CFG:

    sim = Σ over mapped block pairs of 2·LCS(A,B)/(|A|+|B|)  /  |smaller CFG|

When the smaller CFG embeds completely, this is at least the thesis' score.
When one edge differs, the score loses about one block instead of dropping to
0.

The search is a McSplit-style branch and bound (McCreesh, Prosser and
Trimble, IJCAI 2017):
- block similarities are the weights;
- it is checked against brute force on random small graphs
  ([test_mcs.py](test_mcs.py));
- it keeps the 0.5 s limit per pair and uses the best subgraph found if the
  limit is hit;
- it skips candidates that cannot reach τ or the best match so far.

The common subgraph may be disconnected. Requiring it to be connected
(`--mcs-connected`) loses exception handlers: they have no normal edges, so
about half of the UIL methods have a separate handler component. With the
requirement, v2 detection falls from 57/134 to 47/134
([results](results/symmetric_proguard_mcs_connected.json)).

θ = 0.6, reference prepared with ProGuard + Redex as in section 4
([results/symmetric_proguard_mcs.json](results/symmetric_proguard_mcs.json),
[+ one-sided θ](results/symmetric_proguard_mcs_one_sided_theta.json)):

| matcher | target | pair sim | top-1 | detected | control FP |
|---|---|---|---|---|---|
| thesis (VF2) | obfuscated | 0.000 | 0/28 | 5/134 | 0/191 |
| MCS | obfuscated | 0.146 | 3/28 | 8/134 | 0/191 |
| MCS + one-sided θ | obfuscated | 0.483 | 3/28 | 8/134 | 1/191 |
| thesis (VF2) | v1 | 0.100 | 3/27 | 10/134 | 0/191 |
| MCS + one-sided θ | v1 | 0.593 | 4/27 | 18/134 | 1/191 |
| thesis (VF2) | v2 | 0.367 | 7/27 | 48/134 | 2/191 |
| VF2 + monomorphism + one-sided θ | v2 | 0.433 | 8/27 | 50/134 | 3/191 |
| MCS | **v2** | 0.610 | 10/27 | 57/134 | 2/191 |
| MCS + one-sided θ | **v2** | **0.743** | **11/27** | **60/134 (45%)** | 3/191 |

[anchored_pairs.py](anchored_pairs.py) lists every anchored pair under each
matcher ([results/anchored_pairs_v2.json](results/anchored_pairs_v2.json)).
On v2:

- **MCS rescues near-isomorphic pairs.** Three pairs go from 0 with VF2 to
  ≥ 0.8:
  - 24 blocks / 30 edges vs. 24 / 29;
  - 12 / 18 vs. 12 / 18 (same counts, different shape);
  - 12 / 16 vs. 15 / 20.
- **The one-sided θ recovers part of the inlined pairs**, but not to τ:
  - 5 vs. 52 blocks: 0.56;
  - 7 vs. 25 blocks: 0.68.
- **Pairs whose target is much larger stay low:**
  - `LoadAndDisplayImageTask.run()`, 26 vs. 65 blocks: 0.37;
  - `tryLoadBitmap()`, 30 vs. 47 blocks: 0.26.

**Does tolerant matching make deobfuscation unnecessary?** No. On the
obfuscated app it raises the anchored pair similarity from 0.04 (VF2 +
monomorphism + one-sided θ, section 4) to 0.48, but rarely above τ. Lowering τ buys detections only together with false
positives. MCS + one-sided θ, θ = 0.6, top-1 / detected / control FP (`by_tau`
in the results file):

| τ | obfuscated | v1 | v2 |
|---|---|---|---|
| 0.9 | 0 / 2 / 0 | 2 / 5 / 0 | 8 / 44 / 2 |
| 0.8 | 3 / 8 / 1 | 4 / 18 / 1 | 11 / 60 / 3 |
| 0.7 | 5 / 20 / 2 | 6 / 38 / 4 | 15 / 75 / 3 |
| 0.6 | 7 / 37 / 7 | 12 / 69 / 17 | 20 / 93 / 15 |
| 0.5 | 12 / 67 / 30 | 18 / 99 / 56 | 21 / 112 / 58 |

From τ = 0.7 down, a stricter τ on v2 beats every row of the obfuscated app:
more top-1 matches and more detections, with no more false positives.

| obfuscated app | v2 |
|---|---|
| τ = 0.7: 5 / 20 / 2 | τ = 0.9: 8 / 44 / 2 |
| τ = 0.6: 7 / 37 / 7 | τ = 0.7: 15 / 75 / 3 |
| τ = 0.5: 12 / 67 / 30 | τ = 0.6: 20 / 93 / 15 |

Some pairs hit the 0.5 s limit (obfuscated app 181, v1 80, v2 25). Their
similarity is then the best found so far, a lower bound.

## Findings

- Counter-based control-flow obfuscation effectively disables CFG-matching
  OSS detection (4–6% of UIL methods found), whatever the matcher settings or
  reference preparation.
- Deoptfuscator v2 restores it about 9× (44/140 at θ = 0.6) with few false
  positives (≤ 2/199 gson methods), and beats the v1 output (8/140).
- Preparing the reference the way the app's optimizer prepared the embedded
  copy (ProGuard, then Redex) raises the anchored pair similarity by half
  (0.243 → 0.367) and detection to 36%.
- Exact (induced) isomorphism also fails on single-edge differences, even at
  equal block counts. Maximum common subgraph matching tolerates them. With a
  one-sided θ, it raises v2 detection to 60/134 (45%) and top-1 to 11/27, at
  3/191 false positives.
- Tolerant matching does not replace deobfuscation. On the obfuscated app it
  finds 8/134 at τ = 0.8. Lowering τ adds detections only with false
  positives. From τ = 0.7 down, a stricter τ on v2 does better on top-1,
  detections and false positives at once.
- The remaining gap on v2 is targets much larger than their reference
  (26 vs. 65 blocks scores 0.37), as when the app's optimizer inlines
  callees. TODO: confirm inlining per pair. If it holds, the next step is
  inlining-aware matching that compares a reference method together with
  its callees. ([../symbol_recovery](../symbol_recovery/README.md) found two
  inlined calls, in `ImageLoaderEngine.<init>` and
  `LinkedBlockingDeque.put`, but not among these pairs.)
- Detection leads to names: [../symbol_recovery](../symbol_recovery/README.md)
  uses these matches as seeds, propagates them through descriptors and
  class relations, and names 147 UIL methods in v2 against 22 in the
  obfuscated app, with no gson names.

## Limitations

One app and one library, with 28–31 string-anchored pairs as ground truth;
anchoring favors methods that log. The obfuscated app is the only commercial
sample available. The re-implementation differs from the original tool as
listed above.

CFG extraction skips switch and array payloads (data, not code) and the
`nop` blocks that only align them. Results committed before this was fixed
(commit `09a0278` and earlier) counted each payload as an isolated block and
dropped the `fill-array-data` instruction. The fix changes 35 methods in
the ProGuard-prepared UIL and gson and the v2 app, for example. All results
here were rerun after the fix.

## Running

```sh
sudo apt-get install dalvik-exchange proguard android-sdk-platform-23
pip install networkx androguard
export REDEX=/path/to/redex-all            # built by scripts/build_redex.sh
python3 experiments/oss_matching/run_uil.py --symmetric --out sym.json
python3 experiments/oss_matching/run_uil.py --symmetric --non-induced \
    --one-sided-theta --thetas 0.6 --out sym_ext.json
python3 experiments/oss_matching/run_uil.py --symmetric \
    --ref-proguard experiments/oss_matching/proguard-library.pro --out pg.json
python3 experiments/oss_matching/run_uil.py --symmetric \
    --ref-proguard experiments/oss_matching/proguard-library.pro --mcs \
    --out mcs.json
python3 experiments/oss_matching/run_uil.py --symmetric \
    --ref-proguard experiments/oss_matching/proguard-library.pro --mcs \
    --one-sided-theta --thetas 0.6 --taus 0.5,0.6,0.7,0.8,0.9 \
    --out mcs_ext.json                     # --targets v2 runs one target
python3 deoptfuscator.py tests/fixtures/2buntu/obfuscated.apk -o v2.apk --no-sign
python3 experiments/oss_matching/block_inflation.py \
    tests/fixtures/2buntu/obfuscated.apk v2.apk
```

The reference jars are downloaded from Maven Central and checked against
their published SHA-1.
