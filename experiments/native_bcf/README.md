# Native bogus control flow: ground truth and recall

Research notes for `deoptfuscator deobfuscate-so` (src/deopt/native/). The
question: of the branches an obfuscator inserted, how many does the tool
remove, and does it touch anything else?

Everything here is static: libraries are disassembled and symbolically
executed, never run.

## Ground truth

[groundtruth.py](groundtruth.py) labels each reachable conditional branch
of an O-LLVM-style build. O-LLVM's pass, and Pluto's, read two global
ints, `x.N` and `y.N`, in every predicate they insert, and the program
never reads them. A branch whose condition depends on a value loaded from
one of these globals is the obfuscator's (*tainted*); any other branch is
the program's own (*clean*). The label comes from a taint analysis that is
independent of the provers: it follows register values (including GOT
pointers hoisted out of loops) through the control-flow graph, and treats
calls as AAPCS64 does. It does not follow values through memory.

Check on the soundness cases (`tests/fixtures/native/cases/libcases.O2.so`
with `--globals '^g_[xy]$'`): the 3 branches of `opaque_bcf` and
`opaque_across_call` are tainted and no `keep_*` branch is. In
`keep_one_path_changes`, angr cannot lift one block: its branch is not
labelled, and the 2 branches after it are unknown.

[evaluate.py](evaluate.py) runs it on the input and on the tool's output
(same addresses) and splits the input's branches by what the tool did.
*Recall* below is the share of tainted branches that are patched or no
longer reachable.

## Builds

All from cJSON v1.7.18 (`cJSON.c`), clang 18, ARM64, `-O2`, bogus control
flow on every basic block of every function, with the plugins of
[lich4/ollvm-pass](https://github.com/lich4/ollvm-pass) at `592f215`:

| Build | Plugin | Conditional branches | Tainted |
|---|---|---:|---:|
| plain | none | 694 | 0 |
| O-LLVM (`tests/fixtures/native/cjson/libcjson.bcf.so`) | `obfuscator` | 1,901 | 1,275 |
| Pluto | `pluto` (`{"enable-bcf": true}`) | 2,827 | 2,334 |
| Hikari | `hikari` (`bcf_prob` 100, `bcf_cond_compl` 3) | 676 | n/a |

Hikari's predicates load private globals that nothing writes. LLVM's
optimizer, which runs after the plugin, folds those loads to constants, so
at `-O2` the Hikari build has fewer branches than the plain one: the
compiler has already removed the bogus control flow. The Pluto plugin
needs `-include queue` to build with LLVM 18.

## Results

Tainted branches of the input that are still reachable in the output
(lower is better), and conditional branches reachable from the function
symbols after the tool (tests/elfmetrics.py):

| Build | Version | Tainted left | Removed | Branches after | Patched |
|---|---|---:|---:|---:|---:|
| O-LLVM | `1bf4035` (provers, same-destination fold) | 222 of 1,275 | 82.6% | 778 | 1,008 |
| O-LLVM | dead-computation fold | **6** of 1,275 | **99.5%** | **562** | 1,280 |
| Pluto | dead-computation fold, before following local calls | 106 of 2,334 | 95.5% | 589 | 2,235 |
| Pluto | dead-computation fold | **55** of 2,334 | **97.6%** | **538** | 2,289 |

Branches of the program itself (clean) that the tool patched: 15 in the
O-LLVM build, 10 in the Pluto build, the same in every version above. Each
is sound like every patch (a proven constant or two equivalent sides),
but not the obfuscator's. On the plain build the tool patches the same 14
branches as before, all checked by hand.

Times on one core of a 2.1 GHz Xeon: 654 s for the O-LLVM build, 515 s
for the Pluto build.

What keeps the branches that are left (all are `y < 10` halves whose other
half was patched):

- O-LLVM, 6: in 5, the computation writes x8 and the next call goes
  through the PLT (to `strlen`, `memcpy`, `sprintf`, and to two of cJSON's
  own exported functions). AAPCS64 lets the callee read x8, the indirect
  result register, and the tool cannot see the callee's prototype. In
  the sixth, x1 reaches a return, where it may be part of the return
  value.
- Pluto, 55: 44 for the same x8 reason (31 calls to cJSON's own exported
  functions through the PLT, 13 to libc). In the other 11, the other side
  does more than write registers (a store, a call, a load that may fault,
  or more than 16 instructions), or a register it writes is read later.

Next: for a PLT call to a function this library defines, the definition
shows whether x8 carries a result address (a function that returns
through x8 must read it). That would remove most of the x8 cases, at the
cost of one more assumption (an interposed definition has the same
prototype). TODO: decide whether that assumption is acceptable.

## What the misses were, and the fix

With the first version (commit `1bf4035`), 222 of the 1,275 tainted
branches of the O-LLVM build stayed reachable. 172 of them were the
`y < 10` half of `y < 10 || x * (x - 1) % 2 == 0`. The provers had proven
the other half constant, but this half is not constant: it only stops
mattering once the other half is patched. Its two sides then reach the
same instruction, one directly and one after `mvn`/`mul` (sometimes also
a load of `x`) whose results nothing reads. The same-destination fold
needed the sides to reach the join through nops and `b` only.

The *dead-computation* fold (src/deopt/native/liveness.py) also accepts a
side that runs instructions that only write registers, if those registers
are dead at the join. Liveness comes from VEX: capstone 5.0.7's
`regs_access()` reports `cmp w8, #10` as writing w8 and reading nothing,
which would make live registers look dead. Calls and returns follow
AAPCS64, and calls to the library's own functions are followed to see
what they read. A load may be skipped only if it cannot fault: from a
constant address inside the library, or from the object a GOT slot points
to. `tests/fixtures/native/cases/fold.S` has a `keep_*` case for each of
these rules; each one fails if its rule is removed from the code (checked
by mutating the rules one at a time).

## Reproduce

```sh
pip install -e '.[native]'
python3 experiments/native_bcf/groundtruth.py tests/fixtures/native/cjson/libcjson.bcf.so
deoptfuscator deobfuscate-so tests/fixtures/native/cjson/libcjson.bcf.so -o /tmp/out.so
python3 experiments/native_bcf/evaluate.py \
    tests/fixtures/native/cjson/libcjson.bcf.so /tmp/out.so /tmp/out.report.json
```

The Pluto and Hikari builds are not fixtures yet. Build the plugins from
the same checkout as `scripts/make_native_fixtures.sh` does, add
`-include queue` for Pluto, and use the policies in the table above.
