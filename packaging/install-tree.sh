#!/bin/sh
# Install into a staging directory only. No root privileges required.
set -eu
[ "$#" = 1 ] && [ -n "$1" ] && [ "$1" != / ] || { echo 'Usage: install-tree.sh STAGING_ROOT' >&2; exit 2; }
root=$1
mkdir -p "$root"
root=$(cd "$root" && pwd -P)
[ "$root" != / ] || exit 2
cd "$(dirname "$0")/.."
install -d "$root/usr/bin" "$root/usr/share/transltr" "$root/usr/share/applications" "$root/usr/share/icons/hicolor/scalable/apps" "$root/usr/share/doc/transltr" "$root/usr/share/licenses/transltr"
for f in desktop.py engine.py migrate.py extensions.py structured.py resume.py source_backup.py chunks.py message_archive.py export_compare.py reconnect.py app_metadata.py vault.py hardware_check.py personal.py texts.py archive.py transcribr.py transcribr_window.py webdav.py appdata.py; do
  install -m 644 "$f" "$root/usr/share/transltr/$f"
done
install -d "$root/usr/share/transltr/android"
install -m 644 android/transltr-sms-helper.apk "$root/usr/share/transltr/android/transltr-sms-helper.apk"
install -m 755 packaging/transltr "$root/usr/bin/transltr"
install -m 755 packaging/transltr-check "$root/usr/bin/transltr-check"
install -m 644 packaging/io.github.factionparadox.Transltr.desktop "$root/usr/share/applications/io.github.factionparadox.Transltr.desktop"
install -m 644 packaging/transltr.svg "$root/usr/share/icons/hicolor/scalable/apps/transltr.svg"
install -m 644 README.md HARDWARE-TESTS.md "$root/usr/share/doc/transltr/"
install -m 644 COPYING "$root/usr/share/licenses/transltr/COPYING"
install -m 644 COPYING "$root/usr/share/doc/transltr/copyright"
