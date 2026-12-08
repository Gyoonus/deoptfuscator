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
// change. Each opaque_* function has the jumps the comments mark as
// threaded, and only those. No jump of a keep_* function may be threaded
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

// A store on the way: it is not skipped (mov is an instruction that
// may only write registers, so the store itself stops the walk).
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

// A load below the stack pointer, in memory no function has made its
// frame (the red zone is not relied on).
func keep_thread_load_below_sp
        mov     ecx, 1
        jmp     1f
2:      mov     ecx, 2
        jmp     1f
1:      mov     r8d, dword ptr [rsp - 16]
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
