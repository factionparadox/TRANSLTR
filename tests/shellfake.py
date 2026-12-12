# SPDX-License-Identifier: GPL-3.0-or-later
"""A test double whose phone shell commands really run (mksh + toybox).

Connection state, free space and pull/push stay simulated in Python, as in
the other fakes, so tests can unplug phones and fill storage at will. But the
scripts TRANSLTR sends are executed by the fake phones in tests/fakephone, so
their quoting, exit codes and file handling are tested for real.
"""

import re
import shlex
import unittest
from pathlib import Path

from engine import MigrationError, USBADB
from fakephone import FakePhones, available
from test_structured import ExportFake

needs_shell = unittest.skipUnless(available(), "needs mksh, toybox and unshare")
DD = re.compile(r"dd if=(\S+|'[^']*') bs=\d+ skip=(\d+) count=(\d+)")


class ShellFake(ExportFake):
    def __init__(self, root):
        super().__init__(root)
        self.phones = FakePhones(root)
        self.phones.add("S24", "Samsung", "Galaxy S24", "e1s")
        self.phones.add("FP6", "Fairphone", "Fairphone 6+", "FP6")
        self.real = USBADB(str(self.phones.adb))
        self.real.require = lambda *a, **k: None  # connection is simulated by this fake
        self.pushes = 0
        self.sent = []  # bytes per data-carrying command to the destination
        self.reads = []  # (path, offset, length) of ranged source reads
        self.fail_second = False  # cut the second upload half-way
        self.fail_at = None  # fail this numbered source read

    def require(self, s, fresh=False):
        super().require(s)

    def _fail(self, exc):
        raise MigrationError(f"Simulated {exc} disconnect", 255)

    def raw(self, s, script, timeout=12):
        self.require(s)
        if re.search(r"\b(mkdir|mv|touch)\b", script):
            self.writes.append((s, script))
        return self.real.raw(s, script, timeout=timeout)

    def shell(self, s, *args, **kwargs):
        if args[0] in ("find", "stat"):
            return super().shell(s, *args, **kwargs)
        self.require(s)
        self.writes.append((s, *args))
        return self.real.shell(s, *args)

    def script(self, s, text, timeout=600):
        self.require(s)
        return self.real.script(s, text, timeout)

    def run(self, *args, serial=None, timeout=12):
        if args[0] not in ("pull", "push"):
            return super().run(*args, serial=serial, timeout=timeout)
        self.require(serial)
        if args[0] == "pull":
            self.reads.append(("pull", 0, len(args) - 2))
            if self.fail_at == len(self.reads):
                self._cut(serial, args, timeout)
            return self.real.run(*args, serial=serial, timeout=timeout)
        self.writes.append((serial, *args))
        self.pushes += 1
        files = [Path(a) for a in args[1:-1]]
        size = sum(f.stat().st_size for f in files)
        if self.fail_second and self.pushes == 2:
            self.sent.append(size // 2)
            self._cut(serial, args, timeout)
        self.sent.append(size)
        out = self.real.run(*args, serial=serial, timeout=timeout)
        if self.corrupt:
            folder = self.path(serial, args[-1].rstrip("/"))
            for f in files:
                (folder / f.name).write_bytes(b"bad")
        return out

    def _cut(self, serial, args, timeout):
        """Pull the cable half-way through a batched pull or push, then plug it back in."""
        self.phones.set(serial, fail_at=self.phones.get(serial)["calls"] + 1, fail_mode="midway")
        try:
            self.real.run(*args, serial=serial, timeout=timeout)
        except MigrationError:
            pass
        self.phones.set(serial, connected=True, return_after=None)
        self._fail("cable")

    def binary_output(self, s, script, timeout=90):
        self.require(s)
        m = DD.search(script)
        if m or " cat " in script:
            if m:
                self.reads.append((shlex.split(m[1])[0], int(m[2]), int(m[3])))
            else:
                self.reads.append(("batch", 0, 0))
            if self.fail_at == len(self.reads):
                self._fail("source USB")
        return self.real.binary_output(s, script, timeout)

    def binary_input(self, s, script, data, timeout=90):
        self.require(s)
        self.pushes += 1
        self.writes.append((s, script))
        if self.fail_second and self.pushes == 2:
            half = data[: max(1, len(data) // 2)]
            try:
                self.real.binary_input(s, script, half, timeout)
            except MigrationError:
                pass
            self.sent.append(len(half))
            self._fail("cable")
        self.sent.append(len(data))
        if self.corrupt:
            data = b"bad" + data[3:]
        return self.real.binary_input(s, script, data, timeout)
