"""Names an agent (or a person) gives to obfuscated classes and members.

They are kept in a JSON file next to the APK, `<app>.names.json`, shared by
`app.apk` and `app_deobfuscated.apk`: the keys are the identifiers in the
APK, which deobfuscation does not change. Nothing is written into the APK;
the names are substituted wherever code is shown, and can be exported as a
ProGuard mapping.
"""

import json
import os
import re
import tempfile

JAVA_KEYWORDS = frozenset("""
abstract assert boolean break byte case catch char class const continue
default do double else enum extends final finally float for goto if
implements import instanceof int interface long native new package private
protected public return short static strictfp super switch synchronized this
throw throws transient try void volatile true false null
""".split())  # noqa: SIM905
# Fine as method, field and package names, but not as type names (JLS 3.9).
RESTRICTED_TYPE_NAMES = frozenset({"permits", "record", "sealed", "var",
                                   "yield"})
PRIMITIVES = {"V": "void", "Z": "boolean", "B": "byte", "S": "short",
              "C": "char", "I": "int", "J": "long", "F": "float",
              "D": "double"}


class RenameError(Exception):
    pass


def names_path(apk):
    """`dir/app.names.json` for `dir/app.apk` and
    `dir/app_deobfuscated.apk`."""
    folder, base = os.path.split(os.path.abspath(apk))
    stem = re.sub(r"\.(apk|dex|zip|jar)$", "", base, flags=re.IGNORECASE)
    stem = re.sub(r"_deobfuscated$", "", stem)
    return os.path.join(folder, stem + ".names.json")


def check_identifier(name, what):
    # Java identifiers may contain '$', and javac's own names do (this$0,
    # val$x, $VALUES, access$000); Python's do not.
    if not name.replace("$", "_").isidentifier() or name in JAVA_KEYWORDS \
            or what == "class" and name in RESTRICTED_TYPE_NAMES:
        raise RenameError(f"{name!r} is not a valid Java {what} name")


def split_class(desc):
    """"Lpkg/Outer$Inner;" -> ("pkg", "Outer$Inner")."""
    body = desc[1:-1]
    pkg, _, simple = body.rpartition("/")
    return pkg, simple


class Names:
    def __init__(self, path):
        self.path = path
        self.data = {"classes": {}, "methods": {}, "fields": {}}
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                loaded = json.load(f)
            for kind in self.data:
                self.data[kind] = loaded.get(kind, {})

    def save(self):
        folder = os.path.dirname(self.path)
        fd, tmp = tempfile.mkstemp(prefix=".names-", dir=folder)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(self.data, f, ensure_ascii=False, indent=1,
                      sort_keys=True)
            f.write("\n")
        os.replace(tmp, self.path)

    def counts(self):
        return {kind: len(v) for kind, v in self.data.items()}

    # ---- lookups ---------------------------------------------------------

    def cls(self, desc, classes=None):
        """Display descriptor of a class. An inner class follows its outer
        class's name (Lo/a$1; is shown as Lcom/x/Foo$1; once Lo/a; is
        Lcom/x/Foo;); `classes`, if given, limits that to app classes."""
        if not desc.startswith("L"):
            return desc
        entry = self.data["classes"].get(desc)
        pkg, simple = split_class(desc)
        if "$" in simple:
            outer_simple, inner = simple.rsplit("$", 1)
            outer = f"L{pkg}/{outer_simple};" if pkg else f"L{outer_simple};"
            if classes is None or outer in classes:
                shown_outer = self.cls(outer, classes)
                if entry or shown_outer != outer:
                    inner = entry["name"] if entry else inner
                    return f"{shown_outer[:-1]}${inner};"
        if not entry:
            return desc
        pkg = entry.get("package", pkg)
        return f"L{pkg}/{entry['name']};" if pkg else f"L{entry['name']};"

    def member(self, member):
        """Display name of a Member."""
        entry = self.data[member.kind + "s"].get(member.key)
        return entry["name"] if entry else member.name

    def note(self, member):
        entry = self.data[member.kind + "s"].get(member.key)
        return entry.get("note", "") if entry else ""

    def source(self, member):
        """The model that suggested a member's name ("" if a person or an
        agent gave it)."""
        entry = self.data[member.kind + "s"].get(member.key)
        return entry.get("source", "") if entry else ""

    def named(self, x):
        """Whether a class (descriptor) or Member has a recorded name."""
        if isinstance(x, str):
            return x in self.data["classes"]
        return x.key in self.data[x.kind + "s"]

    # ---- renaming --------------------------------------------------------

    def rename_class(self, program, k, new, note="", source=""):
        """Rename a class. `new` is a simple name ("Foo": the package stays)
        or a qualified one ("com.x.Foo"); "" removes the name. `source` is
        the model that suggested the name, if one did; a suggestion's note
        does not outlive it."""
        if not new:
            self.data["classes"].pop(k.name, None)
            return f"{k.id}: name removed, shown as {self.cls(k.name)}"
        new = new.strip()
        if new.startswith("L") and new.endswith(";"):
            new = new[1:-1]
        new = new.replace(".", "/")
        pkg, _, simple = new.rpartition("/")
        check_identifier(simple, "class")
        for part in filter(None, pkg.split("/")):
            check_identifier(part, "package")
        if "$" in simple:
            raise RenameError("give the simple name without '$': an inner "
                              "class's name follows its outer class's")
        before = self.data["classes"].get(k.name)
        entry = {"name": simple}
        _, old_simple = split_class(k.name)
        if pkg:
            outer = k.name.rsplit("$", 1)[0] + ";"
            if "$" in old_simple and outer in program.classes:
                raise RenameError(
                    f"{k.name} is an inner class of {outer}: give only a "
                    "simple name; its package follows the outer class")
            entry["package"] = pkg
        elif before and "package" in before:  # a simple name keeps the
            entry["package"] = before["package"]  # package given earlier
        if note or before and before.get("note") and not before.get("source"):
            entry["note"] = note or before["note"]
        if source:
            entry["source"] = source
        self.data["classes"][k.name] = entry
        shown = self.cls(k.name, program.classes)
        clash = [c for c in program.classes
                 if c != k.name and self.cls(c, program.classes) == shown]
        if clash or program.platform.get(shown) is not None:
            if before is None:
                del self.data["classes"][k.name]
            else:
                self.data["classes"][k.name] = before
            other = program.classes[clash[0]].id if clash else "the platform"
            raise RenameError(f"{shown} is already a class ({other})")
        return f"{k.id}: {k.name} is now shown as {shown}"

    def rename_member(self, program, m, new, note="", source=""):
        """Rename a method (with the methods it must share a name with) or
        a field; "" removes the name. `source` as for rename_class."""
        kind = m.kind
        table = self.data[kind + "s"]
        if kind == "method":
            if m.name.startswith("<"):
                raise RenameError("constructors and static initializers "
                                  "cannot be renamed")
            group, fixed = program.family(m)
            if fixed:
                raise RenameError(
                    f"{m.id} overrides the platform method {fixed}: its name "
                    "is fixed by the platform (and was not obfuscated)")
        else:
            group = {m}
        if not new:
            for g in group:
                table.pop(g.key, None)
            return f"{m.id}: name removed ({len(group)} {kind}s)"
        new = new.strip()
        check_identifier(new, kind)
        for g in group:
            for other in self._neighbours(program, g):
                if other not in group and self.member(other) == new and \
                        (kind == "field" or other.desc == g.desc):
                    raise RenameError(
                        f"{other.id} {other.key} is already named {new!r}"
                        + ("" if kind == "field" else
                           " with the same descriptor"))
        for g in group:
            old = table.get(g.key, {})
            note_g = note or ("" if old.get("source") else old.get("note", ""))
            table[g.key] = {"name": new,
                            **({"note": note_g} if note_g else {}),
                            **({"source": source} if source else {})}
        ids = ", ".join(sorted((g.id for g in group), key=_id_number))
        what = f"{kind} {m.id}" if len(group) == 1 else \
            f"{len(group)} methods that override one another ({ids})"
        return f"renamed {what} to {new!r}"

    def _neighbours(self, program, m):
        """Members whose name must differ from `m`'s: the other fields of
        its class, or the methods of its class and, for a method that can
        be overridden, of the app classes above and below it."""
        k = program.classes[m.cls]
        if m.kind == "field":
            return [f for f in k.fields.values() if f is not m]
        out = [x for x in k.methods.values() if x is not m]
        if m.virtual:
            for c in (*program.supertypes(m.cls), *program.subclasses(m.cls)):
                if c in program.classes:
                    out += [x for x in program.classes[c].methods.values()
                            if x.virtual]
        return out

    # ---- export ----------------------------------------------------------

    def java_type(self, desc, classes):
        dims = len(desc) - len(desc.lstrip("["))
        base = desc[dims:]
        name = PRIMITIVES.get(base) or \
            self.cls(base, classes)[1:-1].replace("/", ".")
        return name + "[]" * dims

    def proguard(self, program):
        """The names as a ProGuard mapping: recovered name -> name in the
        APK."""
        lines = [(f"# Names recovered for {os.path.basename(program.path)}"
                  " (recovered -> as in the APK), written by deoptfuscator")]
        for name in sorted(program.classes):
            k = program.classes[name]
            renamed = [m for m in (*k.fields.values(), *k.methods.values())
                       if self.member(m) != m.name]
            shown = self.cls(name, program.classes)
            if shown == name and not renamed:
                continue
            lines.append(f"{shown[1:-1].replace('/', '.')} -> "
                         f"{name[1:-1].replace('/', '.')}:")
            for m in renamed:
                if m.kind == "field":
                    lines.append(f"    {self.java_type(m.desc, program.classes)}"
                                 f" {self.member(m)} -> {m.name}")
                else:
                    args, ret = m.desc[1:].split(")")
                    params = ",".join(self.java_type(a, program.classes)
                                      for a in split_params(args))
                    lines.append(f"    {self.java_type(ret, program.classes)}"
                                 f" {self.member(m)}({params}) -> {m.name}")
        return "\n".join(lines) + "\n"


def split_params(args):
    """"ILjava/lang/String;[J" -> ["I", "Ljava/lang/String;", "[J"]."""
    return re.findall(r"\[*(?:L[^;]+;|[VZBSCIJFD])", args)


def _id_number(member_id):
    return int(member_id[1:])
