# Deoptfuscator v2: proving what v1 assumed

*Draft*

In 2020 we released Deoptfuscator, a tool that removes a control-flow
obfuscation technique from Android apps. It was shown at BlackHat Arsenal USA
2020 and described in
[IEEE Access](https://ieeexplore.ieee.org/document/9791370) in 2022. It worked,
but it was hard to build and it rested on an assumption we never checked.
Deoptfuscator v2 is a rewrite as a single [Redex](https://github.com/facebook/redex)
pass. It builds with one script or one `docker build`. Re-implementing it
turned up the flaw in that assumption, so v2 now proves, for every field it
touches, that removing the obfuscation preserves the app's behaviour. We are
also extending it to native code: a research prototype removes O-LLVM-style
bogus control flow from ARM64 and x86-64 `.so` libraries.

## The obfuscation

The technique hides an app's control flow behind opaque predicates: branches
whose outcome is fixed but hard to see statically. Here they are driven by
`private static int` counter fields that the obfuscator adds to a class. Each
inserted predicate updates one counter from another and branches on the
parity of the intermediate value. This is real code from the obfuscated
2buntu app in our test suite:

```smali
# <clinit>: a = 0 (even), b = 1 (odd)
sget v1, Lo/AuX;->ॱˎ:I        # a, always even
add-int/lit8 v1, v1, 0xf
rem-int/lit16 v2, v1, 0x80
sput v2, Lo/AuX;->ॱˋ:I        # b = (a + 15) % 128, always odd
rem-int/lit8 v1, v1, 0x2
if-nez v1, :cond_22           # (a + 15) is always odd: always taken
```

To a static analyzer the counters are global mutable state: any method may
have written them, so the branch looks data-dependent. A compiler will not
fold it either, for the same reason. The 2buntu app has 585 such predicates,
and the code it was built from shrinks by more than half once they are gone.

## v1: let a compiler do it

v1 used the Android runtime's own optimizing compiler (ART, Android 9) as an
analysis engine:

1. It built ART's intermediate representation for every method and ran
   constant folding and dead code elimination.
2. It found the counter fields from their usage pattern.
3. It patched the dex file so that every read of a counter loaded the
   value the class initializer gives it.
4. Redex then folded the now-constant branches.

That replacement is safe only if it never changes which way a branch goes,
or if both ways are equivalent. v1 implicitly assumed the latter: either side
of an opaque branch is fine, so pinning the counters to their initial values
can only pick a harmless path.

v1 also inherited ART's build: an AOSP source tree, prebuilt 32-bit ART
libraries and analysis binaries, and Git LFS to store them. When the LFS
quota ran out, nobody could clone the repository any more.

## What we found when re-implementing it

v2 started as a port: do the same rewrite inside Redex, without ART. To
check the port, we looked at what the junk sides of the branches actually do
in the test app. **They are not equivalent to the original code.** In one
method, the original side sets a notification flag (`defaults |= 2`) and the
junk side computes `defaults % 4` instead. Elsewhere, the junk side divides
by zero. Had v1 ever picked a junk side, the "deobfuscated" app would have
behaved differently or crashed.

So why was v1's output right? Look at the counters again:

- `a` starts even and is only ever assigned `(b + odd) % 128`;
- `b` starts odd and is only ever assigned `(a + odd) % 128`.

Adding an odd number flips parity, and `% 128` keeps it, so `a` is always
even and `b` always odd. Every predicate tests only that parity. The branch
outcome therefore never changes at run time, and the initial values pick
exactly the path the original program always takes. v1 was right because
of an invariant it never checked.

## v2: prove it, then rewrite

v2 keeps the rewrite and adds the missing proof. `DeoptfuscatorPass`
rewrites a candidate field only after establishing:

1. **The field is a non-final, non-volatile `private static int`.**
2. **Its values only flow where parity is all that matters.** Values read
   from it flow only through parity-preserving integer operations (`add`,
   `sub`, `mul`, bitwise operations, `%` by non-zero even literals, ...). They
   end up only in `if-eqz` / `if-nez` tests of `x % 2` or `x & 1`, or in
   writes to other candidate fields.
3. **Its writes come only from constants and other candidates.**
4. **Parity is invariant.** Evaluating every written expression over
   parities gives the field's initial parity again. This step is the
   invariant above, checked instead of assumed.
5. **No early reads.** Nothing reads the field before its class initializer
   stores the initial value.

When all of this holds, the counter has the same parity at every read, so
replacing each read by the initial value cannot change any branch. The pass
then deletes the writes and the fields, and Redex's constant propagation and
dead code elimination fold the predicates. The argument holds under 32-bit
wrap-around, because the low bit of `+ - * & | ^` depends only on the low
bits of the operands.

Anything that fails a step is left alone and listed, with the reason, in a
JSON report. In the 2buntu app, one candidate is rejected: a real program
field that copies a value from another class. Redex's IR type checker runs
after every pass, so a transformation that broke the bytecode would abort
the run instead of producing an APK.

On the engineering side:

- Redex is built from source at a pinned commit, with the pass compiled in.
  The first build takes about an hour on four cores; after a change to the
  pass, it takes seconds.
- The driver swaps the dex files inside a copy of the APK and re-signs it;
  apktool is gone.
- The repository no longer contains binaries, and the release ships a Linux
  tarball. A Docker image will be published once the release workflow runs.

## Results

### The counter-based technique

On the 2buntu app, compared with v1's output from 2020 (static metrics from
`dexdump`):

|                 | obfuscated | v1 (2020) | v2 default | v2 aggressive |
|-----------------|-----------:|----------:|-----------:|--------------:|
| opaque branches |        585 |        56 |      **0** |         **0** |
| counter updates |        585 |       577 |      **0** |         **0** |
| switches        |        434 |        11 |          9 |             9 |
| instructions    |     19,940 |    13,406 |      7,345 |         7,010 |
| methods         |        437 |       437 |        437 |           380 |

v2 proves all 585 predicates safe to fold. It also removes the counter
updates, which v1 left behind because the counters were still read.

### Obfuscapk control flow on open-source apps

To exercise the rest of the pipeline on apps we can redistribute, we built
open-source apps from source at pinned commits and obfuscated them with
[Obfuscapk](https://github.com/ClaudiuGeorgiu/Obfuscapk)'s control-flow
obfuscators (`ArithmeticBranch`, `Goto`, `Reorder`). "v2(original)" runs v2
on the unobfuscated app: it is the baseline for what Redex's own cleanup
does.

| app | branches: original / obfuscated / v2(original) / v2(obfuscated) | mean method size (instructions): original / obfuscated / v2(obfuscated) | inserted branches | left after v2, vs v2(original) |
|---|---|---|---|---|
| ringdroid (Apache-2.0) | 394 / 592 / 388 / 388 | 21.8 / 74.4 / 20.9 | 198 | **0** |
| connectbot (Apache-2.0) | *TODO: not built yet* | | | |
| sunflower (Apache-2.0) | *TODO: not built yet* | | | |
| uamp (Apache-2.0) | *TODO: not built yet* | | | |
| architecture-samples (Apache-2.0) | *TODO: not built yet* | | | |

Two notes on these numbers:

- Obfuscapk's predicates are built from local constants, not counter fields.
  Redex's standard passes remove all of them, and `DeoptfuscatorPass`
  resolves none here. These fixtures guard the cleanup pipeline; the
  counter-based technique is what needs the proof.
- The four Gradle-based apps are listed in `scripts/fixtures/apps.tsv` but
  have not been built yet.

## Limitations

- Only counter-based opaque predicates are handled. Identifier renaming,
  string encryption, class encryption and packing are out of scope.
- The proof covers bytecode. Code that reaches a counter through reflection
  or JNI is outside it.
- Runtime equivalence has not been tested on devices yet. The 2018 test app
  does not start on current Android in any form, including the original. An
  emulator-based differential test is planned.

## What's next

The parity argument generalizes. [The roadmap](roadmap.md) works through
other variants, each with a smali example and a note on how far the proof can
be extended:

- tests modulo 2^k;
- counters whose parities are correlated;
- `x*(x+1) % 2 == 0`-style identities on unknown values, via a Boolean
  polynomial view of the low bit;
- instance-field and array-based counters;
- general arithmetic, which needs bit-vector SMT.

The principle stays the same: when a step of the proof fails, the predicate
stays.

## Try it

```sh
git clone https://github.com/Gyoonus/deoptfuscator
cd deoptfuscator
docker build -t deoptfuscator .
docker run --rm -v "$PWD:/work" deoptfuscator app.apk   # -> app_deobfuscated.apk
```

The original ART-based implementation is kept at tag `v1`.
