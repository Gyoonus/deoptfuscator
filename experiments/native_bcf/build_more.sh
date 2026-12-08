#!/usr/bin/env bash
# Build the libraries of the generalization and harder-variant measurements
# (experiments/native_bcf/README.md) into build/native-more/:
#
#   lib{zlib,lz4,yaml}.plain.so   zlib, lz4 and libyaml at pinned tags,
#                                 ARM64, -O2, without obfuscation
#   lib{zlib,yaml}.ollvm.so       the same with O-LLVM's bogus control flow
#                                 on every block (bcf_prob 100, once)
#   lib{zlib,yaml}.pluto.so       the same with Pluto's
#   libcjson.VARIANT.so           cJSON as tests/fixtures/native/cjson/ with
#                                 bogus control flow combined with another
#                                 pass (see VARIANTS below)
#   libflat.O2.so                 tests/fixtures/native/cases/flat.c,
#                                 x86-64, flattened by O-LLVM at -O2
#
#   experiments/native_bcf/build_more.sh --fetch   # download sources (network)
#   experiments/native_bcf/build_more.sh           # build (offline)
#
# Run scripts/make_native_fixtures.sh first: it fetches cJSON and the
# ollvm-pass plugins and builds the O-LLVM plugin. Same tools as that script.
# lz4 with bogus control flow on every block gives a 7.5 MB object for
# lz4.c alone, so lz4 is measured without it only. Nothing is executed:
# the libraries are only compiled.
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/../.." && pwd)
SRC=${SRC:-$ROOT/build/native-src}
BUILD=${BUILD:-$ROOT/build/native-build}
OUT=${OUT:-$ROOT/build/native-more}

ZLIB_REPO=https://github.com/madler/zlib
ZLIB_COMMIT=51b7f2abdade71cd9bb0e7a373ef2610ec6f9daf      # v1.3.1
LZ4_REPO=https://github.com/lz4/lz4
LZ4_COMMIT=ebb370ca83af193212df4dcbadcc5d87bc0de2f0       # v1.10.0
YAML_REPO=https://github.com/yaml/libyaml
YAML_COMMIT=2c891fc7a770e8ba2fec34fc6b545c672beb37e6      # 0.2.5

fetch() {  # repo commit dir
    rm -rf "$3"
    git init -q "$3"
    git -C "$3" fetch -q --depth 1 "$1" "$2"
    git -C "$3" checkout -q FETCH_HEAD
}

if [ "${1:-}" = --fetch ]; then
    mkdir -p "$SRC"
    fetch "$ZLIB_REPO" "$ZLIB_COMMIT" "$SRC/zlib"
    fetch "$LZ4_REPO" "$LZ4_COMMIT" "$SRC/lz4"
    fetch "$YAML_REPO" "$YAML_COMMIT" "$SRC/libyaml"
    echo "fetched into $SRC; now run $0 without --fetch"
    exit 0
fi

for d in zlib lz4 libyaml cjson ollvm-pass; do
    [ -d "$SRC/$d" ] || { echo "missing $SRC/$d: run $0 --fetch (and"\
        "scripts/make_native_fixtures.sh --fetch)" >&2; exit 1; }
done
[ "$(git -C "$SRC/zlib" rev-parse HEAD)" = "$ZLIB_COMMIT" ]
[ "$(git -C "$SRC/lz4" rev-parse HEAD)" = "$LZ4_COMMIT" ]
[ "$(git -C "$SRC/libyaml" rev-parse HEAD)" = "$YAML_COMMIT" ]

OLLVM=$BUILD/plugin/Obfuscator.so
[ -f "$OLLVM" ] || { echo "missing $OLLVM: run"\
    "scripts/make_native_fixtures.sh" >&2; exit 1; }
# Pluto's plugin also uses std::queue without including it.
PLUTO=$BUILD/plugin-pluto/Pluto.so
if [ ! -f "$PLUTO" ]; then
    cmake -G Ninja -S "$SRC/ollvm-pass/pluto" -B "$BUILD/plugin-pluto" \
        -DLLVM_DIR="$(llvm-config-18 --cmakedir)" \
        -DCMAKE_C_COMPILER=clang-18 -DCMAKE_CXX_COMPILER=clang++-18 \
        "-DCMAKE_CXX_FLAGS=-include filesystem -include queue" \
        > "$BUILD/plugin-pluto.log" 2>&1
    ninja -C "$BUILD/plugin-pluto" >> "$BUILD/plugin-pluto.log" 2>&1
fi

policy() {  # dir options-json: the plugin reads policy.json from the cwd
    printf '{"policy_map": {"p": %s}, "policies": [{"module": "/.*", "func": ".*", "policy": "p"}]}\n' \
        "$2" > "$1/policy.json"
}

CC=(clang-18 --target=aarch64-linux-gnu -fPIC -O2 -g0)
mkdir -p "$OUT"

lib() {  # name variant
    local name=$1 variant=$2 dir files flags=() plug=()
    case $name in
    zlib) dir=$SRC/zlib
          files="adler32.c compress.c crc32.c deflate.c gzclose.c gzlib.c
                 gzread.c gzwrite.c infback.c inffast.c inflate.c
                 inftrees.c trees.c uncompr.c zutil.c"
          flags=(-DHAVE_UNISTD_H -DHAVE_STDARG_H) ;;
    lz4)  dir=$SRC/lz4/lib
          files="lz4.c lz4hc.c lz4frame.c xxhash.c" ;;
    yaml) dir=$SRC/libyaml/src
          files="api.c dumper.c emitter.c loader.c parser.c reader.c
                 scanner.c writer.c"
          flags=(-I"$SRC/libyaml/include" -DYAML_VERSION_MAJOR=0
                 -DYAML_VERSION_MINOR=2 -DYAML_VERSION_PATCH=5
                 '-DYAML_VERSION_STRING="0.2.5"') ;;
    esac
    local work=$BUILD/more-$name-$variant
    rm -rf "$work" && mkdir -p "$work"
    case $variant in
    ollvm) plug=(-fpass-plugin="$OLLVM")
           policy "$work" '{"enable_bcf": true, "bcf_prob": 100, "bcf_times": 1}' ;;
    pluto) plug=(-fpass-plugin="$PLUTO")
           policy "$work" '{"enable-bcf": true}' ;;
    esac
    for f in $files; do
        (cd "$work" && "${CC[@]}" "${flags[@]}" -I"$dir" "${plug[@]}" \
            -c "$dir/$f" -o "${f%.c}.o" 2>> build.log)
    done
    clang-18 --target=aarch64-linux-gnu -shared -fuse-ld=lld \
        "$work"/*.o -o "$OUT/lib$name.$variant.so"
}

for name in zlib lz4 yaml; do lib "$name" plain; done
for name in zlib yaml; do lib "$name" ollvm; lib "$name" pluto; done

# cJSON with bogus control flow and another pass: O-LLVM's instruction
# substitution, its flattening, bogus control flow applied twice, and
# Pluto's with mixed boolean-arithmetic (and substitution).
VARIANTS=(
    'bcf-sub ollvm {"enable_bcf": true, "bcf_prob": 100, "bcf_times": 1, "enable_sub": true, "sub_times": 1}'
    'bcf-x2 ollvm {"enable_bcf": true, "bcf_prob": 100, "bcf_times": 2}'
    'bcf-fla ollvm {"enable_bcf": true, "bcf_prob": 100, "bcf_times": 1, "enable_fla": true}'
    'pluto-bcf-mba pluto {"enable-bcf": true, "enable-mba": true}'
    'pluto-bcf-sub-mba pluto {"enable-bcf": true, "enable-sub": true, "enable-mba": true}'
)
for v in "${VARIANTS[@]}"; do
    read -r name plugin opts <<< "$v"
    work=$BUILD/more-cjson-$name
    rm -rf "$work" && mkdir -p "$work"
    cp "$SRC/cjson/cJSON.c" "$SRC/cjson/cJSON.h" "$work/"
    policy "$work" "$opts"
    [ "$plugin" = ollvm ] && p=$OLLVM || p=$PLUTO
    (cd "$work" && "${CC[@]}" -shared -fuse-ld=lld -fpass-plugin="$p" \
        cJSON.c -o "$OUT/libcjson.$name.so" 2> build.log)
done

# The flattened fixture's function at -O2 (README, "One small function").
work=$BUILD/more-flat
mkdir -p "$work"
policy "$work" '{"enable_fla": true}'
(cd "$work" && clang-18 --target=x86_64-linux-gnu -fPIC -O2 -g0 -shared \
    -fuse-ld=lld -fpass-plugin="$OLLVM" \
    "$ROOT/tests/fixtures/native/cases/flat.c" -o "$OUT/libflat.O2.so" \
    2> build.log)
ls -l "$OUT"/*.so
