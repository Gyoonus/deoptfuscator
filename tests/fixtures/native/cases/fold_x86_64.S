// The cases of fold.S for x86-64 (same names, same rules; rdx is a return
// register on x86-64, so the dead registers are rcx, rsi and r8-r11), and
// the rules only x86-64 needs. Built into cases/x86_64/libfold.so.
//
// The branch in each function depends on an argument, so it is not
// constant. Patching it is sound only if both sides do the same thing:
// fold_* functions must have their branch folded, keep_* functions must
// keep it (tests/test_native.py).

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

// A function of this library, called directly (not through the PLT).
        .macro hfunc name
        .globl \name
        .hidden \name
        .type \name, @function
        .p2align 4
\name:
        .endm

// rcx is written on one side only, and a caller does not read rcx.
func fold_dead_mul
        cmp     edi, 10
        jl      1f
        mov     ecx, edi
        imul    ecx, edi
1:      mov     eax, 1
        ret
endfunc fold_dead_mul

// rcx is written on both paths before it is read.
func fold_overwritten
        cmp     edi, 10
        jl      1f
        mov     ecx, edi
        imul    ecx, edi
1:      mov     ecx, 2
        lea     eax, [rcx + 1]
        ret
endfunc fold_overwritten

// The loads read the object a GOT slot points to: they cannot fault.
func fold_got_load
        mov     rax, qword ptr [rip + gvar@GOTPCREL]
        cmp     edi, 10
        jl      1f
        mov     ecx, dword ptr [rax]
        cmp     dword ptr [rax], 10
        mov     esi, ecx
        not     esi
        imul    ecx, esi
1:      mov     eax, 1
        ret
endfunc fold_got_load

// rsi is an argument register, but the callee (in this library) writes it
// before reading it.
func fold_callee_ignores
        push    rbx
        cmp     edi, 10
        jl      1f
        mov     esi, 3
1:      call    helper_writes_rsi
        mov     esi, 0
        pop     rbx
        ret
endfunc fold_callee_ignores

// al is read by a variadic callee; the call goes through the PLT to a
// function this library defines (it may be interposed), and that function
// does not read rax.
func fold_plt_local_ignores_rax
        push    rbx
        cmp     edi, 10
        jl      1f
        mov     eax, 3
1:      call    exported_ignores_rax
        mov     eax, 0
        pop     rbx
        ret
endfunc fold_plt_local_ignores_rax

// The computation is on the fall side, more than 127 bytes long: the
// branch is a 6-byte jcc and becomes jmp rel32.
func fold_long_jcc
        cmp     edi, 10
        jl      1f
        .rept 13
        movabs  rcx, 0x1111111111111111
        .endr
1:      mov     eax, 1
        ret
endfunc fold_long_jcc

// The computation is on the taken side: the branch becomes nops.
func fold_side_on_target
        cmp     edi, 10
        jl      2f
1:      mov     eax, 1
        ret
2:      mov     ecx, edi
        imul    ecx, edi
        jmp     1b
endfunc fold_side_on_target

// The same through the PLT, but the function reads al: it is variadic.
func keep_plt_local_reads_rax
        push    rbx
        cmp     edi, 10
        jl      1f
        mov     eax, 3
1:      call    exported_reads_rax
        mov     eax, 0
        pop     rbx
        ret
endfunc keep_plt_local_reads_rax

// Through the PLT to a function that does not read rsi, but rsi is an
// argument register: an interposed definition with the same prototype
// may read it. Only al is decided by the library's definition.
func keep_plt_local_argument
        push    rbx
        cmp     edi, 10
        jl      1f
        mov     esi, 3
1:      call    exported_ignores_rax
        mov     esi, 0
        pop     rbx
        ret
endfunc keep_plt_local_argument

// r11 is not an argument register, but the callee (in this library)
// reads it.
func keep_callee_reads
        push    rbx
        cmp     edi, 10
        jl      1f
        mov     r11d, 3
1:      call    helper_reads_r11
        pop     rbx
        ret
endfunc keep_callee_reads

hfunc helper_writes_rsi
        mov     esi, 1
        lea     eax, [rdi + rsi]
        ret
endfunc helper_writes_rsi

hfunc helper_writes_r10
        mov     r10d, 1
        lea     eax, [rdi + r10]
        ret
endfunc helper_writes_r10

hfunc helper_reads_r11
        lea     eax, [r11 + 1]
        ret
endfunc helper_reads_r11

// Exported (default visibility), so calls to them go through the PLT.
func exported_ignores_rax
        lea     eax, [rdi + 1]
        ret
endfunc exported_ignores_rax

func exported_reads_rax
        test    al, al
        sete    al
        movzx   eax, al
        ret
endfunc exported_reads_rax

// rcx is an argument register, but strlen, a standard C library function,
// takes one argument and is not variadic: it reads rdi only.
func fold_libc_prototype
        push    rbx
        cmp     edi, 10
        jl      1f
        mov     ecx, 3
1:      call    strlen@PLT
        pop     rbx
        ret
endfunc fold_libc_prototype

// memset takes three arguments: it reads rdx.
func keep_libc_argument
        push    rbx
        cmp     edi, 10
        jl      1f
        mov     edx, 3
1:      call    memset@PLT
        xor     edx, edx
        pop     rbx
        ret
endfunc keep_libc_argument

// sprintf is variadic: it may read every argument register, not only the
// two named arguments.
func keep_libc_variadic
        push    rbx
        cmp     edi, 10
        jl      1f
        mov     ecx, 3
1:      call    sprintf@PLT
        pop     rbx
        ret
endfunc keep_libc_variadic

// A variadic function reads al.
func keep_libc_variadic_al
        push    rbx
        cmp     edi, 10
        jl      1f
        mov     eax, 3
1:      call    sprintf@PLT
        mov     eax, 0
        pop     rbx
        ret
endfunc keep_libc_variadic_al

// rcx is read after the join.
func keep_read_after_join
        cmp     edi, 10
        jl      1f
        mov     ecx, edi
        imul    ecx, edi
1:      lea     eax, [rcx + 1]
        ret
endfunc keep_read_after_join

// rax is the return value.
func keep_returned
        cmp     edi, 10
        jl      1f
        mov     eax, 5
1:      ret
endfunc keep_returned

// A caller reads rbx (callee-saved) after the return.
func keep_callee_saved
        cmp     edi, 10
        jl      1f
        mov     ebx, 3
1:      mov     eax, 1
        ret
endfunc keep_callee_saved

// al (the number of vector registers of a variadic call) is an argument
// of the call. After the call, rax is not read again: only the call reads
// it.
func keep_call_argument
        push    rbx
        cmp     edi, 10
        jl      1f
        mov     eax, 3
1:      call    ext_call
        mov     eax, 0
        pop     rbx
        ret
endfunc keep_call_argument

// r11 (not an argument) is read after a call: the callee may leave it as
// it was.
func keep_read_after_call
        push    rbx
        cmp     edi, 10
        jl      1f
        mov     r11d, 3
1:      call    ext_call
        lea     eax, [r11 + 1]
        pop     rbx
        ret
endfunc keep_read_after_call

// rsi is an argument of the tail call (and not a register a caller reads
// after a return).
func keep_tail_call_argument
        cmp     edi, 10
        jl      1f
        mov     esi, 3
1:      mov     edi, 1
        jmp     ext_call
endfunc keep_tail_call_argument

// The flags differ after the join and sete reads them.
func keep_flags_read
        cmp     edi, 10
        jl      1f
        cmp     esi, 0
1:      sete    al
        movzx   eax, al
        ret
endfunc keep_flags_read

// The load goes through an argument: it may fault.
func keep_unknown_pointer_load
        cmp     edi, 10
        jl      1f
        mov     ecx, dword ptr [rsi]
1:      mov     eax, 1
        ret
endfunc keep_unknown_pointer_load

// The load reads past the 4-byte object the GOT slot points to.
func keep_got_load_past_object
        mov     rax, qword ptr [rip + gvar@GOTPCREL]
        cmp     edi, 10
        jl      1f
        mov     ecx, dword ptr [rax + 8]
1:      mov     eax, 1
        ret
endfunc keep_got_load_past_object

// r8 is loaded from the GOT slot on one way in, and from anywhere on the
// other (the instruction is the same, its address is not): it is not
// known to point to the object, and the load through it may fault. The
// way with the constant address is the shorter one (in blocks), which
// the prover sees first.
func keep_got_load_on_one_way
        test    esi, esi
        je      2f
        lea     r10, [rip + gvar@GOTPCREL]
        jmp     3f
2:      mov     r10, rdx
        jmp     4f
4:      add     r10, 16
        jmp     5f
5:      add     r10, 16
3:      mov     r8, qword ptr [r10]
        cmp     edi, 10
        jl      1f
        mov     r9d, dword ptr [r8]
1:      mov     eax, 1
        ret
endfunc keep_got_load_on_one_way

// r10 holds 16 on the way in, an immediate: the library is analysed at
// address 0, where 16 is in its first segment, but it runs elsewhere, and
// a load from address 16 faults.
func keep_load_absolute
        mov     r10d, 16
        cmp     edi, 10
        jl      1f
        mov     r11d, dword ptr [r10]
1:      mov     eax, 1
        ret
endfunc keep_load_absolute

// The same with the immediate on the side.
func keep_load_absolute_side
        cmp     edi, 10
        jl      1f
        mov     r10, 16
        mov     r11d, dword ptr [r10]
1:      mov     eax, 1
        ret
endfunc keep_load_absolute_side

// The same with the immediate as the address of the load ([disp32], no
// base register).
func keep_load_absolute_disp
        cmp     edi, 10
        jl      1f
        mov     r11d, dword ptr [16]
1:      mov     eax, 1
        ret
endfunc keep_load_absolute_disp

// r10 holds the address of gvar before the call, but the callee writes
// r10 (a register a callee need not keep), so the load after the call
// may fault.
func keep_got_load_across_call
        push    rbx
        mov     r10, qword ptr [rip + gvar@GOTPCREL]
        call    helper_writes_r10
        cmp     eax, 10
        jl      1f
        mov     r11d, dword ptr [r10]
1:      mov     eax, 1
        pop     rbx
        ret
endfunc keep_got_load_across_call

// A store is not only a register write (rcx is, and it is dead). On x86
// the store is a mov, like a register write; it goes to an object that a
// GOT slot points to, so it cannot fault either.
func keep_store
        mov     rax, qword ptr [rip + gvar@GOTPCREL]
        cmp     edi, 10
        jl      1f
        mov     dword ptr [rax], edi
        mov     ecx, 1
1:      mov     eax, 1
        ret
endfunc keep_store

// idiv traps when esi is 0 (rax and rdx are dead after the join).
func keep_division
        cmp     edi, 10
        jl      1f
        mov     eax, edi
        cdq
        idiv    esi
1:      mov     eax, 1
        mov     edx, 0
        ret
endfunc keep_division

// mov cl writes only the low byte of rcx: the rest, written on one side,
// is read after the join.
func keep_partial_write
        cmp     edi, 10
        jl      1f
        mov     ecx, edi
        imul    ecx, edi
1:      mov     cl, 1
        mov     eax, ecx
        ret
endfunc keep_partial_write

// mov cl writes only the low byte of rcx, on one side: rcx is changed
// there (as rsi is, which is dead), and read after the join.
func keep_partial_side_write
        cmp     edi, 10
        jl      1f
        mov     cl, 1
        mov     esi, 2
1:      mov     eax, ecx
        ret
endfunc keep_partial_side_write

// mov al changes the address in rax: the load may fault.
func keep_partial_write_address
        lea     rax, [rip + hvar]
        cmp     edi, 10
        jl      1f
        mov     al, 0x40
        mov     ecx, dword ptr [rax]
1:      mov     eax, 1
        ret
endfunc keep_partial_write_address

// setb cl writes only the low byte of rcx, and movzx reads only that byte
// (VEX gets all of rcx and narrows it): the rest of rcx, written on one
// side, is not read after the join.
func fold_partial_write
        cmp     edi, 10
        jl      1f
        mov     ecx, edi
        imul    ecx, edi
1:      cmp     esi, 1
        setb    cl
        movzx   eax, cl
        ret
endfunc fold_partial_write

// inc keeps CF (the flags are written on one side), and nothing reads CF
// after the join.
func fold_inc_keeps_carry
        mov     eax, esi
        cmp     edi, 10
        jl      1f
        mov     ecx, edi
        imul    ecx, edi
1:      inc     eax
        ret
endfunc fold_inc_keeps_carry

// inc keeps CF, which differs after the join, and setb reads it.
func keep_carry_after_inc
        xor     eax, eax
        cmp     edi, 10
        jl      1f
        add     esi, esi
1:      inc     r8d
        setb    al
        ret
endfunc keep_carry_after_inc

// adc reads CF, which differs after the join.
func keep_carry_read
        xor     eax, eax
        cmp     edi, 10
        jl      1f
        add     esi, esi
1:      adc     eax, 0
        ret
endfunc keep_carry_read

// shl by cl keeps the flags when cl is 0 (VEX chooses between the old and
// the new flags): sete reads them after the join.
func keep_flags_shift
        mov     ecx, esi
        xor     eax, eax
        cmp     edi, 10
        jl      1f
        cmp     edx, 0
1:      shl     r8d, cl
        sete    al
        ret
endfunc keep_flags_shift

// A call reads al (the number of vector registers of a variadic call),
// not the rest of rax: rax is written on one side, al is written on both
// paths before the call, and rax is written again after it.
func fold_call_reads_al
        push    rbx
        cmp     edi, 10
        jl      1f
        mov     eax, edi
        imul    eax, edi
1:      mov     al, 0
        call    ext_call
        mov     eax, 0
        pop     rbx
        ret
endfunc fold_call_reads_al

// al alone is written on one side, and the call reads it.
func keep_call_argument_al
        push    rbx
        cmp     edi, 10
        jl      1f
        mov     al, 3
1:      call    ext_call
        mov     eax, 0
        pop     rbx
        ret
endfunc keep_call_argument_al

        .bss
        .globl  gvar
        .type   gvar, @object
        .size   gvar, 4
        .p2align 2
gvar:   .zero   4

// Not exported, so its address is a constant offset from the code.
        .hidden hvar
        .type   hvar, @object
        .size   hvar, 4
        .p2align 2
hvar:   .zero   4

        .section .note.GNU-stack, "", @progbits
