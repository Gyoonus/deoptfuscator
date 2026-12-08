// The cases of edges.S for x86-64: exits that no execution takes
// (src/deopt/native/propagate.py). See edges.S.
//
// Built into cases/x86_64/libedges.so.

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

func opaque_edges_loop
        mov     ecx, 1
1:      mov     [rsi], ecx
        cmp     ecx, 1
        jne     2f              // never taken: only 2f sets ecx to 2
        mov     eax, 3
        ret
2:      mov     ecx, 2
        jmp     1b
endfunc opaque_edges_loop

func keep_edges_late
        mov     ecx, 1
        mov     edx, edi
1:      cmp     ecx, 1
        jne     3f              // taken after 2f
        test    edx, edx
        jz      2f              // edi: either way
        mov     eax, 3
        ret
2:      lea     ecx, [rdx + 2]
        jmp     1b
3:      mov     eax, 4
        ret
endfunc keep_edges_late

func keep_edges_same_target
        test    edi, edi
        jz      3f
        mov     ecx, edi
        mov     edx, 1
        cmp     edx, 2
        je      1f              // never taken, and goes on to 1 anyway
1:      mov     [rsi], ecx
        cmp     ecx, 5
        je      2f              // edi or 5
        mov     eax, 1
        ret
2:      xor     eax, eax
        ret
3:      mov     ecx, 5
        jmp     1b
endfunc keep_edges_same_target
