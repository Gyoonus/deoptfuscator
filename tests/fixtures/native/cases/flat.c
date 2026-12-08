/* One small function, flattened by O-LLVM at -O0 (cases/libflat.O0.so,
 * scripts/make_native_fixtures.sh): a loop and a branch become cases of
 * a dispatcher. After deobfuscate-so, nothing of the dispatcher is left
 * on the way from the function's entry: the conditional branches there
 * are the two of the source (tests/test_native.py). The plugin draws the
 * states at random, so each build differs in them. */
int collatz_steps(int n) {
    int steps = 0;
    while (n != 1) {
        if (n % 2 == 0)
            n = n / 2;
        else
            n = 3 * n + 1;
        steps++;
    }
    return steps;
}
