// Addresses where the code runs (src/deopt/native/common.py, load_base).
// A shared library is loaded where the loader puts it, but analysed at
// address 0: an address made from the code's own (adr, adrp; lea rip on
// x86-64) is the load address, unknown, plus the address at 0, and a
// constant is an absolute address, not one in the file. A branch on how
// such an address compares with a constant, a jump to a constant, and a
// load from a constant are known only where the file is loaded at 0.
//
// No branch of a keep_* function may be patched (tests/test_native.py);
// each one is patched when the file is taken to be loaded at 0
// (experiments/native_bcf/mutate.py, base-zero).
//
// keep_addr_jump and keep_addr_load are in abs_code, which the build
// puts at 0x20000 (scripts/make_native_fixtures.sh): the constants they
// use are the addresses at 0 of code and data there. Built into
// cases/libbase.so; base_x86_64.S has the cases for x86-64.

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

// The address of the function is below 1 MiB at 0, not where the loader
// usually puts it.
func keep_addr_cmp
        adr     x9, .
        mov     x10, #0x100000
        cmp     x9, x10
        b.hs    1f
        mov     w0, #1
        ret
1:      mov     w0, #2
        ret
endfunc keep_addr_cmp

        .section abs_code, "ax", %progbits
        .balign 4
        // The assembler takes no label into a mov's immediate: the
        // offsets into this section (at 0x20000) are written out, and .org
        // checks them (it cannot go back).
        .macro absfunc name
        .globl \name
        .type \name, %function
\name:
        .endm

// A jump to the constant that is the address at 0 of .Ljt, which arrives
// with w0 = 1.
absfunc keep_addr_jump
        b       2f
        .org    4
.Ljt:   cmp     w0, #1
        b.ne    1f                  // taken if the jump lands elsewhere
        ret
1:      mov     w0, #-1
        ret
2:      movz    x8, #2, lsl #16
        movk    x8, #4              // .Ljt
        mov     w0, #1
        br      x8
endfunc keep_addr_jump

// An offset loaded from the constant that is the address at 0 of .Llt:
// the jump goes to .Lld0, which arrives with w0 = 1, only if the file is
// there.
        .org    40
absfunc keep_addr_load
        b       2f
        .org    44
.Llt:   .word   .Lld0 - .Llbase
.Lld0:  cmp     w0, #1
        b.ne    .Llbase             // taken if the jump lands elsewhere
        ret
.Llbase:
        mov     w0, #-1
        ret
2:      movz    x9, #2, lsl #16
        movk    x9, #44             // .Llt
        ldrsw   x10, [x9]
        adr     x11, .Llbase
        add     x10, x11, x10
        mov     w0, #1
        br      x10
endfunc keep_addr_load

        .section .note.GNU-stack, "", %progbits
