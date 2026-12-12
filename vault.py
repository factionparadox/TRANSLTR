# SPDX-License-Identifier: GPL-3.0-or-later
"""Mount an encrypted workspace using the external, upstream gocryptfs implementation."""

import json, os, re, shutil, stat, subprocess, tempfile
from pathlib import Path


class VaultError(RuntimeError):
    pass


def mount_entry(path, text=None):
    if text is None:
        text = Path("/proc/self/mountinfo").read_text()

    def decode(s):
        return re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), s)

    for line in text.splitlines():
        left, sep, right = line.partition(" - ")
        a, b = left.split(), right.split()
        if sep and len(a) > 5 and len(b) > 1 and decode(a[4]) == str(path):
            return a[0], b[0], decode(b[1])
    return None


class Vault:
    def __init__(self, cipher):
        self.cipher = Path(cipher).expanduser().resolve()
        self.runtime = None
        self.mount = None
        self.data = None
        self.entry = None
        self.pin = None

    def _run(self, args, password=None):
        # Passphrase via anonymous stdin pipe, never an argument, env var or disk file.
        try:
            result = subprocess.run(
                args,
                input=None if password is None else password.encode("utf-8") + b"\n",
                stdin=subprocess.DEVNULL if password is None else None,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=120,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as e:
            raise VaultError(
                "Vault command unavailable or timed out; inspect mount state before retrying."
            ) from e
        if result.returncode:
            raise VaultError(
                f"Vault command failed (exit {result.returncode}). Check passphrase, permissions, FUSE and free space. No plaintext fallback."
            )

    def open(self, password, create=False):
        if os.geteuid() == 0:
            raise VaultError("Run as your desktop user, not root.")
        if self.mount is not None:
            raise VaultError("Vault already has a mount session.")
        tool = shutil.which("gocryptfs")
        self.unmount_tool = shutil.which("fusermount3") or shutil.which("fusermount")
        if not tool or not self.unmount_tool or not Path("/dev/fuse").exists():
            raise VaultError(
                "Install gocryptfs and FUSE; /dev/fuse must be available. No plaintext fallback."
            )
        if not password or any(c in password for c in "\r\n\x00"):
            raise VaultError("Enter a nonempty, single-line passphrase.")
        if create:
            if len(password) < 12:
                raise VaultError(
                    "Use a passphrase of at least 12 characters; several random words are better."
                )
            if not self.cipher.exists():
                self.cipher.mkdir(mode=0o700)
            if not self.cipher.is_dir() or any(self.cipher.iterdir()):
                raise VaultError("New vault requires an empty directory.")
        if (
            not self.cipher.is_dir()
            or self.cipher.stat().st_uid != os.getuid()
            or stat.S_IMODE(self.cipher.stat().st_mode) & 0o077
        ):
            raise VaultError(
                "Vault directory must be owned by you and have mode 0700 (no group/other access)."
            )
        config = self.cipher / "gocryptfs.conf"
        if create:
            self._run([tool, "-init", "-passfile", "/dev/stdin", str(self.cipher)], password)
        if config.is_symlink() or not config.is_file():
            raise VaultError("No regular gocryptfs.conf found.")
        try:
            flags = set(json.loads(config.read_text())["FeatureFlags"])
        except (ValueError, KeyError, TypeError) as e:
            raise VaultError("Invalid vault config.") from e
        if "PlaintextNames" in flags or not {"DirIV", "EMENames"} <= flags:
            raise VaultError("Vault must use encrypted filenames and directory IVs.")
        self.runtime = Path(tempfile.mkdtemp(prefix="android-migration-vault-"))
        self.mount = self.runtime / "view"
        self.mount.mkdir(mode=0o700)
        try:
            self._run(
                [tool, "-noexec", "-passfile", "/dev/stdin", str(self.cipher), str(self.mount)], password
            )
            self.entry = mount_entry(self.mount)
            if not self.entry or self.entry[1] != "fuse.gocryptfs":
                raise VaultError("Expected gocryptfs mount was not verified.")
            self.data = self.mount / "migration-data"
            if self.data.is_symlink():
                raise VaultError("Unsafe workspace link.")
            self.data.mkdir(mode=0o700, exist_ok=True)
            self.guard(self.data)
            # An open directory descriptor makes ordinary unmount attempts busy.
            self.pin = os.open(self.data, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
        except Exception:
            self.close()
            raise
        return self.data

    def guard(self, path):
        if not self.entry or mount_entry(self.mount) != self.entry:
            raise VaultError("Encrypted vault is not mounted; operation refused.")
        path = Path(path).resolve(strict=True)
        if not path.is_relative_to(self.data) or path.stat().st_dev != self.mount.stat().st_dev:
            raise VaultError("Select a path inside the current encrypted vault.")
        return str(path)

    def close(self):
        if self.mount is None:
            return
        entry = mount_entry(self.mount)
        if entry:
            if entry[1] != "fuse.gocryptfs" or (self.entry and entry != self.entry):
                raise VaultError("Unexpected filesystem at vault mount; refusing to unmount it.")
            if self.pin is not None:
                os.close(self.pin)
                self.pin = None
            try:
                self._run([self.unmount_tool, "-u", str(self.mount)])
            except VaultError:
                if self.data and mount_entry(self.mount) == self.entry:
                    self.pin = os.open(self.data, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
                raise
            if mount_entry(self.mount):
                raise VaultError("Vault still mounted; close programs using it and retry.")
        if self.pin is not None:
            os.close(self.pin)
            self.pin = None
        # Never recursively remove a mount or unexpected data.
        try:
            self.mount.rmdir()
            self.runtime.rmdir()
        except OSError as e:
            raise VaultError(
                "Vault unmounted, but temporary mount directory is not empty; inspect it manually."
            ) from e
        self.mount = self.runtime = self.data = self.entry = None
