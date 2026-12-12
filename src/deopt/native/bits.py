"""Known bits of an expression (as LLVM's computeKnownBits): the bits it
holds for every value of its symbols, from those of the symbols.

A value of n bits is (mask, value): the bits of mask are known, and
value holds them (value has no bit outside mask). known(e, env) gives
those of a claripy bitvector e, where env maps a symbol's name to its
known bits (a symbol not in env: none known). Each operation takes the
bits of its operands alone, so the result holds for every value they
may take:

- a constant: all; and, or, xor, not: bit by bit (an and with a known 0
  is 0, an or with a known 1 is 1, whatever the other operand);
- a sum, a difference and a negation: LLVM's computeForAddCarry (the
  bits where both operands and the carry into the bit are known), where
  a term that a sum holds c times (claripy writes (x + y) + (x + y) as
  x + y + x + y) is c * x, a shift left by k where c is 2**k (as LLVM's
  InstCombine writes x + x); a product: its trailing zeros and the low
  bits that both operands know (arithmetic modulo 2**k is exact);
- shifts and rotations by a known amount, extract, concat, zero and
  sign extension, byte reversal: the bits move;
- an unsigned remainder by 2**k: the low k bits of the dividend, the
  others 0; a signed one (srem or smod, with a divisor 2**k > 0): the low
  k bits of the dividend (the remainder differs from it by a multiple of
  2**k); an unsigned division by 2**k: a shift;
- an if-then-else: the bits that both sides hold, or one side's where
  the condition is decided by the known bits (an equality of two values
  that differ in a known bit is false);
- anything else: none.

Used where a value comes from another block, past a merge of its ways:
the propagation keeps, for each register merged at a block's entry, the
bits it holds on every way in (propagate.py), and the check of private
data the bits of each register on every way into a store's block
(private.py)."""

from angr import claripy

from .common import same

DEPTH = 400  # deeper expressions: no bit known (a limit of time)

NONE = (0, 0)


def full(n):
    return (1 << n) - 1


def const(c, n):
    m = full(n)
    return (m, c & m)


def join(a, b):
    """The bits that both a and b hold."""
    m = a[0] & b[0] & ~(a[1] ^ b[1])
    return (m, a[1] & m)


def holds(kb, c):
    """Whether the constant c agrees with the known bits kb."""
    return (c & kb[0]) == kb[1]


def _add(a, b, n, carry_zero=True, carry_one=False):
    """LLVM's KnownBits::computeForAddCarry, the carry in known 0
    (carry_zero) or 1 (carry_one)."""
    m = full(n)
    a_zero, b_zero = a[0] & ~a[1] & m, b[0] & ~b[1] & m
    a_one, b_one = a[1], b[1]
    sum_zero = ((~a_zero & m) + (~b_zero & m) + (0 if carry_zero else 1)) & m
    sum_one = (a_one + b_one + (1 if carry_one else 0)) & m
    carry_known_zero = ~(sum_zero ^ a_zero ^ b_zero) & m
    carry_known_one = (sum_one ^ a_one ^ b_one) & m
    known = a[0] & b[0] & (carry_known_zero | carry_known_one)
    zero = ~sum_zero & known & m
    one = sum_one & known
    return (zero | one, one)


def _not(a, n):
    return (a[0], ~a[1] & a[0] & full(n))


def _low_run(mask):
    """The number of known bits from bit 0 up, without a gap."""
    k = 0
    while mask >> k & 1:
        k += 1
    return k


def _mul(a, b, n):
    m = full(n)
    tz_a = _low_run(a[0] & ~a[1])
    tz_b = _low_run(b[0] & ~b[1])
    tz = min(n, tz_a + tz_b)
    k = min(_low_run(a[0]), _low_run(b[0]), n)
    low = full(k)
    mask = full(tz) | low
    value = (a[1] * b[1]) & low
    return (mask & m, value & m)


def _shift_left(a, s, n):
    if s >= n:
        return const(0, n)
    m = full(n)
    return (((a[0] << s) | full(s)) & m, (a[1] << s) & m)


def _shift_right(a, s, n, arith):
    s = min(s, n)
    if arith:
        sign = 1 << (n - 1)
        if a[0] & sign:
            fill = full(n) ^ full(n - s) if s else 0
            one = fill if a[1] & sign else 0
            if s >= n:
                return (full(n), one)
            return ((a[0] >> s) | fill, (a[1] >> s) | one)
        if s >= n:
            return NONE
        return (a[0] >> s, a[1] >> s)
    if s >= n:
        return const(0, n)
    fill = full(n) ^ full(n - s) if s else 0
    return ((a[0] >> s) | fill, a[1] >> s)


def _rotate(a, s, n):
    s %= n
    m = full(n)

    def rot(x):
        return ((x << s) | (x >> (n - s))) & m if s else x
    return (rot(a[0]), rot(a[1]))


def _terms(args):
    """The terms of a sum, each with the number of times it holds it."""
    out = []
    for x in args:
        for t in out:
            if same(t[0], x):
                t[1] += 1
                break
        else:
            out.append([x, 1])
    return out


def _times(a, c, n):
    """c * a, for a constant c > 0."""
    if c & (c - 1) == 0:
        return _shift_left(a, c.bit_length() - 1, n)
    return _mul(a, const(c, n), n)


def _amount(kb, n):
    """A shift amount known in full, else None."""
    return kb[1] if kb[0] == full(n) else None


def _power_of_two(kb, n):
    """k where kb is the constant 2**k, else None."""
    v = _amount(kb, n)
    if v is None or v == 0 or v & (v - 1):
        return None
    return v.bit_length() - 1


class Known:
    """Known bits of the expressions of one environment (memoized)."""

    def __init__(self, env):
        self.env = env
        self.memo = {}

    def __call__(self, e):
        return self.bits(e)

    def bits(self, e):
        key = e.hash()
        got = self.memo.get(key)
        if got is None:
            got = NONE if e.depth > DEPTH else self._bits(e)
            self.memo[key] = got
        return got

    def _bits(self, e):  # one rule per operation
        op, args = e.op, e.args
        n = e.size()
        if op == "BVV":
            return const(args[0], n)
        if op == "BVS":
            got = self.env.get(args[0])
            return got if got is not None else NONE
        if op == "__add__":
            out = None
            for x, c in _terms(args):
                k = _times(self.bits(x), c, n)
                out = k if out is None else _add(out, k, n)
            return out
        if op in ("__sub__", "__mul__", "__and__", "__or__", "__xor__"):
            ks = [self.bits(x) for x in args]
            out = ks[0]
            for k in ks[1:]:
                if op == "__sub__":
                    out = _add(out, _not(k, n), n, False, True)
                elif op == "__mul__":
                    out = _mul(out, k, n)
                elif op == "__and__":
                    zero = (out[0] & ~out[1]) | (k[0] & ~k[1])
                    one = out[1] & k[1]
                    out = ((zero | one) & full(n), one)
                elif op == "__or__":
                    one = out[1] | k[1]
                    zero = (out[0] & ~out[1]) & (k[0] & ~k[1])
                    out = ((zero | one) & full(n), one)
                else:
                    m = out[0] & k[0]
                    out = (m, (out[1] ^ k[1]) & m)
            return out
        if op == "__invert__":
            return _not(self.bits(args[0]), n)
        if op == "__neg__":
            return _add(_not(self.bits(args[0]), n), const(0, n), n,
                        False, True)
        if op in ("__lshift__", "LShR", "__rshift__", "RotateLeft",
                  "RotateRight"):
            a = self.bits(args[0])
            s = _amount(self.bits(args[1]), n)
            if s is None:
                return NONE
            if op == "__lshift__":
                return _shift_left(a, s, n)
            if op == "RotateLeft":
                return _rotate(a, s, n)
            if op == "RotateRight":
                return _rotate(a, n - s % n, n)
            return _shift_right(a, s, n, op == "__rshift__")
        if op == "Extract":
            hi, lo, a = args
            k = self.bits(a)
            m = full(hi - lo + 1)
            return ((k[0] >> lo) & m, (k[1] >> lo) & m)
        if op == "Concat":
            mask = value = 0
            for x in args:
                k = self.bits(x)
                w = x.size()
                mask, value = (mask << w) | k[0], (value << w) | k[1]
            return (mask, value)
        if op == "ZeroExt":
            k = self.bits(args[1])
            w = args[1].size()
            return (k[0] | (full(args[0]) << w), k[1])
        if op == "SignExt":
            k = self.bits(args[1])
            w = args[1].size()
            sign = 1 << (w - 1)
            if not k[0] & sign:
                return k
            ext = full(args[0]) << w
            return (k[0] | ext, k[1] | (ext if k[1] & sign else 0))
        if op == "Reverse":
            k = self.bits(args[0])
            mask = value = 0
            for i in range(n // 8):
                mask |= (k[0] >> (8 * i) & 0xff) << (n - 8 - 8 * i)
                value |= (k[1] >> (8 * i) & 0xff) << (n - 8 - 8 * i)
            return (mask, value)
        if op in ("__mod__", "SMod", "SRem", "__floordiv__"):
            a = self.bits(args[0])
            k = _power_of_two(self.bits(args[1]), n)
            if k is None:
                return NONE
            low = full(k)
            if op == "__floordiv__":
                return _shift_right(a, k, n, False)
            if op == "__mod__":
                return ((a[0] & low) | (full(n) ^ low), a[1] & low)
            return (a[0] & low, a[1] & low)
        if op == "If":
            c = self.boolean(args[0])
            if c is True:
                return self.bits(args[1])
            if c is False:
                return self.bits(args[2])
            return join(self.bits(args[1]), self.bits(args[2]))
        return NONE

    def boolean(self, c):
        """True or False where the known bits decide condition c, else
        None."""
        if c.op == "BoolV":
            return c.args[0]
        if c.op in ("__eq__", "__ne__"):
            a, b = (self.bits(x) for x in c.args)
            m = a[0] & b[0]
            if (a[1] ^ b[1]) & m:
                eq = False
            elif m == full(c.args[0].size()):
                eq = True
            else:
                return None
            return eq if c.op == "__eq__" else not eq
        if c.op == "Not":
            got = self.boolean(c.args[0])
            return None if got is None else not got
        if c.op in ("And", "Or"):
            got = [self.boolean(x) for x in c.args]
            if c.op == "And":
                if False in got:
                    return False
                return True if all(x is True for x in got) else None
            if True in got:
                return True
            return False if all(x is False for x in got) else None
        return None


def known(e, env):
    """The known bits of e, where env gives those of its symbols."""
    return Known(env)(e)


def condition(kb, e):
    """The condition that e (a bitvector) holds the known bits kb."""
    return e & claripy.BVV(kb[0], e.size()) == claripy.BVV(kb[1], e.size())
