#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# Explicit build invocation; no downloads or installs performed by this check itself.
set -eu
cd "$(dirname "$0")"
sdk=${ANDROID_HOME:-${ANDROID_SDK_ROOT:-}}
if [ -z "$sdk" ] || [ ! -f "$sdk/platforms/android-35/android.jar" ]; then
    printf '%s\n' 'Android SDK platform 35 is missing. Set ANDROID_HOME to a valid SDK directory.' >&2
    exit 2
fi
if ! command -v gradle >/dev/null 2>&1; then
    printf '%s\n' 'Gradle not found. Install the compatible Gradle version described in README.md.' >&2
    exit 2
fi
if ! command -v javac >/dev/null 2>&1; then
    printf '%s\n' 'JDK 17 or a compatible JDK is required.' >&2
    exit 2
fi
printf '%s\n' 'Build prerequisites found. Running Android compile and APK build (offline; requires cached dependencies).'
ANDROID_HOME="$sdk" gradle --offline :app:assembleDebug
