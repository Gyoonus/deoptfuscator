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
bytes, and a 0.5 s limit per method pair. Two optional extensions (off by
default) are evaluated separately: subgraph *monomorphism* (extra edges allowed)
and a *one-sided* θ that accepts targets larger than the reference.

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
| basic blocks, obfuscated → v2 | 8,492 → 1,698 |
| median θ | 0.143 |
| methods passing θ ≥ 0.6 / 0.8 / 1.0 | 14 / 12 / 7 of 300 |

With the thesis' loosest setting (θ = 0.6), 95% of the obfuscated methods are
filtered out before VF2 runs.

### 2. Detecting UIL in the app (thesis method)

Symmetric mode ([results/symmetric.json](results/symmetric.json)):

| θ | target | θ pass | pair sim | top-1 | detected | control FP |
|---|---|---|---|---|---|---|
| 0.6 | obfuscated | 6/29 | 0.000 | 0/29 | 5/140 | 0/201 |
| 0.6 | v1 (2020) | 10/28 | 0.063 | 2/28 | 8/140 | 0/201 |
| 0.6 | **v2** | **18/28** | **0.242** | **5/28** | **44/140** | 2/201 |
| 0.8 | obfuscated | 5/29 | 0.000 | 0/29 | 5/140 | 0/201 |
| 0.8 | **v2** | 15/28 | 0.218 | 5/28 | **44/140** | 2/201 |
| 1.0 | obfuscated | 3/29 | 0.000 | 0/29 | 3/140 | 0/201 |
| 1.0 | **v2** | 10/28 | 0.162 | 4/28 | **32/140** | 0/201 |

Without symmetric normalization ([results/asymmetric.json](results/asymmetric.json))
the trend is the same at a lower level: 6/154 detected on the obfuscated app,
25/154 on v2 (θ = 0.6).

### 3. Relaxing the thesis' filters does not rescue the obfuscated app

θ = 0.6, symmetric
([monomorphism](results/symmetric_monomorphism.json),
[+ one-sided θ](results/symmetric_monomorphism_one_sided_theta.json)):

| variant | obfuscated | v1 | v2 | control FP (v2) |
|---|---|---|---|---|
| thesis | 5/140 | 8/140 | 44/140 | 2/201 |
| + monomorphism | 5/140 | 8/140 | 44/140 | 2/201 |
| + monomorphism + one-sided θ | **5/140** | 11/140 | **48/140** | 3/201 |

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
| pair sim | 0.242 | **0.367** |
| top-1 | 5/28 | **7/27** |
| detected | 44/140 (31%) | **48/134 (36%)** |
| control FP | 2/201 | 2/193 |
| + monomorphism + one-sided θ: detected / pair sim / top-1 | 48/140 / 0.352 / 6 | **50/134 / 0.433 / 8** |

The obfuscated app stays at 5/134 whatever the reference preparation; v1 rises
to 10/134. Normalizing the reference with Redex's inlining config instead
(`--redex-config config/aggressive.json`,
[results](results/symmetric_redex_aggressive.json)) barely changes anything
(45/140), because Deoptfuscator's keep-everything rules stop Redex from
inlining and removing library-internal methods.

## Findings

- Counter-based control-flow obfuscation effectively disables CFG-matching
  OSS detection (≈ 4% of UIL methods found), whatever the matcher settings or
  reference preparation.
- Deoptfuscator v2 restores it about 9× (44/140 at θ = 0.6) with few false
  positives (≤ 2/201 gson methods), and beats the v1 output (8/140).
- Preparing the reference the way the app's optimizer prepared the embedded
  copy (ProGuard, then Redex) raises the anchored pair similarity by half
  (0.242 → 0.367) and detection to 36%.
- The remaining gap is not control-flow obfuscation: inlining by the app's
  optimizer still makes some target methods much larger (e.g. 5 vs. 52
  blocks), and exact (induced) isomorphism fails on single-edge differences
  even at equal block counts. This points to tolerant, inlining-aware graph
  matching as the next step: the "obfuscation-resilient OSS detection" the
  thesis listed as future work.

## Limitations

One app and one library, with 28–31 string-anchored pairs as ground truth;
anchoring favors methods that log. The obfuscated app is the only commercial
sample available. The re-implementation differs from the original tool as
listed above.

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
python3 deoptfuscator.py tests/fixtures/2buntu/obfuscated.apk -o v2.apk --no-sign
python3 experiments/oss_matching/block_inflation.py \
    tests/fixtures/2buntu/obfuscated.apk v2.apk
```

The reference jars are downloaded from Maven Central and checked against
their published SHA-1.
