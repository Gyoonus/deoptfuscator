// Indirect jumps that angr does not resolve (src/deopt/native/bcf.py,
// Graph): such a jump may go to any instruction of its function, so no
// branch there is proven. Each keep_* function has a branch that is
// constant on the ways in that angr sees, but not on the way through the
// jump: it must be kept (tests/test_native.py). The opaque_* function,
// after them, has a branch that its own code decides: the functions with
// the jumps must not stop it being patched (never taken).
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
// case, in units of 4 bytes. angr does not resolve it, and makes the code
// at the first case (whose address adr takes) a function of its own, to
// which the cases after it belong. Case 2 enters the shared tail with
// w8 = 1, the others with w8 = 0.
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

// Decided by its own code.
func opaque_after_jumps
        mov     w8, #3
        cmp     w8, #3
        b.ne    1f                  // never taken
        mov     w0, #1
        ret
1:      mov     w0, #2
        ret
endfunc opaque_after_jumps

        .section .rodata
        .p2align 1
jtab:   .hword  (.Lcase0 - .Lcase0) / 4
        .hword  (.Lcase1 - .Lcase0) / 4
        .hword  (.Lcase2 - .Lcase0) / 4
jtab2:  .hword  (.Lmcase0 - .Lmcase0) / 4
        .hword  (.Lmcase1 - .Lmcase0) / 4
        .hword  (.Lmcase2 - .Lmcase0) / 4

        .section .note.GNU-stack, "", %progbits
