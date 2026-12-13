#!/usr/bin/env python3
"""Deoptfuscator v2: undo counter-based control-flow obfuscation in an APK.

    deoptfuscator.py app.apk                    -> app_deobfuscated.apk
    deoptfuscator.py app.apk -o out.apk
    deoptfuscator.py app.apk --config config/aggressive.json
    deoptfuscator.py app.apk --json --report app.report.json

The dex files of the APK are run through `redex-all` with the
DeoptfuscatorPass (see redex-pass/), then put back into a copy of the APK,
which is zipaligned and signed with the bundled debug key. Resources and
the manifest are copied unchanged.

Exit status: 0 on success, 1 on an error (the message goes to stderr, and
with --json also to stdout as {"error": ...}), 2 on a usage error.
"""

import argparse
import collections
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import zipfile

ROOT = os.path.dirname(os.path.abspath(__file__))
DEX_RE = re.compile(r"classes\d*\.dex")
SIGNATURE_RE = re.compile(
    r"META-INF/(MANIFEST\.MF|[^/]+\.(SF|RSA|DSA|EC)|SIG-[^/]+)", re.IGNORECASE)
DEX_MAGIC_RE = re.compile(rb"dex\n(\d{3})\0")
# The dex versions redex-all reads ("support_dex_version": 39 in the config).
DEX_VERSIONS = (35, 37, 38, 39)
# The passes that redex-all (at REDEX_COMMIT) runs on code that uses the
# features of dex 037 and later (interface methods with code, invoke-super of
# an interface method, call sites, method handles): they declare dex 039
# support. redex-all checks the code itself, before each other pass, and
# aborts if it uses them (NEW_DEX_FEATURES_RE). So for dex 037 and later the
# driver runs the whole config first, and only if redex-all aborts so, runs
# again with these passes alone. ClassReorderingPass puts each class after its
# superclass and interfaces, which redex-all requires for that input.
DEX039_PASSES = ("DeoptfuscatorPass", "DeoptfuscatorDeadValuesPass",
                 "ConstantPropagationPass", "CopyPropagationPass",
                 "RegAllocPass", "ClassReorderingPass")
# In place of LocalDcePass, which that second run leaves out, the driver runs
# DeoptfuscatorDeadValuesPass (redex-pass/DeadValuesPass.h): it removes only
# constant loads, moves and arithmetic that cannot throw whose results are
# never read, which is what the folded predicates leave behind.
DEX039_REPLACEMENTS = {"LocalDcePass": "DeoptfuscatorDeadValuesPass"}
# redex-all's message (PassManager::check_no_new_dex_features) when a pass
# that does not declare the input's dex version meets that version's features.
NEW_DEX_FEATURES_RE = re.compile(
    r"Input APK has dex(\d+) features that this pass (\S+) doesn't support")


class Error(Exception):
    pass


class CommandFailed(Error):
    """A tool exited with an error; `output` is all it printed."""

    def __init__(self, message, output):
        super().__init__(message)
        self.output = output


class NewDexFeatures(Error):
    """redex-all stopped at `pass_name`, which does not support the dex
    `version` features that the code uses."""

    def __init__(self, version, pass_name):
        super().__init__(f"the code uses dex {version:03d} features, which "
                         f"{pass_name} does not support")
        self.version = version
        self.pass_name = pass_name


def error_text(e):
    """An error's message, with an OSError as "path: reason": str() quotes
    the path with repr(), which doubles every backslash of a Windows path."""
    if isinstance(e, OSError) and e.filename and e.strerror:
        return f"{e.filename}: {e.strerror}"
    return str(e)


def find_tool(name, override=None):
    # The release tarball ships redex-all in bin/ next to this script (the
    # Windows zip ships bin/redex-all.exe). It comes before PATH: it was built
    # for this script, and PATH may hold another release's (Homebrew's).
    bundled = os.path.join(ROOT, "bin", name + (".exe" if os.name == "nt"
                                                else ""))
    path = override or (bundled if os.access(bundled, os.X_OK) else None) \
        or shutil.which(name)
    if not path:
        raise Error(f"'{name}' not found. Install it or put it on PATH "
                    "(the Docker image ships all tools).")
    return path


def quarantined(path):
    """Whether macOS marked `path` as downloaded (com.apple.quarantine)."""
    try:
        return subprocess.run(["xattr", "-p", "com.apple.quarantine", path],
                              capture_output=True, check=False).returncode == 0
    except OSError:
        return False


def quarantine_hint(redex):
    """How to unblock a downloaded redex-all on macOS, or "".

    A browser download marks every file of the release tarball, and macOS
    then refuses to run the binary and each bundled library until it is
    approved one at a time (they are signed ad hoc, not notarized).
    """
    if sys.platform != "darwin":
        return ""
    redex = os.path.realpath(redex)
    top = os.path.dirname(os.path.dirname(redex))
    libs = os.path.join(top, "lib")
    bundle = (os.path.basename(os.path.dirname(redex)) == "bin"
              and os.path.isdir(libs))
    files = [redex]
    if bundle:
        files += [os.path.join(libs, n) for n in sorted(os.listdir(libs))
                  if n.endswith(".dylib")]
    if not any(quarantined(f) for f in files):
        return ""
    target = f"-dr com.apple.quarantine {shlex.quote(top)}" if bundle else \
        f"-d com.apple.quarantine {shlex.quote(redex)}"
    return ("\nmacOS blocked redex-all or one of its libraries because it was "
            "downloaded and is not notarized. Remove the quarantine attribute "
            f"and try again:\n  xattr {target}")


def run(cmd, verbose):
    """Run `cmd` and return its output (stdout and stderr together).

    If it fails, CommandFailed carries that output. With `verbose`, the
    output is also copied to this process's stderr as it comes, so that
    stdout only carries the result (with --json, one JSON object).
    """
    if verbose:
        print("$ " + " ".join(cmd), file=sys.stderr, flush=True)
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True,
                                errors="replace")
    except OSError as e:
        # Windows' message ("The system cannot find the file specified")
        # does not name the program.
        raise Error(f"cannot run {cmd[0]}: {e.strerror or e}") from None
    lines = []
    with proc:
        for line in proc.stdout:
            lines.append(line)
            if verbose:
                sys.stderr.write(line)
                sys.stderr.flush()
    if proc.returncode != 0:
        output = "".join(lines)
        detail = "" if verbose else "\n" + output[-4000:]
        raise CommandFailed(f"{os.path.basename(cmd[0])} failed "
                            f"(exit {proc.returncode}){detail}", output)
    return "".join(lines)


def dex_sort_key(name):
    number = name[len("classes"):-len(".dex")]
    return int(number) if number else 1


def extract_dex(apk, workdir):
    indir = os.path.join(workdir, "in")
    os.makedirs(indir)
    with zipfile.ZipFile(apk) as zf:
        names = sorted((n for n in zf.namelist() if DEX_RE.fullmatch(n)),
                       key=dex_sort_key)
        if not names:
            raise Error(f"{apk} contains no classes*.dex")
        for name in names:
            with open(os.path.join(indir, name), "wb") as f:
                f.write(zf.read(name))
    return [os.path.join(indir, n) for n in names]


def dex_version(path):
    """The version in a dex file's magic ("dex\\n039\\0" is 39)."""
    with open(path, "rb") as f:
        m = DEX_MAGIC_RE.fullmatch(f.read(8))
    if not m:
        raise Error(f"{os.path.basename(path)} is not a dex file")
    return int(m.group(1))


def input_dex_version(dex_paths):
    """The one dex version of `dex_paths`, if redex-all can read it."""
    versions = {os.path.basename(p): dex_version(p) for p in dex_paths}
    readable = ", ".join(f"{v:03d}" for v in DEX_VERSIONS)
    for name, version in versions.items():
        if version not in DEX_VERSIONS:
            raise Error(f"{name} is dex {version:03d}; redex-all reads dex "
                        f"{readable}")
    if len(set(versions.values())) > 1:
        listed = ", ".join(f"{n} {v:03d}" for n, v in versions.items())
        raise Error(f"the dex files have different versions ({listed}); "
                    "redex-all needs one version")
    return next(iter(versions.values()))


def config_for_version(config, version, workdir, new_features=False):
    """The config to run on dex `version` input, and the passes left out.

    Dex 035 input runs `config` as it is. For dex 037 and later, a copy in
    `workdir` lets redex-all read that version and ends with
    ClassReorderingPass. With `new_features` (the code uses that version's
    features), it also keeps only DEX039_PASSES, with DEX039_REPLACEMENTS in
    place of the passes they replace.
    """
    if version < 37:
        return config, []
    with open(config, encoding="utf-8") as f:
        data = json.load(f)
    passes = data.get("redex", {}).get("passes", [])
    if new_features:
        kept = [DEX039_REPLACEMENTS.get(p, p) for p in passes
                if p in DEX039_PASSES or p in DEX039_REPLACEMENTS]
        skipped = [p for p in passes if p not in DEX039_PASSES]
    else:
        kept, skipped = list(passes), []
    if "ClassReorderingPass" not in kept:
        kept.append("ClassReorderingPass")
    data.setdefault("redex", {})["passes"] = kept
    data["support_dex_version"] = max(version,
                                      data.get("support_dex_version", 35))
    path = os.path.join(workdir, "config.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1)
    return path, list(dict.fromkeys(skipped))


def check_redex_reads_new_dex(redex):
    """Raise Error unless `redex` can be given dex 037 and later input.

    For such input the driver runs the whole config, and relies on
    redex-all to stop at a pass that does not support the features the code
    uses (NEW_DEX_FEATURES_RE). An older redex-all, such as v2.4's, runs
    those passes anyway. It is known by DeoptfuscatorDeadValuesPass, which
    came with that check in v2.5.
    """
    try:
        passes = run([redex, "--show-passes"], False)
    except Error as e:
        raise Error(str(e) + quarantine_hint(redex)) from None
    if not re.search(r"^\s*\d+: DeoptfuscatorDeadValuesPass\s*$", passes,
                     re.MULTILINE):
        raise Error(f"{redex} is older than this script (it has no "
                    "DeoptfuscatorDeadValuesPass): on dex 037 and later "
                    "input, it would run passes that do not support the "
                    "code. Use the redex-all of the same release "
                    "(--redex or $REDEX), or update it.")


def run_redex(redex, config, keep_rules, dex_paths, workdir, verbose):
    # No --apkdir: the keep rules already keep every class, so redex does not
    # need the manifest (which obfuscators often mangle).
    outdir = os.path.join(workdir, "out")
    # A run that stopped at new dex features may have left files behind.
    shutil.rmtree(outdir, ignore_errors=True)
    os.makedirs(outdir)
    try:
        run([redex, "--config", config, "--proguard-config", keep_rules,
             "--outdir", outdir] + dex_paths, verbose)
    except Error as e:
        stops = list(NEW_DEX_FEATURES_RE.finditer(getattr(e, "output", "")))
        if stops:
            raise NewDexFeatures(int(stops[-1].group(1)),
                                 stops[-1].group(2)) from None
        raise Error(str(e) + quarantine_hint(redex)) from None
    out = sorted((n for n in os.listdir(outdir) if DEX_RE.fullmatch(n)),
                 key=dex_sort_key)
    if not out:
        raise Error("redex-all produced no dex files")
    return outdir, out


def repack(apk, outdir, dex_names, unsigned_apk):
    """Copy `apk` without its dex files and signature, adding the new dex."""
    with zipfile.ZipFile(apk) as src, \
            zipfile.ZipFile(unsigned_apk, "w") as dst:
        for info in src.infolist():
            if DEX_RE.fullmatch(info.filename) or \
                    SIGNATURE_RE.fullmatch(info.filename):
                continue
            # Keep each entry's compression: resources.arsc and native
            # libraries must often stay stored.
            dst.writestr(info, src.read(info.filename))
        for name in dex_names:
            dst.write(os.path.join(outdir, name), name,
                      compress_type=zipfile.ZIP_DEFLATED)


def default_output(apk):
    base = os.path.basename(apk)
    stem = base[:-4] if base.lower().endswith(".apk") else base
    return os.path.join(os.getcwd(), stem + "_deobfuscated.apk")


def load_report(outdir):
    """The DeoptfuscatorPass's report, or None if it wrote none."""
    path = os.path.join(outdir, "meta", "deoptfuscator-report.json")
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def summarize(report):
    """The counts of the DeoptfuscatorPass's report, or None without one.

    kept_reasons counts the kept candidates by the reason the pass gives,
    most frequent first.
    """
    if report is None:
        return None
    kept = report.get("kept_candidates", [])
    reasons = collections.Counter(c.get("reason", "?") for c in kept)
    return {
        "opaque_predicates_resolved": report.get("parity_tests_resolved", 0),
        "counter_fields_removed": len(report.get("removed_fields", [])),
        "candidates_kept": len(kept),
        "reads_replaced": report.get("reads_replaced", 0),
        "writes_removed": report.get("writes_removed", 0),
        "kept_reasons": dict(reasons.most_common()),
    }


def write_report(report, path):
    """Write the pass's report as JSON ({} if the pass wrote none)."""
    with open(path, "w", encoding="utf-8") as f:
        json.dump(report or {}, f, ensure_ascii=False, indent=1)


def print_report(report, log=print):
    s = summarize(report)
    if s is None:
        return
    log(f"      opaque predicates resolved: "
        f"{s['opaque_predicates_resolved']}, counter fields "
        f"removed: {s['counter_fields_removed']}, kept: "
        f"{s['candidates_kept']}")
    log(f"      reads replaced: {s['reads_replaced']}, "
        f"writes removed: {s['writes_removed']}")


def deobfuscate(apk, output=None, config=None, keep_rules=None, redex=None,
                sign=True, keystore=None, ks_pass="pass:123456",
                keep_workdir=False, verbose=False, log=print):
    """Deobfuscate `apk` and write the result to `output`.

    redex-all is `redex`, $REDEX, the one in bin/ next to this file (as in
    the release tarball) or the one on PATH.
    Returns a dict with "output" (absolute path), "signed", "dex_files",
    "dex_version" (of the input, e.g. 39), "skipped_passes" (passes of the
    config left out because redex-all does not run them on code that uses
    the features of dex 037 and later; empty if the code uses none), "report"
    (the DeoptfuscatorPass's report, or None) and, with `keep_workdir`,
    "workdir". Progress goes to `log`; with `verbose`, the
    tools' own output goes to this process's stderr. Raises Error, OSError
    or zipfile.BadZipFile.
    """
    config = config or os.path.join(ROOT, "config", "default.json")
    keep_rules = keep_rules or os.path.join(ROOT, "config", "keep-all.pro")
    keystore = keystore or os.path.join(ROOT, "deoptfuscator.keystore")
    # The input before the tools: a wrong path is the likelier mistake, and a
    # missing redex-all should not hide it.
    with open(apk, "rb"):
        pass
    redex = find_tool("redex-all", redex or os.environ.get("REDEX"))
    if sign:
        zipalign = find_tool("zipalign")
        apksigner = find_tool("apksigner")
    output = os.path.abspath(output or default_output(apk))
    result = {"output": output, "signed": sign}

    workdir = tempfile.mkdtemp(prefix="deoptfuscator-")
    try:
        dex_paths = extract_dex(apk, workdir)
        result["dex_files"] = len(dex_paths)
        version = input_dex_version(dex_paths)
        result["dex_version"] = version
        result["skipped_passes"] = []
        log(f"[1/3] redex: {len(dex_paths)} dex file(s), dex {version:03d}")
        if version >= 37:
            check_redex_reads_new_dex(redex)
        try:
            outdir, dex_names = run_redex(
                redex, config_for_version(config, version, workdir)[0],
                keep_rules, dex_paths, workdir, verbose)
        except NewDexFeatures as e:
            # Only redex-all knows whether the code uses them: it stops at
            # the first pass that does not support them and writes nothing.
            # Run again with the passes that support them.
            limited, skipped = config_for_version(config, version, workdir,
                                                  new_features=True)
            result["skipped_passes"] = skipped
            log(f"      {e}; running again with only the passes that "
                "support them")
            log(f"      left out: {', '.join(skipped)}")
            for old, new in DEX039_REPLACEMENTS.items():
                if old in skipped:
                    log(f"      {new} runs in place of {old}")
            outdir, dex_names = run_redex(redex, limited, keep_rules,
                                          dex_paths, workdir, verbose)
        result["report"] = load_report(outdir)
        print_report(result["report"], log)

        log("[2/3] repacking")
        unsigned = os.path.join(workdir, "unsigned.apk")
        repack(apk, outdir, dex_names, unsigned)
        if not sign:
            shutil.copyfile(unsigned, output)
        else:
            log("[3/3] zipalign + apksigner")
            aligned = os.path.join(workdir, "aligned.apk")
            run([zipalign, "-f", "-p", "4", unsigned, aligned], verbose)
            # v4 signing would leave an extra .idsig file next to the APK.
            run([apksigner, "sign", "--ks", keystore, "--ks-pass", ks_pass,
                 "--v4-signing-enabled", "false", "--out", output, aligned],
                verbose)
    finally:
        if keep_workdir:
            log(f"workdir kept: {workdir}")
            result["workdir"] = workdir
        else:
            shutil.rmtree(workdir, ignore_errors=True)
    return result


def utf8_output():
    """Write stdout and stderr as UTF-8.

    Obfuscated names are often outside the locale's encoding, and Windows
    writes pipes and files in its ANSI code page (cp1252, for one), where
    printing them raises UnicodeEncodeError: the jadx plugin, which reads
    --json output from a pipe, got nothing.
    """
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        encoding = (getattr(stream, "encoding", None) or "").lower()
        if reconfigure and encoding.replace("-", "") != "utf8":
            reconfigure(encoding="utf-8", errors="backslashreplace")


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Undo counter-based control-flow obfuscation in an APK.")
    parser.add_argument("apk", help="obfuscated APK")
    parser.add_argument("-o", "--output",
                        help="output APK (default: <name>_deobfuscated.apk)")
    parser.add_argument("-c", "--config",
                        default=os.path.join(ROOT, "config", "default.json"),
                        help="redex config (default: config/default.json)")
    parser.add_argument("-k", "--keep-rules",
                        default=os.path.join(ROOT, "config", "keep-all.pro"),
                        help="ProGuard keep rules for redex "
                             "(default: config/keep-all.pro, keeps everything)")
    parser.add_argument("--redex", default=os.environ.get("REDEX"),
                        help="path to redex-all (default: $REDEX, bin/ "
                        "next to this script, or PATH)")
    parser.add_argument("--keystore",
                        default=os.path.join(ROOT, "deoptfuscator.keystore"))
    parser.add_argument("--ks-pass", default="pass:123456",
                        help="apksigner --ks-pass value")
    parser.add_argument("--no-sign", action="store_true",
                        help="skip zipalign and apksigner")
    parser.add_argument("--keep-workdir", action="store_true",
                        help="keep the temporary directory for debugging")
    parser.add_argument("--report", metavar="FILE",
                        help="write the DeoptfuscatorPass's report (JSON: "
                             "removed counter fields, kept candidates and "
                             "why) to FILE")
    parser.add_argument("--json", action="store_true",
                        help="print the result as one JSON object on stdout "
                             "(progress goes to stderr)")
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args(argv)
    utf8_output()

    def log(*a):
        print(*a, file=sys.stderr if args.json else sys.stdout)

    try:
        result = deobfuscate(
            args.apk, args.output, args.config, args.keep_rules, args.redex,
            sign=not args.no_sign, keystore=args.keystore,
            ks_pass=args.ks_pass, keep_workdir=args.keep_workdir,
            verbose=args.verbose, log=log)
        if args.report:
            write_report(result["report"], args.report)
    except (Error, OSError, zipfile.BadZipFile) as e:
        print(f"error: {error_text(e)}", file=sys.stderr)
        if args.json:
            print(json.dumps({"error": error_text(e)}, ensure_ascii=False))
        return 1

    if args.json:
        print(json.dumps({
            "output": result["output"],
            "signed": result["signed"],
            "dex_files": result["dex_files"],
            "dex_version": result["dex_version"],
            "skipped_passes": result["skipped_passes"],
            "report": os.path.abspath(args.report) if args.report else None,
            "summary": summarize(result["report"]),
        }, ensure_ascii=False))
    else:
        print(f"done: {result['output']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
