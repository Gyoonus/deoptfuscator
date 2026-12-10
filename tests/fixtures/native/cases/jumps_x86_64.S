// The cases of jumps.S for x86-64 (same names, same rules). Built into
// cases/x86_64/libjumps.so.
//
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
// angr resolves some of these tables on x86-64, from the ways in it
// looks at; its targets are not relied on.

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

// A table of 16-bit offsets from the first case. Case 2 enters the shared
// tail with r8d = 1, the others with r8d = 0.
func keep_jump_table_split
        lea     r9d, [rdi - 1]
        cmp     r9d, 2
        ja      4f
        lea     r10, [rip + .Lcase0]
        lea     r11, [rip + jtab]
        movzx   eax, word ptr [r11 + r9 * 2]
        add     r10, rax
        mov     r8d, 1
        jmp     r10
.Lcase0:
        xor     r8d, r8d
        mov     esi, 10
        jmp     .Lcase2
.Lcase1:
        xor     r8d, r8d
        mov     esi, 20
.Lcase2:
        add     esi, 1
        test    r8d, 1
        jnz     5f                  // taken in case 2
        mov     eax, esi
        ret
4:      xor     eax, eax
        ret
5:      mov     eax, -1
        ret
endfunc keep_jump_table_split

// The same with the way in through the jump in the middle of a block:
// case 2 lands on the test, after the instructions that give r8d = 0 to
// the other cases (esi * ~esi is even; written so that angr does not fold
// it). The jump of case 0 goes past the test to the return of 10,
// and the block of case 1, which falls into it, becomes a jump to the
// return of 20 (rewrite_fork); a later pass then proves the jnz, which
// only case 2 reaches (checked by hand in tests/test_native.py, THREADS
// and LATER_BRANCHES).
func keep_jump_mid_block
        lea     r9d, [rdi - 1]
        cmp     r9d, 2
        ja      4f
        lea     r10, [rip + .Lmcase0]
        lea     r11, [rip + jtab2]
        movzx   eax, word ptr [r11 + r9 * 2]
        add     r10, rax
        mov     r8d, 1
        jmp     r10
.Lmcase0:
        mov     esi, 10
        jmp     .Lmjoin
.Lmcase1:
        mov     esi, 20
.Lmjoin:
        mov     ecx, esi
        not     ecx
        imul    ecx, esi
        and     ecx, 1
        mov     r8d, ecx
.Lmcase2:
        test    r8d, 1
        jnz     5f                  // taken in case 2
        mov     eax, esi
        ret
4:      xor     eax, eax
        ret
5:      mov     eax, -1
        ret
endfunc keep_jump_mid_block

// Decided by its own code: the function before it, whose jump is given
// up, must not stop it being patched (never taken).
func opaque_after_jumps
        mov     ecx, 3
        cmp     ecx, 3
        jne     1f                  // never taken
        mov     eax, 1
        ret
1:      mov     eax, 2
        ret
endfunc opaque_after_jumps

// The table is in .data. Its entries in the file lead to cases 0 and 1
// only, which give r8d = 0 to the shared tail, but the program may change
// them: nothing is known about where the jump goes.
func keep_jump_table_writable
        lea     r9d, [rdi - 1]
        cmp     r9d, 2
        ja      4f
        lea     r10, [rip + .Lwcase0]
        lea     r11, [rip + jtabw]
        movzx   eax, word ptr [r11 + r9 * 2]
        add     r10, rax
        mov     r8d, 1
        jmp     r10
.Lwcase0:
        xor     r8d, r8d
        mov     esi, 10
        jmp     .Lwcase2
.Lwcase1:
        xor     r8d, r8d
        mov     esi, 20
.Lwcase2:
        add     esi, 1
        test    r8d, 1
        jnz     5f                  // taken if an entry is changed to 2
        mov     eax, esi
        ret
4:      xor     eax, eax
        ret
5:      mov     eax, -1
        ret
endfunc keep_jump_table_writable

// The same table: the jump is given up, and may land in the middle of
// the block at .Lbcase0, which decides its branch by itself, with the
// flags of an input.
func keep_jump_into_block
        mov     r9d, edi
        and     r9d, 1
        lea     r10, [rip + .Lbcase0]
        lea     r11, [rip + jtabb]
        movzx   eax, word ptr [r11 + r9 * 2]
        add     r10, rax
        cmp     esi, 7
        jmp     r10
.Lbcase0:
        mov     ecx, 3
        cmp     ecx, 3
.Lbmid: jne     5f                  // taken if the jump lands on it
        mov     eax, 1
        ret
5:      mov     eax, -1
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
        test    esi, esi
        je      2f
        lea     r10, [rip + jtabs]
        jmp     3f
2:      mov     r10, rdx
        jmp     4f
4:      jmp     5f
5:      nop
3:      movsxd  r8, dword ptr [r10]
        jmp     6f
6:      lea     r9, [rip + .Lsbase]
        add     r8, r9
        mov     eax, 1
        jmp     r8
.Lscase0:
        cmp     eax, 1
        jne     .Lsbase             // taken if the jump lands elsewhere
        ret
.Lsbase:
        mov     eax, -1
        ret
endfunc keep_jump_stale_load

// A table of functions. The second one is entered from the jump with
// r8d = 1, and from its callers with any value: a function symbol is a
// function, not a case of the table.
func jump_to_functions
        mov     r9d, edi
        and     r9d, 1
        lea     r10, [rip + .Ljfunc0]
        lea     r11, [rip + jtabf]
        movzx   eax, word ptr [r11 + r9 * 2]
        add     r10, rax
        mov     r8d, 1
        jmp     r10
endfunc jump_to_functions

func jump_function_0
.Ljfunc0:
        xor     eax, eax
        ret
endfunc jump_function_0

func keep_jump_function_entry
.Ljfunc1:
        test    r8d, 1
        jz      5f                  // taken if a caller has r8d even
        mov     eax, 1
        ret
5:      mov     eax, -1
        ret
endfunc keep_jump_function_entry

// The jump of the chains below: r9 is the index, and the case arrives
// with r8d = 1.
        .macro dispatch table, first
        lea     r10, [rip + \first]
        lea     r11, [rip + \table]
        movzx   eax, word ptr [r11 + r9 * 2]
        add     r10, rax
        mov     r8d, 1
        jmp     r10
        .endm

// Three jumps, each with an entry 1 that only the jump after it (at a
// higher address) leads to: r9, the index, is 1 only on the way in
// through entry 1 of that jump, which arrives with r8d = 1. The third
// one's index is an input. The ways in found for one jump change where
// the one before it goes, so the jumps have to be checked again until
// nothing is added: after one check of each, the first jump still seems
// to go to .Lxa0 only, where r8d = 0.
func keep_jump_table_chain
        xor     r9d, r9d
        cmp     edi, 1
        je      .Lxdisp_b
        cmp     edi, 2
        je      .Lxdisp_c
.Lxdisp_a:
        dispatch jtabxa, .Lxa0
.Lxa0:  xor     r8d, r8d
        jmp     .Lxa1
.Lxa1:  mov     edx, 10
        test    r8d, 1
        jnz     5f                  // taken on the way through all three
        mov     eax, edx
        ret
5:      mov     eax, -1
        ret
.Lxdisp_b:
        dispatch jtabxb, .Lxb0
.Lxb0:  xor     r8d, r8d
        jmp     .Lxb1
.Lxb1:  mov     r9d, r8d
        jmp     .Lxdisp_a
.Lxdisp_c:
        mov     r9d, esi
        and     r9d, 1
        dispatch jtabxc, .Lxc0
.Lxc0:  xor     r8d, r8d
        jmp     .Lxc1
.Lxc1:  mov     r9d, r8d
        jmp     .Lxdisp_b
endfunc keep_jump_table_chain

// The same with four jumps whose entry 1 is in the middle of a block of
// the CFG (entry 0 falls into it). Each one found makes the CFG be built
// again. angr lists the last jump itself here, so three more builds are
// enough (on ARM64, four). The
// branch is in a block of its own: in the block of .Lda0, VEX would fold
// it when it lifts the block (r8d is 0 there), and no prover would see
// it. The first branch is a way into .Lda0 that angr sees from the
// start: if entry 1 were dropped because no block starts at .Lda1, r8d
// would seem to be 0 at the branch.
func keep_jump_table_deep
        xor     r9d, r9d
        cmp     edi, 4
        je      .Lda0
        cmp     edi, 1
        je      .Lddisp_b
        cmp     edi, 2
        je      .Lddisp_c
        cmp     edi, 3
        je      .Lddisp_d
.Lddisp_a:
        dispatch jtabda, .Lda0
.Lda0:  xor     r8d, r8d
.Lda1:  mov     edx, 10
        jmp     .Lda2
.Lda2:  test    r8d, 1
        jnz     5f                  // taken on the way through all four
        mov     eax, edx
        ret
5:      mov     eax, -1
        ret
.Lddisp_b:
        dispatch jtabdb, .Ldb0
.Ldb0:  xor     r8d, r8d
.Ldb1:  mov     r9d, r8d
        jmp     .Lddisp_a
.Lddisp_c:
        dispatch jtabdc, .Ldc0
.Ldc0:  xor     r8d, r8d
.Ldc1:  mov     r9d, r8d
        jmp     .Lddisp_b
.Lddisp_d:
        mov     r9d, esi
        and     r9d, 1
        dispatch jtabdd, .Ldd0
.Ldd0:  xor     r8d, r8d
.Ldd1:  mov     r9d, r8d
        jmp     .Lddisp_c
endfunc keep_jump_table_deep

// A branch in a case that only the jump leads to, decided by a value set
// before the jump: proven once the jump's targets are listed (never
// taken). Not in case 0: its address is taken, so its state is unknown.
func opaque_in_jump_case
        lea     r9d, [rdi - 1]
        cmp     r9d, 2
        ja      4f
        lea     r10, [rip + .Locase0]
        lea     r11, [rip + jtabo]
        movzx   eax, word ptr [r11 + r9 * 2]
        add     r10, rax
        mov     r8d, 1
        jmp     r10
.Locase0:
        mov     eax, 10
        ret
.Locase1:
        test    r8d, 1
        jz      5f                  // never taken
        mov     eax, 20
        ret
.Locase2:
        mov     eax, 30
        ret
4:      xor     eax, eax
        ret
5:      mov     eax, -1
        ret
endfunc opaque_in_jump_case

// A tail call through the GOT (as in deregister_tm_clones): it goes to
// the start of a function, here or in another file, not into this code.
// The branch after it is decided by its own code (never taken).
func opaque_after_got_jump
        mov     rax, qword ptr [rip + jumps_elsewhere@GOTPCREL]
        test    rax, rax
        je      1f
        jmp     rax
1:      mov     ecx, 3
        cmp     ecx, 3
        jne     2f                  // never taken
        mov     eax, 1
        ret
2:      mov     eax, 2
        ret
endfunc opaque_after_got_jump

// A switch in a loop, as clang emits it in cJSON's parse_number: the
// table's base stays in a register across the loop, and each entry is an
// offset from the table. angr does not resolve it. The branch in case 1
// is decided by a value set before the jump (never taken).
func opaque_in_jump_loop
        lea     rdx, [rip + jtabl]
        xor     eax, eax
        mov     r8d, 1
.Llloop:
        movzx   ecx, byte ptr [rdi]
        add     ecx, -48
        cmp     ecx, 2
        ja      .Lldone
        movsxd  r10, dword ptr [rdx + rcx * 4]
        add     r10, rdx
        jmp     r10
.Llcase0:
        add     eax, 1
        jmp     .Llnext
.Llcase1:
        test    r8d, 1
        jz      .Lldone             // never taken
        add     eax, 2
        jmp     .Llnext
.Llcase2:
        add     eax, 3
.Llnext:
        inc     rdi
        jmp     .Llloop
.Lldone:
        ret
endfunc opaque_in_jump_loop

// Calls that do not return to the instruction after them (move_returns in
// bcf.py). An obfuscator hides code from a disassembler behind a callee
// that adds to its return address: the bytes after the call are never
// run, and the real code starts in the middle of what a disassembler
// decodes there. A store into the return address (stack.py) makes the
// code of the callers neither proven nor patched.
//
// skip1 returns one byte after its call, skip3 three.
func skip1
        add     qword ptr [rsp], 1
        ret
endfunc skip1

func skip3
        add     qword ptr [rsp], 3
        ret
endfunc skip3

// A tail call returns where its callee does.
func tail_skip3
        jmp     skip3
endfunc tail_skip3

// After the call angr decodes `or al, 1` and a `jb` that is then never
// taken. The return goes to the jb's offset, 0x48, which with the next
// bytes is `mov rax, -1`: patching the jb into a nop would make it `nop;
// mov eax, -1` (0xffffffff).
func keep_moved_return
        push    rbx
        call    skip3
        .byte   0x0c, 0x01                      // or al, 1
        .byte   0x72, 0x48                      // jb, never taken
        .byte   0xc7, 0xc0, 0xff, 0xff, 0xff, 0xff  // mov eax, -1
        pop     rbx
        ret
        .fill   64, 1, 0xcc
        xor     eax, eax                        // the jb's target
        pop     rbx
        ret
endfunc keep_moved_return

// The same through a tail call.
func keep_moved_return_tail
        push    rbx
        call    tail_skip3
        .byte   0x0c, 0x01                      // or al, 1
        .byte   0x72, 0x48                      // jb, never taken
        .byte   0xc7, 0xc0, 0xff, 0xff, 0xff, 0xff  // mov eax, -1
        pop     rbx
        ret
        .fill   64, 1, 0xcc
        xor     eax, eax
        pop     rbx
        ret
endfunc keep_moved_return_tail

// A branch the fold would skip: both sides reach the same place, one
// after writing cl, which nothing reads. The return goes to the second
// byte, and the real code is `mov eax, 0x05b10272` over the jb: the fold's
// `jmp` would make it `mov eax, 0x05b102eb`.
func keep_moved_return_fold
        push    rbx
        call    skip1
        .byte   0x3c, 0xb8                      // cmp al, 0xb8
        .byte   0x72, 0x02                      // jb over the next
        .byte   0xb1, 0x05                      // mov cl, 5
        pop     rbx
        ret
endfunc keep_moved_return_fold

// A word of data (jump_refs, exported) holds the address of the code at
// .Lrt, in the middle of the function: code outside the file may jump
// there with anything in ecx. angr does not take it for a reference;
// the relocation that writes the word is one (Graph.referenced).
func keep_jump_reloc_target
        mov     ecx, 9
        test    edi, edi
        je      .Lrt
        add     edi, 1
.Lrt:   cmp     ecx, 9
        jne     1f
        mov     eax, edi
        ret
1:      mov     eax, -1
        ret
endfunc keep_jump_reloc_target

// A jump whose entry 1 is inside the movabs at entry 0: the immediate's
// bytes are mov r8d, 1 and jmp .Lm2. angr starts no block there even when
// it is given the target (it overlaps the movabs), so the CFG built again
// gives no new target; it is built once more, the last time, and the
// jump is given up (not taken to go to .Lm0 only, where r8d is 0).
func keep_jump_mid_insn
        mov     r8d, 0
        and     edi, 1
        lea     rcx, [rip + jtabm]
        movsxd  rax, dword ptr [rcx + 4 * rdi]
        add     rax, rcx
        jmp     rax
.Lm0:   movabs  r9, 0x00eb00000001b841
.Lm2:   test    r8d, 1
        jne     5f                  // taken through entry 1
        xor     eax, eax
        ret
5:      mov     eax, -1
        ret
endfunc keep_jump_mid_insn

        .weak   jumps_elsewhere

        .section .rodata
        .p2align 1
jtab:   .short  .Lcase0 - .Lcase0
        .short  .Lcase1 - .Lcase0
        .short  .Lcase2 - .Lcase0
jtab2:  .short  .Lmcase0 - .Lmcase0
        .short  .Lmcase1 - .Lmcase0
        .short  .Lmcase2 - .Lmcase0
jtabxa: .short  .Lxa0 - .Lxa0
        .short  .Lxa1 - .Lxa0
jtabxb: .short  .Lxb0 - .Lxb0
        .short  .Lxb1 - .Lxb0
jtabxc: .short  .Lxc0 - .Lxc0
        .short  .Lxc1 - .Lxc0
jtabf:  .short  .Ljfunc0 - .Ljfunc0
        .short  .Ljfunc1 - .Ljfunc0
jtabda: .short  .Lda0 - .Lda0
        .short  .Lda1 - .Lda0
jtabdb: .short  .Ldb0 - .Ldb0
        .short  .Ldb1 - .Ldb0
jtabdc: .short  .Ldc0 - .Ldc0
        .short  .Ldc1 - .Ldc0
jtabdd: .short  .Ldd0 - .Ldd0
        .short  .Ldd1 - .Ldd0
        .p2align 2
jtabm:  .long   .Lm0 - jtabm
        .long   .Lm0 + 2 - jtabm
        .p2align 1
jtabo:  .short  .Locase0 - .Locase0
        .short  .Locase1 - .Locase0
        .short  .Locase2 - .Locase0
        .p2align 2
jtabl:  .long   .Llcase0 - jtabl
        .long   .Llcase1 - jtabl
        .long   .Llcase2 - jtabl
jtabs:  .long   .Lscase0 - .Lsbase

        .data
        .p2align 1
jtabw:  .short  .Lwcase0 - .Lwcase0
        .short  .Lwcase1 - .Lwcase0
        .short  .Lwcase0 - .Lwcase0
jtabb:  .short  .Lbcase0 - .Lbcase0
        .short  .Lbcase0 - .Lbcase0

        .globl  jump_refs
        .p2align 3
jump_refs:
        .quad   .Lrt

        .section .note.GNU-stack, "", @progbits
