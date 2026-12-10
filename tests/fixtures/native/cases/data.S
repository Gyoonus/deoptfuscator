// Private data (src/deopt/native/private.py), with the assumption
// private_data (DATA): an object in writable data that no relocation
// writes and no exported symbol names is taken to keep the bytes of the
// file when no code of the file writes it and no address in it leaves the
// code (the check of tables of addresses, Check). Without it, the path
// prover still reads what no one writes (jumps.StaticMemory): read-only
// bytes that neither a relocation nor the dynamic linker writes.
//
// Every function reads an object and tests it against what the file
// holds, so its branch is constant if the object keeps that. The
// opaque_data_rodata branch is patched with and without the assumption;
// the other opaque_* only with it (an object with no symbol, as Hikari's
// globals have, one with a local symbol, one in .bss). Each keep_* object
// is not kept, each by one rule (experiments/native_bcf/mutate.py), so no
// keep_* branch is patched (tests/test_native.py):
//
// - keep_data_store: set_store writes two of its bytes at an address
//   known (Check.run, store: any byte of the object, not only a slot);
//   without the assumption, it is in writable memory.
// - keep_data_index: set_index writes it at an offset not known.
// - keep_data_passed: pass_data passes its address to a call.
// - keep_data_reloc: a relocation writes it (the address of a symbol).
// - keep_data_exported: its symbol is exported (protected: the code
//   refers to it at its address, and another file may write it).
// - keep_data_pltgot: the second word at DT_PLTGOT, which the dynamic
//   linker writes for lazy binding (jumps.runtime_written).
// - keep_data_dynamic: the pointer of the DT_INIT_ARRAY entry of the
//   dynamic section, to which glibc's dynamic linker adds the load
//   address: not constant even without the assumption, although cle shows
//   the dynamic section read-only (it is in PT_GNU_RELRO).
//
// keep_data_stale_load reads a kept object, dat_jtab, on one way into a
// block, and the jump after it is not listed: a rule of the propagation
// (a load's address is that of its latest execution), which only a load
// of bytes that the program may write shows (the load of a read-only one
// gives the one symbol of its bytes: jumps.StaticMemory.fixed).
//
// With -DEXEC (cases/data_exec, an executable linked where it runs,
// against cases/libdata_lib.so): no object is a candidate, as the code
// may make an address from any number (Check sees no address in an
// absolute one); keep_data_copy reads 16 bytes into an object the file
// copies from libdata_lib.so (R_AARCH64_COPY of 32 bytes, in .bss.rel.ro:
// 0 in the file, 5 where it runs).
//
// Built into cases/libdata.so; data_x86_64.S has the cases for x86-64.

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

        .macro address sym
        adrp    x8, \sym
        add     x8, x8, :lo12:\sym
        .endm

// 0 if the 4 bytes at x8 hold 5, else -1.
        .macro is5
        ldr     w9, [x8]
        cmp     w9, #5
        b.ne    1f
        mov     w0, #0
        ret
1:      mov     w0, #-1
        ret
        .endm

// 0 if x9 is 0, else -1.
        .macro is0
        cbnz    x9, 1f
        mov     w0, #0
        ret
1:      mov     w0, #-1
        ret
        .endm

func opaque_data_rodata
        address dat_rodata
        is5
endfunc opaque_data_rodata

func opaque_data_private
        address .Lprivate
        is5
endfunc opaque_data_private

func opaque_data_local
        address dat_local
        is5
endfunc opaque_data_local

func opaque_data_bss
        address dat_bss
        ldr     w9, [x8]
        is0
endfunc opaque_data_bss

func keep_data_store
        address dat_store
        is5
endfunc keep_data_store

func set_store
        address dat_store
        strh    w0, [x8, #2]
        ret
endfunc set_store

func keep_data_index
        address dat_index
        is5
endfunc keep_data_index

func set_index
        address dat_index
        str     w1, [x8, x0, lsl #2]
        ret
endfunc set_index

func keep_data_reloc
        address dat_reloc
        ldr     x9, [x8]
        is0
endfunc keep_data_reloc

func keep_data_exported
        address dat_exported
        is5
endfunc keep_data_exported

#ifdef EXEC
func keep_data_copy
        address ext_const
        ldr     w9, [x8, #16]
        cmp     w9, #5
        b.ne    1f
        mov     w0, #0
        ret
1:      mov     w0, #-1
        ret
endfunc keep_data_copy
#else
func keep_data_passed
        address dat_passed
        is5
endfunc keep_data_passed

func pass_data
        stp     x29, x30, [sp, #-16]!
        address dat_passed
        mov     x0, x8
        bl      ext
        ldp     x29, x30, [sp], #16
        ret
endfunc pass_data

// GOT[1] of .got.plt, which starts where .data ends (data_end; the test
// checks that it is DT_PLTGOT): the link map, with lazy binding.
func keep_data_pltgot
        address data_end
        ldr     x9, [x8, #8]
        is0
endfunc keep_data_pltgot

// The d_ptr of the DT_INIT_ARRAY entry of the dynamic section (index
// DYN_INIT_ARRAY, which tests/test_native.py checks): the dynamic
// linker adds the load address to it. As the file has it, it is the
// offset of .init_array.
#define DYN_INIT_ARRAY 13
func keep_data_dynamic
        address _DYNAMIC
        ldr     x9, [x8, #16 * DYN_INIT_ARRAY + 8]
        address init_entry
        adrp    x10, __ehdr_start
        add     x10, x10, :lo12:__ehdr_start
        sub     x8, x8, x10
        cmp     x9, x8
        b.ne    1f
        mov     w0, #0
        ret
1:      mov     w0, #-1
        ret
endfunc keep_data_dynamic

// The offset the jump adds is loaded in a block that two ways enter: from
// dat_jtab on the shorter way, which the propagation runs first, and from
// an argument on the other (keep_jump_stale_load in jumps.S, whose table
// is read-only, so that the load there gives the one symbol of its
// bytes). The load's symbol names its latest execution, whose address is
// not constant: the address of the first one must not stay with it, or
// the jump would be listed with the one target the table gives (with the
// assumption, which keeps dat_jtab). It is given up. x10 is cleared
// before the jump, which code outside the file may read at: the table's
// address does not leave the code.
func keep_data_stale_load
        cbz     w1, 2f
        address dat_jtab
        mov     x10, x8
        b       3f
2:      mov     x10, x2
        b       4f
4:      b       5f
5:      nop
3:      ldrsw   x8, [x10]
        b       6f
6:      adr     x9, .Ldbase
        add     x8, x9, x8
        mov     w0, #1
        mov     x10, xzr
        br      x8
.Ldcase0:
        cmp     w0, #1
        b.ne    .Ldbase             // taken if the jump lands elsewhere
        ret
.Ldbase:
        mov     w0, #-1
        ret
endfunc keep_data_stale_load

        .section .init_array, "aw"
        .p2align 3
init_entry:
        .xword  opaque_data_rodata
        .text
#endif

        .section .rodata
        .p2align 2
        .type   dat_rodata, %object
dat_rodata:
        .word   5
        .size   dat_rodata, 4

        .data
        .p2align 3
// A slot the dynamic linker fills with its own address (as crt's
// __dso_handle), named, with no size.
reloc_before:
        .xword  reloc_before
// Private data (LLVM's private linkage, as Hikari's globals): no symbol.
.Lprivate:
        .word   5
        .word   0
        .type   dat_local, %object
dat_local:
        .word   5
        .size   dat_local, 4
#ifndef EXEC
        .type   dat_jtab, %object
dat_jtab:
        .word   .Ldcase0 - .Ldbase
        .word   0
        .size   dat_jtab, 8
#endif
        .type   dat_store, %object
dat_store:
        .word   5
        .size   dat_store, 4
        .type   dat_passed, %object
dat_passed:
        .word   5
        .size   dat_passed, 4
        .p2align 3
        .type   dat_reloc, %object
dat_reloc:
        .xword  keep_data_reloc
        .size   dat_reloc, 8
// An address in dat_index with an offset not known may be one just past
// dat_pad, and reach it.
        .type   dat_pad, %object
dat_pad:
        .word   0
        .size   dat_pad, 4
        .type   dat_index, %object
dat_index:
        .word   5
        .word   5
        .size   dat_index, 8
        .globl  dat_exported
        .protected dat_exported
        .type   dat_exported, %object
dat_exported:
        .word   5
        .size   dat_exported, 4
        .p2align 3
data_end:

        .bss
        .p2align 2
        .type   dat_bss, %object
dat_bss:
        .zero   4
        .size   dat_bss, 4
