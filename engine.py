# SPDX-License-Identifier: GPL-3.0-or-later
"""Local USB migration engine. No root, network pairing, or destructive commands."""

from dataclasses import dataclass
from pathlib import Path, PurePosixPath
import os, re, shlex, shutil, subprocess, tempfile, time, uuid
from migrate import FOLDERS, tree_hash, save_json


def check_folder(folder):
    """A folder or file on the phone's shared storage, relative to /sdcard.

    Anything ordinary may be chosen, at any depth, but never Android/ (app
    internals), hidden top-level items, or paths that climb out of /sdcard.
    """
    p = PurePosixPath(folder) if isinstance(folder, str) and folder else None
    if (
        p is None
        or p.is_absolute()
        or str(p) != folder
        or any(x in (".", "..") for x in p.parts)
        or any(ord(c) < 32 or ord(c) == 127 for c in folder)
        or p.parts[0] == "Android"
        or p.parts[0].startswith(".")
    ):
        raise MigrationError("Unsupported folder: " + repr(folder))
    return folder


def inside(name, folders):
    """Whether a file belongs to one of the chosen folders, or is a chosen file itself."""
    return any(name == f or name.startswith(f + "/") for f in folders)


def normalise(folders):
    """Checked and de-duplicated, dropping folders already inside another chosen one."""
    chosen = list(dict.fromkeys(check_folder(f) for f in folders))
    return [f for f in chosen if not any(f.startswith(o + "/") for o in chosen if o != f)]


class MigrationError(RuntimeError):
    """A refused or failed step. `code` is the phone command's exit status, if any."""

    def __init__(self, message, code=None):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Device:
    serial: str
    state: str
    model: str = ""
    manufacturer: str = ""
    android: str = ""
    transport: str = ""
    detail: str = ""

    @property
    def ready(self):
        return self.state == "ready"

    @property
    def label(self):
        maker = self.manufacturer[:1].upper() + self.manufacturer[1:]
        return f"{maker} {self.model}".strip() or self.serial


STATES = {
    "unauthorized": "Unlock the phone and approve the USB debugging RSA prompt.",
    "offline": "Reconnect the data cable, unlock the phone and check debugging.",
    "no permissions": "Linux USB permissions denied. Check udev rules and group membership; do not run as root.",
    "recovery": "Reboot normally into Android.",
    "sideload": "Exit sideload and boot Android normally.",
    "bootloader": "Boot Android normally.",
    "rescue": "Boot Android normally.",
}


def usb_serials():
    found = set()
    for p in Path("/sys/bus/usb/devices").glob("*/serial"):
        try:
            found.add(p.read_text().strip())
        except OSError:
            pass
    return found


def parse_devices(output, usb_ids=None):
    usb_ids = usb_serials() if usb_ids is None else usb_ids
    devices = []
    for line in output.splitlines():
        line = line.strip()
        if not line or line.startswith(("List of devices", "*")):
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        serial = parts[0]
        state = "no permissions" if parts[1:3] == ["no", "permissions"] else parts[1]
        fields = dict(p.split(":", 1) for p in parts[2:] if ":" in p)
        usb = ("usb" in fields or serial in usb_ids) and not serial.startswith("emulator-")
        transport = "USB" if usb else "Unverified / non-USB"
        devices.append(
            Device(
                serial,
                state,
                fields.get("model", "").replace("_", " "),
                transport=transport,
                detail=STATES.get(state, ""),
            )
        )
    return devices


class USBADB:
    REQUIRE_INTERVAL = 2.0  # seconds a successful connection check stays fresh

    def __init__(self, executable="adb"):
        self.executable = executable
        self._checked = {}

    def _env(self):
        env = os.environ.copy()
        for key in ("ADB_SERVER_SOCKET", "ANDROID_ADB_SERVER_ADDRESS", "ANDROID_ADB_SERVER_PORT"):
            env.pop(key, None)
        env["ADB_MDNS_AUTO_CONNECT"] = ""
        return env

    def run(self, *args, serial=None, timeout=12):
        cmd = [self.executable] + (["-s", serial] if serial else []) + list(args)
        try:
            result = subprocess.run(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                errors="replace",
                timeout=timeout,
                env=self._env(),
            )
        except FileNotFoundError as e:
            raise MigrationError(
                "ADB is not installed or not on PATH. Install Android platform-tools."
            ) from e
        except subprocess.TimeoutExpired as e:
            raise MigrationError("ADB did not respond. Check the USB cables and phone screens.") from e
        if result.returncode:
            message = (result.stderr or result.stdout or "").strip() or f"ADB returned {result.returncode}"
            raise MigrationError(message, result.returncode)
        return result.stdout.strip()

    def _binary(self, serial, script, data, timeout, what):
        self.require(serial)
        try:
            result = subprocess.run(
                [self.executable, "-s", serial, "shell", "-T", script],
                input=data,
                stdin=subprocess.DEVNULL if data is None else None,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=timeout,
                env=self._env(),
            )
        except (OSError, subprocess.TimeoutExpired) as e:
            raise MigrationError(f"USB {what} interrupted; partial file retained.") from e
        if result.returncode:
            detail = result.stderr.decode("utf-8", "replace").strip()
            raise MigrationError(
                f"USB {what} failed (exit {result.returncode})" + (": " + detail if detail else "."),
                result.returncode,
            )
        return result.stdout

    def binary_input(self, serial, script, data, timeout=90):
        """Send binary stdin through a non-PTY ADB shell; preserve remote exit status."""
        return self._binary(serial, script, data, timeout, "transfer").decode("utf-8", "replace").strip()

    def binary_output(self, serial, script, timeout=90):
        """Read raw bytes without a terminal or text decoding; check remote exit status."""
        return self._binary(serial, script, None, timeout, "read")

    def script(self, serial, text, timeout=600):
        """Run a long script by feeding it to the phone's shell on stdin.

        This avoids command-line length limits. Commands in the script must not
        read stdin themselves.
        """
        return self._binary(serial, "sh", text.encode("utf-8"), timeout, "command").decode("utf-8", "replace")

    def shell(self, serial, *args, timeout=12):
        return self.run("shell", "-T", shlex.join(args), serial=serial, timeout=timeout)

    def raw(self, serial, script, timeout=12):
        return self.run("shell", "-T", script, serial=serial, timeout=timeout)

    def discover(self):
        rows = parse_devices(self.run("devices", "-l"))
        out = []
        for d in rows:
            if d.state != "device":
                out.append(d)
                continue
            if d.transport != "USB":
                out.append(
                    Device(
                        d.serial,
                        "unsupported",
                        d.model,
                        transport=d.transport,
                        detail="Use a physical USB connection. USB identity not confirmed.",
                    )
                )
                continue
            try:
                # Read-only probes, not an assertion that the screen is unlocked.
                m = self.shell(d.serial, "getprop", "ro.product.model") or d.model
                manufacturer = self.shell(d.serial, "getprop", "ro.product.manufacturer")
                android = self.shell(d.serial, "getprop", "ro.build.version.release")
                boot = self.shell(d.serial, "getprop", "sys.boot_completed")
                if boot != "1":
                    state, detail = "booting", "Wait for Android to finish booting."
                elif self.shell(d.serial, "am", "get-current-user") != "0":
                    state, detail = "unsupported", "Switch to the primary Android user (user 0)."
                elif (
                    self.raw(
                        d.serial,
                        "if [ -d /sdcard ] && [ -r /sdcard ] && [ -x /sdcard ] && ls /sdcard >/dev/null 2>&1; then echo OK; else echo BLOCKED; fi",
                    )
                    != "OK"
                ):
                    state, detail = "storage blocked", "Unlock after boot and check shared storage."
                else:
                    state, detail = "ready", "Android running; shared storage readable."
                out.append(Device(d.serial, state, m, manufacturer, android, d.transport, detail))
            except MigrationError as e:
                out.append(Device(d.serial, "probe failed", d.model, transport=d.transport, detail=str(e)))
        return out

    def require_pair(self, source, target):
        if source == target:
            raise MigrationError("Source and destination must be different phones.")
        rows = self.discover()
        for serial in (source, target):
            matches = [d for d in rows if d.serial == serial]
            if len(matches) != 1 or not matches[0].ready:
                raise MigrationError(f"{serial}: not uniquely connected, authorised and ready.")
        return tuple(next(d for d in rows if d.serial == s) for s in (source, target))

    def require(self, serial, fresh=False):
        """Check the phone is still attached by USB and authorised.

        A recent successful check is reused for a moment, because every phone
        command fails by itself if the phone has gone.
        """
        now = time.monotonic()
        if not fresh and now - self._checked.get(serial, -1e9) < self.REQUIRE_INTERVAL:
            return
        rows = parse_devices(self.run("devices", "-l"))
        matches = [d for d in rows if d.serial == serial]
        if len(matches) != 1 or matches[0].state != "device" or matches[0].transport != "USB":
            self._checked.pop(serial, None)
            raise MigrationError(f"{serial}: USB connection lost or unauthorised.")
        self._checked[serial] = now

    def folder_size(self, serial, folder):
        check_folder(folder)
        p = shlex.quote("/sdcard/" + folder)
        result = self.raw(
            serial,
            f"if [ -L {p} ]; then echo INVALID; elif [ -d {p} ] || [ -f {p} ]; then du -sk {p}; "
            f"elif [ -e {p} ]; then echo INVALID; else echo ABSENT; fi",
            timeout=180,
        )
        if result == "ABSENT":
            return None
        match = re.match(r"^(\d+)\s", result)
        if not match:
            raise MigrationError(f"Cannot measure {folder}.")
        return int(match[1]) * 1024

    def free(self, serial):
        data = self.shell(serial, "df", "-k", "/sdcard").splitlines()
        try:
            return int(data[-1].split()[3]) * 1024
        except (ValueError, IndexError):
            raise MigrationError("Cannot determine phone free space.")

    def inventory(self, serial):
        return sorted(
            x[8:]
            for x in self.shell(serial, "pm", "list", "packages", "-3").splitlines()
            if x.startswith("package:")
        )


@dataclass(frozen=True)
class Plan:
    source: Device
    target: Device
    folders: tuple
    missing: tuple
    size: int
    largest: int
    host_free: int
    target_free: int
    parent: Path

    @property
    def host_needed(self):
        return self.size + self.largest + 16 * 1024**2

    @property
    def target_needed(self):
        return self.size + 16 * 1024**2


def prepare(adb, source, target, folders, parent):
    folders = normalise(folders)
    if not folders:
        raise MigrationError("Select at least one folder.")
    parent = Path(parent).expanduser().resolve()
    if not parent.is_dir():
        raise MigrationError("Choose an existing local backup directory.")
    a, b = adb.require_pair(source, target)
    sizes = {f: adb.folder_size(source, f) for f in dict.fromkeys(folders)}
    present = {f: n for f, n in sizes.items() if n is not None}
    if not present:
        raise MigrationError("None of the selected folders exist on the source.")
    plan = Plan(
        a,
        b,
        tuple(present),
        tuple(f for f in sizes if f not in present),
        sum(present.values()),
        max(present.values()),
        shutil.disk_usage(parent).free,
        adb.free(target),
        parent,
    )
    if plan.host_free < plan.host_needed:
        raise MigrationError("Insufficient computer storage for backup and verification.")
    if plan.target_free < plan.target_needed:
        raise MigrationError("Insufficient destination phone storage.")
    return plan


def destination_layout(adb, target, folders, layout, checkpoint, paths=None):
    """Allocate fresh directories; never reuse an existing migration folder."""
    if layout not in ("staged", "media"):
        raise MigrationError("Invalid destination layout.")
    token = "Migration-" + uuid.uuid4().hex[:12]
    paths = {} if paths is None else paths
    if layout == "staged":
        checkpoint()
        base = "/sdcard/Download/" + token
        adb.shell(target, "mkdir", "-p", "/sdcard/Download")
        adb.shell(target, "mkdir", base)
        for folder in folders:
            paths[folder] = base + "/" + folder
    else:
        for folder in folders:
            checkpoint()
            if folder not in FOLDERS:
                raise MigrationError(
                    "The folder-copy modes only work with the standard folders (Camera, Music…)."
                )
            parent = "/sdcard/" + folder
            base = parent + "/" + token
            adb.shell(target, "mkdir", "-p", parent)
            # mkdir without -p fails on collision; no existing directory is reused.
            adb.shell(target, "mkdir", base)
            paths[folder] = base + "/" + folder
    return paths


def execute(
    adb,
    plan,
    report=lambda s: None,
    stop=lambda: False,
    progress=lambda n, t: None,
    layout="staged",
    backup_only=False,
):
    source, target = plan.source.serial, plan.target.serial
    if not set(plan.folders) <= set(FOLDERS):
        raise MigrationError("The folder-copy modes only work with the standard folders (Camera, Music…).")

    def checkpoint():
        if stop():
            raise MigrationError(
                "Stopped between operations. Existing backup and any copied files are retained."
            )
        adb.require(source)
        adb.require(target)

    a, b = adb.require_pair(source, target)
    if (a.manufacturer, a.model, b.manufacturer, b.model) != (
        plan.source.manufacturer,
        plan.source.model,
        plan.target.manufacturer,
        plan.target.model,
    ):
        raise MigrationError("Device identity changed after preflight.")
    if shutil.disk_usage(plan.parent).free < plan.host_needed or adb.free(target) < plan.target_needed:
        raise MigrationError("Free space changed; run preflight again.")
    root = plan.parent / ("Android-migration-" + uuid.uuid4().hex[:12])
    root.mkdir(mode=0o700)
    data = root / "files"
    data.mkdir(mode=0o700)
    report(f"Backup: {root}")
    progress(0, 3 * max(plan.size, 1))
    copied = 0
    remote = None
    destinations = {}
    verified = []
    try:
        checkpoint()
        save_json(
            root / "inventory.json", {"source": source, "model": a.model, "packages": adb.inventory(source)}
        )
        for i, f in enumerate(plan.folders, 1):
            checkpoint()
            report(f"Backup {i}/{len(plan.folders)}: {f}")
            adb.run("pull", "-a", "/sdcard/" + f, str(data / f), serial=source, timeout=None)
            if not (data / f).is_dir():
                raise MigrationError(f"Backup folder {f} missing after pull.")
            copied += sum(x.stat().st_size for x in (data / f).rglob("*") if x.is_file())
            progress(copied, 3 * max(plan.size, copied, 1))
        report("Hashing local backup…")
        hashes = tree_hash(data)
        save_json(
            root / "manifest.json",
            {
                "format": 1,
                "source": source,
                "folders": list(plan.folders),
                "absent": list(plan.missing),
                "files": hashes,
            },
        )
        actual = sum(x["bytes"] for x in hashes.values())
        largest = max(
            (sum(x["bytes"] for k, x in hashes.items() if k.startswith(f + "/")) for f in plan.folders),
            default=0,
        )
        checkpoint()
        done = actual
        progress(done, 3 * max(actual, 1))
        if not hashes:
            raise MigrationError("Selected folders contain no files; backup retained.")
        if adb.free(target) < actual + 16 * 1024**2 or shutil.disk_usage(root).free < largest + 16 * 1024**2:
            raise MigrationError("Insufficient free space after actual backup; no phone files written.")
        if backup_only:
            result = {
                "status": "backup ready",
                "backup": str(root),
                "files": len(hashes),
                "bytes": actual,
                "destination": None,
            }
            save_json(root / "result.json", result)
            report("Local backup ready; no destination files written.")
            return result
        destination_layout(adb, target, plan.folders, layout, checkpoint, destinations)
        remote = (
            next(iter(destinations.values())).rsplit("/", 1)[0]
            if layout == "staged"
            else "Standard Android folders"
        )
        save_json(
            root / "result.json",
            {
                "status": "incomplete",
                "destination": remote,
                "destinations": destinations,
                "verified_folders": verified,
            },
        )
        for i, f in enumerate(plan.folders, 1):
            checkpoint()
            report(f"Copy {i}/{len(plan.folders)}: {f}")
            adb.run(
                "push", str(data / f), destinations[f].rsplit("/", 1)[0] + "/", serial=target, timeout=None
            )
            n = sum(x["bytes"] for k, x in hashes.items() if k.startswith(f + "/"))
            done += n
            progress(done, 3 * actual)
            checkpoint()
            report(f"Verify {i}/{len(plan.folders)}: {f} (read back + SHA-256)")
            with tempfile.TemporaryDirectory(prefix="verify-", dir=root) as tmp:
                local = Path(tmp) / f
                adb.run("pull", destinations[f], str(local), serial=target, timeout=None)
                expected = {k[len(f) + 1 :]: v for k, v in hashes.items() if k.startswith(f + "/")}
                if tree_hash(local) != expected:
                    raise MigrationError(f"Verification failed for {f}.")
            done += n
            verified.append(f)
            progress(done, 3 * actual)
            save_json(
                root / "result.json",
                {
                    "status": "incomplete",
                    "destination": remote,
                    "destinations": destinations,
                    "verified_folders": verified,
                },
            )
        result = {
            "status": "verified",
            "backup": str(root),
            "destination": remote,
            "files": len(hashes),
            "bytes": actual,
            "missing": list(plan.missing),
            "destinations": destinations,
            "verified_folders": verified,
        }
        save_json(root / "result.json", result)
        report(f"Verified {len(hashes)} files. Destination: {remote}")
        for f, path in destinations.items():
            report(f"{f}: {path}")
        return result
    except Exception as e:
        save_json(
            root / "result.json",
            {
                "status": "incomplete",
                "error": str(e),
                "destination": remote,
                "destinations": destinations,
                "verified_folders": verified,
            },
        )
        raise MigrationError(
            f'{e}\nBackup retained: {root}\nDestination: {remote or "No destination folder created"}'
        ) from e


def default_pair(devices):
    ready = [d for d in devices if d.ready]
    samsung = [d for d in ready if "samsung" in d.manufacturer.lower()]
    fairphone = [d for d in ready if "fairphone" in (d.manufacturer + " " + d.model).lower()]
    return (samsung[0].serial, fairphone[0].serial) if len(samsung) == len(fairphone) == 1 else ("", "")
