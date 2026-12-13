"""What the MCP server's tools do, as plain functions that return text.

Every tool takes the path of an APK (or dex file). Classes, methods and
fields are named by their ids (c12, m345, f6) as the tools print them, or by
descriptor ("Lcom/x/Foo;", "Lcom/x/Foo;->bar(I)V", "Lcom/x/Foo;->baz:I") or
Java-style name ("com.x.Foo", "com.x.Foo.bar"), with the names in the APK or
the recovered ones.
"""

import collections
import importlib.util
import json
import os
import re
import threading
import zipfile
from pathlib import Path

from .names import Names, RenameError, names_path
from .platform import Platform, find_android_jar
from .program import Klass, Program
from .render import Renderer

MAX_CACHED = 4
SHORT_NAME = re.compile(r"[^\x00-\x7f]|^.{1,2}$")


class ToolError(Exception):
    """A problem to report to the agent as the tool's result."""


def load_driver():
    """deoptfuscator.py: packaged as deopt/driver.py in a wheel, at the top
    of the tree in a checkout."""
    try:
        from . import driver
    except ImportError:
        path = Path(__file__).resolve().parents[2] / "deoptfuscator.py"
        spec = importlib.util.spec_from_file_location("deopt.driver", path)
        driver = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(driver)
    return driver


class Workspace:
    """Parsed files by path, parsed again when a file changes."""

    def __init__(self, android_jar=None):
        self.platform = Platform(android_jar or find_android_jar())
        self.cache = collections.OrderedDict()
        # Agents call tools in parallel (the MCP SDK runs them in threads):
        # the cache and each read-modify-write of a names file are guarded.
        self.lock = threading.RLock()
        self.native_lock = threading.Lock()
        self.native_front = None
        self.native_analysis = None

    def open(self, apk):
        with self.lock:
            return self._open(apk)

    def _open(self, apk):
        path = os.path.abspath(os.path.expanduser(apk))
        try:
            st = os.stat(path)
        except OSError as e:
            raise ToolError(f"cannot read {path}: {e.strerror}") from None
        stamp = (st.st_mtime_ns, st.st_size)
        cached = self.cache.get(path)
        if cached is None or cached[0] != stamp:
            try:
                program = Program(path, self.platform)
            except ValueError as e:
                raise ToolError(str(e)) from None
            except Exception as e:  # noqa: BLE001  a corrupt zip or dex
                raise ToolError(f"cannot parse {path}: "
                                f"{type(e).__name__}: {e}") from None
            self.cache[path] = (stamp, program)
            while len(self.cache) > MAX_CACHED:
                self.cache.popitem(last=False)
        self.cache.move_to_end(path)
        program = self.cache[path][1]
        names = Names(names_path(path))
        return program, names, Renderer(program, names)

    # ---- tools -----------------------------------------------------------

    def overview(self, apk):
        p, n, r = self.open(apk)
        lines = [f"file: {p.path} ({', '.join(p.dex_files)})"]
        lines += _manifest(p, r)
        methods = sum(len(k.methods) for k in p.classes.values())
        fields = sum(len(k.fields) for k in p.classes.values())
        lines.append(f"classes: {len(p.classes)}, methods: {methods}, "
                     f"fields: {fields}")
        short = sum(1 for c in p.classes if SHORT_NAME.search(_simple(c)))
        if p.classes:
            lines.append(f"classes with 1-2 character or non-ASCII names: "
                         f"{short} ({100 * short // len(p.classes)}%)")
        counts = n.counts()
        lines.append(f"names file: {n.path} ({counts['classes']} classes, "
                     f"{counts['methods']} methods, {counts['fields']} fields "
                     "renamed)")
        lines.append("android.jar: " + (
            f"{p.platform.jar} (platform overrides are checked)"
            if p.platform.jar else
            "not found; only java.lang.Object's methods are known as "
            "platform methods (set ANDROID_HOME or "
            "DEOPTFUSCATOR_ANDROID_JAR)"))
        packages = collections.Counter(
            r.type(c)[1:].rpartition("/")[0] or "(default)"
            for c in p.classes)
        lines.append("packages (classes):")
        for pkg, count in packages.most_common(25):
            lines.append(f"  {pkg} {count}")
        if len(packages) > 25:
            lines.append(f"  ... {len(packages) - 25} more packages")
        return "\n".join(lines)

    def list_classes(self, apk, query="", limit=100, offset=0):
        p, _, r = self.open(apk)
        q = query.replace(".", "/").lower()
        rows = []
        for name in sorted(p.classes):
            k = p.classes[name]
            shown = r.type(name)
            if q and q not in shown.lower() and q not in name.lower():
                continue
            rows.append(k)
        out = [f"{len(rows)} classes" + (f" matching {query!r}" if q else "")]
        for k in rows[offset:offset + limit]:
            shown = r.type(k.name)
            line = f"{k.id} {shown}"
            if k.super and k.super != "Ljava/lang/Object;":
                line += f" extends {r.type(k.super)}"
            line += f"  [{len(k.methods)}m {len(k.fields)}f]"
            if shown != k.name:
                line += f"  // was {k.name}"
            out.append(line)
        if len(rows) > offset + limit:
            out.append(f"... {len(rows) - offset - limit} more "
                       f"(offset={offset + limit})")
        return "\n".join(out)

    def show(self, apk, target, outline=False, max_lines=400):
        p, _, r = self.open(apk)
        x = resolve(p, r, target)
        components = _components(p)
        if isinstance(x, Klass):
            lines = r.render_class(x, outline=outline, components=components)
        else:
            k = p.classes[x.cls]
            lines = (r.render_class(k, only=x, components=components)
                     if x.kind == "method" else
                     [r.class_header(k, components), r.member_line(x)])
        if len(lines) > max_lines:
            rest = len(lines) - max_lines
            hint = ("raise max_lines" if outline else
                    "show one method by id, or pass outline=true for the "
                    "members without code")
            lines = lines[:max_lines] + [f"... {rest} more lines: {hint}"]
        return "\n".join(lines)

    def search(self, apk, query, kind="all", limit=50):
        p, n, r = self.open(apk)
        if kind not in ("all", "string", "class", "method", "field"):
            raise ToolError("kind must be all, string, class, method or "
                            "field")
        q = query.lower()
        out = []
        if kind in ("all", "string"):
            hits = sorted(s for s in p.index().strings if q in s.lower())
            for s in hits[:limit]:
                users = sorted((m.id for m in p.index().strings[s]),
                               key=_id_number)
                shown = s if len(s) <= 120 else s[:117] + "..."
                shown = shown.replace("\n", "\\n")
                more = f" +{len(users) - 5}" if len(users) > 5 else ""
                out.append(f'string "{shown}" in {", ".join(users[:5])}{more}')
            if len(hits) > limit:
                out.append(f"... {len(hits) - limit} more strings")
        if kind in ("all", "class", "method", "field"):
            hits = []
            for k in p.classes.values():
                if kind in ("all", "class") and (
                        q in k.name.lower() or q in r.type(k.name).lower()):
                    hits.append(k)
                for m in (*k.methods.values(), *k.fields.values()):
                    if kind in ("all", m.kind) and (
                            q in m.name.lower() or q in n.member(m).lower()):
                        hits.append(m)
            hits.sort(key=lambda x: (x.id[0], _id_number(x.id)))
            out += [r.label(x) for x in hits[:limit]]
            if len(hits) > limit:
                out.append(f"... {len(hits) - limit} more names")
        return "\n".join(out) or f"nothing matches {query!r}"

    def xrefs(self, apk, target, limit=100):
        p, _, r = self.open(apk)
        x = resolve(p, r, target)
        ix = p.index()
        sections = []
        if isinstance(x, Klass):
            # Its own methods use it all the time: leave them out.
            users = {m for m in ix.type_users.get(x.name, ())
                     if m.cls != x.name}
            subs = sorted((p.classes[c] for c in p.subclasses(x.name)),
                          key=lambda k: _id_number(k.id))
            sections.append(("subclasses and implementations", subs))
            title = "code in other classes that uses it (types, calls, fields)"
            sections.append((title, users))
        elif x.kind == "method":
            sections.append(("called from", ix.callers.get(x, set())))
            over = p.overrides(x)
            if isinstance(over, str):
                sections.append(
                    (f"also called by the platform through {over}", []))
        else:
            sections.append(("read in", ix.readers.get(x, set())))
            sections.append(("written in", ix.writers.get(x, set())))
        out = [r.label(x)]
        for title, items in sections:
            items = sorted(items, key=lambda m: _id_number(m.id))
            out.append(f"{title}: {len(items)}")
            out += [f"  {r.label(m)}" for m in items[:limit]]
            if len(items) > limit:
                out.append(f"  ... {len(items) - limit} more")
        return "\n".join(out)

    def rename(self, apk, target, new_name, note=""):
        with self.lock:
            return self._rename(apk, target, new_name, note)

    def _rename(self, apk, target, new_name, note):
        p, n, r = self.open(apk)
        x = resolve(p, r, target)
        try:
            if isinstance(x, Klass):
                message = n.rename_class(p, x, new_name, note)
            else:
                message = n.rename_member(p, x, new_name, note)
        except RenameError as e:
            raise ToolError(str(e)) from None
        try:
            n.save()
        except OSError as e:
            raise ToolError(f"cannot write {n.path}: {e.strerror}") from None
        return f"{message} (saved in {n.path})"

    def export_names(self, apk, output=None, format="proguard"):
        p, n, r = self.open(apk)
        if format == "proguard":
            text = n.proguard(p)
            default = n.path.removesuffix(".names.json") + ".mapping.txt"
        elif format == "json":
            text = json.dumps(_flat_names(p, n, r), ensure_ascii=False,
                              indent=1) + "\n"
            default = n.path.removesuffix(".names.json") + ".flat-names.json"
        else:
            raise ToolError("format must be proguard or json")
        path = os.path.abspath(os.path.expanduser(output or default))
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        counts = n.counts()
        return (f"wrote {path} ({counts['classes']} classes, "
                f"{counts['methods']} methods, {counts['fields']} fields "
                "renamed)")

    def run_deobfuscate(self, apk, output=None, config="default",
                        sign=False):
        """Deobfuscate `apk`; write the pass's report next to the output.

        Returns a dict: "output", "signed", "dex_files", "dex_version",
        "skipped_passes" (see driver.deobfuscate), "report" (path of the
        JSON report), "summary" (its counts, see driver.summarize) and
        "removed_fields" (the report's entries).
        """
        driver = load_driver()
        src = os.path.abspath(os.path.expanduser(apk))
        if output is None:
            stem = re.sub(r"\.apk$", "", os.path.basename(src),
                          flags=re.IGNORECASE)
            output = os.path.join(os.path.dirname(src),
                                  stem + "_deobfuscated.apk")
        output = os.path.abspath(os.path.expanduser(output))
        if config in ("default", "aggressive"):
            config = os.path.join(driver.ROOT, "config", f"{config}.json")
        try:
            result = driver.deobfuscate(src, output, config, sign=sign,
                                        log=lambda *_: None)
        except driver.Error as e:
            message = str(e)
            if "redex-all" in message and ("not found" in message or
                                           message.startswith("cannot run")):
                message += REDEX_HELP
            raise ToolError(message) from None
        except (OSError, zipfile.BadZipFile) as e:
            raise ToolError(driver.error_text(e)) from None
        report = result.get("report") or {}
        report_path = os.path.splitext(output)[0] + ".report.json"
        driver.write_report(report, report_path)
        return {
            "output": output,
            "signed": sign,
            "dex_files": result.get("dex_files"),
            "dex_version": result.get("dex_version"),
            "skipped_passes": result.get("skipped_passes", []),
            "report": report_path,
            "summary": driver.summarize(report),
            "removed_fields": report.get("removed_fields", []),
        }

    def deobfuscate(self, apk, output=None, config="default", sign=False):
        r = self.run_deobfuscate(apk, output, config, sign)
        s = r["summary"]
        removed = r["removed_fields"]
        lines = [
            (f"wrote {r['output']} ({'signed' if sign else 'unsigned'}, "
             f"{r['dex_files'] or '?'} dex file(s)"
             + (f", dex {r['dex_version']:03d}" if r["dex_version"] else "")
             + ")"),
            (f"counter fields removed: {s['counter_fields_removed']}; "
             f"opaque predicates resolved: "
             f"{s['opaque_predicates_resolved']}; reads replaced: "
             f"{s['reads_replaced']}; writes removed: {s['writes_removed']}"),
            ("candidates kept (not proven safe to remove): "
             f"{s['candidates_kept']}"),
        ]
        if r["skipped_passes"]:
            line = ("passes left out (the code uses features of dex 037 "
                    "or later, which redex-all does not let them run on): "
                    + ", ".join(r["skipped_passes"]))
            if "LocalDcePass" in r["skipped_passes"]:
                # The driver runs DeoptfuscatorDeadValuesPass in its place.
                line += ("; dead constants, moves and arithmetic are still "
                         "removed, other dead code may remain")
            lines.insert(1, line)
        lines += [f"  {count} x {reason}" for reason, count
                  in list(s["kept_reasons"].items())[:10]]
        lines.append(f"full report: {r['report']}")
        if removed:
            p, _, rd = self.open(apk)
            lines.append("removed fields (ids in the input file):")
            for entry in removed[:20]:
                f = _report_field(p, entry.get("field", ""))
                label = rd.label(f) if f else entry.get("field")
                lines.append(f"  {label} initial value {entry.get('value')}"
                             f", {entry.get('parity_tests', 0)} opaque "
                             "predicates")
            if len(removed) > 20:
                lines.append(f"  ... {len(removed) - 20} more in the report")
        else:
            lines.append(
                "No counter field was removed: the app may not use this "
                "obfuscation, or no candidate was proven safe (see the kept "
                "candidates). Redex's cleanup passes still ran on the "
                "output; other obfuscation is not undone.")
        lines.append("Read the output with the other tools; names recorded "
                     "for the input apply to it too (same names file).")
        return "\n".join(lines)


    @staticmethod
    def _elf(path):
        src = os.path.abspath(os.path.expanduser(path))
        if not os.path.isfile(src):
            raise ToolError(f"{src}: no such file")
        with open(src, "rb") as f:
            if f.read(4) != b"\x7fELF":
                raise ToolError(f"{src}: not an ELF file (for an APK, "
                                "unzip lib/arm64-v8a/*.so or "
                                "lib/x86_64/*.so first)")
        return src

    def check_branch(self, path, address, assume=None, claim=None, depth=3):
        """Whether one conditional branch or select of an ARM64 or x86-64
        ELF file is constant, with facts assumed at the start of its block
        (see native/query.py)."""
        from .native import NativeError, check_branch, prepare

        src = self._elf(path)
        st = os.stat(src)
        key = (src, st.st_mtime_ns, st.st_size, depth)
        try:
            # One file's settled graph is kept: the CFG and the
            # propagation take minutes, and the questions come in series.
            with self.native_lock:
                if self.native_front is None or self.native_front[0] != key:
                    self.native_front = None
                    self.native_front = (key, prepare(src, depth))
                r = check_branch(src, address, assume or (), claim, depth,
                                 front=self.native_front[1])
        except NativeError as e:
            raise ToolError(str(e)) from None
        lines = [f"{r['address']} in {r['function'] or '?'} "
                 f"({r['kind']}): {r['insn']}",
                 f"{r['verdict']}" + (f", {r['side']} side only"
                                      if r["side"] else "")
                 + f": {r['reason']}"]
        if r["facts"]:
            lines.append("facts (assumed at the start of block "
                         f"{r['block']}): " + "; ".join(r["facts"]))
        if r.get("note"):
            lines.append(f"note: {r['note']}")
        if r["verdict"] in ("proven", "refuted") and not r["facts"]:
            lines.append("proven with the assumptions of the reports of "
                         "deobfuscate_so (ASSUMPTIONS)")
        return "\n".join(lines)

    def check_block(self, path, address, depth=3):
        """Whether a block of an ARM64 or x86-64 ELF file can run, once
        the branches deobfuscate_so proves constant are known (see
        native/query.py)."""
        from .native import NativeError, analyse, check_block

        src = self._elf(path)
        st = os.stat(src)
        key = (src, st.st_mtime_ns, st.st_size, depth)
        try:
            with self.native_lock:
                if (self.native_analysis is None
                        or self.native_analysis[0] != key):
                    self.native_analysis = None
                    self.native_analysis = (key, analyse(src, depth))
                r = check_block(src, address, depth,
                                analysis=self.native_analysis[1])
        except NativeError as e:
            raise ToolError(str(e)) from None
        where = (f" (the block starts at {r['block']})"
                 if r["block"] != r["address"] else "")
        lines = [f"{r['address']}{where}: {r['size']} bytes in "
                 f"{r['function'] or '?'}, ends {r['ends']}",
                 f"{r['verdict']}: {r['reason']}"]
        if r["patched"]:
            lines.append("its last instruction was patched: "
                         f"{r['patched']['verdict']} ({r['patched']['by']})")

        def tree(entries, indent):
            for e in entries[:12]:
                lines.append(f"{indent}from {e['from']} ({e['ends']}): "
                             f"{e['because']}")
                tree(e.get("why", []), indent + "  ")
            if len(entries) > 12:
                lines.append(f"{indent}... {len(entries) - 12} more")

        tree(r.get("why", []), "  ")
        for step in r.get("via", []):
            more = "".join(f"; {step[k]}" for k in ("entry", "goes", "branch")
                           if k in step)
            lines.append(f"  {step['block']} ({step['ends']}){more}")
        return "\n".join(lines)

    def deobfuscate_so(self, path, output=None, depth=3,
                       assume_libc_pointers=False,
                       assume_private_tables=False,
                       assume_private_data=False):
        """Patch the provably constant branches of an ARM64 or x86-64 ELF
        file (assume_libc_pointers: the assumption LIBC of bcf.py too;
        assume_private_tables: TABLES of private.py; assume_private_data:
        DATA of private.py)."""
        from .native import NativeError, deobfuscate_so

        src = self._elf(path)
        if output is None:
            stem, ext = os.path.splitext(os.path.basename(src))
            output = os.path.join(os.path.dirname(src),
                                  f"{stem}_deobfuscated{ext or '.so'}")
        output = os.path.abspath(os.path.expanduser(output))
        if output == src:
            raise ToolError("the output must not overwrite the input")
        try:
            report = deobfuscate_so(src, output, depth=depth,
                                    libc_pointers=assume_libc_pointers,
                                    private_tables=assume_private_tables,
                                    private_data=assume_private_data)
        except NativeError as e:
            raise ToolError(str(e)) from None
        report_path = os.path.splitext(output)[0] + ".report.json"
        with open(report_path, "w", encoding="utf-8") as f:
            json.dump(report, f, indent=1)
        patched = report["patched"]
        by = collections.Counter(p["verdict"] for p in patched)
        lines = [
            f"wrote {output} ({report['seconds']} s)",
            (f"{report['arch']}; conditional branches: "
             f"{report['conditional_branches']}; patched "
             f"{len(patched) - by['always'] - by['never']}: "
             f"{by['taken']} always taken (now a jump), "
             f"{by['not-taken']} never taken (now nops), "
             f"{by['same-destination']} with both sides at the same place "
             f"(now nops), {by['equivalent']} with sides that differ only in "
             "registers nothing reads afterwards (now skip them)"),
            (f"conditional selects: {report['conditional_selects']}; "
             f"patched {by['always'] + by['never']} that always pick the "
             "same value (now a plain move or a nop)"),
            (f"threaded: {sum('else' not in t for t in report['threaded'])}"
             " jumps and "
             f"{sum('else' in t for t in report['threaded'])} selects of "
             "the next state now go past code that leads only to one place "
             "(a flattening dispatcher)"),
            f"kept: {len(report['kept'])} branches, "
            f"{len(report['kept_selects'])} selects",
        ]
        reasons = collections.Counter(k["reason"] for k in report["kept"])
        lines += [f"  {n} x {r}" for r, n in reasons.most_common(6)]
        reasons = collections.Counter(k["reason"]
                                      for k in report["kept_selects"])
        lines += [f"  selects: {n} x {r}" for r, n in reasons.most_common(3)]
        funcs = collections.Counter(p["function"] or "?" for p in patched)
        if funcs:
            lines.append("most patched functions: " + ", ".join(
                f"{f} ({n})" for f, n in funcs.most_common(8)))
        if assume_libc_pointers:
            lines.append("assumed (asked): the standard C functions keep no "
                         "pointer to the caller's frame after they return")
        if assume_private_tables:
            t = report["private_tables"]
            lines.append(f"assumed (asked): {len(t['kept'])} tables of "
                         "addresses that only this file's code reads keep "
                         "what the dynamic linker wrote; "
                         f"{len(t['dropped'])} not (the report says why)")
        if assume_private_data:
            t = report["private_data"]
            lines.append(f"assumed (asked): {len(t['kept'])} objects of "
                         "data that only this file's code uses keep the "
                         f"file's bytes ({len(t.get('bits', {}))} only the "
                         "bits every store writes again); "
                         f"{len(t['dropped'])} not (the report says why)")
        lines.append(f"full report (every branch, proofs' assumptions): "
                     f"{report_path}")
        lines.append("The code computing the predicates stays in place, "
                     "its result unused.")
        return "\n".join(lines)


REDEX_HELP = """
redex-all (Redex with the DeoptfuscatorPass) is needed to deobfuscate; the
other tools work without it. Get it from a release (Linux x86_64 and macOS
tarballs; a Windows x86-64 zip from v2.3 on), with Homebrew on a Mac
(brew install gyoonus/tap/deoptfuscator), from the Docker image, or build it
with scripts/build_redex.sh, then put it on PATH or set $REDEX. See
https://github.com/Gyoonus/deoptfuscator#readme"""


def resolve(p, r, target):
    """The class or member `target` names (see the module docstring)."""
    t = target.strip()
    if re.fullmatch(r"[cmf]\d+", t):
        x = p.by_id.get(t)
        if x is None:
            raise ToolError(f"there is no {t} in this file")
        return x
    owner, sep, member = t.partition("->")
    if not sep and "#" in t:
        owner, sep, member = t.partition("#")
    k = _find_class(p, r, owner)
    if k is None and not sep and "." in t:  # com.x.Foo.bar
        head, _, tail = t.rpartition(".")
        k, member, sep = _find_class(p, r, head), tail, "."
    if k is None:
        raise ToolError(f"no class matches {owner!r}; list_classes or search "
                        "finds classes")
    if not sep:
        return k
    m = re.fullmatch(r"([^(:]+)(.*)", member.strip())
    if not m:
        raise ToolError(f"cannot read the member in {target!r}")
    name, desc = m.group(1), m.group(2).replace(" ", "").lstrip(":")
    found = [x for x in (*k.methods.values(), *k.fields.values())
             if name in (x.name, r.n.member(x))
             and (not desc or desc in (x.desc, r.types(x.desc)))]
    if len(found) == 1:
        return found[0]
    if not found:
        raise ToolError(f"{r.type(k.name)} ({k.id}) has no member "
                        f"{member!r}; show {k.id} lists its members")
    raise ToolError(f"{member!r} is ambiguous in {k.id}: "
                    + ", ".join(r.label(x) for x in found))


def _find_class(p, r, text):
    s = text.strip()
    if not (s.startswith(("L", "[")) and s.endswith(";")):
        s = "L" + s.replace(".", "/") + ";"
    if s in p.classes:
        return p.classes[s]
    for k in p.classes.values():
        if r.type(k.name) == s:
            return k
    return None


def _apk(p):
    """androguard's APK object for the manifest (cached), or the error
    parsing it raised, or None for a dex file."""
    if not hasattr(p, "_apk"):
        p._apk = None
        if zipfile.is_zipfile(p.path):
            from androguard.core.apk import APK

            try:
                p._apk = APK(p.path)
            except Exception as e:  # noqa: BLE001  obfuscated manifests vary
                p._apk = e
    return p._apk


def _components(p):
    """Class descriptor -> manifest component kind."""
    a = _apk(p)
    if a is None or isinstance(a, Exception):
        return {}
    out = {}
    for kind, names in (("activity", a.get_activities()),
                        ("service", a.get_services()),
                        ("receiver", a.get_receivers()),
                        ("provider", a.get_providers())):
        for name in names:
            out["L" + name.replace(".", "/") + ";"] = kind
    return out


def _manifest(p, r):
    """Overview lines from the manifest."""
    a = _apk(p)
    if a is None:
        return []
    if isinstance(a, Exception):
        return [f"manifest: could not be parsed ({type(a).__name__}: {a})"]
    lines = [(f"package: {a.get_package()}  version: "
              f"{a.get_androidversion_name()} ({a.get_androidversion_code()})"
              f"  minSdk: {a.get_min_sdk_version()}  targetSdk: "
              f"{a.get_target_sdk_version()}")]
    main = a.get_main_activity()
    components = _components(p)
    if components:
        lines.append("components:")
    for desc, kind in components.items():
        k = p.classes.get(desc)
        label = r.label(k) if k else f"{desc} (not in the dex files)"
        launcher = main and desc == "L" + main.replace(".", "/") + ";"
        lines.append(f"  {kind} {label}" + ("  (launcher)" if launcher else ""))
    permissions = sorted(a.get_permissions())
    if permissions:
        lines.append("permissions: " + ", ".join(
            x.removeprefix("android.permission.") for x in permissions))
    return lines


def _report_field(p, text):
    """The Member of a field as Redex shows it ("Lo/a;.b:I")."""
    m = re.fullmatch(r"(L[^;]+;)\.([^:]+):(.+)", text)
    if not m:
        return None
    k = p.classes.get(m.group(1))
    return k.fields.get((m.group(2), m.group(3))) if k else None


def _flat_names(p, n, r):
    """Every renamed identifier, as it is in the APK -> as it is shown."""
    out = {"classes": {}, "methods": {}, "fields": {}}
    for name, k in p.classes.items():
        shown = r.type(name)
        if shown != name:
            out["classes"][name] = shown
        for m in (*k.methods.values(), *k.fields.values()):
            if n.member(m) != m.name:
                out[m.kind + "s"][m.key] = n.member(m)
    return out


def _simple(desc):
    return desc[1:-1].rpartition("/")[2].rpartition("$")[2]


def _id_number(x_id):
    return int(x_id[1:])
