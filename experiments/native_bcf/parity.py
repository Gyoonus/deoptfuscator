"""The parity of a condition, as Deoptfuscator's pass takes the parity
of its counters: a condition decided by the low bits of its variables
alone, for every value of those bits, is decided for every value. A
prototype measured beside the solver (parity_shadow.py; README.md,
"Counters"), not used by deobfuscate-so.

A bit of an expression is computed, for each assignment of the low K
bits of its variables at once (a truth table: bit j of a Python int is
the bit's value under assignment j), as known or not known: the low bits
of a sum, a difference, a product, a negation and of and, or, xor and
not are made from the low bits of their operands alone (arithmetic
modulo 2**K is exact), and an and with a known 0 is 0 whatever the other
operand. Bits that depend on bits above the low K of a variable (a
division, a shift right of one, a comparison of high bits) are not
known. A condition known false for every assignment cannot hold.

    python3 experiments/native_bcf/parity.py N SEED

checks N random conditions of 8-bit values against Z3 (each one decided
must be valid, or unsatisfiable)."""

import sys

from angr import claripy

K = 1  # low bits of each variable enumerated (its parity)
INPUTS = 12  # at most this many variable bits (2**12 assignments)
NODES = 4000  # at most this many distinct nodes (a limit of time)


def _pattern(idx, m):
    """The truth table of input idx over 2**m assignments: bit j is bit
    idx of j."""
    period = 1 << (idx + 1)
    unit = ((1 << (1 << idx)) - 1) << (1 << idx)
    size = 1 << m
    while period < size:
        unit |= unit << period
        period *= 2
    return unit


class _Bits:
    """Bits of the nodes of one expression: (known, value) truth tables;
    value is 0 where not known."""

    def __init__(self, inputs):
        m = len(inputs)
        self.full = (1 << (1 << m)) - 1
        self.var = {key: _pattern(idx, m) for idx, key in enumerate(inputs)}
        self.memo = {}
        self.prefix = {}
        self.boolmemo = {}

    # -- bitvectors ---------------------------------------------------

    def bit(self, a, i):
        key = (a.hash(), i)
        got = self.memo.get(key)
        if got is None:
            got = self._bit(a, i)
            self.memo[key] = got
        return got

    def _bit(self, a, i):
        full, op, args = self.full, a.op, a.args
        if op == "BVV":
            return (full, full if (args[0] >> i) & 1 else 0)
        if op == "BVS":
            t = self.var.get((args[0], i))
            return (0, 0) if t is None else (full, t)
        if op == "Extract":
            return self.bit(args[2], args[1] + i)
        if op == "Concat":
            for b in reversed(args):
                if i < b.length:
                    return self.bit(b, i)
                i -= b.length
            return (0, 0)
        if op == "ZeroExt":
            b = args[1]
            return self.bit(b, i) if i < b.length else (full, 0)
        if op == "SignExt":
            b = args[1]
            return self.bit(b, min(i, b.length - 1))
        if op == "Reverse":
            n = a.length // 8
            return self.bit(args[0], (n - 1 - i // 8) * 8 + i % 8)
        if op == "__invert__":
            k, v = self.bit(args[0], i)
            return (k, ~v & k)
        if op in ("__and__", "__or__", "__xor__"):
            k, v = self.bit(args[0], i)
            for b in args[1:]:
                kb, vb = self.bit(b, i)
                if op == "__and__":
                    k, v = (k & kb) | (k & ~v) | (kb & ~vb), v & vb
                elif op == "__or__":
                    k, v = (k & kb) | (k & v) | (kb & vb), v | vb
                else:
                    k = k & kb
                    v = (v ^ vb) & k
                v &= k
            return (k, v)
        if op in ("__add__", "__sub__", "__neg__", "__mul__"):
            return self._arith(a, i)
        if op in ("__lshift__", "LShR", "__rshift__", "RotateLeft",
                  "RotateRight"):
            s = args[1]
            if s.op != "BVV":
                return (0, 0)
            c, w, b = s.args[0], a.length, args[0]
            if op == "__lshift__":
                return (full, 0) if i < c else self.bit(b, i - c)
            if op == "LShR":
                return self.bit(b, i + c) if i + c < w else (full, 0)
            if op == "__rshift__":
                return self.bit(b, min(i + c, w - 1))
            c %= w
            j = (i - c) % w if op == "RotateLeft" else (i + c) % w
            return self.bit(b, j)
        if op == "If":
            kc, vc = self.boolean(args[0])
            kt, vt = self.bit(args[1], i)
            kf, vf = self.bit(args[2], i)
            same = ~(vt ^ vf)
            k = (kc & vc & kt) | (kc & ~vc & kf) | (kt & kf & same)
            v = ((kc & ((vc & vt) | (~vc & vf))) | (~kc & vt)) & k
            return (k & full, v & full)
        return (0, 0)

    def _arith(self, a, i):
        """Bit i of a sum, a difference, a negation or a product: from the
        bits 0..i of the operands (the prefix is kept)."""
        key = a.hash()
        bits = self.prefix.get(key)
        if bits is None or len(bits) <= i:
            bits = self._arith_prefix(a, i + 1)
            self.prefix[key] = bits
        return bits[i]

    def _operand(self, b, n):
        return [self.bit(b, j) for j in range(n)]

    def _add(self, x, y, carry):
        """x + y + carry, bit by bit (lists of (known, value))."""
        full = self.full
        out = []
        kc, vc = carry
        for (ka, va), (kb, vb) in zip(x, y):
            k = ka & kb & kc
            out.append((k, (va ^ vb ^ vc) & k))
            eab, eac, ebc = ~(va ^ vb), ~(va ^ vc), ~(vb ^ vc)
            kn = ((ka & kb & eab) | (ka & kc & eac) | (kb & kc & ebc)
                  | (ka & kb & kc)) & full
            vn = ((va & vb) | (va & vc) | (vb & vc)) & kn
            kc, vc = kn, vn
        return out

    def _not(self, x):
        return [(k, ~v & k) for k, v in x]

    def _arith_prefix(self, a, n):
        full, op, args = self.full, a.op, a.args
        zero, one = (full, 0), (full, full)
        if op == "__add__":
            acc = self._operand(args[0], n)
            for b in args[1:]:
                acc = self._add(acc, self._operand(b, n), zero)
            return acc
        if op == "__sub__":
            acc = self._operand(args[0], n)
            for b in args[1:]:
                acc = self._add(acc, self._not(self._operand(b, n)), one)
            return acc
        if op == "__neg__":
            return self._add(self._not(self._operand(args[0], n)),
                             [zero] * n, one)
        # __mul__: shift and add, modulo 2**n.
        acc = self._operand(args[0], n)
        for b in args[1:]:
            y = self._operand(b, n)
            out = [zero] * n
            for j, (kb, vb) in enumerate(y):
                # Row j: acc shifted by j, where bit j of y is 1; 0 where
                # it is known 0.
                row = [zero] * j
                for ka, va in acc[:n - j]:
                    k = (ka & kb) | (ka & ~va) | (kb & ~vb)
                    row.append((k & full, va & vb & k))
                out = self._add(out, row, zero)
            acc = out
        return acc

    # -- conditions ---------------------------------------------------

    def boolean(self, a):
        key = a.hash()
        got = self.boolmemo.get(key)
        if got is None:
            got = self._boolean(a)
            self.boolmemo[key] = got
        return got

    def _boolean(self, a):
        full, op, args = self.full, a.op, a.args
        if op == "BoolV":
            return (full, full if args[0] else 0)
        if op == "Not":
            k, v = self.boolean(args[0])
            return (k, ~v & k)
        if op in ("And", "Or"):
            # And: false where one is known false, true where all are
            # known true (Or the other way).
            want = 0 if op == "And" else full
            hit, every = 0, full
            for b in args:
                k, v = self.boolean(b)
                hit |= k & ~(v ^ want)
                every &= k & (v ^ want)
            k = (hit | every) & full
            v = (every if op == "And" else hit) & k
            return (k, v)
        if op in ("__eq__", "__ne__"):
            x, y = args
            if isinstance(x, claripy.ast.Bool):
                kx, vx = self.boolean(x)
                ky, vy = self.boolean(y)
                k = kx & ky
                eq = ~(vx ^ vy) & k
                return (k, eq if op == "__eq__" else ~eq & k)
            differ, same = 0, full
            for i in range(x.length):
                kx, vx = self.bit(x, i)
                ky, vy = self.bit(y, i)
                kk = kx & ky
                differ |= kk & (vx ^ vy)
                same &= kk & ~(vx ^ vy)
                if differ == full:
                    break
            k = (differ | same) & full
            v = (same if op == "__eq__" else differ) & k
            return (k, v)
        cmp = {"ULT": (False, False, False), "ULE": (False, False, True),
               "UGT": (False, True, False), "UGE": (False, True, True),
               "SLT": (True, False, False), "SLE": (True, False, True),
               "SGT": (True, True, False), "SGE": (True, True, True),
               "__lt__": (False, False, False),
               "__le__": (False, False, True),
               "__gt__": (False, True, False),
               "__ge__": (False, True, True)}.get(op)
        if cmp is not None:
            signed, swap, equal = cmp
            x, y = (args[1], args[0]) if swap else args
            # x < y (or <=): decided at the highest bit where they
            # differ, once every bit above is known the same.
            open_, k, v = full, 0, 0
            for i in reversed(range(x.length)):
                kx, vx = self.bit(x, i)
                ky, vy = self.bit(y, i)
                kk = kx & ky
                d = open_ & kk & (vx ^ vy)
                less = (vx & ~vy) if (signed and i == x.length - 1) else (
                    ~vx & vy)
                k |= d
                v |= d & less
                open_ &= kk & ~(vx ^ vy)
                if not open_:
                    break
            # Every bit known the same: equal.
            k |= open_
            if equal:
                v |= open_
            return (k & full, v & full)
        if op == "If":
            kc, vc = self.boolean(args[0])
            kt, vt = self.boolean(args[1])
            kf, vf = self.boolean(args[2])
            same = ~(vt ^ vf)
            k = (kc & vc & kt) | (kc & ~vc & kf) | (kt & kf & same)
            v = ((kc & ((vc & vt) | (~vc & vf))) | (~kc & vt)) & k
            return (k & full, v & full)
        return (0, 0)


def _leaves(e):
    """The variables of e with their widths, or None past NODES nodes."""
    seen, out, work = set(), {}, [e]
    while work:
        a = work.pop()
        h = a.hash()
        if h in seen:
            continue
        seen.add(h)
        if len(seen) > NODES:
            return None
        if a.op == "BVS":
            out[a.args[0]] = a.length
            continue
        for b in a.args:
            if isinstance(b, claripy.ast.Base):
                work.append(b)
    return out


def decide(e):
    """True or False if the condition e holds, or does not, for every
    value of its variables, as the low K bits of each show; None if they
    do not decide it (then only the solver may)."""
    leaves = _leaves(e)
    if leaves is None:
        return None
    inputs = [(name, j) for name, w in sorted(leaves.items())
              for j in range(min(K, w))]
    if len(inputs) > INPUTS:
        return None
    bits = _Bits(inputs)
    limit = sys.getrecursionlimit()
    try:
        sys.setrecursionlimit(max(limit, 20000))
        k, v = bits.boolean(e)
    except RecursionError:
        return None
    finally:
        sys.setrecursionlimit(limit)
    if k != bits.full:
        return None
    if v == bits.full:
        return True
    if v == 0:
        return False
    return None


def _fuzz(n, seed):
    """Check n random conditions of 8-bit values against Z3."""
    import random
    import time

    rnd = random.Random(seed)
    w = 8
    binary = {"add": lambda a, b: a + b, "sub": lambda a, b: a - b,
              "mul": lambda a, b: a * b, "and": lambda a, b: a & b,
              "or": lambda a, b: a | b, "xor": lambda a, b: a ^ b,
              "div": lambda a, b: a // claripy.If(b == 0, claripy.BVV(1, w),
                                                  b)}
    shifts = {"shl": lambda a, c: a << c,
              "lshr": lambda a, c: claripy.LShR(a, c),
              "ashr": lambda a, c: a >> c,
              "rotl": lambda a, c: claripy.RotateLeft(a, c)}

    def leaf(vs):
        if rnd.random() < 0.6:
            return rnd.choice(vs)
        return claripy.BVV(rnd.choice([0, 1, 2, 3, 0xff, 0x80, 10,
                                       rnd.randrange(256)]), w)

    def expr(vs, d):
        if d == 0:
            return leaf(vs)
        op = rnd.choice([*binary, *shifts, "not", "neg", "ite", "ext"])
        a, b = expr(vs, d - 1), expr(vs, d - 1)
        if op in binary:
            return binary[op](a, b)
        if op in shifts:
            return shifts[op](a, rnd.randrange(w))
        if op == "not":
            return ~a
        if op == "neg":
            return -a
        if op == "ite":
            return claripy.If(cond(vs, d - 1), a, b)
        low = claripy.Extract(3, 0, a)
        return (claripy.ZeroExt(4, low) if rnd.random() < .5
                else claripy.SignExt(4, low))

    def cond(vs, d):
        e, f = expr(vs, d), expr(vs, d)
        k = rnd.choice(["eq", "ne", "ult", "slt", "uge", "bit", "mask",
                        "and", "or", "not"])
        sub = max(d - 1, 0)
        if k == "eq":
            return e == f
        if k == "ne":
            return e != f
        if k == "ult":
            return claripy.ULT(e, f)
        if k == "slt":
            return claripy.SLT(e, f)
        if k == "uge":
            return claripy.UGE(e, f)
        if k == "bit":
            return claripy.Extract(0, 0, e) == rnd.randrange(2)
        if k == "mask":
            return (e & rnd.choice([1, 3, 2, 0x81])) == rnd.randrange(4)
        if k == "and":
            return claripy.And(cond(vs, sub), cond(vs, sub))
        if k == "or":
            return claripy.Or(cond(vs, sub), cond(vs, sub))
        return claripy.Not(cond(vs, sub))

    decided = wrong = 0
    tz = tp = 0.0
    for _ in range(n):
        vs = [claripy.BVS(f"v{j}", w) for j in range(rnd.randrange(1, 4))]
        c = cond(vs, rnd.randrange(1, 4))
        t = time.time()
        d = decide(c)
        tp += time.time() - t
        if d is None:
            continue
        decided += 1
        t = time.time()
        ok = not claripy.Solver().satisfiable(
            extra_constraints=[claripy.Not(c) if d else c])
        tz += time.time() - t
        if not ok:
            wrong += 1
            print("WRONG", d, c)
    print(f"{n} conditions, {decided} decided, {wrong} wrong; parity "
          f"{tp:.2f} s, Z3 on those decided {tz:.2f} s")


if __name__ == "__main__":
    _fuzz(int(sys.argv[1]), int(sys.argv[2]))
