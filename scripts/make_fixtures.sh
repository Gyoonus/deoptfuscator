#!/usr/bin/env bash
# Build Obfuscapk control-flow fixtures from open-source Android apps.
#
#   scripts/make_fixtures.sh [--src DIR] [--out DIR] [--only NAME] [--fetch]
#
# For every app in scripts/fixtures/apps.tsv:
#   1. (with --fetch) clone the repository at the pinned commit into SRC;
#   2. build original.apk ("manual": aapt + javac + dx; "gradle": ./gradlew);
#   3. obfuscate it with Obfuscapk's control-flow obfuscators
#      (ArithmeticBranch, Goto, Reorder; plus Rebuild, NewAlignment and
#      NewSignature to produce a valid APK);
#   4. run Deoptfuscator v2 (config/default.json) on both APKs;
#   5. measure all four with tests/dexmetrics.py and write
#      OUT/<name>/{original.apk,obfuscated.apk,expected.json,LICENSE}.
# Finally it prints the comparison table and writes it to OUT/RESULTS.md.
#
# Nothing is executed on a device: the APKs are only built, rewritten and
# disassembled. Fetching (--fetch) is the only step that needs the network;
# run it on its own before the rest.
#
# Requirements: git, apktool, aapt, javac, dalvik-exchange (dx), zipalign,
# apksigner, dexdump, python3, an Obfuscapk checkout with its Python
# dependencies (OBFUSCAPK_DIR, OBFUSCAPK_PYTHON) and redex-all ($REDEX).
# "manual" builds need the API 23 android.jar (Ubuntu: android-sdk-platform-23).
# "gradle" builds need ANDROID_HOME and network access to Google Maven.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
APPS="${ROOT}/scripts/fixtures/apps.tsv"
COMPAT="${ROOT}/scripts/fixtures/compat"
ANDROID_JAR="${ANDROID_JAR:-/usr/lib/android-sdk/platforms/android-23/android.jar}"
OBFUSCAPK_DIR="${OBFUSCAPK_DIR:-${ROOT}/build/fixtures/src/Obfuscapk}"
OBFUSCAPK_PYTHON="${OBFUSCAPK_PYTHON:-python3}"
KEYSTORE="${ROOT}/deoptfuscator.keystore"

SRC="${ROOT}/build/fixtures/src"
OUT="${ROOT}/tests/fixtures/obfuscapk"
ONLY=""
FETCH=0
while [ $# -gt 0 ]; do
	case "$1" in
	--src) SRC="$2"; shift 2 ;;
	--out) OUT="$2"; shift 2 ;;
	--only) ONLY="$2"; shift 2 ;;
	--fetch) FETCH=1; shift ;;
	-h | --help) sed -n '2,26p' "$0"; exit 0 ;;
	*) echo "unknown argument: $1" >&2; exit 2 ;;
	esac
done
WORK="${ROOT}/build/fixtures/work"
mkdir -p "${SRC}" "${OUT}" "${WORK}"

log() { echo "[fixtures] $*"; }

fetch() {
	local name="$1" repo="$2" commit="$3" dir="${SRC}/$1"
	if [ ! -d "${dir}/.git" ]; then
		git init -q "${dir}"
		git -C "${dir}" remote add origin "${repo}"
	fi
	git -C "${dir}" fetch -q --depth 1 origin "${commit}"
	git -C "${dir}" checkout -q --detach "${commit}"
}

# Constants that the API 23 android.jar lacks. javac inlines these
# compile-time constants anyway, so replacing them by their values in a copy
# of the sources yields the same bytecode as compiling against a newer SDK.
VERSION_CODES_SED=(
	-e 's/Build\.VERSION_CODES\.N_MR1\b/25/g'
	-e 's/Build\.VERSION_CODES\.N\b/24/g'
)

build_manual() {
	local name="$1" out="$2" main="${SRC}/$1/app/src/main" b="${WORK}/$1/build"
	[ -f "${ANDROID_JAR}" ] || { log "${name}: ${ANDROID_JAR} missing"; return 1; }
	rm -rf "${b}"
	mkdir -p "${b}/gen" "${b}/classes" "${b}/dex"
	cp -r "${main}/java" "${b}/java"
	grep -rlE 'VERSION_CODES\.N(_MR1)?\b' "${b}/java" |
		xargs -r sed -i "${VERSION_CODES_SED[@]}"
	aapt package -f -m -J "${b}/gen" -M "${main}/AndroidManifest.xml" \
		-S "${main}/res" -I "${ANDROID_JAR}" -F "${b}/res.apk"
	# shellcheck disable=SC2046  # file list
	javac -nowarn -source 8 -target 8 -bootclasspath "${ANDROID_JAR}" \
		-d "${b}/classes" $(find "${b}/java" "${b}/gen" -name '*.java')
	dalvik-exchange --dex --output="${b}/dex/classes.dex" "${b}/classes"
	cp "${b}/res.apk" "${b}/unsigned.apk"
	(cd "${b}/dex" && zip -q ../unsigned.apk classes.dex)
	zipalign -f -p 4 "${b}/unsigned.apk" "${b}/aligned.apk"
	apksigner sign --ks "${KEYSTORE}" --ks-pass pass:123456 \
		--v4-signing-enabled false --out "${out}" "${b}/aligned.apk"
}

build_gradle() {
	local name="$1" out="$2" dir="${SRC}/$1"
	if [ -z "${ANDROID_HOME:-}" ] || [ ! -x "${dir}/gradlew" ]; then
		log "${name}: skipped (gradle build needs ANDROID_HOME and Google Maven access)"
		return 1
	fi
	(cd "${dir}" && ./gradlew --no-daemon assembleDebug)
	# TODO: apps with several flavors produce several debug APKs; pick the
	#       intended variant per app instead of the first one found.
	local apk
	apk="$(find "${dir}" -path '*/build/outputs/apk/*' -name '*debug*.apk' | sort | head -n1)"
	[ -n "${apk}" ] || { log "${name}: no debug APK found"; return 1; }
	cp "${apk}" "${out}"
}

obfuscate() {
	local in="$1" out="$2" work="$3"
	local env=(PATH="${COMPAT}/bin:${PATH}")
	# Obfuscapk pins Yapsy 1.12.2, which needs `imp` and `distutils`
	# (removed in Python 3.12); shims for exactly what it uses live in COMPAT.
	if "${OBFUSCAPK_PYTHON}" -c 'import sys; sys.exit(sys.version_info < (3, 12))'; then
		env+=(PYTHONPATH="${COMPAT}")
	fi
	rm -rf "${work}"
	(cd "${OBFUSCAPK_DIR}/src" && env "${env[@]}" "${OBFUSCAPK_PYTHON}" -m obfuscapk.cli \
		-o ArithmeticBranch -o Goto -o Reorder \
		-o Rebuild -o NewAlignment -o NewSignature \
		-w "${work}" -d "${out}" "${in}")
}

deobfuscate() {
	local in="$1" out="$2"
	python3 "${ROOT}/deoptfuscator.py" "${in}" -o "${out}" --keep-workdir |
		sed -n 's/^workdir kept: //p'
}

rows=()
while IFS=$'\t' read -r name repo commit license build; do
	case "${name}" in '' | '#'*) continue ;; esac
	[ -z "${ONLY}" ] || [ "${ONLY}" = "${name}" ] || continue
	log "== ${name} (${license}, ${build})"
	if [ "${FETCH}" = 1 ]; then
		fetch "${name}" "${repo}" "${commit}"
		continue
	fi
	[ -d "${SRC}/${name}" ] || { log "${name}: no sources in ${SRC} (run with --fetch first)"; continue; }
	head="$(git -C "${SRC}/${name}" rev-parse HEAD)"
	[ "${head}" = "${commit}" ] || { log "${name}: checkout is ${head}, expected ${commit}"; continue; }

	w="${WORK}/${name}"
	mkdir -p "${w}"
	if ! "build_${build}" "${name}" "${w}/original.apk"; then
		rows+=("| ${name} | ${license} | not built | | | | | |")
		continue
	fi
	obfuscate "${w}/original.apk" "${w}/obfuscated.apk" "${w}/obfuscapk-work"
	orig_dir="$(deobfuscate "${w}/original.apk" "${w}/v2-original.apk")"
	obf_dir="$(deobfuscate "${w}/obfuscated.apk" "${w}/v2-obfuscated.apk")"

	d="${OUT}/${name}"
	mkdir -p "${d}"
	cp "${w}/original.apk" "${w}/obfuscated.apk" "${d}/"
	# Redistribution terms: the license text, plus where the APKs come from
	# and how they were changed.
	if [ -f "${ROOT}/scripts/fixtures/licenses/${license}.txt" ]; then
		cp "${ROOT}/scripts/fixtures/licenses/${license}.txt" "${d}/LICENSE"
	else
		log "${name}: TODO no license text for ${license} in scripts/fixtures/licenses"
	fi
	cat >"${d}/NOTICE.txt" <<NOTICE
original.apk was built from ${repo} at commit ${commit}
(${license}) by scripts/make_fixtures.sh (build: ${build}). For "manual"
builds, references to Build.VERSION_CODES.N/N_MR1 were replaced by their
constant values 24/25 so the sources compile against the API 23 SDK.
obfuscated.apk is original.apk modified with Obfuscapk (ArithmeticBranch,
Goto, Reorder, Rebuild, NewAlignment, NewSignature) and re-signed.
Both APKs are test fixtures for static analysis only.
NOTICE
	python3 - "${w}" "${d}/expected.json" "${obf_dir}" "${name}" "${repo}" \
		"${commit}" "${license}" "${ROOT}/tests" <<'PY'
import json, os, sys
w, out, obf_dir, name, repo, commit, license, tests = sys.argv[1:9]
sys.path.insert(0, tests)
import dexmetrics
metrics = {k: dexmetrics.measure(os.path.join(w, k + ".apk"))
           for k in ("original", "obfuscated", "v2-original", "v2-obfuscated")}
report = json.load(open(os.path.join(obf_dir, "out", "meta",
                                     "deoptfuscator-report.json")))
json.dump({"app": name, "repository": repo, "commit": commit,
           "license": license,
           "obfuscators": ["ArithmeticBranch", "Goto", "Reorder"],
           "metrics": metrics,
           "counter_predicates_resolved": report.get("parity_tests_resolved", 0)},
          open(out, "w"), indent=2)
PY
	rm -rf "${orig_dir}" "${obf_dir}"
	rows+=("$(python3 - "${d}/expected.json" <<'PY'
import json, sys
e = json.load(open(sys.argv[1]))
m = e["metrics"]
b = {k: m[k]["branches"] for k in m}
s = {k: m[k]["method_size_mean"] for k in m}
inserted = b["obfuscated"] - b["original"]
removed = b["obfuscated"] - b["v2-obfuscated"]
residual = b["v2-obfuscated"] - b["v2-original"]
print(f"| {e['app']} | {e['license']} | {b['original']} / {b['obfuscated']} / "
      f"{b['v2-original']} / {b['v2-obfuscated']} | {s['original']} / "
      f"{s['obfuscated']} / {s['v2-obfuscated']} | {inserted} | {removed} | "
      f"{residual} | {e['counter_predicates_resolved']} |")
PY
)")
done <"${APPS}"

[ "${FETCH}" = 1 ] && exit 0

{
	echo "# Obfuscapk control-flow fixtures: results"
	echo
	echo "Generated by scripts/make_fixtures.sh. Branches are conditional"
	echo "branches (if-*); method size is the mean number of instructions per"
	echo "method. v2(original) is Deoptfuscator v2 run on the unobfuscated APK,"
	echo "the baseline for what Redex's own cleanup does."
	echo
	echo "| app | license | branches: original / obfuscated / v2(original) / v2(obfuscated) | method size: original / obfuscated / v2(obfuscated) | inserted branches | removed by v2 | residual vs v2(original) | counter predicates (DeoptfuscatorPass) |"
	echo "|---|---|---|---|---|---|---|---|"
	printf '%s\n' "${rows[@]}"
} | tee "${OUT}/RESULTS.md"
