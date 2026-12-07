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
(AAPCS64 or the System V AMD64 ABI). It follows values through the
stack slots of a function's frame (stores and loads at a known offset from
the stack pointer at the function's start), but through no other memory:
any other load gives a value as tainted as its address.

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
| ARM64 O-LLVM | `8570ef9` (standard C prototypes) | 1 of 1,275 | 99.9% | 557 | 1,289 |
| ARM64 Pluto | dead-computation fold, before following local calls | 106 of 2,334 | 95.5% | 589 | 2,235 |
| ARM64 Pluto | `5a9b95f` (dead-computation fold) | 55 of 2,334 | 97.6% | 538 | 2,289 |
| ARM64 Pluto | `c5d9769` (x8 from the library's definition) | 22 of 2,334 | 99.1% | 505 | 2,324 |
| ARM64 Pluto | `8570ef9` (standard C prototypes) | 9 of 2,334 | 99.6% | 492 | 2,337 |
| x86-64 O-LLVM | `671ade5` (x86-64 port) | 185 of 1,345 | 86.2% | 691 | 1,125 |
| x86-64 O-LLVM | `8570ef9` (standard C prototypes) | 181 of 1,345 | 86.5% | 687 | 1,132 |

The x86-64 rows use the ground truth as fixed in `c1590df` (it now
follows jump tables and treats a load through an unknown pointer as
unknown; before, 62 x86-64 branches that look exactly like the
obfuscator's were labelled clean). The fix changes no ARM64 or Pluto
count above.

Since `6276158`, the ground truth also follows stack slots. It labels 18
more branches of the Pluto build as the obfuscator's, and 2 more of the
x86-64 build (none of the ARM64 O-LLVM build). With it:

| Build | Version | Tainted left | Removed | Branches after | Patched |
|---|---|---:|---:|---:|---:|
| ARM64 O-LLVM | `8570ef9` (standard C prototypes) | 1 of 1,275 | 99.9% | 557 | 1,289 |
| ARM64 O-LLVM | `f112565` (stack slots) | 1 of 1,275 | 99.9% | 557 | 1,289 |
| ARM64 O-LLVM | `fdf122b` (register bytes, flags) | **1** of 1,275 | **99.9%** | **557** | 1,289 |
| ARM64 Pluto | `8570ef9` (standard C prototypes) | 22 of 2,352 | 99.1% | 492 | 2,337 |
| ARM64 Pluto | `f112565` (stack slots) | 18 of 2,352 | 99.2% | 487 | 2,342 |
| ARM64 Pluto | `fdf122b` (register bytes, flags) | **18** of 2,352 | **99.2%** | **487** | 2,342 |
| x86-64 O-LLVM | `8570ef9` (standard C prototypes) | 183 of 1,347 | 86.4% | 687 | 1,132 |
| x86-64 O-LLVM | `f112565` (stack slots) | 179 of 1,347 | 86.7% | 683 | 1,136 |
| x86-64 O-LLVM | `fdf122b` (register bytes, flags) | **170** of 1,347 | **87.4%** | **674** | 1,145 |

Branches of the program itself (clean) that the tool patched: 15 in the
ARM64 O-LLVM build, 10 in the Pluto build and 5 in the x86-64 O-LLVM
build, the same in every version of the first table. With the ground
truth of `6276158`, the Pluto build has 5 (`8570ef9`) and 6 (`f112565`,
`fdf122b`).
Each is sound like every patch (a proven constant or two equivalent
sides). One of the 6 is the obfuscator's all the same, checked by hand:
0x650f4 in `parse_hex4`, whose predicate reads a global through a page
address (`adrp`) computed many blocks earlier. The ground truth carries
only the addresses of the obfuscator's globals across blocks, not page
addresses, so it loses the global (TODO: carry constants across blocks).
On the plain builds the tool patches the same 14 (ARM64) and 10 (x86-64)
branches in every version, all checked by hand.

`fdf122b` follows register bytes and the x86-64 flags in the fold's
liveness, and reads only al, not the rest of rax, at x86-64 calls (see
CHANGELOG). On x86-64 it removes 9 more of the obfuscator's branches: 3
where `setb` writes one byte of a register after the sides meet (rcx in
`cJSON_GetArrayItem`, twice, and r8 in `cJSON_InsertItemInArray`), 4
where `inc` or `dec` keeps CF after the sides meet (`minify_string`,
`parse_array`, `parse_object`, `print_object`), and 2 where a call to
`cJSON_Delete` could read only the upper bytes of rax (`parse_array`,
`parse_object`). 7 branches that the path prover proved before are now
folded first, hence 10 by paths instead of 17. The ARM64 builds get
exactly the same patches as with `f112565`, compared branch by branch:
ARM64 has no partial register writes and writes its flags whole (they
were run at `77e2f15`, which differs from `fdf122b` only in x86-64's
register sets).

Times for `fdf122b` on a 2.1 GHz Xeon (another machine): 904 s for the
ARM64 O-LLVM build, alone, and 1,576 s for x86-64 while two other runs
shared the four cores. The new liveness costs nothing measurable: under
cProfile on the ARM64 O-LLVM build, `fdf122b` and `f112565` take 1,630 s
and 1,623 s, and the fold's liveness about 4 s of either.

Times for `f112565` on a 2.3 GHz Xeon while other runs shared its four
cores: 662 s for the ARM64 O-LLVM build, 1,067 s for x86-64 and 507 s
for Pluto. For `8570ef9`, on one core of the same machine: 685 s and
1,177 s; 682 s for Pluto with other runs. (Earlier versions: 654 s and
515 s on one core of a 2.1 GHz Xeon.)

What keeps the branches that are left (`fdf122b`, ground truth of
`6276158`):

- ARM64 O-LLVM, 1: the computation writes x1, which reaches a return,
  where it may be part of the return value.
- ARM64 Pluto, 18. In 9, the other side does more than write registers
  (a store, a call, a load that may fault, or more than 16 instructions),
  or a register it writes is read later. In the other 9, the predicate's
  value went through a stack slot that the prover drops before the load:
  at a call (8, in `cJSON_Compare`, whose loops call `get_object_item`
  and `cJSON_Compare`: a diagnostic run that keeps slots across calls,
  unsound in general, proves all 8), or at a store into a local array at
  an index it does not know (1, in `parse_number`: the copy into
  `number_c_string`; that run does not prove it).
- x86-64 O-LLVM, 170. The compiler puts the junk computation mostly in
  ecx, edx, esi and eax, registers that the System V ABI passes to
  callees (rcx, rdx, rsi, al) or returns (rax, rdx); on ARM64 it uses
  w8-w15, and only x8 of those is passed. Counted with a diagnostic
  script (not in the repository) that asks the fold why each side
  failed:
  - 54: the next call goes through a function pointer (cJSON's
    allocator hooks, inside `cJSON_New_Item` and elsewhere), which may
    read rcx and al;
  - 37: rax or rdx reaches a return of an exported function, whose return
    type the binary does not show;
  - 23: another call may read a written register (mostly argument
    registers at PLT calls to cJSON's own exported functions). 2 of them
    were in the next group with `f112565`: `setb cl` writes the low byte
    of rcx after the sides meet, and the upper bytes reach a PLT call to
    `cJSON_DetachItemViaPointer` or `cJSON_ReplaceItemViaPointer`. Both
    take two arguments, but rcx is an argument register, and an
    interposing definition is assumed to match the library's only in
    reading al;
  - 6: rax, which the junk computation writes, is read after the sides
    meet (by `test` or `add`). Not checked by hand: the path that reads
    it may not run. With `f112565` this group had 17: the 9 removed
    above and the 2 now in the previous group;
  - 50: neither side is only register writes. In 42, one side or both
    runs another conditional branch before the sides meet (20 both). In
    the other 8, each side has a store, a load that may fault, another
    instruction that does more than write registers (such as `pop`), or
    more than 16 instructions.
  The first four groups hold the same branches as with `8570ef9`, but
  for the 9 that `fdf122b` removed and the 2 it moved. Of the 51 that
  `8570ef9` left in the last group, this file said that the ones examined
  had the predicate spilled to the stack; following stack slots removed
  only 4 (in `cJSON_ParseWithLengthOpts`), and the ground truth added 3.
  TODO: find what keeps the other half of those predicates.

Next:

- Keep stack slots across a call that takes no stack arguments: a call
  through the PLT to a standard C function with at most 8 (ARM64) or 6
  (x86-64) integer arguments, by its prototype (libc.py), or a call to
  one of the library's functions whose code reads and writes nothing
  above its own frame (through the PLT, if an interposing definition
  takes the same arguments, as assumed for x8 and al). 8 of the Pluto
  branches left need this.
- In the ground truth, carry constants across blocks (see 0x650f4
  above).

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
The mutation tests of the rules of the fold and of the stack slots
(`mutate.py`) run on the `libfold.so` and `libstack.so` fixtures of both
instruction sets in about 25 minutes (`f112565`, measured while other
runs shared the machine's four cores; 52 minutes for `fdf122b` while
three cJSON runs shared them).

The Pluto and Hikari builds are not fixtures yet. Build the plugins from
the same checkout as `scripts/make_native_fixtures.sh` does, add
`-include queue` for Pluto, and use the policies in the table above.
