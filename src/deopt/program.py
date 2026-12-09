"""Static model of an app's code: classes, members, bytecode and
cross-references, read from its dex files with androguard.

Nothing is executed. Every class, method and field gets a short id (c12,
m345, f6) that stays the same for the same file: classes are numbered in
descriptor order, members in (name, descriptor) order within their class.
"""

import os
import re
import threading
import zipfile
from collections import defaultdict
from dataclasses import dataclass, field

try:  # androguard logs through loguru; keep stdout and stderr quiet
    from loguru import logger

    logger.remove()
except ImportError:  # pragma: no cover
    pass

from androguard.core.dex import DEX

from . import dexrefs

from .platform import Platform

DEX_NAME = re.compile(r"classes\d*\.dex")
ACC_PRIVATE, ACC_STATIC = 0x0002, 0x0008
ACC_INTERFACE = 0x0200
FIELD_OPS = ("iget", "iput", "sget", "sput")
TYPE_OPS = ("new-instance", "const-class", "check-cast", "instance-of",
            "new-array", "filled-new-array")


def norm(desc):
    """androguard prints method descriptors with spaces between
    parameters."""
    return desc.replace(" ", "")


def dex_sort_key(name):
    number = name[len("classes"):-len(".dex")]
    return int(number) if number else 1


@dataclass(eq=False)  # one object per member: hashed by identity
class Member:
    kind: str  # "method" or "field"
    cls: str
    name: str
    desc: str
    access: int
    flags: str  # androguard's access flags string, e.g. "public static"
    id: str = ""
    encoded: object = field(default=None, repr=False)

    @property
    def key(self):
        sep = "" if self.kind == "method" else ":"
        return f"{self.cls}->{self.name}{sep}{self.desc}"

    @property
    def static(self):
        return bool(self.access & ACC_STATIC)

    @property
    def virtual(self):
        """Whether the method takes part in overriding."""
        return (self.kind == "method" and not self.static
                and not self.access & ACC_PRIVATE
                and not self.name.startswith("<"))


@dataclass(eq=False)
class Klass:
    name: str
    super: str
    interfaces: tuple
    access: int
    flags: str
    dex: str
    id: str = ""
    methods: dict = field(default_factory=dict)  # (name, desc) -> Member
    fields: dict = field(default_factory=dict)  # (name, desc) -> Member

    @property
    def interface(self):
        return bool(self.access & ACC_INTERFACE)


class Index:
    """Who refers to what, over the code of all methods."""

    def __init__(self):
        self.callers = defaultdict(set)  # Member (method) -> {Member}
        self.readers = defaultdict(set)  # Member (field) -> {Member}
        self.writers = defaultdict(set)
        self.type_users = defaultdict(set)  # class descriptor -> {Member}
        self.strings = defaultdict(set)  # string -> {Member}


class Program:
    def __init__(self, path, platform=None):
        self.path = os.path.abspath(path)
        self.platform = platform or Platform()
        self.classes = {}
        self.dex_files = []
        self._refs = {}  # dex name -> DexRefs
        for dex_name, data in _read_dex(self.path):
            self.dex_files.append(dex_name)
            dex = DEX(data)
            self._refs[dex_name] = dexrefs.DexRefs(data, dex.CM)
            for c in dex.get_classes():
                name = c.get_name()
                if name in self.classes:  # the first definition wins, as
                    continue  # in the runtime
                k = Klass(name, c.get_superclassname(),
                          tuple(c.get_interfaces() or ()),
                          c.get_access_flags(),
                          c.get_access_flags_string(), dex_name)
                for m in c.get_methods():
                    member = Member("method", name, m.get_name(),
                                    norm(m.get_descriptor()),
                                    m.get_access_flags(),
                                    m.get_access_flags_string(), encoded=m)
                    k.methods[(member.name, member.desc)] = member
                for f in c.get_fields():
                    member = Member("field", name, f.get_name(),
                                    f.get_descriptor(), f.get_access_flags(),
                                    f.get_access_flags_string(), encoded=f)
                    k.fields[(member.name, member.desc)] = member
                self.classes[name] = k
        self.by_id = {}
        counts = {"class": 0, "method": 0, "field": 0}
        for name in sorted(self.classes):
            k = self.classes[name]
            counts["class"] += 1
            k.id = f"c{counts['class']}"
            self.by_id[k.id] = k
            for kind, members in (("method", k.methods), ("field", k.fields)):
                for sig in sorted(members):
                    counts[kind] += 1
                    members[sig].id = f"{kind[0]}{counts[kind]}"
                    self.by_id[members[sig].id] = members[sig]
        self._index = None
        self._families = None
        self._children = None
        self._lock = threading.Lock()  # for the lazily built tables

    def output(self, m, ins):
        """The operands of instruction `ins` of method `m`, as androguard
        writes them, with those of the dex 038 and 039 instructions read
        from the dex file (see dexrefs)."""
        return dexrefs.output(self._refs.get(self.classes[m.cls].dex), ins)

    def reference(self, m, ins):
        """(kind, reference) of the member that a dex 038 or 039
        instruction of `m` names, or None (see dexrefs.reference)."""
        return dexrefs.reference(self._refs.get(self.classes[m.cls].dex), ins)

    # ---- hierarchy -------------------------------------------------------

    def supertypes(self, cls):
        """All supertypes of `cls`, app and platform, nearest first,
        excluding `cls` itself."""
        seen, todo = [], [cls]
        while todo:
            c = todo.pop(0)
            if c is None or c in seen:
                continue
            seen.append(c)
            if c in self.classes:
                todo += [self.classes[c].super, *self.classes[c].interfaces]
            else:
                info = self.platform.get(c)
                if info:
                    todo += [info.super, *info.interfaces]
        return seen[1:]

    def subclasses(self, cls):
        """App classes that extend or implement `cls`, directly or not."""
        with self._lock:
            if self._children is None:
                children = defaultdict(set)
                for k in self.classes.values():
                    for s in (k.super, *k.interfaces):
                        children[s].add(k.name)
                self._children = children
        out, todo = set(), [cls]
        while todo:
            for c in self._children.get(todo.pop(), ()):
                if c not in out:
                    out.add(c)
                    todo.append(c)
        return out

    def resolve_method(self, owner, name, desc):
        """The app method a reference names, or None if it is not the
        app's (platform, unknown, or on an array)."""
        if owner.startswith("["):
            return None
        for c in (owner, *self.supertypes(owner)):
            k = self.classes.get(c)
            if k and (name, desc) in k.methods:
                return k.methods[(name, desc)]
        return None

    def resolve_field(self, owner, name, desc):
        for c in (owner, *self.supertypes(owner)):
            k = self.classes.get(c)
            if k and (name, desc) in k.fields:
                return k.fields[(name, desc)]
        return None

    def overrides(self, method):
        """What a method overrides or implements: the nearest app method
        (a Member) or platform method ("Lowner;->name(desc)"), or None."""
        if not method.virtual:
            return None
        sig = (method.name, method.desc)
        for c in self.supertypes(method.cls):
            k = self.classes.get(c)
            if k is not None:
                if sig in k.methods and k.methods[sig].virtual:
                    return k.methods[sig]
            else:
                info = self.platform.get(c)
                if info and sig in info.methods:
                    return f"{c}->{method.name}{method.desc}"
        return None

    def family(self, method):
        """The app methods that must keep one name together with `method`:
        those it overrides, is overridden by, or shares an implementation
        with (through a class that inherits one and implements the other).
        Returns (set of Members, platform method fixing the name or None).
        """
        if not method.virtual:
            return {method}, None
        with self._lock:
            if self._families is None:
                self._families = self._compute_families()
        root, fixed = self._families
        r = root(method)
        members = {m for m in self._all_virtual() if root(m) is r}
        return members, fixed.get(r)

    def _all_virtual(self):
        for k in self.classes.values():
            for m in k.methods.values():
                if m.virtual:
                    yield m

    def _compute_families(self):
        parent = {}

        def root(m):
            parent.setdefault(m, m)
            while parent[m] is not m:
                parent[m] = parent[parent[m]]
                m = parent[m]
            return m

        fixing = {}  # member -> platform method it overrides
        for k in self.classes.values():
            closure = [k.name, *self.supertypes(k.name)]
            by_sig = defaultdict(list)
            platform_sigs = {}
            for c in closure:
                ck = self.classes.get(c)
                if ck is not None:
                    for sig, m in ck.methods.items():
                        if m.virtual:
                            by_sig[sig].append(m)
                else:
                    info = self.platform.get(c)
                    for sig in (info.methods if info else ()):
                        platform_sigs.setdefault(sig, f"{c}->{sig[0]}{sig[1]}")
            for sig, ms in by_sig.items():
                for m in ms[1:]:
                    a, b = root(ms[0]), root(m)
                    if a is not b:
                        parent[b] = a
                if sig in platform_sigs:
                    fixing[ms[0]] = platform_sigs[sig]
        fixed = {}
        for m, platform_method in fixing.items():
            fixed.setdefault(root(m), platform_method)
        return root, fixed

    # ---- code ------------------------------------------------------------

    def index(self):
        """The cross-reference index, built on first use."""
        with self._lock:
            if self._index is None:
                self._index = self._build_index()
        return self._index

    def _build_index(self):
        ix = Index()
        for k in self.classes.values():
            for m in k.methods.values():
                if m.encoded.get_code() is None:
                    continue
                for ins in m.encoded.get_instructions():
                    op = ins.get_name()
                    new = self.reference(m, ins)
                    if new is not None:
                        # A method handle reads, writes or calls its target
                        # when it is invoked; a call site calls its
                        # bootstrap method.
                        kind, ref = new
                        if kind.startswith("invoke"):
                            owner, name, desc = split_method_ref(ref)
                            target = self.resolve_method(owner, name, desc)
                            side = ix.callers
                        else:
                            owner, name, desc = split_field_ref(ref)
                            target = self.resolve_field(owner, name, desc)
                            side = ix.writers if "put" in kind else ix.readers
                        ix.type_users[owner].add(m)
                        if target is not None:
                            side[target].add(m)
                    elif op.startswith("invoke"):
                        owner, name, desc = split_method_ref(
                            ins.get_output().split(", ")[-1])
                        ix.type_users[owner].add(m)
                        target = self.resolve_method(owner, name, desc)
                        if target is not None:
                            ix.callers[target].add(m)
                    elif op.startswith(FIELD_OPS):
                        owner, name, desc = split_field_ref(
                            ins.get_output().split(", ")[-1])
                        ix.type_users[owner].add(m)
                        target = self.resolve_field(owner, name, desc)
                        if target is not None:
                            side = ix.writers if "put" in op else ix.readers
                            side[target].add(m)
                    elif op.startswith("const-string"):
                        ix.strings[ins.get_raw_string()].add(m)
                    elif op.startswith(TYPE_OPS):
                        t = ins.get_output().split(", ")[-1].lstrip("[")
                        if t.startswith("L"):
                            ix.type_users[t].add(m)
        return ix


def split_method_ref(ref):
    """"Lowner;->name(args)ret" -> (owner, name, desc)."""
    ref = norm(ref)
    owner, rest = ref.split("->", 1)
    i = rest.index("(")
    return owner, rest[:i], rest[i:]


def split_field_ref(ref):
    """"Lowner;->name type" -> (owner, name, desc)."""
    owner, rest = ref.split("->", 1)
    name, desc = rest.split(" ", 1)
    return owner, name, desc


def _read_dex(path):
    """(name, bytes) of each dex file of an APK (or zip, or one dex)."""
    with open(path, "rb") as f:
        magic = f.read(4)
    if magic == b"dex\n":
        with open(path, "rb") as f:
            return [(os.path.basename(path), f.read())]
    if magic[:2] != b"PK":
        raise ValueError(f"{path} is neither an APK (zip) nor a dex file")
    with zipfile.ZipFile(path) as z:
        names = sorted((n for n in z.namelist() if DEX_NAME.fullmatch(n)),
                       key=dex_sort_key)
        if not names:
            raise ValueError(f"{path} contains no classes*.dex")
        return [(n, z.read(n)) for n in names]
