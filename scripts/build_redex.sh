#!/usr/bin/env bash
# Build redex-all with the DeoptfuscatorPass compiled in.
#
#   scripts/build_redex.sh [SRC_DIR] [BUILD_DIR]
#
# Fetches Redex at the commit pinned in REDEX_COMMIT into SRC_DIR (default
# build/redex-src), copies redex-pass/ into it as opt/deoptfuscator, and builds
# the redex-all target in BUILD_DIR (default build/redex-build). Re-running it
# after changing the pass only recompiles the pass and relinks.
#
# Needs the Redex build dependencies; see the Dockerfile for the package list.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
COMMIT="$(tr -d '[:space:]' < "$ROOT/REDEX_COMMIT")"
SRC="${1:-$ROOT/build/redex-src}"
BUILD="${2:-$ROOT/build/redex-build}"

if [ ! -d "$SRC/.git" ]; then
  mkdir -p "$SRC"
  git -C "$SRC" init -q
  git -C "$SRC" fetch -q --depth 1 https://github.com/facebook/redex.git "$COMMIT"
  git -C "$SRC" checkout -q FETCH_HEAD
fi

rm -rf "$SRC/opt/deoptfuscator"
cp -r "$ROOT/redex-pass" "$SRC/opt/deoptfuscator"

GENERATOR=()
if command -v ninja > /dev/null; then
  GENERATOR=(-G Ninja)
fi
# Redex collects its sources with file(GLOB), so configure again to pick up
# the pass.
cmake -S "$SRC" -B "$BUILD" "${GENERATOR[@]}" -DCMAKE_BUILD_TYPE=Release \
  ${REDEX_CMAKE_ARGS:-}
cmake --build "$BUILD" --target redex-all -j "${JOBS:-$(nproc)}"
echo "built: $BUILD/redex-all"
