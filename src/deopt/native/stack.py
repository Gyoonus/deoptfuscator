"""Stack slots: what a function stored in its own frame, for the
propagation prover.

A function's frame is the memory below the stack pointer at its start (a
function start, a root in propagate.py, whose stack pointer is the symbol
phi_<start>_<sp>). An address in it is that symbol plus a constant. A
store there records the value in a slot; a load from a slot returns the
value recorded, or a symbol that it records (memory nobody writes keeps
its value). The slots of an execution are kept in its angr state
(state.globals), so that each successor of a block has its own.

Slots are dropped ("killed") where the memory may change in a way the
prover does not follow:

- below the stack pointer, at every instruction boundary: a signal handler
  may write there, but in the 128 bytes just below it on x86-64 (the red
  zone, which the System V AMD64 ABI keeps from signal handlers; AAPCS64
  has none);
- at a call, all of them: the callee may write its stack arguments, which
  the caller passes in its own frame;
- at a store whose address is in the frame but not at a known offset (a
  local array indexed by a register), all of them.

A stack pointer that differs between the ways into a block (a loop that
allocates: `alloca`, or the blocks an obfuscator splits a function's start
into) is a merged value, fphi_<block>_<sp>, at no known offset. It has a
bound: the highest offset from the frame's start of the values merged, so
far (`Frames.bounds`). A stack pointer, or the address of a store, that is
such a symbol plus a constant is at most that far up, so the slots above
it stay: those at or above the stack pointer's bound, and those above the
last byte the store may write. A slot that holds an address in a frame (a
pointer to what `alloca` made) and is merged where ways meet has a bound
too, fphi_<block>_<frame>@<offset>: the highest of the ways in that are
addresses in a frame (a way that is none, an argument or a number, is not
one wherever it goes: only the stack pointer's symbol makes an address in
the frame). A load through an address with a bound can read only the slots
that start below the bound plus the size of the load, so it returns an
address in a frame only if one of those holds one. The other registers
that are merged have no bound. This needs the frame not to wrap around the
address space: an address in it is the frame's start plus a signed offset.

This is sound only while no address in the frame exists outside the
function's registers and slots: otherwise another thread, a signal handler
or a callee may write the frame through it, and a load from memory may
return it. Values that may be such addresses are recognized by their
symbols: the frame's stack pointer, and the symbols named fphi_ (a merge
of values one of which may be an address in a frame) and fld_ (a load that
may return one). The frame "escapes", and no slot is kept on the paths
that follow, when such a value

- is stored outside the slots (heap, globals, or the frame at an unknown
  offset);
- is in a register a call may read (any but the callee-saved ones and the
  flags), or in a slot at a call (it may be a stack argument);
- is in a slot that is killed.

Blocks entered from an unknown state (any other root, or an edge angr
could not run) start escaped.

With the assumption on standard C functions (LIBC in bcf.py, made only
when asked), a call to one of them (libc.py) is not a way out for an
address passed to it or held in a slot: it reads and writes the frame
only through the addresses passed, and keeps none (Frames.after_call).
The slots are still dropped at the call, but one that may hold an
address in a frame becomes a fresh fld_ symbol; its result may be such
an address if it returns one it was given (RETURNS); and a function
that copies memory (COPIES), given an address in the frame while a slot
holds one, makes the frame escape.

On x86-64 the return address is at the stack pointer of the function's
start, above the frame. A store there, at an offset the prover knows (an
obfuscator's `add qword ptr [rsp], 0x21` before `ret`, or `pop` then
`push`), is recorded (`moved`): the function's return need not go to the
instruction after its call (bcf.py, Graph.move_returns). TODO: not
checked are a return with the stack pointer elsewhere than just above the
return address (`add rsp, 8` then `ret`), and a return address loaded and
jumped to (`pop rax`, `add rax, 5`, `jmp rax`: an indirect jump whose
targets are not listed, which the report assumes stays in its function).

What else this assumes (STACK in bcf.py): a function starts with nothing
below its stack pointer in use; it uses no value left in memory it has not
written as a pointer (a load from such memory is a plain ld_ symbol, even
in the frame or above it); callees use the callee-saved registers only to
restore them (a call does not count them as read), and keep no address in
the caller's frame that it did not pass to them, such as that of a stack
argument, after they return (the stack pointer is not counted as passed).
"""

from angr import claripy

from .common import same

FRAME_PREFIXES = ("fphi_", "fld_")
RAISES = 8  # times the bound of a merged stack pointer may rise
MASK = (1 << 64) - 1


def split(e):
    """(symbol name, signed offset) if e is a 64-bit symbol plus a
    constant, else None."""
    if e.size() != 64:
        return None
    off, base = 0, None
    work = [(e, 1)]
    while work:
        x, sign = work.pop()
        if x.op == "BVV":
            off += sign * x.concrete_value
        elif x.op == "BVS":
            if base is not None or sign != 1:
                return None
            base = next(iter(x.variables))
        elif x.op == "__add__":
            work.extend((a, sign) for a in x.args)
        elif x.op == "__sub__" and len(x.args) == 2:
            work.append((x.args[0], sign))
            work.append((x.args[1], -sign))
        else:
            return None
    if base is None:
        return None
    off &= MASK
    return base, off - (1 << 64) if off >> 63 else off


def _size(v):
    return v.size() // 8


class Frames:
    """The frames of one solve: which symbols are the stack pointers at
    function starts, and the rules above."""

    def __init__(self, sp, callee_saved, ret_slot=0, red_zone=0,
                 libc=None, args=(), result=None):
        self.sp = sp                    # angr name of the stack pointer
        self.callee_saved = callee_saved
        # The PLT stubs of the standard functions under the assumption of
        # libc.py ({stub: name}; empty if it is not made), the integer
        # argument registers and the result register.
        self.libc = libc or {}
        self.args, self.result = args, result
        # Bytes below the stack pointer that keep their value (x86-64).
        self.red_zone = red_zone
        # Bytes of the return address at the stack pointer of a function's
        # start (x86-64: the call pushed it; ARM64: none, it is in x30),
        # and the frames whose function stores there (`moved`).
        self.ret_slot = ret_slot
        self.moved = set()
        self.bases = set()              # stack pointer symbols of frames
        # Merged stack pointer symbol -> (base, offset): its value is at
        # most base + offset; None if not known. A bound only rises while
        # the propagation runs, and then the blocks that read it run
        # again: `readers` (symbol -> blocks), filled while `reading` is
        # the block being run.
        self.bounds = {}
        self.raised = {}                # symbol -> times its bound rose
        self.readers = {}
        self.reading = None
        self.stale = set()              # readers of a bound that rose

    def upper(self, e):
        """(base, offset) if e is at most base + offset, for the stack
        pointer at a function start `base`: e is that plus a constant, or
        a merged stack pointer with a bound plus a constant."""
        loc = split(e)
        if loc is None:
            return None
        sym, off = loc
        if sym in self.bases:
            return loc
        if self.reading is not None:
            self.readers.setdefault(sym, set()).add(self.reading)
        bound = self.bounds.get(sym)
        return None if bound is None else (bound[0], bound[1] + off)

    def derived(self, v):
        """v may be an address in a frame."""
        return any(n in self.bases or n.startswith(FRAME_PREFIXES)
                   for n in v.variables)

    # The state of one execution: state.globals["slots"] is a dict
    # {(base, offset): value}, replaced and never changed in place (angr
    # copies globals shallowly), and state.globals["escaped"] a bool.

    @staticmethod
    def start(st, slots, escaped):
        st.globals["slots"] = {} if escaped else dict(slots)
        st.globals["escaped"] = escaped

    @staticmethod
    def _escape(s):
        s.globals["slots"] = {}
        s.globals["escaped"] = True

    def _kill(self, s, keys):
        """Drop the slots at keys; the frame escapes if one may hold an
        address in a frame."""
        if not keys:
            return
        slots = s.globals["slots"]
        if any(self.derived(slots[k]) for k in keys):
            self._escape(s)
        else:
            s.globals["slots"] = {k: v for k, v in slots.items()
                                  if k not in keys}

    def reads_frame(self, address):
        """Whether a load at address may read a frame: load() answers
        it (for any other address it returns a fresh symbol)."""
        return self._locate(address) is not None or self.derived(address)

    def _locate(self, address):
        """(base, offset) if address is at a known offset from the stack
        pointer at a function start."""
        loc = split(address)
        if loc is None or loc[0] not in self.bases:
            return None
        return loc

    @staticmethod
    def _overlapping(slots, base, off, n):
        return [k for k, v in slots.items()
                if k[0] == base and k[1] < off + n
                and off < k[1] + _size(v)]

    def store(self, s, address, data, n, condition):
        loc = self._locate(address)
        if (loc is not None and loc[1] < self.ret_slot
                and loc[1] + n > 0):
            # Into the return address: the return may go elsewhere than
            # after the call (bcf.py, Graph.move_returns).
            self.moved.add(loc[0])
        if s.globals["escaped"]:
            return
        slots = s.globals["slots"]
        derived = self.derived(data)
        if loc is not None:
            base, off = loc
            hit = self._overlapping(slots, base, off, n)
            if off + n > 0 or not (condition is None or condition.is_true()):
                # Above the frame (the return address, stack arguments,
                # the caller's frame), or perhaps not written.
                self._kill(s, hit)
                if derived:
                    self._escape(s)
                return
            # A slot overwritten in part keeps the rest, unknown.
            self._kill(s, [k for k in hit
                           if k[1] < off or off + n < k[1] + _size(slots[k])])
            if s.globals["escaped"]:
                return
            slots = {k: v for k, v in s.globals["slots"].items()
                     if k not in hit}
            slots[(base, off)] = data
            s.globals["slots"] = slots
        elif self.derived(address):
            # Somewhere in a frame: every slot the store may reach, which
            # is every one unless the address has a bound.
            top = self.upper(address)
            self._kill(s, [k for k in slots
                           if top is None or k[0] != top[0]
                           or k[1] < top[1] + n])
            if derived:
                self._escape(s)
        elif derived:
            self._escape(s)

    def load(self, s, n, address, symbol):
        """The value of an n-byte load at address; symbol(prefix) makes a
        fresh one, named prefix + a name for the load."""
        if s.globals["escaped"]:
            return symbol("ld_")
        slots = s.globals["slots"]
        loc = self._locate(address)
        if loc is not None:
            base, off = loc
            if off + n > 0:  # above the frame: no slot there
                return symbol("ld_")
            for (b, o), v in slots.items():
                if b == base and o <= off and off + n <= o + _size(v):
                    if _size(v) == n:
                        return v
                    lo = (off - o) * 8
                    return v[lo + n * 8 - 1:lo]
            hit = self._overlapping(slots, base, off, n)
            if hit:
                derived = any(self.derived(slots[k]) for k in hit)
                return symbol("fld_" if derived else "ld_")
            # Memory nobody wrote: it keeps the value read (below the
            # stack pointer, the slot is dropped at the next instruction).
            v = symbol("ld_")
            s.globals["slots"] = {**slots, (base, off): v}
            return v
        if self.derived(address):
            # In a frame at an unknown offset: it may read any slot, but
            # for those that start above the address's bound plus n.
            top = self.upper(address)
            if any(self.derived(v)
                   and (top is None or k[0] != top[0] or k[1] < top[1] + n)
                   for k, v in slots.items()):
                return symbol("fld_")
        return symbol("ld_")

    def below_sp(self, s):
        """Kill the slots that may be below the stack pointer and its red
        zone."""
        if s.globals["escaped"] or not s.globals["slots"]:
            return
        top = self.upper(s.regs.sp)
        self._kill(s, [k for k in s.globals["slots"]
                       if top is None or k[0] != top[0]
                       or k[1] < top[1] - self.red_zone])
        # With the stack pointer back at the frame's start (and, on
        # x86-64, past its red zone), the frame is freed: every byte of it
        # is below the stack pointer, where it may change at any time, so
        # nothing can be read from it any more that its stores before
        # decided. An escape here, at the drop of slots that held
        # addresses in the frame (escaped was false before: the return
        # above), then lets out nothing. The prover still lets the frame
        # escape (a load from there may return the address); the
        # threading's liveness of frame bytes need not (deflat.py,
        # _summarize).
        loc = self._locate(s.regs.sp)
        if (s.globals["escaped"] and loc is not None
                and loc[1] >= self.red_zone):
            s.globals["freed"] = True

    def cover(self, name, value):
        """Raise the bound of the merged stack pointer `name` so that it
        covers value, one of the values merged (None: unknown). True if
        the bound of a symbol that has one changed."""
        bound = None if value is None else self.upper(value)
        if name not in self.bounds:
            self.bounds[name] = bound
            self.raised[name] = 0
            return False
        old = self.bounds[name]
        if old is None:
            return False
        if bound is None or bound[0] != old[0]:
            self.bounds[name] = None
        elif bound[1] <= old[1]:
            return False
        else:
            # A loop that frees more than it allocates would raise the
            # bound for ever.
            self.raised[name] += 1
            self.bounds[name] = ((old[0], bound[1])
                                 if self.raised[name] <= RAISES else None)
        self.stale |= self.readers.get(name, set())
        return True

    def cover_way(self, name, value):
        """Cover, in the bound of the merged slot value `name`, one of the
        values merged into it. A value that is no address in a frame is
        left out: it is never written through as one (the assumptions
        above), so it does not raise what a store through the merged value
        may write."""
        if value is None or not self.derived(value):
            return
        if name in value.variables:
            if value.op == "BVS":  # the merged value itself
                return
            value = None
        self.cover(name, value)

    def slot_phi(self, prefix, block, key, size, *ways):
        """The value of the slot `key` on entry to `block` where `ways`
        (the values it has on the ways in) are merged. Every value an
        fphi_ symbol takes is covered by its bound."""
        sym = self.phi_symbol(prefix, block, key, size)
        if prefix == "fphi_":
            name = next(iter(sym.variables))
            for v in ways:
                self.cover_way(name, v)
        return sym

    def call_escapes(self, values, slots):
        """True if the frame escapes at a call made with these register
        values and slots."""
        if any(self.derived(v) for v in slots.values()):
            return True
        return any(self.derived(v) for r, v in values.items()
                   if r not in self.callee_saved and r != self.sp
                   and not r.startswith("cc_"))

    def after_call(self, values, slots, target, site):
        """What a call to target made with these register values and slots
        does to the frame: (escaped, the slots after it, whether its
        result may be an address in a frame, whether an address in a frame
        is passed to it). site: where the call returns.

        A call to a standard function under the assumption of libc.py
        reads and writes the frame only through the addresses passed to it
        (in its prototype's argument registers, or in a slot for a
        variadic one, which may read stack arguments), and keeps none.
        The slots it may write are dropped; one that may hold an address
        in a frame keeps that it may (a fresh fld_ symbol), as nothing
        moves that address elsewhere in the frame: but for a function that
        copies memory, given an address in the frame, which makes the frame
        escape. Any other call: call_escapes, and every slot dropped."""
        name = self.libc.get(target)
        if name is None:
            return self.call_escapes(values, slots), {}, False, False
        from .libc import COPIES, PROTOTYPES, RETURNS

        n = PROTOTYPES[name]
        stack = n is None or n > len(self.args)  # may read stack arguments
        regs = self.args if stack else self.args[:n]
        kept = {k: v for k, v in slots.items() if self.derived(v)}
        passed = (any(self.derived(values[r]) for r in regs)
                  or (stack and bool(kept)))
        if passed and kept and name in COPIES:
            return True, {}, False, True
        after = {k: self.phi_symbol("fld_", site, k, v.size())
                 for k, v in kept.items()}
        return False, after, passed and name in RETURNS, passed

    def merge(self, cur, inc, phi):
        """The slots on entry to a block whose ways in so far give cur and
        a new way gives inc; phi(prefix, key, size, *ways) makes a merged
        value of ways.
        None if the frame escapes."""
        out = {}
        for k in cur.keys() | inc.keys():
            a, b = cur.get(k), inc.get(k)
            derived = any(v is not None and self.derived(v) for v in (a, b))
            if a is not None and b is not None:
                if a.size() != b.size():
                    # TODO: a slot written with two sizes (not seen yet).
                    if derived:
                        return None
                    continue
                out[k] = a if same(a, b) else phi(
                    "fphi_" if derived else "phi_", k, a.size(), a, b)
            elif derived:
                # Recorded on one way only: unknown, but it may hold an
                # address in a frame.
                v = a if a is not None else b
                out[k] = phi("fphi_", k, v.size(), v)
        return out

    @staticmethod
    def phi_symbol(prefix, block, key, size):
        base, off = key
        return claripy.BVS(f"{prefix}{block:x}_{base}@{off}", size,
                           explicit_name=True)
