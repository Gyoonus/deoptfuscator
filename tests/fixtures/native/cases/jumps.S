// Indirect jumps (src/deopt/native/jumps.py, and Graph in bcf.py). The
// path prover lists where each one goes: an entry of a table in read-only
// memory, when the guards on every way in bound the index. A jump whose
// targets it cannot list, or that goes into the middle of a block, may go
// to any instruction of its function, so no branch there is proven.
//
// Each keep_* function has a branch that is constant on some of the ways
// in, but not on a way through a jump: it must be kept
// (tests/test_native.py). Each opaque_* function has one branch that must
// be patched.
//
// angr does not resolve these tables (16-bit offsets, as clang emits them
// on ARM64), and makes the code at the first case, whose address adr
// takes, a function of its own.
//
// Built into cases/libjumps.so; jumps_x86_64.S has the same cases for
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

// A switch as clang emits it on ARM64 (libyaml's escape sequences, in
// yaml_parser_fetch_flow_scalar): a table of 16-bit offsets from the first
// case, in units of 4 bytes. Case 2 enters the shared tail with w8 = 1,
// the others with w8 = 0.
func keep_jump_table_split
        sub     w9, w0, #1
        cmp     w9, #2
        b.hi    4f
        adrp    x12, jtab
        add     x12, x12, :lo12:jtab
        adr     x10, .Lcase0
        ldrh    w11, [x12, x9, lsl #1]
        add     x10, x10, x11, lsl #2
        mov     w8, #1
        br      x10
.Lcase0:
        mov     w8, wzr
        mov     w1, #10
        b       .Lcase2
.Lcase1:
        mov     w8, wzr
        mov     w1, #20
.Lcase2:
        add     w1, w1, #1
        tbnz    w8, #0, 5f          // taken in case 2
        mov     w0, w1
        ret
4:      mov     w0, wzr
        ret
5:      mov     w0, #-1
        ret
endfunc keep_jump_table_split

// The same with the way in through the jump in the middle of a block:
// case 2 lands on the tbnz, after the instructions that give w8 = 0 to the
// other cases (w1 * ~w1 is even; written so that angr does not fold it).
// The jump is listed with its three targets, and the graph built again
// with a block at case 2's. The jump of case 0 goes past the tbnz to the
// return of 10, and the block of case 1, which falls into it, becomes a
// jump to the return of 20 (rewrite_fork); a later pass then proves the
// tbnz, which only case 2 reaches (checked by hand in
// tests/test_native.py, THREADS and LATER_BRANCHES).
func keep_jump_mid_block
        sub     w9, w0, #1
        cmp     w9, #2
        b.hi    4f
        adrp    x12, jtab2
        add     x12, x12, :lo12:jtab2
        adr     x10, .Lmcase0
        ldrh    w11, [x12, x9, lsl #1]
        add     x10, x10, x11, lsl #2
        mov     w8, #1
        br      x10
.Lmcase0:
        mov     w1, #10
        b       .Lmjoin
.Lmcase1:
        mov     w1, #20
.Lmjoin:
        mvn     w10, w1
        mul     w8, w1, w10
        and     w8, w8, #1
.Lmcase2:
        tbnz    w8, #0, 5f          // taken in case 2
        mov     w0, w1
        ret
4:      mov     w0, wzr
        ret
5:      mov     w0, #-1
        ret
endfunc keep_jump_mid_block

// Decided by its own code: the function before it, whose jump is given
// up, must not stop it being patched (never taken).
func opaque_after_jumps
        mov     w8, #3
        cmp     w8, #3
        b.ne    1f                  // never taken
        mov     w0, #1
        ret
1:      mov     w0, #2
        ret
endfunc opaque_after_jumps

// The table is in .data. Its entries in the file lead to cases 0 and 1
// only, which give w8 = 0 to the shared tail, but the program may change
// them: nothing is known about where the jump goes.
func keep_jump_table_writable
        sub     w9, w0, #1
        cmp     w9, #2
        b.hi    4f
        adrp    x12, jtabw
        add     x12, x12, :lo12:jtabw
        adr     x10, .Lwcase0
        ldrh    w11, [x12, x9, lsl #1]
        add     x10, x10, x11, lsl #2
        mov     w8, #1
        br      x10
.Lwcase0:
        mov     w8, wzr
        mov     w1, #10
        b       .Lwcase2
.Lwcase1:
        mov     w8, wzr
        mov     w1, #20
.Lwcase2:
        add     w1, w1, #1
        tbnz    w8, #0, 5f          // taken if an entry is changed to 2
        mov     w0, w1
        ret
4:      mov     w0, wzr
        ret
5:      mov     w0, #-1
        ret
endfunc keep_jump_table_writable

// The same table: the jump is given up, and may land in the middle of
// the block at .Lbcase0, which decides its branch by itself, with the
// flags of an input. The first branch is a way into that block that angr
// sees: after the jump, which it does not resolve, it started a block at
// the second instruction of .Lbcase0, not at the first (angr 10.0.8;
// TODO: why).
func keep_jump_into_block
        cbz     w2, .Lbcase0
        and     w9, w0, #1
        adrp    x12, jtabb
        add     x12, x12, :lo12:jtabb
        adr     x10, .Lbcase0
        ldrh    w11, [x12, x9, lsl #1]
        add     x10, x10, x11, lsl #2
        cmp     w1, #7
        br      x10
.Lbcase0:
        mov     w8, #3
        cmp     w8, #3
.Lbmid: b.ne    5f                  // taken if the jump lands on it
        mov     w0, #1
        ret
5:      mov     w0, #-1
        ret
endfunc keep_jump_into_block

// The offset the jump adds is loaded in a block that two ways enter: from
// a table in read-only memory on the shorter way, which the propagation
// runs first, and from an argument on the other. The load's symbol names
// its latest execution, whose address is not constant: the address of
// the first one must not stay with it, or the jump would be listed with
// the one target the table gives. It is given up. (The table is
// read-only, so the load there gives the one symbol of its bytes, which
// names no execution: keep_data_stale_load, data.S, loads from private
// data.)
func keep_jump_stale_load
        cbz     w1, 2f
        adrp    x10, jtabs
        add     x10, x10, :lo12:jtabs
        b       3f
2:      mov     x10, x2
        b       4f
4:      b       5f
5:      nop
3:      ldrsw   x8, [x10]
        b       6f
6:      adr     x9, .Lsbase
        add     x8, x9, x8
        mov     w0, #1
        br      x8
.Lscase0:
        cmp     w0, #1
        b.ne    .Lsbase             // taken if the jump lands elsewhere
        ret
.Lsbase:
        mov     w0, #-1
        ret
endfunc keep_jump_stale_load

// A table of functions. The second one is entered from the jump with
// w8 = 1, and from its callers with any value: a function symbol is a
// function, not a case of the table.
func jump_to_functions
        and     w9, w0, #1
        adrp    x12, jtabf
        add     x12, x12, :lo12:jtabf
        adr     x10, .Ljfunc0
        ldrh    w11, [x12, x9, lsl #1]
        add     x10, x10, x11, lsl #2
        mov     w8, #1
        br      x10
endfunc jump_to_functions

func jump_function_0
.Ljfunc0:
        mov     w0, wzr
        ret
endfunc jump_function_0

func keep_jump_function_entry
.Ljfunc1:
        tbz     w8, #0, 5f          // taken if a caller has w8 even
        mov     w0, #1
        ret
5:      mov     w0, #-1
        ret
endfunc keep_jump_function_entry

// The jump of the chains below: w9 is the index, and the case arrives
// with w8 = 1.
        .macro dispatch table, first
        adrp    x12, \table
        add     x12, x12, :lo12:\table
        adr     x10, \first
        ldrh    w11, [x12, x9, lsl #1]
        add     x10, x10, x11, lsl #2
        mov     w8, #1
        br      x10
        .endm

// Three jumps, each with an entry 1 that only the jump after it (at a
// higher address) leads to: w9, the index, is 1 only on the way in
// through entry 1 of that jump, which arrives with w8 = 1. The third
// one's index is an input. The ways in found for one jump change where
// the one before it goes, so the jumps have to be checked again until
// nothing is added: after one check of each, the first jump still seems
// to go to .Lxa0 only, where w8 = 0.
func keep_jump_table_chain
        mov     w9, wzr
        cmp     w0, #1
        b.eq    .Lxdisp_b
        cmp     w0, #2
        b.eq    .Lxdisp_c
.Lxdisp_a:
        dispatch jtabxa, .Lxa0
.Lxa0:  mov     w8, wzr
        b       .Lxa1
.Lxa1:  mov     w2, #10
        tbnz    w8, #0, 5f          // taken on the way through all three
        mov     w0, w2
        ret
5:      mov     w0, #-1
        ret
.Lxdisp_b:
        dispatch jtabxb, .Lxb0
.Lxb0:  mov     w8, wzr
        b       .Lxb1
.Lxb1:  mov     w9, w8
        b       .Lxdisp_a
.Lxdisp_c:
        and     w9, w1, #1
        dispatch jtabxc, .Lxc0
.Lxc0:  mov     w8, wzr
        b       .Lxc1
.Lxc1:  mov     w9, w8
        b       .Lxdisp_b
endfunc keep_jump_table_chain

// The same with four jumps whose entry 1 is in the middle of a block of
// the CFG (entry 0 falls into it). Each one found makes the CFG be built
// again (five builds): the jumps are listed with both entries, and the
// first is not taken to go to .Lda0 only. The branch is in a block of
// its own: in the block of .Lda0, VEX would fold it when it lifts the
// block (w8 is 0 there), and no prover would see it.
func keep_jump_table_deep
        mov     w9, wzr
        cmp     w0, #1
        b.eq    .Lddisp_b
        cmp     w0, #2
        b.eq    .Lddisp_c
        cmp     w0, #3
        b.eq    .Lddisp_d
.Lddisp_a:
        dispatch jtabda, .Lda0
.Lda0:  mov     w8, wzr
.Lda1:  mov     w2, #10
        b       .Lda2
.Lda2:  tbnz    w8, #0, 5f          // taken on the way through all four
        mov     w0, w2
        ret
5:      mov     w0, #-1
        ret
.Lddisp_b:
        dispatch jtabdb, .Ldb0
.Ldb0:  mov     w8, wzr
.Ldb1:  mov     w9, w8
        b       .Lddisp_a
.Lddisp_c:
        dispatch jtabdc, .Ldc0
.Ldc0:  mov     w8, wzr
.Ldc1:  mov     w9, w8
        b       .Lddisp_b
.Lddisp_d:
        and     w9, w1, #1
        dispatch jtabdd, .Ldd0
.Ldd0:  mov     w8, wzr
.Ldd1:  mov     w9, w8
        b       .Lddisp_c
endfunc keep_jump_table_deep

// A branch in a case that only the jump leads to, decided by a value set
// before the jump: proven once the jump's targets are listed (never
// taken). Not in case 0: its address is taken, so its state is unknown.
func opaque_in_jump_case
        sub     w9, w0, #1
        cmp     w9, #2
        b.hi    4f
        adrp    x12, jtabo
        add     x12, x12, :lo12:jtabo
        adr     x10, .Locase0
        ldrh    w11, [x12, x9, lsl #1]
        add     x10, x10, x11, lsl #2
        mov     w8, #1
        br      x10
.Locase0:
        mov     w0, #10
        ret
.Locase1:
        tbz     w8, #0, 5f          // never taken
        mov     w0, #20
        ret
.Locase2:
        mov     w0, #30
        ret
4:      mov     w0, wzr
        ret
5:      mov     w0, #-1
        ret
endfunc opaque_in_jump_case

// A tail call through the GOT (as in deregister_tm_clones): it goes to
// the start of a function, here or in another file, not into this code.
// The branch after it is decided by its own code (never taken).
func opaque_after_got_jump
        adrp    x16, :got:jumps_elsewhere
        ldr     x16, [x16, :got_lo12:jumps_elsewhere]
        cbz     x16, 1f
        br      x16
1:      mov     w8, #3
        cmp     w8, #3
        b.ne    2f                  // never taken
        mov     w0, #1
        ret
2:      mov     w0, #2
        ret
endfunc opaque_after_got_jump

// Calls that do not return to the instruction after them (move_returns in
// bcf.py). skip_word reads the word after its call as data and returns
// past it, a way to pass a constant that also hides it from a
// disassembler. A return to an address the prover knows that is not the
// x30 of the function's start (propagate.py) makes the code of the
// callers neither proven nor patched.
func skip_word
        ldr     w0, [x30]
        add     x30, x30, #4
        ret
endfunc skip_word

// The word after the call decodes as `cbnz x19`, never taken (the callee
// keeps x19): patching it into a nop would change the constant skip_word
// returns.
func keep_moved_return
        stp     x29, x30, [sp, #-32]!
        str     x19, [sp, #16]
        mov     x29, sp
        mov     x19, xzr
        bl      skip_word
        cbnz    x19, 1f                 // data
        ldr     x19, [sp, #16]
        ldp     x29, x30, [sp], #32
        ret
1:      mov     w0, wzr
        ldr     x19, [sp, #16]
        ldp     x29, x30, [sp], #32
        ret
endfunc keep_moved_return

// A word of data (jump_refs, exported) holds the address of the code at
// .Lrt, in the middle of the function: code outside the file may jump
// there with anything in w8. angr does not take it for a reference;
// the relocation that writes the word is one (Graph.referenced).
func keep_jump_reloc_target
        mov     w8, #9
        cbz     w0, .Lrt
        add     w0, w0, #1
.Lrt:   cmp     w8, #9
        b.ne    1f
        ret
1:      mov     w0, #-1
        ret
endfunc keep_jump_reloc_target

// A jump whose entry 1 is a literal that ldr reads as data: its words are
// mov w8, #1 and b .Lj2. angr starts no block there even when it is
// given the target (it is data to angr), so the CFG built again gives no
// new target; it is built once more, the last time, and the jump is
// given up (not taken to go to .Lj0 only, where w8 is 0). Given the
// targets, angr merges the jump's block with the code after it (.Lj0),
// and names the jump after the block's last instruction.
func keep_jump_into_literal
        mov     w8, wzr
        ldr     x11, .Ljlit
        and     w9, w0, #1
        adrp    x12, jtabj
        add     x12, x12, :lo12:jtabj
        adr     x10, .Lj0
        ldrh    w13, [x12, x9, lsl #1]
        add     x10, x10, x13, lsl #2
        br      x10
.Lj0:   mov     x1, x11
        b       .Lj2
.Ljlit: .word   0x52800028          // mov w8, #1
        b       .Lj2
.Lj2:   tbnz    w8, #0, 5f          // taken through entry 1
        mov     w0, wzr
        ret
5:      mov     w0, #-1
        ret
endfunc keep_jump_into_literal

        .weak   jumps_elsewhere

        .section .rodata
        .p2align 1
jtab:   .hword  (.Lcase0 - .Lcase0) / 4
        .hword  (.Lcase1 - .Lcase0) / 4
        .hword  (.Lcase2 - .Lcase0) / 4
jtab2:  .hword  (.Lmcase0 - .Lmcase0) / 4
        .hword  (.Lmcase1 - .Lmcase0) / 4
        .hword  (.Lmcase2 - .Lmcase0) / 4
jtabxa: .hword  (.Lxa0 - .Lxa0) / 4
        .hword  (.Lxa1 - .Lxa0) / 4
jtabxb: .hword  (.Lxb0 - .Lxb0) / 4
        .hword  (.Lxb1 - .Lxb0) / 4
jtabxc: .hword  (.Lxc0 - .Lxc0) / 4
        .hword  (.Lxc1 - .Lxc0) / 4
jtabf:  .hword  (.Ljfunc0 - .Ljfunc0) / 4
        .hword  (.Ljfunc1 - .Ljfunc0) / 4
jtabda: .hword  (.Lda0 - .Lda0) / 4
        .hword  (.Lda1 - .Lda0) / 4
jtabdb: .hword  (.Ldb0 - .Ldb0) / 4
        .hword  (.Ldb1 - .Ldb0) / 4
jtabdc: .hword  (.Ldc0 - .Ldc0) / 4
        .hword  (.Ldc1 - .Ldc0) / 4
jtabdd: .hword  (.Ldd0 - .Ldd0) / 4
        .hword  (.Ldd1 - .Ldd0) / 4
jtabj:  .hword  (.Lj0 - .Lj0) / 4
        .hword  (.Ljlit - .Lj0) / 4
jtabo:  .hword  (.Locase0 - .Locase0) / 4
        .hword  (.Locase1 - .Locase0) / 4
        .hword  (.Locase2 - .Locase0) / 4
        .p2align 2
jtabs:  .word   .Lscase0 - .Lsbase

        .data
        .p2align 1
jtabw:  .hword  (.Lwcase0 - .Lwcase0) / 4
        .hword  (.Lwcase1 - .Lwcase0) / 4
        .hword  (.Lwcase0 - .Lwcase0) / 4
jtabb:  .hword  (.Lbcase0 - .Lbcase0) / 4
        .hword  (.Lbcase0 - .Lbcase0) / 4

        .globl  jump_refs
        .p2align 3
jump_refs:
        .quad   .Lrt

        .section .note.GNU-stack, "", %progbits
