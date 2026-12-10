// Conditional selects whose condition is constant, on x86-64 (Amd64.select
// in src/deopt/native/arch.py, and bcf.py): cmovcc between two 32-bit or
// 64-bit registers. Obfuscator-LLVM's flattening turns a conditional
// branch into a select of the next state, so a bogus-control-flow
// predicate then ends in a cmov, not in a branch.
//
// Every cmov of an opaque_* function must be patched into the instruction
// it always is; the comment gives it. A 32-bit cmov that never moves
// still clears the upper half of its destination. Every cmov of a keep_*
// function must be kept (tests/test_native.py, which also checks each
// patched instruction against the cmov with VEX).
//
// Built into cases/x86_64/libselect.so; select.S has the cases for ARM64.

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

// Flags for which e always holds and ne never does.
        .macro equal
        mov     ecx, 3
        cmp     ecx, 3
        .endm

func opaque_select_cmov
        equal
        cmove   eax, esi            // mov eax, esi
        cmove   rdx, rdi            // mov rdx, rdi
        cmovne  ebx, esi            // mov ebx, ebx
        cmovne  rbp, rdi            // nop
        ret
endfunc opaque_select_cmov

// With the registers that need a prefix.
func opaque_select_cmov_r8
        equal
        cmove   r10d, r8d           // mov r10d, r8d
        cmove   r9, rdi             // mov r9, rdi
        cmove   eax, r11d           // mov eax, r11d
        cmovne  r11d, eax           // mov r11d, r11d
        cmovne  r12, r13            // nop
        ret
endfunc opaque_select_cmov_r8

// Every condition code, on flags that the comparison of 3 with 3 leaves
// (ZF and PF set, the others clear).
func opaque_select_cmov_conditions
        equal
        cmovo   eax, esi            // mov eax, eax
        cmovno  eax, esi            // mov eax, esi
        cmovb   eax, esi            // mov eax, eax
        cmovae  eax, esi            // mov eax, esi
        cmove   eax, esi            // mov eax, esi
        cmovne  eax, esi            // mov eax, eax
        cmovbe  eax, esi            // mov eax, esi
        cmova   eax, esi            // mov eax, eax
        cmovs   eax, esi            // mov eax, eax
        cmovns  eax, esi            // mov eax, esi
        cmovp   eax, esi            // mov eax, esi
        cmovnp  eax, esi            // mov eax, eax
        cmovl   eax, esi            // mov eax, eax
        cmovge  eax, esi            // mov eax, esi
        cmovle  eax, esi            // mov eax, esi
        cmovg   eax, esi            // mov eax, eax
        ret
endfunc opaque_select_cmov_conditions

// The destination is also the source: the same value either way.
func opaque_select_in_place
        equal
        cmove   eax, eax            // mov eax, eax
        cmovne  rdx, rdx            // mov rdx, rdx
        ret
endfunc opaque_select_in_place

// Obfuscator-LLVM's predicate, y < 10 || x * (x - 1) % 2 == 0, as its
// flattening leaves it without optimization: the select of the next
// state, stored in the frame.
func opaque_select_bcf
        push    rbp
        mov     rbp, rsp
        mov     eax, dword ptr [rip + sx]
        mov     ecx, dword ptr [rip + sy]
        mov     edx, eax
        sub     edx, 1
        imul    eax, edx
        and     eax, 1
        cmp     eax, 0
        sete    al
        cmp     ecx, 10
        setl    cl
        or      al, cl
        mov     edx, 0x5a1c0001
        mov     ecx, 0x77e30002
        test    al, 1
        cmovne  ecx, edx            // mov ecx, edx
        mov     dword ptr [rbp - 4], ecx
        mov     eax, dword ptr [rbp - 4]
        pop     rbp
        ret
endfunc opaque_select_bcf

// Constant on each way in, with other values of ecx and edx but the
// same sum: only the paths show it (the sets at 2 allow 5 or 9).
func opaque_select_paths
        test    edi, edi
        je      1f
        mov     ecx, 2
        mov     edx, 5
        jmp     2f
1:      mov     ecx, 4
        mov     edx, 3
2:      add     ecx, edx
        cmp     ecx, 7
        cmove   eax, esi            // mov eax, esi
        ret
endfunc opaque_select_paths

func keep_select_input
        cmp     edi, 3
        cmove   eax, esi
        cmovl   rdx, rcx
        cmova   r8d, r9d
        cmovs   r10, r11
        ret
endfunc keep_select_input

// Constant on one way in, an input on the other.
func keep_select_one_way
        test    edi, edi
        je      1f
        mov     ecx, 2
        jmp     2f
1:      mov     ecx, edx
2:      test    ecx, 1
        cmove   eax, esi
        ret
endfunc keep_select_one_way

// The flags are a callee's.
func keep_select_after_call
        push    rbp
        mov     ecx, 3
        cmp     ecx, 3
        call    select_callee
        cmove   eax, esi
        pop     rbp
        ret
endfunc keep_select_after_call

func select_callee
        cmp     edi, 7
        ret
endfunc select_callee

// Not moves between registers, although their condition never holds: the
// first reads memory whatever the condition (and may fault), the second
// would keep the upper bytes of its destination.
func keep_select_not_a_move
        equal
        cmovne  eax, dword ptr [rsi]
        cmovne  dx, di
        ret
endfunc keep_select_not_a_move

// A jump through a table in .data, which the program may change: it may
// go to any instruction here, and at .Lsmid the flags are an input's. The
// block that starts at .Ls0 decides its cmov by itself, but it can be
// entered in its middle.
func keep_select_after_jump
        mov     r9d, edi
        and     r9d, 1
        lea     r10, [rip + .Ls0]
        lea     r11, [rip + stabw]
        movzx   eax, word ptr [r11 + r9 * 2]
        add     r10, rax
        cmp     esi, 7
        jmp     r10
.Ls0:   mov     ecx, 3
        cmp     ecx, 3
.Lsmid: cmove   eax, edx
        ret
endfunc keep_select_after_jump

        .data
        .p2align 1
stabw:  .short  .Ls0 - .Ls0
        .short  .Ls0 - .Ls0

        .bss
// Not exported, so their addresses are constant offsets from the code.
        .hidden sx
        .type   sx, @object
        .size   sx, 4
        .p2align 2
sx:     .zero   4

        .hidden sy
        .type   sy, @object
        .size   sy, 4
        .p2align 2
sy:     .zero   4

        .section .note.GNU-stack, "", @progbits
