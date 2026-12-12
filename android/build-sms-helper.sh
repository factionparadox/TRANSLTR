#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# Rebuilds android/transltr-sms-helper.apk from android/sms-helper.
# Needs a JDK and Android's aapt, dx (or d8), zipalign and apksigner, plus an
# android.jar (API 23 or later). On Debian/Ubuntu:
#   sudo apt install default-jdk-headless aapt dalvik-exchange zipalign apksigner android-sdk-platform-23
# The app is installed only for the length of a message copy and then
# uninstalled, so a throwaway signing key, made on first build, is fine.
set -eu
cd "$(dirname "$0")"
jar=${ANDROID_JAR:-$(ls /usr/lib/android-sdk/platforms/android-*/android.jar 2>/dev/null | sort -V | tail -1)}
bt=$(ls -d /usr/lib/android-sdk/build-tools/* 2>/dev/null | sort -V | tail -1)
[ -f "$jar" ] || { echo "android.jar not found; set ANDROID_JAR" >&2; exit 1; }
dx=${DX:-$bt/dx}
out=$(mktemp -d)
trap 'rm -rf "$out"' EXIT
src=sms-helper
mkdir -p "$out/classes" "$out/apk"
aapt package -f -M "$src/AndroidManifest.xml" -S "$src/res" -I "$jar" -F "$out/unsigned.apk"
javac -nowarn -Xlint:-options -source 8 -target 8 -encoding UTF-8 -bootclasspath "$jar" \
    -d "$out/classes" $(find "$src/src" -name '*.java')
"$dx" --dex --min-sdk-version=23 --output="$out/apk/classes.dex" "$out/classes"
# The package name in plain text too, so TRANSLTR's test phones know what it is.
grep -o 'package="[^"]*"' "$src/AndroidManifest.xml" | cut -d'"' -f2 > "$out/apk/package.txt"
(cd "$out/apk" && zip -q -X ../unsigned.apk classes.dex package.txt)
zipalign -f -p 4 "$out/unsigned.apk" "$out/aligned.apk"
key=${HELPER_KEY:-sms-helper.keystore}
[ -f "$key" ] || keytool -genkeypair -keystore "$key" -storepass transltr -keypass transltr -alias helper \
    -keyalg RSA -keysize 3072 -validity 36500 -dname "CN=TRANSLTR message helper" >/dev/null 2>&1
apksigner sign --ks "$key" --ks-pass pass:transltr --key-pass pass:transltr --ks-key-alias helper \
    --out transltr-sms-helper.apk "$out/aligned.apk"
apksigner verify transltr-sms-helper.apk
echo "Built $(pwd)/transltr-sms-helper.apk"
