#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Local Android migration proof of concept. No root or cloud services."""

import argparse
import hashlib
import os
import json
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import uuid

FOLDERS = (
    "DCIM",
    "Pictures",
    "Movies",
    "Music",
    "Documents",
    "Download",
    "Recordings",
    "Podcasts",
    "Audiobooks",
    "Ringtones",
    "Notifications",
    "Alarms",
)


class ADB:
    def __init__(self, executable="adb"):
        self.executable = executable

    def run(self, *args, serial=None, capture=True):
        cmd = [self.executable] + (["-s", serial] if serial else []) + list(args)
        result = subprocess.run(cmd, check=True, text=True, stdout=subprocess.PIPE if capture else None)
        return result.stdout.strip() if capture else None

    def shell(self, serial, *args):
        return self.run("shell", shlex.join(args), serial=serial)

    def devices(self):
        return {p[0]: p[1] for line in self.run("devices").splitlines()[1:] if len(p := line.split()) >= 2}

    def require(self, serial):
        if self.devices().get(serial) != "device":
            raise RuntimeError(f"Device {serial} is not connected and authorised.")

    def inventory(self, serial):
        self.require(serial)
        return {
            "serial": serial,
            "manufacturer": self.shell(serial, "getprop", "ro.product.manufacturer"),
            "model": self.shell(serial, "getprop", "ro.product.model"),
            "android": self.shell(serial, "getprop", "ro.build.version.release"),
            "packages": sorted(
                x.removeprefix("package:")
                for x in self.shell(serial, "pm", "list", "packages", "-3").splitlines()
                if x.startswith("package:")
            ),
        }


def tree_hash(root):
    result = {}
    for path in sorted(root.rglob("*")):
        if path.is_symlink():
            raise RuntimeError(f"Unexpected symlink: {path}")
        if path.is_file():
            with path.open("rb") as f:
                result[path.relative_to(root).as_posix()] = {
                    "bytes": path.stat().st_size,
                    "sha256": hashlib.file_digest(f, "sha256").hexdigest(),
                }
    return result


def save_json(path, value):
    path = Path(path)
    temporary = path.with_name("." + path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        with temporary.open("x", encoding="utf-8") as f:
            f.write(json.dumps(value, indent=2) + "\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def backup(adb, serial, root, folders):
    adb.require(serial)
    root.mkdir(mode=0o700, parents=False, exist_ok=False)
    data = root / "files"
    data.mkdir()
    inventory = adb.inventory(serial)
    save_json(root / "inventory.json", inventory)
    missing = []
    for folder in folders:
        remote = "/sdcard/" + folder
        status = adb.run(
            "shell",
            f"if [ -d {shlex.quote(remote)} ]; then echo PRESENT; else echo ABSENT; fi",
            serial=serial,
        )
        if status == "ABSENT":
            missing.append(folder)
            continue
        if status != "PRESENT":
            raise RuntimeError(f"Unexpected response checking {folder}: {status}")
        print(f"Backing up {folder}", flush=True)
        adb.run("pull", "-a", remote, str(data / folder), serial=serial, capture=False)
    manifest = {
        "format": 1,
        "source": serial,
        "folders": folders,
        "absent": missing,
        "files": tree_hash(data),
    }
    save_json(root / "manifest.json", manifest)
    print(f'Backup complete: {len(manifest["files"])} files. Absent folders: {missing}')
    return manifest


def restore(adb, serial, root):
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    if manifest.get("format") != 1:
        raise RuntimeError("Unsupported manifest format")
    if manifest["source"] == serial:
        raise RuntimeError("Refusing to restore onto the source device.")
    data = root / "files"
    if tree_hash(data) != manifest["files"]:
        raise RuntimeError("Backup integrity check failed; no destination writes made.")
    if not set(manifest["folders"]).issubset(FOLDERS):
        raise RuntimeError("Unexpected folder in manifest")
    if not all(p.is_dir() and p.name in manifest["folders"] for p in data.iterdir()):
        raise RuntimeError("Unexpected backup directory structure")
    adb.require(serial)
    remote = "/sdcard/Download/Migration-" + uuid.uuid4().hex[:12]
    adb.shell(serial, "mkdir", "-p", "/sdcard/Download")
    adb.shell(serial, "mkdir", remote)
    print(f"Restoring into NEW directory {remote} (no existing media overwritten)", flush=True)
    for folder in sorted(data.iterdir()):
        adb.run("push", str(folder), remote + "/", serial=serial, capture=False)
    # Read back through ADB; the check compares every file, not just sizes.
    with tempfile.TemporaryDirectory(prefix="migration-verify-") as tmp:
        received = Path(tmp) / "received"
        adb.run("pull", remote, str(received), serial=serial, capture=False)
        if tree_hash(received) != manifest["files"]:
            raise RuntimeError(f"Destination verification failed. Partial copy retained at {remote}.")
    print(f'Verified {len(manifest["files"])} files by SHA-256 read-back. Destination: {remote}')
    return remote


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--adb", default="adb", help="Path to Android platform-tools adb")
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("devices")
    inv = sub.add_parser("inventory")
    inv.add_argument("serial")
    b = sub.add_parser("backup")
    b.add_argument("serial")
    b.add_argument("directory", type=Path)
    b.add_argument("--folders", nargs="+", choices=FOLDERS, default=list(FOLDERS))
    r = sub.add_parser("restore")
    r.add_argument("serial")
    r.add_argument("directory", type=Path)
    a = p.parse_args()
    try:
        adb = ADB(a.adb)
        if a.command == "devices":
            print(json.dumps(adb.devices(), indent=2))
        elif a.command == "inventory":
            print(json.dumps(adb.inventory(a.serial), indent=2))
        elif a.command == "backup":
            backup(adb, a.serial, a.directory, list(dict.fromkeys(a.folders)))
        elif a.command == "restore":
            restore(adb, a.serial, a.directory)
    except (OSError, ValueError, KeyError, RuntimeError, subprocess.CalledProcessError) as e:
        print(f"FAILED: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
