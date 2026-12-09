// The cases of stack.S for x86-64 (same names, same rules). Built into
// cases/x86_64/libstack.so.
//
// Stack slots (src/deopt/native/stack.py): values a function stores in
// its own frame and loads again. Each opaque_* function has one branch,
// constant only because of what a slot holds: it must be patched (never
// taken). Each keep_* function has a branch that the slot does not
// decide, because something else may write the slot: it must be kept
// (tests/test_native.py). Each keep_* case fails when the rule it is about
// is removed (experiments/native_bcf/mutate.py).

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

// Every case has a 40-byte frame and ends the same way: return 1 if the
// 4 bytes at slot hold 3, else 2.
        .macro check slot
        cmp     dword ptr \slot, 3
        jne     9f
        mov     eax, 1
        add     rsp, 40
        ret
9:      mov     eax, 2
        add     rsp, 40
        ret
        .endm

// The slot is loaded in another block.
func opaque_stack_spill
        sub     rsp, 40
        mov     dword ptr [rsp+8], 3
        jmp     1f
1:      check   [rsp+8]
endfunc opaque_stack_spill

// Stores through pointers that cannot point into the new frame: an
// argument, the library's data, and a pointer loaded from memory (no
// address in the frame was stored anywhere).
func opaque_stack_other_memory
        sub     rsp, 40
        mov     dword ptr [rsp+8], 3
        mov     dword ptr [rdi], 5
        mov     dword ptr [rip + hvar], 6
        mov     rax, qword ptr [rip + hptr]
        mov     dword ptr [rax], 7
        check   [rsp+8]
endfunc opaque_stack_other_memory

// Stored through rsp, loaded through rbp: the same slot.
func opaque_stack_frame_pointer
        push    rbp
        mov     rbp, rsp
        sub     rsp, 40
        mov     dword ptr [rsp+8], 3
        cmp     dword ptr [rbp-32], 3
        jne     9f
        mov     eax, 1
        leave
        ret
9:      mov     eax, 2
        leave
        ret
endfunc opaque_stack_frame_pointer

// The low half of an 8-byte slot (x86-64 is little-endian).
func opaque_stack_slot_part
        sub     rsp, 40
        mov     rax, rdi
        shl     rax, 32
        or      rax, 3
        mov     qword ptr [rsp+8], rax
        check   [rsp+8]
endfunc opaque_stack_slot_part

// The high half of the same slot holds the argument.
func keep_stack_slot_part
        sub     rsp, 40
        mov     rax, rdi
        shl     rax, 32
        or      rax, 3
        mov     qword ptr [rsp+8], rax
        check   [rsp+12]
endfunc keep_stack_slot_part

// The slot compared is not the one that holds 3: [rbp-32] is [rsp+8].
func keep_stack_other_slot
        push    rbp
        mov     rbp, rsp
        sub     rsp, 40
        mov     dword ptr [rbp-32], edi
        mov     dword ptr [rsp+4], 3
        cmp     dword ptr [rsp+8], 3
        jne     9f
        mov     eax, 1
        leave
        ret
9:      mov     eax, 2
        leave
        ret
endfunc keep_stack_other_slot

// The callee writes its first stack argument, which is in the caller's
// frame.
func keep_stack_call
        sub     rsp, 40
        mov     dword ptr [rsp], 3
        call    helper_writes_stack_arg
        check   [rsp]
endfunc keep_stack_call

hfunc helper_writes_stack_arg
        mov     dword ptr [rsp+8], edi
        ret
endfunc helper_writes_stack_arg

// A signal handler may write below the stack pointer (here beyond the
// red zone of x86-64).
func keep_stack_below_sp
        sub     rsp, 40
        mov     dword ptr [rsp-0x100], 3
        check   [rsp-0x100]
endfunc keep_stack_below_sp

// A slot in the red zone, the 128 bytes below the stack pointer that the
// System V AMD64 ABI keeps from signal handlers (functions that call
// nothing keep their locals there).
func opaque_stack_red_zone
        sub     rsp, 40
        mov     dword ptr [rsp-0x80], 3
        check   [rsp-0x80]
endfunc opaque_stack_red_zone

// Its last byte is just past the red zone.
func keep_stack_red_zone_edge
        sub     rsp, 40
        mov     dword ptr [rsp-0x81], 3
        check   [rsp-0x81]
endfunc keep_stack_red_zone_edge

// The store goes to [rsp+8] if rdi is 2.
func keep_stack_unknown_offset
        sub     rsp, 40
        mov     dword ptr [rsp+8], 3
        mov     dword ptr [rsp+rdi*4], 5
        check   [rsp+8]
endfunc keep_stack_unknown_offset

// The slot's address is stored to a global, then the store goes through
// it unless edi is 0.
func keep_stack_escaped
        sub     rsp, 40
        mov     dword ptr [rsp+8], 3
        lea     rax, [rsp+8]
        mov     qword ptr [rip + hptr], rax
        mov     rcx, qword ptr [rip + hptr]
        test    edi, edi
        cmove   rcx, rsi
        mov     dword ptr [rcx], 5
        check   [rsp+8]
endfunc keep_stack_escaped

// The slot's address is passed to a call, which may store it where the
// later load of hptr finds it.
func keep_stack_escaped_by_call
        sub     rsp, 40
        lea     rdi, [rsp+8]
        call    ext_call
        mov     dword ptr [rsp+8], 3
        mov     rcx, qword ptr [rip + hptr]
        mov     dword ptr [rcx], 5
        check   [rsp+8]
endfunc keep_stack_escaped_by_call

// The same with the address in a slot at the call (a stack argument),
// and in no register.
func keep_stack_escaped_in_slot
        sub     rsp, 40
        lea     rax, [rsp+16]
        mov     qword ptr [rsp], rax
        xor     eax, eax
        call    ext_call
        mov     dword ptr [rsp+16], 3
        mov     rcx, qword ptr [rip + hptr]
        mov     dword ptr [rcx], 5
        check   [rsp+16]
endfunc keep_stack_escaped_in_slot

// A slot holds the frame's address when a store at an unknown offset
// drops every slot; the address is loaded again afterwards (unless the
// store overwrote it).
func keep_stack_killed_address
        sub     rsp, 40
        lea     rax, [rsp+8]
        mov     qword ptr [rsp+16], rax
        mov     dword ptr [rsp+rdi*4+32], esi
        mov     dword ptr [rsp+8], 3
        mov     rcx, qword ptr [rsp+16]
        mov     dword ptr [rcx], 5
        check   [rsp+8]
endfunc keep_stack_killed_address

// rax is one of two addresses in the frame after the join; it is stored
// to a global and the store goes through it.
func keep_stack_merged_address
        sub     rsp, 40
        mov     dword ptr [rsp+8], 3
        lea     rax, [rsp+8]
        test    edi, edi
        je      1f
        lea     rax, [rsp+12]
1:      mov     qword ptr [rip + hptr], rax
        mov     rcx, qword ptr [rip + hptr]
        mov     dword ptr [rcx], 5
        check   [rsp+8]
endfunc keep_stack_merged_address

// The load at an unknown offset reads the slot that holds the frame's
// address if rdi is 0.
func keep_stack_loaded_address
        sub     rsp, 40
        mov     dword ptr [rsp+8], 3
        lea     rax, [rsp+8]
        mov     qword ptr [rsp+16], rax
        mov     rcx, qword ptr [rsp+rdi*8+16]
        mov     dword ptr [rcx], 5
        check   [rsp+8]
endfunc keep_stack_loaded_address

// The slot at [rsp+16] holds the frame's address on one way into the
// join; on the other, it is not known after the call.
func keep_stack_one_way_address
        sub     rsp, 40
        test    edi, edi
        je      1f
        lea     rax, [rsp+8]
        mov     qword ptr [rsp+16], rax
        jmp     2f
1:      mov     qword ptr [rsp+16], rsi
        call    ext_call
2:      mov     dword ptr [rsp+8], 3
        mov     rcx, qword ptr [rsp+16]
        mov     dword ptr [rcx], 5
        check   [rsp+8]
endfunc keep_stack_one_way_address

// The frame's address is stored above the frame (in this function's
// first stack argument) and loaded again.
func keep_stack_above_frame
        sub     rsp, 40
        mov     dword ptr [rsp+8], 3
        lea     rax, [rsp+8]
        mov     qword ptr [rsp+48], rax
        mov     rcx, qword ptr [rsp+48]
        test    edi, edi
        cmove   rcx, rsi
        mov     dword ptr [rcx], 5
        check   [rsp+8]
endfunc keep_stack_above_frame

// The low half of a slot that holds the frame's address is overwritten;
// the result is the address again if esi is its low half.
func keep_stack_partial_address
        sub     rsp, 40
        mov     dword ptr [rsp+8], 3
        lea     rax, [rsp+8]
        mov     qword ptr [rsp+16], rax
        mov     dword ptr [rsp+16], esi
        mov     rcx, qword ptr [rsp+16]
        mov     dword ptr [rcx], 5
        check   [rsp+8]
endfunc keep_stack_partial_address

// The two halves of the frame's address are stored in two slots and
// loaded back as one value; the store goes through it unless edi is 0.
func keep_stack_split_address
        sub     rsp, 40
        lea     rax, [rsp+8]
        mov     dword ptr [rsp+16], eax
        shr     rax, 32
        mov     dword ptr [rsp+20], eax
        mov     dword ptr [rsp+8], 3
        mov     rcx, qword ptr [rsp+16]
        test    edi, edi
        cmove   rcx, rsi
        mov     dword ptr [rcx], 5
        check   [rsp+8]
endfunc keep_stack_split_address

// The slot holds 3 on one way into the join and 4 on the other.
func keep_stack_two_ways
        sub     rsp, 40
        test    edi, edi
        je      1f
        mov     dword ptr [rsp+8], 3
        jmp     2f
1:      mov     dword ptr [rsp+8], 4
2:      check   [rsp+8]
endfunc keep_stack_two_ways

// The slot at [rsp+16] holds the frame's address on one way into the
// join and the argument on the other; the store goes through it.
func keep_stack_merged_slot
        sub     rsp, 40
        mov     dword ptr [rsp+8], 3
        mov     qword ptr [rsp+16], rsi
        test    edi, edi
        je      1f
        lea     rax, [rsp+8]
        mov     qword ptr [rsp+16], rax
1:      mov     rcx, qword ptr [rsp+16]
        mov     dword ptr [rcx], 5
        check   [rsp+8]
endfunc keep_stack_merged_slot

// Above the return address is the caller's frame, which an argument may
// point to.
func keep_stack_caller_frame
        sub     rsp, 40
        mov     dword ptr [rsp+56], 3
        mov     dword ptr [rsi], 5
        check   [rsp+56]
endfunc keep_stack_caller_frame

// The cases below move the stack pointer. They keep rbp at the frame's
// top (rsp is rbp-40 after enterfp) and end like `check`.
        .macro enterfp
        push    rbp
        mov     rbp, rsp
        sub     rsp, 40
        .endm

// A deeper frame, for the cases whose slot must end up more than 128
// bytes below the stack pointer (past the red zone, where a signal
// handler may write).
        .macro enterdeep
        push    rbp
        mov     rbp, rsp
        sub     rsp, 0x100
        .endm

        .macro checkfp slot
        cmp     dword ptr \slot, 3
        jne     9f
        mov     eax, 1
        leave
        ret
9:      mov     eax, 2
        leave
        ret
        .endm

// The stack pointer goes down in a loop (alloca), so at the loop's start
// it is one of several values. The slot is above all of them, and above
// what the store through the new stack pointer writes.
func opaque_stack_alloca_loop
        enterfp
        mov     dword ptr [rbp-32], 3
1:      sub     rsp, 16
        mov     qword ptr [rsp], rsi
        dec     edi
        jnz     1b
        checkfp [rbp-32]
endfunc opaque_stack_alloca_loop

// On one of the two ways into the join the stack pointer is above the
// slot, by more than the red zone: a signal handler may write the slot.
// (The other way falls into the join, and becomes a jump to the return
// of 1: checked by hand in tests/test_native.py, THREADS.)
func keep_stack_sp_two_ways
        enterdeep
        test    edi, edi
        jz      1f
        add     rsp, 0xa0
        jmp     2f
1:      sub     rsp, 16
2:      mov     dword ptr [rbp-0xf0], 3
        checkfp [rbp-0xf0]
endfunc keep_stack_sp_two_ways

// After the join the stack pointer goes up by 0xa0, past the red zone
// above the slot on the way without the sub. (The way with the sub falls
// into the join, where the slot stays in the red zone, and becomes a
// jump to the return of 1: checked by hand in tests/test_native.py,
// THREADS.)
func keep_stack_sp_offset
        enterdeep
        test    edi, edi
        jz      1f
        sub     rsp, 16
1:      mov     dword ptr [rbp-0xf0], 3
        add     rsp, 0xa0
        checkfp [rbp-0xf0]
endfunc keep_stack_sp_offset

// The store through the stack pointer writes the slot on one of the two
// ways into the join ([rsp+8] is [rbp-32] if edi is 0). (The way that
// moves the stack pointer falls into the join, and becomes a jump to the
// return of 1; the second pass then proves the compare, which only the
// other way reaches: checked by hand in tests/test_native.py, THREADS and
// LATER_BRANCHES.)
func keep_stack_sp_store
        enterfp
        mov     dword ptr [rbp-32], 3
        test    edi, edi
        jz      1f
        sub     rsp, 16
1:      mov     dword ptr [rsp+8], 5
        checkfp [rbp-32]
endfunc keep_stack_sp_store

// The third way into the join goes through more blocks, so it is seen
// after the block of the join has run; on it the stack pointer is above
// the slot, past the red zone. (lea, so that the flags are the same on
// every way.)
func keep_stack_sp_late_way
        enterdeep
        cmp     edi, 1
        je      1f
        ja      2f
        lea     rsp, [rsp-16]
        jmp     6f
1:      lea     rsp, [rsp-32]
        jmp     6f
2:      lea     rsp, [rsp+0xa0]
        jmp     3f
3:      nop
        jmp     4f
4:      nop
        jmp     5f
5:      nop
6:      mov     dword ptr [rbp-0xf0], 3
        jmp     7f
7:      checkfp [rbp-0xf0]
endfunc keep_stack_sp_late_way

// Each trip of the loop frees 16 bytes: from the second on, the stack
// pointer is above the slot.
func keep_stack_sp_rises
        enterfp
        sub     rsp, 32
        mov     dword ptr [rbp-56], 3
1:      add     rsp, 16
        dec     edi
        jnz     1b
        checkfp [rbp-56]
endfunc keep_stack_sp_rises

// A pointer to the new stack pointer is kept in a slot, and the slot is
// loaded where the loop starts, where the pointer is one of several
// values. All of them are at or below the first, which is below the slot
// that is checked.
func opaque_stack_ptr_slot_loop
        enterfp
        mov     dword ptr [rbp-32], 3
        mov     qword ptr [rbp-24], rsp
1:      mov     rax, qword ptr [rbp-24]
        mov     dword ptr [rax], 5
        sub     rsp, 16
        mov     qword ptr [rbp-24], rsp
        dec     edi
        jnz     1b
        checkfp [rbp-32]
endfunc opaque_stack_ptr_slot_loop

// The slot holds an argument (no address in the frame) on the way into the
// loop and the new stack pointer on the others: only the latter count for
// how high the store through the slot's value may write.
func opaque_stack_ptr_slot_plain_way
        enterfp
        mov     dword ptr [rbp-32], 3
        mov     qword ptr [rbp-24], rsi
1:      mov     rax, qword ptr [rbp-24]
        mov     dword ptr [rax], 5
        sub     rsp, 16
        mov     qword ptr [rbp-24], rsp
        dec     edi
        jnz     1b
        checkfp [rbp-32]
endfunc opaque_stack_ptr_slot_plain_way

// The pointer in the slot rises with each trip of the loop, up to the
// checked slot (the bound of the merged slot cannot be the first value).
func keep_stack_ptr_slot_rises
        enterfp
        mov     dword ptr [rbp-32], 3
        mov     qword ptr [rbp-24], rsp
1:      mov     rax, qword ptr [rbp-24]
        mov     dword ptr [rax], 5
        add     rax, 4
        mov     qword ptr [rbp-24], rax
        dec     edi
        jnz     1b
        checkfp [rbp-32]
endfunc keep_stack_ptr_slot_rises

// The load through the stack pointer, one of several values at the loop's
// start, reads memory below the slots that hold a frame's address (here
// [rbp-24]), so what it loads is no address in the frame.
func opaque_stack_ptr_slot_load
        enterfp
        mov     dword ptr [rbp-32], 3
        mov     qword ptr [rbp-24], rbp
        mov     qword ptr [rsp], rsi
1:      mov     rdx, qword ptr [rsp]
        mov     dword ptr [rdx], 5
        sub     rsp, 16
        mov     qword ptr [rsp], rsi
        dec     edi
        jnz     1b
        checkfp [rbp-32]
endfunc opaque_stack_ptr_slot_load

// The pointer in the slot is the stack pointer on one way into the join
// and the checked slot's address on the other, which is the higher: the
// store through it may write the slot.
func keep_stack_ptr_slot_high
        enterfp
        mov     dword ptr [rbp-32], 3
        mov     qword ptr [rbp-24], rsp
        test    edi, edi
        jz      1f
        lea     rax, [rbp-32]
        mov     qword ptr [rbp-24], rax
1:      mov     rax, qword ptr [rbp-24]
        mov     dword ptr [rax], 5
        checkfp [rbp-32]
endfunc keep_stack_ptr_slot_high

// [rsp] holds the checked slot's address. The stack pointer is there on
// one way into the join and 16 bytes lower on the other, so the load
// through it may read that address, which is at the stack pointer's
// bound, and the store through the address may write the slot.
func keep_stack_ptr_slot_load
        enterfp
        mov     dword ptr [rbp-32], 3
        lea     rax, [rbp-32]
        mov     qword ptr [rbp-40], rax
        test    edi, edi
        jz      1f
        sub     rsp, 16
        mov     qword ptr [rsp], rsi
1:      mov     rdx, qword ptr [rsp]
        mov     dword ptr [rdx], 5
        checkfp [rbp-32]
endfunc keep_stack_ptr_slot_load

        .bss
// Not exported, so their addresses are constant offsets from the code.
        .hidden hvar
        .type   hvar, @object
        .size   hvar, 4
        .p2align 2
hvar:   .zero   4

        .hidden hptr
        .type   hptr, @object
        .size   hptr, 8
        .p2align 3
hptr:   .zero   8

        .section .note.GNU-stack, "", @progbits
