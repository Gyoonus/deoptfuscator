// Private tables (src/deopt/native/private.py), with the assumption
// private_tables (TABLES): a table of addresses in writable data, filled by
// the dynamic linker (R_AARCH64_RELATIVE), is taken to keep them when no
// code of the file writes it and no address in it leaves the code.
//
// Every function jumps through a table of its own, to entry 0 or 1 (w0 == 0
// picks 1). w8 is 9 at the jump and 5 at both entries, so the branch after
// them is constant if the jump goes only where the table says; an address
// written into the table (one 4 bytes into an entry, past its mov) gets
// there with w8 = 9. The opaque_* branch is patched with the assumption;
// every keep_* table is not kept, each by one rule of the check
// (experiments/native_bcf/mutate.py), so no keep_* branch is patched.
// Without the assumption no table is kept (tests/test_native.py).
//
// The functions with entries (ejump) test w8 at each entry instead: 9 if
// only the jump gets there. Both branches of opaque_table_entries are
// patched: its table is kept and nothing else refers to its entries. Each
// keep_table_entry_* table is kept, but code outside the file may enter
// its entries, each case by one rule (Check.leaving and entered in
// private.py): an entry passed to a call, another relocation, code that
// angr saw refer to them, code not analysed that makes their address or
// jumps to them; tables_apart.S has a landing pad (PADS).
//
// Built into cases/libtables.so; tables_x86_64.S has the cases for x86-64.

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

// The same jump, with entries that test what it left in w8: 9 if only the
// jump gets there. Code outside the file that got an entry may get there
// with anything in w8.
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

func opaque_table_private
        address tab_private
        jump    .Lpa, .Lpb, .Lpc
endfunc opaque_table_private
        table   tab_private, .Lpa, .Lpb

// Written at its entry 1.
func keep_table_store
        address tab_store
        str     x1, [x12, #8]
        jump    .Lsa, .Lsb, .Lsc
endfunc keep_table_store
        table   tab_store, .Lsa, .Lsb

// Written at an entry the caller picks.
func keep_table_store_index
        address tab_index
        str     x1, [x12, x2, lsl #3]
        jump    .Lia, .Lib, .Lic
endfunc keep_table_store_index
        table   tab_index, .Lia, .Lib

// Written back from its end: an address just past a table (where the next
// table's symbol starts) plus an unknown offset may be in it.
func keep_table_store_end
        address tab_end
        add     x13, x12, #16
        sub     x13, x13, x2, lsl #3
        str     x1, [x13]
        jump    .Lea, .Leb, .Lec
endfunc keep_table_store_end
        table   tab_end, .Lea, .Leb

// Its address stored in data, where other code may read it.
func keep_table_stored
        address tab_stored
        adrp    x13, table_slot
        str     x12, [x13, :lo12:table_slot]
        jump    .Lda, .Ldb, .Ldc
endfunc keep_table_stored
        table   tab_stored, .Lda, .Ldb

// Its address passed to a call.
func keep_table_call
        stp     x29, x30, [sp, #-16]!
        address tab_call
        mov     x0, x12
        bl      table_sink
        ldp     x29, x30, [sp], #16
        mov     w0, wzr
        address tab_call
        jump    .Lca, .Lcb, .Lcc
endfunc keep_table_call
        table   tab_call, .Lca, .Lcb

// Its address passed to a tail call, on one way.
func keep_table_tail_call
        address tab_tail
        cbz     w2, 2f
        mov     x0, x12
        b       table_sink
2:
        jump    .Lta, .Ltb, .Ltc
endfunc keep_table_tail_call
        table   tab_tail, .Lta, .Ltb

func keep_table_returned
        address tab_returned
        jump    .Lra, .Lrb, .Lrc
endfunc keep_table_returned
        table   tab_returned, .Lra, .Lrb

// Returns the address of keep_table_returned's table.
func table_of_returned
        address tab_returned
        mov     x0, x12
        ret
endfunc table_of_returned

// A slot of data holds its address (a relocation points into it).
func keep_table_reloc
        address tab_reloc
        jump    .Lla, .Llb, .Llc
endfunc keep_table_reloc
        table   tab_reloc, .Lla, .Llb

// Exported (protected: the file's own code reaches this copy): other files
// can name it.
func keep_table_exported
        address tab_exported
        jump    .Lxa, .Lxb, .Lxc
endfunc keep_table_exported
        .globl  tab_exported
        .protected tab_exported
        .type   tab_exported, %object
        .size   tab_exported, 16
        table   tab_exported, .Lxa, .Lxb

// Its address in a slot of a frame whose address is passed to a call,
// which reads it there and writes through it.
func keep_table_frame
        stp     x29, x30, [sp, #-32]!
        address tab_frame
        str     x12, [sp, #16]
        add     x0, sp, #16
        bl      table_through
        ldp     x29, x30, [sp], #32
        mov     w0, wzr
        address tab_frame
        jump    .Lfa, .Lfb, .Lfc
endfunc keep_table_frame
        table   tab_frame, .Lfa, .Lfb

        .hidden table_through
func table_through
        ldr     x9, [x0]
        str     x1, [x9, #8]
        ret
endfunc table_through

// Its address passed as a ninth argument, on the stack, to a function that
// writes through it.
func keep_table_stack_arg
        stp     x29, x30, [sp, #-16]!
        sub     sp, sp, #16
        address tab_stack
        str     x12, [sp]
        bl      table_ninth
        add     sp, sp, #16
        ldp     x29, x30, [sp], #16
        mov     w0, wzr
        address tab_stack
        jump    .Lka, .Lkb, .Lkc
endfunc keep_table_stack_arg
        table   tab_stack, .Lka, .Lkb

        .hidden table_ninth
func table_ninth
        ldr     x9, [sp]
        str     x1, [x9, #8]
        ret
endfunc table_ninth

// Its address passed as a ninth argument to a function of another file.
func keep_table_stack_out
        stp     x29, x30, [sp, #-16]!
        sub     sp, sp, #16
        address tab_out
        str     x12, [sp]
        bl      table_elsewhere
        add     sp, sp, #16
        ldp     x29, x30, [sp], #16
        mov     w0, wzr
        address tab_out
        jump    .Loa, .Lob, .Loc
endfunc keep_table_stack_out
        table   tab_out, .Loa, .Lob

// In a callee-saved register across a call, in a file with no landing
// pad (no personality routine): kept.
func opaque_table_saved
        stp     x29, x30, [sp, #-32]!
        str     x19, [sp, #16]
        address tab_saved
        mov     x19, x12
        bl      table_nothing
        mov     x12, x19
        ldr     x19, [sp, #16]
        ldp     x29, x30, [sp], #32
        jump    .Lsva, .Lsvb, .Lsvc
endfunc opaque_table_saved
        table   tab_saved, .Lsva, .Lsvb

        .hidden table_nothing
func table_nothing
        ret
endfunc table_nothing

// Its address in a register at a call to a function that returns past
// the instruction after the call, to a store that only that way reaches
// (x9 is not kept across a call by the convention, but by this callee).
func keep_table_moved
        address tab_moved
        jump    .Lma, .Lmb, .Lmc
endfunc keep_table_moved
        table   tab_moved, .Lma, .Lmb

func table_mover
        stp     x29, x30, [sp, #-16]!
        address tab_moved
        mov     x9, x12
        bl      table_skip
        b       1f                      // skipped
        str     x1, [x9, #8]
1:      ldp     x29, x30, [sp], #16
        ret
endfunc table_mover

        .hidden table_skip
func table_skip
        add     x30, x30, #4
        ret
endfunc table_skip

// Its address live at a jump whose targets cannot be listed.
func keep_table_jumped
        address tab_jumped
        jump    .Lja, .Ljb, .Ljc
endfunc keep_table_jumped
        table   tab_jumped, .Lja, .Ljb

func table_jumper
        address tab_jumped
        ldr     x11, [x0]
        br      x11
endfunc table_jumper

// Its address passed to the kernel: read(0, table, 16) writes it.
func keep_table_syscall
        address tab_syscall
        jump    .Lya, .Lyb, .Lyc
endfunc keep_table_syscall
        table   tab_syscall, .Lya, .Lyb

func table_read
        address tab_syscall
        mov     x1, x12
        mov     x0, xzr
        mov     x2, #16
        mov     x8, #63
        svc     #0
        ret
endfunc table_read

// Its address live at a trap: a signal handler may read the register.
func keep_table_trap
        address tab_trap
        jump    .Lpta, .Lptb, .Lptc
endfunc keep_table_trap
        table   tab_trap, .Lpta, .Lptb

func table_trap
        address tab_trap
        brk     #0
        ret
endfunc table_trap

// An address in it made in code that no block of the CFG holds: words
// in the text that a load reads (angr takes them as data), reached by a
// jump whose targets cannot be listed. They are adrp x12, tab_hidden;
// add x12, x12, :lo12:tab_hidden; then str x1, [x12, #8]; ret, which
// angr finds and runs from a register it does not know.
func keep_table_hidden
        address tab_hidden
        jump    .Lha, .Lhb, .Lhc
endfunc keep_table_hidden
        // On a page of its own: an adrp names a page, not a table.
        .data
        .p2align 12
        .text
        table   tab_hidden, .Lha, .Lhb
        .data
        .p2align 12
        .text

func table_hider
        ldr     x9, .Lhide
        ldr     x11, [x0]
        br      x11
        .p2align 3
.Lhide:
        .reloc  ., R_AARCH64_ADR_PREL_PG_HI21, tab_hidden
        .word   0x9000000c
        .reloc  ., R_AARCH64_ADD_ABS_LO12_NC, tab_hidden
        .word   0x9100018c
        .word   0xf9000581
        .word   0xd65f03c0
endfunc table_hider

// The stack pointer at its end at a call: the callee pushes into it.
func keep_table_sp
        stp     x29, x30, [sp, #-16]!
        mov     x13, sp
        address tab_sp
        add     x9, x12, #16
        mov     sp, x9
        bl      table_push
        mov     sp, x13
        ldp     x29, x30, [sp], #16
        mov     w0, wzr
        address tab_sp
        jump    .Lspa, .Lspb, .Lspc
endfunc keep_table_sp
        table   tab_sp, .Lspa, .Lspb

// Writes x1 just below the stack pointer, as a push does.
func table_push
        str     x1, [sp, #-8]!
        add     sp, sp, #8
        ret
endfunc table_push

// Its address live at an instruction that does not decode (the kernel
// sends SIGILL; a handler may read the registers).
func keep_table_undecoded
        address tab_undecoded
        jump    .Luda, .Ludb, .Ludc
endfunc keep_table_undecoded
        table   tab_undecoded, .Luda, .Ludb

func table_undecoded
        address tab_undecoded
        udf     #0
endfunc table_undecoded

// Its address live at a jump to an instruction that does not decode,
// alone in its block.
func keep_table_to_undecoded
        address tab_to_undecoded
        jump    .Ltua, .Ltub, .Ltuc
endfunc keep_table_to_undecoded
        table   tab_to_undecoded, .Ltua, .Ltub

func table_to_undecoded
        address tab_to_undecoded
        cbz     w0, 1f
        ret
1:      udf     #0
endfunc table_to_undecoded

// Part of an object (the symbol covers a count before the entries) that
// is written at an offset from its start.
func keep_table_struct
        adrp    x13, table_struct
        add     x13, x13, :lo12:table_struct
        str     x1, [x13, x2]
        add     x12, x13, #8
        jump    .Lua, .Lub, .Luc
endfunc keep_table_struct
        .data
        .p2align 3
        .type   table_struct, %object
table_struct:
        .quad   0
        .quad   .Lua, .Lub
        .size   table_struct, 24
        .text

// Its address in a register a callee leaves alone, at a trap in the
// callee: a signal handler may read the register there.
func keep_table_trap_callee
        stp     x29, x30, [sp, #-16]!
        address tab_trap_callee
        cbz     w2, 2f
        bl      table_trapper
2:      ldp     x29, x30, [sp], #16
        address tab_trap_callee
        jump    .Ltca, .Ltcb, .Ltcc
endfunc keep_table_trap_callee
        table   tab_trap_callee, .Ltca, .Ltcb

// The same through a tail call.
func keep_table_trap_tail
        address tab_trap_tail
        cbz     w2, 2f
        b       table_trapper
2:      jump    .Ltta, .Lttb, .Lttc
endfunc keep_table_trap_tail
        table   tab_trap_tail, .Ltta, .Lttb

// The same where the callee calls another function before its trap: the
// register keeps the address across that call.
func keep_table_trap_later
        stp     x29, x30, [sp, #-16]!
        address tab_trap_later
        cbz     w2, 2f
        bl      table_trap_later
2:      ldp     x29, x30, [sp], #16
        address tab_trap_later
        jump    .Ltla, .Ltlb, .Ltlc
endfunc keep_table_trap_later
        table   tab_trap_later, .Ltla, .Ltlb

        .hidden table_trap_later
func table_trap_later
        stp     x29, x30, [sp, #-16]!
        bl      table_nothing
        ldp     x29, x30, [sp], #16
        brk     #3
        ret
endfunc table_trap_later

        .hidden table_trapper
func table_trapper
        brk     #1
        ret
endfunc table_trapper

// Its address in a slot of a frame whose stack pointer is live at a trap
// on another way: a signal handler may keep the frame's address and read
// the slot when a later call has written it there.
func keep_table_trap_frame
        stp     x29, x30, [sp, #-32]!
        cbz     w2, 2f
        brk     #2
2:      address tab_trap_frame
        str     x12, [sp, #16]
        ldp     x29, x30, [sp], #32
        jump    .Ltfa, .Ltfb, .Ltfc
endfunc keep_table_trap_frame
        table   tab_trap_frame, .Ltfa, .Ltfb

// Its entries reach no way out, and nothing else refers to them: they
// are entered only by the jump, with w8 = 9.
func opaque_table_entries
        address tab_entries
        ejump   .Lna, .Lnb, .Lnc
endfunc opaque_table_entries
        table   tab_entries, .Lna, .Lnb

// An entry passed to a call, which may jump to it.
func keep_table_entry_call
        stp     x29, x30, [sp, #-32]!
        str     w0, [sp, #16]
        address tab_entry_call
        ldr     x0, [x12]
        bl      table_sink
        ldr     w0, [sp, #16]
        ldp     x29, x30, [sp], #32
        address tab_entry_call
        ejump   .Leca, .Lecb, .Lecc
endfunc keep_table_entry_call
        table   tab_entry_call, .Leca, .Lecb

// Another relocation points to its entries (entry_refs, exported).
func keep_table_entry_reloc
        address tab_entry_reloc
        ejump   .Lera, .Lerb, .Lerc
endfunc keep_table_entry_reloc
        table   tab_entry_reloc, .Lera, .Lerb

// Code makes the address of its entries, and passes them to a call.
func keep_table_entry_adr
        stp     x29, x30, [sp, #-32]!
        str     w0, [sp, #16]
        adr     x0, .Leaa
        adr     x1, .Leab
        bl      table_sink
        ldr     w0, [sp, #16]
        ldp     x29, x30, [sp], #32
        address tab_entry_adr
        ejump   .Leaa, .Leab, .Leac
endfunc keep_table_entry_adr
        table   tab_entry_adr, .Leaa, .Leab

func keep_table_entry_unanalysed
        address tab_entry_unanalysed
        ejump   .Leua, .Leub, .Leuc
endfunc keep_table_entry_unanalysed
        table   tab_entry_unanalysed, .Leua, .Leub

func keep_table_entry_branch
        address tab_entry_branch
        ejump   .Leba, .Lebb, .Lebc
endfunc keep_table_entry_branch
        table   tab_entry_branch, .Leba, .Lebb

// A jump whose targets cannot be listed may go to the words after it,
// which a load of 16 bytes reads (angr takes them as data, and does not
// decode them): they make the address of the entries of
// keep_table_entry_unanalysed's table, or jump to those of
// keep_table_entry_branch's.
func table_entry_maker
        ldr     q0, .Lmade
        ldr     x11, [x0]
        br      x11
        .p2align 3
.Lmade:
        .reloc  ., R_AARCH64_ADR_PREL_LO21, .Leua
        .word   0x10000000              // adr x0, .Leua
        .reloc  ., R_AARCH64_ADR_PREL_LO21, .Leub
        .word   0x10000001              // adr x1, .Leub
        .reloc  ., R_AARCH64_CONDBR19, .Leba
        .word   0xb4000002              // cbz x2, .Leba
        .reloc  ., R_AARCH64_JUMP26, .Lebb
        .word   0x14000000              // b .Lebb
endfunc table_entry_maker

// Its address in a register at a call to an instruction that does not
// decode, alone in its block (SIGILL).
func keep_table_call_undecoded
        stp     x29, x30, [sp, #-16]!
        address tab_call_undecoded
        cbz     w2, 2f
        bl      table_lone_udf
2:      ldp     x29, x30, [sp], #16
        address tab_call_undecoded
        jump    .Lcua, .Lcub, .Lcuc
endfunc keep_table_call_undecoded
        table   tab_call_undecoded, .Lcua, .Lcub

        .hidden table_lone_udf
func table_lone_udf
        udf     #0
endfunc table_lone_udf

func table_sink
        ret
endfunc table_sink

        .data
        .p2align 3
table_slot:
        .quad   0
reloc_slot:
        .quad   tab_reloc
        .globl  entry_refs
        .type   entry_refs, %object
        .size   entry_refs, 16
entry_refs:
        .quad   .Lera, .Lerb
