// Indirect jumps that the path prover lists with one target or two
// (src/deopt/native/deflat.py, Threader.rewrite_indirect): the jump, and
// as few instructions before it as the room needs, become the
// instructions among them that are kept, moved up, then a jump to the
// target, or a conditional branch to one target and a jump to the other.
// The branch must hold exactly when the jump went to its target, the new
// code must make the stores the old one made, leave the same value in
// every register byte and flag live where it goes, and drop no load that
// may fault.
//
// Each opaque_* function has its jump rewritten. No jump of a keep_*
// function may be (tests/test_native.py); each one fails without one rule
// of the rewrite (experiments/native_bcf/mutate.py).
//
// The tables hold 32-bit offsets from their start, in read-only memory.
// Built into cases/libindirect.so; indirect_x86_64.S has the cases for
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

// Two targets, chosen by the flags of the cmp: the add is dropped (x10 is
// dead at both), mov w8, wzr is kept and moved up, then b.ne to the
// second target and b to the first.
func opaque_ind_cset
        cmp     w0, #1
        adrp    x9, itab_cset
        add     x9, x9, :lo12:itab_cset
        cset    w8, ne
        ldrsw   x10, [x9, w8, uxtw #2]
        add     x10, x9, x10
        mov     w8, wzr
        br      x10
.Lcs0:  add     w0, w8, #3
        ret
.Lcs1:  add     w0, w8, #4
        ret
endfunc opaque_ind_cset

// Two targets, chosen by bit 0 of w0 (bic gives 1 when it is clear): no
// flags say it, a tbz on w0 does.
func opaque_ind_bit
        adrp    x9, itab_bit
        add     x9, x9, :lo12:itab_bit
        mov     w10, #1
        bic     w10, w10, w0
        ldrsw   x10, [x9, w10, uxtw #2]
        add     x10, x9, x10
        br      x10
.Lbt0:  mov     w0, #1
        ret
.Lbt1:  mov     w0, #2
        ret
endfunc opaque_ind_bit

// One target: the index is a constant. The jump becomes b.
func opaque_ind_one
        adrp    x9, itab_one
        add     x9, x9, :lo12:itab_one
        mov     w8, #1
        ldrsw   x10, [x9, w8, uxtw #2]
        add     x10, x9, x10
        br      x10
.Lon0:  mov     w0, #1
        ret
.Lon1:  mov     w0, #2
        ret
endfunc opaque_ind_one

// The first target reads x10, the address the jump went to: the add that
// makes it cannot be dropped, and without its bytes there is no room for
// a branch and a jump.
func keep_thread_ind_live
        cmp     w0, #1
        adrp    x9, itab_live
        add     x9, x9, :lo12:itab_live
        cset    w8, ne
        ldrsw   x10, [x9, w8, uxtw #2]
        add     x10, x9, x10
        br      x10
.Llv0:  sub     x0, x10, x9
        ret
.Llv1:  mov     w0, #4
        ret
endfunc keep_thread_ind_live

// x11, stored, is made from the address the jump goes to: both adds stay
// (x10 and x11 are dead where it goes), and there is no room.
func keep_thread_ind_store
        cmp     w0, #1
        adrp    x9, itab_store
        add     x9, x9, :lo12:itab_store
        cset    w8, ne
        ldrsw   x10, [x9, w8, uxtw #2]
        add     x10, x9, x10
        add     x11, x10, #1
        str     x11, [x1]
        br      x10
.Lst0:  mov     w0, #3
        ret
.Lst1:  mov     w0, #4
        ret
endfunc keep_thread_ind_store

// The two movs make room, but no branch tests the choice: the flags are
// those of the second cmp, w8 is overwritten, w0 is 1 or not (no bit or
// zero test says that), and the targets are too far for a tbz on x10
// (32 KiB).
func keep_thread_ind_cond
        cmp     w0, #1
        adrp    x9, itab_cond
        add     x9, x9, :lo12:itab_cond
        cset    w8, ne
        ldrsw   x10, [x9, w8, uxtw #2]
        add     x10, x9, x10
        mov     w8, w3
        cmp     w2, #5
        mov     x11, #1
        mov     x12, #2
        br      x10
        .rept   9000
        nop
        .endr
.Lcd0:  csel    w0, w8, wzr, eq
        sub     x1, x10, x9
        ret
.Lcd1:  csel    w0, w8, wzr, eq
        sub     x1, x10, x9
        ret
endfunc keep_thread_ind_cond

// The only instruction that could be dropped for room is a load through
// an argument, which may fault: x10, x9 and w8 are read where the jump
// goes.
func keep_thread_ind_fault
        cmp     w0, #1
        adrp    x9, itab_fault
        add     x9, x9, :lo12:itab_fault
        cset    w8, ne
        ldrsw   x10, [x9, w8, uxtw #2]
        add     x10, x9, x10
        ldr     x11, [x1]
        br      x10
.Lft0:  sub     x0, x10, x9
        add     w0, w0, w8
        ret
.Lft1:  sub     x0, x10, x9
        add     w0, w0, w8
        ret
endfunc keep_thread_ind_fault

        .section .rodata
        .p2align 2
itab_cset:
        .word   .Lcs0 - itab_cset
        .word   .Lcs1 - itab_cset
itab_bit:
        .word   .Lbt0 - itab_bit
        .word   .Lbt1 - itab_bit
itab_one:
        .word   .Lon0 - itab_one
        .word   .Lon1 - itab_one
itab_live:
        .word   .Llv0 - itab_live
        .word   .Llv1 - itab_live
itab_store:
        .word   .Lst0 - itab_store
        .word   .Lst1 - itab_store
itab_cond:
        .word   .Lcd0 - itab_cond
        .word   .Lcd1 - itab_cond
itab_fault:
        .word   .Lft0 - itab_fault
        .word   .Lft1 - itab_fault

        .section .note.GNU-stack, "", %progbits
