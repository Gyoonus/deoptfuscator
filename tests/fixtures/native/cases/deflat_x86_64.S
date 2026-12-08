// The cases of deflat.S for x86-64 (same names, same rules; ecx is the
// state). Built into cases/x86_64/libdeflat.so.
//
// Jumps into a dispatcher (src/deopt/native/deflat.py): the jump at the
// end of a block is retargeted past the dispatcher when the values at
// that block decide each branch of the dispatcher, the dispatcher's code
// on the way only writes registers, cannot fault, and what it writes is
// dead where the jump then goes.
//
// Every dispatcher here tests a state that differs between the ways into
// it, so none of its branches is constant: only the jumps into it can
// change (but in opaque_flat_entry, once they are). Each opaque_*
// function has the jumps the comments mark as threaded, and only those. No jump of a keep_* function may be threaded
// (tests/test_native.py); each one fails without one rule of deflat.py
// (experiments/native_bcf/mutate.py).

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

// The dispatcher: state 1 goes to 7b, state 2 to 8b, any other returns.
        .macro dispatch
9:      cmp     ecx, 1
        je      7b
        cmp     ecx, 2
        je      8b
        ret
        .endm

// Flattened: three states in a register, each case stores and sets the
// next one.
func opaque_flat
        mov     ecx, 1
        jmp     9f                  // threaded to 7f
7:      mov     dword ptr [rsi], edi
        mov     ecx, 2
        jmp     9f                  // threaded to 8f
8:      mov     dword ptr [rsi + 4], edi
        mov     ecx, 3
        jmp     9f                  // threaded to the ret
        dispatch
endfunc opaque_flat

// The function's entry falls into the dispatcher, with no jump to
// thread, as code built at -O0 does. The first pass threads the jumps of
// the cases; the dispatcher is then entered only from the entry, with
// state 2, and the second pass proves its branches (je 7f never taken,
// je 8f always) and threads the jump between them, through a branch
// proven constant (bcf.deobfuscate_so's passes).
func opaque_flat_entry
        mov     ecx, 2
1:      cmp     ecx, 1
        je      7f
        jmp     4f                  // threaded to 8f (second pass)
4:      cmp     ecx, 2
        je      8f
        jmp     3f
7:      mov     dword ptr [rsi], edi
        mov     ecx, 3
        jmp     1b                  // threaded to 3f
8:      mov     dword ptr [rsi + 4], edi
        mov     ecx, 1
        jmp     1b                  // threaded to 7f
3:      xor     eax, eax
        ret
endfunc opaque_flat_entry

// The state in a stack slot, which the dispatcher loads.
func opaque_flat_slot
        sub     rsp, 24
        mov     dword ptr [rsp + 12], 1
        jmp     1f                  // threaded to 7f
7:      mov     dword ptr [rsi], edi
        mov     dword ptr [rsp + 12], 2
        jmp     1f                  // threaded to 8f
8:      mov     dword ptr [rsi + 4], edi
        mov     dword ptr [rsp + 12], 3
        jmp     1f                  // threaded to 2f
1:      mov     ecx, dword ptr [rsp + 12]
        cmp     ecx, 1
        je      7b
        cmp     ecx, 2
        je      8b
2:      add     rsp, 24
        ret
endfunc opaque_flat_slot

// The next state chosen by a select whose condition is constant (the
// bogus control flow of a flattened function, x * (x + 1) is even): the
// select is patched into a move first, and the jump is threaded on the
// patched code.
func opaque_flat_select
        lea     eax, [rdi + 1]
        imul    eax, edi
        test    al, 1
        mov     ecx, 2
        mov     edx, 1
        cmove   ecx, edx            // mov ecx, edx
        jmp     9f                  // threaded to 7f
7:      mov     dword ptr [rsi], edi
        mov     ecx, 2
        jmp     9f                  // threaded to 8f
8:      mov     dword ptr [rsi + 4], edi
        mov     ecx, 3
        jmp     9f                  // threaded to the ret
        dispatch
endfunc opaque_flat_select

// A real condition chooses the next state (flattening turns a branch
// into a select of the state): the select and the jump after it become
// a conditional branch to one case and a jump to the other.
func opaque_flat_cond
        mov     ecx, 1
        jmp     9f                  // threaded to 7f
7:      mov     dword ptr [rsi], edi
        mov     ecx, 3
        mov     edx, 2
        cmp     edi, 5
        cmovl   ecx, edx            // jl 8f, then jmp to the ret
        jmp     9f
8:      mov     dword ptr [rsi + 4], edi
        mov     ecx, 3
        jmp     9f                  // threaded to the ret
        dispatch
endfunc opaque_flat_cond

// A select in a tail two cases share (compilers merge blocks that end
// alike): its block is entered with two states. Each case's jump and the
// instruction before it become a conditional branch on the select's
// condition (the flags of the case's cmp, which nothing changes on the
// way) and a jump.
func opaque_flat_tail
        mov     ecx, 1
        jmp     9f                  // threaded to 7f
7:      mov     dword ptr [rsi], edi
        mov     ecx, 3
        cmp     edi, 5
        mov     r8d, 2
        jmp     6f                  // with the mov: jl 8f, jmp to the ret
8:      mov     dword ptr [rsi + 4], edi
        mov     ecx, 1
        cmp     edi, 9
        mov     r8d, 3
        jmp     6f                  // with the mov: jl to the ret, jmp 7b
6:      cmovl   ecx, r8d
        jmp     9f
        dispatch
endfunc opaque_flat_tail

// The tail select reads the flags of the second cmp, not those of the
// first: a branch before the second cmp would test the wrong ones. (In
// the second way in, the cmp is right before the jump, so the flags
// before it are unknown: no tail of either block can be replaced, in
// this function and in the three after it. The state is 1 or 3 on one
// way, 2 or 3 on the other, so no branch of the dispatcher is constant.)
func keep_thread_tail_flags
        test    edx, edx
        je      1f
        mov     ecx, 3
        mov     r8d, 1
        cmp     edi, 5
        cmp     edi, 7
        jmp     6f
1:      mov     ecx, 3
        mov     r8d, 2
        cmp     edi, 3
        jmp     6f
7:      mov     dword ptr [rsi], edi
        ret
8:      mov     dword ptr [rsi + 4], edi
        ret
6:      cmovl   ecx, r8d
        jmp     9f
        dispatch
endfunc keep_thread_tail_flags

// The tail to replace writes r9d, which case 1 reads.
func keep_thread_tail_live
        test    edx, edx
        je      1f
        mov     ecx, 3
        mov     r8d, 1
        cmp     edi, 5
        mov     r9d, 7
        jmp     6f
1:      mov     ecx, 3
        mov     r8d, 2
        mov     r9d, 8
        cmp     edi, 3
        jmp     6f
7:      mov     dword ptr [rsi], r9d
        ret
8:      mov     dword ptr [rsi + 4], edi
        ret
6:      cmovl   ecx, r8d
        jmp     9f
        dispatch
endfunc keep_thread_tail_live

// The tail to replace stores.
func keep_thread_tail_store
        test    edx, edx
        je      1f
        mov     ecx, 3
        mov     r8d, 1
        cmp     edi, 5
        mov     dword ptr [rsi + 8], edi
        jmp     6f
1:      mov     ecx, 3
        mov     r8d, 2
        cmp     edi, 3
        jmp     6f
7:      mov     dword ptr [rsi], edi
        ret
8:      mov     dword ptr [rsi + 4], edi
        ret
6:      cmovl   ecx, r8d
        jmp     9f
        dispatch
endfunc keep_thread_tail_store

// The tail to replace loads from an argument (it may fault).
func keep_thread_tail_load
        test    edx, edx
        je      1f
        mov     ecx, 3
        mov     r8d, 1
        cmp     edi, 5
        mov     r9d, dword ptr [rsi + 8]
        jmp     6f
1:      mov     ecx, 3
        mov     r8d, 2
        cmp     edi, 3
        jmp     6f
7:      mov     dword ptr [rsi], edi
        ret
8:      mov     dword ptr [rsi + 4], edi
        ret
6:      cmovl   ecx, r8d
        jmp     9f
        dispatch
endfunc keep_thread_tail_load

// As opaque_flat_cond, but the case the select leads to reads the state
// it chose: the select stays.
func keep_thread_select_live
        mov     dword ptr [rsi], edi
        mov     ecx, 3
        mov     edx, 2
        cmp     edi, 5
        cmovl   ecx, edx
        jmp     9f
8:      mov     dword ptr [rsi + 4], ecx
        ret
9:      cmp     ecx, 2
        je      8b
        ret
endfunc keep_thread_select_live

// The state is the argument: every branch of the dispatcher can go both
// ways after the jump.
func keep_thread_undecided
        mov     ecx, edi
        jmp     9f
7:      mov     dword ptr [rsi], edi
        ret
8:      mov     dword ptr [rsi + 4], edi
        ret
        dispatch
endfunc keep_thread_undecided

// A store on the way, through an argument: it is not skipped (only
// stores into the function's frame at a known offset are).
func keep_thread_store
        mov     ecx, 1
        jmp     1f
2:      mov     ecx, 2
        jmp     1f
1:      mov     dword ptr [rsi], ecx
        cmp     ecx, 1
        je      3f
        ret
3:      mov     dword ptr [rsi + 4], edi
        jmp     2b
endfunc keep_thread_store

// A division on the way: it faults when esi is 0, though VEX gives it
// no exit; only instructions known not to trap are skipped.
func keep_thread_div
        mov     ecx, 1
        jmp     1f
2:      mov     ecx, 2
        jmp     1f
1:      xor     edx, edx
        mov     eax, edi
        div     esi
        cmp     ecx, 1
        je      3f
        ret
3:      mov     dword ptr [rdi], ecx
        jmp     2b
endfunc keep_thread_div

// A memory barrier on the way: it only orders memory, but it is not
// skipped either.
func keep_thread_barrier
        mov     ecx, 1
        jmp     1f
2:      mov     ecx, 2
        jmp     1f
1:      mfence
        cmp     ecx, 1
        je      3f
        ret
3:      mov     dword ptr [rsi], edi
        jmp     2b
endfunc keep_thread_barrier

// A load from an argument on the way: it may fault, and r8d is dead
// after it.
func keep_thread_load
        mov     ecx, 1
        jmp     1f
2:      mov     ecx, 2
        jmp     1f
1:      mov     r8d, dword ptr [rdi]
        cmp     ecx, 1
        je      3f
        ret
3:      mov     dword ptr [rsi], edi
        jmp     2b
endfunc keep_thread_load

// A load from a constant address outside the file.
func keep_thread_load_constant
        mov     ecx, 1
        jmp     1f
2:      mov     ecx, 2
        jmp     1f
1:      mov     r8d, dword ptr ds:[0x10]
        cmp     ecx, 1
        je      3f
        ret
3:      mov     dword ptr [rsi], edi
        jmp     2b
endfunc keep_thread_load_constant

// A load below the stack pointer, past its red zone (128 bytes): nothing
// need be mapped there.
func keep_thread_load_below_sp
        mov     ecx, 1
        jmp     1f
2:      mov     ecx, 2
        jmp     1f
1:      mov     r8d, dword ptr [rsp - 0x100]
        cmp     ecx, 1
        je      3f
        ret
3:      mov     dword ptr [rsi], edi
        jmp     2b
endfunc keep_thread_load_below_sp

// A load far above the stack pointer at the function's start, past what
// the stack may hold.
func keep_thread_load_above
        mov     ecx, 1
        jmp     1f
2:      mov     ecx, 2
        jmp     1f
1:      mov     r8d, dword ptr [rsp + 0x100000]
        cmp     ecx, 1
        je      3f
        ret
3:      mov     dword ptr [rsi], edi
        jmp     2b
endfunc keep_thread_load_above

// The dispatcher writes eax, which the case it leads to reads (state 1)
// and the function returns (state 2).
func keep_thread_live
        test    edx, edx
        je      1f
        mov     ecx, 1
        jmp     9f
1:      mov     ecx, 2
        jmp     9f
9:      mov     eax, 7
        cmp     ecx, 1
        je      7f
        ret
7:      inc     eax
        ret
endfunc keep_thread_live

// A jump whose targets are not known may enter the block of the jump
// below at the jump itself, with any state.
func keep_thread_unknown_jump
        test    edi, edi
        je      1f
        jmp     rdx
1:      mov     ecx, 1
        jmp     9f
7:      mov     dword ptr [rsi], edi
        mov     ecx, 2
        jmp     9f
8:      mov     dword ptr [rsi + 4], edi
        mov     ecx, 3
        jmp     9f
        dispatch
endfunc keep_thread_unknown_jump

// Code built at -O0 keeps every value in a slot of the frame, the state
// and what the dispatcher computes from it. The walk then stores, into
// the frame at known offsets between the stack pointer (on x86-64, its
// red zone included) and the frame's start; the bytes it stores must be
// dead where the jump goes, as the registers it writes: on every way
// from there, stored again before anything may read them, or the
// function returns.

// Flattened at -O0: the state in [rbp - 4], the dispatcher's values in
// [rbp - 8], [rbp - 12] and [rbp - 16]. Each case stores the state, and
// the dispatcher stores its slots before it reads them. Case 2 calls
// strlen, which takes all of its arguments in registers.
func opaque_flat_o0
        push    rbp
        mov     rbp, rsp
        sub     rsp, 16
        mov     dword ptr [rbp - 4], 1
        jmp     1f                  // threaded to 7f
7:      mov     dword ptr [rsi], edi
        mov     dword ptr [rbp - 4], 2
        jmp     1f                  // threaded to 8f
8:      mov     dword ptr [rsi + 4], edi
        mov     rdi, rsi
        call    strlen@PLT
        mov     dword ptr [rbp - 4], 3
        jmp     1f                  // threaded to 3f
1:      mov     eax, dword ptr [rbp - 4]
        mov     dword ptr [rbp - 8], eax
        sub     eax, 1
        mov     dword ptr [rbp - 12], eax
        je      7b
        mov     eax, dword ptr [rbp - 8]
        sub     eax, 2
        mov     dword ptr [rbp - 16], eax
        je      8b
3:      xor     eax, eax
        add     rsp, 16
        pop     rbp
        ret
endfunc opaque_flat_o0

// The same in a function that calls nothing, without moving the stack
// pointer: [rbp - 16] is in the red zone, which the walk may store to.
func opaque_flat_red_zone
        push    rbp
        mov     rbp, rsp
        mov     dword ptr [rbp - 4], 1
        jmp     1f                  // threaded to 7f
7:      mov     dword ptr [rsi], edi
        mov     dword ptr [rbp - 4], 2
        jmp     1f                  // threaded to 8f
8:      mov     dword ptr [rsi + 4], edi
        mov     dword ptr [rbp - 4], 3
        jmp     1f                  // threaded to 3f
1:      mov     eax, dword ptr [rbp - 4]
        mov     dword ptr [rbp - 8], eax
        sub     eax, 1
        mov     dword ptr [rbp - 12], eax
        je      7b
        mov     eax, dword ptr [rbp - 8]
        sub     eax, 2
        mov     dword ptr [rbp - 16], eax
        je      8b
3:      xor     eax, eax
        pop     rbp
        ret
endfunc opaque_flat_red_zone

// The same, where each case puts the next state in eax and jumps to a
// block that stores it, so that the walk stores the state too; case 2
// divides by 2 before it stores the state itself. The division has an
// exit in VEX (a divisor of 0 traps), which no execution takes: the store
// after it is made on every way through the case, and the state's bytes
// are dead there.
func opaque_flat_o0_div
        push    rbp
        mov     rbp, rsp
        sub     rsp, 16
        mov     eax, 1
        jmp     5f                  // threaded to 7f
7:      mov     dword ptr [rsi], edi
        mov     eax, 2
        jmp     5f                  // threaded to 8f
8:      mov     eax, edi
        mov     ecx, 2
        cdq
        idiv    ecx
        mov     dword ptr [rsi + 4], eax
        mov     dword ptr [rbp - 4], 3
        jmp     1f                  // threaded to 3f
5:      mov     dword ptr [rbp - 4], eax
1:      mov     eax, dword ptr [rbp - 4]
        mov     dword ptr [rbp - 8], eax
        sub     eax, 1
        mov     dword ptr [rbp - 12], eax
        je      7b
        mov     eax, dword ptr [rbp - 8]
        sub     eax, 2
        mov     dword ptr [rbp - 16], eax
        je      8b
3:      xor     eax, eax
        add     rsp, 16
        pop     rbp
        ret
endfunc opaque_flat_o0_div

// The keep_thread_slot_* functions: state 1 jumps to the dispatcher,
// state 2 falls into it, so the dispatcher's branch is not constant and
// only the jump of state 1 can be threaded, to 7f. The dispatcher stores
// [rbp - 8] and [rbp - 12]; what 7f does with them keeps the jump. It
// works in r11d, which no call or return reads (al is read by a variadic
// call, rax by a return), so that only the slots keep it.
        .macro enter_o0
        push    rbp
        mov     rbp, rsp
        sub     rsp, 16
        test    edx, edx
        je      2f
        mov     dword ptr [rbp - 4], 1
        jmp     1f
2:      mov     dword ptr [rbp - 4], 2
        .endm

        .macro dispatch_o0
1:      mov     r11d, dword ptr [rbp - 4]
        mov     dword ptr [rbp - 8], r11d
        sub     r11d, 1
        mov     dword ptr [rbp - 12], r11d
        je      7f
        mov     dword ptr [rsi], edi
        leave
        ret
        .endm

// Case 1 reads a slot the dispatcher stores.
func keep_thread_slot_read
        enter_o0
        dispatch_o0
7:      mov     eax, dword ptr [rbp - 12]
        leave
        ret
endfunc keep_thread_slot_read

// Case 1 stores the slot, then reads it, but divides by esi first: a
// division that traps when esi is 0 leaves the store after it undone, so
// the store does not count (an exit before the last instruction of a
// block that some execution may take; ARM64's division does not trap).
func keep_thread_slot_trap
        enter_o0
        dispatch_o0
7:      xor     edx, edx
        mov     eax, edi
        div     esi
        mov     dword ptr [rbp - 12], eax
        mov     eax, dword ptr [rbp - 12]
        leave
        ret
endfunc keep_thread_slot_trap

// Case 1 stores one byte of [rbp - 12], then reads all four.
func keep_thread_slot_partial
        enter_o0
        dispatch_o0
7:      mov     byte ptr [rbp - 12], 0
        mov     eax, dword ptr [rbp - 12]
        leave
        ret
endfunc keep_thread_slot_partial

// Case 1 reads the frame at an offset that depends on the argument.
func keep_thread_slot_index
        enter_o0
        dispatch_o0
7:      mov     eax, edi
        mov     eax, dword ptr [rbp + 4*rax - 16]
        leave
        ret
endfunc keep_thread_slot_index

// Case 1 stores the address of [rbp - 12] through an argument: another
// thread may read the slot through it, before the function returns.
func keep_thread_slot_escaped
        enter_o0
        dispatch_o0
7:      lea     rax, [rbp - 12]
        mov     qword ptr [rsi], rax
        leave
        ret
endfunc keep_thread_slot_escaped

// Case 1 frees the frame at once: the slot at [rsp], 152 bytes below the
// frame's start, holds the address of the slot the dispatcher stores
// ([rsp + 132]) and is dropped below the red zone, which lets the address
// out. The red zone keeps the 128 bytes below the stack pointer, so the
// frame is not freed: case 1 reads the slot through the same address kept
// in [rsp + 120], 32 bytes below the frame's start.
func keep_thread_slot_red_zone_freed
        sub     rsp, 152
        lea     rax, [rsp + 132]
        mov     qword ptr [rsp], rax
        mov     qword ptr [rsp + 120], rax
        test    edx, edx
        je      2f
        mov     dword ptr [rsp + 140], 1
        jmp     1f
2:      mov     dword ptr [rsp + 140], 2
1:      mov     r11d, dword ptr [rsp + 140]
        mov     dword ptr [rsp + 132], r11d
        cmp     r11d, 1
        je      7f
        mov     dword ptr [rsi], edi
        add     rsp, 152
        ret
7:      add     rsp, 152
        mov     rax, qword ptr [rsp - 32]
        mov     eax, dword ptr [rax]
        ret
endfunc keep_thread_slot_red_zone_freed

// Case 1 calls a function that may take arguments on the stack, where
// the slots are.
func keep_thread_slot_call
        enter_o0
        dispatch_o0
7:      call    ext_call@PLT
        leave
        ret
endfunc keep_thread_slot_call

// Case 1 calls sprintf: it may read as many arguments as the format
// says, past the six of the registers.
func keep_thread_slot_variadic
        enter_o0
        dispatch_o0
7:      call    sprintf@PLT
        leave
        ret
endfunc keep_thread_slot_variadic

// Case 1 jumps to a function with the frame still in place: the
// function takes it for its caller's, where its stack arguments are.
func keep_thread_slot_tail
        enter_o0
        dispatch_o0
7:      jmp     ext_call@PLT
endfunc keep_thread_slot_tail

// Case 1 passes the address of [rbp - 12] to a system call (write),
// which reads the slot. (Liveness takes a system call to read every
// register: r11d and the flags are written first.)
func keep_thread_slot_syscall
        enter_o0
        dispatch_o0
7:      xor     r11d, r11d
        lea     rsi, [rbp - 12]
        mov     edi, 1
        mov     edx, 4
        mov     eax, 1
        syscall
        leave
        ret
endfunc keep_thread_slot_syscall

// The dispatcher stores into its caller's frame ([rbp + 16]), which
// outlives the function.
func keep_thread_store_above
        enter_o0
1:      mov     r11d, dword ptr [rbp - 4]
        mov     dword ptr [rbp + 16], r11d
        cmp     r11d, 1
        je      7f
        mov     dword ptr [rsi], edi
        leave
        ret
7:      leave
        ret
endfunc keep_thread_store_above

// The dispatcher stores below the stack pointer, past its red zone:
// nothing need be mapped there.
func keep_thread_store_below_sp
        enter_o0
1:      mov     r11d, dword ptr [rbp - 4]
        mov     dword ptr [rsp - 0x100], r11d
        cmp     r11d, 1
        je      7f
        mov     dword ptr [rsi], edi
        leave
        ret
7:      leave
        ret
endfunc keep_thread_store_below_sp
