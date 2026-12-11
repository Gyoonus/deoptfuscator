// The cases of counters.S for x86-64 (same names, same rules; built into
// cases/x86_64/libcounters.so). Some counters are changed by one
// instruction that loads, computes and stores (add, and, inc to memory).
// No address of a counter is left in rax or rdx at a return: it would
// leave the code (private.py), and the counter would not be kept.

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

// 0 if the bits \mask of ecx are 0, else -1.
        .macro clear mask
        test    ecx, \mask
        jnz     1f
        xor     eax, eax
        ret
1:      mov     eax, -1
        ret
        .endm

func opaque_counter_even
        mov     ecx, dword ptr [rip + cnt_even]
        clear   1
endfunc opaque_counter_even

func keep_counter_high
        mov     ecx, dword ptr [rip + cnt_even]
        clear   2
endfunc keep_counter_high

func keep_counter_twice
        mov     ecx, dword ptr [rip + cnt_even]
        mov     edx, dword ptr [rip + cnt_even]
        cmp     ecx, edx
        jne     1f
        xor     eax, eax
        ret
1:      mov     eax, -1
        ret
endfunc keep_counter_twice

func bump_even
        add     dword ptr [rip + cnt_even], 2
        ret
endfunc bump_even

// cnt_b is odd: its first bit is 1, so the junk is the side with it 0.
func opaque_counter_chain
        mov     ecx, dword ptr [rip + cnt_b]
        test    ecx, 1
        jz      1f
        xor     eax, eax
        ret
1:      mov     eax, -1
        ret
endfunc opaque_counter_chain

func update_b
        mov     ecx, dword ptr [rip + cnt_a]
        add     ecx, 15
        and     ecx, 127
        mov     dword ptr [rip + cnt_b], ecx
        ret
endfunc update_b

func update_a
        mov     ecx, dword ptr [rip + cnt_b]
        add     ecx, ecx
        mov     dword ptr [rip + cnt_a], ecx
        ret
endfunc update_a

func opaque_counter_low
        lea     rax, [rip + cnt_pair]
        mov     ecx, dword ptr [rax]
        clear   1
endfunc opaque_counter_low

func keep_counter_wide
        lea     rax, [rip + cnt_pair]
        mov     ecx, dword ptr [rax + 4]
        clear   1
endfunc keep_counter_wide

func bump_pair
        lea     rsi, [rip + cnt_pair]
        mov     rcx, qword ptr [rsi]
        movabs  rdx, 0x100000000
        add     rcx, rdx
        mov     qword ptr [rsi], rcx
        ret
endfunc bump_pair

func opaque_counter_byte
        mov     ecx, dword ptr [rip + cnt_byte]
        clear   1
endfunc opaque_counter_byte

func set_byte
        mov     byte ptr [rip + cnt_byte + 1], dil
        ret
endfunc set_byte

func keep_counter_odd
        mov     ecx, dword ptr [rip + cnt_odd]
        clear   1
endfunc keep_counter_odd

func bump_odd
        lea     rsi, [rip + cnt_odd]
        inc     dword ptr [rsi]
        ret
endfunc bump_odd

func keep_counter_unknown
        mov     ecx, dword ptr [rip + cnt_arg]
        clear   1
endfunc keep_counter_unknown

func set_arg
        mov     dword ptr [rip + cnt_arg], edi
        ret
endfunc set_arg

func keep_counter_chain
        mov     ecx, dword ptr [rip + cnt_c]
        clear   1
endfunc keep_counter_chain

func set_c
        mov     ecx, dword ptr [rip + cnt_d]
        mov     dword ptr [rip + cnt_c], ecx
        ret
endfunc set_c

func set_d
        add     dword ptr [rip + cnt_d], 1
        ret
endfunc set_d

// cnt_init is 1 in the file: kept, its first bit would make the side
// with it 0 the junk.
func keep_counter_init
        mov     ecx, dword ptr [rip + cnt_init]
        test    ecx, 1
        jz      1f
        xor     eax, eax
        ret
1:      mov     eax, -1
        ret
endfunc keep_counter_init

func clear_init
        and     dword ptr [rip + cnt_init], -2
        ret
endfunc clear_init

func keep_counter_exported
        mov     ecx, dword ptr [rip + cnt_from]
        clear   1
endfunc keep_counter_exported

func set_from
        mov     ecx, dword ptr [rip + counter_src]
        mov     dword ptr [rip + cnt_from], ecx
        ret
endfunc set_from

        .data
        .p2align 3
        .type   cnt_even, @object
cnt_even:
        .long   4
        .size   cnt_even, 4
        .type   cnt_a, @object
cnt_a:
        .long   0
        .size   cnt_a, 4
        .type   cnt_b, @object
cnt_b:
        .long   1
        .size   cnt_b, 4
        .type   cnt_byte, @object
cnt_byte:
        .long   4
        .size   cnt_byte, 4
        .p2align 3
        .type   cnt_pair, @object
cnt_pair:
        .quad   0
        .size   cnt_pair, 8
        .type   cnt_odd, @object
cnt_odd:
        .long   4
        .size   cnt_odd, 4
        .type   cnt_arg, @object
cnt_arg:
        .long   4
        .size   cnt_arg, 4
        .type   cnt_c, @object
cnt_c:
        .long   0
        .size   cnt_c, 4
        .type   cnt_d, @object
cnt_d:
        .long   0
        .size   cnt_d, 4
        .type   cnt_init, @object
cnt_init:
        .long   1
        .size   cnt_init, 4
        .type   cnt_from, @object
cnt_from:
        .long   0
        .size   cnt_from, 4
        .globl  counter_src
        .protected counter_src
        .type   counter_src, @object
counter_src:
        .long   0
        .size   counter_src, 4
