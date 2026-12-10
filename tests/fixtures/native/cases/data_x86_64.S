// The cases of data.S for x86-64 (same names, same rules, same builds:
// cases/x86_64/libdata.so, and cases/x86_64/data_exec with -DEXEC).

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

// 0 if the 4 bytes at rax hold 5, else -1.
        .macro is5
        mov     ecx, dword ptr [rax]
        cmp     ecx, 5
        jne     1f
        xor     eax, eax
        ret
1:      mov     eax, -1
        ret
        .endm

// 0 if rcx is 0, else -1.
        .macro is0
        test    rcx, rcx
        jne     1f
        xor     eax, eax
        ret
1:      mov     eax, -1
        ret
        .endm

func opaque_data_rodata
        lea     rax, [rip + dat_rodata]
        is5
endfunc opaque_data_rodata

func opaque_data_private
        lea     rax, [rip + .Lprivate]
        is5
endfunc opaque_data_private

func opaque_data_local
        lea     rax, [rip + dat_local]
        is5
endfunc opaque_data_local

func opaque_data_bss
        mov     ecx, dword ptr [rip + dat_bss]
        is0
endfunc opaque_data_bss

func keep_data_store
        lea     rax, [rip + dat_store]
        is5
endfunc keep_data_store

func set_store
        mov     word ptr [rip + dat_store + 2], di
        ret
endfunc set_store

func keep_data_index
        lea     rax, [rip + dat_index]
        is5
endfunc keep_data_index

func set_index
        lea     rax, [rip + dat_index]
        mov     dword ptr [rax + rdi * 4], esi
        ret
endfunc set_index

func keep_data_reloc
        mov     rcx, qword ptr [rip + dat_reloc]
        is0
endfunc keep_data_reloc

func keep_data_exported
        lea     rax, [rip + dat_exported]
        is5
endfunc keep_data_exported

#ifdef EXEC
// 16 bytes into ext_const, an object of libdata_lib.so that this file,
// linked where it runs, copies (R_X86_64_COPY of 32 bytes): 5 where it
// runs, 0 in the file.
func keep_data_copy
        mov     ecx, dword ptr [ext_const + 16]
        cmp     ecx, 5
        jne     1f
        xor     eax, eax
        ret
1:      mov     eax, -1
        ret
endfunc keep_data_copy
#else
func keep_data_passed
        lea     rax, [rip + dat_passed]
        is5
endfunc keep_data_passed

func pass_data
        push    rax
        lea     rdi, [rip + dat_passed]
        call    ext@PLT
        pop     rcx
        ret
endfunc pass_data

// GOT[1] (_GLOBAL_OFFSET_TABLE_ is DT_PLTGOT here): the link map, with
// lazy binding.
func keep_data_pltgot
        mov     rcx, qword ptr [rip + _GLOBAL_OFFSET_TABLE_ + 8]
        is0
endfunc keep_data_pltgot

// The d_ptr of the DT_INIT_ARRAY entry of the dynamic section (index
// DYN_INIT_ARRAY, which tests/test_native.py checks): the dynamic
// linker adds the load address to it. As the file has it, it is the
// offset of .init_array.
#define DYN_INIT_ARRAY 13
func keep_data_dynamic
        lea     rax, [rip + _DYNAMIC]
        mov     rdx, qword ptr [rax + 16 * DYN_INIT_ARRAY + 8]
        lea     rcx, [rip + init_entry]
        lea     r8, [rip + __ehdr_start]
        sub     rcx, r8
        cmp     rdx, rcx
        jne     1f
        xor     eax, eax
        ret
1:      mov     eax, -1
        ret
endfunc keep_data_dynamic

// The offset the jump adds is loaded in a block that two ways enter: from
// dat_jtab on the shorter way, which the propagation runs first, and from
// an argument on the other (keep_jump_stale_load in jumps_x86_64.S, whose
// table is read-only, so that the load there gives the one symbol of its
// bytes). The load's symbol names its latest execution, whose address is
// not constant: the address of the first one must not stay with it, or
// the jump would be listed with the one target the table gives (with the
// assumption, which keeps dat_jtab). It is given up. r10 is cleared
// before the jump, which code outside the file may read at: the table's
// address does not leave the code.
func keep_data_stale_load
        test    esi, esi
        je      2f
        lea     r10, [rip + dat_jtab]
        jmp     3f
2:      mov     r10, rdx
        jmp     4f
4:      jmp     5f
5:      nop
3:      movsxd  r8, dword ptr [r10]
        jmp     6f
6:      lea     r9, [rip + .Ldbase]
        add     r8, r9
        mov     eax, 1
        xor     r10d, r10d
        jmp     r8
.Ldcase0:
        cmp     eax, 1
        jne     .Ldbase             // taken if the jump lands elsewhere
        ret
.Ldbase:
        mov     eax, -1
        ret
endfunc keep_data_stale_load

        .section .init_array, "aw"
        .p2align 3
init_entry:
        .quad   opaque_data_rodata
        .text
#endif

        .section .rodata
        .p2align 2
        .type   dat_rodata, @object
dat_rodata:
        .long   5
        .size   dat_rodata, 4

        .data
        .p2align 3
// A slot the dynamic linker fills with its own address (as crt's
// __dso_handle), named, with no size.
reloc_before:
        .quad   reloc_before
// Private data (LLVM's private linkage, as Hikari's globals): no symbol.
.Lprivate:
        .long   5
        .long   0
        .type   dat_local, @object
dat_local:
        .long   5
        .size   dat_local, 4
#ifndef EXEC
        .type   dat_jtab, @object
dat_jtab:
        .long   .Ldcase0 - .Ldbase
        .long   0
        .size   dat_jtab, 8
#endif
        .type   dat_store, @object
dat_store:
        .long   5
        .size   dat_store, 4
        .type   dat_passed, @object
dat_passed:
        .long   5
        .size   dat_passed, 4
        .p2align 3
        .type   dat_reloc, @object
dat_reloc:
        .quad   keep_data_reloc
        .size   dat_reloc, 8
// An address in dat_index with an offset not known may be one just past
// dat_pad, and reach it.
        .type   dat_pad, @object
dat_pad:
        .long   0
        .size   dat_pad, 4
        .type   dat_index, @object
dat_index:
        .long   5
        .long   5
        .size   dat_index, 8
        .globl  dat_exported
        .protected dat_exported
        .type   dat_exported, @object
dat_exported:
        .long   5
        .size   dat_exported, 4

        .bss
        .p2align 2
        .type   dat_bss, @object
dat_bss:
        .zero   4
        .size   dat_bss, 4
