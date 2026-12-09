#!/usr/bin/env python3
"""Build tests/fixtures/dex039/obfuscated.apk from its smali sources.

    scripts/make_dex039_fixture.py --smali-classpath 'build/smali/*'

The fixture is a dex 039 file: counter-based opaque predicates in our own
code (tests/fixtures/dex039/src), together with features that the dex format
allows only from dex 037 (an interface method with code, an invoke-super of
an interface method) and dex 039 (const-method-handle). smali assembles it
for API level 28, which writes dex 039. The APK holds classes.dex and a
binary AndroidManifest.xml (minSdkVersion 28), which apksigner reads; it is
not signed, as Deoptfuscator replaces any signature. Nothing is executed.

smali 2.5.2 and its dependencies come from Maven Central; fetch them once,
before running this script:

    mvn -B -f scripts/fixtures/dex039/pom.xml dependency:copy-dependencies \\
        -DoutputDirectory="$PWD/build/smali"

The output is the same for the same sources and smali version.
"""

import argparse
import os
import struct
import subprocess
import sys
import tempfile
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIXTURE = os.path.join(ROOT, "tests", "fixtures", "dex039")
PACKAGE = "org.deoptfuscator.fixture"
API = 28
ANDROID_NS = "http://schemas.android.com/apk/res/android"
# android:minSdkVersion and android:targetSdkVersion (android.R.attr).
ATTR_IDS = {"minSdkVersion": 0x0101020C, "targetSdkVersion": 0x01010270}
# Chunk types and value types of the binary XML format (ResourceTypes.h).
RES_STRING_POOL_TYPE = 0x0001
RES_XML_TYPE = 0x0003
RES_XML_START_NAMESPACE_TYPE = 0x0100
RES_XML_END_NAMESPACE_TYPE = 0x0101
RES_XML_START_ELEMENT_TYPE = 0x0102
RES_XML_END_ELEMENT_TYPE = 0x0103
RES_XML_RESOURCE_MAP_TYPE = 0x0180
TYPE_STRING = 0x03
TYPE_INT_DEC = 0x10
NONE = 0xFFFFFFFF
# A fixed time for the zip entries, so that the APK is reproducible.
ZIP_TIME = (2026, 12, 9, 0, 0, 0)


def chunk(kind, header, body=b""):
    """A chunk: type, header size, total size, then the rest of `header`."""
    return struct.pack("<HHI", kind, 8 + len(header),
                       8 + len(header) + len(body)) + header + body


def string_pool(strings):
    """A UTF-16 string pool."""
    offsets, data = [], b""
    for s in strings:
        offsets.append(len(data))
        encoded = s.encode("utf-16-le")
        data += struct.pack("<H", len(s)) + encoded + b"\0\0"
    data += b"\0" * (-len(data) % 4)
    header = struct.pack("<IIIII", len(strings), 0, 0,
                         28 + 4 * len(strings), 0)
    return chunk(RES_STRING_POOL_TYPE, header,
                 b"".join(struct.pack("<I", o) for o in offsets) + data)


def manifest():
    """<manifest package=PACKAGE><uses-sdk min/target API/></manifest>."""
    # Attribute names with a resource id come first, in the resource map's
    # order.
    strings = list(ATTR_IDS) + ["android", ANDROID_NS, "package",
                                "manifest", "uses-sdk", PACKAGE]
    s = strings.index
    node = struct.pack("<II", 1, NONE)  # line number, no comment

    def attribute(ns, name, raw, kind, data):
        return struct.pack("<IIIHBBI", ns, s(name), raw, 8, 0, kind, data)

    def start(name, attributes):
        header = struct.pack("<IIHHHHHH", NONE, s(name), 20, 20,
                             len(attributes), 0, 0, 0)
        return chunk(RES_XML_START_ELEMENT_TYPE, node,
                     header + b"".join(attributes))

    def end(name):
        return chunk(RES_XML_END_ELEMENT_TYPE, node,
                     struct.pack("<II", NONE, s(name)))

    namespace = struct.pack("<II", s("android"), s(ANDROID_NS))
    body = (
        string_pool(strings)
        + chunk(RES_XML_RESOURCE_MAP_TYPE, b"",
                b"".join(struct.pack("<I", i) for i in ATTR_IDS.values()))
        + chunk(RES_XML_START_NAMESPACE_TYPE, node, namespace)
        + start("manifest", [attribute(NONE, "package", s(PACKAGE),
                                       TYPE_STRING, s(PACKAGE))])
        + start("uses-sdk", [
            attribute(s(ANDROID_NS), name, NONE, TYPE_INT_DEC, API)
            for name in ATTR_IDS])
        + end("uses-sdk")
        + end("manifest")
        + chunk(RES_XML_END_NAMESPACE_TYPE, node, namespace))
    return chunk(RES_XML_TYPE, b"", body)


def assemble(classpath, src, dex):
    subprocess.run(
        ["java", "-cp", classpath, "org.jf.smali.Main", "assemble",
         "--api", str(API), "-o", dex, src], check=True)
    with open(dex, "rb") as f:
        magic = f.read(8)
    if magic != b"dex\n039\0":
        raise SystemExit(f"smali wrote {magic!r}, not dex 039")


def write_apk(path, entries):
    with zipfile.ZipFile(path, "w") as apk:
        for name, data in entries:
            info = zipfile.ZipInfo(name, ZIP_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            apk.writestr(info, data)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description=__doc__.split("\n\n")[0],
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--smali-classpath", required=True,
                        help="Java classpath of smali 2.5.2 and its "
                             "dependencies, e.g. 'build/smali/*'")
    parser.add_argument("-o", "--output",
                        default=os.path.join(FIXTURE, "obfuscated.apk"))
    args = parser.parse_args(argv)
    with tempfile.TemporaryDirectory() as tmp:
        dex = os.path.join(tmp, "classes.dex")
        assemble(args.smali_classpath, os.path.join(FIXTURE, "src"), dex)
        with open(dex, "rb") as f:
            classes = f.read()
    write_apk(args.output, [("AndroidManifest.xml", manifest()),
                            ("classes.dex", classes)])
    print(f"wrote {args.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
