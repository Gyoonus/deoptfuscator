#!/usr/bin/env bash
# Build one small function under many obfuscations: tests/fixtures/native/
# cases/flat.c (the steps of the Collatz sequence: a loop and an `if`),
# with each variant below, at -O0 and -O2, for ARM64 and x86-64, into
# build/native-variants/NAME.O0.aarch64.so and the like (88 files).
# variants.py runs deobfuscate-so on them and tables the result
# (experiments/native_bcf/README.md, "One function, many obfuscations").
#
#   experiments/native_bcf/build_variants.sh
#
# Run scripts/make_native_fixtures.sh --fetch first: it fetches the
# ollvm-pass plugins (O-LLVM, Pluto, Hikari and Arkari, ported to LLVM's
# new pass manager), and the script builds the O-LLVM plugin; this one
# builds the other three if they are missing. Offline. Same tools as that
# script (clang-18, lld, llvm-18's cmake files, ninja). Nothing is
# executed: the libraries are only compiled. The plugins draw their
# constants at each build, so the files differ from one build to the next
# (the results should not).
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
SRC=${SRC:-$ROOT/build/native-src}
BUILD=${BUILD:-$ROOT/build/native-build}
OUT=${OUT:-$ROOT/build/native-variants}
[ -d "$SRC/ollvm-pass" ] || { echo "missing $SRC/ollvm-pass: run"\
    "scripts/make_native_fixtures.sh --fetch" >&2; exit 1; }
[ -f "$BUILD/plugin/Obfuscator.so" ] || { echo "missing"\
    "$BUILD/plugin/Obfuscator.so: run scripts/make_native_fixtures.sh" >&2
    exit 1; }
# Pluto's, Hikari's and Arkari's sources use std::queue and
# std::filesystem without including them.
for p in pluto:Pluto hikari:Hikari arkari:Arkari; do
    dir=${p%%:*} so=${p##*:}
    if [ ! -f "$BUILD/plugin-$dir/$so.so" ]; then
        cmake -G Ninja -S "$SRC/ollvm-pass/$dir" -B "$BUILD/plugin-$dir" \
            -DLLVM_DIR="$(llvm-config-18 --cmakedir)" \
            -DCMAKE_C_COMPILER=clang-18 -DCMAKE_CXX_COMPILER=clang++-18 \
            "-DCMAKE_CXX_FLAGS=-include filesystem -include queue" \
            > "$BUILD/plugin-$dir.log" 2>&1
        ninja -C "$BUILD/plugin-$dir" >> "$BUILD/plugin-$dir.log" 2>&1
    fi
done

# NAME PLUGIN OPTIONS: the plugin (in $BUILD, - for none) reads the
# options of every function from policy.json in the working directory.
# Arkari's flattening checks a module option named after O-LLVM's
# (has_fla) instead of its own (has_cff), so its policies set that one on
# the module too (MODULE OPTIONS after a second |).
VARIANTS=$(cat <<'EOF'
plain|-|{}
ollvm-bcf|plugin/Obfuscator.so|{"enable_bcf": true, "bcf_prob": 100, "bcf_times": 1}
ollvm-fla|plugin/Obfuscator.so|{"enable_fla": true}
ollvm-sub|plugin/Obfuscator.so|{"enable_sub": true, "sub_times": 1}
ollvm-split|plugin/Obfuscator.so|{"enable_split": true}
ollvm-all|plugin/Obfuscator.so|{"enable_bcf": true, "bcf_prob": 100, "bcf_times": 1, "enable_fla": true, "enable_sub": true, "sub_times": 1, "enable_split": true}
pluto-bcf|plugin-pluto/Pluto.so|{"enable-bcf": true}
pluto-fla|plugin-pluto/Pluto.so|{"enable-fla": true}
pluto-mba|plugin-pluto/Pluto.so|{"enable-mba": true}
pluto-sub|plugin-pluto/Pluto.so|{"enable-sub": true}
pluto-all|plugin-pluto/Pluto.so|{"enable-bcf": true, "enable-fla": true, "enable-mba": true, "enable-sub": true}
hikari-bcf|plugin-hikari/Hikari.so|{"enable-bcfobf": true, "bcf_prob": 100}
hikari-cff|plugin-hikari/Hikari.so|{"enable-cffobf": true}
hikari-indibran|plugin-hikari/Hikari.so|{"enable-indibran": true}
hikari-indibran-enc|plugin-hikari/Hikari.so|{"enable-indibran": true, "indibran-enc-jump-target": true}
hikari-sub|plugin-hikari/Hikari.so|{"enable-subobf": true}
hikari-split|plugin-hikari/Hikari.so|{"enable-splitobf": true}
hikari-constenc|plugin-hikari/Hikari.so|{"enable-constenc": true}
hikari-all|plugin-hikari/Hikari.so|{"enable-bcfobf": true, "bcf_prob": 100, "enable-cffobf": true, "enable-indibran": true, "enable-subobf": true, "enable-splitobf": true, "enable-constenc": true}
arkari-cff|plugin-arkari/Arkari.so|{"enable-cff": true}|{"has_fla": true}
arkari-indbr|plugin-arkari/Arkari.so|{"enable-indbr": true}
arkari-all|plugin-arkari/Arkari.so|{"enable-cff": true, "enable-indbr": true}|{"has_fla": true}
EOF
)
FLAT=$ROOT/tests/fixtures/native/cases/flat.c
mkdir -p "$OUT"
while IFS='|' read -r name plugin opts module; do
    work=$BUILD/variants/$name
    mkdir -p "$work"
    if [ -n "$module" ]; then
        printf '{"policy_map": {"m": %s, "p": %s}, "policies": [{"module": "/.*", "policy": "m"}, {"module": "/.*", "func": ".*", "policy": "p"}]}\n' \
            "$module" "$opts" > "$work/policy.json"
    else
        printf '{"policy_map": {"p": %s}, "policies": [{"module": "/.*", "func": ".*", "policy": "p"}]}\n' \
            "$opts" > "$work/policy.json"
    fi
    flags=()
    [ "$plugin" != - ] && flags=(-fpass-plugin="$BUILD/$plugin")
    for opt in O0 O2; do
        for target in aarch64 x86_64; do
            (cd "$work" && clang-18 --target=$target-linux-gnu -fPIC -shared \
                -fuse-ld=lld -g0 "-$opt" "${flags[@]}" "$FLAT" \
                -o "$OUT/$name.$opt.$target.so" \
                > "$work/build.$opt.$target.log" 2>&1)
        done
    done
done <<< "$VARIANTS"
ls "$OUT" | wc -l | sed 's/$/ files in build\/native-variants/'
