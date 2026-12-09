// The object that cases/x86_64/data_exec copies (data_x86_64.S, EXEC):
// cases/x86_64/libdata_lib.so.

        .section .rodata
        .globl  ext_const
        .type   ext_const, @object
        .p2align 2
ext_const:
        .rept   8
        .long   5
        .endr
        .size   ext_const, 32
