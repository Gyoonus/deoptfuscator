"""Operands of the dex 038 and 039 instructions, read from the dex file.

androguard 4 does not read the call site and method handle sections. It
shows the operand of invoke-custom and const-method-type as "None", those of
invoke-polymorphic as two numbers, and that of const-method-handle as the
method with the handle's index, which is another member. DexRefs reads those
sections and gives the operands as androguard gives other references:
"Lowner;->name(args)ret" for a method and "Lowner;->name type" for a field.
"""

import struct

TYPE_CALL_SITE_ID_ITEM = 0x0007
TYPE_METHOD_HANDLE_ITEM = 0x0008
# method_handle_item's method_handle_type, by value; the first four name a
# field, the others a method.
METHOD_HANDLE_KINDS = ("static-put", "static-get", "instance-put",
                       "instance-get", "invoke-static", "invoke-instance",
                       "invoke-constructor", "invoke-direct",
                       "invoke-interface")
NEW_OPS = ("invoke-custom", "invoke-custom/range", "invoke-polymorphic",
           "invoke-polymorphic/range", "const-method-handle",
           "const-method-type")


def _uleb128(data, offset):
    value = shift = 0
    while True:
        byte = data[offset]
        offset += 1
        value |= (byte & 0x7F) << shift
        shift += 7
        if byte < 0x80:
            return value, offset


class DexRefs:
    def __init__(self, data, cm):
        self.data, self.cm = data, cm
        sections = self._sections()
        self.method_handles = [
            self._method_handle(*struct.unpack_from("<HHHH", data, off + 8 * i))
            for off, count in [sections.get(TYPE_METHOD_HANDLE_ITEM, (0, 0))]
            for i in range(count)]
        self.call_sites = [
            self._call_site(struct.unpack_from("<I", data, off + 4 * i)[0])
            for off, count in [sections.get(TYPE_CALL_SITE_ID_ITEM, (0, 0))]
            for i in range(count)]

    def _sections(self):
        """Map list entries: type -> (offset, count)."""
        (map_off,) = struct.unpack_from("<I", self.data, 0x34)
        (size,) = struct.unpack_from("<I", self.data, map_off)
        out = {}
        for i in range(size):
            kind, _, count, offset = struct.unpack_from(
                "<HHII", self.data, map_off + 4 + 12 * i)
            out[kind] = (offset, count)
        return out

    def method(self, idx):
        m = self.cm.get_method_ref(idx)
        return f"{m.get_class_name()}->{m.get_name()}{m.get_descriptor()}"

    def proto(self, idx):
        return "".join(self.cm.get_proto(idx))

    def _method_handle(self, kind, _, ref, __):
        """(kind, reference) of a method_handle_item."""
        name = (METHOD_HANDLE_KINDS[kind] if kind < len(METHOD_HANDLE_KINDS)
                else f"method-handle-type-{kind}")
        if kind < 4:
            owner, desc, field = self.cm.get_field(ref)
            return name, f"{owner}->{field} {desc}"
        return name, self.method(ref)

    def handle_text(self, idx):
        kind, ref = self.method_handles[idx]
        return f"{kind}@{ref}"

    def _value(self, offset):
        """An encoded_value: (value type, raw value, text, next offset)."""
        head = self.data[offset]
        offset += 1
        kind, arg = head & 0x1F, head >> 5
        if kind == 0x1C:  # VALUE_ARRAY
            values, offset = self._array(offset)
            return kind, None, "{" + ", ".join(values) + "}", offset
        if kind == 0x1E:  # VALUE_NULL
            return kind, None, "null", offset
        if kind == 0x1F:  # VALUE_BOOLEAN
            return kind, arg, str(bool(arg)).lower(), offset
        if kind == 0x1D:  # VALUE_ANNOTATION: not allowed in a call site
            raise ValueError("annotation in a call site")
        raw = int.from_bytes(self.data[offset:offset + arg + 1], "little")
        offset += arg + 1
        if kind == 0x17:  # VALUE_STRING
            text = '"' + self.cm.get_string(raw) + '"'
        elif kind == 0x18:  # VALUE_TYPE
            text = self.cm.get_type(raw)
        elif kind == 0x15:  # VALUE_METHOD_TYPE
            text = self.proto(raw)
        elif kind == 0x16:  # VALUE_METHOD_HANDLE
            text = self.handle_text(raw)
        elif kind in (0x00, 0x02, 0x04, 0x06):  # byte, short, int, long
            bits = 8 * (arg + 1)
            text = str(raw - (1 << bits) if raw >> (bits - 1) else raw)
        else:
            text = f"value-type-0x{kind:02x}:0x{raw:x}"
        return kind, raw, text, offset

    def _array(self, offset, raw=False):
        """The values of an encoded_array, as text (with `raw`, as
        (value type, raw value, text) tuples), and the next offset."""
        size, offset = _uleb128(self.data, offset)
        values = []
        for _ in range(size):
            kind, value, text, offset = self._value(offset)
            values.append((kind, value, text) if raw else text)
        return values, offset

    def _call_site(self, offset):
        """A call_site_item: (bootstrap method handle index, texts of the
        method name, the method type and the extra arguments)."""
        values, _ = self._array(offset, raw=True)
        kind, bootstrap, _ = values[0]
        if kind != 0x16:  # VALUE_METHOD_HANDLE
            raise ValueError("call site without a bootstrap method handle")
        return bootstrap, [text for _, _, text in values[1:]]

    def call_site_text(self, idx):
        bootstrap, values = self.call_sites[idx]
        kind, ref = self.method_handles[bootstrap]
        target = ref if kind == "invoke-static" else f"{kind}@{ref}"
        return f"call_site_{idx}({', '.join(values)})@{target}"

    def bootstrap(self, idx):
        """The bootstrap method of call site `idx`: (kind, reference)."""
        return self.method_handles[self.call_sites[idx][0]]


def registers(ins):
    """An instruction's registers, as androguard writes them."""
    if hasattr(ins, "CCCC") and hasattr(ins, "NNNN"):  # range forms
        if ins.AA == 0:
            return ""
        if ins.CCCC == ins.NNNN:
            return f"v{ins.CCCC}"
        return f"v{ins.CCCC} ... v{ins.NNNN}"
    if hasattr(ins, "C") and hasattr(ins, "A"):  # 35c, 45cc
        return ", ".join(f"v{getattr(ins, r)}" for r in "CDEFG"[:ins.A])
    return f"v{ins.AA}"


def output(refs, ins):
    """The instruction's operands, with the references of NEW_OPS read
    from the dex file."""
    op = ins.get_name()
    if refs is None or op not in NEW_OPS:
        return ins.get_output()
    if op.startswith("invoke-custom"):
        ref = refs.call_site_text(ins.BBBB)
    elif op.startswith("invoke-polymorphic"):
        ref = f"{refs.method(ins.BBBB)}, {refs.proto(ins.HHHH)}"
    elif op == "const-method-handle":
        ref = refs.handle_text(ins.BBBB)
    else:
        ref = refs.proto(ins.BBBB)
    regs = registers(ins)
    return f"{regs}, {ref}" if regs else ref


def reference(refs, ins):
    """(kind, reference) of the member a NEW_OPS instruction names, or None:
    the bootstrap method of invoke-custom, the method of invoke-polymorphic
    and the target of const-method-handle."""
    op = ins.get_name()
    if refs is None or op not in NEW_OPS:
        return None
    if op.startswith("invoke-custom"):
        return refs.bootstrap(ins.BBBB)
    if op.startswith("invoke-polymorphic"):
        return "invoke-virtual", refs.method(ins.BBBB)
    if op == "const-method-handle":
        return refs.method_handles[ins.BBBB]
    return None
