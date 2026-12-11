/* Counter-based opaque predicates, the technique Deoptfuscator's pass
   removes from Android apps (README.md, "How it works"), written in C:
   private counters updated from each other with parity-preserving
   arithmetic, and branches that test the parity. The side a branch never
   takes calls junk().

   Built for ARM64 and x86-64 at -O0 and -O2 as the variants are
   (build_variants.sh), with no obfuscator:

     clang-18 --target=aarch64-linux-gnu -fPIC -shared -fuse-ld=lld -g0 \
         -O0 counters.c -o counters.O0.aarch64.so

   With --assume-private-data, deobfuscate-so proves the parity of each
   counter over every store into it (private.py, Check.kept_bits) and
   patches the branches that test it (README.md, "Counters"). */

static int a = 0; /* even */
static int b = 1; /* odd */
static int c = 2; /* even */

int junk(int x);

int step(int x)
{
    b = (a + 15) % 128; /* odd */
    if ((a + 15) % 2 != 0)
        x = x * 3 + 1;
    else
        x = junk(x);
    a = (b + c) * 2; /* even */
    return x;
}

int half(int x)
{
    c = c + b + 1; /* even + odd + 1: even */
    if (b % 2 == 0)
        return junk(x);
    if (c % 2 == 0)
        return x / 2;
    return junk(x + 1);
}

int collatz(int x)
{
    int n = 0;
    while (x != 1) {
        x = (x % 2 == 0) ? half(x) : step(x);
        n++;
    }
    return n;
}
