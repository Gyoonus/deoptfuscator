#!/usr/bin/env python3
"""Can the 2017 CFG-matching method find an open-source library inside an
obfuscated app, before and after deobfuscation?

The obfuscated 2buntu test app (tests/fixtures/2buntu) embeds Universal Image
Loader (UIL), renamed and protected with counter-based control-flow
obfuscation. This script

1. downloads UIL jars (and an unrelated control library, gson) from Maven
   Central and converts them to dex with dx (dalvik-exchange);
2. builds three targets: the obfuscated app, the 2020 v1 output and the v2
   output (deoptfuscator.py with config/default.json);
3. optionally normalizes the reference library with the same Redex pipeline
   ("symmetric" mode), since the app and the library were compiled by
   different toolchains;
4. for every reference method with 5..200 basic blocks, finds the most similar
   target method with cfgmatch (thesis method) and reports, per target and
   theta:
   - theta_pass: anchored pairs that survive the node-count ratio filter,
   - pair_sim: mean similarity of anchored pairs,
   - top1: anchored reference methods whose best match is the anchor
     (similarity >= tau),
   - detected: reference methods with a match >= tau (any target method),
   - control_fp: gson methods with a match >= tau (false positives).

Anchors: names are obfuscated, so ground truth comes from string constants. A
reference method and a target method are anchored when they share a string
literal that occurs in exactly one method on each side.

Needs: dalvik-exchange, redex-all ($REDEX), python packages networkx and
androguard. Run from the repository root:
    REDEX=... python3 experiments/oss_matching/run_uil.py --out results.json
"""

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, HERE)

import cfgmatch  # noqa: E402

MAVEN = "https://repo1.maven.org/maven2"
UIL = ("com/nostra13/universalimageloader", "universal-image-loader")
GSON = ("com/google/code/gson", "gson", "2.8.9")
FIXTURES = os.path.join(ROOT, "tests", "fixtures", "2buntu")


def download(url, attempts=5):
    for i in range(attempts):
        try:
            return urllib.request.urlopen(url, timeout=60).read()
        except urllib.error.HTTPError as e:
            if e.code != 429 or i == attempts - 1:
                raise
            time.sleep(10 * (i + 1))  # rate limited: back off


def fetch_jar(cache, group, artifact, version):
    path = os.path.join(cache, f"{artifact}-{version}.jar")
    if not os.path.exists(path):
        base = f"{MAVEN}/{group}/{artifact}/{version}/{artifact}-{version}.jar"
        data = download(base)
        sha1 = download(base + ".sha1")
        expected = sha1.decode().split()[0].strip()
        if hashlib.sha1(data).hexdigest() != expected:
            raise SystemExit(f"checksum mismatch for {base}")
        with open(path, "wb") as f:
            f.write(data)
    return path


ANDROID_JAR = "/usr/lib/android-sdk/platforms/android-23/android.jar"


def proguard(jar, workdir, rules):
    """Optimize a library jar with ProGuard (as an app's optimizer would)."""
    out = os.path.join(workdir, os.path.basename(jar)[:-4] + "-pg.jar")
    subprocess.run(["proguard", "@" + rules, "-injars", jar, "-outjars", out,
                    "-libraryjars", ANDROID_JAR], check=True,
                   capture_output=True)
    return out


def jar_to_dex(jar, workdir):
    out = os.path.join(workdir, os.path.basename(jar)[:-4] + ".dex")
    if not os.path.exists(out):
        # ProGuard output can carry stale local-variable tables, which dx
        # rejects; locals are debug info only and do not affect the CFG.
        flags = ["--no-locals"] if jar.endswith("-pg.jar") else []
        subprocess.run(["dalvik-exchange", "--dex", *flags, "--output=" + out,
                        jar], check=True, capture_output=True)
    return out


def normalize(dex, workdir, tag, config):
    """Run a dex through the v2 Redex pipeline (no signing)."""
    apk = os.path.join(workdir, f"{tag}-in.zip")
    out = os.path.join(workdir, f"{tag}-norm.zip")
    with zipfile.ZipFile(apk, "w") as z:
        z.write(dex, "classes.dex")
    subprocess.run([sys.executable, os.path.join(ROOT, "deoptfuscator.py"),
                    apk, "-o", out, "--no-sign", "--config", config],
                   check=True,
                   capture_output=True)
    return read_dex(out)


def read_dex(path):
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as z:
            return z.read("classes.dex")
    with open(path, "rb") as f:
        return f.read()


def unique_strings(methods):
    owners = defaultdict(set)
    for i, m in enumerate(methods):
        for s in m.strings:
            if len(s) >= 6:  # skip short, generic literals
                owners[s].add(i)
    return {s: next(iter(o)) for s, o in owners.items() if len(o) == 1}


def anchors(refs, targets):
    """ref index -> target index, from shared unique string literals."""
    ru, tu = unique_strings(refs), unique_strings(targets)
    pairs = defaultdict(set)
    for s, ri in ru.items():
        if s in tu:
            pairs[ri].add(tu[s])
    return {ri: next(iter(ts)) for ri, ts in pairs.items() if len(ts) == 1}


def evaluate(refs, control, targets, theta, tau, time_limit, induced=True,
             one_sided_theta=False, mcs=False, mcs_connected=False,
             taus=()):
    cfg = cfgmatch.Config(theta=theta, time_limit=time_limit, induced=induced,
                          one_sided_theta=one_sided_theta, mcs=mcs,
                          mcs_connected=mcs_connected)
    stats = cfgmatch.Stats()
    anchor = anchors(refs, targets)
    taus = sorted(set(taus) | {tau})
    floor = taus[0]  # best matches below every threshold are not needed
    by_tau = {t: {"top1": 0, "detected": 0, "control_fp": 0} for t in taus}
    eligible = [i for i, m in enumerate(refs) if cfgmatch.eligible(m, cfg)]
    anchored = [i for i in eligible if i in anchor]
    pair_sims, theta_pass = [], 0
    for i in eligible:
        sim, best = cfgmatch.best_match(refs[i], targets, cfg, stats, floor)
        is_anchor = i in anchor and best is targets[anchor[i]]
        for t in taus:
            if sim >= t:
                by_tau[t]["detected"] += 1
                by_tau[t]["top1"] += is_anchor
        if i in anchor:
            target = targets[anchor[i]]
            if cfgmatch.size_ok(refs[i], target, cfg):
                theta_pass += 1
            pair_sims.append(cfgmatch.method_similarity(refs[i], target, cfg))
    control_eligible = [m for m in control if cfgmatch.eligible(m, cfg)]
    for m in control_eligible:
        sim = cfgmatch.best_match(m, targets, cfg, stats, floor)[0]
        for t in taus:
            by_tau[t]["control_fp"] += sim >= t
    result = {
        "theta": theta,
        "eligible_refs": len(eligible),
        "anchored": len(anchored),
        "theta_pass": theta_pass,
        "pair_sim": round(sum(pair_sims) / len(pair_sims), 3) if pair_sims else None,
        **by_tau[tau],
        "control_eligible": len(control_eligible),
        "pairs": stats.pairs,
        "filtered": stats.filtered,
        "timeouts": stats.timeouts,
    }
    if len(taus) > 1:
        result["by_tau"] = {str(t): v for t, v in by_tau.items()}
    return result


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--uil-version", default="1.9.3")
    ap.add_argument("--thetas", default="0.6,0.8,1.0")
    ap.add_argument("--tau", type=float, default=0.8)
    ap.add_argument("--taus", default="",
                    help="also report top1/detected/control_fp at these "
                         "comma-separated thresholds")
    ap.add_argument("--time-limit", type=float, default=0.5)
    ap.add_argument("--redex-config",
                    default=os.path.join(ROOT, "config", "default.json"),
                    help="Redex config for v2 and for --symmetric "
                         "normalization (e.g. config/aggressive.json, which "
                         "also inlines)")
    ap.add_argument("--ref-proguard",
                    help="optimize the reference jars with ProGuard first, "
                         "e.g. experiments/oss_matching/proguard-library.pro "
                         "(needs proguard and android-sdk-platform-23)")
    ap.add_argument("--symmetric", action="store_true",
                    help="also normalize the reference libraries with Redex")
    ap.add_argument("--non-induced", action="store_true",
                    help="extension: subgraph monomorphism instead of the "
                         "thesis' induced subgraph isomorphism")
    ap.add_argument("--one-sided-theta", action="store_true",
                    help="extension: allow targets larger than the reference "
                         "(inlining)")
    ap.add_argument("--mcs", action="store_true",
                    help="extension: maximum-weight common subgraph instead "
                         "of subgraph isomorphism")
    ap.add_argument("--mcs-connected", action="store_true",
                    help="with --mcs: require the common subgraph to be "
                         "connected")
    ap.add_argument("--targets", default="obfuscated,v1,v2",
                    help="comma-separated subset of obfuscated,v1,v2")
    ap.add_argument("--cache", default=os.path.join(tempfile.gettempdir(),
                                                    "oss-matching-cache"))
    ap.add_argument("--out")
    args = ap.parse_args()

    os.makedirs(args.cache, exist_ok=True)
    work = tempfile.mkdtemp(prefix="oss-matching-")

    uil_jar = fetch_jar(args.cache, *UIL, args.uil_version)
    gson_jar = fetch_jar(args.cache, *GSON)
    if args.ref_proguard:
        uil_jar = proguard(uil_jar, work, args.ref_proguard)
        gson_jar = proguard(gson_jar, work, args.ref_proguard)
    uil_dex = jar_to_dex(uil_jar, work)
    gson_dex = jar_to_dex(gson_jar, work)
    if args.symmetric:
        refs = cfgmatch.load_methods(
            normalize(uil_dex, work, "uil", args.redex_config))
        control = cfgmatch.load_methods(
            normalize(gson_dex, work, "gson", args.redex_config))
    else:
        refs = cfgmatch.load_methods(read_dex(uil_dex))
        control = cfgmatch.load_methods(read_dex(gson_dex))

    v2_apk = os.path.join(work, "v2.apk")
    subprocess.run([sys.executable, os.path.join(ROOT, "deoptfuscator.py"),
                    os.path.join(FIXTURES, "obfuscated.apk"), "-o", v2_apk,
                    "--no-sign", "--config", args.redex_config], check=True,
                   capture_output=True)
    targets = {
        "obfuscated": os.path.join(FIXTURES, "obfuscated.apk"),
        "v1": os.path.join(FIXTURES, "v1-deobfuscated.apk"),
        "v2": v2_apk,
    }

    results = {"uil_version": args.uil_version, "tau": args.tau,
               "symmetric": args.symmetric,
               "redex_config": os.path.basename(args.redex_config),
               "ref_proguard": args.ref_proguard and
               os.path.basename(args.ref_proguard),
               "induced": not args.non_induced,
               "one_sided_theta": args.one_sided_theta, "mcs": args.mcs,
               "mcs_connected": args.mcs_connected,
               "time_limit": args.time_limit, "runs": []}
    for name in args.targets.split(","):
        path = targets[name]
        methods = cfgmatch.load_methods(read_dex(path))
        for theta in (float(t) for t in args.thetas.split(",")):
            start = time.time()
            r = evaluate(refs, control, methods, theta, args.tau,
                         args.time_limit, induced=not args.non_induced,
                         one_sided_theta=args.one_sided_theta, mcs=args.mcs,
                         mcs_connected=args.mcs_connected,
                         taus=[float(t) for t in args.taus.split(",") if t])
            r.update(target=name, seconds=round(time.time() - start, 1))
            results["runs"].append(r)
            print(json.dumps(r), flush=True)
    if args.out:
        with open(args.out, "w") as f:
            json.dump(results, f, indent=2)


if __name__ == "__main__":
    main()
