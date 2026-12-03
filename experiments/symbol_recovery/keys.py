#!/usr/bin/env python3
"""Steps 1 and 2 of symbol recovery: which naming clues ("keys") an
obfuscated app offers, and which of them are fake.

Renaming cannot touch what the app shares with the Android platform:
calls to platform APIs, platform fields and types, overrides of platform
methods, manifest component kinds, string constants and resource types. A
name-recovery model (DeGuard-style statistics or an LLM) reads these as
evidence. Counter-based control-flow obfuscation adds fake evidence: junk
branches with platform calls and strings that never run, and counter fields
that every method reads and writes.

Step 1 compares, method by method, the relations ("edges") of each variant
of the same app:

    obfuscated  the input
    v1          Deoptfuscator v1 output (2020)
    redex-only  the v2 pipeline without DeoptfuscatorPass (reference only:
                its constant propagation rewrites null dereferences in junk
                code into synthesized NullPointerException throws)
    v2          Deoptfuscator v2 output

Methods keep their names in every variant, so they are compared by
signature. Keys present in an obfuscated method but not in its v2 version
were only in code that v2 removed as provably dead.

Step 2 lists the keys that remain in v2, per class and method, and explains
which names survived renaming.

    python3 keys.py --variant obfuscated=OBF.apk --variant v2=V2.apk \\
        [--variant NAME=APK ...] --report deoptfuscator-report.json \\
        --out results/keys.json --profiles results/key_profiles_v2.json

The report (from `deoptfuscator.py --keep-workdir`, out/meta/) lists the
counter fields DeoptfuscatorPass removed.
"""

import argparse
import collections
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import apkinfo  # noqa: E402

PLATFORM_KINDS = ("platform_calls", "platform_fields", "platform_types")
KINDS = ("app_calls", "app_fields", *PLATFORM_KINDS, "strings", "resources")


def counter_fields(report_path):
    with open(report_path) as f:
        report = json.load(f)
    # "Lcls;.name:I" -> "Lcls;->name:I"
    return {re.sub(r";\.", ";->", f["field"], count=1)
            for f in report["removed_fields"]}


def platform_keys(refs):
    return refs.platform_calls | refs.platform_fields | refs.platform_types


def variant_summary(program, counters):
    edges = collections.Counter()
    field_users = collections.defaultdict(set)
    with_code = with_platform = with_any = touching_counters = 0
    for m in program.methods():
        if m.encoded.get_code() is None:
            continue
        with_code += 1
        r = program.refs(m)
        for kind in KINDS:
            edges[kind] += len(getattr(r, kind))
        edges["counter_fields"] += len(r.app_fields & counters)
        for f in r.app_fields:
            field_users[f].add(m.key)
        touching_counters += bool(r.app_fields & counters)
        with_platform += bool(platform_keys(r))
        with_any += bool(platform_keys(r) or r.strings or r.resources or
                         program.overridden_platform_method(m))
    pairs = collections.Counter()
    for f, users in field_users.items():
        k = len(users)
        pairs["counter" if f in counters else "other"] += k * (k - 1) // 2
    return {
        "methods_with_code": with_code,
        "methods_with_platform_key": with_platform,
        "methods_with_any_key": with_any,
        "methods_touching_counter_fields": touching_counters,
        "edges": dict(edges),
        "method_pairs_sharing_a_field": dict(pairs),
    }


def fake_keys(obf, v2):
    """Keys of each method in `obf` that its version in `v2` lacks."""
    removed = {k: collections.Counter() for k in KINDS}
    added = {k: 0 for k in KINDS}
    lost_all_platform, lost_methods = [], 0
    v2_methods = {m.key: m for m in v2.methods()}
    for m in obf.methods():
        if m.encoded.get_code() is None or m.key not in v2_methods:
            continue
        a, b = obf.refs(m), v2.refs(v2_methods[m.key])
        changed = False
        for kind in KINDS:
            gone = getattr(a, kind) - getattr(b, kind)
            removed[kind].update(gone)
            added[kind] += len(getattr(b, kind) - getattr(a, kind))
            changed |= bool(gone) and kind != "app_fields"
        lost_methods += changed
        if platform_keys(a) and not platform_keys(b):
            lost_all_platform.append({
                "method": m.key,
                "fake_platform_keys": sorted(platform_keys(a))})
    return {
        "removed_edges": {k: sum(v.values()) for k, v in removed.items()},
        "added_edges": added,
        "methods_losing_some_key": lost_methods,
        "methods_losing_all_platform_keys": len(lost_all_platform),
        "examples_losing_all_platform_keys": lost_all_platform[:10],
        "most_common_fake_platform_calls":
            removed["platform_calls"].most_common(10),
        "most_common_fake_strings": removed["strings"].most_common(10),
    }


def name_keys(program):
    """Which names renaming had to leave alone, and why."""
    components = program.components()
    overrides = collections.Counter()
    forced, free_ascii = 0, []
    named = 0
    for m in program.methods():
        if m.name.startswith("<"):
            continue
        named += 1
        o = program.overridden_platform_method(m)
        if o:
            forced += 1
            overrides[o.split("->")[0]] += 1
        elif re.fullmatch(r"[A-Za-z_][A-Za-z0-9_$]{3,}", m.name):
            free_ascii.append(m.key)
    roles = collections.Counter()
    for c in program.classes:
        sup = [s for s in program.platform_supertypes(c)
               if s != "Ljava/lang/Object;"]
        roles["with platform supertype" if sup else "plain"] += 1
    return {
        "classes": len(program.classes),
        "component_classes": dict(sorted(components.items())),
        "classes_by_platform_supertype": dict(roles),
        "methods_excluding_constructors": named,
        "methods_overriding_platform": forced,
        "overrides_by_platform_class": overrides.most_common(15),
        # names of 4+ ASCII characters that no platform override forces:
        # candidates for names the obfuscator kept for another reason
        "other_long_ascii_method_names": free_ascii,
    }


def profiles(program):
    """Per class and method: the keys left for a name-recovery model."""
    components = program.components()
    out = {}
    for name, c in sorted(program.classes.items()):
        methods = {}
        for m in sorted(c.methods.values(), key=lambda m: m.key):
            r = program.refs(m)
            methods[m.name + m.desc] = {
                "override": program.overridden_platform_method(m),
                "platform_calls": sorted(r.platform_calls),
                "platform_fields": sorted(r.platform_fields),
                "platform_types": sorted(r.platform_types),
                "strings": sorted(r.strings),
                "resource_types": sorted(
                    {program.resource_type(x) or "?" for x in r.resources}),
            }
        out[name] = {
            "component": components.get(name),
            "platform_supertypes": [
                s for s in program.platform_supertypes(name)
                if s != "Ljava/lang/Object;"],
            "methods": methods,
        }
    return out


def coverage(profile):
    """How many methods (with any key data) have each kind of key."""
    n = collections.Counter()
    for c in profile.values():
        for m in c["methods"].values():
            n["methods"] += 1
            platform = (m["platform_calls"] or m["platform_fields"] or
                        m["platform_types"])
            n["override"] += bool(m["override"])
            n["platform_api"] += bool(platform)
            n["strings"] += bool(m["strings"])
            n["resources"] += bool(m["resource_types"])
            n["class_is_component"] += bool(c["component"])
            n["class_has_platform_supertype"] += bool(c["platform_supertypes"])
            n["no_key_at_all"] += not (m["override"] or platform or
                                       m["strings"] or m["resource_types"] or
                                       c["component"] or
                                       c["platform_supertypes"])
    return dict(n)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--variant", action="append", required=True,
                    metavar="NAME=APK")
    ap.add_argument("--report", required=True,
                    help="deoptfuscator-report.json of the v2 run")
    ap.add_argument("--android-jar", default=apkinfo.ANDROID_JAR)
    ap.add_argument("--out", required=True)
    ap.add_argument("--profiles", help="write v2 key profiles here")
    args = ap.parse_args()

    platform = apkinfo.Platform(args.android_jar)
    counters = counter_fields(args.report)
    programs = {}
    for v in args.variant:
        name, path = v.split("=", 1)
        programs[name] = apkinfo.Program(path, platform)

    result = {"counter_fields": len(counters), "variants": {}}
    for name, program in programs.items():
        result["variants"][name] = variant_summary(program, counters)
    base = programs["obfuscated"]
    result["fake_keys"] = {
        name: fake_keys(base, program)
        for name, program in programs.items() if name != "obfuscated"}
    v2 = programs["v2"]
    result["name_keys_v2"] = name_keys(v2)
    profile = profiles(v2)
    result["key_coverage_v2"] = coverage(profile)
    result["key_coverage_obfuscated"] = coverage(profiles(base))

    with open(args.out, "w") as f:
        json.dump(result, f, indent=2, ensure_ascii=False)
    if args.profiles:
        with open(args.profiles, "w") as f:
            json.dump(profile, f, indent=1, ensure_ascii=False)
    print(json.dumps({k: result[k] for k in ("counter_fields", "variants")},
                     indent=1))


if __name__ == "__main__":
    main()
