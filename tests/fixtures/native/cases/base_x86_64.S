// The cases of base.S for x86-64 (same names, same rules). Built into
// cases/x86_64/libbase.so, with abs_code at 0x20000.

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

// The address of the function is below 1 MiB at 0, not where the loader
// usually puts it.
func keep_addr_cmp
        lea     rax, [rip + .Lcmp]
.Lcmp:  cmp     rax, 0x100000
        jae     1f
        mov     eax, 1
        ret
1:      mov     eax, 2
        ret
endfunc keep_addr_cmp

        .section abs_code, "ax", @progbits
.Labs:                              // at 0x20000

// A jump to the constant that is the address at 0 of .Ljt, which arrives
// with eax = 1. The constant is made in two steps: angr takes an
// immediate that is the address of code for the start of a function,
// and nothing would be proven there even with the jump taken to go to
// .Ljt (mutate.py, jump-folded-direct).
func keep_addr_jump
        mov     r8d, 0x20000
        .att_syntax                 // (intel takes no label difference)
        addl    $(.Ljt - .Labs), %r8d
        .intel_syntax noprefix
        mov     eax, 1
        jmp     r8
        ud2                         // (angr's block would go on into .Ljt)
.Ljt:   cmp     eax, 1
        jne     1f                  // taken if the jump lands elsewhere
        ret
1:      mov     eax, -1
        ret
endfunc keep_addr_jump

// An offset loaded from the constant that is the address at 0 of .Llt:
// the jump goes to .Lld0, which arrives with eax = 1, only if the file is
// there.
func keep_addr_load
        .att_syntax                 // an absolute address, not rip's
        movslq  0x20000 + (.Llt - .Labs), %r10
        .intel_syntax noprefix
        lea     r11, [rip + .Llbase]
        add     r10, r11
        mov     eax, 1
        jmp     r10
.Lld0:  cmp     eax, 1
        jne     .Llbase             // taken if the jump lands elsewhere
        ret
.Llbase:
        mov     eax, -1
        ret
        .p2align 2
.Llt:   .long   .Lld0 - .Llbase
endfunc keep_addr_load

        .section .note.GNU-stack, "", @progbits
