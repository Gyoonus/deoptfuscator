// Conditional selects whose condition is constant (Arm64.select in
// src/deopt/native/arch.py, and bcf.py): csel, csinc, csinv, csneg and
// their aliases (cset, cinc, csetm, cinv, cneg). Obfuscator-LLVM's
// flattening turns a conditional branch into a select of the next state,
// so a bogus-control-flow predicate then ends in a select, not in a
// branch.
//
// Every select of an opaque_* function must be patched into the
// instruction it always is; the comment gives it. Every select of a
// keep_* function depends on an input on some way in and must be kept
// (tests/test_native.py, which also checks each patched instruction
// against the select with VEX).
//
// Built into cases/libselect.so; select_x86_64.S has the cases for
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

// Flags for which eq always holds and ne never does.
        .macro equal
        mov     w8, #3
        cmp     w8, #3
        .endm

func opaque_select_csel
        equal
        csel    w0, w1, w2, eq      // mov w0, w1
        csel    x3, x4, x5, ne      // mov x3, x5
        csel    w6, wzr, w2, eq     // mov w6, wzr
        csel    x7, x4, xzr, ne     // mov x7, xzr
        ret
endfunc opaque_select_csel

func opaque_select_csinc
        equal
        csinc   w0, w1, w2, ne      // add w0, w2, #1
        csinc   x3, x4, x5, eq      // mov x3, x4
        cset    w6, eq              // csinc w6, wzr, wzr, ne: mov w6, #1
        cset    x7, ne              // csinc x7, xzr, xzr, eq: mov x7, xzr
        cinc    x9, x10, eq         // csinc x9, x10, x10, ne: add x9, x10, #1
        ret
endfunc opaque_select_csinc

func opaque_select_csinv
        equal
        csinv   w0, w1, w2, ne      // mvn w0, w2
        csinv   x3, x4, x5, eq      // mov x3, x4
        csetm   x6, eq              // csinv x6, xzr, xzr, ne: mvn x6, xzr
        cinv    w7, w9, ne          // csinv w7, w9, w9, eq: mov w7, w9
        ret
endfunc opaque_select_csinv

func opaque_select_csneg
        equal
        csneg   w0, w1, w2, ne      // neg w0, w2
        csneg   x3, x4, x5, eq      // mov x3, x4
        cneg    x6, x7, eq          // csneg x6, x7, x7, ne: neg x6, x7
        ret
endfunc opaque_select_csneg

// The destination is also an operand.
func opaque_select_in_place
        equal
        csel    w0, w0, w1, ne      // mov w0, w1
        csinc   w2, w3, w2, ne      // add w2, w2, #1
        csneg   x4, x4, x4, ne      // neg x4, x4
        ret
endfunc opaque_select_in_place

// Obfuscator-LLVM's predicate, y < 10 || x * (x - 1) % 2 == 0, as its
// flattening leaves it: the select of the next state.
func opaque_select_bcf
        adrp    x10, sx
        ldr     w9, [x10, :lo12:sx]
        adrp    x10, sy
        ldr     w8, [x10, :lo12:sy]
        sub     w10, w9, #1
        mul     w9, w9, w10
        tst     w9, #1
        cset    w9, eq
        cmp     w8, #10
        cset    w8, lt
        orr     w8, w8, w9
        mov     w11, #0x5a1c
        mov     w12, #0x77e3
        tst     w8, #1
        csel    w0, w11, w12, ne    // mov w0, w11
        ret
endfunc opaque_select_bcf

// Constant on each way in, with other values of w8 and w9 but the same
// sum: only the paths show it (the sets at 2, w8 in {2, 4} and w9 in
// {5, 3}, allow a sum of 5 or 9; propagate.py).
func opaque_select_paths
        cbz     w0, 1f
        mov     w8, #2
        mov     w9, #5
        b       2f
1:      mov     w8, #4
        mov     w9, #3
2:      add     w8, w8, w9
        cmp     w8, #7
        csel    w0, w1, w2, eq      // mov w0, w1
        ret
endfunc opaque_select_paths

func keep_select_input
        cmp     w0, #3
        csel    w0, w1, w2, eq
        cset    w3, lt
        csinc   x4, x5, x6, hi
        csinv   w7, w1, w2, mi
        csneg   x9, x5, x6, ge
        ret
endfunc keep_select_input

// Constant on one way in, an input on the other.
func keep_select_one_way
        cbz     w0, 1f
        mov     w8, #2
        b       2f
1:      mov     w8, w3
2:      tst     w8, #1
        csel    w0, w1, w2, eq
        ret
endfunc keep_select_one_way

// The flags are a callee's.
func keep_select_after_call
        stp     x29, x30, [sp, #-16]!
        mov     w8, #3
        cmp     w8, #3
        bl      select_callee
        csel    w0, w1, w2, eq
        ldp     x29, x30, [sp], #16
        ret
endfunc keep_select_after_call

func select_callee
        cmp     w0, #7
        ret
endfunc select_callee

// A jump through a table in .data, which the program may change: it may
// go to any instruction here, and at .Lsmid the flags are an input's. The
// block that starts at .Ls0 decides its select by itself, but it can be
// entered in its middle. The first branch is a way into that block that
// angr sees: after the jump, which it does not resolve, it started a
// block at the second instruction of .Ls0, not at the first (angr
// 10.0.8; TODO: why).
func keep_select_after_jump
        cbz     w4, .Ls0
        and     w9, w0, #1
        adrp    x12, stabw
        add     x12, x12, :lo12:stabw
        adr     x10, .Ls0
        ldrh    w11, [x12, x9, lsl #1]
        add     x10, x10, x11, lsl #2
        cmp     w1, #7
        br      x10
.Ls0:   mov     w8, #3
        cmp     w8, #3
.Lsmid: csel    w0, w2, w3, eq
        ret
endfunc keep_select_after_jump

        .data
        .p2align 1
stabw:  .hword  (.Ls0 - .Ls0) / 4
        .hword  (.Ls0 - .Ls0) / 4

        .bss
// Not exported, so their addresses are constant offsets from the code.
        .hidden sx
        .type   sx, %object
        .size   sx, 4
        .p2align 2
sx:     .zero   4

        .hidden sy
        .type   sy, %object
        .size   sy, 4
        .p2align 2
sy:     .zero   4

        .section .note.GNU-stack, "", %progbits
