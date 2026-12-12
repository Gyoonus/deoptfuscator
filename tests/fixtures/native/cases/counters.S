// Counters (src/deopt/native/private.py, Check.stores and kept_bits),
// with the assumption private_data (DATA): an object of private data
// that the code stores into, at an address it made from its own, keeps
// the bits of the file that every such store writes again (what
// Deoptfuscator's pass proves of a counter field: its parity), assuming
// that every load of an object read bits it keeps. The bits are taken
// away until each store keeps them (a greatest fixed point); the provers
// then read those bits as the file holds them, and the other bits as
// any value (jumps.StaticMemory.value).
//
// Every function tests one bit of a counter, so its branch is constant
// if the counter keeps that bit. The opaque_* branches are patched with
// the assumption only:
//
// - opaque_counter_even: cnt_even is 4, and bump_even adds 2 to it.
// - opaque_counter_chain: cnt_b is 1 and cnt_a 0; update_b stores
//   (cnt_a + 15) & 127 into cnt_b, update_a stores cnt_b + cnt_b into
//   cnt_a (Deoptfuscator's README: counters updated from each other).
// - opaque_counter_low: bump_pair adds 1 << 32 to the 8 bytes of
//   cnt_pair, which changes the first bit of its fifth byte, not of its
//   first.
// - opaque_counter_byte: set_byte stores an argument into the second
//   byte of cnt_byte, which leaves its first byte as the file holds it.
// - opaque_counter_later: a branch on cnt_later that the second pass
//   proves, past code that the first pass cut off (opaque_counter_cut).
// - opaque_counter_double: bump_double stores into cnt_double, in the
//   block after, a sum that holds a term twice, which is even.
// - opaque_counter_number: number_cmp compares its argument with the
//   address of set_number's store, in the middle of its block, which
//   angr takes for a reference to it; but a number is not an address in
//   a file that is never loaded at 0 (bcf.numbers), and nothing else
//   enters there.
//
// Each keep_* branch tests a bit that is not kept, each by one rule
// (experiments/native_bcf/mutate.py), so no keep_* branch is patched
// (tests/test_native.py):
//
// - keep_counter_high: the second bit of cnt_even, which bump_even
//   changes (only the bits a store writes again are kept).
// - keep_counter_wide: the first bit of the fifth byte of cnt_pair (each
//   byte of a store is the byte of its value at the same offset).
// - keep_counter_odd: bump_odd adds 1 to cnt_odd.
// - keep_counter_unknown: set_arg stores an argument into cnt_arg.
// - keep_counter_chain: set_c stores cnt_d into cnt_c, and set_d adds 1
//   to cnt_d: cnt_c keeps no bit once cnt_d keeps none (the stores are
//   checked again until no bit is taken away).
// - keep_counter_init: cnt_init is 1 and clear_init clears its first bit
//   (the bits kept are the file's).
// - keep_counter_exported: set_from stores counter_src, which is
//   exported (another file may write it), into cnt_from (a load keeps
//   only the bits of an object of private data).
// - keep_counter_sum: bump_sum stores into cnt_sum, in the block after,
//   the sum of a load and an argument (two terms that may differ).
// - keep_counter_twice: two loads of cnt_even, one after the other, need
//   not read the same value (another thread may store between them):
//   each load reads a symbol of its own.
// - keep_counter_made: leak_made returns the address of set_made's
//   store, which its block makes from the same immediate and the load
//   base: code outside the file may run the store with any w1.
// - keep_counter_disp: leak_disp adds a shifted immediate, the address
//   of set_disp's store, to the load base it made in the block before.
//
// The section abs_code is at 0x8000 (scripts/make_native_fixtures.sh),
// so its addresses are numbers the code can hold.
//
// Built into cases/libcounters.so; counters_x86_64.S has the cases for
// x86-64.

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

        .macro address sym
        adrp    x8, \sym
        add     x8, x8, :lo12:\sym
        .endm

// 0 if bit \bit of w9 is 0, else -1.
        .macro clear bit
        tbnz    w9, #\bit, 1f
        mov     w0, #0
        ret
1:      mov     w0, #-1
        ret
        .endm

func opaque_counter_even
        address cnt_even
        ldr     w9, [x8]
        clear   0
endfunc opaque_counter_even

func keep_counter_high
        address cnt_even
        ldr     w9, [x8]
        clear   1
endfunc keep_counter_high

func keep_counter_twice
        address cnt_even
        ldr     w9, [x8]
        ldr     w10, [x8]
        cmp     w9, w10
        b.ne    1f
        mov     w0, #0
        ret
1:      mov     w0, #-1
        ret
endfunc keep_counter_twice

func bump_even
        address cnt_even
        ldr     w9, [x8]
        add     w9, w9, #2
        str     w9, [x8]
        ret
endfunc bump_even

// cnt_b is odd: its first bit is 1, so the junk is the side with it 0.
func opaque_counter_chain
        address cnt_b
        ldr     w9, [x8]
        tbz     w9, #0, 1f
        mov     w0, #0
        ret
1:      mov     w0, #-1
        ret
endfunc opaque_counter_chain

func update_b
        address cnt_a
        ldr     w9, [x8]
        add     w9, w9, #15
        and     w9, w9, #127
        address cnt_b
        str     w9, [x8]
        ret
endfunc update_b

func update_a
        address cnt_b
        ldr     w9, [x8]
        add     w9, w9, w9
        address cnt_a
        str     w9, [x8]
        ret
endfunc update_a

func opaque_counter_low
        address cnt_pair
        ldr     w9, [x8]
        clear   0
endfunc opaque_counter_low

func keep_counter_wide
        address cnt_pair
        ldr     w9, [x8, #4]
        clear   0
endfunc keep_counter_wide

func bump_pair
        address cnt_pair
        ldr     x9, [x8]
        mov     x10, #0x100000000
        add     x9, x9, x10
        str     x9, [x8]
        ret
endfunc bump_pair

func opaque_counter_byte
        address cnt_byte
        ldr     w9, [x8]
        clear   0
endfunc opaque_counter_byte

func set_byte
        address cnt_byte
        strb    w0, [x8, #1]
        ret
endfunc set_byte

func keep_counter_odd
        address cnt_odd
        ldr     w9, [x8]
        clear   0
endfunc keep_counter_odd

func bump_odd
        address cnt_odd
        ldr     w9, [x8]
        add     w9, w9, #1
        str     w9, [x8]
        ret
endfunc bump_odd

func keep_counter_unknown
        address cnt_arg
        ldr     w9, [x8]
        clear   0
endfunc keep_counter_unknown

func set_arg
        address cnt_arg
        str     w0, [x8]
        ret
endfunc set_arg

func keep_counter_chain
        address cnt_c
        ldr     w9, [x8]
        clear   0
endfunc keep_counter_chain

func set_c
        address cnt_d
        ldr     w9, [x8]
        address cnt_c
        str     w9, [x8]
        ret
endfunc set_c

func set_d
        address cnt_d
        ldr     w9, [x8]
        add     w9, w9, #1
        str     w9, [x8]
        ret
endfunc set_d

// cnt_init is 1 in the file: kept, its first bit would make the side
// with it 0 the junk.
func keep_counter_init
        address cnt_init
        ldr     w9, [x8]
        tbz     w9, #0, 1f
        mov     w0, #0
        ret
1:      mov     w0, #-1
        ret
endfunc keep_counter_init

func clear_init
        address cnt_init
        ldr     w9, [x8]
        and     w9, w9, #0xfffffffe
        str     w9, [x8]
        ret
endfunc clear_init

func keep_counter_exported
        address cnt_from
        ldr     w9, [x8]
        clear   0
endfunc keep_counter_exported

func set_from
        address counter_src
        ldr     w9, [x8]
        address cnt_from
        str     w9, [x8]
        ret
endfunc set_from

// Known bits across blocks (bits.py). w9 is cnt_even, then 2 more for
// each turn of a loop that never stores it: the propagation keeps, at
// the loop's head, the bits w9 holds on every way in (its first bit, 0).
func opaque_counter_loop
        address cnt_even
        ldr     w9, [x8]
2:      cbz     w0, 3f
        add     w9, w9, #2
        sub     w0, w0, #1
        b       2b
3:      clear   0
endfunc opaque_counter_loop

// 1 more for each turn: the bit is 0 on the first way in, not on the
// way back.
func keep_counter_loop
        address cnt_even
        ldr     w9, [x8]
2:      cbz     w0, 3f
        add     w9, w9, #1
        sub     w0, w0, #1
        b       2b
3:      clear   0
endfunc keep_counter_loop

// A load of cnt_even keeps only its first bit wherever it flows: the
// second is not known in the next block.
func keep_counter_far
        address cnt_even
        ldr     w9, [x8]
        cbz     w0, 2f
        ret
2:      clear   1
endfunc keep_counter_far

// bump_across stores into cnt_across what it loaded in another block,
// plus 2 on one way: the check of the stores keeps the bits a register
// holds on every way into the store's block.
func opaque_counter_across
        address cnt_across
        ldr     w9, [x8]
        clear   0
endfunc opaque_counter_across

func bump_across
        address cnt_across
        ldr     w9, [x8]
        cbz     w0, 2f
        add     w9, w9, #2
2:      str     w9, [x8]
        ret
endfunc bump_across

// bump_split adds 1 on one way: the first way in (straight from the
// load) keeps the bit, the other does not.
func keep_counter_split
        address cnt_split
        ldr     w9, [x8]
        clear   0
endfunc keep_counter_split

func bump_split
        address cnt_split
        ldr     w9, [x8]
        cbz     w0, 2f
        add     w9, w9, #1
2:      str     w9, [x8]
        ret
endfunc bump_split

// bump_double stores into cnt_double, in the next block, a sum that
// holds a term twice (x + x is even whatever x is: bits.py, as LLVM's
// InstCombine writes it, x << 1). bump_sum stores the sum of two values
// that may differ, which is not twice either.
func opaque_counter_double
        address cnt_double
        ldr     w9, [x8]
        clear   0
endfunc opaque_counter_double

func bump_double
        address cnt_double
        ldr     w9, [x8]
        add     w9, w9, w0
        add     w9, w9, w9
        cbz     w1, 2f
        add     w9, w9, #2
2:      str     w9, [x8]
        ret
endfunc bump_double

func keep_counter_sum
        address cnt_sum
        ldr     w9, [x8]
        clear   0
endfunc keep_counter_sum

func bump_sum
        address cnt_sum
        ldr     w9, [x8]
        add     w9, w9, w0
        cbz     w1, 2f
        add     w9, w9, #2
2:      str     w9, [x8]
        ret
endfunc bump_sum

// A call keeps only the callee-saved registers: set_saved keeps cnt_saved
// in w19 across a call, set_call keeps cnt_call in w9, which one_x9
// writes.
func opaque_counter_saved
        address cnt_saved
        ldr     w9, [x8]
        clear   0
endfunc opaque_counter_saved

// (The counters' addresses in x10: x8 is read by a call.)
func set_saved
        stp     x19, x30, [sp, #-16]!
        adrp    x10, cnt_saved
        add     x10, x10, :lo12:cnt_saved
        ldr     w19, [x10]
        bl      one_x9
        adrp    x10, cnt_saved
        add     x10, x10, :lo12:cnt_saved
        str     w19, [x10]
        ldp     x19, x30, [sp], #16
        ret
endfunc set_saved

func keep_counter_call
        address cnt_call
        ldr     w9, [x8]
        clear   0
endfunc keep_counter_call

func set_call
        stp     x29, x30, [sp, #-16]!
        adrp    x10, cnt_call
        add     x10, x10, :lo12:cnt_call
        ldr     w9, [x10]
        bl      one_x9
        adrp    x10, cnt_call
        add     x10, x10, :lo12:cnt_call
        str     w9, [x10]
        ldp     x29, x30, [sp], #16
        ret
endfunc set_call

func one_x9
        mov     w9, #1
        ret
endfunc one_x9

// set_rootloop stores w1 at .Lrootloop_entry (a label with no symbol:
// in the function), which its start and its loop enter with w1 = 2,
// and code outside the file with any value (its address is in
// rootloop_at): a block entered from outside the file knows no bit.
func keep_counter_rootloop
        address cnt_root
        ldr     w9, [x8]
        clear   0
endfunc keep_counter_rootloop

func set_rootloop
        mov     w1, #2
.Lrootloop_entry:
        address cnt_root
        str     w1, [x8]
        cbz     w0, 2f
        sub     w0, w0, #1
        b       .Lrootloop_entry
2:      ret
endfunc set_rootloop

// Code that the graph shows no way into (private.py, Check._entered).
// bump_pad stores 2 at .Lpad_store, which a branch goes to and which is
// also the landing pad of its call (its LSDA names it): the unwinder
// resumes there with w9 as the callee left it. A landing pad is
// entered as a root is, and knows no bit.
func keep_counter_pad
        address cnt_pad
        ldr     w9, [x8]
        clear   0
endfunc keep_counter_pad

func bump_pad
        .cfi_startproc
        .cfi_personality 0x9b, DW.ref.counter_personality
        .cfi_lsda 0x1b, .Lpad_lsda
        stp     x29, x30, [sp, #-16]!
        .cfi_def_cfa_offset 16
        .cfi_offset w30, -8
        .cfi_offset w29, -16
        mov     w9, #2
        cbz     w1, .Lpad_store
.Lpad_call:
        bl      counter_sink
.Lpad_after:
        ldp     x29, x30, [sp], #16
        ret
.Lpad_store:
        adrp    x10, cnt_pad
        add     x10, x10, :lo12:cnt_pad
        str     w9, [x10]
        ldp     x29, x30, [sp], #16
        ret
        .cfi_endproc
endfunc bump_pad

// set_lsda's LSDA has an LPStart of its own, which the check does not
// read: the unwinder may resume the function at any instruction, so its
// store (of 2) may store anything.
func keep_counter_lsda
        address cnt_lsda
        ldr     w9, [x8]
        clear   0
endfunc keep_counter_lsda

func set_lsda
        .cfi_startproc
        .cfi_personality 0x9b, DW.ref.counter_personality
        .cfi_lsda 0x1b, .Llsda_own
        mov     w1, #2
        address cnt_lsda
        str     w1, [x8]
        ret
        .cfi_endproc
endfunc set_lsda

// set_inside stores 2, but a word of data (inside_at) holds the address
// of the store's instructions, in the middle of the block (angr starts
// no block there): code outside the file may run them with any w1.
func keep_counter_inside
        address cnt_inside
        ldr     w9, [x8]
        clear   0
endfunc keep_counter_inside

func set_inside
        mov     w1, #2
.Linside_entry:
        address cnt_inside
        str     w1, [x8]
        ret
endfunc set_inside

// The same, but the store is in the next block: the blocks that a block
// entered in its middle leads to are entered with no bit known.
func keep_counter_next
        address cnt_next
        ldr     w9, [x8]
        clear   0
endfunc keep_counter_next

func set_next
        mov     w1, #2
.Lnext_entry:
        cbz     w0, 2f
        ret
2:      address cnt_next
        str     w1, [x8]
        ret
endfunc set_next

// set_side adds 1 to cnt_side only on the side of a branch that its
// first bit, 0, never takes. The check takes no way whose guard the bits
// kept make false, and no store in a block that no other way reaches
// (Check.register_bits), as the propagation takes no such edge: LLVM
// writes such stores where it copies a counter's update into the side
// of a predicate that the counter's parity never takes
// (experiments/native_bcf/counterpass on cJSON at -O2).
func opaque_counter_side
        address cnt_side
        ldr     w9, [x8]
        clear   0
endfunc opaque_counter_side

func set_side
        address cnt_side
        ldr     w9, [x8]
        tbz     w9, #0, 1f
        add     w9, w9, #1
        str     w9, [x8]
        ret
1:      add     w9, w9, #2
        str     w9, [x8]
        ret
endfunc set_side

// set_maybe adds 1 to cnt_maybe where its argument is 0: a guard that
// the bits do not decide may hold.
func keep_counter_maybe
        address cnt_maybe
        ldr     w9, [x8]
        clear   0
endfunc keep_counter_maybe

func set_maybe
        address cnt_maybe
        ldr     w9, [x8]
        cbnz    w0, 1f
        add     w9, w9, #1
        str     w9, [x8]
1:      ret
endfunc set_maybe

// set_within is set_side with a reference into the side the parity never
// takes, before its store: code outside the file may run the store with
// any w9, whether a way in reaches its block or not.
func keep_counter_within
        address cnt_within
        ldr     w9, [x8]
        clear   0
endfunc keep_counter_within

func set_within
        address cnt_within
        ldr     w9, [x8]
        tbz     w9, #0, 1f
        add     w9, w9, #1
.Lwithin_entry:
        address cnt_within
        str     w9, [x8]
        ret
1:      add     w9, w9, #2
        str     w9, [x8]
        ret
endfunc set_within

// A pass after another reads the output of the one before, and leaves
// out of the scan of code not analysed (private.scan) the code that the
// check of the pass before ran and that no way reaches now
// (Check.cut_off): the patches before cut it off. The first pass patches
// opaque_counter_cut's cbnz (cnt_later is 0, and the only store into it
// writes 0), which cuts off the adrp of cnt_later's page after it, and
// threads opaque_counter_later's jump back to 9b (w9 is 1 there); the
// second then sees only the entry's way into 9b, where w9 is
// cnt_later & 1, 0, and proves its cbnz. Without the rule the adrp
// drops every object of the page in the second pass.
func opaque_counter_later
        address cnt_later
        ldr     w9, [x8]
        and     w9, w9, #1
9:      cbnz    w9, 8f              // proven in the second pass
        mov     w9, #1
        mov     w0, #7              // live at the ret: no fold
        b       9b                  // threaded to 8f
8:      ret
endfunc opaque_counter_later

func opaque_counter_cut
        address cnt_later
        ldr     w10, [x8]
        cbnz    w10, 1f             // never taken: a nop
        ret
1:      address cnt_later           // cut off by the nop
        str     wzr, [x8]
        ret
endfunc opaque_counter_cut

func counter_sink
        ret
endfunc counter_sink

func counter_personality
        ret
endfunc counter_personality

        .section .gcc_except_table,"a",%progbits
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
        .xword  0
        .byte   0xff                    // no type table
        .byte   0x01                    // call sites: uleb128
        .uleb128 0                      // none
        .text

        .section abs_code, "ax", %progbits
.Labs:
func opaque_counter_number
        address cnt_number
        ldr     w9, [x8]
        clear   0
endfunc opaque_counter_number

func number_cmp
        mov     w8, #(0x8000 + .Lnumber_entry - .Labs)
        cmp     w0, w8
        cset    w0, eq
        ret
endfunc number_cmp

func set_number
        mov     w1, #2
.Lnumber_entry:
        address cnt_number
        str     w1, [x8]
        ret
endfunc set_number

func keep_counter_made
        address cnt_made
        ldr     w9, [x8]
        clear   0
endfunc keep_counter_made

func leak_made
        mov     x1, #(0x8000 + .Lmade_entry - .Labs)
        adr     x2, .Labs
        sub     x2, x2, #8, lsl #12     // the load base
        add     x0, x2, x1
        ret
endfunc leak_made

func set_made
        mov     w1, #2
.Lmade_entry:
        address cnt_made
        str     w1, [x8]
        ret
endfunc set_made

func keep_counter_disp
        address cnt_disp
        ldr     w9, [x8]
        clear   0
endfunc keep_counter_disp

func leak_disp
        adrp    x8, __ehdr_start        // the load base
        cbz     w0, 1f
        mov     x0, #0
        ret
1:      add     x0, x8, #9, lsl #12     // .Ldisp_entry
        ret
endfunc leak_disp

        .org    0xffc
func set_disp
        mov     w1, #2
.Ldisp_entry:
        address cnt_disp
        str     w1, [x8]
        ret
endfunc set_disp
        .text

        .data
        .p2align 3
        .type   cnt_even, %object
cnt_even:
        .word   4
        .size   cnt_even, 4
        .type   cnt_a, %object
cnt_a:
        .word   0
        .size   cnt_a, 4
        .type   cnt_b, %object
cnt_b:
        .word   1
        .size   cnt_b, 4
        .type   cnt_byte, %object
cnt_byte:
        .word   4
        .size   cnt_byte, 4
        .p2align 3
        .type   cnt_pair, %object
cnt_pair:
        .xword  0
        .size   cnt_pair, 8
        .type   cnt_odd, %object
cnt_odd:
        .word   4
        .size   cnt_odd, 4
        .type   cnt_arg, %object
cnt_arg:
        .word   4
        .size   cnt_arg, 4
        .type   cnt_c, %object
cnt_c:
        .word   0
        .size   cnt_c, 4
        .type   cnt_d, %object
cnt_d:
        .word   0
        .size   cnt_d, 4
        .type   cnt_init, %object
cnt_init:
        .word   1
        .size   cnt_init, 4
        .type   cnt_from, %object
cnt_from:
        .word   0
        .size   cnt_from, 4
        .type   cnt_across, %object
cnt_across:
        .word   0
        .size   cnt_across, 4
        .type   cnt_split, %object
cnt_split:
        .word   0
        .size   cnt_split, 4
        .type   cnt_double, %object
cnt_double:
        .word   0
        .size   cnt_double, 4
        .type   cnt_sum, %object
cnt_sum:
        .word   0
        .size   cnt_sum, 4
        .type   cnt_saved, %object
cnt_saved:
        .word   0
        .size   cnt_saved, 4
        .type   cnt_call, %object
cnt_call:
        .word   0
        .size   cnt_call, 4
        .type   cnt_root, %object
cnt_root:
        .word   0
        .size   cnt_root, 4
        .type   cnt_pad, %object
cnt_pad:
        .word   0
        .size   cnt_pad, 4
        .type   cnt_lsda, %object
cnt_lsda:
        .word   0
        .size   cnt_lsda, 4
        .type   cnt_inside, %object
cnt_inside:
        .word   0
        .size   cnt_inside, 4
        .type   cnt_next, %object
cnt_next:
        .word   0
        .size   cnt_next, 4
        .type   cnt_side, %object
cnt_side:
        .word   0
        .size   cnt_side, 4
        .type   cnt_maybe, %object
cnt_maybe:
        .word   0
        .size   cnt_maybe, 4
        .type   cnt_within, %object
cnt_within:
        .word   0
        .size   cnt_within, 4
        .type   cnt_later, %object
cnt_later:
        .word   0
        .size   cnt_later, 4
        .type   cnt_number, %object
cnt_number:
        .word   0
        .size   cnt_number, 4
        .type   cnt_made, %object
cnt_made:
        .word   0
        .size   cnt_made, 4
        .type   cnt_disp, %object
cnt_disp:
        .word   0
        .size   cnt_disp, 4
        .globl  counter_src
        .protected counter_src
        .type   counter_src, %object
counter_src:
        .word   0
        .size   counter_src, 4

// A reference to .Lrootloop_entry (not in .data: no padding there).
        .section .data.rel.ro, "aw"
        .p2align 3
        .type   rootloop_at, %object
rootloop_at:
        .xword  .Lrootloop_entry
        .size   rootloop_at, 8
        .type   inside_at, %object
inside_at:
        .xword  .Linside_entry
        .xword  .Lnext_entry
        .xword  .Lwithin_entry
        .size   inside_at, 24
        .hidden DW.ref.counter_personality
        .type   DW.ref.counter_personality, %object
DW.ref.counter_personality:
        .xword  counter_personality
        .size   DW.ref.counter_personality, 8
