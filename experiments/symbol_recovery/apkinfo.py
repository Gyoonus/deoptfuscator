"""Static program model of an APK for symbol-recovery experiments.

- `Program`: the classes, methods and fields defined in the APK's dex files,
  and per method the references its code makes (calls, field accesses, type
  uses, strings, resource IDs), resolved against the app's own class
  hierarchy and the Android platform.
- `Platform`: the Android SDK's android.jar (platform classes, including the
  java.* API), read with a minimal class-file parser: superclass, interfaces
  and declared members of each class.

Nothing is executed: dex files are parsed with androguard and android.jar
with the parser below.
"""

import re
import struct
import zipfile
from dataclasses import dataclass, field

try:  # androguard logs through loguru; keep the output quiet
    from loguru import logger

    logger.remove()
except ImportError:  # pragma: no cover
    pass

from androguard.core.apk import APK
from androguard.core.dex import DEX

ANDROID_JAR = "/usr/lib/android-sdk/platforms/android-23/android.jar"
ACC_PRIVATE, ACC_STATIC = 0x0002, 0x0008
ACC_INTERFACE, ACC_SYNTHETIC = 0x0200, 0x1000
RESOURCE_IDS = range(0x7F000000, 0x80000000)


def norm(desc):
    """androguard prints descriptors with spaces between parameters."""
    return desc.replace(" ", "")


# --------------------------------------------------------------------------
# android.jar


@dataclass
class PlatformClass:
    super: str = None
    interfaces: tuple = ()
    methods: frozenset = frozenset()  # (name, descriptor), non-private
    fields: frozenset = frozenset()  # (name, descriptor), non-private


def _parse_class(data):
    """Superclass, interfaces and non-private members of a class file."""
    pos = 10
    (count,) = struct.unpack_from(">H", data, 8)
    utf8, classes = {}, {}
    i = 1
    while i < count:
        tag = data[pos]
        pos += 1
        if tag == 1:
            (length,) = struct.unpack_from(">H", data, pos)
            utf8[i] = data[pos + 2:pos + 2 + length].decode("utf-8", "replace")
            pos += 2 + length
        elif tag == 7:
            (classes[i],) = struct.unpack_from(">H", data, pos)
            pos += 2
        elif tag in (5, 6):  # long, double: two slots
            pos += 8
            i += 1
        elif tag in (3, 4, 9, 10, 11, 12, 17, 18):
            pos += 4
        elif tag in (8, 16, 19, 20):
            pos += 2
        elif tag == 15:
            pos += 3
        else:
            raise ValueError(f"unknown constant pool tag {tag}")
        i += 1

    def cls(index):
        return "L" + utf8[classes[index]] + ";" if index else None

    _, _this, sup, n_if = struct.unpack_from(">HHHH", data, pos)
    pos += 8
    interfaces = tuple(cls(x) for x in
                       struct.unpack_from(">" + "H" * n_if, data, pos))
    pos += 2 * n_if
    members = []
    for _ in range(2):  # fields, then methods
        (n,) = struct.unpack_from(">H", data, pos)
        pos += 2
        found = set()
        for _ in range(n):
            access, name, desc, n_attr = struct.unpack_from(">HHHH", data, pos)
            pos += 8
            for _ in range(n_attr):
                (length,) = struct.unpack_from(">I", data, pos + 2)
                pos += 6 + length
            if not access & ACC_PRIVATE:
                found.add((utf8[name], utf8[desc]))
        members.append(frozenset(found))
    return PlatformClass(cls(sup), interfaces, members[1], members[0])


class Platform:
    """Lazy index of the classes in android.jar."""

    def __init__(self, jar=ANDROID_JAR):
        self.zip = zipfile.ZipFile(jar)
        self.names = set(self.zip.namelist())
        self.cache = {}

    def get(self, cls):
        """`PlatformClass` for a type descriptor, or None if not in the jar."""
        if cls not in self.cache:
            path = cls[1:-1] + ".class" if cls.startswith("L") else None
            self.cache[cls] = (_parse_class(self.zip.read(path))
                               if path in self.names else None)
        return self.cache[cls]

    def supertypes(self, cls):
        """`cls` and all its platform supertypes, nearest first."""
        seen, todo = [], [cls]
        while todo:
            c = todo.pop(0)
            if c in seen or c is None:
                continue
            seen.append(c)
            info = self.get(c)
            if info:
                todo += [info.super, *info.interfaces]
        return seen


# --------------------------------------------------------------------------
# The app


@dataclass(eq=False)  # one object per method: hashed by identity
class Method:
    cls: str
    name: str
    desc: str
    access: int
    encoded: object = field(repr=False)

    @property
    def key(self):
        return f"{self.cls}->{self.name}{self.desc}"

    @property
    def static(self):
        return bool(self.access & ACC_STATIC)


@dataclass
class Class:
    name: str
    super: str
    interfaces: tuple
    methods: dict  # (name, desc) -> Method
    fields: dict  # name -> desc
    access: int = 0


@dataclass
class Refs:
    """What one method's code refers to."""
    app_calls: set = field(default_factory=set)
    platform_calls: set = field(default_factory=set)
    app_fields: set = field(default_factory=set)
    platform_fields: set = field(default_factory=set)
    platform_types: set = field(default_factory=set)
    strings: set = field(default_factory=set)
    resources: set = field(default_factory=set)


_FIELD_OPS = ("iget", "iput", "sget", "sput")
_TYPE_OPS = ("new-instance", "const-class", "check-cast", "instance-of",
             "new-array", "filled-new-array")


class Program:
    def __init__(self, apk_path, platform):
        self.platform = platform
        with zipfile.ZipFile(apk_path) as z:
            dexes = [DEX(z.read(n)) for n in sorted(z.namelist())
                     if re.fullmatch(r"classes\d*\.dex", n)]
            self._has_resources = "resources.arsc" in z.namelist()
        self.classes = {}
        for dex in dexes:
            for c in dex.get_classes():
                methods = {}
                for m in c.get_methods():
                    method = Method(c.get_name(), m.get_name(),
                                    norm(m.get_descriptor()),
                                    m.get_access_flags(), m)
                    methods[(method.name, method.desc)] = method
                fields = {f.get_name(): f.get_descriptor()
                          for f in c.get_fields()}
                self.classes[c.get_name()] = Class(
                    c.get_name(), c.get_superclassname(),
                    tuple(c.get_interfaces() or ()), methods, fields,
                    c.get_access_flags())
        self.path = apk_path
        self._apk = None
        self._refs = {}

    @property
    def apk(self):
        """androguard APK (manifest, resources), parsed on first use."""
        if self._apk is None:
            self._apk = APK(self.path)
        return self._apk

    # ---- hierarchy -------------------------------------------------------

    def supertypes(self, cls):
        """All supertypes of `cls` (app and platform), nearest first,
        excluding `cls` itself."""
        seen, todo = [], [cls]
        while todo:
            c = todo.pop(0)
            if c in seen or c is None:
                continue
            seen.append(c)
            if c in self.classes:
                info = self.classes[c]
                todo += [info.super, *info.interfaces]
            else:
                info = self.platform.get(c)
                if info:
                    todo += [info.super, *info.interfaces]
        return seen[1:]

    def platform_supertypes(self, cls):
        return [c for c in self.supertypes(cls) if c not in self.classes]

    def overridden_platform_method(self, method):
        """The platform method `method` overrides or implements, as
        "Lowner;->name(desc)", or None."""
        if method.static or method.access & ACC_PRIVATE or \
                method.name.startswith("<"):
            return None
        for c in self.platform_supertypes(method.cls):
            info = self.platform.get(c)
            if info and (method.name, method.desc) in info.methods:
                return f"{c}->{method.name}{method.desc}"
        return None

    def resolve_method(self, owner, name, desc):
        """("app" | "platform" | "unknown", declaring class)."""
        if owner.startswith("["):
            return "platform", "Ljava/lang/Object;"
        for c in [owner, *self.supertypes(owner)]:
            if c in self.classes:
                if (name, desc) in self.classes[c].methods:
                    return "app", c
            else:
                info = self.platform.get(c)
                if info and (name, desc) in info.methods:
                    return "platform", c
        return ("app", owner) if owner in self.classes else ("unknown", owner)

    def resolve_field(self, owner, name, desc):
        for c in [owner, *self.supertypes(owner)]:
            if c in self.classes:
                if self.classes[c].fields.get(name) == desc:
                    return "app", c
            else:
                info = self.platform.get(c)
                if info and (name, desc) in info.fields:
                    return "platform", c
        return ("app", owner) if owner in self.classes else ("unknown", owner)

    # ---- code ------------------------------------------------------------

    def methods(self):
        for c in self.classes.values():
            yield from c.methods.values()

    def refs(self, method):
        """`Refs` of a method's code (cached). Unresolvable references to
        classes outside both the app and android.jar count as platform."""
        if method.key in self._refs:
            return self._refs[method.key]
        r = Refs()
        if method.encoded.get_code() is not None:
            for ins in method.encoded.get_instructions():
                op = ins.get_name()
                out = ins.get_output()
                if op.startswith("invoke"):
                    ref = norm(out.split(", ")[-1])
                    owner, rest = ref.split("->", 1)
                    name, desc = rest[:rest.index("(")], rest[rest.index("("):]
                    kind, decl = self.resolve_method(owner, name, desc)
                    if kind == "app":
                        r.app_calls.add(f"{decl}->{name}{desc}")
                    else:
                        r.platform_calls.add(f"{decl}->{name}{desc}")
                elif op.startswith(_FIELD_OPS):
                    owner, rest = out.split(", ")[-1].split("->", 1)
                    name, desc = rest.split(" ", 1)
                    kind, decl = self.resolve_field(owner, name, desc)
                    target = r.app_fields if kind == "app" else \
                        r.platform_fields
                    target.add(f"{decl}->{name}:{desc}")
                elif op.startswith("const-string"):
                    r.strings.add(ins.get_raw_string())
                elif op.startswith(_TYPE_OPS):
                    t = out.split(", ")[-1].lstrip("[")
                    if t.startswith("L") and t not in self.classes:
                        r.platform_types.add(t)
                elif op.startswith("const") and not op.startswith(
                        ("const-wide", "const-class")):
                    try:
                        value = int(out.split(", ")[-1])
                    except ValueError:
                        continue
                    if self.is_resource(value):
                        r.resources.add(value)
        self._refs[method.key] = r
        return r

    # ---- manifest and resources -----------------------------------------

    def components(self):
        """Class descriptor -> manifest component kind."""
        out = {}
        for kind, names in (("activity", self.apk.get_activities()),
                            ("service", self.apk.get_services()),
                            ("receiver", self.apk.get_receivers()),
                            ("provider", self.apk.get_providers())):
            for n in names:
                out["L" + n.replace(".", "/") + ";"] = kind
        return out

    def is_resource(self, value):
        """Whether an int constant is one of the app's resource IDs: in the
        0x7f package range and, when the APK has a resource table, an entry
        of it (Integer.MAX_VALUE, 0x7fffffff, is in the range but is not a
        resource)."""
        if value not in RESOURCE_IDS:
            return False
        return not self._has_resources or \
            self.resource_type(value) is not None

    def resource_type(self, res_id):
        """Resource type ("layout", "string", ...) of a resource ID, or
        None. Entry names may have been stripped by the obfuscator."""
        name = self.apk.get_android_resources().get_resource_xml_name(res_id)
        m = re.match(r"@[^:]+:([^/]+)/", name or "")
        return m.group(1) if m else None
