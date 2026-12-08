#!/usr/bin/env bash
# Package a release tarball for the machine it runs on.
#
#   scripts/package_release.sh REDEX_ALL VERSION OUT_DIR
#
# Writes OUT_DIR/deoptfuscator-VERSION-PLATFORM.tar.gz, where PLATFORM is
# linux-x86_64, linux-arm64, macos-arm64 or macos-x86_64, containing
# bin/redex-all (stripped), the driver, the configs and the debug keystore.
# On macOS, the non-system libraries redex-all loads (Boost, JsonCpp and what
# they pull in from Homebrew) are copied into lib/ with dylibbundler
# (`brew install dylibbundler`), so the tarball does not need Homebrew.
# On Windows (an MSYS2 MINGW64 shell, with zip), it writes
# deoptfuscator-VERSION-windows-x86_64.zip instead, with bin/redex-all.exe.
# Redex links it statically there; any MinGW-w64 DLL it still loads is copied
# next to it, so the zip does not need MSYS2.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
REDEX_ALL="$1"
VERSION="$2"
OUT="$3"

case "$(uname -s)-$(uname -m)" in
  Linux-x86_64) PLATFORM=linux-x86_64 ;;
  Linux-aarch64) PLATFORM=linux-arm64 ;;
  Darwin-arm64) PLATFORM=macos-arm64 ;;
  Darwin-x86_64) PLATFORM=macos-x86_64 ;;
  MINGW64_NT-*-x86_64) PLATFORM=windows-x86_64 ;;
  *) echo "unsupported platform: $(uname -s)-$(uname -m)" >&2; exit 1 ;;
esac
EXE=""
if [ "$PLATFORM" = windows-x86_64 ]; then
  EXE=.exe
fi

NAME="deoptfuscator-${VERSION}-${PLATFORM}"
STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT
DIR="$STAGE/$NAME"

mkdir -p "$DIR/bin" "$OUT"
OUT="$(cd "$OUT" && pwd)"
cp "$REDEX_ALL" "$DIR/bin/redex-all$EXE"
chmod 755 "$DIR/bin/redex-all$EXE"
strip "$DIR/bin/redex-all$EXE" 2>/dev/null || true
cp -r "$ROOT/deoptfuscator.py" "$ROOT/deoptfuscator.keystore" "$ROOT/config" \
  "$ROOT/LICENSE" "$ROOT/README.md" "$DIR/"

case "$PLATFORM" in
linux-*)
  cat > "$DIR/INSTALL.txt" <<EOF
Deoptfuscator ${VERSION} for Linux (${PLATFORM#linux-})

bin/redex-all was built on Ubuntu 24.04. Install its runtime libraries and
the APK tools:

  sudo apt-get install python3 zipalign apksigner \\
    libboost-filesystem1.83.0 libboost-iostreams1.83.0 \\
    libboost-program-options1.83.0 libboost-thread1.83.0 libjsoncpp25

Then run:

  python3 deoptfuscator.py app.apk     # writes app_deobfuscated.apk

On other systems, use the Docker image or build from source (README.md).
EOF
  ;;
macos-*)
  mkdir -p "$DIR/lib"
  # dylibbundler asks on stdin for libraries it cannot find; give it none so
  # that it cannot wait for an answer.
  dylibbundler -cd -of -b -x "$DIR/bin/redex-all" -d "$DIR/lib" \
    -p @executable_path/../lib/ < /dev/null
  shopt -s nullglob
  FILES=("$DIR/bin/redex-all" "$DIR"/lib/*.dylib)
  shopt -u nullglob
  # Changing load commands invalidates code signatures, and Apple silicon
  # does not run unsigned code: sign everything again, ad hoc.
  for f in "${FILES[@]}"; do
    codesign --force --sign - "$f"
  done
  # Nothing may still load from Homebrew or another non-system location.
  LOADS="$(otool -L "${FILES[@]}")"
  if grep -E '^[[:space:]]+/' <<< "$LOADS" \
      | grep -vE '^[[:space:]]+/(usr/lib|System)/'; then
    echo "error: the libraries above are not bundled" >&2
    exit 1
  fi
  # The oldest macOS that can run the tarball is the newest minimum OS
  # version among the binary and the bundled libraries.
  MINOS="$(for f in "${FILES[@]}"; do
      otool -l "$f" | awk '$1 == "minos" {print $2; exit}'
    done | sort -t. -k1,1n -k2,2n | tail -n 1)"
  case "$PLATFORM" in
    macos-arm64) CPU="Apple silicon" ;;
    *) CPU="Intel" ;;
  esac
  cat > "$DIR/INSTALL.txt" <<EOF
Deoptfuscator ${VERSION} for macOS (${CPU})

Needs macOS ${MINOS} or later and Python 3. bin/redex-all was built with
Homebrew's Boost and JsonCpp, which are bundled in lib/.

Downloaded with a browser? Run this first, in the directory that holds
${NAME}:

  xattr -dr com.apple.quarantine ${NAME}

The binaries are signed ad hoc, not notarized, and a browser marks every
file it downloads. Without this, macOS refuses bin/redex-all and then each
of the libraries in lib/, one dialog at a time. Downloads made with curl or
gh are not marked. Then run:

  python3 deoptfuscator.py app.apk     # writes app_deobfuscated.apk

Signing the output needs zipalign and apksigner from the Android SDK
build-tools on PATH (apksigner also needs Java), for example:

  export PATH="\$HOME/Library/Android/sdk/build-tools/<version>:\$PATH"

Without them, pass --no-sign: the unsigned APK is enough for static analysis.
EOF
  ;;
windows-*)
  # Redex links redex-all.exe statically with MinGW-w64, so this finds no DLL
  # today. Should one appear, it goes next to redex-all.exe, where Windows
  # looks for a program's DLLs first.
  ldd "$DIR/bin/redex-all.exe" | awk '$3 ~ /^\/mingw64\// {print $3}' \
    | sort -u | while read -r dll; do
      cp "$dll" "$DIR/bin/"
    done
  # Nothing may still load from MSYS2: everything comes from bin/ or Windows.
  LOADS="$(ldd "$DIR/bin/redex-all.exe")"
  if grep -E '=> ' <<< "$LOADS" | grep -viE "=> (/c/windows/|$DIR/bin/)"; then
    echo "error: the DLLs above are not bundled" >&2
    exit 1
  fi
  cat > "$DIR/INSTALL.txt" <<EOF
Deoptfuscator ${VERSION} for Windows (x86-64)

bin\redex-all.exe was built with MSYS2's MinGW-w64 toolchain (a build Redex
calls experimental) and needs no other files. Install Python 3.10 or later,
then run:

  python deoptfuscator.py app.apk     (writes app_deobfuscated.apk)

Signing the output needs zipalign and apksigner from the Android SDK
build-tools on PATH (apksigner also needs Java). Without them, pass
--no-sign: the unsigned APK is enough for static analysis.

The deoptfuscator command (pip install deoptfuscator), its MCP server and
the jadx plugin find redex-all.exe on PATH or where REDEX says. To set REDEX
for the programs started from now on, jadx-gui from the Start menu included:

  setx REDEX "C:\path\to\\${NAME}\bin\redex-all.exe"

(set REDEX=... instead sets it for the current Command Prompt window only.)
EOF
  ;;
esac

if [ "$PLATFORM" = windows-x86_64 ]; then
  (cd "$STAGE" && zip -qr "$OUT/$NAME.zip" "$NAME")
  echo "$OUT/$NAME.zip"
else
  tar -C "$STAGE" -czf "$OUT/$NAME.tar.gz" "$NAME"
  echo "$OUT/$NAME.tar.gz"
fi
