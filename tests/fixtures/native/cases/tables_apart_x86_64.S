// The cases of tables_apart.S for x86-64 (same names, same rules, same
// builds: cases/x86_64/libtables_NAME.so from CASE_NAME).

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

        .macro address tab
        lea     r11, [rip + \tab]
        .endm

// The jump through the table at r11, its two entries, and the branch.
        .macro jump a, b, c
        xor     eax, eax
        test    edi, edi
        sete    al
        mov     r10, qword ptr [r11 + rax * 8]
        mov     ecx, 9
        jmp     r10
\a:     mov     ecx, 5
        jmp     \c
\b:     mov     ecx, 5
        jmp     \c
\c:     cmp     ecx, 5
        jne     1f
        xor     eax, eax
        ret
1:      mov     eax, -1
        ret
        .endm

// The same, but the branch at each entry holds only if the jump gets
// there (tables_x86_64.S): code outside the file may get there with
// anything in ecx.
        .macro ejump a, b, c
        xor     eax, eax
        test    edi, edi
        sete    al
        mov     r10, qword ptr [r11 + rax * 8]
        mov     ecx, 9
        jmp     r10
\a:     cmp     ecx, 9
        jne     \c
        mov     eax, 1
        ret
\b:     cmp     ecx, 9
        jne     \c
        mov     eax, 2
        ret
\c:     mov     eax, -1
        ret
        .endm

// A table of the two entries, named (a local symbol starts it), and a
// slot of zeros after it: no table starts where another ends.
        .macro table name, a, b
        .data
        .p2align 3
\name:  .quad   \a, \b
        .quad   0
        .text
        .endm

// Never in a frame: kept, though the cases below read stale bytes.
func opaque_table_unspilled
        address tab_unspilled
        jump    .Lna, .Lnb, .Lnc
endfunc opaque_table_unspilled
        table   tab_unspilled, .Lna, .Lnb

#if defined(CASE_PADS)

// Its address in a callee-saved register at a call that may throw: the
// unwinder resumes at the landing pad below, which its LSDA names, with
// rbx as it was at the call; the pad writes through it.
func keep_table_saved
        .cfi_startproc
        .cfi_personality 0x9b, DW.ref.table_personality
        .cfi_lsda 0x1b, .Lsaved_lsda
        push    rbx
        .cfi_def_cfa_offset 16
        .cfi_offset rbx, -16
        address tab_saved
        mov     rbx, r11
.Lsaved_call:
        call    table_sink
.Lsaved_after:
        mov     r11, rbx
        pop     rbx
        .cfi_def_cfa_offset 8
        xor     edi, edi
        jump    .Lva, .Lvb, .Lvc
table_pad:
        .cfi_def_cfa_offset 16
        mov     qword ptr [rbx + 8], rsi
        pop     rbx
        ret
        .cfi_endproc
endfunc keep_table_saved
        table   tab_saved, .Lva, .Lvb

        .section .gcc_except_table,"a",@progbits
.Lsaved_lsda:
        .byte   0xff                    // landing pads from the function's start
        .byte   0xff                    // no type table
        .byte   0x01                    // call sites: uleb128
        .uleb128 .Lsaved_cse - .Lsaved_css
.Lsaved_css:
        .uleb128 .Lsaved_call - keep_table_saved
        .uleb128 .Lsaved_after - .Lsaved_call
        .uleb128 table_pad - keep_table_saved
        .byte   0                       // a cleanup
.Lsaved_cse:
        .data
        .p2align 3
        .hidden DW.ref.table_personality
DW.ref.table_personality:
        .quad   table_personality
        .text

func table_personality
        ret
endfunc table_personality

        .hidden table_sink
func table_sink
        ret
endfunc table_sink

// Its address in a slot of the frame at a call that may throw: the
// landing pad reads the slot and writes through it (nothing jumps to the
// pad, so angr does not decode it).
func keep_table_pad_frame
        .cfi_startproc
        .cfi_personality 0x9b, DW.ref.table_personality
        .cfi_lsda 0x1b, .Lframe_lsda
        sub     rsp, 24
        .cfi_def_cfa_offset 32
        address tab_pad_frame
        mov     qword ptr [rsp + 8], r11
.Lframe_call:
        call    table_sink
.Lframe_after:
        add     rsp, 24
        .cfi_def_cfa_offset 8
        xor     edi, edi
        address tab_pad_frame
        jump    .Lpfa, .Lpfb, .Lpfc
table_frame_pad:
        .cfi_def_cfa_offset 32
        mov     r9, qword ptr [rsp + 8]
        mov     qword ptr [r9 + 8], rsi
        add     rsp, 24
        ret
        .cfi_endproc
endfunc keep_table_pad_frame
        table   tab_pad_frame, .Lpfa, .Lpfb

        .section .gcc_except_table,"a",@progbits
.Lframe_lsda:
        .byte   0xff                    // landing pads from the function's start
        .byte   0xff                    // no type table
        .byte   0x01                    // call sites: uleb128
        .uleb128 .Lframe_cse - .Lframe_css
.Lframe_css:
        .uleb128 .Lframe_call - keep_table_pad_frame
        .uleb128 .Lframe_after - .Lframe_call
        .uleb128 table_frame_pad - keep_table_pad_frame
        .byte   0                       // a cleanup
.Lframe_cse:
        .text

// An entry is a landing pad that its LSDA names: the unwinder may
// resume there, with anything in ecx, though no code refers to it.
func keep_table_entry_pad
        .cfi_startproc
        .cfi_personality 0x9b, DW.ref.table_personality
        .cfi_lsda 0x1b, .Lentry_lsda
        push    rbx
        .cfi_def_cfa_offset 16
        .cfi_offset rbx, -16
        mov     ebx, edi
.Lentry_call:
        call    table_sink
.Lentry_after:
        mov     edi, ebx
        pop     rbx
        .cfi_def_cfa_offset 8
        address tab_entry_pad
        ejump   .Lepa, .Lepb, .Lepc
        .cfi_endproc
endfunc keep_table_entry_pad
        table   tab_entry_pad, .Lepa, .Lepb

        .section .gcc_except_table,"a",@progbits
.Lentry_lsda:
        .byte   0xff                    // landing pads from the function's start
        .byte   0xff                    // no type table
        .byte   0x01                    // call sites: uleb128
        .uleb128 .Lentry_cse - .Lentry_css
.Lentry_css:
        .uleb128 .Lentry_call - keep_table_entry_pad
        .uleb128 .Lentry_after - .Lentry_call
        .uleb128 .Lepa - keep_table_entry_pad
        .byte   0                       // a cleanup
.Lentry_cse:
        .text

#elif defined(CASE_BELOW)

// A callee leaves its address below the caller's stack pointer, over a
// byte the caller wrote there; the caller reads it back and writes
// through it.
func keep_table_below
        mov     qword ptr [rsp - 16], 0
        call    table_leave
        mov     r9, qword ptr [rsp - 16]
        mov     qword ptr [r9 + 8], rsi
        xor     edi, edi
        address tab_below
        jump    .Lbea, .Lbeb, .Lbec
endfunc keep_table_below
        table   tab_below, .Lbea, .Lbeb

        .hidden table_leave
func table_leave
        sub     rsp, 16
        address tab_below
        mov     qword ptr [rsp + 8], r11
        add     rsp, 16
        ret
endfunc table_leave

#elif defined(CASE_UNINIT)

// A callee leaves its address where the caller's frame then grows; the
// caller reads that byte, which it never wrote, and writes through it.
func keep_table_uninit
        call    table_leave_uninit
        sub     rsp, 24
        mov     r9, qword ptr [rsp + 8]
        mov     qword ptr [r9 + 8], rsi
        add     rsp, 24
        xor     edi, edi
        address tab_uninit
        jump    .Luia, .Luib, .Luic
endfunc keep_table_uninit
        table   tab_uninit, .Luia, .Luib

        .hidden table_leave_uninit
func table_leave_uninit
        sub     rsp, 16
        address tab_uninit
        mov     qword ptr [rsp + 8], r11
        add     rsp, 16
        ret
endfunc table_leave_uninit

#elif defined(CASE_ONE_WAY)

// A callee leaves its address where the caller's frame then grows; the
// caller writes that byte on one way only, then reads it and writes
// through it.
func keep_table_one_way
        call    table_leave_one_way
        sub     rsp, 24
        test    edx, edx
        jz      2f
        mov     qword ptr [rsp + 8], 0
2:      mov     r9, qword ptr [rsp + 8]
        mov     qword ptr [r9 + 8], rsi
        add     rsp, 24
        xor     edi, edi
        address tab_one_way
        jump    .Lowa, .Lowb, .Lowc
endfunc keep_table_one_way
        table   tab_one_way, .Lowa, .Lowb

        .hidden table_leave_one_way
func table_leave_one_way
        sub     rsp, 16
        address tab_one_way
        mov     qword ptr [rsp + 8], r11
        add     rsp, 16
        ret
endfunc table_leave_one_way

#elif defined(CASE_ANY_SLOT)

// Its address in a slot of the frame, read back at an offset the caller
// picks, and written through.
func keep_table_any_slot
        sub     rsp, 24
        address tab_any_slot
        mov     qword ptr [rsp + 8], r11
        mov     r9, qword ptr [rsp + rdx]
        mov     qword ptr [r9 + 8], rsi
        add     rsp, 24
        xor     edi, edi
        address tab_any_slot
        jump    .Lasa, .Lasb, .Lasc
endfunc keep_table_any_slot
        table   tab_any_slot, .Lasa, .Lasb

#elif defined(CASE_PAST_CALLER)

// Its address passed on the stack to a function that calls another,
// which reads it past its caller's frame and writes through it.
func keep_table_past_caller
        sub     rsp, 24
        address tab_past_caller
        mov     qword ptr [rsp], r11
        call    table_middle
        add     rsp, 24
        xor     edi, edi
        address tab_past_caller
        jump    .Lpca, .Lpcb, .Lpcc
endfunc keep_table_past_caller
        table   tab_past_caller, .Lpca, .Lpcb

        .hidden table_middle
func table_middle
        push    rbp
        call    table_deep
        pop     rbp
        ret
endfunc table_middle

        .hidden table_deep
func table_deep
        mov     r9, qword ptr [rsp + 24]
        mov     qword ptr [r9 + 8], rsi
        ret
endfunc table_deep

#elif defined(CASE_LOOSE)

// Its address in a slot at the stack pointer, which is one of two at a
// call: the callee reads it as its seventh argument and writes through it.
func keep_table_loose
        mov     r8, rsp
        address tab_loose
        sub     rsp, 16
        mov     qword ptr [rsp], r11
        test    edx, edx
        jz      2f
        sub     rsp, 16
        mov     qword ptr [rsp], r11
2:      call    table_seventh_loose
        mov     rsp, r8
        xor     edi, edi
        address tab_loose
        jump    .Llsa, .Llsb, .Llsc
endfunc keep_table_loose
        table   tab_loose, .Llsa, .Llsb

        .hidden table_seventh_loose
func table_seventh_loose
        mov     r9, qword ptr [rsp + 8]
        mov     qword ptr [r9 + 8], rsi
        ret
endfunc table_seventh_loose

#elif defined(CASE_LOOSE_OUT)

// The same with a function of another file.
func keep_table_loose_out
        mov     r8, rsp
        address tab_loose_out
        sub     rsp, 16
        mov     qword ptr [rsp], r11
        test    edx, edx
        jz      2f
        sub     rsp, 16
        mov     qword ptr [rsp], r11
2:      call    table_elsewhere
        mov     rsp, r8
        xor     edi, edi
        address tab_loose_out
        jump    .Lloa, .Llob, .Lloc
endfunc keep_table_loose_out
        table   tab_loose_out, .Lloa, .Llob

#elif defined(CASE_STALE_ARG)

// A callee leaves its address where the caller then makes room for a
// stack argument that it does not write; the next callee reads that
// argument and writes through it.
func keep_table_stale_arg
        call    table_leave_arg
        sub     rsp, 24
        call    table_seventh_stale
        add     rsp, 24
        xor     edi, edi
        address tab_stale_arg
        jump    .Lsta, .Lstb, .Lstc
endfunc keep_table_stale_arg
        table   tab_stale_arg, .Lsta, .Lstb

        .hidden table_leave_arg
func table_leave_arg
        sub     rsp, 16
        address tab_stale_arg
        mov     qword ptr [rsp], r11
        add     rsp, 16
        ret
endfunc table_leave_arg

        .hidden table_seventh_stale
func table_seventh_stale
        mov     r9, qword ptr [rsp + 8]
        mov     qword ptr [r9 + 8], rsi
        ret
endfunc table_seventh_stale

#elif defined(CASE_CALL_POINTER)

// Its address in a register at a call through a pointer: the callee may
// be code no block of the CFG holds.
func keep_table_call_pointer
        address tab_call_pointer
        call    qword ptr [rcx]
        address tab_call_pointer
        jump    .Lcpa, .Lcpb, .Lcpc
endfunc keep_table_call_pointer
        table   tab_call_pointer, .Lcpa, .Lcpb

#else
#error "define one CASE_NAME"
#endif
