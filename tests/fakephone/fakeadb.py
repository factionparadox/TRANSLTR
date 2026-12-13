#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""A stand-in for the real `adb` command, for end-to-end tests without phones.

Each fake phone is a directory holding `sdcard/` and `data/`. Shell commands are
not interpreted in Python: they run in Android's own shell (mksh) with toybox
utilities, inside a private mount namespace and chroot, so the scripts TRANSLTR
sends are executed for real, exactly as written. Pull, push and install are
implemented here, because on a real phone they are adb's sync protocol, not
shell commands.

Fault injection (set in phones.json):
  fail_at:     disconnect on this numbered command for the phone (1-based)
  fail_mode:   "before" (command never runs) or "midway" (only half of stdin
               reaches the phone, like a cable pulled mid-chunk)
  return_after: devices listings while unplugged before the phone returns
"""

import fcntl
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path, PurePosixPath

STATE = Path(sys.argv[1])
ARGS = sys.argv[2:]
HERE = Path(__file__).resolve().parent


def fail(message, code=1):
    sys.stderr.write(message + "\n")
    sys.exit(code)


class State:
    """phones.json, read and written under an exclusive lock."""

    def __enter__(self):
        self.lock = open(STATE / "lock", "a")
        fcntl.flock(self.lock, fcntl.LOCK_EX)
        self.phones = json.loads((STATE / "phones.json").read_text())
        return self

    def __exit__(self, *exc):
        (STATE / "phones.json").write_text(json.dumps(self.phones, indent=1))
        self.lock.close()


def listing():
    rows = ["List of devices attached"]
    with State() as s:
        for serial, p in s.phones.items():
            if not p.get("connected", True):
                if p.get("return_after") is not None:
                    p["return_after"] -= 1
                    if p["return_after"] <= 0:
                        p["connected"] = True
                        p["return_after"] = None
                continue
            model = p["model"].replace(" ", "_")
            rows.append(
                f"{serial:<22} {p.get('state', 'device')} usb:1-{len(rows)} "
                f"product:{p['product']} model:{model} device:{p['product']} transport_id:{len(rows)}"
            )
    print("\n".join(rows))


def count_call(serial, what):
    """Number this command for the phone, log it and decide whether to fail it."""
    with open(STATE / f"log-{serial}", "a") as log:
        log.write(json.dumps(what) + "\n")
    with State() as s:
        p = s.phones.get(serial)
        if p is None or not p.get("connected", True):
            fail(f"adb: device '{serial}' not found")
        p["calls"] = p.get("calls", 0) + 1
        mode = None
        if p.get("fail_at") == p["calls"]:
            mode = p.get("fail_mode", "before")
            p["connected"] = False
            p["fail_at"] = None
        return Path(p["root"]), mode


def remote(root, path):
    """Map an absolute phone path into the phone directory, refusing escapes."""
    p = PurePosixPath(path)
    if not p.is_absolute() or ".." in p.parts:
        fail(f"adb: bad remote path {path}")
    return root / str(p).lstrip("/")


def shell(serial, script):
    root, mode = count_call(serial, ["shell", script])
    if mode == "before":
        fail("error: device disconnected", 255)
    data = None
    if mode == "midway":
        data = sys.stdin.buffer.read()
        data = data[: max(1, len(data) // 2)]
    runner = HERE / "inphone.sh"
    uns = ["unshare", "-m"] if os.geteuid() == 0 else ["unshare", "-rm"]
    result = subprocess.run(
        uns + ["/bin/sh", str(runner), str(root), script],
        input=data,
        stdin=None if data is not None else sys.stdin,
    )
    if mode == "midway":
        fail("error: device disconnected", 255)
    sys.exit(result.returncode)


def _copy_many(sources, dst, dst_name, mode, copy):
    """Copy like adb: several sources need an existing directory. Midway faults copy half."""
    if len(sources) > 1 and not dst.is_dir():
        fail(f"adb: error: target '{dst_name}' is not a directory")
    count = len(sources) if mode is None else len(sources) // 2
    for src in sources[:count]:
        target = dst / src.name if dst.is_dir() else dst
        if src.is_dir():
            shutil.copytree(src, target, dirs_exist_ok=True, copy_function=copy)
        else:
            copy(src, target)
    if mode:
        fail("adb: error: failed to copy: device disconnected")
    print(f"{len(sources)} files transferred.")


def pull(serial, args):
    root, mode = count_call(serial, ["pull"] + args)
    if mode == "before":
        fail("adb: error: failed to read: device disconnected")
    keep_times = "-a" in args
    args = [a for a in args if a != "-a"]
    sources = []
    for a in args[:-1]:
        src = remote(root, a)
        if not src.exists():
            fail(f"adb: error: failed to stat remote object '{a}': No such file or directory")
        sources.append(src)
    _copy_many(sources, Path(args[-1]), args[-1], mode, shutil.copy2 if keep_times else shutil.copyfile)


def push(serial, args):
    root, mode = count_call(serial, ["push"] + args)
    if mode == "before":
        fail("adb: error: failed to copy: device disconnected")
    sources = [Path(a) for a in args[:-1]]
    dst_text = args[-1]
    dst = remote(root, dst_text.rstrip("/"))
    if dst_text.endswith("/") and not dst.is_dir():
        fail(f"adb: error: remote directory '{dst_text}' does not exist")
    _copy_many(sources, dst, dst_text, mode, shutil.copy2)


def install(serial, args):
    root, mode = count_call(serial, ["install"] + args)
    if mode:
        fail("adb: failed to install: device disconnected")
    apks = [Path(a) for a in args if a.endswith(".apk")]
    import zipfile

    with zipfile.ZipFile(apks[0]) as z:
        package = z.read("package.txt").decode().strip()
    with State() as s:
        packages = s.phones[serial].setdefault("packages", {})
        # `pm uninstall` on the phone only edits the phone's own list.
        listed = (root / "phone" / "packages").read_text().split("\n")
        present = {line.split(" ", 1)[0] for line in listed if line}
        for gone in set(packages) - present:
            del packages[gone]
        if package in packages and "-R" in args:
            print("Failure [INSTALL_FAILED_ALREADY_EXISTS]")
            return
        folder = root / "data/app" / f"~~installed==/{package}-1=="
        folder.mkdir(parents=True, exist_ok=True)
        paths = []
        for apk in apks:
            shutil.copyfile(apk, folder / apk.name)
            paths.append("/" + str((folder / apk.name).relative_to(root)))
        packages[package] = {"paths": paths, "third_party": True}
    granted = root / "phone" / f"granted-{package}"
    if "-g" in args:
        granted.write_text("all runtime permissions\n")
    write_packages(root, packages)
    print("Success")


def write_packages(root, packages):
    lines = []
    for name, info in packages.items():
        lines.append(f"{name} {'3' if info.get('third_party') else 's'} {' '.join(info['paths'])}")
    (root / "phone" / "packages").write_text("\n".join(lines) + "\n")


def main():
    args = list(ARGS)
    serial = None
    if args[:1] == ["-s"]:
        serial, args = args[1], args[2:]
    if not args:
        fail("adb: no command")
    if args[0] == "devices":
        return listing()
    if args[0] == "version":
        print("Android Debug Bridge version 1.0.41 (fake phone harness)")
        return
    if serial is None:
        fail("adb: more than one device/emulator")
    command, rest = args[0], args[1:]
    if command == "shell":
        if rest[:1] == ["-T"]:
            rest = rest[1:]
        return shell(serial, " ".join(rest))
    if command == "pull":
        return pull(serial, rest)
    if command == "push":
        return push(serial, rest)
    if command in ("install", "install-multiple"):
        return install(serial, rest)
    fail(f"adb: unknown command {command}")


if __name__ == "__main__":
    main()
