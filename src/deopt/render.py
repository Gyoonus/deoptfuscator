"""Text an agent reads: classes and their bytecode, with the recovered names
substituted and every app class, method and field tagged with its id."""

import re

from .program import norm

# A class descriptor, optionally followed by a member: "->name(args)ret"
# (androguard puts spaces between the arguments) or "->name type".
REF = re.compile(r"(L[^;\s]+;)(?:->([^\s(]+)(\([^)]*\)\S+| \S+))?")
TYPE_REF = re.compile(r"L[^;\s]+;")
BRANCH = re.compile(r"([-+][0-9a-f]+)h$")  # androguard: "{:+04x}h"


class Renderer:
    def __init__(self, program, names):
        self.p, self.n = program, names

    def type(self, t):
        return self.n.cls(t, self.p.classes)

    def types(self, text):
        return TYPE_REF.sub(lambda m: self.type(m.group(0)), text)

    def key(self, member):
        """A member's key with the recovered names."""
        sep = "" if member.kind == "method" else ":"
        return (f"{self.type(member.cls)}->{self.n.member(member)}{sep}"
                f"{self.types(member.desc)}")

    def label(self, x):
        """"id descriptor-or-key" of a class or member."""
        if hasattr(x, "kind"):
            return f"{x.id} {self.key(x)}"
        return f"{x.id} {self.type(x.name)}"

    def instruction(self, op, text):
        """One instruction's operands with names substituted, and the id of
        the app member (or else class) it refers to, or None. One pass, so
        that a substituted name is never substituted again."""
        if op.startswith("const-string"):
            return text.replace("\r", "\\r").replace("\n", "\\n"), None
        members, classes = [], []

        def sub(m):
            owner, name, rest = m.groups()
            if name is None:
                if owner in self.p.classes:
                    classes.append(self.p.classes[owner].id)
                return self.type(owner)
            if rest.startswith("("):
                rest = norm(rest)
                target = self.p.resolve_method(owner, name, rest)
            else:  # shown as in smali: "->name:type"
                rest = ":" + rest.strip()
                target = self.p.resolve_field(owner, name, rest[1:])
            if target is not None:
                name = self.n.member(target)
                members.append(target.id)
            return f"{self.type(owner)}->{name}{self.types(rest)}"

        text = REF.sub(sub, text)
        ids = members or classes
        return text, (ids[0] if ids else None)

    def method_code(self, m, refs=True):
        """A method's instructions; with `refs`, each line that refers to an
        app class or member ends with its id."""
        lines, offset = [], 0
        for ins in m.encoded.get_instructions():
            op = ins.get_name()
            out = self.p.output(m, ins)
            if op.startswith(("if-", "goto")):
                b = BRANCH.search(out)
                if b:  # relative branch offset -> absolute label
                    out = out[:b.start()] + \
                        f":{offset + int(b.group(1), 16):04x}"
            text, ref = self.instruction(op, out)
            line = f"      {offset:04x}: {op} {text}".rstrip()
            lines.append(f"{line}  # {ref}" if ref and refs else line)
            offset += ins.get_length() // 2
        return lines

    def class_header(self, k, components=None):
        shown = self.type(k.name)
        head = f"class {k.id} {k.flags + ' ' if k.flags else ''}{shown}"
        if k.super:
            head += f" extends {self.type(k.super)}"
        if k.interfaces:
            head += " implements " + ", ".join(map(self.type, k.interfaces))
        notes = []
        if shown != k.name:
            notes.append(f"was {k.name}")
        if components and k.name in components:
            notes.append(f"manifest {components[k.name]}")
        return head + (f"  // {' | '.join(notes)}" if notes else "")

    def member_line(self, m):
        shown = self.n.member(m)
        flags = f"{m.flags} " if m.flags else ""
        sep = "" if m.kind == "method" else ":"
        line = f"  {m.kind} {m.id} {flags}{shown}{sep}{self.types(m.desc)}"
        notes = []
        if shown != m.name:
            notes.append(f"was {m.name}")
        if m.kind == "method":
            over = self.p.overrides(m)
            if isinstance(over, str):  # same name and descriptor: the
                notes.append("overrides " + over.split("->")[0])  # owner
            elif over is not None:
                notes.append(f"overrides {over.id}")
        source = self.n.source(m)
        if source:
            notes.append(f"suggested by {source}")
        note = self.n.note(m)
        if note:
            notes.append(note)
        return line + (f"  // {' | '.join(notes)}" if notes else "")

    def render_class(self, k, outline=False, only=None, components=None):
        lines = [self.class_header(k, components)]
        if only is None:
            for f in sorted(k.fields.values(), key=_by_id):
                lines.append(self.member_line(f))
        for m in sorted(k.methods.values(), key=_by_id):
            if only is not None and m is not only:
                continue
            lines.append(self.member_line(m))
            if not outline and m.encoded.get_code() is not None:
                lines += self.method_code(m)
        return lines


def _by_id(member):
    return int(member.id[1:])
