// Jumps into a dispatcher (src/deopt/native/deflat.py): the jump at the
// end of a block is retargeted past the dispatcher when the values at
// that block decide each branch of the dispatcher, the dispatcher's code
// on the way only writes registers, cannot fault, and what it writes is
// dead where the jump then goes.
//
// Every dispatcher here tests a state in w9 that differs between the ways
// into it, so none of its branches is constant: only the jumps into it
// can change. Each opaque_* function has the jumps the comments mark as
// threaded, and only those. No jump of a keep_* function may be threaded
// (tests/test_native.py); each one fails without one rule of deflat.py
// (experiments/native_bcf/mutate.py).
//
// Built into cases/libdeflat.so; deflat_x86_64.S has the cases for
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

// The dispatcher: state 1 goes to 7b, state 2 to 8b, any other returns.
        .macro dispatch
9:      cmp     w9, #1
        b.eq    7b
        cmp     w9, #2
        b.eq    8b
        ret
        .endm

// Flattened: three states in a register, each case stores and sets the
// next one.
func opaque_flat
        mov     w9, #1
        b       9f                  // threaded to 7f
7:      str     w0, [x1]
        mov     w9, #2
        b       9f                  // threaded to 8f
8:      str     w0, [x1, #4]
        mov     w9, #3
        b       9f                  // threaded to the ret
        dispatch
endfunc opaque_flat

// The state in a stack slot, which the dispatcher loads.
func opaque_flat_slot
        sub     sp, sp, #16
        mov     w8, #1
        str     w8, [sp, #12]
        b       1f                  // threaded to 7f
7:      str     w0, [x1]
        mov     w8, #2
        str     w8, [sp, #12]
        b       1f                  // threaded to 8f
8:      str     w0, [x1, #4]
        mov     w8, #3
        str     w8, [sp, #12]
        b       1f                  // threaded to 2f
1:      ldr     w9, [sp, #12]
        cmp     w9, #1
        b.eq    7b
        cmp     w9, #2
        b.eq    8b
2:      add     sp, sp, #16
        ret
endfunc opaque_flat_slot

// The next state chosen by a select whose condition is constant (the
// bogus control flow of a flattened function, x * (x + 1) is even): the
// select is patched into a move first, and the jump is threaded on the
// patched code.
func opaque_flat_select
        add     w12, w0, #1
        mul     w12, w0, w12
        tst     w12, #1
        mov     w10, #1
        mov     w11, #2
        csel    w9, w10, w11, eq    // mov w9, w10
        b       9f                  // threaded to 7f
7:      str     w0, [x1]
        mov     w9, #2
        b       9f                  // threaded to 8f
8:      str     w0, [x1, #4]
        mov     w9, #3
        b       9f                  // threaded to the ret
        dispatch
endfunc opaque_flat_select

// A real condition chooses the next state (flattening turns a branch
// into a select of the state): the select and the jump after it become
// a conditional branch to one case and a jump to the other.
func opaque_flat_cond
        mov     w9, #1
        b       9f                  // threaded to 7f
7:      str     w0, [x1]
        cmp     w0, #5
        mov     w10, #2
        mov     w11, #3
        csel    w9, w10, w11, lt    // b.lt 8f, then b to the ret
        b       9f
8:      str     w0, [x1, #4]
        mov     w9, #3
        b       9f                  // threaded to the ret
        dispatch
endfunc opaque_flat_cond

// A select in a tail two cases share (compilers merge blocks that end
// alike): its block is entered with two states. Each case's jump and the
// instruction before it become a conditional branch on the select's
// condition (the flags of the case's cmp, which nothing changes on the
// way) and a jump.
func opaque_flat_tail
        mov     w9, #1
        b       9f                  // threaded to 7f
7:      str     w0, [x1]
        cmp     w0, #5
        mov     w10, #2
        mov     w11, #3
        b       6f                  // with the mov: b.lt 8f, b to the ret
8:      str     w0, [x1, #4]
        cmp     w0, #9
        mov     w10, #3
        mov     w11, #1
        b       6f                  // with the mov: b.lt to the ret, b 7b
6:      csel    w9, w10, w11, lt
        b       9f
        dispatch
endfunc opaque_flat_tail

// The tail select reads the flags of the second cmp, not those of the
// first: a branch before the second cmp would test the wrong ones. (In
// the second way in, the cmp is right before the jump, so the flags
// before it are unknown: no tail of either block can be replaced, in
// this function and in the three after it. The state is 1 or 3 on one
// way, 2 or 3 on the other, so no branch of the dispatcher is constant.)
func keep_thread_tail_flags
        cbz     w2, 1f
        mov     w10, #1
        mov     w11, #3
        cmp     w0, #5
        cmp     w0, #7
        b       6f
1:      mov     w10, #2
        mov     w11, #3
        cmp     w0, #3
        b       6f
7:      str     w0, [x1]
        ret
8:      str     w0, [x1, #4]
        ret
6:      csel    w9, w10, w11, lt
        b       9f
        dispatch
endfunc keep_thread_tail_flags

// The tail to replace writes w12, which case 1 reads.
func keep_thread_tail_live
        cbz     w2, 1f
        mov     w10, #1
        mov     w11, #3
        cmp     w0, #5
        mov     w12, #7
        b       6f
1:      mov     w10, #2
        mov     w11, #3
        mov     w12, #8
        cmp     w0, #3
        b       6f
7:      str     w12, [x1]
        ret
8:      str     w0, [x1, #4]
        ret
6:      csel    w9, w10, w11, lt
        b       9f
        dispatch
endfunc keep_thread_tail_live

// The tail to replace stores.
func keep_thread_tail_store
        cbz     w2, 1f
        mov     w10, #1
        mov     w11, #3
        cmp     w0, #5
        str     w0, [x1, #8]
        b       6f
1:      mov     w10, #2
        mov     w11, #3
        cmp     w0, #3
        b       6f
7:      str     w0, [x1]
        ret
8:      str     w0, [x1, #4]
        ret
6:      csel    w9, w10, w11, lt
        b       9f
        dispatch
endfunc keep_thread_tail_store

// The tail to replace loads from an argument (it may fault).
func keep_thread_tail_load
        cbz     w2, 1f
        mov     w10, #1
        mov     w11, #3
        cmp     w0, #5
        ldr     w12, [x3]
        b       6f
1:      mov     w10, #2
        mov     w11, #3
        cmp     w0, #3
        b       6f
7:      str     w0, [x1]
        ret
8:      str     w0, [x1, #4]
        ret
6:      csel    w9, w10, w11, lt
        b       9f
        dispatch
endfunc keep_thread_tail_load

// As opaque_flat_cond, but the case the select leads to reads the state
// it chose: the select stays.
func keep_thread_select_live
        str     w0, [x1]
        cmp     w0, #5
        mov     w10, #2
        mov     w11, #3
        csel    w9, w10, w11, lt
        b       9f
8:      str     w9, [x1, #4]
        ret
9:      cmp     w9, #2
        b.eq    8b
        ret
endfunc keep_thread_select_live

// The state is the argument: every branch of the dispatcher can go both
// ways after the jump.
func keep_thread_undecided
        mov     w9, w0
        b       9f
7:      str     w0, [x1]
        ret
8:      str     w0, [x1, #4]
        ret
        dispatch
endfunc keep_thread_undecided

// A store on the way: it is not skipped.
func keep_thread_store
        mov     w9, #1
        b       1f
2:      mov     w9, #2
        b       1f
1:      str     w9, [x1]
        cmp     w9, #1
        b.eq    3f
        ret
3:      mov     w0, #1
        b       2b
endfunc keep_thread_store

// A memory barrier on the way: it only orders memory, but it is not
// skipped either (only instructions known to write registers alone are).
func keep_thread_barrier
        mov     w9, #1
        b       1f
2:      mov     w9, #2
        b       1f
1:      dmb     ish
        cmp     w9, #1
        b.eq    3f
        ret
3:      str     w0, [x1]
        b       2b
endfunc keep_thread_barrier

// A load from an argument on the way: it may fault, and w10 is dead
// after it.
func keep_thread_load
        mov     w9, #1
        b       1f
2:      mov     w9, #2
        b       1f
1:      ldr     w10, [x0]
        cmp     w9, #1
        b.eq    3f
        ret
3:      str     w0, [x1]
        b       2b
endfunc keep_thread_load

// A load from a constant address outside the file.
func keep_thread_load_constant
        mov     w9, #1
        b       1f
2:      mov     w9, #2
        b       1f
1:      mov     x10, #16
        ldr     w10, [x10]
        cmp     w9, #1
        b.eq    3f
        ret
3:      str     w0, [x1]
        b       2b
endfunc keep_thread_load_constant

// A load below the stack pointer, in memory no function has made its
// frame.
func keep_thread_load_below_sp
        mov     w9, #1
        b       1f
2:      mov     w9, #2
        b       1f
1:      ldur    w10, [sp, #-16]
        cmp     w9, #1
        b.eq    3f
        ret
3:      str     w0, [x1]
        b       2b
endfunc keep_thread_load_below_sp

// A load far above the stack pointer at the function's start, past what
// the stack may hold.
func keep_thread_load_above
        mov     w9, #1
        b       1f
2:      mov     w9, #2
        b       1f
1:      mov     x10, sp
        add     x10, x10, #0x100, lsl #12
        ldr     w10, [x10]
        cmp     w9, #1
        b.eq    3f
        ret
3:      str     w0, [x1]
        b       2b
endfunc keep_thread_load_above

// The dispatcher writes w0, which the case it leads to reads (state 1)
// and the function returns (state 2).
func keep_thread_live
        cbz     w2, 1f
        mov     w9, #1
        b       9f
1:      mov     w9, #2
        b       9f
9:      mov     w0, #7
        cmp     w9, #1
        b.eq    7f
        ret
7:      add     w0, w0, #1
        ret
endfunc keep_thread_live

// A jump whose targets are not known may enter the block of the jump
// below at the jump itself, with any state.
func keep_thread_unknown_jump
        cbz     w0, 1f
        br      x2
1:      mov     w9, #1
        b       9f
7:      str     w0, [x1]
        mov     w9, #2
        b       9f
8:      str     w0, [x1, #4]
        mov     w9, #3
        b       9f
        dispatch
endfunc keep_thread_unknown_jump
