// The cases of jumps.S for x86-64 (same names, same rules). Built into
// cases/x86_64/libjumps.so.
//
// Indirect jumps that angr does not resolve (src/deopt/native/bcf.py,
// Graph): such a jump may go to any instruction of its function, so no
// branch there is proven. Each keep_* function has a branch that is
// constant on the ways in that angr sees, but not on the way through the
// jump: it must be kept (tests/test_native.py). The opaque_* function,
// after them, has a branch that its own code decides: the functions with
// the jumps must not stop it being patched (never taken). angr resolves
// these two tables on x86-64 (not on ARM64), so here the keep_* cases
// check that the ways in through a resolved table are followed.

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

// A table of 16-bit offsets from the first case. Case 2 enters the shared
// tail with r8d = 1, the others with r8d = 0.
func keep_jump_table_split
        lea     r9d, [rdi - 1]
        cmp     r9d, 2
        ja      4f
        lea     r10, [rip + .Lcase0]
        lea     r11, [rip + jtab]
        movzx   eax, word ptr [r11 + r9 * 2]
        add     r10, rax
        mov     r8d, 1
        jmp     r10
.Lcase0:
        xor     r8d, r8d
        mov     esi, 10
        jmp     .Lcase2
.Lcase1:
        xor     r8d, r8d
        mov     esi, 20
.Lcase2:
        add     esi, 1
        test    r8d, 1
        jnz     5f                  // taken in case 2
        mov     eax, esi
        ret
4:      xor     eax, eax
        ret
5:      mov     eax, -1
        ret
endfunc keep_jump_table_split

// The same with the way in through the jump in the middle of a block:
// case 2 lands on the test, after the instructions that give r8d = 0 to
// the other cases (esi * ~esi is even; written so that angr does not fold
// it).
func keep_jump_mid_block
        lea     r9d, [rdi - 1]
        cmp     r9d, 2
        ja      4f
        lea     r10, [rip + .Lmcase0]
        lea     r11, [rip + jtab2]
        movzx   eax, word ptr [r11 + r9 * 2]
        add     r10, rax
        mov     r8d, 1
        jmp     r10
.Lmcase0:
        mov     esi, 10
        jmp     .Lmjoin
.Lmcase1:
        mov     esi, 20
.Lmjoin:
        mov     ecx, esi
        not     ecx
        imul    ecx, esi
        and     ecx, 1
        mov     r8d, ecx
.Lmcase2:
        test    r8d, 1
        jnz     5f                  // taken in case 2
        mov     eax, esi
        ret
4:      xor     eax, eax
        ret
5:      mov     eax, -1
        ret
endfunc keep_jump_mid_block

// Decided by its own code.
func opaque_after_jumps
        mov     ecx, 3
        cmp     ecx, 3
        jne     1f                  // never taken
        mov     eax, 1
        ret
1:      mov     eax, 2
        ret
endfunc opaque_after_jumps

        .section .rodata
        .p2align 1
jtab:   .short  .Lcase0 - .Lcase0
        .short  .Lcase1 - .Lcase0
        .short  .Lcase2 - .Lcase0
jtab2:  .short  .Lmcase0 - .Lmcase0
        .short  .Lmcase1 - .Lmcase0
        .short  .Lmcase2 - .Lmcase0

        .section .note.GNU-stack, "", @progbits
