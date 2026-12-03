#!/usr/bin/env python3
"""Step 3 of symbol recovery: give library code in an obfuscated app its
original names back, by matching it against the library's published build.

The 2buntu fixture embeds Universal Image Loader (UIL) with every class,
method and field renamed. Where a reference method and an app method are the
same code, the app method can take the reference's name; no model has to
guess it. This script

1. seeds: finds, for every reference method with 5..200 basic blocks, the app
   methods whose CFG matches it (cfgmatch: MCS with one-sided theta, the best
   configuration of experiments/oss_matching), similarity >= tau;
2. maps classes: each seed votes for its (reference class, app class) pair
   with its similarity; pairs are assigned one-to-one, highest vote first;
3. propagates, until nothing changes:
   - classes, from the types that mapped methods' descriptors put side by
     side and from superclasses and interfaces of mapped classes;
   - methods, inside each mapped class pair: a method takes the only
     candidate whose descriptor is consistent with the class mapping (same
     static flag, same constructor kind); several candidates are told apart
     by CFG similarity (mutual best, at least --tie-tau);
   - fields, inside each mapped class pair: the only field of a consistent
     type.

Ground truth (names are obfuscated, so it comes from what renaming keeps):

- string anchors: a reference method and an app method that share a string
  literal (6+ characters) occurring in exactly one method on each side; a
  reference class whose anchored methods all lie in one app class is
  anchored to that class;
- kept names: a method that overrides a platform method keeps its name, so a
  mapped pair in which either side overrides one must have equal names;
- control: gson is matched together with UIL but is not in the app, so every
  gson class or method mapped is a false positive.

Reference libraries are built like experiments/oss_matching/run_uil.py's
best setting: Maven jar -> ProGuard (proguard-library.pro) -> dx -> the v2
Redex pipeline (no DeoptfuscatorPass effect: there are no counters). Jars come
from --cache; nothing is downloaded if they are there.

    REDEX=... python3 libnames.py --cache DIR \\
        --target obfuscated=../../tests/fixtures/2buntu/obfuscated.apk \\
        --target v2=V2.apk --out results/libnames.json \\
        --mapping-dir results

Needs: proguard, dalvik-exchange, redex-all ($REDEX), python packages
networkx and androguard, android.jar of API 23.
"""

import argparse
import collections
import json
import os
import sys
import tempfile
import time
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
OSS = os.path.join(ROOT, "experiments", "oss_matching")
sys.path.insert(0, HERE)
sys.path.insert(0, OSS)

import apkinfo  # noqa: E402
import cfgmatch  # noqa: E402
import run_uil  # noqa: E402

LIBS = {"uil": (*run_uil.UIL, "1.9.3"), "gson": run_uil.GSON}
CONTROL = "gson"
OBJECT = {"Ljava/lang/Object;"}


# --------------------------------------------------------------------------
# Descriptors and types


def split_desc(desc):
    """"(I[Ljava/lang/String;)V" -> (("I", "[Ljava/lang/String;"), "V")."""
    params, i, end = [], 1, desc.index(")")
    while i < end:
        j = i
        while desc[j] == "[":
            j += 1
        j = desc.index(";", j) + 1 if desc[j] == "L" else j + 1
        params.append(desc[i:j])
        i = j
    return tuple(params), desc[end + 1:]


class Side:
    """One program (reference libraries or the app) with its CFGs."""

    def __init__(self, program, cfgs):
        self.p = program
        self.cfg = {cfgmatch_key(m): m for m in cfgs}

    def is_app(self, t):
        return t in self.p.classes

    def generated(self, m):
        """Compiler-generated code (synthetic methods, and every method of
        a synthetic class such as an enum switch map) has the same shape in
        any program, so it says nothing about which library it came from."""
        return bool((m.access | self.p.classes[m.cls].access) &
                    apkinfo.ACC_SYNTHETIC)


def cfgmatch_key(m):
    return apkinfo.norm(m.name)


EXACT, LOOSE = "exact", "loose"


class Mapping:
    def __init__(self, ref, tgt, platform):
        self.ref, self.tgt, self.platform = ref, tgt, platform
        self.cls, self.cls_inv, self.cls_how = {}, {}, {}
        self.meth, self.meth_inv, self.meth_how = {}, {}, {}
        self.meth_loose = {}  # reference method -> non-exact type matches
        self.fld, self.fld_inv = {}, {}

    def add_class(self, r, t, how):
        assert r not in self.cls and t not in self.cls_inv
        self.cls[r], self.cls_inv[t], self.cls_how[r] = t, r, how

    def add_method(self, r, t, how):
        assert r.key not in self.meth and t.key not in self.meth_inv
        self.meth[r.key], self.meth_inv[t.key] = t, r
        self.meth_how[r.key] = how
        self.meth_loose[r.key] = sorted(self.desc_kinds(r, t) - {EXACT,
                                                                 "wild"})

    def class_kind_ok(self, rc, tc):
        """Renaming keeps interfaces interfaces and classes classes."""
        flag = apkinfo.ACC_INTERFACE
        return not ((self.ref.p.classes[rc].access ^
                     self.tgt.p.classes[tc].access) & flag)

    def type_match(self, rt, tt):
        """How a reference type can correspond to an app type:
        "exact"; "wild" (an unmapped reference class and an unmapped app
        class); "subtype" (two platform classes, one extending the other:
        the app's optimizer narrowed the type); "unboxed" (a reference enum
        and int: the app's optimizer replaced the enum by its ordinal); or
        None (contradiction)."""
        rd, td = len(rt) - len(rt.lstrip("[")), len(tt) - len(tt.lstrip("["))
        if rd != td:
            return None
        rt, tt = rt[rd:], tt[td:]
        if not rt.startswith("L"):
            return EXACT if rt == tt else None
        if self.ref.is_app(rt):
            if tt == "I" and self.ref.p.classes[rt].super == "Ljava/lang/Enum;":
                return "unboxed"
            if rt in self.cls:
                return EXACT if self.cls[rt] == tt else None
            return "wild" if self.tgt.is_app(tt) and tt not in self.cls_inv \
                else None
        if self.platform.get(rt) is not None:
            if rt == tt:
                return EXACT
            if self.platform.get(tt) is not None and \
                    "Ljava/lang/Object;" not in (rt, tt) and \
                    (rt in self.platform.supertypes(tt) or
                     tt in self.platform.supertypes(rt)):
                return "subtype"
            return None
        # outside both the reference and android.jar: may have been renamed
        if rt == tt:
            return EXACT
        return "wild" if self.tgt.is_app(tt) and tt not in self.cls_inv \
            else None

    def desc_kinds(self, r, t):
        """Set of type_match results over the descriptor positions of two
        methods, or None when they cannot be the same method (also: same
        constructor kind, same parameter count, and the same static flag,
        except that the app's optimizer may make an instance method that
        does not use `this` static: "made-static")."""
        if (r.name.startswith("<") or t.name.startswith("<")) and \
                r.name != t.name or r.static and not t.static:
            return None
        (rp, rr), (tp, tr) = split_desc(r.desc), split_desc(t.desc)
        if len(rp) != len(tp):
            return None
        kinds = {"made-static"} if t.static and not r.static else set()
        for a, b in zip((*rp, rr), (*tp, tr)):
            k = self.type_match(a, b)
            if k is None:
                return None
            kinds.add(k)
        return kinds

    def desc_match(self, r, t):
        return self.desc_kinds(r, t) is not None

    def type_pairs(self, r, t):
        """(reference class, app class) pairs a mapped method pair implies."""
        (rp, rr), (tp, tr) = split_desc(r.desc), split_desc(t.desc)
        for a, b in zip((*rp, rr), (*tp, tr)):
            a, b = a.lstrip("["), b.lstrip("[")
            if self.ref.is_app(a) and self.tgt.is_app(b):
                yield a, b

    def context(self, r, t):
        """Calls and field accesses of `r` whose mapped counterparts `t`
        also makes: evidence that does not depend on the CFG."""
        rr, tr = self.ref.p.refs(r), self.tgt.p.refs(t)
        n = sum(self.meth[c].key in tr.app_calls
                for c in rr.app_calls if c in self.meth)
        return n + sum(self.fld[f] in tr.app_fields
                       for f in rr.app_fields if f in self.fld)


# --------------------------------------------------------------------------
# 1-2: CFG seeds and class votes


def seeds(ref, tgt, cfg, tau):
    """reference method key -> [(similarity, app method key)] with
    similarity >= tau, best first."""
    targets = list(tgt.cfg.values())
    out = {}
    for key, m in ref.cfg.items():
        if not cfgmatch.eligible(m, cfg):
            continue
        found = []
        for t in targets:
            if not cfgmatch.size_ok(m, t, cfg):
                continue
            sim = cfgmatch.method_similarity(m, t, cfg, floor=tau)
            if sim >= tau:
                found.append((round(sim, 6), cfgmatch_key(t)))
        if found:
            out[key] = sorted(found, reverse=True)
    return out


def method_of(side, key):
    cls, rest = key.split("->", 1)
    i = rest.index("(")
    return side.p.classes[cls].methods[(rest[:i], rest[i:])]


def usable_seeds(mp, seed):
    """Seed matches that can be the same method: neither side is
    compiler-generated and the descriptors have the same shape (checked
    before any class is mapped)."""
    out = {}
    for key, found in seed.items():
        r = method_of(mp.ref, key)
        if mp.ref.generated(r):
            continue
        ok = []
        for sim, tkey in found:
            t = method_of(mp.tgt, tkey)
            if not mp.tgt.generated(t) and mp.desc_match(r, t):
                ok.append((sim, t))
        if ok:
            out[r] = ok
    return out


def best_of(found):
    return [t for s, t in found if s == found[0][0]]


def class_votes(seed):
    """Each reference method splits its vote between its best matches."""
    votes = collections.Counter()
    for r, found in seed.items():
        best = best_of(found)
        for t in best:
            votes[(r.cls, t.cls)] += found[0][0] / len(best)
    return votes


def accept_seeds(mp, seed):
    """Seed pairs that are each other's only best match, inside a mapped
    class pair, with consistent descriptors. Methods with identical CFGs
    (putFirst/putLast) stay for propagation to tell apart."""
    top = collections.defaultdict(list)  # app method -> [(sim, ref method)]
    for r, found in seed.items():
        for sim, t in found:
            top[t.key].append((sim, r))
    used = 0
    for r, found in sorted(seed.items(), key=lambda x: -x[1][0][0]):
        best = best_of(found)
        if len(best) != 1:
            continue
        t = best[0]
        rivals = [s for s, r2 in top[t.key] if r2 is not r]
        if rivals and max(rivals) >= found[0][0]:
            continue
        if t.key in mp.meth_inv or not mp.desc_match(r, t):
            continue
        if mp.cls.get(r.cls) == t.cls:
            mp.add_method(r, t, "cfg")
            used += 1
        elif r.static and t.static:
            # the app's optimizer moved the static method to another class
            mp.add_method(r, t, "cfg-moved-static")
            used += 1
    return used


# --------------------------------------------------------------------------
# 3: propagation


def tie_similarity(ref, tgt, r, t, cache):
    """CFG similarity of two methods of any size (for tie-breaking),
    normalized by the larger CFG: cfgmatch normalizes by the smaller one,
    so a one-block method would score 1.0 against any method containing a
    similar block."""
    pair = (r.key, t.key)
    if pair not in cache:
        a, b = ref.cfg.get(r.key), tgt.cfg.get(t.key)
        cfg = cfgmatch.Config(theta=0.0, min_blocks=1, max_blocks=10 ** 6,
                              mcs=True)
        cache[pair] = cfgmatch.method_similarity(a, b, cfg) * \
            min(a.blocks, b.blocks) / max(a.blocks, b.blocks) \
            if a and b else 0.0
    return cache[pair]


def pick(r, cands, rivals, score, minimum):
    """The candidate with the highest score, if it is unique, at least
    `minimum`, and `r` beats every rival reference method for it."""
    scored = sorted(((score(r, t), t) for t in cands), key=lambda x: -x[0])
    if not scored or scored[0][0] < minimum or \
            (len(scored) > 1 and scored[1][0] == scored[0][0]):
        return None
    best = scored[0][1]
    if all(score(r2, best) < scored[0][0] for r2 in rivals(best)):
        return best
    return None


def propagate_pair(mp, rc, tc, tie_tau, cache):
    """Map the methods of one mapped class pair; returns how many."""
    rms = [m for m in mp.ref.p.classes[rc].methods.values()
           if m.key not in mp.meth]
    tms = [m for m in mp.tgt.p.classes[tc].methods.values()
           if m.key not in mp.meth_inv]
    cand = {r.key: [t for t in tms if mp.desc_match(r, t)] for r in rms}
    rev = collections.defaultdict(list)
    for r in rms:
        for t in cand[r.key]:
            rev[t.key].append(r)

    def free(r):
        return [t for t in cand[r.key] if t.key not in mp.meth_inv]

    def rivals(t, r):
        return [x for x in rev[t.key] if x is not r and x.key not in mp.meth]

    def cfg_sim(a, b):
        return tie_similarity(mp.ref, mp.tgt, a, b, cache)

    changed = 0
    for r in rms:  # the only candidate, both ways
        c = free(r)
        if len(c) == 1 and not rivals(c[0], r):
            mp.add_method(r, c[0], "descriptor")
            changed += 1
    for r in rms:  # several: calls and fields, then the CFG
        if r.key in mp.meth or not free(r):
            continue
        for how, score, minimum in (("descriptor+context", mp.context, 1),
                                    ("descriptor+cfg", cfg_sim, tie_tau)):
            t = pick(r, free(r), lambda t, r=r: rivals(t, r), score, minimum)
            if t is not None:
                mp.add_method(r, t, how)
                changed += 1
                break
    return changed


def propagate_methods(mp, tie_tau, cache):
    return sum(propagate_pair(mp, rc, tc, tie_tau, cache)
               for rc, tc in list(mp.cls.items()))


def class_proposals(mp):
    """(reference class, app class) -> {evidence kind: count}."""
    prop = collections.defaultdict(collections.Counter)
    for rkey, t in mp.meth.items():
        r = method_of(mp.ref, rkey)
        for a, b in mp.type_pairs(r, t):
            prop[(a, b)]["descriptor-types"] += 1
    for rc, tc in mp.cls.items():
        r, t = mp.ref.p.classes[rc], mp.tgt.p.classes[tc]
        if mp.ref.is_app(r.super) and mp.tgt.is_app(t.super):
            prop[(r.super, t.super)]["superclass"] += 1
        ri = [i for i in r.interfaces if mp.ref.is_app(i)]
        ti = [i for i in t.interfaces if mp.tgt.is_app(i)]
        if len(ri) == len(ti) == 1:
            prop[(ri[0], ti[0])]["interface"] += 1
        # Not used: nesting (Outer$Inner). The app's optimizer moves static
        # methods between classes and re-nests their helper types under the
        # new host (IoUtils$CopyListener became an inner type of
        # DisplayBitmapTask), so the outer class of a mapped inner class is
        # not evidence.
    return {k: v for k, v in prop.items()
            if k[0] not in mp.cls and k[1] not in mp.cls_inv and
            mp.class_kind_ok(*k)}


def propagate_classes(mp):
    prop = class_proposals(mp)
    by_ref, by_tgt = collections.defaultdict(list), \
        collections.defaultdict(list)
    for (a, b), ev in prop.items():
        n = sum(ev.values())
        by_ref[a].append((n, b))
        by_tgt[b].append((n, a))
    changed = 0
    for (a, b), ev in sorted(prop.items(), key=lambda x: -sum(x[1].values())):
        if a in mp.cls or b in mp.cls_inv:
            continue
        n = sum(ev.values())
        if all(m < n for m, x in by_ref[a] if x != b) and \
                all(m < n for m, x in by_tgt[b] if x != a):
            mp.add_class(a, b, "+".join(sorted(ev)))
            changed += 1
    return changed


def map_fields(mp):
    """Inside mapped class pairs: the only unmapped field of a consistent
    type, both ways."""
    changed = 0
    for rc, tc in mp.cls.items():
        rf = {f"{rc}->{n}:{d}": d for n, d in mp.ref.p.classes[rc].fields.items()
              if f"{rc}->{n}:{d}" not in mp.fld}
        tf = {f"{tc}->{n}:{d}": d for n, d in mp.tgt.p.classes[tc].fields.items()
              if f"{tc}->{n}:{d}" not in mp.fld_inv}
        cand = {r: [t for t, td in tf.items() if mp.type_match(rd, td)]
                for r, rd in rf.items()}
        for r, c in cand.items():
            if len(c) == 1 and c[0] not in mp.fld_inv and \
                    sum(c[0] in x for x in cand.values()) == 1:
                mp.fld[r], mp.fld_inv[c[0]] = c[0], r
                changed += 1
    return changed


def recover(ref, tgt, platform, seed, args):
    mp = Mapping(ref, tgt, platform)
    seed = usable_seeds(mp, seed)
    for (rc, tc), v in class_votes(seed).most_common():
        if v >= args.min_class_vote and rc not in mp.cls and \
                tc not in mp.cls_inv and mp.class_kind_ok(rc, tc):
            mp.add_class(rc, tc, "cfg-votes")
    mp.seed_stats = {"usable": len(seed), "accepted": accept_seeds(mp, seed)}
    cache, rounds = {}, 0
    while True:
        rounds += 1
        n = propagate_classes(mp) + map_fields(mp) + \
            propagate_methods(mp, args.tie_tau, cache)
        if not n:
            break
    mp.rounds = rounds
    return mp


# --------------------------------------------------------------------------
# Evaluation


def unique_strings(program):
    owners = collections.defaultdict(set)
    for m in program.methods():
        for s in program.refs(m).strings:
            if len(s) >= 6:
                owners[s].add(m.key)
    return {s: next(iter(o)) for s, o in owners.items() if len(o) == 1}


def anchors(ref, tgt):
    ru, tu = unique_strings(ref.p), unique_strings(tgt.p)
    pairs = collections.defaultdict(set)
    for s, r in ru.items():
        if s in tu:
            pairs[r].add(tu[s])
    methods = {r: next(iter(t)) for r, t in pairs.items() if len(t) == 1}
    by_class = collections.defaultdict(set)
    for r, t in methods.items():
        by_class[r.split("->")[0]].add(t.split("->")[0])
    classes = {r: next(iter(t)) for r, t in by_class.items() if len(t) == 1}
    return methods, classes


def lib_of(libs, cls):
    return next((name for name, classes in libs.items() if cls in classes),
                None)


def evaluate(mp, libs, anchor_m, anchor_c):
    out = {}
    for lib in libs:
        cls = {r: t for r, t in mp.cls.items() if lib_of(libs, r) == lib}
        meth = {r: t for r, t in mp.meth.items()
                if lib_of(libs, r.split("->")[0]) == lib}
        fld = [r for r in mp.fld if lib_of(libs, r.split("->")[0]) == lib]
        res = {
            "reference_classes": len(libs[lib]),
            "reference_methods": sum(
                len(mp.ref.p.classes[c].methods) for c in libs[lib]),
            "classes_mapped": len(cls),
            "classes_by_evidence": dict(collections.Counter(
                mp.cls_how[r] for r in cls)),
            "methods_mapped": len(meth),
            "methods_by_evidence": dict(collections.Counter(
                mp.meth_how[r] for r in meth)),
            "fields_mapped": len(fld),
            # methods matched only through an optimizer transformation
            "methods_with_loose_types": dict(collections.Counter(
                k for r in meth for k in mp.meth_loose[r])),
        }
        if lib != CONTROL:
            # A mapped pair is checkable when either side is anchored: it is
            # correct when it is the anchor pair, wrong otherwise.
            ca = {r: t for r, t in anchor_c.items() if lib_of(libs, r) == lib}
            ca_inv = set(anchor_c.values())
            res["class_anchors"] = {
                "anchored": len(ca),
                "anchored_mapped": sum(r in cls for r in ca),
                "checkable": sum(r in ca or t in ca_inv
                                 for r, t in cls.items()),
                "correct": sum(ca.get(r) == t for r, t in cls.items()),
            }
            # renaming keeps platform supertypes (Runnable, AbstractQueue)
            sup = {"checkable": 0, "equal": 0}
            for r, t in cls.items():
                a = set(mp.ref.p.platform_supertypes(r)) - OBJECT
                b = set(mp.tgt.p.platform_supertypes(t)) - OBJECT
                if a or b:
                    sup["checkable"] += 1
                    sup["equal"] += a == b
            res["platform_supertype_check"] = sup
            ma = {r: t for r, t in anchor_m.items()
                  if lib_of(libs, r.split("->")[0]) == lib}
            ma_inv = set(anchor_m.values())
            res["method_anchors"] = {
                "anchored": len(ma),
                "anchored_mapped": sum(r in meth for r in ma)}
            for how in (None, *sorted(set(mp.meth_how.values()))):
                sel = {r: t.key for r, t in meth.items()
                       if (r in ma or t.key in ma_inv) and
                       (how is None or mp.meth_how[r] == how)}
                res["method_anchors"][how or "all"] = {
                    "checkable": len(sel),
                    "correct": sum(ma.get(r) == t for r, t in sel.items()),
                }
            kept = collections.defaultdict(lambda: [0, 0])
            for r, t in meth.items():
                rm = method_of(mp.ref, r)
                if rm.name.startswith("<") or not (
                        mp.ref.p.overridden_platform_method(rm) or
                        mp.tgt.p.overridden_platform_method(t)):
                    continue
                for how in ("all", mp.meth_how[r]):
                    kept[how][0] += 1
                    kept[how][1] += rm.name == t.name
            res["kept_name_check"] = {
                how: {"checkable": n, "correct": c}
                for how, (n, c) in sorted(kept.items())}
            # field accesses of mapped methods that their counterparts make
            # on the mapped field (inlining lowers this for correct maps)
            n = agree = 0
            for r, t in meth.items():
                tr = mp.tgt.p.refs(t).app_fields
                for f in mp.ref.p.refs(method_of(mp.ref, r)).app_fields:
                    if f in mp.fld:
                        n += 1
                        agree += mp.fld[f] in tr
            res["field_usage_check"] = {"accesses": n, "agree": agree}
        out[lib] = res
    return out


def write_mapping(mp, libs, path):
    """ProGuard-style mapping (original -> obfuscated) for UIL."""
    def java(t):
        dims = len(t) - len(t.lstrip("["))
        t = t[dims:]
        prim = {"V": "void", "Z": "boolean", "B": "byte", "C": "char",
                "S": "short", "I": "int", "J": "long", "F": "float",
                "D": "double"}
        name = prim.get(t) or t[1:-1].replace("/", ".")
        return name + "[]" * dims

    with open(path, "w", encoding="utf-8") as f:
        for rc in sorted(mp.cls):
            if lib_of(libs, rc) == CONTROL:
                continue
            f.write(f"{java(rc)} -> {java(mp.cls[rc])}:"
                    f"  # {mp.cls_how[rc]}\n")
            for key, t in sorted(mp.fld.items()):
                if key.startswith(rc + "->"):
                    name, desc = key.split("->")[1].split(":")
                    f.write(f"    {java(desc)} {name} -> "
                            f"{t.split('->')[1].split(':')[0]}\n")
            for key, t in sorted(mp.meth.items()):
                if key.startswith(rc + "->"):
                    r = method_of(mp.ref, key)
                    params, ret = split_desc(r.desc)
                    f.write(f"    {java(ret)} {r.name}("
                            f"{','.join(java(p) for p in params)}) -> "
                            f"{t.name}  # {mp.meth_how[key]}\n")


def merged(mp, r, t):
    """True if app class `t` implements more of the app's own interfaces than
    reference class `r` implements library interfaces: the app's build
    merged another class into it (its name then fits only some of its
    members)."""
    ri = sum(mp.ref.is_app(i) for i in mp.ref.p.classes[r].interfaces)
    ti = sum(mp.tgt.is_app(i) for i in mp.tgt.p.classes[t].interfaces)
    return ti > ri


def write_pairs(mp, libs, path):
    """The same mapping as JSON, keyed by reference descriptor, with the app
    descriptor and the evidence (input of llmnames.py)."""
    keep = [r for r in mp.cls if lib_of(libs, r) != CONTROL]
    out = {
        "classes": {r: {"app": mp.cls[r], "how": mp.cls_how[r],
                        "merged": merged(mp, r, mp.cls[r])}
                    for r in sorted(keep)},
        "methods": {r: {"app": t.key, "how": mp.meth_how[r]}
                    for r, t in sorted(mp.meth.items())
                    if r.split("->")[0] in keep},
        "fields": {r: {"app": t} for r, t in sorted(mp.fld.items())
                   if r.split("->")[0] in keep},
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=1, ensure_ascii=False)


# --------------------------------------------------------------------------


def build_reference(work, args):
    """Normalized UIL + gson in one zip (classes.dex, classes2.dex)."""
    dexes = {}
    for lib, coords in LIBS.items():
        jar = run_uil.fetch_jar(args.cache, *coords)
        jar = run_uil.proguard(jar, work, args.ref_proguard)
        dex = run_uil.jar_to_dex(jar, work)
        dexes[lib] = run_uil.normalize(dex, work, lib, args.redex_config)
    path = os.path.join(work, "reference.zip")
    with zipfile.ZipFile(path, "w") as z:
        for i, (lib, data) in enumerate(dexes.items()):
            z.writestr(f"classes{i + 1 if i else ''}.dex", data)
    return path, dexes


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--target", action="append", required=True,
                    metavar="NAME=APK")
    ap.add_argument("--cache", required=True,
                    help="directory with the Maven jars (downloaded there "
                         "if missing)")
    ap.add_argument("--ref-proguard",
                    default=os.path.join(OSS, "proguard-library.pro"))
    ap.add_argument("--redex-config",
                    default=os.path.join(ROOT, "config", "default.json"))
    ap.add_argument("--theta", type=float, default=0.6)
    ap.add_argument("--tau", type=float, default=0.8)
    ap.add_argument("--tie-tau", type=float, default=0.6,
                    help="minimum CFG similarity to break a descriptor tie")
    ap.add_argument("--min-class-vote", type=float, default=0.8,
                    help="minimum summed seed similarity to map a class")
    ap.add_argument("--time-limit", type=float, default=0.5)
    ap.add_argument("--seed-cache",
                    help="directory to keep the CFG seeds in (slow to "
                         "compute)")
    ap.add_argument("--android-jar", default=apkinfo.ANDROID_JAR)
    ap.add_argument("--out", required=True)
    ap.add_argument("--mapping-dir")
    args = ap.parse_args()

    platform = apkinfo.Platform(args.android_jar)
    work = tempfile.mkdtemp(prefix="libnames-")
    ref_zip, dexes = build_reference(work, args)
    libs = {lib: {c.get_name() for c in apkinfo.DEX(data).get_classes()}
            for lib, data in dexes.items()}
    ref_cfgs = [m for data in dexes.values()
                for m in cfgmatch.load_methods(data)]
    ref = Side(apkinfo.Program(ref_zip, platform), ref_cfgs)
    cfg = cfgmatch.Config(theta=args.theta, time_limit=args.time_limit,
                          one_sided_theta=True, mcs=True)

    result = {"theta": args.theta, "tau": args.tau, "tie_tau": args.tie_tau,
              "min_class_vote": args.min_class_vote, "targets": {}}
    for spec in args.target:
        name, path = spec.split("=", 1)
        start = time.time()
        tgt = Side(apkinfo.Program(path, platform),
                   cfgmatch.load_methods(run_uil.read_dex(path)))
        cache = args.seed_cache and os.path.join(
            args.seed_cache, f"seeds-{name}-{args.theta}-{args.tau}.json")
        cached = bool(cache and os.path.exists(cache))
        if cached:
            with open(cache) as f:
                seed = json.load(f)
        else:
            seed = seeds(ref, tgt, cfg, args.tau)
            if cache:
                os.makedirs(args.seed_cache, exist_ok=True)
                with open(cache, "w") as f:
                    json.dump(seed, f)
        mp = recover(ref, tgt, platform, seed, args)
        anchor_m, anchor_c = anchors(ref, tgt)
        r = {
            "app_classes": len(tgt.p.classes),
            "seeds": {lib: sum(lib_of(libs, k.split("->")[0]) == lib
                               for k in seed) for lib in libs},
            "seeds_usable": mp.seed_stats["usable"],
            "seeds_accepted": mp.seed_stats["accepted"],
            "rounds": mp.rounds,
            "libraries": evaluate(mp, libs, anchor_m, anchor_c),
            "seconds": round(time.time() - start, 1),
            "seeds_from_cache": cached,
        }
        result["targets"][name] = r
        print(name, json.dumps(r, indent=1), flush=True)
        if args.mapping_dir:
            write_mapping(mp, libs, os.path.join(
                args.mapping_dir, f"libnames_{name}.mapping.txt"))
            write_pairs(mp, libs, os.path.join(
                args.mapping_dir, f"libnames_{name}.pairs.json"))
    with open(args.out, "w") as f:
        json.dump(result, f, indent=2, ensure_ascii=False)


if __name__ == "__main__":
    main()
