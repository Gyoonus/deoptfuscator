// The cases of counters.S for x86-64 (same names, same rules; built into
// cases/x86_64/libcounters.so). Some counters are changed by one
// instruction that loads, computes and stores (add, and, inc to memory).
// No address of a counter is left in rax or rdx at a return: it would
// leave the code (private.py), and the counter would not be kept.
// abs_code is at 0x8000 (scripts/make_native_fixtures.sh): number_cmp
// compares with an address in it (opaque_counter_number), leak_made
// makes one from the same immediate and the load base
// (keep_counter_made), and leak_disp adds one, as a displacement, to the
// base it made in the block before (keep_counter_disp).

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

// 0 if the bits \mask of ecx are 0, else -1.
        .macro clear mask
        test    ecx, \mask
        jnz     1f
        xor     eax, eax
        ret
1:      mov     eax, -1
        ret
        .endm

func opaque_counter_even
        mov     ecx, dword ptr [rip + cnt_even]
        clear   1
endfunc opaque_counter_even

func keep_counter_high
        mov     ecx, dword ptr [rip + cnt_even]
        clear   2
endfunc keep_counter_high

func keep_counter_twice
        mov     ecx, dword ptr [rip + cnt_even]
        mov     edx, dword ptr [rip + cnt_even]
        cmp     ecx, edx
        jne     1f
        xor     eax, eax
        ret
1:      mov     eax, -1
        ret
endfunc keep_counter_twice

func bump_even
        add     dword ptr [rip + cnt_even], 2
        ret
endfunc bump_even

// cnt_b is odd: its first bit is 1, so the junk is the side with it 0.
func opaque_counter_chain
        mov     ecx, dword ptr [rip + cnt_b]
        test    ecx, 1
        jz      1f
        xor     eax, eax
        ret
1:      mov     eax, -1
        ret
endfunc opaque_counter_chain

func update_b
        mov     ecx, dword ptr [rip + cnt_a]
        add     ecx, 15
        and     ecx, 127
        mov     dword ptr [rip + cnt_b], ecx
        ret
endfunc update_b

func update_a
        mov     ecx, dword ptr [rip + cnt_b]
        add     ecx, ecx
        mov     dword ptr [rip + cnt_a], ecx
        ret
endfunc update_a

func opaque_counter_low
        lea     rax, [rip + cnt_pair]
        mov     ecx, dword ptr [rax]
        clear   1
endfunc opaque_counter_low

func keep_counter_wide
        lea     rax, [rip + cnt_pair]
        mov     ecx, dword ptr [rax + 4]
        clear   1
endfunc keep_counter_wide

func bump_pair
        lea     rsi, [rip + cnt_pair]
        mov     rcx, qword ptr [rsi]
        movabs  rdx, 0x100000000
        add     rcx, rdx
        mov     qword ptr [rsi], rcx
        ret
endfunc bump_pair

func opaque_counter_byte
        mov     ecx, dword ptr [rip + cnt_byte]
        clear   1
endfunc opaque_counter_byte

func set_byte
        mov     byte ptr [rip + cnt_byte + 1], dil
        ret
endfunc set_byte

func keep_counter_odd
        mov     ecx, dword ptr [rip + cnt_odd]
        clear   1
endfunc keep_counter_odd

func bump_odd
        lea     rsi, [rip + cnt_odd]
        inc     dword ptr [rsi]
        ret
endfunc bump_odd

func keep_counter_unknown
        mov     ecx, dword ptr [rip + cnt_arg]
        clear   1
endfunc keep_counter_unknown

func set_arg
        mov     dword ptr [rip + cnt_arg], edi
        ret
endfunc set_arg

func keep_counter_chain
        mov     ecx, dword ptr [rip + cnt_c]
        clear   1
endfunc keep_counter_chain

func set_c
        mov     ecx, dword ptr [rip + cnt_d]
        mov     dword ptr [rip + cnt_c], ecx
        ret
endfunc set_c

func set_d
        add     dword ptr [rip + cnt_d], 1
        ret
endfunc set_d

// cnt_init is 1 in the file: kept, its first bit would make the side
// with it 0 the junk.
func keep_counter_init
        mov     ecx, dword ptr [rip + cnt_init]
        test    ecx, 1
        jz      1f
        xor     eax, eax
        ret
1:      mov     eax, -1
        ret
endfunc keep_counter_init

func clear_init
        and     dword ptr [rip + cnt_init], -2
        ret
endfunc clear_init

func keep_counter_exported
        mov     ecx, dword ptr [rip + cnt_from]
        clear   1
endfunc keep_counter_exported

func set_from
        mov     ecx, dword ptr [rip + counter_src]
        mov     dword ptr [rip + cnt_from], ecx
        ret
endfunc set_from

// Known bits across blocks (bits.py). ecx is cnt_even, then 2 more for
// each turn of a loop that never stores it: the propagation keeps, at
// the loop's head, the bits ecx holds on every way in (its first bit, 0).
func opaque_counter_loop
        mov     ecx, dword ptr [rip + cnt_even]
2:      test    edi, edi
        jz      3f
        add     ecx, 2
        dec     edi
        jmp     2b
3:      clear   1
endfunc opaque_counter_loop

// 1 more for each turn: the bit is 0 on the first way in, not on the
// way back.
func keep_counter_loop
        mov     ecx, dword ptr [rip + cnt_even]
2:      test    edi, edi
        jz      3f
        add     ecx, 1
        dec     edi
        jmp     2b
3:      clear   1
endfunc keep_counter_loop

// The flags' thunk is not followed: the two ways into the jc leave
// different operations in it (a compare, an add), and the merge makes it
// a copy of an unknown value, whose bits are not those of either way's
// operand (r9d keeps its first bit, 0; either may carry).
func keep_bits_flags
        mov     r9d, dword ptr [rip + cnt_even]
        test    edi, edi
        jz      2f
        cmp     r9d, esi
        jmp     3f
2:      add     r9d, 2
3:      jc      4f
        xor     eax, eax
        ret
4:      mov     eax, -1
        ret
endfunc keep_bits_flags

// A load of cnt_even keeps only its first bit wherever it flows: the
// second is not known in the next block.
func keep_counter_far
        mov     ecx, dword ptr [rip + cnt_even]
        test    edi, edi
        jz      2f
        ret
2:      clear   2
endfunc keep_counter_far

// bump_across stores into cnt_across what it loaded in another block,
// plus 2 on one way: the check of the stores keeps the bits a register
// holds on every way into the store's block.
func opaque_counter_across
        mov     ecx, dword ptr [rip + cnt_across]
        clear   1
endfunc opaque_counter_across

func bump_across
        mov     ecx, dword ptr [rip + cnt_across]
        test    edi, edi
        jz      2f
        add     ecx, 2
2:      mov     dword ptr [rip + cnt_across], ecx
        ret
endfunc bump_across

// bump_split adds 1 on one way: the first way in (straight from the
// load) keeps the bit, the other does not.
func keep_counter_split
        mov     ecx, dword ptr [rip + cnt_split]
        clear   1
endfunc keep_counter_split

func bump_split
        mov     ecx, dword ptr [rip + cnt_split]
        test    edi, edi
        jz      2f
        add     ecx, 1
2:      mov     dword ptr [rip + cnt_split], ecx
        ret
endfunc bump_split

// bump_double stores into cnt_double, in the next block, a sum that
// holds a term twice; bump_sum the sum of two values that may differ.
func opaque_counter_double
        mov     ecx, dword ptr [rip + cnt_double]
        clear   1
endfunc opaque_counter_double

func bump_double
        mov     ecx, dword ptr [rip + cnt_double]
        add     ecx, edi
        add     ecx, ecx
        test    esi, esi
        jz      2f
        add     ecx, 2
2:      mov     dword ptr [rip + cnt_double], ecx
        ret
endfunc bump_double

func keep_counter_sum
        mov     ecx, dword ptr [rip + cnt_sum]
        clear   1
endfunc keep_counter_sum

func bump_sum
        mov     ecx, dword ptr [rip + cnt_sum]
        add     ecx, edi
        test    esi, esi
        jz      2f
        add     ecx, 2
2:      mov     dword ptr [rip + cnt_sum], ecx
        ret
endfunc bump_sum

// A call keeps only the callee-saved registers: set_saved keeps cnt_saved
// in ebx across a call, set_call keeps cnt_call in ecx, which one_rcx
// writes.
func opaque_counter_saved
        mov     ecx, dword ptr [rip + cnt_saved]
        clear   1
endfunc opaque_counter_saved

func set_saved
        push    rbx
        mov     ebx, dword ptr [rip + cnt_saved]
        call    one_rcx
        mov     dword ptr [rip + cnt_saved], ebx
        pop     rbx
        ret
endfunc set_saved

func keep_counter_call
        mov     ecx, dword ptr [rip + cnt_call]
        clear   1
endfunc keep_counter_call

func set_call
        push    rbx
        mov     ecx, dword ptr [rip + cnt_call]
        call    one_rcx
        mov     dword ptr [rip + cnt_call], ecx
        pop     rbx
        ret
endfunc set_call

func one_rcx
        mov     ecx, 1
        ret
endfunc one_rcx

// set_rootloop stores esi at .Lrootloop_entry (a label with no symbol:
// in the function), which its start and its loop enter with esi = 2,
// and code outside the file with any value (its address is in
// rootloop_at): a block entered from outside the file knows no bit.
func keep_counter_rootloop
        mov     ecx, dword ptr [rip + cnt_root]
        clear   1
endfunc keep_counter_rootloop

func set_rootloop
        mov     esi, 2
.Lrootloop_entry:
        mov     dword ptr [rip + cnt_root], esi
        test    edi, edi
        jz      2f
        dec     edi
        jmp     .Lrootloop_entry
2:      ret
endfunc set_rootloop

// Code that the graph shows no way into (private.py, Check._entered).
// bump_pad stores 2 at .Lpad_store, which a branch goes to and which is
// also the landing pad of its call (its LSDA names it): the unwinder
// resumes there with ecx as the callee left it. A landing pad is
// entered as a root is, and knows no bit.
func keep_counter_pad
        mov     ecx, dword ptr [rip + cnt_pad]
        clear   1
endfunc keep_counter_pad

func bump_pad
        .cfi_startproc
        .cfi_personality 0x9b, DW.ref.counter_personality
        .cfi_lsda 0x1b, .Lpad_lsda
        push    rbx
        .cfi_def_cfa_offset 16
        .cfi_offset rbx, -16
        mov     ecx, 2
        test    esi, esi
        jz      .Lpad_store
.Lpad_call:
        call    counter_sink
.Lpad_after:
        pop     rbx
        .cfi_def_cfa_offset 8
        ret
.Lpad_store:
        .cfi_def_cfa_offset 16
        mov     dword ptr [rip + cnt_pad], ecx
        pop     rbx
        .cfi_def_cfa_offset 8
        ret
        .cfi_endproc
endfunc bump_pad

// set_lsda's LSDA has an LPStart of its own, which the check does not
// read: the unwinder may resume the function at any instruction, so its
// store (of 2) may store anything.
func keep_counter_lsda
        mov     ecx, dword ptr [rip + cnt_lsda]
        clear   1
endfunc keep_counter_lsda

func set_lsda
        .cfi_startproc
        .cfi_personality 0x9b, DW.ref.counter_personality
        .cfi_lsda 0x1b, .Llsda_own
        mov     esi, 2
        mov     dword ptr [rip + cnt_lsda], esi
        ret
        .cfi_endproc
endfunc set_lsda

// set_inside stores 2, but a word of data (inside_at) holds the address
// of the store, in the middle of the block (angr starts no block there):
// code outside the file may run it with any esi.
func keep_counter_inside
        mov     ecx, dword ptr [rip + cnt_inside]
        clear   1
endfunc keep_counter_inside

func set_inside
        mov     esi, 2
.Linside_entry:
        mov     dword ptr [rip + cnt_inside], esi
        ret
endfunc set_inside

// The same, but the store is in the next block: the blocks that a block
// entered in its middle leads to are entered with no bit known.
func keep_counter_next
        mov     ecx, dword ptr [rip + cnt_next]
        clear   1
endfunc keep_counter_next

func set_next
        mov     esi, 2
.Lnext_entry:
        test    edi, edi
        jz      2f
        ret
2:      mov     dword ptr [rip + cnt_next], esi
        ret
endfunc set_next

// set_side adds 1 to cnt_side only on the side of a branch that its
// first bit, 0, never takes (counters.S).
func opaque_counter_side
        mov     ecx, dword ptr [rip + cnt_side]
        clear   1
endfunc opaque_counter_side

func set_side
        mov     ecx, dword ptr [rip + cnt_side]
        test    ecx, 1
        jz      1f
        add     ecx, 1
        mov     dword ptr [rip + cnt_side], ecx
        ret
1:      add     ecx, 2
        mov     dword ptr [rip + cnt_side], ecx
        ret
endfunc set_side

// set_maybe adds 1 to cnt_maybe where its argument is 0.
func keep_counter_maybe
        mov     ecx, dword ptr [rip + cnt_maybe]
        clear   1
endfunc keep_counter_maybe

func set_maybe
        mov     ecx, dword ptr [rip + cnt_maybe]
        test    edi, edi
        jnz     1f
        add     ecx, 1
        mov     dword ptr [rip + cnt_maybe], ecx
1:      ret
endfunc set_maybe

// set_within is set_side with a reference into the side the parity never
// takes, before its store.
func keep_counter_within
        mov     ecx, dword ptr [rip + cnt_within]
        clear   1
endfunc keep_counter_within

func set_within
        mov     ecx, dword ptr [rip + cnt_within]
        test    ecx, 1
        jz      1f
        add     ecx, 1
.Lwithin_entry:
        mov     dword ptr [rip + cnt_within], ecx
        ret
1:      add     ecx, 2
        mov     dword ptr [rip + cnt_within], ecx
        ret
endfunc set_within

// opaque_counter_later and opaque_counter_cut: as in counters.S; the
// store that the first pass cuts off holds an offset to cnt_later.
func opaque_counter_later
        mov     eax, dword ptr [rip + cnt_later]
        and     eax, 1
9:      test    eax, eax
        jnz     8f                  // proven in the second pass
        mov     eax, 1
        jmp     9b                  // threaded to 8f
8:      ret
endfunc opaque_counter_later

func opaque_counter_cut
        mov     ecx, dword ptr [rip + cnt_later]
        test    ecx, ecx
        jnz     1f                  // never taken: a nop
        ret
1:      mov     dword ptr [rip + cnt_later], 0  // cut off by the nop
        ret
endfunc opaque_counter_cut

func counter_sink
        ret
endfunc counter_sink

func counter_personality
        ret
endfunc counter_personality

        .section .gcc_except_table,"a",@progbits
.Lpad_lsda:
        .byte   0xff                    // landing pads from the function's start
        .byte   0xff                    // no type table
        .byte   0x01                    // call sites: uleb128
        .uleb128 .Lpad_cse - .Lpad_css
.Lpad_css:
        .uleb128 .Lpad_call - bump_pad
        .uleb128 .Lpad_after - .Lpad_call
        .uleb128 .Lpad_store - bump_pad
        .byte   0                       // a cleanup
.Lpad_cse:
.Llsda_own:
        .byte   0x00                    // an LPStart of its own (absolute)
        .quad   0
        .byte   0xff                    // no type table
        .byte   0x01                    // call sites: uleb128
        .uleb128 0                      // none
        .text

        .section abs_code, "ax", @progbits
.Labs:
func opaque_counter_number
        mov     ecx, dword ptr [rip + cnt_number]
        clear   1
endfunc opaque_counter_number

func number_cmp
        xor     eax, eax
        .att_syntax                     // an immediate made of labels
        cmpl    $(0x8000 + .Lnumber_entry - .Labs), %edi
        .intel_syntax noprefix
        sete    al
        ret
endfunc number_cmp

func set_number
        mov     esi, 2
.Lnumber_entry:
        mov     dword ptr [rip + cnt_number], esi
        ret
endfunc set_number

func keep_counter_made
        mov     ecx, dword ptr [rip + cnt_made]
        clear   1
endfunc keep_counter_made

func leak_made
        lea     rax, [rip + .Labs]
        sub     rax, 0x8000                     // the load base
        .att_syntax
        addq    $(0x8000 + .Lmade_entry - .Labs), %rax
        .intel_syntax noprefix
        ret
endfunc leak_made

func set_made
        mov     esi, 2
.Lmade_entry:
        mov     dword ptr [rip + cnt_made], esi
        ret
endfunc set_made

func keep_counter_disp
        mov     ecx, dword ptr [rip + cnt_disp]
        clear   1
endfunc keep_counter_disp

func leak_disp
        lea     rcx, [rip + __ehdr_start]       // the load base
        test    edi, edi
        jz      1f
        xor     eax, eax
        ret
        .att_syntax
1:      leaq    (0x8000 + .Ldisp_entry - .Labs)(%rcx), %rax
        .intel_syntax noprefix
        ret
endfunc leak_disp

func set_disp
        mov     esi, 2
.Ldisp_entry:
        mov     dword ptr [rip + cnt_disp], esi
        ret
endfunc set_disp
        .text

        .data
        .p2align 3
        .type   cnt_even, @object
cnt_even:
        .long   4
        .size   cnt_even, 4
        .type   cnt_a, @object
cnt_a:
        .long   0
        .size   cnt_a, 4
        .type   cnt_b, @object
cnt_b:
        .long   1
        .size   cnt_b, 4
        .type   cnt_byte, @object
cnt_byte:
        .long   4
        .size   cnt_byte, 4
        .p2align 3
        .type   cnt_pair, @object
cnt_pair:
        .quad   0
        .size   cnt_pair, 8
        .type   cnt_odd, @object
cnt_odd:
        .long   4
        .size   cnt_odd, 4
        .type   cnt_arg, @object
cnt_arg:
        .long   4
        .size   cnt_arg, 4
        .type   cnt_c, @object
cnt_c:
        .long   0
        .size   cnt_c, 4
        .type   cnt_d, @object
cnt_d:
        .long   0
        .size   cnt_d, 4
        .type   cnt_init, @object
cnt_init:
        .long   1
        .size   cnt_init, 4
        .type   cnt_from, @object
cnt_from:
        .long   0
        .size   cnt_from, 4
        .type   cnt_across, @object
cnt_across:
        .long   0
        .size   cnt_across, 4
        .type   cnt_split, @object
cnt_split:
        .long   0
        .size   cnt_split, 4
        .type   cnt_double, @object
cnt_double:
        .long   0
        .size   cnt_double, 4
        .type   cnt_sum, @object
cnt_sum:
        .long   0
        .size   cnt_sum, 4
        .type   cnt_saved, @object
cnt_saved:
        .long   0
        .size   cnt_saved, 4
        .type   cnt_call, @object
cnt_call:
        .long   0
        .size   cnt_call, 4
        .type   cnt_root, @object
cnt_root:
        .long   0
        .size   cnt_root, 4
        .type   cnt_pad, @object
cnt_pad:
        .long   0
        .size   cnt_pad, 4
        .type   cnt_lsda, @object
cnt_lsda:
        .long   0
        .size   cnt_lsda, 4
        .type   cnt_inside, @object
cnt_inside:
        .long   0
        .size   cnt_inside, 4
        .type   cnt_next, @object
cnt_next:
        .long   0
        .size   cnt_next, 4
        .type   cnt_side, @object
cnt_side:
        .long   0
        .size   cnt_side, 4
        .type   cnt_maybe, @object
cnt_maybe:
        .long   0
        .size   cnt_maybe, 4
        .type   cnt_within, @object
cnt_within:
        .long   0
        .size   cnt_within, 4
        .type   cnt_later, @object
cnt_later:
        .long   0
        .size   cnt_later, 4
        .type   cnt_number, @object
cnt_number:
        .long   0
        .size   cnt_number, 4
        .type   cnt_made, @object
cnt_made:
        .long   0
        .size   cnt_made, 4
        .type   cnt_disp, @object
cnt_disp:
        .long   0
        .size   cnt_disp, 4
        .globl  counter_src
        .protected counter_src
        .type   counter_src, @object
counter_src:
        .long   0
        .size   counter_src, 4

// A reference to .Lrootloop_entry (not in .data: no padding there).
        .section .data.rel.ro, "aw"
        .p2align 3
        .type   rootloop_at, @object
rootloop_at:
        .quad   .Lrootloop_entry
        .size   rootloop_at, 8
        .type   inside_at, @object
inside_at:
        .quad   .Linside_entry
        .quad   .Lnext_entry
        .quad   .Lwithin_entry
        .size   inside_at, 24
        .hidden DW.ref.counter_personality
        .type   DW.ref.counter_personality, @object
DW.ref.counter_personality:
        .quad   counter_personality
        .size   DW.ref.counter_personality, 8
