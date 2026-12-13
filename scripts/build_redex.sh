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
# On macOS: Xcode command line tools and `brew install cmake ninja boost jsoncpp`.
# On Windows: an MSYS2 MINGW64 shell with git and MinGW-w64's boost, cmake,
# gcc, jsoncpp and make (see .github/workflows/windows.yml); Redex calls this
# build experimental.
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

ARGS=()
if command -v ninja > /dev/null; then
  ARGS+=(-G Ninja)
fi
# Without ZLIB_HOME, Redex's FindZlib only looks for libz.a and libz.so. On
# macOS, point it at the SDK, whose zlib is libz.tbd (the system library).
if [ "$(uname -s)" = Darwin ] && [ -z "${ZLIB_HOME:-}" ]; then
  ARGS+=("-DZLIB_HOME=$(xcrun --show-sdk-path)/usr")
fi
# Redex collects its sources with file(GLOB), so configure again to pick up
# the pass.
cmake -S "$SRC" -B "$BUILD" "${ARGS[@]}" -DCMAKE_BUILD_TYPE=Release \
  ${REDEX_CMAKE_ARGS:-}
cmake --build "$BUILD" --target redex-all \
  -j "${JOBS:-$(getconf _NPROCESSORS_ONLN 2>/dev/null || nproc)}"
echo "built: $BUILD/redex-all"
