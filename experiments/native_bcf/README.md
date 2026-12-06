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
pointers hoisted out of loops, and across jump tables) through the
control-flow graph, and treats calls as the calling convention does
(AAPCS64 or the System V AMD64 ABI). It does not follow values through
memory: a load gives a value as tainted as its address.

Check on the soundness cases (`tests/fixtures/native/cases/libcases.O2.so`
and `cases/x86_64/libcases.O2.so`, with `--globals '^g_[xy]$'`): on both,
the 3 branches of `opaque_bcf` and `opaque_across_call` are tainted and
no `keep_*` branch is. On ARM64, in `keep_one_path_changes`, angr cannot
lift one block: its branch is not labelled, and the 2 branches after it
are unknown.

[evaluate.py](evaluate.py) runs it on the input and on the tool's output
(same addresses) and splits the input's branches by what the tool did.
*Recall* below is the share of tainted branches that are patched or no
longer reachable.

## Builds

All from cJSON v1.7.18 (`cJSON.c`), clang 18, `-O2`, bogus control flow
on every basic block of every function, with the plugins of
[lich4/ollvm-pass](https://github.com/lich4/ollvm-pass) at `592f215`:

| Build | Plugin | Conditional branches | Tainted |
|---|---|---:|---:|
| ARM64 plain | none | 694 | 0 |
| ARM64 O-LLVM (`tests/fixtures/native/cjson/libcjson.bcf.so`) | `obfuscator` | 1,901 | 1,275 |
| ARM64 Pluto | `pluto` (`{"enable-bcf": true}`) | 2,827 | 2,334 |
| ARM64 Hikari | `hikari` (`bcf_prob` 100, `bcf_cond_compl` 3) | 676 | n/a |
| x86-64 plain | none | 577 | 0 |
| x86-64 O-LLVM (`tests/fixtures/native/cjson/x86_64/libcjson.bcf.so`) | `obfuscator` | 1,841 | 1,345 |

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
| ARM64 O-LLVM | `1bf4035` (provers, same-destination fold) | 222 of 1,275 | 82.6% | 778 | 1,008 |
| ARM64 O-LLVM | `5a9b95f` (dead-computation fold) | 6 of 1,275 | 99.5% | 562 | 1,280 |
| ARM64 O-LLVM | `c5d9769` (x8 from the library's definition) | 4 of 1,275 | 99.7% | 560 | 1,286 |
| ARM64 O-LLVM | `8570ef9` (standard C prototypes) | **1** of 1,275 | **99.9%** | **557** | 1,289 |
| ARM64 Pluto | dead-computation fold, before following local calls | 106 of 2,334 | 95.5% | 589 | 2,235 |
| ARM64 Pluto | `5a9b95f` (dead-computation fold) | 55 of 2,334 | 97.6% | 538 | 2,289 |
| ARM64 Pluto | `c5d9769` (x8 from the library's definition) | 22 of 2,334 | 99.1% | 505 | 2,324 |
| ARM64 Pluto | `8570ef9` (standard C prototypes) | **9** of 2,334 | **99.6%** | **492** | 2,337 |
| x86-64 O-LLVM | `671ade5` (x86-64 port) | 185 of 1,345 | 86.2% | 691 | 1,125 |
| x86-64 O-LLVM | `8570ef9` (standard C prototypes) | **181** of 1,345 | **86.5%** | **687** | 1,132 |

The x86-64 rows use the ground truth as fixed in `c1590df` (it now
follows jump tables and treats a load through an unknown pointer as
unknown; before, 62 x86-64 branches that look exactly like the
obfuscator's were labelled clean). The fix changes no ARM64 or Pluto
count above.

Branches of the program itself (clean) that the tool patched: 15 in the
ARM64 O-LLVM build, 10 in the Pluto build and 5 in the x86-64 O-LLVM
build, the same in every version above. Each is sound like every patch (a
proven constant or two equivalent sides), but not the obfuscator's. On
the plain builds the tool patches the same 14 (ARM64) and 10 (x86-64)
branches in every version, all checked by hand.

Times for `8570ef9` on one core of a 2.3 GHz Xeon: 685 s for the ARM64
O-LLVM build and 1,177 s for x86-64; 682 s for Pluto while other runs
shared the machine's four cores. (Earlier versions: 654 s and 515 s on
one core of a 2.1 GHz Xeon.)

What keeps the branches that are left:

- ARM64 O-LLVM, 1: the computation writes x1, which reaches a return,
  where it may be part of the return value.
- ARM64 Pluto, 9: the other side does more than write registers (a
  store, a call, a load that may fault, or more than 16 instructions), or
  a register it writes is read later.
- x86-64 O-LLVM, 181. The compiler puts the junk computation mostly in
  ecx, edx, esi and eax, registers that the System V ABI passes to
  callees (rcx, rdx, rsi, al) or returns (rax, rdx); on ARM64 it uses
  w8-w15, and only x8 of those is passed. Counted on the `8570ef9`
  output with a diagnostic script (not in the repository) that asks the
  fold why each side failed:
  - 54: the next call goes through a function pointer (cJSON's
    allocator hooks, inside `cJSON_New_Item` and elsewhere), which may
    read rcx and al;
  - 37: rax or rdx reaches a return of an exported function, whose return
    type the binary does not show;
  - 21: another call may read a written register (mostly argument
    registers at PLT calls to cJSON's own exported functions);
  - 17: a written register is read after the sides meet, often by a
    partial write such as `setb cl`, which keeps the rest of rcx;
  - 51: neither side is only register writes. In the ones examined, a
    predicate's value (or its `y < 10` half) was spilled to a stack slot
    and loaded again, so the other half was not proven either: the
    provers forget stores;
  - 1 not classified.

Next: track stack slots in the propagation prover. That is sound only
where no store through an unknown pointer, and no callee, can write the
slot, which needs the frame's address not to escape. TODO: decide how to
prove that from the binary.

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
to. `tests/fixtures/native/cases/fold.S` (and `fold_x86_64.S` since the
x86-64 port) has a `keep_*` case for each of these rules; each one fails
if its rule is removed from the code, which [mutate.py](mutate.py)
checks by removing the rules one at a time.

## Reproduce

```sh
pip install -e '.[native]'
python3 experiments/native_bcf/groundtruth.py tests/fixtures/native/cjson/libcjson.bcf.so
deoptfuscator deobfuscate-so tests/fixtures/native/cjson/libcjson.bcf.so -o /tmp/out.so
python3 experiments/native_bcf/evaluate.py \
    tests/fixtures/native/cjson/libcjson.bcf.so /tmp/out.so /tmp/out.report.json
```

For x86-64, use `tests/fixtures/native/cjson/x86_64/libcjson.bcf.so`.
The mutation tests of the fold's rules (`mutate.py`) run on both
`libfold.so` fixtures in a few minutes.

The Pluto and Hikari builds are not fixtures yet. Build the plugins from
the same checkout as `scripts/make_native_fixtures.sh` does, add
`-include queue` for Pluto, and use the policies in the table above.
