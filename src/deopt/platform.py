"""The Android platform's API, read from the SDK's android.jar.

Used to tell which app methods override platform methods (their names are
fixed: an obfuscator cannot rename them, and neither should an agent).
android.jar is found through $DEOPTFUSCATOR_ANDROID_JAR, $ANDROID_HOME,
$ANDROID_SDK_ROOT or the SDK's usual locations; without it, only
java.lang.Object's methods are known.
"""

import glob
import os
import re
import struct
import zipfile
from dataclasses import dataclass

ACC_PRIVATE = 0x0002

# Always known, with or without android.jar.
OBJECT = "Ljava/lang/Object;"
OBJECT_METHODS = frozenset({
    ("equals", "(Ljava/lang/Object;)Z"), ("hashCode", "()I"),
    ("toString", "()Ljava/lang/String;"), ("finalize", "()V"),
    ("clone", "()Ljava/lang/Object;"),
})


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


def find_android_jar():
    """Path of the newest android.jar found, or None."""
    explicit = os.environ.get("DEOPTFUSCATOR_ANDROID_JAR")
    if explicit:
        return explicit if os.path.isfile(explicit) else None
    roots = [os.environ.get("ANDROID_HOME"), os.environ.get("ANDROID_SDK_ROOT"),
             os.path.expanduser("~/Library/Android/sdk"),
             os.path.expanduser("~/Android/Sdk"), "/usr/lib/android-sdk"]
    jars = []
    for root in filter(None, roots):
        for jar in glob.glob(os.path.join(root, "platforms", "*",
                                          "android.jar")):
            level = re.search(r"android-(\d+)", jar)
            jars.append((int(level.group(1)) if level else 0, jar))
    return max(jars)[1] if jars else None


class Platform:
    """Lazy index of the classes in android.jar (or of none)."""

    def __init__(self, jar=None):
        self.jar = jar
        self.zip = zipfile.ZipFile(jar) if jar else None
        self.names = set(self.zip.namelist()) if jar else set()
        self.cache = {OBJECT: PlatformClass(None, (), OBJECT_METHODS)}

    def get(self, cls):
        """`PlatformClass` of a type descriptor, or None if unknown."""
        if cls not in self.cache:
            path = cls[1:-1] + ".class" if cls.startswith("L") else None
            self.cache[cls] = (_parse_class(self.zip.read(path))
                               if path in self.names else None)
        return self.cache[cls]
