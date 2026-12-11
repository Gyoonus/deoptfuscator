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
// way) and a jump. (*) The next pass finds that jl always taken: case 2
// is then entered only from case 1's branch, with edi < 5.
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
        jmp     6f                  // with the mov: jl to the ret, jmp 7b (*)
6:      cmovl   ecx, r8d
        jmp     9f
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
        test    edx, edx
        je      1f
        mov     ecx, 3
        mov     r8d, 1
        cmp     edi, 5
        cmp     edi, 7
        jmp     6f
1:      mov     r8d, 2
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
1:      mov     r8d, 2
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
1:      mov     r8d, 2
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
1:      mov     r8d, 2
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
// after it. The address depends on the state: no way reads the same
// bytes twice (bytes read before cannot fault, propagate.read).
func keep_thread_load
        mov     ecx, 1
        jmp     1f
2:      mov     ecx, 2
        jmp     1f
1:      mov     r8d, dword ptr [rdi + rcx*4]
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
// need be mapped there. At an address that depends on the state, as in
// keep_thread_load.
func keep_thread_load_below_sp
        mov     ecx, 1
        jmp     1f
2:      mov     ecx, 2
        jmp     1f
1:      mov     r8d, dword ptr [rsp + rcx*4 - 0x104]
        cmp     ecx, 1
        je      3f
        ret
3:      mov     dword ptr [rsi], edi
        jmp     2b
endfunc keep_thread_load_below_sp

// A load far above the stack pointer at the function's start, past what
// the stack may hold; at an address that depends on the state, as in
// keep_thread_load.
func keep_thread_load_above
        mov     ecx, 1
        jmp     1f
2:      mov     ecx, 2
        jmp     1f
1:      mov     r8d, dword ptr [rsp + rcx*4 + 0x100000]
        cmp     ecx, 1
        je      3f
        ret
3:      mov     dword ptr [rsi], edi
        jmp     2b
endfunc keep_thread_load_above

// The dispatcher loads 4 bytes of the argument that the entry read
// before, among 8: that load did not fault, and nothing on the way (no
// call) may unmap them, so this one cannot fault either.
func opaque_thread_read
        mov     r9, qword ptr [rdi]
        mov     ecx, 1
        jmp     1f                  // threaded to 3f
2:      mov     ecx, 2
        jmp     1f                  // threaded to the ret
1:      mov     r8d, dword ptr [rdi + 4]
        cmp     ecx, 1
        je      3f
        ret
3:      mov     dword ptr [rsi], edi
        jmp     2b
endfunc opaque_thread_read

// The dispatcher loads a global through its slot of the GOT, which the
// entry read before: the slot is read-only once relocated, so it holds
// the address the entry loaded from (jumps.StaticMemory.fixed), and the
// load cannot fault.
func opaque_thread_rom
        mov     r10, qword ptr [rip + ext_data@GOTPCREL]
        mov     r9d, dword ptr [r10]
        mov     ecx, 1
        jmp     1f                  // threaded to 3f
2:      mov     ecx, 2
        jmp     1f                  // threaded to the ret
1:      mov     r10, qword ptr [rip + ext_data@GOTPCREL]
        mov     r8d, dword ptr [r10]
        cmp     ecx, 1
        je      3f
        ret
3:      mov     dword ptr [rsi], edi
        jmp     2b
endfunc opaque_thread_rom

// The argument is read on one way into the entry's jump only: on the
// other, the dispatcher's load may fault. The case's jump loads 4 bytes
// further, which nothing read.
func keep_thread_read_one_way
        mov     ecx, 1
        test    edx, edx
        je      4f
        mov     r9d, dword ptr [rdi]
4:      jmp     1f
2:      add     rdi, 4
        mov     ecx, 2
        jmp     1f
1:      mov     r8d, dword ptr [rdi]
        cmp     ecx, 1
        je      3f
        ret
3:      mov     dword ptr [rsi], edi
        jmp     2b
endfunc keep_thread_read_one_way

// The argument is read, then a function is called, which may unmap it.
func keep_thread_read_call
        push    rbx
        mov     rbx, rdi
        mov     r9d, dword ptr [rbx]
        call    ext_call@PLT
        mov     ecx, 1
        jmp     1f
2:      add     rbx, 4
        mov     ecx, 2
        jmp     1f
1:      mov     r8d, dword ptr [rbx]
        cmp     ecx, 1
        je      3f
        pop     rbx
        ret
3:      mov     dword ptr [rsi], edi
        jmp     2b
endfunc keep_thread_read_call

// The entry read 4 bytes of the argument, the dispatcher loads 8; the
// case's jump loads the 8 after those.
func keep_thread_read_wider
        mov     r9d, dword ptr [rdi]
        mov     ecx, 1
        jmp     1f
2:      add     rdi, 8
        mov     ecx, 2
        jmp     1f
1:      mov     r8, qword ptr [rdi]
        cmp     ecx, 1
        je      3f
        ret
3:      mov     dword ptr [rsi], edi
        jmp     2b
endfunc keep_thread_read_wider

// The entry read the argument, the dispatcher loads the 4 bytes before
// it.
func keep_thread_read_below
        mov     r9d, dword ptr [rdi]
        mov     ecx, 1
        jmp     1f
2:      add     rdi, 4
        mov     ecx, 2
        jmp     1f
1:      mov     r8d, dword ptr [rdi - 4]
        cmp     ecx, 1
        je      3f
        ret
3:      mov     dword ptr [rsi], edi
        jmp     2b
endfunc keep_thread_read_below

// The entry read the argument; the dispatcher loads at twice it, an
// offset from it that is not one for every value.
func keep_thread_read_scaled
        mov     r9d, dword ptr [rdi]
        mov     ecx, 1
        jmp     1f
2:      add     rdi, 4
        mov     ecx, 2
        jmp     1f
1:      mov     r8d, dword ptr [rdi + rdi]
        cmp     ecx, 1
        je      3f
        ret
3:      mov     dword ptr [rsi], edi
        jmp     2b
endfunc keep_thread_read_scaled

// The entry's load of the argument is masked by an argument (vmaskmovps
// reads a lane only where its mask is set): it may not have run, so the
// dispatcher's load may fault.
func keep_thread_read_masked
        vmovd   xmm1, edx
        vmaskmovps xmm0, xmm1, xmmword ptr [rdi]
        mov     ecx, 1
        jmp     1f
2:      add     rdi, 4
        mov     ecx, 2
        jmp     1f
1:      mov     r8d, dword ptr [rdi]
        cmp     ecx, 1
        je      3f
        ret
3:      mov     dword ptr [rsi], edi
        jmp     2b
endfunc keep_thread_read_masked

// The dispatcher moves eax into edx, which a return reads, where the two
// hold the same value on every way in: skipping the select leaves edx as
// it was.
func opaque_thread_same
        mov     edx, 5
        mov     eax, 5
        mov     ecx, 1
        jmp     1f                  // threaded to 3f
2:      mov     ecx, 2
        jmp     1f                  // threaded to the ret
1:      cmp     edi, 10
        cmovl   edx, eax
        cmp     ecx, 1
        je      3f
        ret
3:      mov     dword ptr [rsi], edi
        jmp     2b
endfunc opaque_thread_same

// The same with 6 in eax: the select may change edx.
func keep_thread_same_other
        mov     edx, 5
        mov     eax, 6
        mov     ecx, 1
        jmp     1f
2:      mov     ecx, 2
        jmp     1f
1:      cmp     edi, 10
        cmovl   edx, eax
        cmp     ecx, 1
        je      3f
        ret
3:      mov     dword ptr [rsi], edi
        jmp     2b
endfunc keep_thread_same_other

// The dispatcher writes 7 into eax, which a return reads. The entry's
// jump is threaded past it, to 3f, where eax is dead: from there on eax
// need not hold 7, although on every way into 3f before the threading
// it does. The case's jump must not skip the write too. (A later pass
// proves the dispatcher's je never taken: only the case's jump still
// enters it, with state 2.)
func keep_thread_same_dead
        mov     ecx, 1
        jmp     1f                  // threaded to 3f
1:      mov     eax, 7
        cmp     ecx, 1
        je      3f
        ret
3:      mov     dword ptr [rsi], edi
        mov     ecx, 2
        jmp     1b
endfunc keep_thread_same_dead

// A select of the state is threaded first: its walks go past the
// dispatcher, which writes 7 into eax, to 3f and 4f, where eax is dead.
// From there eax need not hold 7, although on every way into 3f before
// the threading it does: 3f's jump must not skip the write too. (4f's
// jump goes to 3f, past the dispatcher; a later pass proves its branches
// never taken: only 3f's jump still enters it, with state 2.)
func keep_thread_same_select
        mov     ecx, 1
        mov     edx, 3
        test    edi, edi
        cmovne  ecx, edx            // threaded: a branch to 4f, a jump to 3f
        jmp     1f
1:      mov     eax, 7
        cmp     ecx, 1
        je      3f
        cmp     ecx, 3
        je      4f
        ret
3:      mov     dword ptr [rsi], edi
        mov     ecx, 2
        jmp     1b
4:      mov     dword ptr [rsi + 4], edi
        mov     ecx, 1
        jmp     1b                  // threaded to 3f
endfunc keep_thread_same_select

// The same through a call: ebx, which the dispatcher writes and a return
// reads, is kept across it (the convention), so what the entry's jump
// leaves in it still reaches the jump after the call.
func keep_thread_same_call
        mov     ecx, 1
        jmp     1f                  // threaded to 3f
1:      mov     ebx, 7
        cmp     ecx, 1
        je      3f
        ret
3:      mov     dword ptr [rsi], edi
        call    ext_call@PLT
        mov     ecx, 2
        jmp     1b
endfunc keep_thread_same_call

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

// Case 1 loads through a pointer that a slot holds: [rbp - 24] on one
// way in, [rbp - 20] on the other, so it is a merged slot whose bound is
// [rbp - 20] (stack.py, Frames.upper). Four bytes there read nothing at
// or above [rbp - 16], below the dispatcher's stores: the jump is
// threaded.
func opaque_thread_slot_bound
        push    rbp
        mov     rbp, rsp
        sub     rsp, 32
        test    edx, edx
        je      2f
        lea     rax, [rbp - 24]
        mov     qword ptr [rbp - 32], rax
        mov     dword ptr [rbp - 4], 1
        jmp     1f                  // threaded to 7f
2:      lea     rax, [rbp - 20]
        mov     qword ptr [rbp - 32], rax
        mov     dword ptr [rbp - 4], 2
1:      mov     r11d, dword ptr [rbp - 4]
        mov     dword ptr [rbp - 8], r11d
        sub     r11d, 1
        mov     dword ptr [rbp - 12], r11d
        je      7f
        mov     dword ptr [rsi], edi
        leave
        ret
7:      mov     rax, qword ptr [rbp - 32]
        mov     eax, dword ptr [rax]
        leave
        ret
endfunc opaque_thread_slot_bound

// The same, but the way of the jump points at [rbp - 12] (the other at
// [rbp - 16]): the bound is [rbp - 12], and the load reads the 0 that
// the dispatcher stores there.
func keep_thread_slot_bound
        push    rbp
        mov     rbp, rsp
        sub     rsp, 32
        test    edx, edx
        je      2f
        lea     rax, [rbp - 12]
        mov     qword ptr [rbp - 32], rax
        mov     dword ptr [rbp - 4], 1
        jmp     1f
2:      lea     rax, [rbp - 16]
        mov     qword ptr [rbp - 32], rax
        mov     dword ptr [rbp - 4], 2
1:      mov     r11d, dword ptr [rbp - 4]
        mov     dword ptr [rbp - 8], r11d
        sub     r11d, 1
        mov     dword ptr [rbp - 12], r11d
        je      7f
        mov     dword ptr [rsi], edi
        leave
        ret
7:      mov     rax, qword ptr [rbp - 32]
        mov     eax, dword ptr [rax]
        leave
        ret
endfunc keep_thread_slot_bound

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

// Forks (deflat.S): the jump and the instructions before it that are
// dead at both places become a branch and a jump. x86-64 has no branch on
// a register: the branch is on the flags as they are, or on those of a
// compare of the function, copied.

// The dispatcher tests the argument, past a test of the state it
// decides. Both ways into it fork (with two states, its tests stay), so
// nothing else is threaded in the function and the forks do not wait
// for another pass (defer_forks).
func opaque_fork
        mov     ecx, 1
        jmp     9f                  // test edi, edi; je 7f; jmp 8f
7:      mov     dword ptr [rsi], edi
        mov     ecx, 2
        jmp     9f                  // cmp edx, 5; jl 8f; jmp 2f
8:      mov     dword ptr [rsi + 4], edi
        ret
9:      cmp     ecx, 1
        jne     3f
        test    edi, edi
        je      7b
        jmp     8b
3:      cmp     edx, 5
        jl      8b
2:      ret
endfunc opaque_fork

// The same, where the block before the dispatcher falls into it.
func opaque_fork_fall
        mov     r8d, 5
        mov     ecx, 1              // with mov r8d: test edi, edi; je 7f; jmp 8f
9:      cmp     ecx, 1
        jne     3f
        test    edi, edi
        je      7f
        jmp     8f
3:      cmp     edx, 5
        jl      8f
2:      ret
7:      mov     dword ptr [rsi], edi
        mov     ecx, 2
        jmp     9b                  // cmp edx, 5; jl 8f; jmp 2b
8:      mov     dword ptr [rsi + 4], edi
        ret
endfunc opaque_fork_fall

// The room for the branch and the jump goes on past the jump, into the
// nops that pad the code up to the next block: the 7 bytes of mov ecx, 1
// (which case 1 reads) and the jump are not enough.
func opaque_fork_padding
        test    edx, edx
        jne     9f                  // the state from an argument
        mov     ecx, 1
        jmp     9f                  // mov ecx, 1; test edi, edi; je 7f; jmp 8f
        .p2align 4
7:      mov     eax, ecx
        ret
8:      mov     dword ptr [rsi + 4], edi
        ret
9:      test    edi, edi
        je      4f
        cmp     ecx, 1
        je      8b
        ret
4:      cmp     ecx, 1
        je      7b
        ret
endfunc opaque_fork_padding

// The same, but code outside the file may run from the middle of the
// padding (its address leaves the code at 8f): the padding stays.
func keep_fork_padding
        test    edx, edx
        jne     9f                  // the state from an argument
        mov     ecx, 1
        jmp     9f
        nop
        nop
3:      nop
        nop
        nop
        nop
        nop
        nop
        .p2align 4
7:      mov     eax, ecx
        ret
8:      lea     rax, [rip + 3b]
        mov     dword ptr [rsi + 4], edi
        ret
9:      test    edi, edi
        je      4f
        cmp     ecx, 1
        je      8b
        ret
4:      cmp     ecx, 1
        je      7b
        ret
endfunc keep_fork_padding

// Flattened at -O2 (deflat.S): r10d = (edi & 1) + 1 is made before the
// dispatcher, case 3 copies it into the state, and the relation holds on
// every way into the dispatcher. Block 1, which the entry and case 1
// enter with state 3, falls into the dispatcher and forks the same way,
// on the flags of the and. Case 3's branch is on the dispatcher's
// compare, copied; the cases are aligned, as compilers align the targets
// of jumps, and the branch and the jump take the padding.
func opaque_flat_relation
        mov     ecx, 3
1:      mov     r10d, edi
        and     r10d, 1
        add     r10d, 1             // je 7f; jmp 8f
9:      cmp     ecx, 1
        je      7f
        cmp     ecx, 2
        je      8f
        cmp     ecx, 3
        je      6f
        ret
6:      mov     ecx, r10d
        jmp     9b                  // cmp ecx, 1; je 7f; jmp 8f
        .p2align 4
7:      mov     dword ptr [rsi], edi
        add     edi, 1
        mov     ecx, 3
        jmp     1b
        .p2align 4
8:      mov     dword ptr [rsi + 4], edi
        ret
endfunc opaque_flat_relation

// Case 4 changes edi after the select and goes back to the dispatcher:
// no relation for r10d there, and the jump of case 3 stays.
func keep_flat_relation_merge
        mov     ecx, 3
1:      mov     r10d, edi
        and     r10d, 1
        add     r10d, 1
9:      cmp     ecx, 1
        je      7f
        cmp     ecx, 2
        je      8f
        cmp     ecx, 3
        je      6f
        cmp     ecx, 4
        je      5f
        ret
5:      add     edi, 1
        mov     ecx, 3
        jmp     9b                  // threaded to 6f
6:      mov     ecx, r10d
        jmp     9b
        .p2align 4
7:      mov     dword ptr [rsi], edi
        mov     ecx, 4
        jmp     1b
        .p2align 4
8:      mov     dword ptr [rsi + 4], edi
        ret
endfunc keep_flat_relation_merge

// Case 4 calls a function, which may change edi and r10d.
func keep_flat_relation_call
        push    rbx
        mov     ecx, 3
1:      mov     r10d, edi
        and     r10d, 1
        add     r10d, 1
9:      cmp     ecx, 1
        je      7f
        cmp     ecx, 2
        je      8f
        cmp     ecx, 3
        je      6f
        cmp     ecx, 4
        je      5f
        pop     rbx
        ret
5:      call    ext_call@PLT
        mov     ecx, 3
        jmp     9b                  // threaded to 6f
6:      mov     ecx, r10d
        jmp     9b
        .p2align 4
7:      mov     dword ptr [rsi], edi
        mov     ecx, 4
        jmp     1b
        .p2align 4
8:      mov     dword ptr [rsi + 4], edi
        pop     rbx
        ret
endfunc keep_flat_relation_call

// The dispatcher's branch on edi * edx (the second side of the fork, at
// 3f, decides the state): no compare of the function tests what it
// does.
func keep_fork_compare
        test    edx, edx
        je      1f
        jmp     9f                  // the state from an argument: 9f stays
1:      mov     r8d, 7
        mov     r9d, 8
        mov     ecx, 1
        jmp     9f
7:      mov     dword ptr [rsi], edi
        ret
8:      mov     dword ptr [rsi + 4], edi
        ret
9:      mov     r10d, edi
        imul    r10d, edx
        test    r10d, r10d
        je      3f
        cmp     ecx, 1
        je      8b
        ret
3:      cmp     ecx, 1
        je      7b
        ret
endfunc keep_fork_compare

// Two forks in one pass (forks wait only for the other threads of their
// function). The first way's jump forks on r8d == 0, past the lea that
// writes r10d, to case 1's two blocks (5f, 4f), where r10d is dead. The
// jump of case 1 (10f), which the same pass looks at, forks on the
// parity of edi + edx: r10d is edi + edx where 10f starts, on every way
// in before the first fork, but not after it, so that fork may not copy
// test r10b, 1.
func keep_fork_dead
        test    edx, edx
        je      1f
        jmp     9f                  // the state from an argument: 9f stays
1:      mov     ecx, 1
        jmp     9f                  // test r8d, r8d; je 5f; jmp 4f
5:      mov     dword ptr [rsi + 8], edi
        jmp     10f
4:      mov     dword ptr [rsi + 12], edi
10:     mov     ecx, 2
        mov     r9d, 3              // dead: room for the branch
        jmp     6f
6:      lea     r11d, [rdi + rdx]
        test    r11b, 1
        je      3f
        cmp     ecx, 2
        je      8f
        ret
3:      cmp     ecx, 2
        je      7f
        ret
7:      mov     dword ptr [rsi], edi
        ret
8:      mov     dword ptr [rsi + 4], edi
        ret
9:      lea     r10d, [rdi + rdx]
        test    r10b, 1
        cmp     ecx, 1
        jne     6b
        test    r8d, r8d
        je      5b
        jmp     4b
endfunc keep_fork_dead

// A branch proven constant becomes nops and then a jump (Arch.taken); that
// jump is threaded in the same pass, past the dispatcher's branch proven
// with it. The next pass would not thread it: the dispatcher's branch is
// a jump there, and the walk decides nothing. (On ARM64 such a patch is
// one instruction.)
func opaque_patched_jump
        mov     ecx, 1
        test    edi, edi
        je      1f
        mov     dword ptr [rsi + 8], edi
1:      cmp     ecx, 1
        .byte   0x0f, 0x84          // je 9f (rel32), always taken: nops
        .long   9f - . - 4          // and a jmp, threaded to 7f
        ret
9:      cmp     ecx, 1
        je      7f                  // always taken
        ret
7:      mov     dword ptr [rsi], edi
        ret
endfunc opaque_patched_jump

// Each case starts with a test of r10d, the copy of the state the
// dispatcher makes, whose branch the propagation proves never taken
// (r10d is 1 in 7f, 2 in 8f): the branch becomes nops in the pass that
// threads the jumps, and VEX runs on past them into the case's store. The
// walk still stops where the branch's block ended (Threader._block): r10d
// is read at the test, and dead after it.
func opaque_flat_merged
        mov     ecx, 1
        jmp     9f                  // threaded to 7f's store
7:      cmp     r10d, 2
        je      6f                  // never taken: nops
        mov     dword ptr [rsi], edi
        mov     ecx, 2
        jmp     9f                  // threaded to 8f's store
8:      cmp     r10d, 1
        je      6f                  // never taken: nops
        mov     dword ptr [rsi + 4], edi
        mov     ecx, 3
        jmp     9f                  // threaded to the ret
6:      mov     eax, 9
        ret
9:      mov     r10d, ecx
        cmp     ecx, 1
        je      7b
        cmp     ecx, 2
        je      8b
        ret
endfunc opaque_flat_merged

// No edge goes to 1f, after the return: code outside the file may enter
// it, as it does an exception's landing pad (which starts with endbr64,
// where angr finds it), with any ecx (Graph's roots). A later pass keeps
// the roots of the pass before (bcf.deobfuscate_so's passes,
// Graph.roots_before): the first pass threads the jumps of the other
// cases, and without that rule the second would see only the je's way
// into 2f, where ecx is 1, and prove its branch.
func keep_root_later
        mov     ecx, 1
        test    edx, edx
        je      2f                  // the first way: ecx is 1
        xor     eax, eax
        ret
1:      endbr64                     // no edge goes here: a root
        mov     ecx, edi
2:      cmp     ecx, 1
        jne     3f
        mov     dword ptr [rsi], edi
3:      ret
endfunc keep_root_later

// The dispatcher loads through the argument, which nothing read before:
// the load may fault, so the walk may not skip it. Each jump becomes a
// copy of the load, from the same address, then a jump past the
// dispatcher (rewrite_fork, _copies).
func opaque_thread_copy
        mov     ecx, 1
        jmp     1f                  // mov r8d, [rdi]; jmp 3f
2:      mov     ecx, 2
        jmp     1f                  // mov r8d, [rdi]; jmp to the ret
1:      mov     r8d, dword ptr [rdi]
        cmp     ecx, 1
        je      3f
        ret
3:      mov     dword ptr [rsi], edi
        jmp     2b
endfunc opaque_thread_copy

// The same through a slot of the GOT, which each way loads before its
// jump: the instructions kept and the copy read the slot's one value
// (jumps.StaticMemory.fixed), the same as the dispatcher.
func opaque_thread_copy_rom
        mov     ecx, 1
        mov     r10, qword ptr [rip + ext_data@GOTPCREL]
        jmp     1f                  // threaded to 3f, after a copy
2:      mov     ecx, 2
        mov     r10, qword ptr [rip + ext_data@GOTPCREL]
        jmp     1f                  // threaded to the ret, after a copy
1:      cmp     dword ptr [r10], 10
        cmp     ecx, 1
        je      3f
        ret
3:      mov     dword ptr [rsi], edi
        jmp     2b
endfunc opaque_thread_copy_rom

// The dispatcher loads 4 bytes past the argument, through a register it
// sets: a copy of the load at a jump would load through that register as
// it is there, from elsewhere (_indirect_same compares the addresses).
// The case's jump moves the argument, so nothing read those bytes.
func keep_thread_copy_address
        mov     ecx, 1
        jmp     1f
2:      add     rdi, 8
        mov     ecx, 2
        jmp     1f
1:      lea     r9, [rdi + 4]
        mov     r8d, dword ptr [r9]
        cmp     ecx, 1
        je      3f
        ret
3:      mov     dword ptr [rsi], edi
        jmp     2b
endfunc keep_thread_copy_address

// The load is on one side of the branch on the third argument only: a
// copy before the branch would load on both ways (a fork's copies are
// those of the loads before it).
func keep_thread_copy_side
        mov     r11d, 0x12345678
        mov     ecx, 1
        jmp     1f
2:      mov     r11d, 0x12345678
        mov     ecx, 2
        jmp     1f
1:      test    edx, edx
        je      4f
        mov     r8d, dword ptr [rdi]
        cmp     ecx, 1
        je      3f
4:      ret
3:      mov     dword ptr [rsi], edi
        jmp     2b
endfunc keep_thread_copy_side
