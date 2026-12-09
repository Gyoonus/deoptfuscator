// The object that cases/data_exec copies (data.S, EXEC):
// cases/libdata_lib.so; data_lib_x86_64.S is the same for x86-64.

        .section .rodata
        .globl  ext_const
        .type   ext_const, %object
        .p2align 2
ext_const:
        .rept   8
        .word   5
        .endr
        .size   ext_const, 32
