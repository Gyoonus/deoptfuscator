#!/usr/bin/env bash
# Build the native fixtures in tests/fixtures/native/:
#
#   cjson/libcjson.plain.so  cJSON at a pinned tag, ARM64, -O2
#   cjson/libcjson.bcf.so    the same with bogus control flow on every block
#                            (the original O-LLVM pass, run by the ollvm-pass
#                            plugin for LLVM 18)
#   cases/libcases.O{0,2}.so the soundness cases in cases/cases.c
#   cases/libfold.so          the folding cases in cases/fold.S
#   cases/libstack.so         the stack slot cases in cases/stack.S
#   cases/libpaths.so         the path cases in cases/paths.S
#   cases/libjumps.so         the indirect jump cases in cases/jumps.S
#   cases/libselect.so        the conditional select cases in cases/select.S
#   cases/libdeflat.so        the cases of jumps into a dispatcher in
#                            cases/deflat.S
#   cases/libedges.so         the cases of exits no execution takes in
#                            cases/edges.S
#   cases/libindirect.so      the cases of indirect jumps rewritten into
#                            branches in cases/indirect.S
#   cases/libbase.so          the cases of where a file loaded anywhere
#                            runs in cases/base.S (its section abs_code
#                            at 0x20000)
#   cases/libtimeout.so       the cases of solver queries out of time in
#                            cases/timeout.S
#   cases/libassume.so        the cases of the assumption on standard C
#                            functions (libc_pointers) in cases/assume.S
#   cases/libtables.so        the cases of the assumption on tables of
#                            addresses (private_tables) in cases/tables.S
#   cases/libtables_NAME.so   those that need a file of their own, one
#                            for each CASE_NAME of cases/tables_apart.S
#   cases/libdata.so          the cases of the assumption on private data
#                            (private_data) in cases/data.S
#   cases/data_exec           the same built as an executable linked where
#                            it runs (-DEXEC), with cases/libdata_lib.so
#                            (cases/data_lib.S), whose object it copies
#   cases/libcounters.so      the counters of the same assumption (objects
#                            the code stores into) in cases/counters.S
#   cases/libflat.O0.so       cases/flat.c, flattened at -O0
#   cjson/x86_64/, cases/x86_64/  the same for x86-64 (the assembly cases
#                            in cases/fold_x86_64.S, stack_x86_64.S,
#                            paths_x86_64.S, jumps_x86_64.S,
#                            select_x86_64.S, deflat_x86_64.S,
#                            edges_x86_64.S, indirect_x86_64.S,
#                            base_x86_64.S, timeout_x86_64.S,
#                            assume_x86_64.S, tables_x86_64.S,
#                            tables_apart_x86_64.S, data_x86_64.S,
#                            data_lib_x86_64.S and counters_x86_64.S)
#
#   scripts/make_native_fixtures.sh --fetch   # download sources (network)
#   scripts/make_native_fixtures.sh           # build (offline)
#
# Needs clang-18, lld-18, llvm-18-dev (for the plugin), cmake, ninja, an
# AArch64 glibc sysroot (Ubuntu: libc6-dev-arm64-cross
# libgcc-13-dev-arm64-cross) and x86-64 glibc headers (libc6-dev on an
# x86-64 host, else libc6-dev-amd64-cross). The plugin seeds its random numbers from
# /dev/urandom; two builds on Ubuntu 24.04 with clang 18.1.3 still gave
# byte-identical libraries (with bcf_prob 100 every block is chosen). The
# flattening draws its states from them, so libflat.O0.so differs at each
# build.
# Nothing is executed: the libraries are only compiled.
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/.." && pwd)
SRC=${SRC:-$ROOT/build/native-src}
BUILD=${BUILD:-$ROOT/build/native-build}
OUT=$ROOT/tests/fixtures/native

CJSON_REPO=https://github.com/DaveGamble/cJSON
CJSON_TAG=v1.7.18
CJSON_COMMIT=acc76239bee01d8e9c858ae2cab296704e52d916
OLLVM_REPO=https://github.com/lich4/ollvm-pass
OLLVM_COMMIT=592f215f852e3957da01b2b15024dc63713a462e

fetch() {  # repo commit dir
    rm -rf "$3"
    git init -q "$3"
    git -C "$3" fetch -q --depth 1 "$1" "$2"
    git -C "$3" checkout -q FETCH_HEAD
}

if [ "${1:-}" = --fetch ]; then
    mkdir -p "$SRC"
    fetch "$CJSON_REPO" "$CJSON_COMMIT" "$SRC/cjson"
    fetch "$OLLVM_REPO" "$OLLVM_COMMIT" "$SRC/ollvm-pass"
    echo "fetched into $SRC; now run $0 without --fetch"
    exit 0
fi

for d in cjson ollvm-pass; do
    [ -d "$SRC/$d" ] || { echo "missing $SRC/$d: run $0 --fetch" >&2; exit 1; }
done
[ "$(git -C "$SRC/cjson" rev-parse HEAD)" = "$CJSON_COMMIT" ]
[ "$(git -C "$SRC/ollvm-pass" rev-parse HEAD)" = "$OLLVM_COMMIT" ]

# The plugin. Its headers use std::filesystem without including it (they
# build on macOS's libc++), hence -include.
mkdir -p "$BUILD"
LLVM_DIR=$(llvm-config-18 --cmakedir)
cmake -G Ninja -S "$SRC/ollvm-pass/obfuscator" -B "$BUILD/plugin" \
    -DLLVM_DIR="$LLVM_DIR" -DCMAKE_C_COMPILER=clang-18 \
    -DCMAKE_CXX_COMPILER=clang++-18 "-DCMAKE_CXX_FLAGS=-include filesystem" \
    > "$BUILD/plugin.log" 2>&1
ninja -C "$BUILD/plugin" >> "$BUILD/plugin.log" 2>&1
PLUGIN=$BUILD/plugin/Obfuscator.so

CC=(clang-18 --target=aarch64-linux-gnu -fPIC -shared -fuse-ld=lld -g0)
CC64=(clang-18 --target=x86_64-linux-gnu -fPIC -shared -fuse-ld=lld -g0)

# The plugin reads policy.json from the working directory: bogus control
# flow on every basic block of every function, once.
WORK=$BUILD/work
rm -rf "$WORK" && mkdir -p "$WORK"
cp "$SRC/cjson/cJSON.c" "$SRC/cjson/cJSON.h" "$WORK/"
cat > "$WORK/policy.json" <<'EOF'
{
  "policy_map": {
    "bcf": {"enable_bcf": true, "bcf_prob": 100, "bcf_times": 1}
  },
  "policies": [{"module": "/.*", "func": ".*", "policy": "bcf"}]
}
EOF

mkdir -p "$OUT/cjson/x86_64" "$OUT/cases/x86_64"
(cd "$WORK" && "${CC[@]}" -O2 cJSON.c -o "$OUT/cjson/libcjson.plain.so")
(cd "$WORK" && "${CC[@]}" -O2 -fpass-plugin="$PLUGIN" cJSON.c \
    -o "$OUT/cjson/libcjson.bcf.so" 2> "$BUILD/bcf.log")
grep -c "run bcf" "$BUILD/bcf.log" | sed 's/^/functions obfuscated: /'
(cd "$WORK" && "${CC64[@]}" -O2 cJSON.c -o "$OUT/cjson/x86_64/libcjson.plain.so")
(cd "$WORK" && "${CC64[@]}" -O2 -fpass-plugin="$PLUGIN" cJSON.c \
    -o "$OUT/cjson/x86_64/libcjson.bcf.so" 2> "$BUILD/bcf_x86_64.log")
grep -c "run bcf" "$BUILD/bcf_x86_64.log" | sed 's/^/x86-64 functions obfuscated: /'
cp "$SRC/cjson/LICENSE" "$OUT/cjson/LICENSE"

for opt in O0 O2; do
    "${CC[@]}" "-$opt" "$OUT/cases/cases.c" -o "$OUT/cases/libcases.$opt.so"
    "${CC64[@]}" "-$opt" "$OUT/cases/cases.c" \
        -o "$OUT/cases/x86_64/libcases.$opt.so"
done
# One function, flattened (the plugin reads its own policy.json).
FLAT=$BUILD/work-flat
mkdir -p "$FLAT"
cat > "$FLAT/policy.json" <<'EOF'
{
  "policy_map": {"fla": {"enable_fla": true}},
  "policies": [{"module": "/.*", "func": ".*", "policy": "fla"}]
}
EOF
(cd "$FLAT" && "${CC[@]}" -O0 -fpass-plugin="$PLUGIN" "$OUT/cases/flat.c" \
    -o "$OUT/cases/libflat.O0.so")
(cd "$FLAT" && "${CC64[@]}" -O0 -fpass-plugin="$PLUGIN" "$OUT/cases/flat.c" \
    -o "$OUT/cases/x86_64/libflat.O0.so")
# Assembly: the instructions the cases are about stay where they are.
"${CC[@]}" -nostdlib "$OUT/cases/fold.S" -o "$OUT/cases/libfold.so"
"${CC64[@]}" -nostdlib "$OUT/cases/fold_x86_64.S" \
    -o "$OUT/cases/x86_64/libfold.so"
"${CC[@]}" -nostdlib "$OUT/cases/stack.S" -o "$OUT/cases/libstack.so"
"${CC64[@]}" -nostdlib "$OUT/cases/stack_x86_64.S" \
    -o "$OUT/cases/x86_64/libstack.so"
"${CC[@]}" -nostdlib "$OUT/cases/paths.S" -o "$OUT/cases/libpaths.so"
"${CC64[@]}" -nostdlib "$OUT/cases/paths_x86_64.S" \
    -o "$OUT/cases/x86_64/libpaths.so"
"${CC[@]}" -nostdlib "$OUT/cases/jumps.S" -o "$OUT/cases/libjumps.so"
"${CC64[@]}" -nostdlib "$OUT/cases/jumps_x86_64.S" \
    -o "$OUT/cases/x86_64/libjumps.so"
"${CC[@]}" -nostdlib "$OUT/cases/select.S" -o "$OUT/cases/libselect.so"
"${CC64[@]}" -nostdlib "$OUT/cases/select_x86_64.S" \
    -o "$OUT/cases/x86_64/libselect.so"
"${CC[@]}" -nostdlib "$OUT/cases/deflat.S" -o "$OUT/cases/libdeflat.so"
"${CC64[@]}" -nostdlib "$OUT/cases/deflat_x86_64.S" \
    -o "$OUT/cases/x86_64/libdeflat.so"
"${CC[@]}" -nostdlib "$OUT/cases/edges.S" -o "$OUT/cases/libedges.so"
"${CC64[@]}" -nostdlib "$OUT/cases/edges_x86_64.S" \
    -o "$OUT/cases/x86_64/libedges.so"
"${CC[@]}" -nostdlib "$OUT/cases/indirect.S" -o "$OUT/cases/libindirect.so"
"${CC64[@]}" -nostdlib "$OUT/cases/indirect_x86_64.S" \
    -o "$OUT/cases/x86_64/libindirect.so"
# The constants of the cases are addresses in abs_code.
ABS=(-Wl,--section-start=abs_code=0x20000)
"${CC[@]}" -nostdlib "${ABS[@]}" "$OUT/cases/base.S" \
    -o "$OUT/cases/libbase.so"
"${CC64[@]}" -nostdlib "${ABS[@]}" "$OUT/cases/base_x86_64.S" \
    -o "$OUT/cases/x86_64/libbase.so"
"${CC[@]}" -nostdlib "$OUT/cases/timeout.S" -o "$OUT/cases/libtimeout.so"
"${CC64[@]}" -nostdlib "$OUT/cases/timeout_x86_64.S" \
    -o "$OUT/cases/x86_64/libtimeout.so"
"${CC[@]}" -nostdlib "$OUT/cases/assume.S" -o "$OUT/cases/libassume.so"
"${CC64[@]}" -nostdlib "$OUT/cases/assume_x86_64.S" \
    -o "$OUT/cases/x86_64/libassume.so"
"${CC[@]}" -nostdlib "$OUT/cases/tables.S" -o "$OUT/cases/libtables.so"
"${CC64[@]}" -nostdlib "$OUT/cases/tables_x86_64.S" \
    -o "$OUT/cases/x86_64/libtables.so"
for c in pads below uninit one_way any_slot past_caller loose loose_out \
         stale_arg call_pointer; do
    "${CC[@]}" -nostdlib -DCASE_"${c^^}" "$OUT/cases/tables_apart.S" \
        -o "$OUT/cases/libtables_$c.so"
    "${CC64[@]}" -nostdlib -DCASE_"${c^^}" "$OUT/cases/tables_apart_x86_64.S" \
        -o "$OUT/cases/x86_64/libtables_$c.so"
done
"${CC[@]}" -nostdlib "$OUT/cases/data.S" -o "$OUT/cases/libdata.so"
"${CC64[@]}" -nostdlib "$OUT/cases/data_x86_64.S" \
    -o "$OUT/cases/x86_64/libdata.so"
# Some constants of the counters are addresses in abs_code.
NUM=(-Wl,--section-start=abs_code=0x8000)
"${CC[@]}" -nostdlib "${NUM[@]}" "$OUT/cases/counters.S" \
    -o "$OUT/cases/libcounters.so"
"${CC64[@]}" -nostdlib "${NUM[@]}" "$OUT/cases/counters_x86_64.S" \
    -o "$OUT/cases/x86_64/libcounters.so"
"${CC[@]}" -nostdlib -Wl,-soname,libdata_lib.so "$OUT/cases/data_lib.S" \
    -o "$OUT/cases/libdata_lib.so"
"${CC64[@]}" -nostdlib -Wl,-soname,libdata_lib.so \
    "$OUT/cases/data_lib_x86_64.S" -o "$OUT/cases/x86_64/libdata_lib.so"
# An executable linked where it runs, which copies an object of
# libdata_lib.so (R_*_COPY).
EXEC=(-fuse-ld=lld -g0 -nostdlib -no-pie -DEXEC -Wl,--entry=opaque_data_rodata
      -ldata_lib)
clang-18 --target=aarch64-linux-gnu "$OUT/cases/data.S" -L"$OUT/cases" \
    "${EXEC[@]}" -o "$OUT/cases/data_exec"
clang-18 --target=x86_64-linux-gnu "$OUT/cases/data_x86_64.S" \
    -L"$OUT/cases/x86_64" "${EXEC[@]}" -o "$OUT/cases/x86_64/data_exec"
ls -l "$OUT"/cjson/*.so "$OUT"/cjson/x86_64/*.so "$OUT"/cases/*.so \
    "$OUT"/cases/x86_64/*.so "$OUT"/cases/data_exec \
    "$OUT"/cases/x86_64/data_exec
