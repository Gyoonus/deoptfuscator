#!/usr/bin/env python3
"""Step 4 on the app's own code: score the names the model proposed for the
families with no UIL class against the app's published source.

The 2buntu app is open source (github.com/2buntu/2buntu-android-app, MIT).
Its version 1.1.7 (versionCode 14) is the fixture's. This script compiles
that source with javac against android.jar and stubs for the library calls
it makes (UIL, commons-io, the support library's NavUtils, and the R class
that aapt would generate), maps the compiled classes and members to the
app's, and scores `proposals_unmapped` from llmnames.py's output: the names
the model gave in the "rest" condition (v2 with step 3's names substituted).

The mapping is conservative; what is not mapped is not scored.

  classes  1. kept names (the same simple name outside the obfuscated
              package);
           2. app interfaces implemented by a mapped class pair, when there
              is one on each side;
           3. the only unmapped app class with the same platform supertypes,
              interface flag and names of overridden platform methods;
           4. among several such candidates, the unique best by references
              to mapped classes (both sides refer to a mapped pair: +1; only
              one side does: -1), if its score is positive.
  methods  in a mapped class pair: the same name and descriptor (kept
           names), else the only method on each side with the same static
           flag and a consistent descriptor.
  fields   in a mapped class pair: the only field on each side with the
           same static flag and a consistent type. The source's
           compile-time constants are left out: javac inlines them.

A type is consistent when it is the same platform or primitive type, a
mapped class pair, or (marked loose) an app class whose platform supertypes
include the source's platform type: the app's build narrows declared types.

Checks, not used by the mapping: manifest component kinds, and string
literals that occur in exactly one class on each side.

Not scored, as in llmnames.py: constructors, kept names, synthetic names
(access$..., this$0) and anonymous classes. Nothing is executed: the source
is compiled to class files and read with javap; the app is read with
androguard.

    python3 appnames.py --source APP_CHECKOUT --apk V2.apk \\
        --pairs results/libnames_v2.pairs.json \\
        --llm results/llmnames.json --work WORK_DIR \\
        --out results/appnames.json
"""

import argparse
import collections
import json
import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import apkinfo
from llmnames import f1

TYPE_REF = re.compile(r"L[^;\s()\"]+;")
ACC_STATIC, ACC_INTERFACE = 0x8, 0x200
ANDROID_NS = "{http://schemas.android.com/apk/res/android}"

# Only what the 2buntu source calls; the bodies are never used.
STUBS = {
    "com/nostra13/universalimageloader/core/ImageLoader.java": """
package com.nostra13.universalimageloader.core;
public class ImageLoader {
  public static ImageLoader getInstance() { return null; }
  public void init(ImageLoaderConfiguration c) {}
  public void displayImage(String uri, android.widget.ImageView v,
                           DisplayImageOptions o) {}
}""",
    "com/nostra13/universalimageloader/core/ImageLoaderConfiguration.java": """
package com.nostra13.universalimageloader.core;
public class ImageLoaderConfiguration {
  public static class Builder {
    public Builder(android.content.Context c) {}
    public Builder memoryCacheExtraOptions(int w, int h) { return this; }
    public ImageLoaderConfiguration build() { return null; }
  }
}""",
    "com/nostra13/universalimageloader/core/DisplayImageOptions.java": """
package com.nostra13.universalimageloader.core;
public class DisplayImageOptions {
  public static class Builder {
    public Builder showStubImage(int r) { return this; }
    public Builder cacheInMemory(boolean b) { return this; }
    public DisplayImageOptions build() { return null; }
  }
}""",
    "org/apache/commons/io/IOUtils.java": """
package org.apache.commons.io;
public class IOUtils {
  public static String toString(java.io.InputStream in, String encoding)
      throws java.io.IOException { return null; }
}""",
    "android/support/v4/app/NavUtils.java": """
package android.support.v4.app;
public class NavUtils {
  public static void navigateUpTo(android.app.Activity a,
                                  android.content.Intent i) {}
}""",
}


# --------------------------------------------------------------------------
# Source


class SMethod:
    def __init__(self, static, private):
        self.static, self.private = static, private
        self.refs, self.strings = set(), set()


class SClass:
    def __init__(self, name, info, interface):
        self.name, self.interface = name, interface
        self.super, self.interfaces = info.super, info.interfaces
        self.methods = {}  # (name, desc) -> SMethod
        self.fields = {}  # name -> (desc, static, compile-time constant)


def java_files(root):
    for d, _, files in os.walk(root):
        for f in sorted(files):
            if f.endswith(".java"):
                yield os.path.join(d, f)


def compile_source(checkout, work, android_jar):
    """javac the checkout's src/ with stubs; returns (classes dir, package
    prefix of the app's own code, manifest components)."""
    manifest = ET.parse(os.path.join(checkout, "AndroidManifest.xml"))
    package = manifest.getroot().get("package")
    src = os.path.join(checkout, "src")
    stubs = os.path.join(work, "stubs")
    stubs_r = {}
    for path in java_files(src):
        with open(path, encoding="utf-8") as f:
            for kind, name in re.findall(r"(?<![\w.])R\.(\w+)\.(\w+)",
                                         f.read()):
                stubs_r.setdefault(kind, set()).add(name)
    ids = iter(range(0x7F000001, 0x80000000))
    stubs_all = dict(STUBS)
    stubs_all[package.replace(".", "/") + "/R.java"] = (
        f"package {package};\npublic final class R {{\n" + "".join(
            f"  public static final class {kind} {{\n" + "".join(
                f"    public static final int {n} = {next(ids)};\n"
                for n in sorted(names)) + "  }\n"
            for kind, names in sorted(stubs_r.items())) + "}\n")
    for rel, text in stubs_all.items():
        os.makedirs(os.path.dirname(os.path.join(stubs, rel)), exist_ok=True)
        with open(os.path.join(stubs, rel), "w", encoding="utf-8") as f:
            f.write(text)
    classes = os.path.join(work, "classes")
    os.makedirs(classes, exist_ok=True)
    javac = subprocess.run(["javac", "-nowarn", "-Xlint:-options",
                            "-encoding", "UTF-8", "-source", "8", "-target",
                            "8", "-cp", android_jar, "-d", classes,
                            *java_files(src), *java_files(stubs)],
                           capture_output=True, text=True, check=False)
    if javac.returncode:
        sys.exit(javac.stderr)
    comps = {}
    kinds = ("activity", "service", "receiver", "provider")
    for el in manifest.getroot().iter():
        if el.tag in kinds:
            n = el.get(ANDROID_NS + "name")
            n = package + n if n.startswith(".") else n
            comps["L" + n.replace(".", "/") + ";"] = el.tag
    own = sorted({os.path.relpath(os.path.dirname(p), src)
                  for p in java_files(src)})
    return classes, own, comps


def load_source(classes_dir, packages, package_r):
    """Classes of the app's own packages (without R), read with javap."""
    names = []
    for pkg in packages:
        for f in sorted(os.listdir(os.path.join(classes_dir, pkg))):
            if f.endswith(".class") and not (
                    pkg == package_r and re.fullmatch(r"R(\$\w+)?\.class", f)):
                names.append(pkg + "/" + f[:-6])
    out = subprocess.run(
        ["javap", "-p", "-s", "-c", "-constants", "-classpath", classes_dir,
         *[n.replace("/", ".") for n in names]],
        capture_output=True, text=True, check=True).stdout
    classes, cur, method, pending = {}, None, None, None
    for line in out.splitlines():
        head = re.match(r"(?:\w+ )*(class|interface) ([\w.$]+)", line)
        if head and line.endswith("{"):
            name = head.group(2)
            with open(os.path.join(classes_dir, name.replace(".", "/")
                                   + ".class"), "rb") as f:
                info = apkinfo._parse_class(f.read())
            cur = SClass("L" + name.replace(".", "/") + ";", info,
                         head.group(1) == "interface")
            classes[cur.name] = cur
            dotted, method = name, None
        elif cur is None:
            continue
        elif re.match(r"  \S", line) and line.endswith(";"):
            pending, method = line.strip()[:-1], None
        elif line.strip().startswith("descriptor:") and pending:
            desc = line.split(":", 1)[1].strip()
            mods = pending.split("(")[0].split(" = ")[0].split()
            if desc.startswith("("):
                name = mods[-1] if pending != "static {}" else "<clinit>"
                name = "<init>" if name == dotted else name
                method = SMethod("static" in mods, "private" in mods)
                cur.methods[(name, desc)] = method
            else:
                cur.fields[mods[-1]] = (desc, "static" in mods,
                                        " = " in pending)
            pending = None
        elif method is not None:
            ref = re.search(r"// (String|Method|InterfaceMethod|Field|class) "
                            r"(.*)$", line)
            if not ref:
                continue
            kind, text = ref.groups()
            if kind == "String":
                method.strings.add(text)
                continue
            owners = re.findall(r"((?:[\w$]+/)+[\w$]+)(?=\.)", text)
            if kind == "class" and not text.startswith(('"[', "[")):
                owners.append(text.strip('"'))
            method.refs.update("L" + o + ";" for o in owners)
            method.refs.update(TYPE_REF.findall(text))
    for c in classes.values():  # descriptor and field types
        for (_, desc), m in c.methods.items():
            m.refs.update(TYPE_REF.findall(desc))
    return classes


# --------------------------------------------------------------------------
# Mapping


def split_desc(desc):
    """'(I[Ljava/lang/String;)V' -> ['I', '[Ljava/lang/String;'], 'V'"""
    params, i = [], 1
    while desc[i] != ")":
        j = i
        while desc[j] == "[":
            j += 1
        j = desc.index(";", j) + 1 if desc[j] == "L" else j + 1
        params.append(desc[i:j])
        i = j
    return params, desc[i + 1:]


class Matcher:
    def __init__(self, source, program, platform, candidates):
        self.s, self.p, self.platform = source, program, platform
        self.cand = candidates  # app classes that may map to the source
        self.cls = {}  # source class -> (app class, how)
        self.meth = {}  # (source class, name, desc) -> (app key, how)
        self.fld = {}  # (source class, name) -> (app key, how)
        dex_flags = {}
        with zipfile.ZipFile(program.path) as z:
            for n in z.namelist():
                if re.fullmatch(r"classes\d*\.dex", n):
                    for c in apkinfo.DEX(z.read(n)).get_classes():
                        for f in c.get_fields():
                            dex_flags[(c.get_name(), f.get_name())] = \
                                f.get_access_flags()
        self.field_static = {k: bool(v & ACC_STATIC)
                             for k, v in dex_flags.items()}
        self.srefs = {n: set().union(*[m.refs for m in c.methods.values()],
                                     {d for d, *_ in c.fields.values()})
                      & set(source) for n, c in source.items()}
        self.arefs = {n: self._app_refs(n) for n in candidates}

    # ---- class features

    def _app_refs(self, name):
        c, refs = self.p.classes[name], set()
        for m in c.methods.values():
            refs.update(TYPE_REF.findall(m.desc))
            if m.encoded.get_code() is not None:
                for ins in m.encoded.get_instructions():
                    refs.update(TYPE_REF.findall(ins.get_output()))
        refs.update(c.fields.values())
        return {r.lstrip("[") for r in refs} & set(self.p.classes)

    def s_platform(self, name):
        out, todo, seen = set(), [name], set()
        while todo:
            t = todo.pop()
            if t in seen or t is None:
                continue
            seen.add(t)
            if t in self.s:
                todo += [self.s[t].super, *self.s[t].interfaces]
            else:
                out.update(self.platform.supertypes(t))
        return frozenset(out - {"Ljava/lang/Object;"})

    def s_overrides(self, name):
        plat = [self.platform.get(t) for t in self.s_platform(name)]
        return frozenset(n for (n, d), m in self.s[name].methods.items()
                         if not (m.static or m.private or n.startswith("<"))
                         and any(i and (n, d) in i.methods for i in plat))

    def s_sig(self, name):
        return (self.s_platform(name), self.s[name].interface,
                self.s_overrides(name))

    def a_sig(self, name):
        c = self.p.classes[name]
        return (frozenset(set(self.p.platform_supertypes(name))
                          - {"Ljava/lang/Object;"}),
                bool(c.access & ACC_INTERFACE),
                frozenset(m.name for m in c.methods.values()
                          if self.p.overridden_platform_method(m)))

    # ---- classes

    def map_classes(self):
        for a in self.cand:
            if not a.startswith("Lo/"):
                simple = a[1:-1].rsplit("/", 1)[-1]
                hits = [s for s in self.s
                        if s[1:-1].rsplit("/", 1)[-1] == simple]
                if len(hits) == 1:
                    self.cls[hits[0]] = (a, "kept name")
        changed = True
        while changed:
            changed = self._interfaces() | self._signatures()

    def _free(self):
        used = {a for a, _ in self.cls.values()}
        return ([s for s in self.s if s not in self.cls],
                [a for a in self.cand if a not in used])

    def _interfaces(self):
        changed = False
        for s, (a, _) in list(self.cls.items()):
            free_s, free_a = self._free()
            si = [i for i in self.s[s].interfaces if i in free_s]
            ai = [i for i in self.p.classes[a].interfaces if i in free_a]
            if len(si) == 1 and len(ai) == 1:
                self.cls[si[0]] = (ai[0], f"interface of {s}")
                changed = True
        return changed

    def _score(self, s, a):
        score = 0
        for s2, (a2, _) in self.cls.items():
            x, y = s2 in self.srefs[s], a2 in self.arefs[a]
            score += 1 if x and y else -1 if x != y else 0
        return score

    def _signatures(self):
        free_s, free_a = self._free()
        groups = collections.defaultdict(lambda: ([], []))
        for s in free_s:
            groups[self.s_sig(s)][0].append(s)
        for a in free_a:
            sig = self.a_sig(a)
            if sig in groups:
                groups[sig][1].append(a)
        for ss, aa in groups.values():
            if len(ss) == 1 and len(aa) == 1:
                self.cls[ss[0]] = (aa[0], "platform signature")
                return True
            scores = {(s, a): self._score(s, a) for s in ss for a in aa}
            for (s, a), v in sorted(scores.items(), key=lambda x: -x[1]):
                if v > 0 and all(w < v for (s2, a2), w in scores.items()
                                 if (s2 == s) != (a2 == a)):
                    self.cls[s] = (a, f"platform signature, references {v}")
                    return True
        return False

    # ---- members

    def type_match(self, st, at):
        """'strict', 'loose' or None."""
        if st.count("[") != at.count("["):
            return None
        st, at = st.lstrip("["), at.lstrip("[")
        if st in self.s:
            return "strict" if self.cls.get(st, (None,))[0] == at else None
        if at in self.p.classes:
            if at in self.cand and st in self.p.platform_supertypes(at):
                return "loose"
            return None
        return "strict" if st == at else None

    def desc_match(self, sd, ad):
        sp, sr = split_desc(sd)
        ap, ar = split_desc(ad)
        if len(sp) != len(ap):
            return None
        kinds = [self.type_match(x, y) for x, y in zip([*sp, sr], [*ap, ar])]
        if None in kinds:
            return None
        return "loose" if "loose" in kinds else "strict"

    @staticmethod
    def _unique(cands):
        """Pairs that are each other's only candidate."""
        by_s, by_a = collections.defaultdict(list), collections.defaultdict(
            list)
        for s, a, how in cands:
            by_s[s].append((a, how))
            by_a[a].append(s)
        return [(s, v[0][0], v[0][1]) for s, v in by_s.items()
                if len(v) == 1 and len(by_a[v[0][0]]) == 1]

    def map_members(self):
        for s, (a, _) in self.cls.items():
            sc, ac = self.s[s], self.p.classes[a]
            kept = set()
            for (n, d) in sc.methods:
                m = ac.methods.get((n, self._app_desc(d)))
                if m is not None:
                    self.meth[(s, n, d)] = (m.key, "kept name")
                    kept.add(m.key)
            cands = []
            for (n, d), sm in sc.methods.items():
                if (s, n, d) in self.meth:
                    continue
                for m in ac.methods.values():
                    how = self.desc_match(d, m.desc)
                    if m.key not in kept and how and m.static == sm.static \
                            and n.startswith("<") == m.name.startswith("<"):
                        cands.append(((s, n, d), m.key, how))
            for k, key, how in self._unique(cands):
                self.meth[k] = (key, f"descriptor ({how})")
            cands = []
            for n, (d, static, const) in sc.fields.items():
                if const:
                    continue
                for an, ad in ac.fields.items():
                    how = self.type_match(d, ad)
                    if how and self.field_static[(a, an)] == static:
                        cands.append(((s, n), f"{a}->{an}:{ad}", how))
            for k, key, how in self._unique(cands):
                self.fld[k] = (key, f"type ({how})")

    def _app_desc(self, d):
        """A source descriptor with mapped classes replaced."""
        return TYPE_REF.sub(lambda m: self.cls.get(m.group(0),
                                                   (m.group(0),))[0], d)


# --------------------------------------------------------------------------
# Checks and scoring


def checks(matcher, source_comps, app_comps):
    out = {"components": collections.Counter(),
           "string_anchors": collections.Counter()}
    for s, (a, _) in matcher.cls.items():
        if s in source_comps or a in app_comps:
            same = source_comps.get(s) == app_comps.get(a)
            out["components"]["same kind" if same else "different"] += 1
    s_str, a_str = collections.defaultdict(set), collections.defaultdict(set)
    for n, c in matcher.s.items():
        for m in c.methods.values():
            for x in m.strings:
                if "\\" not in x:
                    s_str[x].add(n)
    for n, c in matcher.p.classes.items():
        for m in c.methods.values():
            for x in matcher.p.refs(m).strings:
                a_str[x].add(n)
    for x, ss in s_str.items():
        aa = a_str.get(x, set())
        if len(ss) == 1 and len(aa) == 1:
            s, a = next(iter(ss)), next(iter(aa))
            mapped = matcher.cls.get(s, (None,))[0]
            out["string_anchors"]["agree" if mapped == a else
                                  "unmapped" if mapped is None else
                                  "conflict"] += 1
    return {k: dict(v) for k, v in out.items()}


def simple(cls):
    return cls[1:-1].rsplit("/", 1)[-1].rsplit("$", 1)[-1]


def expected(kind, source_name, app_key):
    """The original name to score against, or None if not scored."""
    if kind == "class":
        name, app = simple(source_name), simple(app_key)
        return None if name.isdigit() or name == app else name
    name = source_name
    app = app_key.split("->", 1)[1].split("(" if kind == "method" else ":",
                                          1)[0]
    if name.startswith(("<", "access$")) or "$" in name or name == app:
        return None
    return name


def score(matcher, proposals):
    rows = []
    for s, (a, how) in matcher.cls.items():
        rows.append(("class", s, s, a, how))
    for (s, n, d), (key, how) in matcher.meth.items():
        rows.append(("method", f"{s}->{n}{d}", n, key, how))
    for (s, n), (key, how) in matcher.fld.items():
        rows.append(("field", f"{s}->{n}", n, key, how))
    summary = {k: {"n": 0, "answered": 0, "exact": 0, "f1": 0.0}
               for k in ("class", "method", "field")}
    items = []
    for kind, src, name, app, how in sorted(rows):
        truth = expected(kind, name, app)
        if truth is None:
            continue
        if app not in proposals:
            continue  # in a family with a UIL class: not asked as "rest"
        pred = proposals[app]
        s = summary[kind]
        s["n"] += 1
        if pred:
            s["answered"] += 1
            s["exact"] += pred.lower() == truth.lower()
            s["f1"] += f1(pred, truth)
        items.append({"kind": kind, "source": src, "app": app, "how": how,
                      "expected": truth, "proposed": pred})
    for s in summary.values():
        s["f1"] = round(s["f1"] / s["n"], 3) if s["n"] else None
    return summary, items


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--source", required=True,
                    help="checkout of 2buntu/2buntu-android-app")
    ap.add_argument("--apk", required=True, help="the v2 APK")
    ap.add_argument("--pairs", required=True,
                    help="libnames.py output for v2 (*.pairs.json)")
    ap.add_argument("--llm", required=True, help="llmnames.py output")
    ap.add_argument("--work", required=True,
                    help="directory for the stubs and class files")
    ap.add_argument("--android-jar", default=apkinfo.ANDROID_JAR)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    classes_dir, packages, source_comps = compile_source(
        args.source, args.work, args.android_jar)
    manifest = ET.parse(os.path.join(args.source, "AndroidManifest.xml"))
    package_r = manifest.getroot().get("package").replace(".", "/")
    source = load_source(classes_dir, packages, package_r)
    platform = apkinfo.Platform(args.android_jar)
    program = apkinfo.Program(args.apk, platform)
    with open(args.pairs) as f:
        uil = {v["app"] for v in json.load(f)["classes"].values()}
    with open(args.llm) as f:
        llm = json.load(f)
    candidates = sorted(c for c in program.classes if c not in uil)

    m = Matcher(source, program, platform, candidates)
    m.map_classes()
    m.map_members()
    summary, items = score(m, llm["proposals_unmapped"])
    commit = subprocess.run(["git", "-C", args.source, "rev-parse", "HEAD"],
                            capture_output=True, text=True,
                            check=False).stdout.strip()
    result = {
        "source": {"repository": "github.com/2buntu/2buntu-android-app",
                   "commit": commit or None,
                   "version": manifest.getroot().get(
                       ANDROID_NS + "versionName")},
        "proposals_from": {"model": llm["model"], "effort": llm["effort"],
                           "condition": "rest"},
        "summary": summary,
        "checks": checks(m, source_comps, program.components()),
        "classes": {s: {"app": a, "how": how}
                    for s, (a, how) in sorted(m.cls.items())},
        "unmapped_source_classes": sorted(set(source) - set(m.cls)),
        "methods": {f"{s}->{n}{d}": {"app": k, "how": how}
                    for (s, n, d), (k, how) in sorted(m.meth.items())},
        "fields": {f"{s}->{n}": {"app": k, "how": how}
                   for (s, n), (k, how) in sorted(m.fld.items())},
        "items": items,
    }
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(result, f, indent=1, ensure_ascii=False)
    print(json.dumps({"summary": summary, "checks": result["checks"],
                      "unmapped_source_classes":
                          result["unmapped_source_classes"]}, indent=1))


if __name__ == "__main__":
    main()
