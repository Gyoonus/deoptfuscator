// Solver queries out of time (src/deopt/native/common.py, SOLVER_TIMEOUT):
// a query that does not end in time proves nothing. A side of a branch or
// select may run, a condition may hold (may_hold), and the values of an
// expression are not known (solutions).
//
// Each function compares x * y (two 32-bit arguments, a 64-bit product)
// with N = 2147483629 * 2147483587, the product of two primes: only those
// two (in either order) make it equal, and the solver would have to
// factor N to find them, which it does not do in its time. Each branch
// and select must be kept (tests/test_native.py);
// experiments/native_bcf/mutate.py (timeout-proves) shows that a query out
// of time taken to be unsatisfiable patches them.
//
// Built into cases/libtimeout.so; timeout_x86_64.S has the same cases for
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

        .macro product                  // x8 = x * y, x9 = N
        umull   x8, w0, w1
        movz    x9, #0x3fff, lsl #48
        movk    x9, #0xffd8, lsl #32
        movk    x9, #0x0487
        .endm

func keep_timeout_branch
        product
        cmp     x8, x9
        b.ne    1f                      // not taken for the factors of N
        mov     w0, #1
        ret
1:      mov     w0, wzr
        ret
endfunc keep_timeout_branch

func keep_timeout_select
        product
        cmp     x8, x9
        cset    w0, eq                  // 1 for the factors of N
        ret
endfunc keep_timeout_select
