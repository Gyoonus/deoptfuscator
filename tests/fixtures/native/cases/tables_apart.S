// Private tables (tables.S), with the assumption private_tables: the
// cases that drop more tables than their own, each built into a file of
// its own (cases/libtables_NAME.so, from CASE_NAME below), so that each
// still fails alone when its rule is removed
// (experiments/native_bcf/mutate.py):
//
// - PADS: this file names a personality routine in its unwinding tables:
//   the unwinder may resume at a landing pad, which angr may not decode,
//   with the callee-saved registers and the frame of a call: no table
//   whose address is in them at any call is kept. tables.S names none
//   (opaque_table_saved there). Nor is any entry of a table taken as
//   entered only by its jumps (keep_table_entry_pad: an entry is a pad).
// - BELOW, UNINIT, ONE_WAY: bytes of a frame that its function did not
//   write, since it got the frame or, below the stack pointer, since a
//   call, hold what other frames left there: any table whose address was
//   ever in a frame slot. So does a load from a frame at an offset not
//   known (ANY_SLOT), and a stack argument that its caller did not write
//   (STALE_ARG).
// - PAST_CALLER, LOOSE: a load past the caller's frame, or a stack
//   argument of a call whose stack pointer is not known, may read any
//   frame at any call; LOOSE_OUT: a function of another file called with
//   such a stack pointer may read any slot.
// - CALL_POINTER: a call whose target is not known may reach any
//   function, with any stack arguments.
//
// Each build also has opaque_table_unspilled, whose table is in no frame
// and kept. tables_apart_x86_64.S has the same cases for x86-64.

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

        .macro address tab
        adrp    x12, \tab
        add     x12, x12, :lo12:\tab
        .endm

// The jump through the table at x12, its two entries, and the branch.
        .macro jump a, b, c
        cmp     w0, #0
        cset    w9, eq
        ldr     x10, [x12, x9, lsl #3]
        mov     w8, #9
        br      x10
\a:     mov     w8, #5
        b       \c
\b:     mov     w8, #5
        b       \c
\c:     cmp     w8, #5
        b.ne    1f
        ret
1:      mov     w0, #-1
        ret
        .endm

// The same, but the branch at each entry holds only if the jump gets
// there (tables.S): code outside the file may get there with anything in
// w8.
        .macro ejump a, b, c
        cmp     w0, #0
        cset    w9, eq
        ldr     x10, [x12, x9, lsl #3]
        mov     w8, #9
        br      x10
\a:     cmp     w8, #9
        b.ne    \c
        mov     w0, #1
        ret
\b:     cmp     w8, #9
        b.ne    \c
        mov     w0, #2
        ret
\c:     mov     w0, #-1
        ret
        .endm

// A table of the two entries, named (a local symbol starts it), and a
// slot of zeros after it: no table starts where another ends, so each
// case drops its own table only.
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
// x19 as it was at the call; the pad writes through it.
func keep_table_saved
        .cfi_startproc
        .cfi_personality 0x9b, DW.ref.table_personality
        .cfi_lsda 0x1b, .Lsaved_lsda
        stp     x29, x30, [sp, #-32]!
        .cfi_def_cfa_offset 32
        .cfi_offset w30, -24
        .cfi_offset w29, -32
        str     x19, [sp, #16]
        .cfi_offset w19, -16
        address tab_saved
        mov     x19, x12
.Lsaved_call:
        bl      table_sink
.Lsaved_after:
        mov     x12, x19
        ldr     x19, [sp, #16]
        ldp     x29, x30, [sp], #32
        mov     w0, wzr
        jump    .Lva, .Lvb, .Lvc
table_pad:
        str     x1, [x19, #8]
        ret
        .cfi_endproc
endfunc keep_table_saved
        table   tab_saved, .Lva, .Lvb

        .section .gcc_except_table,"a",%progbits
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
// landing pad reads the slot and writes through it. The pad is words that
// a load reads (angr takes them as data, and does not decode them).
func keep_table_pad_frame
        .cfi_startproc
        .cfi_personality 0x9b, DW.ref.table_personality
        .cfi_lsda 0x1b, .Lframe_lsda
        stp     x29, x30, [sp, #-32]!
        .cfi_def_cfa_offset 32
        .cfi_offset w30, -24
        .cfi_offset w29, -32
        ldr     x9, table_frame_pad
        address tab_pad_frame
        str     x12, [sp, #16]
.Lframe_call:
        bl      table_sink
.Lframe_after:
        ldp     x29, x30, [sp], #32
        mov     w0, wzr
        address tab_pad_frame
        jump    .Lpfa, .Lpfb, .Lpfc
        .p2align 3
table_frame_pad:
        .word   0xf9400be9              // ldr x9, [sp, #16]
        .word   0xf9000521              // str x1, [x9, #8]
        .word   0xd65f03c0              // ret
        .cfi_endproc
endfunc keep_table_pad_frame
        table   tab_pad_frame, .Lpfa, .Lpfb

        .section .gcc_except_table,"a",%progbits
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
// resume there, with anything in w8, though no code refers to it.
func keep_table_entry_pad
        .cfi_startproc
        .cfi_personality 0x9b, DW.ref.table_personality
        .cfi_lsda 0x1b, .Lentry_lsda
        stp     x29, x30, [sp, #-32]!
        .cfi_def_cfa_offset 32
        .cfi_offset w30, -24
        .cfi_offset w29, -32
        str     w0, [sp, #16]
.Lentry_call:
        bl      table_sink
.Lentry_after:
        ldr     w0, [sp, #16]
        ldp     x29, x30, [sp], #32
        address tab_entry_pad
        ejump   .Lepa, .Lepb, .Lepc
        .cfi_endproc
endfunc keep_table_entry_pad
        table   tab_entry_pad, .Lepa, .Lepb

        .section .gcc_except_table,"a",%progbits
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
        stp     x29, x30, [sp, #-16]!
        str     xzr, [sp, #-8]
        bl      table_leave
        ldur    x9, [sp, #-8]
        str     x1, [x9, #8]
        ldp     x29, x30, [sp], #16
        mov     w0, wzr
        address tab_below
        jump    .Lbea, .Lbeb, .Lbec
endfunc keep_table_below
        table   tab_below, .Lbea, .Lbeb

        .hidden table_leave
func table_leave
        sub     sp, sp, #16
        address tab_below
        str     x12, [sp, #8]
        add     sp, sp, #16
        ret
endfunc table_leave

#elif defined(CASE_UNINIT)

// A callee leaves its address where the caller's frame then grows; the
// caller reads that byte, which it never wrote, and writes through it.
func keep_table_uninit
        stp     x29, x30, [sp, #-16]!
        bl      table_leave_uninit
        sub     sp, sp, #16
        ldr     x9, [sp, #8]
        str     x1, [x9, #8]
        add     sp, sp, #16
        ldp     x29, x30, [sp], #16
        mov     w0, wzr
        address tab_uninit
        jump    .Luia, .Luib, .Luic
endfunc keep_table_uninit
        table   tab_uninit, .Luia, .Luib

        .hidden table_leave_uninit
func table_leave_uninit
        sub     sp, sp, #16
        address tab_uninit
        str     x12, [sp, #8]
        add     sp, sp, #16
        ret
endfunc table_leave_uninit

#elif defined(CASE_ONE_WAY)

// A callee leaves its address where the caller's frame then grows; the
// caller writes that byte on one way only, then reads it and writes
// through it.
func keep_table_one_way
        stp     x29, x30, [sp, #-16]!
        bl      table_leave_one_way
        sub     sp, sp, #16
        cbz     w2, 2f
        str     xzr, [sp, #8]
2:      ldr     x9, [sp, #8]
        str     x1, [x9, #8]
        add     sp, sp, #16
        ldp     x29, x30, [sp], #16
        mov     w0, wzr
        address tab_one_way
        jump    .Lowa, .Lowb, .Lowc
endfunc keep_table_one_way
        table   tab_one_way, .Lowa, .Lowb

        .hidden table_leave_one_way
func table_leave_one_way
        sub     sp, sp, #16
        address tab_one_way
        str     x12, [sp, #8]
        add     sp, sp, #16
        ret
endfunc table_leave_one_way

#elif defined(CASE_ANY_SLOT)

// Its address in a slot of the frame, read back at an offset the caller
// picks, and written through.
func keep_table_any_slot
        stp     x29, x30, [sp, #-32]!
        address tab_any_slot
        str     x12, [sp, #16]
        add     x9, sp, x2
        ldr     x9, [x9]
        str     x1, [x9, #8]
        ldp     x29, x30, [sp], #32
        mov     w0, wzr
        address tab_any_slot
        jump    .Lasa, .Lasb, .Lasc
endfunc keep_table_any_slot
        table   tab_any_slot, .Lasa, .Lasb

#elif defined(CASE_PAST_CALLER)

// Its address passed on the stack to a function that calls another,
// which reads it past its caller's frame and writes through it.
func keep_table_past_caller
        stp     x29, x30, [sp, #-16]!
        sub     sp, sp, #16
        address tab_past_caller
        str     x12, [sp]
        bl      table_middle
        add     sp, sp, #16
        ldp     x29, x30, [sp], #16
        mov     w0, wzr
        address tab_past_caller
        jump    .Lpca, .Lpcb, .Lpcc
endfunc keep_table_past_caller
        table   tab_past_caller, .Lpca, .Lpcb

        .hidden table_middle
func table_middle
        stp     x29, x30, [sp, #-16]!
        bl      table_deep
        ldp     x29, x30, [sp], #16
        ret
endfunc table_middle

        .hidden table_deep
func table_deep
        ldr     x9, [sp, #16]
        str     x1, [x9, #8]
        ret
endfunc table_deep

#elif defined(CASE_LOOSE)

// Its address in a slot at the stack pointer, which is one of two at a
// call: the callee reads it as its ninth argument and writes through it.
func keep_table_loose
        stp     x29, x30, [sp, #-16]!
        mov     x13, sp
        address tab_loose
        sub     sp, sp, #16
        str     x12, [sp]
        cbz     w2, 2f
        sub     sp, sp, #16
        str     x12, [sp]
2:      bl      table_ninth_loose
        mov     sp, x13
        ldp     x29, x30, [sp], #16
        mov     w0, wzr
        address tab_loose
        jump    .Llsa, .Llsb, .Llsc
endfunc keep_table_loose
        table   tab_loose, .Llsa, .Llsb

        .hidden table_ninth_loose
func table_ninth_loose
        ldr     x9, [sp]
        str     x1, [x9, #8]
        ret
endfunc table_ninth_loose

#elif defined(CASE_LOOSE_OUT)

// The same with a function of another file.
func keep_table_loose_out
        stp     x29, x30, [sp, #-16]!
        mov     x13, sp
        address tab_loose_out
        sub     sp, sp, #16
        str     x12, [sp]
        cbz     w2, 2f
        sub     sp, sp, #16
        str     x12, [sp]
2:      bl      table_elsewhere
        mov     sp, x13
        ldp     x29, x30, [sp], #16
        mov     w0, wzr
        address tab_loose_out
        jump    .Lloa, .Llob, .Lloc
endfunc keep_table_loose_out
        table   tab_loose_out, .Lloa, .Llob

#elif defined(CASE_STALE_ARG)

// A callee leaves its address where the caller then makes room for a
// stack argument that it does not write; the next callee reads that
// argument and writes through it.
func keep_table_stale_arg
        stp     x29, x30, [sp, #-16]!
        bl      table_leave_arg
        sub     sp, sp, #16
        bl      table_ninth_stale
        add     sp, sp, #16
        ldp     x29, x30, [sp], #16
        mov     w0, wzr
        address tab_stale_arg
        jump    .Lsta, .Lstb, .Lstc
endfunc keep_table_stale_arg
        table   tab_stale_arg, .Lsta, .Lstb

        .hidden table_leave_arg
func table_leave_arg
        sub     sp, sp, #16
        address tab_stale_arg
        str     x12, [sp]
        add     sp, sp, #16
        ret
endfunc table_leave_arg

        .hidden table_ninth_stale
func table_ninth_stale
        ldr     x9, [sp]
        str     x1, [x9, #8]
        ret
endfunc table_ninth_stale

#elif defined(CASE_CALL_POINTER)

// Its address in a register at a call through a pointer: the callee may
// be code no block of the CFG holds.
func keep_table_call_pointer
        stp     x29, x30, [sp, #-16]!
        address tab_call_pointer
        ldr     x9, [x3]
        blr     x9
        ldp     x29, x30, [sp], #16
        address tab_call_pointer
        jump    .Lcpa, .Lcpb, .Lcpc
endfunc keep_table_call_pointer
        table   tab_call_pointer, .Lcpa, .Lcpb

#else
#error "define one CASE_NAME"
#endif
