// The cases of timeout.S for x86-64 (same names, same rules). Built into
// cases/x86_64/libtimeout.so.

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

        .macro product                  // rax = x * y, rcx = N
        mov     eax, edi
        mov     esi, esi
        imul    rax, rsi
        movabs  rcx, 0x3fffffd800000487
        .endm

func keep_timeout_branch
        product
        cmp     rax, rcx
        jne     1f                      // not taken for the factors of N
        mov     eax, 1
        ret
1:      xor     eax, eax
        ret
endfunc keep_timeout_branch

func keep_timeout_select
        product
        xor     edx, edx
        mov     r8d, 1
        cmp     rax, rcx
        cmove   edx, r8d                // 1 for the factors of N
        mov     eax, edx
        ret
endfunc keep_timeout_select
