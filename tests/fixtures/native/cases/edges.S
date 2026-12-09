// Exits that no execution takes (src/deopt/native/propagate.py): the
// propagation prover passes no values along an exit whose guard is false
// for the values at its block's entry, as conditional constant
// propagation does. A block that only such an exit enters then gets no
// values, and its values reach nothing. The block runs again when its
// entry changes, and its exits are looked at again.
//
// The opaque_* function has one branch that must be patched (never
// taken): the values of the block it alone enters would make it look
// taken. The keep_* functions must keep every branch, and have no jump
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
