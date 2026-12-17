#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
out=${1:-"$(pwd)/transltr_0.19.0-1_all.deb"}
stage=$(mktemp -d)
trap 'rm -rf -- "$stage"' EXIT HUP INT TERM
sh packaging/install-tree.sh "$stage"
install -d "$stage/DEBIAN"
cat > "$stage/DEBIAN/control" <<CONTROL
Package: transltr
Version: 0.19.0-1
Section: utils
Priority: optional
Architecture: all
Conflicts: android-migration
Replaces: android-migration
Provides: android-migration
Maintainer: TRANSLTR local build
Depends: python3 (>= 3.11), python3-gi, gir1.2-gtk-4.0, adb, gocryptfs, fuse3, python3-cryptography
Recommends: android-sdk-platform-tools-common, python3-pil
Suggests: aapt
Description: Local Android migration with encrypted backup workspace
 USB transfer, verified backups, APK migration and guided personal-data
 exports. Uses an encrypted gocryptfs workspace by default.
CONTROL
# dpkg-deb records root ownership without requiring a privileged build.
dpkg-deb --root-owner-group --build "$stage" "$out"
