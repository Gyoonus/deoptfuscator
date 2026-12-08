// The cases of indirect.S for x86-64 (same names, same rules). Built into
// cases/x86_64/libindirect.so.
//
// Indirect jumps that the path prover lists with one target or two
// (src/deopt/native/deflat.py, Threader.rewrite_indirect): the jump, and
// as few instructions before it as the room needs, become the
// instructions among them that are kept, moved up (a rip-relative operand
// made to address what it did), then a jump to the target, or a
// conditional branch to one target and a jump to the other.
//
// The tables hold 32-bit offsets from their start, in read-only memory.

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

// Two targets, chosen by the flags of the cmp: mov r8d, 0 (which keeps
// the flags) is kept and moved up, then jne to the second target and jmp
// to the first.
func opaque_ind_cset
        xor     eax, eax
        cmp     edi, 1
        setne   al
        lea     r9, [rip + itab_cset]
        movsxd  r10, dword ptr [r9 + rax * 4]
        add     r10, r9
        mov     r8d, 0
        jmp     r10
.Lcs0:  lea     eax, [r8 + 3]
        ret
.Lcs1:  lea     eax, [r8 + 4]
        ret
endfunc opaque_ind_cset

// Two targets, chosen by bit 0 of edi, which the test puts in the flags.
func opaque_ind_bit
        xor     eax, eax
        test    dil, 1
        sete    al
        lea     r9, [rip + itab_bit]
        movsxd  r10, dword ptr [r9 + rax * 4]
        add     r10, r9
        jmp     r10
.Lbt0:  mov     eax, 1
        ret
.Lbt1:  mov     eax, 2
        ret
endfunc opaque_ind_bit

// One target: the index is a constant. The jump becomes jmp.
func opaque_ind_one
        lea     r9, [rip + itab_one]
        mov     eax, 1
        movsxd  r10, dword ptr [r9 + rax * 4]
        add     r10, r9
        jmp     r10
.Lon0:  mov     eax, 1
        ret
.Lon1:  mov     eax, 2
        ret
endfunc opaque_ind_one

// The keep_* cases zero-extend after the setne, so that the index is not
// known without it: after xor eax, eax it would be 0, and code that drops
// the setne and always loads entry 0 is right wherever the value it
// leaves in r10 is dead.
//
// The first target reads r10, the address the jump went to: the add that
// makes it cannot be dropped, and without its bytes there is no room for
// a branch and a jump.
func keep_thread_ind_live
        cmp     edi, 1
        setne   al
        movzx   eax, al
        lea     r9, [rip + itab_live]
        movsxd  r10, dword ptr [r9 + rax * 4]
        lea     r10, [r9 + r10]
        jmp     r10
.Llv0:  mov     rax, r10
        sub     rax, r9
        ret
.Llv1:  mov     eax, 4
        ret
endfunc keep_thread_ind_live

// r11, stored, is made from the address the jump goes to: both leas stay
// (r10 and r11 are dead where it goes), and there is no room.
func keep_thread_ind_store
        cmp     edi, 1
        setne   al
        movzx   eax, al
        lea     r9, [rip + itab_store]
        movsxd  r10, dword ptr [r9 + rax * 4]
        lea     r10, [r9 + r10]
        lea     r11, [r10 + 1]
        mov     qword ptr [rsi], r11
        jmp     r10
.Lst0:  mov     eax, 3
        ret
.Lst1:  mov     eax, 4
        ret
endfunc keep_thread_ind_store

// The mov to r11d makes room, but no branch tests the choice: the flags
// are those of the second cmp, eax is overwritten, and edi is 1 or not
// (no condition says that once the flags are gone).
func keep_thread_ind_cond
        cmp     edi, 1
        setne   al
        movzx   eax, al
        lea     r9, [rip + itab_cond]
        movsxd  r10, dword ptr [r9 + rax * 4]
        lea     r10, [r9 + r10]
        mov     eax, ecx
        cmp     edx, 5
        mov     r11d, 1
        jmp     r10
.Lcd0:  cmove   eax, edx
        mov     rdx, r10
        sub     rdx, r9
        ret
.Lcd1:  cmove   eax, edx
        mov     rdx, r10
        sub     rdx, r9
        ret
endfunc keep_thread_ind_cond

// The only instruction that could be dropped for room is a load through
// an argument, which may fault: r10, r9 and eax are read where the jump
// goes.
func keep_thread_ind_fault
        cmp     edi, 1
        setne   al
        movzx   eax, al
        lea     r9, [rip + itab_fault]
        movsxd  r10, dword ptr [r9 + rax * 4]
        lea     r10, [r9 + r10]
        mov     r11, qword ptr [rsi]
        jmp     r10
.Lft0:  mov     rdx, r10
        sub     rdx, r9
        add     eax, edx
        ret
.Lft1:  mov     rdx, r10
        sub     rdx, r9
        add     eax, edx
        ret
endfunc keep_thread_ind_fault

        .section .rodata
        .p2align 2
itab_cset:
        .long   .Lcs0 - itab_cset
        .long   .Lcs1 - itab_cset
itab_bit:
        .long   .Lbt0 - itab_bit
        .long   .Lbt1 - itab_bit
itab_one:
        .long   .Lon0 - itab_one
        .long   .Lon1 - itab_one
itab_live:
        .long   .Llv0 - itab_live
        .long   .Llv1 - itab_live
itab_store:
        .long   .Lst0 - itab_store
        .long   .Lst1 - itab_store
itab_cond:
        .long   .Lcd0 - itab_cond
        .long   .Lcd1 - itab_cond
itab_fault:
        .long   .Lft0 - itab_fault
        .long   .Lft1 - itab_fault

        .section .note.GNU-stack, "", @progbits
