// Jumps into a dispatcher (src/deopt/native/deflat.py): the jump at the
// end of a block is retargeted past the dispatcher when the values at
// that block decide each branch of the dispatcher, the dispatcher's code
// on the way only writes registers, cannot fault, and what it writes is
// dead where the jump then goes.
//
// Every dispatcher here tests a state in w9 that differs between the ways
// into it, so none of its branches is constant: only the jumps into it
// can change (but in opaque_flat_entry, once they are). Each opaque_*
// function has the jumps the comments mark as threaded, and only those. No jump of a keep_* function may be threaded
// (tests/test_native.py); each one fails without one rule of deflat.py
// (experiments/native_bcf/mutate.py).
//
// Built into cases/libdeflat.so; deflat_x86_64.S has the cases for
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

// The dispatcher: state 1 goes to 7b, state 2 to 8b, any other returns.
        .macro dispatch
9:      cmp     w9, #1
        b.eq    7b
        cmp     w9, #2
        b.eq    8b
        ret
        .endm

// Flattened: three states in a register, each case stores and sets the
// next one.
func opaque_flat
        mov     w9, #1
        b       9f                  // threaded to 7f
7:      str     w0, [x1]
        mov     w9, #2
        b       9f                  // threaded to 8f
8:      str     w0, [x1, #4]
        mov     w9, #3
        b       9f                  // threaded to the ret
        dispatch
endfunc opaque_flat

// The function's entry falls into the dispatcher, with no jump to
// thread, as code built at -O0 does. The first pass threads the jumps of
// the cases; the dispatcher is then entered only from the entry, with
// state 2, and the second pass proves its branches (b.eq 7f never taken,
// b.eq 8f always) and threads the jump between them, through a branch
// proven constant (bcf.deobfuscate_so's passes).
func opaque_flat_entry
        mov     w9, #2
1:      cmp     w9, #1
        b.eq    7f
        b       4f                  // threaded to 8f (second pass)
4:      cmp     w9, #2
        b.eq    8f
        b       3f
7:      str     w0, [x1]
        mov     w9, #3
        b       1b                  // threaded to the ret
8:      str     w0, [x1, #4]
        mov     w9, #1
        b       1b                  // threaded to 7f
3:      ret
endfunc opaque_flat_entry

// The state in a stack slot, which the dispatcher loads.
func opaque_flat_slot
        sub     sp, sp, #16
        mov     w8, #1
        str     w8, [sp, #12]
        b       1f                  // threaded to 7f
7:      str     w0, [x1]
        mov     w8, #2
        str     w8, [sp, #12]
        b       1f                  // threaded to 8f
8:      str     w0, [x1, #4]
        mov     w8, #3
        str     w8, [sp, #12]
        b       1f                  // threaded to 2f
1:      ldr     w9, [sp, #12]
        cmp     w9, #1
        b.eq    7b
        cmp     w9, #2
        b.eq    8b
2:      add     sp, sp, #16
        ret
endfunc opaque_flat_slot

// The next state chosen by a select whose condition is constant (the
// bogus control flow of a flattened function, x * (x + 1) is even): the
// select is patched into a move first, and the jump is threaded on the
// patched code.
func opaque_flat_select
        add     w12, w0, #1
        mul     w12, w0, w12
        tst     w12, #1
        mov     w10, #1
        mov     w11, #2
        csel    w9, w10, w11, eq    // mov w9, w10
        b       9f                  // threaded to 7f
7:      str     w0, [x1]
        mov     w9, #2
        b       9f                  // threaded to 8f
8:      str     w0, [x1, #4]
        mov     w9, #3
        b       9f                  // threaded to the ret
        dispatch
endfunc opaque_flat_select

// A real condition chooses the next state (flattening turns a branch
// into a select of the state): the select and the jump after it become
// a conditional branch to one case and a jump to the other.
func opaque_flat_cond
        mov     w9, #1
        b       9f                  // threaded to 7f
7:      str     w0, [x1]
        cmp     w0, #5
        mov     w10, #2
        mov     w11, #3
        csel    w9, w10, w11, lt    // b.lt 8f, then b to the ret
        b       9f
8:      str     w0, [x1, #4]
        mov     w9, #3
        b       9f                  // threaded to the ret
        dispatch
endfunc opaque_flat_cond

// A select in a tail two cases share (compilers merge blocks that end
// alike): its block is entered with two states. Each case's jump and the
// instruction before it become a conditional branch on the select's
// condition (the flags of the case's cmp, which nothing changes on the
// way) and a jump.
func opaque_flat_tail
        mov     w9, #1
        b       9f                  // threaded to 7f
7:      str     w0, [x1]
        cmp     w0, #5
        mov     w10, #2
        mov     w11, #3
        b       6f                  // with the mov: b.lt 8f, b to the ret
8:      str     w0, [x1, #4]
        cmp     w0, #9
        mov     w10, #3
        mov     w11, #1
        b       6f                  // with the mov: b.lt to the ret, b 7b
6:      csel    w9, w10, w11, lt
        b       9f
        dispatch
endfunc opaque_flat_tail

// The tail select reads the flags of the second cmp, not those of the
// first: a branch before the second cmp would test the wrong ones. (In
// the second way in, the cmp is right before the jump, so the flags
// before it are unknown: no tail of either block can be replaced, in
// this function and in the three after it. The state is 1 or 3 on one
// way, 2 or the fourth argument on the other, so no branch of the
// dispatcher is constant, and the second way's jump does not fork: past
// the select, the dispatcher's test of 1 decides nothing. The first
// way's jump forks, past the select, on the flags of the second cmp, to
// case 1 or the return, and becomes a branch on them after what is kept,
// in this function and in the three after it: rewrite_fork, checked by
// hand in tests/test_native.py, THREADS.)
func keep_thread_tail_flags
        cbz     w2, 1f
        mov     w10, #1
        mov     w11, #3
        cmp     w0, #5
        cmp     w0, #7
        b       6f
1:      mov     w10, #2
        mov     w11, w3
        cmp     w0, #3
        b       6f
7:      str     w0, [x1]
        ret
8:      str     w0, [x1, #4]
        ret
6:      csel    w9, w10, w11, lt
        b       9f
        dispatch
endfunc keep_thread_tail_flags

// The tail to replace writes w12, which case 1 reads.
func keep_thread_tail_live
        cbz     w2, 1f
        mov     w10, #1
        mov     w11, #3
        cmp     w0, #5
        mov     w12, #7
        b       6f
1:      mov     w10, #2
        mov     w11, w3
        mov     w12, #8
        cmp     w0, #3
        b       6f
7:      str     w12, [x1]
        ret
8:      str     w0, [x1, #4]
        ret
6:      csel    w9, w10, w11, lt
        b       9f
        dispatch
endfunc keep_thread_tail_live

// The tail to replace stores.
func keep_thread_tail_store
        cbz     w2, 1f
        mov     w10, #1
        mov     w11, #3
        cmp     w0, #5
        str     w0, [x1, #8]
        b       6f
1:      mov     w10, #2
        mov     w11, w3
        cmp     w0, #3
        b       6f
7:      str     w0, [x1]
        ret
8:      str     w0, [x1, #4]
        ret
6:      csel    w9, w10, w11, lt
        b       9f
        dispatch
endfunc keep_thread_tail_store

// The tail to replace loads from an argument (it may fault).
func keep_thread_tail_load
        cbz     w2, 1f
        mov     w10, #1
        mov     w11, #3
        cmp     w0, #5
        ldr     w12, [x3]
        b       6f
1:      mov     w10, #2
        mov     w11, w3
        cmp     w0, #3
        b       6f
7:      str     w0, [x1]
        ret
8:      str     w0, [x1, #4]
        ret
6:      csel    w9, w10, w11, lt
        b       9f
        dispatch
endfunc keep_thread_tail_load

// As opaque_flat_cond, but the case the select leads to reads the state
// it chose: the select stays.
func keep_thread_select_live
        str     w0, [x1]
        cmp     w0, #5
        mov     w10, #2
        mov     w11, #3
        csel    w9, w10, w11, lt
        b       9f
8:      str     w9, [x1, #4]
        ret
9:      cmp     w9, #2
        b.eq    8b
        ret
endfunc keep_thread_select_live

// The state is the argument: every branch of the dispatcher can go both
// ways after the jump.
func keep_thread_undecided
        mov     w9, w0
        b       9f
7:      str     w0, [x1]
        ret
8:      str     w0, [x1, #4]
        ret
        dispatch
endfunc keep_thread_undecided

// A store on the way, through an argument: it is not skipped (only
// stores into the function's frame at a known offset are).
func keep_thread_store
        mov     w9, #1
        b       1f
2:      mov     w9, #2
        b       1f
1:      str     w9, [x1]
        cmp     w9, #1
        b.eq    3f
        ret
3:      mov     w0, #1
        b       2b
endfunc keep_thread_store

// A memory barrier on the way: it only orders memory, but it is not
// skipped either (only instructions known to write registers alone are).
func keep_thread_barrier
        mov     w9, #1
        b       1f
2:      mov     w9, #2
        b       1f
1:      dmb     ish
        cmp     w9, #1
        b.eq    3f
        ret
3:      str     w0, [x1]
        b       2b
endfunc keep_thread_barrier

// A load from an argument on the way: it may fault, and w10 is dead
// after it. The address depends on the state: no way reads the same
// bytes twice (bytes read before cannot fault, propagate.read).
func keep_thread_load
        mov     w9, #1
        b       1f
2:      mov     w9, #2
        b       1f
1:      ldr     w10, [x0, w9, uxtw #2]
        cmp     w9, #1
        b.eq    3f
        ret
3:      str     w0, [x1]
        b       2b
endfunc keep_thread_load

// A load from a constant address outside the file.
func keep_thread_load_constant
        mov     w9, #1
        b       1f
2:      mov     w9, #2
        b       1f
1:      mov     x10, #16
        ldr     w10, [x10]
        cmp     w9, #1
        b.eq    3f
        ret
3:      str     w0, [x1]
        b       2b
endfunc keep_thread_load_constant

// A load below the stack pointer, in memory no function has made its
// frame (AAPCS64 has no red zone); at an address that depends on the
// state, as in keep_thread_load.
func keep_thread_load_below_sp
        mov     w9, #1
        b       1f
2:      mov     w9, #2
        b       1f
1:      add     x10, sp, w9, uxtw #2
        ldur    w10, [x10, #-20]
        cmp     w9, #1
        b.eq    3f
        ret
3:      str     w0, [x1]
        b       2b
endfunc keep_thread_load_below_sp

// A load far above the stack pointer at the function's start, past what
// the stack may hold; at an address that depends on the state, as in
// keep_thread_load.
func keep_thread_load_above
        mov     w9, #1
        b       1f
2:      mov     w9, #2
        b       1f
1:      mov     x10, sp
        add     x10, x10, #0x100, lsl #12
        ldr     w10, [x10, w9, uxtw #2]
        cmp     w9, #1
        b.eq    3f
        ret
3:      str     w0, [x1]
        b       2b
endfunc keep_thread_load_above

// The dispatcher loads 4 bytes of the argument that the entry read
// before, among 8: that load did not fault, and nothing on the way (no
// call) may unmap them, so this one cannot fault either.
func opaque_thread_read
        ldr     x10, [x0]
        mov     w9, #1
        b       1f                  // threaded to 3f
2:      mov     w9, #2
        b       1f                  // threaded to the ret
1:      ldr     w11, [x0, #4]
        cmp     w9, #1
        b.eq    3f
        ret
3:      str     w0, [x1]
        b       2b
endfunc opaque_thread_read

// The dispatcher loads a global through its slot of the GOT, which the
// entry read before: the slot is read-only once relocated, so it holds
// the address the entry loaded from (jumps.StaticMemory.fixed), and the
// load cannot fault.
func opaque_thread_rom
        adrp    x10, :got:ext_data
        ldr     x10, [x10, :got_lo12:ext_data]
        ldr     w12, [x10]
        mov     w9, #1
        b       1f                  // threaded to 3f
2:      mov     w9, #2
        b       1f                  // threaded to the ret
1:      adrp    x10, :got:ext_data
        ldr     x10, [x10, :got_lo12:ext_data]
        ldr     w11, [x10]
        cmp     w9, #1
        b.eq    3f
        ret
3:      str     w0, [x1]
        b       2b
endfunc opaque_thread_rom

// The argument is read on one way into the entry's jump only: on the
// other, the dispatcher's load may fault. The case's jump loads 4 bytes
// further, which nothing read.
func keep_thread_read_one_way
        mov     w9, #1
        cbz     w2, 4f
        ldr     w10, [x0]
4:      b       1f
2:      add     x0, x0, #4
        mov     w9, #2
        b       1f
1:      ldr     w11, [x0]
        cmp     w9, #1
        b.eq    3f
        ret
3:      str     w0, [x1]
        b       2b
endfunc keep_thread_read_one_way

// The argument is read, then a function is called, which may unmap it.
func keep_thread_read_call
        stp     x29, x30, [sp, #-32]!
        str     x19, [sp, #16]
        mov     x19, x0
        ldr     w10, [x19]
        bl      ext_call
        mov     w9, #1
        b       1f
2:      add     x19, x19, #4
        mov     w9, #2
        b       1f
1:      ldr     w11, [x19]
        cmp     w9, #1
        b.eq    3f
        ldr     x19, [sp, #16]
        ldp     x29, x30, [sp], #32
        ret
3:      str     w0, [x1]
        b       2b
endfunc keep_thread_read_call

// The entry read 4 bytes of the argument, the dispatcher loads 8; the
// case's jump loads the 8 after those.
func keep_thread_read_wider
        ldr     w10, [x0]
        mov     w9, #1
        b       1f
2:      add     x0, x0, #8
        mov     w9, #2
        b       1f
1:      ldr     x11, [x0]
        cmp     w9, #1
        b.eq    3f
        ret
3:      str     w0, [x1]
        b       2b
endfunc keep_thread_read_wider

// The entry read the argument, the dispatcher loads the 4 bytes before
// it.
func keep_thread_read_below
        ldr     w10, [x0]
        mov     w9, #1
        b       1f
2:      add     x0, x0, #4
        mov     w9, #2
        b       1f
1:      ldur    w11, [x0, #-4]
        cmp     w9, #1
        b.eq    3f
        ret
3:      str     w0, [x1]
        b       2b
endfunc keep_thread_read_below

// The entry read the argument; the dispatcher loads at twice it, an
// offset from it that is not one for every value.
func keep_thread_read_scaled
        ldr     w10, [x0]
        mov     w9, #1
        b       1f
2:      add     x0, x0, #4
        mov     w9, #2
        b       1f
1:      ldr     w11, [x0, x0]
        cmp     w9, #1
        b.eq    3f
        ret
3:      str     w0, [x1]
        b       2b
endfunc keep_thread_read_scaled

// The dispatcher moves w3 into w2, which a return reads, where the two
// hold the same value on every way in: skipping the select leaves w2 as
// it was.
func opaque_thread_same
        mov     w2, #5
        mov     w3, #5
        mov     w9, #1
        b       1f                  // threaded to 3f
2:      mov     w9, #2
        b       1f                  // threaded to the ret
1:      cmp     w0, #10
        csel    w2, w3, w2, lt
        cmp     w9, #1
        b.eq    3f
        ret
3:      str     w0, [x1]
        b       2b
endfunc opaque_thread_same

// The same with 6 in w3: the select may change w2.
func keep_thread_same_other
        mov     w2, #5
        mov     w3, #6
        mov     w9, #1
        b       1f
2:      mov     w9, #2
        b       1f
1:      cmp     w0, #10
        csel    w2, w3, w2, lt
        cmp     w9, #1
        b.eq    3f
        ret
3:      str     w0, [x1]
        b       2b
endfunc keep_thread_same_other

// The dispatcher writes 7 into w2, which a return reads. The entry's
// jump is threaded past it, to 3f, where w2 is dead: from there on w2
// need not hold 7, although on every way into 3f before the threading
// it does. The case's jump must not skip the write too. (A later pass
// proves the dispatcher's b.eq never taken: only the case's jump still
// enters it, with state 2.)
func keep_thread_same_dead
        mov     w9, #1
        b       1f                  // threaded to 3f
1:      mov     w2, #7
        cmp     w9, #1
        b.eq    3f
        ret
3:      str     w0, [x1]
        mov     w9, #2
        b       1b
endfunc keep_thread_same_dead

// A select of the state is threaded first: its walks go past the
// dispatcher, which writes 7 into w2, to 3f and 4f, where w2 is dead.
// From there w2 need not hold 7, although on every way into 3f before
// the threading it does: 3f's jump must not skip the write too. (4f's
// jump goes to 3f, past the dispatcher; a later pass proves its branches
// never taken: only 3f's jump still enters it, with state 2.)
func keep_thread_same_select
        mov     w9, #1
        mov     w10, #3
        cmp     w0, #0
        csel    w9, w10, w9, ne     // threaded: a branch to 4f, a jump to 3f
        b       1f
1:      mov     w2, #7
        cmp     w9, #1
        b.eq    3f
        cmp     w9, #3
        b.eq    4f
        ret
3:      str     w0, [x1]
        mov     w9, #2
        b       1b
4:      str     w0, [x1, #4]
        mov     w9, #1
        b       1b                  // threaded to 3f
endfunc keep_thread_same_select

// The same through a call: w19, which the dispatcher writes and a return
// reads, is kept across it (the convention), so what the entry's jump
// leaves in it still reaches the jump after the call.
func keep_thread_same_call
        stp     x29, x30, [sp, #-16]!
        mov     w9, #1
        b       1f                  // threaded to 3f
1:      mov     w19, #7
        cmp     w9, #1
        b.eq    3f
        ldp     x29, x30, [sp], #16
        ret
3:      str     w0, [x1]
        bl      ext_call
        mov     w9, #2
        b       1b
endfunc keep_thread_same_call

// The dispatcher writes w0, which the case it leads to reads (state 1)
// and the function returns (state 2).
func keep_thread_live
        cbz     w2, 1f
        mov     w9, #1
        b       9f
1:      mov     w9, #2
        b       9f
9:      mov     w0, #7
        cmp     w9, #1
        b.eq    7f
        ret
7:      add     w0, w0, #1
        ret
endfunc keep_thread_live

// A jump whose targets are not known may enter the block of the jump
// below at the jump itself, with any state.
func keep_thread_unknown_jump
        cbz     w0, 1f
        br      x2
1:      mov     w9, #1
        b       9f
7:      str     w0, [x1]
        mov     w9, #2
        b       9f
8:      str     w0, [x1, #4]
        mov     w9, #3
        b       9f
        dispatch
endfunc keep_thread_unknown_jump

// Code built at -O0 keeps every value in a slot of the frame, the state
// and what the dispatcher computes from it. The walk then stores, into
// the frame at known offsets between the stack pointer and the frame's
// start; the bytes it stores must be dead where the jump goes, as the
// registers it writes: on every way from there, stored again before
// anything may read them, or the function returns.

// Flattened at -O0: the state in [x29, #-4], the dispatcher's values in
// [sp, #8], [sp, #4] and [sp]. Each case stores the state, and the
// dispatcher stores its slots before it reads them. Case 2 calls strlen,
// which takes all of its arguments in registers.
func opaque_flat_o0
        sub     sp, sp, #32
        stp     x29, x30, [sp, #16]
        add     x29, sp, #16
        mov     w8, #1
        stur    w8, [x29, #-4]
        b       1f                  // threaded to 7f
7:      str     w0, [x1]
        mov     w8, #2
        stur    w8, [x29, #-4]
        b       1f                  // threaded to 8f
8:      str     w0, [x1, #4]
        mov     x0, x1
        bl      strlen
        mov     w8, #3
        stur    w8, [x29, #-4]
        b       1f                  // threaded to 3f
1:      ldur    w8, [x29, #-4]
        str     w8, [sp, #8]
        subs    w8, w8, #1
        str     w8, [sp, #4]
        b.eq    7b
        ldr     w8, [sp, #8]
        subs    w8, w8, #2
        str     w8, [sp]
        b.eq    8b
3:      mov     w0, wzr
        ldp     x29, x30, [sp, #16]
        add     sp, sp, #32
        ret
endfunc opaque_flat_o0

// The same, where the frame keeps the address of the state's slot in
// [sp, #16] and each case stores the state through it (as Hikari's
// flattening does at -O0). The return drops that slot as it
// frees the frame, which lets the address out, but only into memory
// below the stack pointer, where nothing the frame held before can be
// read from: the bytes the jump of 8f skips ([sp, #8], [sp, #4], [sp])
// are dead at 3f (stack.py, below_sp).
func opaque_flat_o0_freed
        sub     sp, sp, #48
        stp     x29, x30, [sp, #32]
        add     x29, sp, #32
        sub     x8, x29, #4
        str     x8, [sp, #16]
        mov     w8, #1
        ldr     x9, [sp, #16]
        str     w8, [x9]
        b       1f                  // threaded to 7f
7:      str     w0, [x1]
        mov     w8, #2
        ldr     x9, [sp, #16]
        str     w8, [x9]
        b       1f                  // threaded to 8f
8:      str     w0, [x1, #4]
        mov     w8, #3
        ldr     x9, [sp, #16]
        str     w8, [x9]
        b       1f                  // threaded to 3f
1:      ldur    w8, [x29, #-4]
        str     w8, [sp, #8]
        subs    w8, w8, #1
        str     w8, [sp, #4]
        b.eq    7b
        ldr     w8, [sp, #8]
        subs    w8, w8, #2
        str     w8, [sp]
        b.eq    8b
3:      mov     w0, wzr
        ldp     x29, x30, [sp, #32]
        add     sp, sp, #48
        ret
endfunc opaque_flat_o0_freed

// The keep_thread_slot_* functions: state 1 jumps to the dispatcher,
// state 2 falls into it, so the dispatcher's branch is not constant and
// only the jump of state 1 can be threaded, to 7f. The dispatcher stores
// [sp, #8] and [sp, #4]; what 7f does with them keeps the jump. It works
// in w9, which no call reads (x8 is the indirect result register), so
// that only the slots keep it.
        .macro enter_o0
        sub     sp, sp, #32
        stp     x29, x30, [sp, #16]
        add     x29, sp, #16
        cbz     w2, 2f
        mov     w9, #1
        stur    w9, [x29, #-4]
        b       1f
2:      mov     w9, #2
        stur    w9, [x29, #-4]
        .endm

        .macro leave_o0
        ldp     x29, x30, [sp, #16]
        add     sp, sp, #32
        .endm

        .macro dispatch_o0
1:      ldur    w9, [x29, #-4]
        str     w9, [sp, #8]
        subs    w9, w9, #1
        str     w9, [sp, #4]
        b.eq    7f
        str     w0, [x1]
        leave_o0
        ret
        .endm

// Case 1 reads a slot the dispatcher stores.
func keep_thread_slot_read
        enter_o0
        dispatch_o0
7:      ldr     w0, [sp, #4]
        leave_o0
        ret
endfunc keep_thread_slot_read

// Case 1 stores one byte of [sp, #4], then reads all four.
func keep_thread_slot_partial
        enter_o0
        dispatch_o0
7:      strb    wzr, [sp, #4]
        ldr     w0, [sp, #4]
        leave_o0
        ret
endfunc keep_thread_slot_partial

// Case 1 reads the frame at an offset that depends on the argument.
func keep_thread_slot_index
        enter_o0
        dispatch_o0
7:      add     x9, sp, w0, uxtw #2
        ldr     w0, [x9]
        leave_o0
        ret
endfunc keep_thread_slot_index

// Case 1 stores the address of [sp, #4] through an argument: another
// thread may read the slot through it, before the function returns.
func keep_thread_slot_escaped
        enter_o0
        dispatch_o0
7:      add     x8, sp, #4
        str     x8, [x1]
        leave_o0
        ret
endfunc keep_thread_slot_escaped

// Case 1 frees the bottom of the frame: the slot at [sp] that holds the
// address of [sp, #36], which the dispatcher stores, is dropped below the
// stack pointer, which lets the address out. The frame is not freed (the
// stack pointer is 48 bytes below its start), and case 1 reads [sp, #36]
// through the same address kept in [sp, #24], above the stack pointer.
func keep_thread_slot_dropped
        sub     sp, sp, #64
        stp     x29, x30, [sp, #48]
        add     x29, sp, #48
        add     x10, sp, #36
        str     x10, [sp]
        str     x10, [sp, #24]
        cbz     w2, 2f
        mov     w9, #1
        stur    w9, [x29, #-4]
        b       1f
2:      mov     w9, #2
        stur    w9, [x29, #-4]
1:      ldur    w9, [x29, #-4]
        str     w9, [sp, #36]
        cmp     w9, #1
        b.eq    7f
        str     w0, [x1]
        ldp     x29, x30, [sp, #48]
        add     sp, sp, #64
        ret
7:      add     sp, sp, #16
        ldr     x10, [sp, #8]
        ldr     w0, [x10]
        ldp     x29, x30, [sp, #32]
        add     sp, sp, #48
        ret
endfunc keep_thread_slot_dropped

// Case 1 calls a function that may take arguments on the stack, where
// the slots are.
func keep_thread_slot_call
        enter_o0
        dispatch_o0
7:      bl      ext_call
        leave_o0
        ret
endfunc keep_thread_slot_call

// Case 1 calls sprintf: it may read as many arguments as the format
// says, past the eight of the registers.
func keep_thread_slot_variadic
        enter_o0
        dispatch_o0
7:      bl      sprintf
        leave_o0
        ret
endfunc keep_thread_slot_variadic

// Case 1 jumps to a function with the frame still in place: the
// function takes it for its caller's, where its stack arguments are.
func keep_thread_slot_tail
        enter_o0
        dispatch_o0
7:      b       ext_call
endfunc keep_thread_slot_tail

// Case 1 passes the address of [sp, #4] to a system call (write), which
// reads the slot. (Liveness takes a system call to read every register:
// w9 and the flags are written first.)
func keep_thread_slot_syscall
        enter_o0
        dispatch_o0
7:      adds    w9, wzr, wzr
        add     x1, sp, #4
        mov     x0, #1
        mov     x2, #4
        mov     x8, #64
        svc     #0
        leave_o0
        ret
endfunc keep_thread_slot_syscall

// Case 1 loads through a pointer that a slot holds: [sp] on one way in,
// [sp, #4] on the other, so it is a merged slot whose bound is [sp, #4]
// (stack.py, Frames.upper). Four bytes there read nothing at or above
// [sp, #8], where the dispatcher stores: the jump is threaded.
func opaque_thread_slot_bound
        sub     sp, sp, #48
        stp     x29, x30, [sp, #32]
        add     x29, sp, #32
        cbz     w2, 2f
        mov     x10, sp
        str     x10, [sp, #16]
        mov     w9, #1
        stur    w9, [x29, #-4]
        b       1f                  // threaded to 7f
2:      add     x10, sp, #4
        str     x10, [sp, #16]
        mov     w9, #2
        stur    w9, [x29, #-4]
1:      ldur    w9, [x29, #-4]
        str     w9, [sp, #12]
        subs    w9, w9, #1
        str     w9, [sp, #8]
        b.eq    7f
        str     w0, [x1]
        ldp     x29, x30, [sp, #32]
        add     sp, sp, #48
        ret
7:      ldr     x10, [sp, #16]
        ldr     w0, [x10]
        ldp     x29, x30, [sp, #32]
        add     sp, sp, #48
        ret
endfunc opaque_thread_slot_bound

// The same, but the way of the jump points at [sp, #8] (the other at
// [sp, #4]): the bound is [sp, #8], and the load reads the 0 that the
// dispatcher stores there.
func keep_thread_slot_bound
        sub     sp, sp, #48
        stp     x29, x30, [sp, #32]
        add     x29, sp, #32
        cbz     w2, 2f
        add     x10, sp, #8
        str     x10, [sp, #16]
        mov     w9, #1
        stur    w9, [x29, #-4]
        b       1f
2:      add     x10, sp, #4
        str     x10, [sp, #16]
        mov     w9, #2
        stur    w9, [x29, #-4]
1:      ldur    w9, [x29, #-4]
        str     w9, [sp, #12]
        subs    w9, w9, #1
        str     w9, [sp, #8]
        b.eq    7f
        str     w0, [x1]
        ldp     x29, x30, [sp, #32]
        add     sp, sp, #48
        ret
7:      ldr     x10, [sp, #16]
        ldr     w0, [x10]
        ldp     x29, x30, [sp, #32]
        add     sp, sp, #48
        ret
endfunc keep_thread_slot_bound

// The dispatcher stores into its caller's frame ([sp, #32] is the stack
// pointer at the function's start), which outlives the function.
func keep_thread_store_above
        enter_o0
1:      ldur    w9, [x29, #-4]
        str     w9, [sp, #32]
        cmp     w9, #1
        b.eq    7f
        str     w0, [x1]
        leave_o0
        ret
7:      leave_o0
        ret
endfunc keep_thread_store_above

// The dispatcher stores below the stack pointer: nothing need be mapped
// there (AAPCS64 has no red zone).
func keep_thread_store_below_sp
        enter_o0
1:      ldur    w9, [x29, #-4]
        stur    w9, [sp, #-16]
        cmp     w9, #1
        b.eq    7f
        str     w0, [x1]
        leave_o0
        ret
7:      leave_o0
        ret
endfunc keep_thread_store_below_sp

// Forks: the walk from a jump meets a branch that the values do not
// decide, and goes on along each side, to a place each reaches past a
// branch the values decide there (Threader.rewrite_fork). The jump, and
// the instructions before it that are dead at both places, become a
// branch to one of them and a jump to the other. The branch is the
// dispatcher's (the flattening of an if), or another that holds
// exactly when it is taken: on the flags or a register as they are, or
// on the flags of a compare of the function, copied.

// The dispatcher tests the argument, past a test of the state it
// decides. Both ways into it fork (with two states, its tests stay), so
// nothing else is threaded in the function and the forks do not wait
// for another pass (defer_forks).
func opaque_fork
        mov     w9, #1
        b       9f                  // tbnz w0, #0, 7f and b 8f
7:      str     w0, [x1]
        mov     w9, #2
        b       9f                  // tbnz w0, #1, 8f and b 2f
8:      str     w0, [x1, #4]
        ret
9:      cmp     w9, #1
        b.ne    3f
        tbnz    w0, #0, 7b
        b       8b
3:      tbnz    w0, #1, 8b
2:      ret
endfunc opaque_fork

// The same, where the block before the dispatcher falls into it (as code
// built at -O2 lays it out): its last two instructions, dead at both
// cases, become the branch and the jump.
func opaque_fork_fall
        mov     w10, #5
        mov     w9, #1              // with mov w10: tbnz w0, #0, 7f and b 8f
9:      cmp     w9, #1
        b.ne    3f
        tbnz    w0, #0, 7f
        b       8f
3:      tbnz    w0, #1, 8f
2:      ret
7:      str     w0, [x1]
        mov     w9, #2
        b       9b                  // tbnz w0, #1, 8f and b 2b
8:      str     w0, [x1, #4]
        ret
endfunc opaque_fork_fall

// Flattened at -O2: the next state is made in a block of its own before
// the dispatcher (w10 = (w0 & 1) + 1: 1 if w0 is even, 2 if odd), and
// case 3 copies it into the state. The propagation merges rounds of the
// loop at the dispatcher, where w10 and w0 become phis; the relation w10
// = (w0 & 1) + 1 holds on every way into it (relations.py), so the walk
// from case 3 forks on the parity of w0. Block 1, which the entry and
// case 1 enter with state 3, falls into the dispatcher and forks the
// same way. The second pass does not take the dispatcher, which those
// patches cut off, for a root (bcf.py, Graph.roots_before): only case 1,
// with w0 odd, enters case 3, whose branch is then proven, and case 1's
// jump goes on to case 2.
func opaque_flat_relation
        mov     w9, #3
1:      and     w10, w0, #1
        add     w10, w10, #1        // with the and: tbz w0, #0, 7f and b 8f
9:      cmp     w9, #1
        b.eq    7f
        cmp     w9, #2
        b.eq    8f
        cmp     w9, #3
        b.eq    6f
        ret
6:      mov     w9, w10
        b       9b                  // with mov w9: tbz w0, #0, 7f and b 8f
7:      str     w0, [x1]
        add     w0, w0, #1
        mov     w9, #3
        b       1b                  // threaded to 6b, past the writes of w10 (6 no longer reads it)
8:      str     w0, [x1, #4]
        ret
endfunc opaque_flat_relation

// As opaque_flat_relation, but case 4 changes w0 after the select and
// goes back to the dispatcher, which then has no relation for w10 (its
// ways in disagree): the jump of case 3 stays. (Case 4's jump goes to
// case 3, past the dispatcher, which it decides.)
func keep_flat_relation_merge
        mov     w9, #3
1:      and     w10, w0, #1
        add     w10, w10, #1
9:      cmp     w9, #1
        b.eq    7f
        cmp     w9, #2
        b.eq    8f
        cmp     w9, #3
        b.eq    6f
        cmp     w9, #4
        b.eq    5f
        ret
5:      add     w0, w0, #1
        mov     w9, #3
        b       9b                  // threaded to 6f
6:      mov     w9, w10
        b       9b
7:      str     w0, [x1]
        mov     w9, #4
        b       1b
8:      str     w0, [x1, #4]
        ret
endfunc keep_flat_relation_merge

// As keep_flat_relation_merge, but case 4 calls a function, which may
// change w0 and w10: no relation holds past a call.
func keep_flat_relation_call
        stp     x29, x30, [sp, #-16]!
        mov     w9, #3
1:      and     w10, w0, #1
        add     w10, w10, #1
9:      cmp     w9, #1
        b.eq    7f
        cmp     w9, #2
        b.eq    8f
        cmp     w9, #3
        b.eq    6f
        cmp     w9, #4
        b.eq    5f
        ldp     x29, x30, [sp], #16
        ret
5:      bl      ext_call
        mov     w9, #3
        b       9b                  // threaded to 6f
6:      mov     w9, w10
        b       9b
7:      str     w0, [x1]
        mov     w9, #4
        b       1b
8:      str     w0, [x1, #4]
        ldp     x29, x30, [sp], #16
        ret
endfunc keep_flat_relation_call

// The dispatcher's branch on w0 * w1 (the second side of the fork, at
// 3f, decides the state): no compare of the function, nor a register,
// tests what it does.
func keep_fork_compare
        cbz     w2, 1f
        mov     w9, w3              // a state from an argument: 9f stays
        b       9f
1:      mov     w10, #7
        mov     w11, #8
        mov     w9, #1
        b       9f
7:      str     w0, [x1]
        ret
8:      str     w0, [x1, #4]
        ret
9:      mul     w12, w0, w1
        cbz     w12, 3f
        cmp     w9, #1
        b.eq    8b
        ret
3:      cmp     w9, #1
        b.eq    7b
        ret
endfunc keep_fork_compare

// Two forks in one pass (forks wait only for the other threads of their
// function). The first way's jump forks on bit 0 of w4, past the mul
// that writes w12, to case 1's two blocks (5f, 4f), where w12 is dead.
// The jump of case 1 (10f), which the same pass looks at, forks on
// w0 * w1 == 0: w12 is w0 * w1 where 10f starts, on every way in before
// the first fork, but not after it, so that fork may not branch on w12
// (cbz w12).
func keep_fork_dead
        cbz     w2, 1f
        mov     w9, w3              // a state from an argument: 9f stays
        b       9f
1:      mov     w9, #1
        b       9f                  // tbz w4, #0, 5f; b 4f
5:      str     w0, [x1, #8]
        b       10f
4:      str     w0, [x1, #12]
10:     mov     w9, #2
        b       6f
6:      mul     w13, w0, w1
        cbz     w13, 3f
        cmp     w9, #2
        b.eq    8f
        ret
3:      cmp     w9, #2
        b.eq    7f
        ret
7:      str     w0, [x1]
        ret
8:      str     w0, [x1, #4]
        ret
9:      mul     w12, w0, w1
        cmp     w9, #1
        b.ne    6b
        tbz     w4, #0, 5b
        b       4b
endfunc keep_fork_dead

// x18 is the platform register: a platform may reserve it (AAPCS64), and
// a caller then reads it after a return. Code built for a platform where
// it is a scratch register (as flattened code at -O2 uses it) does not
// read the x18 it was entered with, and does not keep it: a write to x18
// that a jump skips is then dead at a return. Here the dispatcher writes
// x18 on the way to the return.
func opaque_flat_x18
        mov     w9, #1
        b       9f                  // threaded to 7f
7:      str     w0, [x1]
        mov     w9, #2
        b       9f                  // threaded to the ret
9:      mov     x18, #7
        cmp     w9, #1
        b.eq    7b
        ret
endfunc opaque_flat_x18

// A function that reads the x18 it was entered with may keep it: here the
// dispatcher puts it back, after case 1 used x18. The jump of case 1 may
// not skip that (the first jump skips it to case 1, which writes x18
// again before any read or return).
func keep_flat_x18
        mov     x10, x18
        cbz     w2, 1f
        mov     w9, w3              // a state from an argument: 9f stays
        b       9f
1:      mov     w9, #1
        b       9f                  // threaded to 7f
7:      str     w0, [x1]
        mov     x18, #5
        mov     w9, #2
        b       9f
9:      mov     x18, x10
        cmp     w9, #1
        b.eq    7b
        ret
endfunc keep_flat_x18

// Each case starts with a test of w10, the copy of the state the
// dispatcher makes, whose branch the propagation proves never taken (w10
// is 1 in 7f, 2 in 8f): the branch becomes a nop in the pass that
// threads the jumps, and VEX runs on past it into the case's store. The
// walk still stops where the branch's block ended (Threader._block): w10
// is read at the test, and dead after it.
func opaque_flat_merged
        mov     w9, #1
        b       9f                  // threaded to 7f's store
7:      cmp     w10, #2
        b.eq    6f                  // never taken: a nop
        str     w0, [x1]
        mov     w9, #2
        b       9f                  // threaded to 8f's store
8:      cmp     w10, #1
        b.eq    6f                  // never taken: a nop
        str     w0, [x1, #4]
        mov     w9, #3
        b       9f                  // threaded to the ret
6:      mov     w0, #9
        ret
9:      mov     w10, w9
        cmp     w9, #1
        b.eq    7b
        cmp     w9, #2
        b.eq    8b
        ret
endfunc opaque_flat_merged

// No edge goes to 1f, after the return: code outside the file may enter
// it, as it does an exception's landing pad, with any w8 (Graph's roots).
// A later pass keeps the roots of the pass before (bcf.deobfuscate_so's
// passes, Graph.roots_before): the first pass threads the jumps of the
// other cases, and without that rule the second would see only the cbz's
// way into 2f, where w8 is 1, and prove its branch.
func keep_root_later
        mov     w8, #1
        cbz     w2, 2f              // the first way: w8 is 1
        mov     w0, wzr
        ret
1:      mov     w8, w0              // no edge goes here: a root
2:      cmp     w8, #1
        b.ne    3f
        str     w0, [x1]
3:      ret
endfunc keep_root_later

// The dispatcher loads through the argument, which nothing read before:
// the load may fault, so the walk may not skip it. Each jump becomes a
// copy of the load, from the same address, then a jump past the
// dispatcher (rewrite_fork, _copies).
func opaque_thread_copy
        mov     w9, #1
        b       1f                  // ldr w11, [x0]; b 3f
2:      mov     w9, #2
        b       1f                  // ldr w11, [x0]; b to the ret
1:      ldr     w11, [x0]
        cmp     w9, #1
        b.eq    3f
        ret
3:      str     w0, [x1]
        b       2b
endfunc opaque_thread_copy

// The same through a slot of the GOT, which each way loads before its
// jump: the instructions kept and the copy read the slot's one value
// (jumps.StaticMemory.fixed), the same as the dispatcher.
func opaque_thread_copy_rom
        mov     w9, #1
        adrp    x10, :got:ext_data
        ldr     x10, [x10, :got_lo12:ext_data]
        b       1f                  // threaded to 3f, after a copy
2:      mov     w9, #2
        adrp    x10, :got:ext_data
        ldr     x10, [x10, :got_lo12:ext_data]
        b       1f                  // threaded to the ret, after a copy
1:      ldr     w11, [x10]
        cmp     w9, #1
        b.eq    3f
        ret
3:      str     w0, [x1]
        b       2b
endfunc opaque_thread_copy_rom

// The dispatcher loads 4 bytes past the argument, through a register it
// sets: a copy of the load at a jump would load through that register as
// it is there, from elsewhere (_indirect_same compares the addresses).
// The case's jump moves the argument, so nothing read those bytes.
func keep_thread_copy_address
        mov     w9, #1
        b       1f
2:      add     x0, x0, #8
        mov     w9, #2
        b       1f
1:      add     x10, x0, #4
        ldr     w11, [x10]
        cmp     w9, #1
        b.eq    3f
        ret
3:      str     w0, [x1]
        b       2b
endfunc keep_thread_copy_address

// The load is on one side of the branch on the third argument only: a
// copy before the branch would load on both ways (a fork's copies are
// those of the loads before it).
func keep_thread_copy_side
        mov     w12, #7
        mov     w9, #1
        b       1f
2:      mov     w12, #7
        mov     w9, #2
        b       1f
1:      cbz     w2, 4f
        ldr     w11, [x0]
        cmp     w9, #1
        b.eq    3f
4:      ret
3:      str     w0, [x1]
        b       2b
endfunc keep_thread_copy_side
