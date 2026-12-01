#!/usr/bin/env bash
# Package a Linux x86_64 release tarball.
#
#   scripts/package_release.sh REDEX_ALL VERSION OUT_DIR
#
# Writes OUT_DIR/deoptfuscator-VERSION-linux-x86_64.tar.gz containing
# bin/redex-all (stripped), the driver, the configs and the debug keystore.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
REDEX_ALL="$1"
VERSION="$2"
OUT="$3"

NAME="deoptfuscator-${VERSION}-linux-x86_64"
STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT
DIR="$STAGE/$NAME"

mkdir -p "$DIR/bin" "$OUT"
cp "$REDEX_ALL" "$DIR/bin/redex-all"
strip "$DIR/bin/redex-all" 2>/dev/null || true
chmod 755 "$DIR/bin/redex-all"
cp -r "$ROOT/deoptfuscator.py" "$ROOT/deoptfuscator.keystore" "$ROOT/config" \
  "$ROOT/LICENSE" "$ROOT/README.md" "$DIR/"

cat > "$DIR/INSTALL.txt" <<EOF
Deoptfuscator ${VERSION} for Linux x86_64

bin/redex-all was built on Ubuntu 24.04. Install its runtime libraries and
the APK tools:

  sudo apt-get install python3 zipalign apksigner \\
    libboost-filesystem1.83.0 libboost-iostreams1.83.0 \\
    libboost-program-options1.83.0 libboost-thread1.83.0 libjsoncpp25

Then run:

  python3 deoptfuscator.py app.apk     # writes app_deobfuscated.apk

On other systems, use the Docker image or build from source (README.md).
EOF

tar -C "$STAGE" -czf "$OUT/$NAME.tar.gz" "$NAME"
echo "$OUT/$NAME.tar.gz"
