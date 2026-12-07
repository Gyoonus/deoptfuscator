# Roadmap: more opaque predicate variants

`DeoptfuscatorPass` handles one family of opaque predicates. This document
lists related variants and, for each one:

- a smali example;
- whether the current pass handles it;
- whether a sound proof is within reach of an extension of the current parity
  analysis.

The examples are written by hand to illustrate each shape; they are not taken
from real samples. Priorities are at the end.

This roadmap covers Dalvik bytecode. The project is also extending to native
code: a research prototype on `research/native` removes O-LLVM-style bogus
control flow from ARM64 and x86-64 `.so` libraries (see its
[write-up](https://github.com/Gyoonus/deoptfuscator/tree/research/native#native-libraries-research-prototype)).

## What the current pass proves

From [redex-pass/DeoptfuscatorPass.cpp](../redex-pass/DeoptfuscatorPass.cpp),
a field is rewritten only if all of the following hold:

1. **The field.** It is a non-final, non-volatile `private static int`.
2. **Its reads.** Every value read from it flows only through these
   operations:
   - integer moves, `neg`, `not`, `int-to-byte/char/short`;
   - `add`, `sub`, `mul`, `and`, `or`, `xor` (register and literal forms),
     `rsub/lit`, `shl/lit`;
   - `shr/lit` and `ushr/lit` by 0;
   - `rem-int/lit` by a non-zero even literal.
   
   The values may end up in only two kinds of places:
   - `if-eqz` / `if-nez` applied **directly** to `rem-int/lit ±2` or
     `and-int/lit 1` (a parity test);
   - `sput` into another candidate field.
   
   Any other branch, a switch, a call, a return or a store into anything else
   rejects the field.
3. **Its writes.** Every value written to it, outside its class's
   `<clinit>` constant initialization, is computed from constants and other
   candidates with the operations above.
4. **Parity is invariant.** Evaluating each written expression over parities
   (with counters at the parity of their initial value) gives the field's
   initial parity, whenever its parity reaches a parity test.
5. **Initialization order.** No read can happen before `<clinit>` stores the
   initial value, unless that value is even, so it matches the default 0.

Then every read is replaced by the initial value, every write is deleted,
and Redex's constant propagation folds the tests. Soundness rests on Java
`int` arithmetic being modulo 2^32: the low bit of `+ - * & | ^` results
depends only on the low bits of the operands, with or without overflow.

## Variants

### 1. Baseline: counter pairs tested by parity — handled

```smali
.field private static a:I      # <clinit>: a = 0 (even)
.field private static b:I      # <clinit>: b = 1 (odd)

sget v0, LC;->b:I
add-int/lit8 v1, v0, 0x15      # odd + odd = even
rem-int/lit16 v2, v1, 0x80
sput v2, LC;->a:I              # a stays even
rem-int/lit8 v1, v1, 0x2       # or: and-int/lit8 v1, v1, 0x1
if-nez v1, :junk               # never taken
```

- **Current pass:** yes. This is the 2buntu fixture (585 predicates).

### 2. Local-constant arithmetic predicates — handled (by Redex)

```smali
const v0, 0x7
const v1, 0x13
add-int v0, v0, v1
rem-int v0, v0, v1
if-gtz v0, :real
goto/32 :junk
```

- **Current pass:** not needed. Redex's `ConstantPropagationPass` and
  `LocalDcePass` fold these, because every input is a constant. This is
  Obfuscapk's `ArithmeticBranch`; the ringdroid fixture shows all 198
  inserted branches removed with `DeoptfuscatorPass` resolving none.
- **Proof:** constant folding is exact; nothing to add.

### 3. Parity tests in other shapes

```smali
rem-int/lit8 v1, v1, 0x2
rem-int/lit8 v2, v3, 0x2
if-eq v1, v2, :real            # compares two parity values

const/4 v4, 0x2
rem-int v1, v1, v4             # register divisor that is a constant
if-eqz v1, :real
```

- **Current pass:** no. Only `if-eqz` / `if-nez` on the direct result of
  `rem-int/lit ±2` or `and-int/lit 1` count as parity tests. A register-form
  `rem-int` is not a parity function, even when its divisor is the
  constant 2.
- **Proof extension: easy.**
  - Treat `if-eq` / `if-ne` between two parity-test values as a parity test:
    `(x % 2 == y % 2)` depends only on both parities, as long as both
    operands are non-negative or both are tested through `& 1`.
    TODO: settle the sign case for `% 2`, whose result is -1 for negative
    odd values.
  - Use constant propagation to accept register divisors that are known
    constants.

### 4. Tests modulo 2^k (k > 1)

```smali
# <clinit>: a = 1;  updates: a = (a + 4) % 128   -> a ≡ 1 (mod 4) forever
sget v0, LC;->a:I
and-int/lit8 v1, v0, 0x3
const/4 v2, 0x1
if-ne v1, v2, :junk
```

- **Current pass:** no ("branch on more than its parity").
- **Proof extension: easy to medium.** Generalize the parity domain to the
  low k bits (congruence mod 2^k). The low k bits of `+ - *` and of bitwise
  operations depend only on the low k bits of the operands, so the
  wrap-around argument still holds.
  - `x & (2^k - 1)` compared with constants is decided by the low bits.
  - `x % 2^k == 0` is too.
  - `x % 2^k == c` with c ≠ 0 also depends on the sign of x. That needs an
    interval (sign) domain alongside, e.g. counters kept in [0, 127] by
    `% 128` of non-negative values.

### 5. Other counter types and visibility

```smali
.field static c:J                       # package-private long
sget-wide v0, LC;->c:J
rem-long/2addr ...
```

- **Current pass:** no. Only `private static int` fields are candidates.
- **Proof extension:**
  - **long, short, byte, char counters: easy.** Same parity domain; wide
    registers and `-long` opcodes need handling.
  - **non-private fields: medium.** The whole APK is analyzed, so every
    bytecode access is seen. What `private` gave for free is that no other
    class can name the field. The pass needs a closed-world check instead:
    no reflection that could reach the field (string constants equal to its
    name, `getDeclaredField` / `getFields` uses) and no JNI access. Without
    that check the rewrite is not sound.

### 6. Correlated counters

```smali
# <clinit>: a = 0, b = 1.  Updates keep a + b odd, but each one flips:
#   a = a + 1; b = b + 1
sget v0, LC;->a:I
sget v1, LC;->b:I
add-int v2, v0, v1
and-int/lit8 v2, v2, 0x1
if-eqz v2, :junk               # a + b is always odd
```

- **Current pass:** no. Each write changes its field's parity, so step 4 of
  the proof fails.
- **Proof extension: medium.** Track affine relations over GF(2) between
  the low bits of the counters: Karr-style linear equalities modulo 2,
  e.g. `a ⊕ b = 1`. The invariant to check per write becomes a relation
  rather than a per-field constant.

### 7. Algebraic identities on unknown values

```smali
# x is a parameter or a field read: unknown
add-int/lit8 v1, v0, 0x1
mul-int/2addr v1, v0           # x * (x + 1)
rem-int/lit8 v1, v1, 0x2
if-nez v1, :junk               # x(x+1) is always even
```

- **Current pass:** no. There is no counter field, and Redex's constant
  propagation cannot fold it because x is unknown.
- **Proof extension: medium.** Represent the low bit of each value as a
  Boolean polynomial (algebraic normal form) over the low bits of the
  inputs, using `p·p = p`. Then
  `low(x·(x+1)) = p·(p ⊕ 1) = p ⊕ p = 0`, so the test is constant for every
  x. This is sound under 32-bit wrap-around, because only the low bit is
  used. It could be a small intraprocedural pass, independent of counters.
- **Caution.** Identities that hold over unbounded integers but not modulo
  2^32 must **not** be folded. Examples are `x*x >= 0`, or `7*y*y - 1 !=
  x*x`, which can fail after overflow. Those need a bit-vector proof:
  see 9.

### 8. Instance-field counters

```smali
.field private c:I             # every constructor sets c = 1
iget v0, p0, LC;->c:I
add-int/lit8 v0, v0, 0x2
iput v0, p0, LC;->c:I
and-int/lit8 v1, v0, 0x1
if-eqz v1, :junk
```

- **Current pass:** no. Only static fields are candidates.
- **Proof extension: medium to hard.** The parity invariant is per object.
  It holds if every constructor initializes the field to a constant of the
  same parity, every write preserves it, and no read can see the default 0
  first. The last point needs:
  - the constructor's own reads checked before its initializing store;
  - `this` not escaping before the initializing store.
  
  The candidate's reads must also be limited to the same object's field
  (`iget` on any receiver is fine, since every object keeps the invariant).

### 9. Arbitrary arithmetic and MBA-encoded predicates

```smali
# (x | y) - (x & y) == (x ^ y) for all 32-bit x, y
or-int v2, v0, v1
and-int v3, v0, v1
sub-int/2addr v2, v3
xor-int v4, v0, v1
if-ne v2, v4, :junk
```

- **Current pass:** no.
- **Proof extension: hard.** Not a parity property. Prove the predicate
  constant with a bit-vector SMT query (QF_BV, 32-bit, Java semantics for
  `/`, `%` and shifts) under a timeout, and keep the branch on timeout or
  failure. MBA simplifiers (SiMBA, GAMBA, ProMBA) can shrink the expression
  first. Proven rules can be cached for reuse.

### 10. Array-based counters

```smali
.field private static k:[I     # <clinit>: k = new int[]{0, 1}
sget-object v0, LC;->k:[I
const/4 v1, 0x1
aget v2, v0, v1
add-int/lit8 v2, v2, 0x2
aput v2, v0, v1
and-int/lit8 v3, v2, 0x1
if-eqz v3, :junk
```

- **Current pass:** no. The field is an array reference.
- **Proof extension: hard.** Each element must be treated as a counter.
  That requires showing:
  - the array never escapes (no calls, returns or stores of the
    reference);
  - it is not reallocated after `<clinit>`;
  - every index is a known constant;
  - initialization (including `fill-array-data`) is fully understood.
  
  It is an alias analysis problem first and a parity problem second.

### 11. Exception-based and dispatcher-based control flow

```smali
:try_start
const/4 v0, 0x0
div-int/2addr v0, v0           # always throws
:try_end
.catch Ljava/lang/ArithmeticException; {:try_start .. :try_end} :real
```

```smali
# flattening: a state variable selects the next block
:dispatch
packed-switch v5, :table      # v5 updated at the end of each block
```

- **Current pass:** no.
- **Proof extension: hard.**
  - Exceptions: modeling which instructions must throw, then rewiring the
    handler edge.
  - Flattening: recovering the state machine, by symbolic execution of the
    dispatcher or constant propagation of the state along each path. When
    the state lives in a counter-like static field, parts of the current
    field analysis can be reused.

## Suggested order

| # | Variant | Effort | Why this position |
|---|---|---|---|
| 1 | Parity tests in other shapes (3) | easy | Small change to `is_parity_test_value`; catches near-misses of the handled family |
| 2 | long / short / byte / char counters (5) | easy | Same domain, more opcodes |
| 3 | Tests modulo 2^k (4) | easy–medium | Generalizes the domain from 1 bit to k bits; add sign tracking for `% 2^k == c` |
| 4 | Algebraic parity identities (7) | medium | New ANF low-bit domain; also covers classic arithmetic opaque predicates on locals |
| 5 | Correlated counters (6) | medium | GF(2) affine relations; natural next step after 3 and 4 |
| 6 | Non-private counters (5) | medium | Needs a reflection / JNI closed-world check to stay sound |
| 7 | Instance-field counters (8) | medium–hard | Constructor order and `this` escape |
| 8 | Arbitrary arithmetic / MBA (9) | hard | SMT with timeouts; new dependency |
| 9 | Array-based counters (10) | hard | Needs alias analysis |
| 10 | Exceptions and flattening (11) | hard | Separate analyses |

## Common requirements for every extension

- **Negative fixtures.** Genuine code with the same shape must stay
  untouched, e.g. a real counter whose parity changes, or a real flag
  tested with `& 1`. Every rejection reason should be visible in the report.
- **Positive fixtures.** Self-made obfuscated code, plus apps from
  `scripts/make_fixtures.sh` where an obfuscator produces the variant.
- **Soundness first.** When a proof step cannot be completed, keep the
  predicate. A predicate left behind costs readability; a wrong rewrite
  changes the app's behaviour.
- **TODO:** decide whether variants 7 and 9 belong in `DeoptfuscatorPass`
  or in a separate pass. They do not involve fields, and a separate pass
  could also run on code that `DeoptfuscatorPass` does not touch.
