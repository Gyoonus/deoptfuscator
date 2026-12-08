// The cases of assume.S for x86-64 (same names, same rules). Built into
// cases/x86_64/libassume.so.
//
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
// x is the slot at [rbp - 4] and p the one at [rbp - 16].

        .intel_syntax noprefix
        .text

        .macro func name
        .globl \name
        .type \name, @function
        .p2align 4
\name:
        .endm

        .macro endfunc name
        .size \name, . - \name
        .endm

// Every case has a 48-byte frame under rbp.
        .macro enter
        push    rbp
        mov     rbp, rsp
        sub     rsp, 48
        .endm

// And ends the same way: return 1 if x holds 5, else 2.
        .macro check
        cmp     dword ptr [rbp - 4], 5
        jne     9f
        mov     eax, 1
        leave
        ret
9:      mov     eax, 2
        leave
        ret
        .endm

// A buffer of the frame passed to strlen: with the assumption the frame
// does not escape, and x, stored after the call, is known.
func opaque_libc_passed
        enter
        lea     rdi, [rbp - 48]
        call    strlen@PLT
        mov     dword ptr [rbp - 4], 5
        check
endfunc opaque_libc_passed

// memcpy copies p, which holds &x, into q: q is a pointer to x that no
// slot recorded as one (a function that copies memory, given an address
// in the frame while a slot holds one, makes the frame escape).
func keep_libc_copies
        enter
        lea     rax, [rbp - 4]
        mov     qword ptr [rbp - 16], rax
        lea     rdi, [rbp - 24]
        lea     rsi, [rbp - 16]
        mov     edx, 8
        call    memcpy@PLT
        mov     dword ptr [rbp - 4], 5
        mov     rax, qword ptr [rbp - 24]
        mov     dword ptr [rax], 7
        check
endfunc keep_libc_copies

// p holds &x across a call given nothing: it still may (a slot that holds
// an address in the frame keeps that it may, a fresh fld_ symbol).
func keep_libc_pointer_slot
        enter
        lea     rax, [rbp - 4]
        mov     qword ptr [rbp - 16], rax
        call    getchar@PLT
        mov     dword ptr [rbp - 4], 5
        mov     rax, qword ptr [rbp - 16]
        mov     dword ptr [rax], 7
        check
endfunc keep_libc_pointer_slot

// memset writes x through the pointer it is given (the slots a call may
// write are dropped).
func keep_libc_written
        enter
        mov     dword ptr [rbp - 4], 5
        lea     rdi, [rbp - 4]
        xor     esi, esi
        mov     edx, 4
        call    memset@PLT
        check
endfunc keep_libc_written

// memset writes p, which held &x: return 1 if it still does, else 2 (a
// slot that holds an address in the frame gets a fresh symbol at a call,
// not the value it had).
func keep_libc_pointer_written
        enter
        lea     rax, [rbp - 4]
        mov     qword ptr [rbp - 16], rax
        lea     rdi, [rbp - 16]
        xor     esi, esi
        mov     edx, 8
        call    memset@PLT
        lea     rax, [rbp - 4]
        cmp     rax, qword ptr [rbp - 16]
        jne     9f
        mov     eax, 1
        leave
        ret
9:      mov     eax, 2
        leave
        ret
endfunc keep_libc_pointer_written

// memset returns the pointer it is given, &x (the result of a function
// of RETURNS that is given an address in the frame may be one).
func keep_libc_returns
        enter
        lea     rdi, [rbp - 4]
        xor     esi, esi
        mov     edx, 4
        call    memset@PLT
        mov     dword ptr [rbp - 4], 5
        mov     dword ptr [rax], 7
        check
endfunc keep_libc_returns

// snprintf copies the bytes of p (&x) into hbuf: &p is its seventh
// argument, on the stack (a variadic function may read every slot).
func keep_libc_stack_copy
        enter
        lea     rax, [rbp - 4]
        mov     qword ptr [rbp - 16], rax
        lea     rax, [rbp - 16]
        mov     qword ptr [rsp], rax
        lea     rdi, [rip + hbuf]
        mov     esi, 9
        lea     rdx, [rip + fmt]
        xor     ecx, ecx
        xor     r8d, r8d
        xor     r9d, r9d
        xor     eax, eax
        call    snprintf@PLT
        mov     dword ptr [rbp - 4], 5
        mov     rax, qword ptr [rip + hbuf]
        mov     dword ptr [rax], 7
        check
endfunc keep_libc_stack_copy

// strtok keeps the buffer of its first call and returns a pointer into
// it from the second (KEEPS: not under the assumption).
func keep_libc_strtok
        enter
        lea     rdi, [rbp - 4]
        lea     rsi, [rip + delim]
        call    strtok@PLT
        xor     edi, edi
        lea     rsi, [rip + delim]
        call    strtok@PLT
        mov     dword ptr [rbp - 4], 5
        mov     dword ptr [rax], 7
        check
endfunc keep_libc_strtok

// strtol stores in p a pointer into the text it reads, x (MAKES: not
// under the assumption).
func keep_libc_strtol
        enter
        lea     rdi, [rbp - 4]
        lea     rsi, [rbp - 16]
        mov     edx, 10
        call    strtol@PLT
        mov     dword ptr [rbp - 4], 5
        mov     rax, qword ptr [rbp - 16]
        mov     dword ptr [rax], 7
        check
endfunc keep_libc_strtol

// Flattened at -O0, as opaque_flat_o0 in deflat_x86_64.S: the state in
// [rbp - 4], the dispatcher's values in [rbp - 8] and [rbp - 12]. State 1
// goes to 7f, whose next state is not known; any other returns.
        .macro dispatch_o0
1:      mov     eax, dword ptr [rbp - 4]
        mov     dword ptr [rbp - 8], eax
        sub     eax, 1
        mov     dword ptr [rbp - 12], eax
        je      7b
        xor     eax, eax
        leave
        ret
        .endm

// strlen, given a buffer of the frame before the jump: with the
// assumption the frame does not escape, so the jump of state 1 goes past
// the dispatcher, whose stores 7f stores again before reading.
func opaque_libc_deflat
        enter
        lea     rdi, [rbp - 48]
        call    strlen@PLT
        mov     dword ptr [rbp - 4], 1
        jmp     1f                  // threaded to 7f with the assumption
7:      mov     eax, dword ptr [rip + hvar]
        mov     dword ptr [rbp - 4], eax
        jmp     1f
        dispatch_o0
endfunc opaque_libc_deflat

// 7f passes [rbp - 12], which the dispatcher stores, to strlen (a call
// given an address in the frame reads it: deflat.py, "passed to a call").
func keep_thread_libc_passed
        enter
        mov     dword ptr [rbp - 4], 1
        jmp     1f
7:      lea     rdi, [rbp - 12]
        call    strlen@PLT
        mov     eax, dword ptr [rip + hvar]
        mov     dword ptr [rbp - 4], eax
        jmp     1f
        dispatch_o0
endfunc keep_thread_libc_passed

        .section .rodata
fmt:    .asciz  "%d%d%d%s"
delim:  .asciz  " "

        .bss
// Not exported, so their addresses are constant offsets from the code.
        .hidden hvar
        .type   hvar, @object
        .size   hvar, 4
        .p2align 2
hvar:   .zero   4

        .hidden hbuf
        .type   hbuf, @object
        .size   hbuf, 16
        .p2align 3
hbuf:   .zero   16

        .section .note.GNU-stack, "", @progbits
