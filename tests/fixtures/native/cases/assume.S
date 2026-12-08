// The assumption on standard C functions that deobfuscate_so makes only
// when asked (libc_pointers; LIBC in src/deopt/native/bcf.py, the rules
// in stack.py, Frames.after_call): a call through the PLT to a function of
// libc.py (but those of KEEPS and MAKES) reads and writes its caller's
// frame only through the pointers passed to it, and keeps none of them.
// tests/test_native.py runs this file with it and without it.
//
// Each opaque_* function is patched (or threaded) only with the
// assumption: without it, the frame escapes at the call. Each keep_*
// function has a branch that a slot does not decide and must be kept;
// no jump of a keep_* function may be threaded. Each one fails when one
// rule of the assumption is removed (experiments/native_bcf/mutate.py).
// x is the slot at [x29, #-4] and p the one at [x29, #-16]. Written in
// assembly so that the compiler cannot move the loads and stores.
//
// Built into cases/libassume.so; assume_x86_64.S has the same cases for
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

// Every case has a 64-byte frame, with x29 and x30 at its top.
        .macro enter
        sub     sp, sp, #64
        stp     x29, x30, [sp, #48]
        add     x29, sp, #48
        .endm

        .macro leave
        ldp     x29, x30, [sp, #48]
        add     sp, sp, #64
        ret
        .endm

// And ends the same way: return 1 if x holds 5, else 2.
        .macro check
        ldur    w9, [x29, #-4]
        cmp     w9, #5
        b.ne    9f
        mov     w0, #1
        leave
9:      mov     w0, #2
        leave
        .endm

// A buffer of the frame passed to strlen: with the assumption the frame
// does not escape, and x, stored after the call, is known.
func opaque_libc_passed
        enter
        mov     x0, sp
        bl      strlen
        mov     w9, #5
        stur    w9, [x29, #-4]
        check
endfunc opaque_libc_passed

// memcpy copies p, which holds &x, into q: q is a pointer to x that no
// slot recorded as one (a function that copies memory, given an address
// in the frame while a slot holds one, makes the frame escape).
func keep_libc_copies
        enter
        sub     x9, x29, #4
        stur    x9, [x29, #-16]
        sub     x0, x29, #24
        sub     x1, x29, #16
        mov     x2, #8
        bl      memcpy
        mov     w9, #5
        stur    w9, [x29, #-4]
        ldur    x10, [x29, #-24]
        mov     w11, #7
        str     w11, [x10]
        check
endfunc keep_libc_copies

// p holds &x across a call given nothing: it still may (a slot that holds
// an address in the frame keeps that it may, a fresh fld_ symbol).
func keep_libc_pointer_slot
        enter
        sub     x9, x29, #4
        stur    x9, [x29, #-16]
        bl      getchar
        mov     w9, #5
        stur    w9, [x29, #-4]
        ldur    x10, [x29, #-16]
        mov     w11, #7
        str     w11, [x10]
        check
endfunc keep_libc_pointer_slot

// memset writes x through the pointer it is given (the slots a call may
// write are dropped).
func keep_libc_written
        enter
        mov     w9, #5
        stur    w9, [x29, #-4]
        sub     x0, x29, #4
        mov     w1, #0
        mov     x2, #4
        bl      memset
        check
endfunc keep_libc_written

// memset writes p, which held &x: return 1 if it still does, else 2 (a
// slot that holds an address in the frame gets a fresh symbol at a call,
// not the value it had).
func keep_libc_pointer_written
        enter
        sub     x9, x29, #4
        stur    x9, [x29, #-16]
        sub     x0, x29, #16
        mov     w1, #0
        mov     x2, #8
        bl      memset
        sub     x9, x29, #4
        ldur    x10, [x29, #-16]
        cmp     x9, x10
        b.ne    9f
        mov     w0, #1
        leave
9:      mov     w0, #2
        leave
endfunc keep_libc_pointer_written

// memset returns the pointer it is given, &x (the result of a function
// of RETURNS that is given an address in the frame may be one).
func keep_libc_returns
        enter
        sub     x0, x29, #4
        mov     w1, #0
        mov     x2, #4
        bl      memset
        mov     w9, #5
        stur    w9, [x29, #-4]
        mov     w11, #7
        str     w11, [x0]
        check
endfunc keep_libc_returns

// snprintf copies the bytes of p (&x) into hbuf: &p is its ninth
// argument, on the stack (a variadic function may read every slot).
func keep_libc_stack_copy
        enter
        sub     x9, x29, #4
        stur    x9, [x29, #-16]
        sub     x9, x29, #16
        str     x9, [sp]
        adrp    x0, hbuf
        add     x0, x0, :lo12:hbuf
        mov     x1, #9
        adrp    x2, fmt
        add     x2, x2, :lo12:fmt
        mov     x3, #0
        mov     x4, #0
        mov     x5, #0
        mov     x6, #0
        mov     x7, #0
        bl      snprintf
        mov     w9, #5
        stur    w9, [x29, #-4]
        adrp    x10, hbuf
        ldr     x10, [x10, :lo12:hbuf]
        mov     w11, #7
        str     w11, [x10]
        check
endfunc keep_libc_stack_copy

// strtok keeps the buffer of its first call and returns a pointer into
// it from the second (KEEPS: not under the assumption).
func keep_libc_strtok
        enter
        sub     x0, x29, #4
        adrp    x1, delim
        add     x1, x1, :lo12:delim
        bl      strtok
        mov     x0, #0
        adrp    x1, delim
        add     x1, x1, :lo12:delim
        bl      strtok
        mov     w9, #5
        stur    w9, [x29, #-4]
        mov     w11, #7
        str     w11, [x0]
        check
endfunc keep_libc_strtok

// strtol stores in p a pointer into the text it reads, x (MAKES: not
// under the assumption).
func keep_libc_strtol
        enter
        sub     x0, x29, #4
        sub     x1, x29, #16
        mov     w2, #10
        bl      strtol
        mov     w9, #5
        stur    w9, [x29, #-4]
        ldur    x10, [x29, #-16]
        mov     w11, #7
        str     w11, [x10]
        check
endfunc keep_libc_strtol

// Flattened at -O0, as opaque_flat_o0 in deflat.S: the state in
// [x29, #-4], the dispatcher's values in [x29, #-8] and [x29, #-12].
// State 1 goes to 7f, whose next state is not known; any other returns.
        .macro dispatch_o0
1:      ldur    w9, [x29, #-4]
        stur    w9, [x29, #-8]
        subs    w9, w9, #1
        stur    w9, [x29, #-12]
        b.eq    7b
        mov     w0, wzr
        leave
        .endm

// strlen, given a buffer of the frame before the jump: with the
// assumption the frame does not escape, so the jump of state 1 goes past
// the dispatcher, whose stores 7f stores again before reading.
func opaque_libc_deflat
        enter
        mov     x0, sp
        bl      strlen
        mov     w9, #1
        stur    w9, [x29, #-4]
        b       1f                  // threaded to 7f with the assumption
7:      adrp    x10, hvar
        ldr     w9, [x10, :lo12:hvar]
        stur    w9, [x29, #-4]
        b       1f
        dispatch_o0
endfunc opaque_libc_deflat

// 7f passes [x29, #-12], which the dispatcher stores, to strlen (a call
// given an address in the frame reads it: deflat.py, "passed to a call").
func keep_thread_libc_passed
        enter
        mov     w9, #1
        stur    w9, [x29, #-4]
        b       1f
7:      sub     x0, x29, #12
        bl      strlen
        adrp    x10, hvar
        ldr     w9, [x10, :lo12:hvar]
        stur    w9, [x29, #-4]
        b       1f
        dispatch_o0
endfunc keep_thread_libc_passed

        .section .rodata
fmt:    .asciz  "%d%d%d%d%d%s"
delim:  .asciz  " "

        .bss
// Not exported, so their addresses are constant offsets from the code.
        .hidden hvar
        .type   hvar, %object
        .size   hvar, 4
        .p2align 2
hvar:   .zero   4

        .hidden hbuf
        .type   hbuf, %object
        .size   hbuf, 16
        .p2align 3
hbuf:   .zero   16

        .section .note.GNU-stack, "", %progbits
