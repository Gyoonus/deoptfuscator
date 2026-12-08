// Soundness cases for folding branches whose sides differ only in
// registers nothing reads afterwards (dead-computation in
// src/deopt/native/liveness.py). Written in assembly so that the compiler
// cannot move the instructions the cases are about.
//
// The branch in each function depends on an argument, so it is not
// constant. Patching it is sound only if both sides do the same thing:
// fold_* functions must have their branch folded, keep_* functions must
// keep it (tests/test_native.py).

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

// A function of this library, called directly (not through the PLT).
        .macro hfunc name
        .globl \name
        .hidden \name
        .type \name, %function
        .p2align 2
\name:
        .endm

// x9 is written on one side only, and a caller does not read x9.
func fold_dead_mul
        cmp     w0, #10
        b.lt    1f
        mul     w9, w0, w0
1:      mov     w0, #1
        ret
endfunc fold_dead_mul

// x9 is written on both paths before it is read.
func fold_overwritten
        cmp     w0, #10
        b.lt    1f
        mul     w9, w0, w0
1:      mov     w9, #2
        add     w0, w9, #1
        ret
endfunc fold_overwritten

// The load reads the object a GOT slot points to: it cannot fault.
func fold_got_load
        adrp    x8, :got:gvar
        ldr     x8, [x8, :got_lo12:gvar]
        cmp     w0, #10
        b.lt    1f
        ldr     w9, [x8]
        mvn     w10, w9
        mul     w9, w9, w10
1:      mov     w0, #1
        ret
endfunc fold_got_load

// x8 is an argument register, but the callee (in this library) writes it
// before reading it.
func fold_callee_ignores
        stp     x29, x30, [sp, #-16]!
        cmp     w0, #10
        b.lt    1f
        mov     x8, #3
1:      bl      helper_writes_x8
        mov     x8, xzr
        ldp     x29, x30, [sp], #16
        ret
endfunc fold_callee_ignores

// x9 is not an argument register, but the callee (in this library) reads
// it.
func keep_callee_reads
        stp     x29, x30, [sp, #-16]!
        cmp     w0, #10
        b.lt    1f
        mov     w9, #3
1:      bl      helper_reads_x9
        ldp     x29, x30, [sp], #16
        ret
endfunc keep_callee_reads

// x8 is an argument register; the call goes through the PLT to a function
// this library defines (it may be interposed), and that function does not
// read x8.
func fold_plt_local_ignores_x8
        stp     x29, x30, [sp, #-16]!
        cmp     w0, #10
        b.lt    1f
        mov     x8, #3
1:      bl      exported_ignores_x8
        mov     x8, xzr
        ldp     x29, x30, [sp], #16
        ret
endfunc fold_plt_local_ignores_x8

// The same through the PLT, but the function reads x8: it returns a
// structure through it.
func keep_plt_local_reads_x8
        stp     x29, x30, [sp, #-16]!
        cmp     w0, #10
        b.lt    1f
        mov     x8, #3
1:      bl      exported_reads_x8
        mov     x8, xzr
        ldp     x29, x30, [sp], #16
        ret
endfunc keep_plt_local_reads_x8

// Through the PLT to a function that does not read x1, but x1 is an
// argument register: an interposed definition with the same prototype
// may read it. Only x8 is decided by the library's definition.
func keep_plt_local_argument
        stp     x29, x30, [sp, #-16]!
        cmp     w0, #10
        b.lt    1f
        mov     x1, #3
1:      bl      exported_ignores_x8
        mov     x1, xzr
        ldp     x29, x30, [sp], #16
        ret
endfunc keep_plt_local_argument

// Exported (default visibility), so calls to them go through the PLT.
func exported_ignores_x8
        add     x0, x0, #1
        ret
endfunc exported_ignores_x8

func exported_reads_x8
        str     x0, [x8]
        ret
endfunc exported_reads_x8

hfunc helper_writes_x8
        mov     x8, #1
        add     x0, x0, x8
        ret
endfunc helper_writes_x8

hfunc helper_reads_x9
        add     w0, w9, #1
        ret
endfunc helper_reads_x9

// x9 is read after the join.
func keep_read_after_join
        cmp     w0, #10
        b.lt    1f
        mul     w9, w0, w0
1:      add     w0, w9, #1
        ret
endfunc keep_read_after_join

// x0 is the return value.
func keep_returned
        cmp     w0, #10
        b.lt    1f
        mov     w0, #5
1:      ret
endfunc keep_returned

// A caller reads x19 (callee-saved) after the return.
func keep_callee_saved
        cmp     w0, #10
        b.lt    1f
        mov     x19, #3
1:      mov     w0, #1
        ret
endfunc keep_callee_saved

// x8 is an argument register, but strlen, a standard C library function,
// takes one argument and returns no structure: it reads x0 only.
func fold_libc_prototype
        stp     x29, x30, [sp, #-16]!
        cmp     w0, #10
        b.lt    1f
        mov     x8, #3
1:      bl      strlen
        mov     x8, xzr
        ldp     x29, x30, [sp], #16
        ret
endfunc fold_libc_prototype

// memset takes three arguments: it reads x2.
func keep_libc_argument
        stp     x29, x30, [sp, #-16]!
        cmp     w0, #10
        b.lt    1f
        mov     x2, #3
1:      bl      memset
        mov     x2, xzr
        ldp     x29, x30, [sp], #16
        ret
endfunc keep_libc_argument

// sprintf is variadic: it may read every argument register, not only the
// two named arguments.
func keep_libc_variadic
        stp     x29, x30, [sp, #-16]!
        cmp     w0, #10
        b.lt    1f
        mov     x3, #3
1:      bl      sprintf
        mov     x3, xzr
        ldp     x29, x30, [sp], #16
        ret
endfunc keep_libc_variadic

// sqrt takes no integer argument, but its double argument is in d0.
// (The fold does not allow loads into vector registers yet: this case
// guards the rule for when it does.)
func keep_libc_vector_argument
        stp     x29, x30, [sp, #-16]!
        adrp    x9, :got:gvar
        ldr     x9, [x9, :got_lo12:gvar]
        cmp     w0, #10
        b.lt    1f
        ldr     s0, [x9]
1:      bl      sqrt
        fmov    d0, xzr
        ldp     x29, x30, [sp], #16
        ret
endfunc keep_libc_vector_argument

// x8 (the indirect result register) is an argument of the call. After the
// call, x8 is not read again: only the call reads it.
func keep_call_argument
        stp     x29, x30, [sp, #-16]!
        cmp     w0, #10
        b.lt    1f
        mov     x8, #3
1:      bl      ext_call
        mov     x8, xzr
        ldp     x29, x30, [sp], #16
        ret
endfunc keep_call_argument

// x9 is read after a call: the callee may leave it as it was.
func keep_read_after_call
        stp     x29, x30, [sp, #-16]!
        cmp     w0, #10
        b.lt    1f
        mov     w9, #3
1:      bl      ext_call
        add     w0, w9, #1
        ldp     x29, x30, [sp], #16
        ret
endfunc keep_read_after_call

// x8 is an argument of the tail call (and not a register a caller reads
// after a return).
func keep_tail_call_argument
        cmp     w0, #10
        b.lt    1f
        mov     x8, #3
1:      mov     w0, #1
        b       ext_call
endfunc keep_tail_call_argument

// The flags differ after the join and cset reads them.
func keep_flags_read
        cmp     w0, #10
        b.lt    1f
        cmp     w1, #0
1:      cset    w0, eq
        ret
endfunc keep_flags_read

// The load goes through an argument: it may fault.
func keep_unknown_pointer_load
        cmp     w0, #10
        b.lt    1f
        ldr     w9, [x1]
1:      mov     w0, #1
        ret
endfunc keep_unknown_pointer_load

// The load reads past the 4-byte object the GOT slot points to.
func keep_got_load_past_object
        adrp    x8, :got:gvar
        ldr     x8, [x8, :got_lo12:gvar]
        cmp     w0, #10
        b.lt    1f
        ldr     w9, [x8, #8]
1:      mov     w0, #1
        ret
endfunc keep_got_load_past_object

// x8 is loaded from the GOT slot on one way in, and from anywhere on the
// other (the instruction is the same, its address is not): it is not
// known to point to the object, and the load through it may fault. The
// way with the constant address is the shorter one (in blocks), which
// the prover sees first.
func keep_got_load_on_one_way
        cbz     w1, 2f
        adrp    x10, :got:gvar
        b       3f
2:      mov     x10, x2
        b       4f
4:      add     x10, x10, #16
        b       5f
5:      add     x10, x10, #16
3:      ldr     x8, [x10, :got_lo12:gvar]
        cmp     w0, #10
        b.lt    1f
        ldr     w9, [x8]
1:      mov     w0, #1
        ret
endfunc keep_got_load_on_one_way

// The jump after the join is not a tail call, although angr makes a
// function of the code it goes to (code that follows a return or a jump
// and that only the table leads to; the table is in .data, so the jump
// through it is given up). That code is a part of this function, and
// four jumps further it reads x9, which no callee would.
func keep_jump_to_code_after_return
        and     w9, w0, #1
        adrp    x12, ftabw
        add     x12, x12, :lo12:ftabw
        adr     x10, .Lfcase0
        ldrh    w11, [x12, x9, lsl #1]
        add     x10, x10, x11, lsl #2
        br      x10
.Lfcase0:
        mov     w0, wzr
        ret
.Lfpart4:
        add     w0, w9, w2
        ret
.Lfpart3:
        b       .Lfpart4
.Lfpart2:
        b       .Lfpart3
.Lfpart1:
        b       .Lfpart2
.Lfcase1:
        mov     w9, #7
        cmp     w1, #10
        b.lt    1f
        mov     w9, #5
1:      mov     w2, #1
        b       .Lfpart1
endfunc keep_jump_to_code_after_return

// x10 holds 16 on the way in, an immediate: the library is analysed at
// address 0, where 16 is in its first segment, but it runs elsewhere, and
// a load from address 16 faults.
func keep_load_absolute
        mov     x10, #16
        cmp     w0, #10
        b.lt    1f
        ldr     w9, [x10]
1:      mov     w0, #1
        ret
endfunc keep_load_absolute

// x8 holds the address of gvar before the call, but the callee writes
// x8 (a register a callee need not keep), so the load after the call may
// fault.
func keep_got_load_across_call
        stp     x29, x30, [sp, #-16]!
        adrp    x8, :got:gvar
        ldr     x8, [x8, :got_lo12:gvar]
        bl      helper_writes_x8
        cmp     w0, #10
        b.lt    1f
        ldr     w9, [x8]
1:      mov     w0, #1
        ldp     x29, x30, [sp], #16
        ret
endfunc keep_got_load_across_call

// A store is not only a register write (x9 is, and it is dead).
func keep_store
        cmp     w0, #10
        b.lt    1f
        str     w0, [x1]
        mov     w9, #1
1:      mov     w0, #1
        ret
endfunc keep_store

        .data
        .p2align 1
ftabw:  .hword  (.Lfcase0 - .Lfcase0) / 4
        .hword  (.Lfcase1 - .Lfcase0) / 4

        .bss
        .globl  gvar
        .type   gvar, %object
        .size   gvar, 4
        .p2align 2
gvar:   .zero   4

        .section .note.GNU-stack, "", %progbits
