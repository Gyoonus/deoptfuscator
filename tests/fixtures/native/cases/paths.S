// Paths that start from the propagated values (src/deopt/native/paths.py):
// a branch decided by a value computed before a loop (which only the
// propagation prover carries) together with the guard of an earlier branch
// (which only a path keeps). Obfuscator-LLVM's substitution turns the or of
// its predicate, y < 10 || x * (x - 1) % 2 == 0, into
// (a & b) | (a ^ b), tested one after the other: the second test is
// constant only on the way where the first one failed.
//
// The opaque_* function has one branch that must be patched (never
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
