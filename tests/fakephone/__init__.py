# SPDX-License-Identifier: GPL-3.0-or-later
"""Fake phones for end-to-end tests: real Android shell and toybox, no hardware.

Needs mksh, toybox, coreutils dd and unshare (util-linux). Unprivileged users
also need user namespaces enabled. `available()` says whether this machine can
run them, so tests can skip cleanly where it can't.
"""

import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent

GETPROP = """#!/usr/bin/mksh
while IFS='=' read -r k v; do [ "$k" = "$1" ] && { echo "$v"; exit 0; }; done < /phone/props
echo
"""
AM = """#!/usr/bin/mksh
[ "$1" = get-current-user ] && { cat /phone/user; exit 0; }
echo "am: unsupported $*" >&2; exit 1
"""
PM = """#!/usr/bin/mksh
cmd=$1; shift
third=0; args=
for a in "$@"; do
  case $a in --user) ;; 0) ;; -3) third=1 ;; *) args=$a ;; esac
done
case $cmd in
  list) while read -r name kind paths; do
          [ -n "$name" ] || continue
          [ $third = 1 ] && [ "$kind" != 3 ] && continue
          echo "package:$name"
        done < /phone/packages ;;
  path) while read -r name kind paths; do
          [ "$name" = "$args" ] || continue
          for p in $paths; do echo "package:$p"; done; exit 0
        done < /phone/packages; exit 1 ;;
  *) echo "pm: unsupported $cmd" >&2; exit 1 ;;
esac
"""


def available():
    needed = ("mksh", "toybox", "unshare", "dd", "chroot")
    if not all(shutil.which(x) for x in needed):
        return False
    try:
        probe = ["unshare", "-m" if os.geteuid() == 0 else "-rm", "true"]
        return subprocess.run(probe, capture_output=True, timeout=10).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


class FakePhones:
    def __init__(self, base):
        self.base = Path(base)
        self.state = self.base / "adb-state"
        self.state.mkdir(parents=True)
        (self.state / "phones.json").write_text("{}")
        self.adb = self.base / "adb"
        self.adb.write_text(f'#!/bin/sh\nexec python3 "{HERE / "fakeadb.py"}" "{self.state}" "$@"\n')
        self.adb.chmod(0o755)
        self.applets = subprocess.run(["toybox"], capture_output=True, text=True).stdout.split()

    def _edit(self, serial, **values):
        path = self.state / "phones.json"
        phones = json.loads(path.read_text())
        phones.setdefault(serial, {}).update(values)
        path.write_text(json.dumps(phones, indent=1))

    def add(self, serial, manufacturer, model, product, android="14", packages=None):
        root = self.base / serial
        for d in (
            "usr",
            "bin",
            "lib",
            "lib64",
            "proc",
            "dev",
            "data/app",
            "data/local/tmp",
            "phone/bin",
        ):
            (root / d).mkdir(parents=True, exist_ok=True)
        # As on Android, /sdcard is a link to the real shared storage folder.
        if not (root / "sdcard").exists():
            (root / "storage/emulated/0").mkdir(parents=True)
            (root / "sdcard").symlink_to("storage/emulated/0")
        bindir = root / "phone/bin"
        for name in self.applets:
            if name not in ("dd", "sh"):
                (bindir / name).symlink_to("/usr/bin/toybox")
        # Debian's toybox omits dd; Android's includes it. GNU dd accepts the
        # same iflag=skip_bytes,count_bytes options.
        (bindir / "dd").symlink_to(shutil.which("dd"))
        # Android's /system/bin/sh is mksh.
        (bindir / "sh").symlink_to(shutil.which("mksh"))
        # Android's `content` tool, faked in Python. The interpreter must be a real
        # path under /usr, which is visible inside the phone's sandbox.
        python = os.path.realpath(sys.executable)
        (bindir / "content.py").write_text((HERE / "content.py").read_text())
        content = bindir / "content"
        content.write_text(f'#!/usr/bin/mksh\nexec {python} -I /phone/bin/content.py "$@"\n')
        content.chmod(0o755)
        for name, body in (("getprop", GETPROP), ("am", AM), ("pm", PM)):
            p = bindir / name
            p.write_text(body)
            p.chmod(p.stat().st_mode | stat.S_IEXEC)
        props = {
            "ro.product.model": model,
            "ro.product.manufacturer": manufacturer,
            "ro.build.version.release": android,
            "sys.boot_completed": "1",
        }
        (root / "phone/props").write_text("".join(f"{k}={v}\n" for k, v in props.items()))
        (root / "phone/user").write_text("0\n")
        (root / "phone/packages").write_text("")
        self._edit(
            serial,
            root=str(root),
            manufacturer=manufacturer,
            model=model,
            product=product,
            connected=True,
            calls=0,
            packages={},
        )
        for name, apks in (packages or {}).items():
            self.add_app(serial, name, apks)
        return root

    def add_app(self, serial, package, apks=("base.apk",), third_party=True):
        import zipfile

        root = self.base / serial
        folder = root / "data/app" / f"~~abc==/{package}-xyz=="
        folder.mkdir(parents=True)
        paths = []
        for apk in apks:
            with zipfile.ZipFile(folder / apk, "w") as z:
                z.writestr("package.txt", package)
                z.writestr("classes.dex", os.urandom(2048))
            paths.append("/" + str((folder / apk).relative_to(root)))
        phones = json.loads((self.state / "phones.json").read_text())
        packages = phones[serial]["packages"]
        packages[package] = {"paths": paths, "third_party": third_party}
        self._edit(serial, packages=packages)
        lines = [
            f"{n} {'3' if i['third_party'] else 's'} {' '.join(i['paths'])}" for n, i in packages.items()
        ]
        (root / "phone/packages").write_text("\n".join(lines) + "\n")

    def provider(self, serial, table, rows=None):
        """Read a fake phone's content provider table, or fill it with rows (a list of dicts)."""
        path = self.base / serial / "phone/providers.json"
        store = json.loads(path.read_text()) if path.exists() else {}
        if rows is not None:
            store[table] = {"next": len(rows) + 1, "rows": {str(i + 1): r for i, r in enumerate(rows)}}
            path.write_text(json.dumps(store))
        return [dict(r, _id=int(k)) for k, r in store.get(table, {}).get("rows", {}).items()]

    def sdcard(self, serial):
        return self.base / serial / "sdcard"

    def set(self, serial, **values):
        self._edit(serial, **values)

    def log(self, serial):
        """Every command sent to the phone, in order."""
        path = self.state / f"log-{serial}"
        return [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []

    def get(self, serial):
        return json.loads((self.state / "phones.json").read_text())[serial]
