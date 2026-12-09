// Stack slots (src/deopt/native/stack.py): values a function stores in
// its own frame and loads again. Each opaque_* function has one branch,
// constant only because of what a slot holds: it must be patched (never
// taken). Each keep_* function has a branch that the slot does not
// decide, because something else may write the slot: it must be kept
// (tests/test_native.py). Each keep_* case fails when the rule it is about
// is removed (experiments/native_bcf/mutate.py). Written in assembly so
// that the compiler cannot move the loads and stores.
//
// Built into cases/libstack.so; stack_x86_64.S has the same cases for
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

// A function of this library, called directly (not through the PLT).
        .macro hfunc name
        .globl \name
        .hidden \name
        .type \name, %function
        .p2align 2
\name:
        .endm

// Every case has a 64-byte frame, with x29 and x30 at its top.
        .macro enter
        sub     sp, sp, #64
        stp     x29, x30, [sp, #48]
        .endm

// And ends the same way: return 1 if the 4 bytes at [base, #off] hold 3,
// else 2.
        .macro check base, off
        ldr     w9, [\base, #\off]
        cmp     w9, #3
        b.ne    9f
        mov     w0, #1
        ldp     x29, x30, [sp, #48]
        add     sp, sp, #64
        ret
9:      mov     w0, #2
        ldp     x29, x30, [sp, #48]
        add     sp, sp, #64
        ret
        .endm

// The slot is loaded in another block.
func opaque_stack_spill
        enter
        mov     w8, #3
        str     w8, [sp, #8]
        b       1f
1:      check   sp, 8
endfunc opaque_stack_spill

// Stores through pointers that cannot point into the new frame: an
// argument, the library's data, and a pointer loaded from memory (no
// address in the frame was stored anywhere).
func opaque_stack_other_memory
        enter
        mov     w8, #3
        str     w8, [sp, #8]
        mov     w9, #5
        str     w9, [x0]
        adrp    x10, hvar
        mov     w9, #6
        str     w9, [x10, :lo12:hvar]
        adrp    x10, hptr
        ldr     x11, [x10, :lo12:hptr]
        mov     w9, #7
        str     w9, [x11]
        check   sp, 8
endfunc opaque_stack_other_memory

// Stored through sp, loaded through x29: the same slot.
func opaque_stack_frame_pointer
        enter
        add     x29, sp, #48
        mov     w8, #3
        str     w8, [sp, #8]
        check   x29, -40
endfunc opaque_stack_frame_pointer

// The low half of an 8-byte slot (little-endian).
func opaque_stack_slot_part
        enter
        lsl     x8, x0, #32
        orr     x8, x8, #3
        str     x8, [sp, #8]
        check   sp, 8
endfunc opaque_stack_slot_part

// The high half of the same slot holds the argument.
func keep_stack_slot_part
        enter
        lsl     x8, x0, #32
        orr     x8, x8, #3
        str     x8, [sp, #8]
        check   sp, 12
endfunc keep_stack_slot_part

// The slot compared is not the one that holds 3: [x29, #-40] is [sp, #8].
func keep_stack_other_slot
        enter
        add     x29, sp, #48
        stur    w0, [x29, #-40]
        mov     w8, #3
        str     w8, [sp, #4]
        check   sp, 8
endfunc keep_stack_other_slot

// The callee writes its first stack argument, which is in the caller's
// frame.
func keep_stack_call
        enter
        mov     w8, #3
        str     w8, [sp]
        bl      helper_writes_stack_arg
        check   sp, 0
endfunc keep_stack_call

hfunc helper_writes_stack_arg
        str     w0, [sp]
        ret
endfunc helper_writes_stack_arg

// A signal handler may write below the stack pointer.
func keep_stack_below_sp
        enter
        mov     w8, #3
        stur    w8, [sp, #-256]
        check   sp, -256
endfunc keep_stack_below_sp

// The store goes to [sp, #8] if x0 is 2.
func keep_stack_unknown_offset
        enter
        mov     w8, #3
        str     w8, [sp, #8]
        mov     w9, #5
        str     w9, [sp, x0, lsl #2]
        check   sp, 8
endfunc keep_stack_unknown_offset

// The slot's address is stored to a global, then the store goes through
// it unless w0 is 0.
func keep_stack_escaped
        enter
        mov     w8, #3
        str     w8, [sp, #8]
        add     x8, sp, #8
        adrp    x9, hptr
        add     x9, x9, :lo12:hptr
        str     x8, [x9]
        ldr     x10, [x9]
        cmp     w0, #0
        csel    x10, x1, x10, eq
        mov     w11, #5
        str     w11, [x10]
        check   sp, 8
endfunc keep_stack_escaped

// The slot's address is passed to a call, which may store it where the
// later load of hptr finds it.
func keep_stack_escaped_by_call
        enter
        add     x0, sp, #8
        bl      ext_call
        mov     w8, #3
        str     w8, [sp, #8]
        adrp    x9, hptr
        ldr     x10, [x9, :lo12:hptr]
        mov     w11, #5
        str     w11, [x10]
        check   sp, 8
endfunc keep_stack_escaped_by_call

// The same with the address in a slot at the call (a stack argument),
// and in no register.
func keep_stack_escaped_in_slot
        enter
        add     x8, sp, #16
        str     x8, [sp]
        mov     x8, xzr
        bl      ext_call
        mov     w8, #3
        str     w8, [sp, #16]
        adrp    x9, hptr
        ldr     x10, [x9, :lo12:hptr]
        mov     w11, #5
        str     w11, [x10]
        check   sp, 16
endfunc keep_stack_escaped_in_slot

// A slot holds the frame's address when a store at an unknown offset
// drops every slot; the address is loaded again afterwards (unless the
// store overwrote it).
func keep_stack_killed_address
        enter
        add     x8, sp, #8
        str     x8, [sp, #16]
        add     x9, sp, #32
        str     w1, [x9, x0, lsl #2]
        mov     w8, #3
        str     w8, [sp, #8]
        ldr     x10, [sp, #16]
        mov     w11, #5
        str     w11, [x10]
        check   sp, 8
endfunc keep_stack_killed_address

// x8 is one of two addresses in the frame after the join; it is stored
// to a global and the store goes through it.
func keep_stack_merged_address
        enter
        mov     w8, #3
        str     w8, [sp, #8]
        add     x8, sp, #8
        cbz     w0, 1f
        add     x8, sp, #12
1:      adrp    x9, hptr
        add     x9, x9, :lo12:hptr
        str     x8, [x9]
        ldr     x10, [x9]
        mov     w11, #5
        str     w11, [x10]
        check   sp, 8
endfunc keep_stack_merged_address

// The load at an unknown offset reads the slot that holds the frame's
// address if x0 is 0.
func keep_stack_loaded_address
        enter
        mov     w8, #3
        str     w8, [sp, #8]
        add     x8, sp, #8
        str     x8, [sp, #16]
        add     x9, sp, #16
        ldr     x10, [x9, x0, lsl #3]
        mov     w11, #5
        str     w11, [x10]
        check   sp, 8
endfunc keep_stack_loaded_address

// The slot at [sp, #16] holds the frame's address on one way into the
// join; on the other, it is not known after the call.
func keep_stack_one_way_address
        enter
        cbz     w0, 1f
        add     x8, sp, #8
        str     x8, [sp, #16]
        b       2f
1:      str     x1, [sp, #16]
        bl      ext_call
2:      mov     w8, #3
        str     w8, [sp, #8]
        ldr     x10, [sp, #16]
        mov     w11, #5
        str     w11, [x10]
        check   sp, 8
endfunc keep_stack_one_way_address

// The frame's address is stored above the frame (in this function's
// first stack argument) and loaded again.
func keep_stack_above_frame
        enter
        mov     w8, #3
        str     w8, [sp, #8]
        add     x8, sp, #8
        str     x8, [sp, #64]
        ldr     x10, [sp, #64]
        cmp     w0, #0
        csel    x10, x1, x10, eq
        mov     w11, #5
        str     w11, [x10]
        check   sp, 8
endfunc keep_stack_above_frame

// The low half of a slot that holds the frame's address is overwritten;
// the result is the address again if w1 is its low half.
func keep_stack_partial_address
        enter
        mov     w8, #3
        str     w8, [sp, #8]
        add     x8, sp, #8
        str     x8, [sp, #16]
        str     w1, [sp, #16]
        ldr     x10, [sp, #16]
        mov     w11, #5
        str     w11, [x10]
        check   sp, 8
endfunc keep_stack_partial_address

// The two halves of the frame's address are stored in two slots and
// loaded back as one value; the store goes through it unless w0 is 0.
func keep_stack_split_address
        enter
        add     x8, sp, #8
        str     w8, [sp, #16]
        lsr     x9, x8, #32
        str     w9, [sp, #20]
        mov     w10, #3
        str     w10, [sp, #8]
        ldr     x10, [sp, #16]
        cmp     w0, #0
        csel    x10, x1, x10, eq
        mov     w11, #5
        str     w11, [x10]
        check   sp, 8
endfunc keep_stack_split_address

// The slot holds 3 on one way into the join and 4 on the other.
func keep_stack_two_ways
        enter
        cbz     w0, 1f
        mov     w8, #3
        str     w8, [sp, #8]
        b       2f
1:      mov     w8, #4
        str     w8, [sp, #8]
2:      check   sp, 8
endfunc keep_stack_two_ways

// The slot at [sp, #16] holds the frame's address on one way into the
// join and the argument on the other; the store goes through it.
func keep_stack_merged_slot
        enter
        mov     w8, #3
        str     w8, [sp, #8]
        str     x1, [sp, #16]
        cbz     w0, 1f
        add     x8, sp, #8
        str     x8, [sp, #16]
1:      ldr     x10, [sp, #16]
        mov     w11, #5
        str     w11, [x10]
        check   sp, 8
endfunc keep_stack_merged_slot

// Above the stack arguments is the caller's frame, which an argument may
// point to.
func keep_stack_caller_frame
        enter
        mov     w8, #3
        str     w8, [sp, #72]
        mov     w9, #5
        str     w9, [x1]
        check   sp, 72
endfunc keep_stack_caller_frame

// The cases below move the stack pointer. They keep x29 at the saved
// pair, 16 bytes below the frame's top, and end like `check`, on the
// slot at [x29, #off].
        .macro checkfp off
        ldur    w9, [x29, #\off]
        cmp     w9, #3
        b.ne    9f
        mov     w0, #1
        sub     sp, x29, #48
        ldp     x29, x30, [sp, #48]
        add     sp, sp, #64
        ret
9:      mov     w0, #2
        sub     sp, x29, #48
        ldp     x29, x30, [sp, #48]
        add     sp, sp, #64
        ret
        .endm

// The stack pointer goes down in a loop (alloca), so at the loop's start
// it is one of several values. The slot is above all of them, and above
// what the store through the new stack pointer writes.
func opaque_stack_alloca_loop
        enter
        add     x29, sp, #48
        mov     w8, #3
        stur    w8, [x29, #-40]
1:      sub     sp, sp, #16
        str     x1, [sp]
        subs    w0, w0, #1
        b.ne    1b
        checkfp -40
endfunc opaque_stack_alloca_loop

// On one of the two ways into the join the stack pointer is above the
// slot, where a signal handler may write. (The other way falls into the
// join, and becomes a jump to the return of 1: checked by hand in
// tests/test_native.py, THREADS.)
func keep_stack_sp_two_ways
        enter
        add     x29, sp, #48
        cbz     w0, 1f
        add     sp, sp, #32
        b       2f
1:      sub     sp, sp, #16
2:      mov     w8, #3
        stur    w8, [x29, #-40]
        checkfp -40
endfunc keep_stack_sp_two_ways

// After the join the stack pointer goes up by 32, above the slot.
func keep_stack_sp_offset
        enter
        add     x29, sp, #48
        cbz     w0, 1f
        sub     sp, sp, #16
1:      mov     w8, #3
        stur    w8, [x29, #-40]
        add     sp, sp, #32
        checkfp -40
endfunc keep_stack_sp_offset

// The store through the stack pointer writes the slot on one of the two
// ways into the join ([sp, #8] is [x29, #-40] if w0 is 0). (The way that
// moves the stack pointer falls into the join, and becomes a jump to the
// return of 1; the second pass then proves the compare, which only the
// other way reaches: checked by hand in tests/test_native.py, THREADS and
// LATER_BRANCHES.)
func keep_stack_sp_store
        enter
        add     x29, sp, #48
        mov     w8, #3
        stur    w8, [x29, #-40]
        cbz     w0, 1f
        sub     sp, sp, #16
1:      mov     w9, #5
        str     w9, [sp, #8]
        checkfp -40
endfunc keep_stack_sp_store

// The third way into the join goes through more blocks, so it is seen
// after the block of the join has run; on it the stack pointer is above
// the slot.
func keep_stack_sp_late_way
        enter
        add     x29, sp, #48
        cmp     w0, #1
        b.eq    1f
        b.hi    2f
        sub     sp, sp, #16
        b       6f
1:      sub     sp, sp, #32
        b       6f
2:      add     sp, sp, #16
        b       3f
3:      nop
        b       4f
4:      nop
        b       5f
5:      nop
6:      mov     w8, #3
        stur    w8, [x29, #-40]
        b       7f
7:      checkfp -40
endfunc keep_stack_sp_late_way

// Each trip of the loop frees 16 bytes: from the second on, the stack
// pointer is above the slot.
func keep_stack_sp_rises
        enter
        add     x29, sp, #48
        sub     sp, sp, #32
        mov     w8, #3
        stur    w8, [x29, #-64]
1:      add     sp, sp, #16
        subs    w0, w0, #1
        b.ne    1b
        checkfp -64
endfunc keep_stack_sp_rises

// A pointer to the new stack pointer is kept in a slot, and the slot is
// loaded where the loop starts, where the pointer is one of several
// values. All of them are at or below the first, which is below the slot
// that is checked.
func opaque_stack_ptr_slot_loop
        enter
        add     x29, sp, #48
        mov     w8, #3
        stur    w8, [x29, #-40]
        mov     x9, sp
        stur    x9, [x29, #-24]
1:      ldur    x10, [x29, #-24]
        mov     w11, #5
        str     w11, [x10]
        sub     sp, sp, #16
        mov     x9, sp
        stur    x9, [x29, #-24]
        subs    w0, w0, #1
        b.ne    1b
        checkfp -40
endfunc opaque_stack_ptr_slot_loop

// The slot holds an argument (no address in the frame) on the way into the
// loop and the new stack pointer on the others: only the latter count for
// how high the store through the slot's value may write.
func opaque_stack_ptr_slot_plain_way
        enter
        add     x29, sp, #48
        mov     w8, #3
        stur    w8, [x29, #-40]
        stur    x1, [x29, #-24]
1:      ldur    x10, [x29, #-24]
        mov     w11, #5
        str     w11, [x10]
        sub     sp, sp, #16
        mov     x9, sp
        stur    x9, [x29, #-24]
        subs    w0, w0, #1
        b.ne    1b
        checkfp -40
endfunc opaque_stack_ptr_slot_plain_way

// The pointer in the slot rises with each trip of the loop, up to the
// checked slot (the bound of the merged slot cannot be the first value).
func keep_stack_ptr_slot_rises
        enter
        add     x29, sp, #48
        mov     w8, #3
        stur    w8, [x29, #-40]
        mov     x9, sp
        stur    x9, [x29, #-24]
1:      ldur    x10, [x29, #-24]
        mov     w11, #5
        str     w11, [x10]
        add     x10, x10, #4
        stur    x10, [x29, #-24]
        subs    w0, w0, #1
        b.ne    1b
        checkfp -40
endfunc keep_stack_ptr_slot_rises

// The load through the stack pointer, one of several values at the loop's
// start, reads memory below the slots that hold a frame's address (here
// [x29, #-24]), so what it loads is no address in the frame.
func opaque_stack_ptr_slot_load
        enter
        add     x29, sp, #48
        mov     w8, #3
        stur    w8, [x29, #-40]
        stur    x29, [x29, #-24]
        str     x1, [sp]
1:      ldr     x10, [sp]
        mov     w11, #5
        str     w11, [x10]
        sub     sp, sp, #16
        str     x1, [sp]
        subs    w0, w0, #1
        b.ne    1b
        checkfp -40
endfunc opaque_stack_ptr_slot_load

// The pointer in the slot is the stack pointer on one way into the join
// and the checked slot's address on the other, which is the higher: the
// store through it may write the slot.
func keep_stack_ptr_slot_high
        enter
        add     x29, sp, #48
        mov     w8, #3
        stur    w8, [x29, #-40]
        mov     x9, sp
        stur    x9, [x29, #-24]
        cbz     w0, 1f
        sub     x9, x29, #40
        stur    x9, [x29, #-24]
1:      ldur    x10, [x29, #-24]
        mov     w11, #5
        str     w11, [x10]
        checkfp -40
endfunc keep_stack_ptr_slot_high

// [sp] holds the checked slot's address. The stack pointer is there on
// one way into the join and 16 bytes lower on the other, so the load
// through it may read that address, which is at the stack pointer's
// bound, and the store through the address may write the slot.
func keep_stack_ptr_slot_load
        enter
        add     x29, sp, #48
        mov     w8, #3
        stur    w8, [x29, #-40]
        sub     x9, x29, #40
        str     x9, [sp]
        cbz     w0, 1f
        sub     sp, sp, #16
        str     x1, [sp]
1:      ldr     x10, [sp]
        mov     w11, #5
        str     w11, [x10]
        checkfp -40
endfunc keep_stack_ptr_slot_load

        .bss
// Not exported, so their addresses are constant offsets from the code.
        .hidden hvar
        .type   hvar, %object
        .size   hvar, 4
        .p2align 2
hvar:   .zero   4

        .hidden hptr
        .type   hptr, %object
        .size   hptr, 8
        .p2align 3
hptr:   .zero   8

        .section .note.GNU-stack, "", %progbits
