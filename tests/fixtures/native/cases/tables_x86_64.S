// The cases of tables.S for x86-64 (same names, same rules). Built into
// cases/x86_64/libtables.so.
//
// Every function jumps through a table of its own, to entry 0 or 1 (edi
// == 0 picks 1). ecx is 9 at the jump and 5 at both entries, so the
// branch after them is constant if the jump goes only where the table
// says; an address written into the table (one past an entry's mov) gets
// there with ecx = 9. The opaque_* branch is patched with the assumption
// private_tables; every keep_* table is not kept, each by one rule of the
// check (src/deopt/native/private.py). rsi is the address written. The
// functions with entries (ejump) test ecx at each entry instead, as in
// tables.S.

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

// The same jump, with entries that test what it left in ecx: 9 if only
// the jump gets there.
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

func opaque_table_private
        address tab_private
        jump    .Lpa, .Lpb, .Lpc
endfunc opaque_table_private
        table   tab_private, .Lpa, .Lpb

// Written at its entry 1.
func keep_table_store
        address tab_store
        mov     qword ptr [r11 + 8], rsi
        jump    .Lsa, .Lsb, .Lsc
endfunc keep_table_store
        table   tab_store, .Lsa, .Lsb

// Written at an entry the caller picks.
func keep_table_store_index
        address tab_index
        mov     qword ptr [r11 + rdx * 8], rsi
        jump    .Lia, .Lib, .Lic
endfunc keep_table_store_index
        table   tab_index, .Lia, .Lib

// Written back from its end.
func keep_table_store_end
        address tab_end
        lea     r8, [r11 + 16]
        shl     rdx, 3
        sub     r8, rdx
        mov     qword ptr [r8], rsi
        jump    .Lea, .Leb, .Lec
endfunc keep_table_store_end
        table   tab_end, .Lea, .Leb

// Its address stored in data, where other code may read it.
func keep_table_stored
        address tab_stored
        mov     qword ptr [rip + table_slot], r11
        jump    .Lda, .Ldb, .Ldc
endfunc keep_table_stored
        table   tab_stored, .Lda, .Ldb

// Its address passed to a call.
func keep_table_call
        sub     rsp, 8
        address tab_call
        mov     rdi, r11
        call    table_sink
        add     rsp, 8
        xor     edi, edi
        address tab_call
        jump    .Lca, .Lcb, .Lcc
endfunc keep_table_call
        table   tab_call, .Lca, .Lcb

// Its address passed to a tail call, on one way.
func keep_table_tail_call
        address tab_tail
        test    edx, edx
        jz      2f
        mov     rdi, r11
        jmp     table_sink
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
        lea     rax, [rip + tab_returned]
        ret
endfunc table_of_returned

// A slot of data holds its address (a relocation points into it).
func keep_table_reloc
        address tab_reloc
        jump    .Lla, .Llb, .Llc
endfunc keep_table_reloc
        table   tab_reloc, .Lla, .Llb

// Exported (protected: the file's own code reaches this copy).
func keep_table_exported
        address tab_exported
        jump    .Lxa, .Lxb, .Lxc
endfunc keep_table_exported
        .globl  tab_exported
        .protected tab_exported
        .type   tab_exported, @object
        .size   tab_exported, 16
        table   tab_exported, .Lxa, .Lxb

// Its address in a slot of a frame whose address is passed to a call,
// which reads it there and writes through it.
func keep_table_frame
        sub     rsp, 24
        address tab_frame
        mov     qword ptr [rsp + 8], r11
        lea     rdi, [rsp + 8]
        call    table_through
        add     rsp, 24
        xor     edi, edi
        address tab_frame
        jump    .Lfa, .Lfb, .Lfc
endfunc keep_table_frame
        table   tab_frame, .Lfa, .Lfb

        .hidden table_through
func table_through
        mov     r9, qword ptr [rdi]
        mov     qword ptr [r9 + 8], rsi
        ret
endfunc table_through

// Its address passed as a seventh argument, on the stack, to a function
// that writes through it.
func keep_table_stack_arg
        sub     rsp, 24
        address tab_stack
        mov     qword ptr [rsp], r11
        call    table_seventh
        add     rsp, 24
        xor     edi, edi
        address tab_stack
        jump    .Lka, .Lkb, .Lkc
endfunc keep_table_stack_arg
        table   tab_stack, .Lka, .Lkb

        .hidden table_seventh
func table_seventh
        mov     r9, qword ptr [rsp + 8]
        mov     qword ptr [r9 + 8], rsi
        ret
endfunc table_seventh

// Its address passed as a seventh argument to a function of another file.
func keep_table_stack_out
        sub     rsp, 24
        address tab_out
        mov     qword ptr [rsp], r11
        call    table_elsewhere
        add     rsp, 24
        xor     edi, edi
        address tab_out
        jump    .Loa, .Lob, .Loc
endfunc keep_table_stack_out
        table   tab_out, .Loa, .Lob

// In a callee-saved register across a call, in a file with no landing
// pad (no personality routine): kept.
func opaque_table_saved
        push    rbx
        push    rbp
        sub     rsp, 8
        mov     ebp, edi
        address tab_saved
        mov     rbx, r11
        call    table_nothing
        mov     edi, ebp
        mov     r11, rbx
        add     rsp, 8
        pop     rbp
        pop     rbx
        jump    .Lsva, .Lsvb, .Lsvc
endfunc opaque_table_saved
        table   tab_saved, .Lsva, .Lsvb

        .hidden table_nothing
func table_nothing
        ret
endfunc table_nothing

// Its address in a register at a call to a function that returns past
// the instruction after the call, to a store that only that way reaches.
func keep_table_moved
        address tab_moved
        jump    .Lma, .Lmb, .Lmc
endfunc keep_table_moved
        table   tab_moved, .Lma, .Lmb

func table_mover
        sub     rsp, 8
        address tab_moved
        call    table_skip
        jmp     1f                      // skipped (2 bytes)
        mov     qword ptr [r11 + 8], rsi
1:      add     rsp, 8
        ret
endfunc table_mover

        .hidden table_skip
func table_skip
        add     qword ptr [rsp], 2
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
        jmp     qword ptr [rdi]
endfunc table_jumper

// Its address passed to the kernel: read(0, table, 16) writes it.
func keep_table_syscall
        address tab_syscall
        jump    .Lya, .Lyb, .Lyc
endfunc keep_table_syscall
        table   tab_syscall, .Lya, .Lyb

func table_read
        lea     rsi, [rip + tab_syscall]
        xor     edi, edi
        mov     edx, 16
        xor     eax, eax
        syscall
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
        int3
        ret
endfunc table_trap

// An address in it made in code that no block of the CFG holds: after a
// jump whose targets cannot be listed (angr does not decode the bytes
// after it on x86-64).
func keep_table_hidden
        address tab_hidden
        jump    .Lha, .Lhb, .Lhc
endfunc keep_table_hidden
        table   tab_hidden, .Lha, .Lhb

func table_hider
        jmp     qword ptr [rdi]
        lea     r11, [rip + tab_hidden]
        mov     qword ptr [r11 + 8], rsi
        ret
endfunc table_hider

// The stack pointer just past it at a call (the call pushes into the
// slot of zeros after it): the callee pushes into it.
func keep_table_sp
        mov     r8, rsp
        address tab_sp
        lea     rsp, [r11 + 24]
        call    table_push
        mov     rsp, r8
        xor     edi, edi
        address tab_sp
        jump    .Lspa, .Lspb, .Lspc
endfunc keep_table_sp
        table   tab_sp, .Lspa, .Lspb

// Writes rsi just below the stack pointer, as a push does.
func table_push
        mov     qword ptr [rsp - 8], rsi
        ret
endfunc table_push

// Its address live at an instruction that traps (ud2: SIGILL).
func keep_table_undecoded
        address tab_undecoded
        jump    .Luda, .Ludb, .Ludc
endfunc keep_table_undecoded
        table   tab_undecoded, .Luda, .Ludb

func table_undecoded
        address tab_undecoded
        ud2
endfunc table_undecoded

// Its address live at a jump to bytes that do not decode (0xd6 is not an
// instruction in 64-bit mode), alone in their block.
func keep_table_to_undecoded
        address tab_to_undecoded
        jump    .Ltua, .Ltub, .Ltuc
endfunc keep_table_to_undecoded
        table   tab_to_undecoded, .Ltua, .Ltub

func table_to_undecoded
        address tab_to_undecoded
        test    edi, edi
        jz      1f
        ret
1:      .byte   0xd6
endfunc table_to_undecoded

// Part of an object (the symbol covers a count before the entries) that
// is written at an offset from its start.
func keep_table_struct
        lea     r8, [rip + table_struct]
        mov     qword ptr [r8 + rdx], rsi
        lea     r11, [r8 + 8]
        jump    .Lua, .Lub, .Luc
endfunc keep_table_struct
        .data
        .p2align 3
        .type   table_struct, @object
table_struct:
        .quad   0
        .quad   .Lua, .Lub
        .size   table_struct, 24
        .text

// Its address in a register a callee leaves alone, at a trap in the
// callee: a signal handler may read the register there.
func keep_table_trap_callee
        address tab_trap_callee
        test    edx, edx
        jz      2f
        call    table_trapper
2:      address tab_trap_callee
        jump    .Ltca, .Ltcb, .Ltcc
endfunc keep_table_trap_callee
        table   tab_trap_callee, .Ltca, .Ltcb

// The same through a tail call.
func keep_table_trap_tail
        address tab_trap_tail
        test    edx, edx
        jz      2f
        jmp     table_trapper
2:      jump    .Ltta, .Lttb, .Lttc
endfunc keep_table_trap_tail
        table   tab_trap_tail, .Ltta, .Lttb

// The same where the callee calls another function before its trap: the
// register keeps the address across that call.
func keep_table_trap_later
        address tab_trap_later
        test    edx, edx
        jz      2f
        call    table_trap_later
2:      address tab_trap_later
        jump    .Ltla, .Ltlb, .Ltlc
endfunc keep_table_trap_later
        table   tab_trap_later, .Ltla, .Ltlb

        .hidden table_trap_later
func table_trap_later
        push    rbx
        call    table_nothing
        pop     rbx
        int3
        ret
endfunc table_trap_later

        .hidden table_trapper
func table_trapper
        int3
        ret
endfunc table_trapper

// Its address in a slot of a frame whose stack pointer is live at a trap
// on another way: a signal handler may keep the frame's address and read
// the slot when a later call has written it there.
func keep_table_trap_frame
        sub     rsp, 24
        test    edx, edx
        jz      2f
        int3
2:      address tab_trap_frame
        mov     qword ptr [rsp + 8], r11
        add     rsp, 24
        jump    .Ltfa, .Ltfb, .Ltfc
endfunc keep_table_trap_frame
        table   tab_trap_frame, .Ltfa, .Ltfb

// Its address in a register at a call to bytes that do not decode, alone
// in their block.
func keep_table_call_undecoded
        address tab_call_undecoded
        test    edx, edx
        jz      2f
        call    table_lone_udf
2:      address tab_call_undecoded
        jump    .Lcua, .Lcub, .Lcuc
endfunc keep_table_call_undecoded
        table   tab_call_undecoded, .Lcua, .Lcub

        .hidden table_lone_udf
func table_lone_udf
        .byte   0xd6
endfunc table_lone_udf

func opaque_table_entries
        address tab_entries
        ejump   .Lna, .Lnb, .Lnc
endfunc opaque_table_entries
        table   tab_entries, .Lna, .Lnb

func keep_table_entry_call
        push    rdi
        address tab_entry_call
        mov     rdi, qword ptr [r11]
        call    table_sink
        pop     rdi
        address tab_entry_call
        ejump   .Leca, .Lecb, .Lecc
endfunc keep_table_entry_call
        table   tab_entry_call, .Leca, .Lecb

func keep_table_entry_reloc
        address tab_entry_reloc
        ejump   .Lera, .Lerb, .Lerc
endfunc keep_table_entry_reloc
        table   tab_entry_reloc, .Lera, .Lerb

func keep_table_entry_adr
        push    rdi
        lea     rdi, [rip + .Leaa]
        lea     rsi, [rip + .Leab]
        call    table_sink
        pop     rdi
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

// A jump whose targets are not listed may go to the code after it, which
// angr does not decode: it makes the address of the entries of
// keep_table_entry_unanalysed's table and passes them to a call, or
// jumps to those of keep_table_entry_branch's (a short jump and a
// near one).
func table_entry_maker
        jmp     rsi
        test    edx, edx
        je      1f
        lea     rdi, [rip + .Leua]
        lea     rsi, [rip + .Leub]
        jmp     table_sink
1:      test    ecx, ecx
        je      .Leba
        jmp     .Lebb
endfunc table_entry_maker

// Its address passed to the kernel through int 0x80, which reads ebx,
// ecx and edx: read(0, table, 16) of the 32-bit system calls writes it.
func keep_table_int80
        address tab_int80
        jump    .Lia80, .Lib80, .Lic80
endfunc keep_table_int80
        table   tab_int80, .Lia80, .Lib80

func table_read80
        push    rbx
        lea     rcx, [rip + tab_int80]
        xor     ebx, ebx
        mov     edx, 16
        mov     eax, 3
        int     0x80
        pop     rbx
        ret
endfunc table_read80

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
        .type   entry_refs, @object
        .size   entry_refs, 16
entry_refs:
        .quad   .Lera, .Lerb
