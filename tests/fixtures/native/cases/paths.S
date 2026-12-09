// Paths that start from the propagated values (src/deopt/native/paths.py):
// a branch decided by a value computed before a loop (which only the
// propagation prover carries) together with the guard of an earlier branch
// (which only a path keeps). Obfuscator-LLVM's substitution turns the or of
// its predicate, y < 10 || x * (x - 1) % 2 == 0, into
// (a & b) | (a ^ b), tested one after the other: the second test is
// constant only on the way where the first one failed.
//
// The opaque_* functions have one branch each that must be patched (never
// taken). The keep_* functions must keep every branch
// (tests/test_native.py). Written in assembly so that the compiler cannot
// fold the and and the xor back into an or.
//
// Built into cases/libpaths.so; paths_x86_64.S has the same cases for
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

// w9 = x * ~x & 1 (always 0: x * ~x is minus x * (x + 1)), w8 = y, then a
// loop of w0 rounds that changes neither. The O-LLVM builds of cJSON
// compute the x half of the predicate this way.
        .macro predicate
        adrp    x10, hx
        ldr     w9, [x10, :lo12:hx]
        adrp    x10, hy
        ldr     w8, [x10, :lo12:hy]
        mvn     w10, w9
        mul     w9, w9, w10
        and     w9, w9, #1
        mov     w11, w0
1:      subs    w11, w11, #1
        b.gt    1b
        .endm

// w12 = a = (y < 10), w14 = a & b, w13 = !b, where b = (w9 == 0).
        .macro halves
        cmp     w8, #10
        cset    w12, lt
        cmp     w9, #0
        csel    w14, wzr, w12, ne
        cset    w13, ne
        .endm

// The two tests, as the compiler emits them: when a & b fails, a ^ !b is
// 0 because a is 0 (the failed guard) and !b is 0 (carried in).
func opaque_paths_sub_or
        predicate
        halves
        tbnz    w14, #0, 2f         // y < 10: depends on y
        eor     w12, w12, w13
        cbnz    w12, 3f             // never taken
2:      mov     w0, #1
        ret
3:      mov     w0, #2              // never
        ret
endfunc opaque_paths_sub_or

// The loop changes w9: b is no longer known after it.
func keep_paths_changed_in_loop
        adrp    x10, hx
        ldr     w9, [x10, :lo12:hx]
        adrp    x10, hy
        ldr     w8, [x10, :lo12:hy]
        mvn     w10, w9
        mul     w9, w9, w10
        and     w9, w9, #1
        mov     w11, w0
1:      add     w9, w9, w11
        subs    w11, w11, #1
        b.gt    1b
        halves
        tbnz    w14, #0, 2f
        eor     w12, w12, w13
        cbnz    w12, 3f             // taken if the sum is odd and y >= 10
2:      mov     w0, #1
        ret
3:      mov     w0, #2
        ret
endfunc keep_paths_changed_in_loop

// A second way into the second test skips the first: on it, a may be 1.
func keep_paths_guard_on_one_way
        predicate
        halves
        cbz     w1, 4f
        tbnz    w14, #0, 2f
4:      eor     w12, w12, w13
        cbnz    w12, 3f             // taken if w1 is 0 and y < 10
2:      mov     w0, #1
        ret
3:      mov     w0, #2
        ret
endfunc keep_paths_guard_on_one_way

// Paths read the frame's slots as the propagation does (stack.py): what
// the propagation carried to the path's first block, then the path's own
// stores. The first test leaves w0 < 10 on its way, and the flag is kept in
// the frame (as an -O0 build keeps every value): the second test, after a
// load, is constant on the one way into it, which only a path that stored
// the flag knows.
func opaque_paths_frame_slot
        sub     sp, sp, #16
        cmp     w0, #10
        cset    w9, lt
        str     w9, [sp, #8]
        b.ge    1f
        ldr     w10, [sp, #8]
        cbz     w10, 2f             // never taken: w0 < 10 here
1:      mov     w0, #1
        add     sp, sp, #16
        ret
2:      mov     w0, #2              // never
        add     sp, sp, #16
        ret
endfunc opaque_paths_frame_slot

// A store on the path writes the slot: the load returns w0, not the 0 the
// propagation carried in.
func keep_paths_slot_stored
        sub     sp, sp, #16
        str     wzr, [sp, #8]
        cbz     w1, 1f
1:      str     w0, [sp, #8]
        ldr     w9, [sp, #8]
        cbnz    w9, 2f              // taken if w0 is not 0
        mov     w0, #1
        add     sp, sp, #16
        ret
2:      mov     w0, #2
        add     sp, sp, #16
        ret
endfunc keep_paths_slot_stored

// The callee may write its stack arguments, at the caller's stack pointer:
// no slot is known after a call on the path.
func keep_paths_call_slot
        stp     x29, x30, [sp, #-32]!
        str     wzr, [sp]
        bl      paths_sink
        ldr     w9, [sp]
        cbnz    w9, 2f              // taken if the callee wrote it
        mov     w0, #1
        ldp     x29, x30, [sp], #32
        ret
2:      mov     w0, #2
        ldp     x29, x30, [sp], #32
        ret
endfunc keep_paths_call_slot

// The frame's address goes to the callee, which may keep it: after the
// call, the frame may change between two loads (another thread).
func keep_paths_call_escape
        stp     x29, x30, [sp, #-32]!
        add     x0, sp, #16
        bl      paths_sink
        ldr     w9, [sp, #16]
        ldr     w10, [sp, #16]
        cmp     w9, w10
        b.ne    2f                  // taken if it changed in between
        mov     w0, #1
        ldp     x29, x30, [sp], #32
        ret
2:      mov     w0, #2
        ldp     x29, x30, [sp], #32
        ret
endfunc keep_paths_call_escape

// Below the stack pointer a signal handler may write at any time.
func keep_paths_below_sp
        mov     w9, #7
        cbz     w1, 1f
1:      str     w9, [sp, #-16]
        ldr     w10, [sp, #-16]
        cmp     w10, #7
        b.ne    2f                  // taken if a handler wrote it
        mov     w0, #1
        ret
2:      mov     w0, #2
        ret
endfunc keep_paths_below_sp

func paths_sink
        ret
endfunc paths_sink

        .bss
// Not exported, so their addresses are constant offsets from the code.
        .hidden hx
        .type   hx, %object
        .size   hx, 4
        .p2align 2
hx:     .zero   4

        .hidden hy
        .type   hy, %object
        .size   hy, 4
        .p2align 2
hy:     .zero   4

        .section .note.GNU-stack, "", %progbits
