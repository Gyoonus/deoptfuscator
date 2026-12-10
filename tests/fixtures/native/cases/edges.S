// Exits that no execution takes (src/deopt/native/propagate.py): the
// propagation prover passes no values along an exit whose guard is false
// for the values at its block's entry, as conditional constant
// propagation does. A block that only such an exit enters then gets no
// values, and its values reach nothing. The block runs again when its
// entry changes, and its exits are looked at again. The *_set_* cases
// are of the sets of values a register may have at a block's entry: the
// union of those of its ways in, each narrowed by the guard of its exit.
//
// The opaque_* functions have one branch each that must be patched (never
// taken): in opaque_edges_loop the values of the block it alone enters
// would make it look taken; in opaque_set_loop only a set decides it; in
// opaque_rom_same, only that two loads of a slot of the GOT read one
// value (jumps.StaticMemory.fixed: the slot is in the part made
// read-only after relocation, PT_GNU_RELRO).
// The keep_* functions must keep every branch, and have no jump
// threaded (tests/test_native.py); experiments/native_bcf/mutate.py shows
// that each is needed. A store through an argument (x1) keeps a jump from
// being threaded past the block it is in (deflat.py), which would also
// leave the loop with one way in.
//
// Built into cases/libedges.so; edges_x86_64.S has the same cases for
// x86-64.

        .text

        .macro func name
        .globl \name
        .type \name, %function
        .p2align 2
\name:
        .endm

        .macro endfunc name
        .size \name, . - \name
        .endm

// As in a flattened function whose dispatcher only the way in still
// enters, with a state that decides it: the case that would set the other
// state is reached only from there.
func opaque_edges_loop
        mov     w8, #1
1:      str     w8, [x1]
        cmp     w8, #1
        b.ne    2f              // never taken: only 2f sets w8 to 2
        mov     w0, #3
        ret
2:      mov     w8, #2
        b       1b
endfunc opaque_edges_loop

// The exit to 3f is not taken the first time the block at 1 runs (w8 is
// 1 on the way in), but 2f, which the branch on w0 enters, comes back with
// w0 + 2, which is 2 there: the block runs again, and the exit may be
// taken then. Only an exit whose guard is false is left out: the ones on
// w0 may go either way (mutation edges-unsure). (The entry falls into
// the block at 1 and forks on w0, as the code does: cbz w0 to the return
// of 4, b to that of 3; checked by hand in tests/test_native.py, THREADS.)
func keep_edges_late
        mov     w8, #1
        mov     w9, w0
1:      cmp     w8, #1
        b.ne    3f              // taken after 2f
        cbz     w9, 2f          // w0: either way
        mov     w0, #3
        ret
2:      add     w8, w9, #2
        b       1b
3:      mov     w0, #4
        ret
endfunc keep_edges_late

// A branch to the instruction after it, never taken (w9 is 1): the block's
// other exit goes there too, with w8 = w0, so 1 is entered with w0 as well
// as with the 5 of 3f (mutation edges-same-target). The branch is not one
// to patch: both of its sides are the same.
func keep_edges_same_target
        cbz     w0, 3f
        mov     w8, w0
        mov     w9, #1
        cmp     w9, #2
        b.eq    1f              // never taken, and goes on to 1 anyway
1:      str     w8, [x1]
        cmp     w8, #5
        b.eq    2f              // w0 or 5
        mov     w0, #1
        ret
2:      mov     w0, #0
        ret
3:      mov     w8, #5
        b       1b
endfunc keep_edges_same_target

// Sets of values (propagate.py): at a block's entry a register may have a
// set of values, at most VALUES, the union of those of its ways in. Here
// w8 is 1 or 2 at 1 (the loop swaps them), and never 3: only the set
// shows it, the constants of the two ways differ.
func opaque_set_loop
        mov     w8, #1
1:      str     w8, [x1]
        cmp     w8, #3
        b.eq    3f              // never taken: w8 is 1 or 2
        ldr     w9, [x1, #4]
        cbz     w9, 2f
        eor     w8, w8, #3      // 1 to 2, 2 to 1
        b       1b
2:      mov     w0, #3
        ret
3:      mov     w0, #4
        ret
endfunc opaque_set_loop

// The set at 1 is the union of its two ways', 1 and 2, not the latest's
// (mutation set-latest).
func keep_set_union
        mov     w8, #1
        cbz     w0, 1f
        mov     w8, #2
1:      str     w8, [x1]
        cmp     w8, #1
        b.eq    2f              // w8 is 1 or 2
        mov     w0, #3
        ret
2:      mov     w0, #4
        ret
endfunc keep_set_union

// w8 takes 20 values at 1 (0 to 19): more than a set holds, so it has
// none, not the 16 smallest (mutation set-truncate).
func keep_set_bound
        mov     w8, #0
1:      str     w8, [x1]
        cmp     w8, #18
        b.ne    2f              // not taken in the 19th round
        str     w0, [x1, #4]
2:      add     w8, w8, #1
        cmp     w8, #20
        b.lo    1b
        mov     w0, #3
        ret
endfunc keep_set_bound

// 1 is entered first with w8 = 1, then from 2 with what x1 points to: a
// way whose values are not listed leaves no set (mutation set-unknown).
func keep_set_unknown
        mov     w8, #1
        cbnz    w0, 2f
1:      str     w8, [x1]
        cmp     w8, #1
        b.eq    3f              // w8 is 1, or what x1 points to
        mov     w0, #3
        ret
2:      ldr     w8, [x1, #4]
        b       1b
3:      mov     w0, #4
        ret
endfunc keep_set_unknown

// A branch to the instruction after it: both exits of the block at 1 go
// to 2, so 2 is entered with each of w8's values, under either guard, not
// only one's (mutation set-one-guard: under the last exit's, w8 != 2,
// only 1, which 1 also passes on when it first runs, with w8 = 1). The
// path prover takes the edge from 1 to 2 the same way: under either
// guard, not only one exit's (mutation paths-one-exit).
func keep_set_both_exits
        mov     w8, #1
        cbz     w0, 1f
        mov     w8, #2
1:      str     w8, [x1]
        cmp     w8, #2
        b.eq    2f              // to the next instruction
2:      str     w8, [x1, #4]
        cmp     w8, #1
        b.eq    3f              // w8 is 1 or 2
        mov     w0, #3
        ret
3:      mov     w0, #4
        ret
endfunc keep_set_both_exits

// The flags are live across the merge at 2: Z is clear after the cmp,
// set after the ands. The merge rebuilds the flags' thunk (cc_op, cc_dep1,
// ...) as a copy of an unknown word, which the values of the ways do not
// describe, so its registers have no set (mutation thunk-sets: the set of
// cc_dep1 there, 5 or 0, would clear Z).
func keep_set_flags
        mov     w8, #5
        cbz     w0, 1f
        cmp     w8, #3          // Z clear
        b       2f
1:      ands    w8, w8, wzr     // Z set
        b       2f
2:      str     w0, [x1]
        b.eq    3f              // Z from either way
        mov     w0, #3
        ret
3:      mov     w0, #4
        ret
endfunc keep_set_flags

// The *_rom_* cases: bytes the program cannot write hold one value while
// the code runs, so two loads of them read the same.
func opaque_rom_same
        adrp    x8, :got:ext_data
        ldr     x8, [x8, :got_lo12:ext_data]
        str     w8, [x1]
        adrp    x9, :got:ext_data
        ldr     x9, [x9, :got_lo12:ext_data]
        cmp     x8, x9
        b.ne    1f              // never taken
        mov     w0, #3
        ret
1:      mov     w0, #4
        ret
endfunc opaque_rom_same

// Two slots of the GOT: two symbols may be one object.
func keep_rom_other
        adrp    x8, :got:ext_data
        ldr     x8, [x8, :got_lo12:ext_data]
        str     w8, [x1]
        adrp    x9, :got:ext_other
        ldr     x9, [x9, :got_lo12:ext_other]
        cmp     x8, x9
        b.ne    1f
        mov     w0, #3
        ret
1:      mov     w0, #4
        ret
endfunc keep_rom_other

// A pointer in data the program may write (another thread, between the
// two loads).
func keep_rom_writable
        adrp    x8, rom_pointer
        ldr     x8, [x8, :lo12:rom_pointer]
        str     w8, [x1]
        adrp    x9, rom_pointer
        ldr     x9, [x9, :lo12:rom_pointer]
        cmp     x8, x9
        b.ne    1f
        mov     w0, #3
        ret
1:      mov     w0, #4
        ret
endfunc keep_rom_writable

        .data
        .p2align 3
rom_pointer:
        .quad   ext_data
