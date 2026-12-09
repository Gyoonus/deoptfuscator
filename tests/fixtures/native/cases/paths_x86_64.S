// The cases of paths.S for x86-64 (same names, same rules). Built into
// cases/x86_64/libpaths.so.
//
// Paths that start from the propagated values (src/deopt/native/paths.py):
// a branch decided by a value computed before a loop (which only the
// propagation prover carries) together with the guard of an earlier branch
// (which only a path keeps); and the frame's slots on a path. The opaque_*
// functions have one branch each that must be patched (never taken). The
// keep_* functions must keep every branch (tests/test_native.py).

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

// eax = x * ~x & 1 (always 0), ecx = y, then a loop of edi rounds that
// changes neither.
        .macro predicate
        mov     eax, dword ptr [rip + hx]
        mov     ecx, dword ptr [rip + hy]
        mov     edx, eax
        not     edx
        imul    eax, edx
        and     eax, 1
        mov     r11d, edi
1:      dec     r11d
        jg      1b
        .endm

// r8d = a = (y < 10), r10d = a & b, r9d = !b, where b = (eax == 0).
        .macro halves
        xor     r8d, r8d
        cmp     ecx, 10
        setl    r8b
        xor     r9d, r9d
        test    eax, eax
        setne   r9b
        mov     r10d, 0
        cmove   r10d, r8d
        .endm

// When a & b fails, a ^ !b is 0 because a is 0 (the failed guard) and !b
// is 0 (carried in).
func opaque_paths_sub_or
        predicate
        halves
        test    r10d, 1
        jnz     2f                  // y < 10: depends on y
        xor     r8d, r9d
        jnz     3f                  // never taken
2:      mov     eax, 1
        ret
3:      mov     eax, 2              // never
        ret
endfunc opaque_paths_sub_or

// The loop changes eax: b is no longer known after it.
func keep_paths_changed_in_loop
        mov     eax, dword ptr [rip + hx]
        mov     ecx, dword ptr [rip + hy]
        mov     edx, eax
        not     edx
        imul    eax, edx
        and     eax, 1
        mov     r11d, edi
1:      add     eax, r11d
        dec     r11d
        jg      1b
        halves
        test    r10d, 1
        jnz     2f
        xor     r8d, r9d
        jnz     3f                  // taken if the sum is odd and y >= 10
2:      mov     eax, 1
        ret
3:      mov     eax, 2
        ret
endfunc keep_paths_changed_in_loop

// A second way into the second test skips the first: on it, a may be 1.
func keep_paths_guard_on_one_way
        predicate
        halves
        test    esi, esi
        jz      4f
        test    r10d, 1
        jnz     2f
4:      xor     r8d, r9d
        jnz     3f                  // taken if esi is 0 and y < 10
2:      mov     eax, 1
        ret
3:      mov     eax, 2
        ret
endfunc keep_paths_guard_on_one_way

// The flag is kept in the red zone.
func opaque_paths_frame_slot
        cmp     edi, 10
        setl    al
        movzx   eax, al
        mov     dword ptr [rsp - 8], eax
        jge     1f
        mov     ecx, dword ptr [rsp - 8]
        test    ecx, ecx
        jz      2f                  // never taken: edi < 10 here
1:      mov     eax, 1
        ret
2:      mov     eax, 2              // never
        ret
endfunc opaque_paths_frame_slot

func keep_paths_slot_stored
        mov     dword ptr [rsp - 8], 0
        test    esi, esi
        jz      1f
1:      mov     dword ptr [rsp - 8], edi
        mov     eax, dword ptr [rsp - 8]
        test    eax, eax
        jnz     2f                  // taken if edi is not 0
        mov     eax, 1
        ret
2:      mov     eax, 2
        ret
endfunc keep_paths_slot_stored

// The callee's stack arguments start at the caller's stack pointer.
func keep_paths_call_slot
        sub     rsp, 24
        mov     dword ptr [rsp], 0
        call    paths_sink
        mov     eax, dword ptr [rsp]
        test    eax, eax
        jnz     2f                  // taken if the callee wrote it
        mov     eax, 1
        add     rsp, 24
        ret
2:      mov     eax, 2
        add     rsp, 24
        ret
endfunc keep_paths_call_slot

func keep_paths_call_escape
        sub     rsp, 24
        lea     rdi, [rsp + 8]
        call    paths_sink
        mov     eax, dword ptr [rsp + 8]
        mov     ecx, dword ptr [rsp + 8]
        cmp     eax, ecx
        jne     2f                  // taken if it changed in between
        mov     eax, 1
        add     rsp, 24
        ret
2:      mov     eax, 2
        add     rsp, 24
        ret
endfunc keep_paths_call_escape

// Below the red zone (128 bytes) a signal handler may write at any time.
func keep_paths_below_sp
        mov     eax, 7
        test    esi, esi
        jz      1f
1:      mov     dword ptr [rsp - 136], eax
        mov     ecx, dword ptr [rsp - 136]
        cmp     ecx, 7
        jne     2f                  // taken if a handler wrote it
        mov     eax, 1
        ret
2:      mov     eax, 2
        ret
endfunc keep_paths_below_sp

func paths_sink
        ret
endfunc paths_sink

        .bss
// Not exported, so their addresses are constant offsets from the code.
        .hidden hx
        .type   hx, @object
        .size   hx, 4
        .p2align 2
hx:     .zero   4

        .hidden hy
        .type   hy, @object
        .size   hy, 4
        .p2align 2
hy:     .zero   4

        .section .note.GNU-stack, "", @progbits
