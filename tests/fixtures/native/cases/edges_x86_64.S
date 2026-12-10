// The cases of edges.S for x86-64: exits that no execution takes, and
// sets of values (src/deopt/native/propagate.py). See edges.S.
//
// Built into cases/x86_64/libedges.so.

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

func opaque_edges_loop
        mov     ecx, 1
1:      mov     [rsi], ecx
        cmp     ecx, 1
        jne     2f              // never taken: only 2f sets ecx to 2
        mov     eax, 3
        ret
2:      mov     ecx, 2
        jmp     1b
endfunc opaque_edges_loop

func keep_edges_late
        mov     ecx, 1
        mov     edx, edi
1:      cmp     ecx, 1
        jne     3f              // taken after 2f
        test    edx, edx
        jz      2f              // edi: either way
        mov     eax, 3
        ret
2:      lea     ecx, [rdx + 2]
        jmp     1b
3:      mov     eax, 4
        ret
endfunc keep_edges_late

func keep_edges_same_target
        test    edi, edi
        jz      3f
        mov     ecx, edi
        mov     edx, 1
        cmp     edx, 2
        je      1f              // never taken, and goes on to 1 anyway
1:      mov     [rsi], ecx
        cmp     ecx, 5
        je      2f              // edi or 5
        mov     eax, 1
        ret
2:      xor     eax, eax
        ret
3:      mov     ecx, 5
        jmp     1b
endfunc keep_edges_same_target

func opaque_set_loop
        mov     ecx, 1
1:      mov     [rsi], ecx
        cmp     ecx, 3
        je      3f              // never taken: ecx is 1 or 2
        mov     eax, [rsi + 4]
        test    eax, eax
        jz      2f
        xor     ecx, 3          // 1 to 2, 2 to 1
        jmp     1b
2:      mov     eax, 3
        ret
3:      mov     eax, 4
        ret
endfunc opaque_set_loop

func keep_set_union
        mov     ecx, 1
        test    edi, edi
        jz      1f
        mov     ecx, 2
1:      mov     [rsi], ecx
        cmp     ecx, 1
        je      2f              // ecx is 1 or 2
        mov     eax, 3
        ret
2:      mov     eax, 4
        ret
endfunc keep_set_union

func keep_set_bound
        xor     ecx, ecx
1:      mov     [rsi], ecx
        cmp     ecx, 18
        jne     2f              // not taken in the 19th round
        mov     [rsi + 4], edi
2:      inc     ecx
        cmp     ecx, 20
        jb      1b
        mov     eax, 3
        ret
endfunc keep_set_bound

func keep_set_unknown
        mov     ecx, 1
        test    edi, edi
        jnz     2f
1:      mov     [rsi], ecx
        cmp     ecx, 1
        je      3f              // ecx is 1, or what rsi points to
        mov     eax, 3
        ret
2:      mov     ecx, [rsi + 4]
        jmp     1b
3:      mov     eax, 4
        ret
endfunc keep_set_unknown

func keep_set_both_exits
        mov     ecx, 1
        test    edi, edi
        jz      1f
        mov     ecx, 2
1:      mov     [rsi], ecx
        cmp     ecx, 2
        je      2f              // to the next instruction
2:      mov     [rsi + 4], ecx
        cmp     ecx, 1
        je      3f              // ecx is 1 or 2
        mov     eax, 3
        ret
3:      mov     eax, 4
        ret
endfunc keep_set_both_exits

func keep_set_flags
        mov     ecx, 5
        test    edi, edi
        jz      1f
        cmp     ecx, 3          // ZF clear
        jmp     2f
1:      and     ecx, 0          // ZF set
        jmp     2f
2:      mov     [rsi], edi
        je      3f              // ZF from either way
        mov     eax, 3
        ret
3:      mov     eax, 4
        ret
endfunc keep_set_flags

// The *_rom_* cases: bytes the program cannot write hold one value while
// the code runs, so two loads of them read the same (see edges.S).
func opaque_rom_same
        mov     rax, [rip + ext_data@GOTPCREL]
        mov     [rsi], eax
        mov     rcx, [rip + ext_data@GOTPCREL]
        cmp     rax, rcx
        jne     1f              // never taken
        mov     eax, 3
        ret
1:      mov     eax, 4
        ret
endfunc opaque_rom_same

// Two slots of the GOT: two symbols may be one object.
func keep_rom_other
        mov     rax, [rip + ext_data@GOTPCREL]
        mov     [rsi], eax
        mov     rcx, [rip + ext_other@GOTPCREL]
        cmp     rax, rcx
        jne     1f
        mov     eax, 3
        ret
1:      mov     eax, 4
        ret
endfunc keep_rom_other

// A pointer in data the program may write (another thread, between the
// two loads).
func keep_rom_writable
        mov     rax, [rip + rom_pointer]
        mov     [rsi], eax
        mov     rcx, [rip + rom_pointer]
        cmp     rax, rcx
        jne     1f
        mov     eax, 3
        ret
1:      mov     eax, 4
        ret
endfunc keep_rom_writable

        .data
        .p2align 3
rom_pointer:
        .quad   ext_data
