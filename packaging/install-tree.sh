#!/bin/sh
# Install into a staging directory only. No root privileges required.
set -eu
[ "$#" = 1 ] && [ -n "$1" ] && [ "$1" != / ] || { echo 'Usage: install-tree.sh STAGING_ROOT' >&2; exit 2; }
root=$1
mkdir -p "$root"
root=$(cd "$root" && pwd -P)
[ "$root" != / ] || exit 2
cd "$(dirname "$0")/.."
install -d "$root/usr/bin" "$root/usr/share/android-migration" "$root/usr/share/applications" "$root/usr/share/icons/hicolor/scalable/apps" "$root/usr/share/doc/android-migration" "$root/usr/share/licenses/android-migration"
for f in desktop.py engine.py migrate.py extensions.py structured.py resume.py source_backup.py chunks.py message_archive.py export_compare.py reconnect.py app_metadata.py vault.py hardware_check.py; do
  install -m 644 "$f" "$root/usr/share/android-migration/$f"
done
install -m 755 packaging/android-migration "$root/usr/bin/android-migration"
install -m 644 packaging/android-migration.desktop "$root/usr/share/applications/android-migration.desktop"
install -m 644 packaging/android-migration.svg "$root/usr/share/icons/hicolor/scalable/apps/android-migration.svg"
install -m 644 README.md HARDWARE-TESTS.md "$root/usr/share/doc/android-migration/"
install -m 644 COPYING "$root/usr/share/licenses/android-migration/COPYING"
install -m 644 COPYING "$root/usr/share/doc/android-migration/copyright"
