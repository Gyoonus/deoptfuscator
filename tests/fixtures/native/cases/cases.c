/*
 * Soundness cases for the native branch prover.
 *
 * keep_*:   every conditional branch depends on data; none may be patched.
 * opaque_*: contains an opaque predicate (always true for any input), in
 *           the shape O-LLVM's bogus control flow uses; it should be
 *           patched.
 *
 * The functions are exported and never inlined, so each one is analysed
 * on its own. This file is only compiled and analysed, never run.
 */

#include <stddef.h>

#define EXPORT __attribute__((visibility("default"), noinline))

struct node {
    struct node *next;
    const char *key;
};

int g_counter = 5;   /* exported: another module may write it */
int g_x, g_y;        /* like the obfuscator's x and y */
extern int ext_compare(const char *, const char *);
extern void ext_call(void);
extern int ext_value(void);
extern void ext_taken(int);
extern void ext_other(int);

/* A list walk that then asks whether the hit is the head: the register
 * holding the head and the one walking the list start equal and differ
 * after one step. */
EXPORT struct node *keep_first_is_head(struct node *head, const char *key,
                                       int *is_head)
{
    struct node *n;
    for (n = head; n; n = n->next) {
        if (ext_compare(n->key, key) == 0)
            break;
    }
    if (!n)
        return NULL;
    *is_head = (n == head);
    if (n == head)
        ext_call();
    return n;
}

/* A global that starts at 5 but can change. */
EXPORT int keep_global(void)
{
    if (g_counter == 5)
        ext_taken(1);
    else
        ext_other(2);
    return 0;
}

/* A value read, a call that may change it, the value read again. */
EXPORT int keep_reload_after_call(void)
{
    int before = g_counter;
    ext_call();
    if (before != g_counter)
        ext_taken(1);
    else
        ext_other(0);
    return 0;
}

/* A stack slot written then read (volatile, so that the compiler keeps
 * the store and the load): nothing else can write it, as its address
 * stays in the function (src/deopt/native/stack.py). */
EXPORT int opaque_volatile_stack(int a)
{
    volatile int v = 3;
    if (v == 3)
        ext_taken(a);
    else
        ext_other(a);
    return 0;
}

/* A loop counter. */
EXPORT int keep_loop(const int *p, int n)
{
    int s = 0;
    for (int i = 0; i < n; i++) {
        if (p[i] < 0)
            break;
        s += p[i];
    }
    return s;
}

/* The same test twice: the second is not constant on its own. */
EXPORT int keep_correlated(const int *p, const int *q)
{
    int r = 0;
    if (p == q)
        r = ext_value();
    ext_call();
    if (p == q)
        r += 2;
    return r;
}

/* A value that one path changes. */
EXPORT int keep_one_path_changes(int a, int b)
{
    int x = 1;
    for (int i = 0; i < a; i++) {
        if (i == b)
            x = 0;
    }
    if (x)
        ext_taken(7);
    else
        ext_other(8);
    return 0;
}

/* Parity of a product that is not always even. */
EXPORT int keep_parity(int a, int b)
{
    if ((a * (b + 1)) % 2 == 0)
        ext_taken(1);
    else
        ext_other(0);
    return 0;
}

/* O-LLVM's predicate: y < 10 || x * (x + 1) % 2 == 0, over globals. */
EXPORT int opaque_bcf(int a)
{
    volatile int *px = &g_x, *py = &g_y;
    int x = *px, y = *py;
    if (y < 10 || (x * (x + 1)) % 2 == 0)
        ext_taken(a);
    else
        ext_other(a);  /* never */
    return 0;
}

/* The same predicate computed before a call and tested after it: the
 * values stay in callee-saved registers across the call. */
EXPORT int opaque_across_call(int a)
{
    volatile int *px = &g_x;
    unsigned x = (unsigned)*px;
    unsigned t = x * (x + 1u);
    ext_call();
    if (t % 2u == 0)
        ext_taken(a);
    else
        ext_other(a);  /* never */
    return 0;
}
