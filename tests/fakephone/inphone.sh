#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# Runs inside a private mount namespace: make the phone directory look like an
# Android root, then run the script in mksh with only toybox-style tools on PATH.
set -eu
root=$1
script=$2
for d in usr bin lib lib64 proc dev; do
    if [ -e "/$d" ] && [ -d "$root/$d" ]; then
        mount --rbind "/$d" "$root/$d"
    fi
done
exec chroot "$root" /usr/bin/env -i PATH=/phone/bin HOME=/ TMPDIR=/data/local/tmp \
    /usr/bin/mksh -c "$script"
