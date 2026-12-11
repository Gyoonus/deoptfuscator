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
// - keep_counter_twice: two loads of cnt_even, one after the other, need
//   not read the same value (another thread may store between them):
//   each load reads a symbol of its own.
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
        .globl  counter_src
        .protected counter_src
        .type   counter_src, %object
counter_src:
        .word   0
        .size   counter_src, 4
