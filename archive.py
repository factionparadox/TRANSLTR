# SPDX-License-Identifier: GPL-3.0-or-later
"""The TRANSCRIBR backup file: one encrypted file that grows.

Layout
------
    header line   "TRANSCRIBR 1\\n"
    header JSON   one line: how the password becomes a key (scrypt salt and costs)
    records       any number, each:
                      1 byte   kind: b"B" (a piece of a file) or b"S" (a snapshot)
                      4 bytes  length of what follows, big-endian
                      12 bytes nonce
                      n bytes  AES-256-GCM ciphertext, 16-byte tag included

The file is only ever appended to. A backup adds the pieces of every file it
hasn't stored before, then one snapshot record. The snapshot lists every item
in that backup and where its pieces are, including pieces written by earlier
backups, so unchanged files cost nothing and any snapshot can be restored on
its own. Files are identified by their SHA-256, so two copies of one photo are
stored once.

If a backup is cut short, its pieces sit after the last snapshot with nothing
pointing at them. The next backup finds the last complete snapshot, cuts the
file back to it, and carries on; earlier backups are never at risk.

Every record is authenticated: its kind and its position in the file are bound
into the encryption, so a record that is altered, swapped or moved fails to
open instead of yielding wrong data.
"""

import base64
import hashlib
import json
import os
import struct
import time
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from engine import MigrationError

MAGIC = b"TRANSCRIBR 1\n"
PIECE = 4 * 1024 * 1024  # files are stored in pieces of this size
HEAD = struct.Struct(">cI")  # record header: kind, length
NONCE = 12
# scrypt costs: about a quarter of a second and 128 MiB per password attempt.
SCRYPT = {"n": 2**17, "r": 8, "p": 1}
CHECK = b"TRANSCRIBR key check"


class WrongPassword(MigrationError):
    """The password doesn't open this backup file."""


def _key(password, salt, costs):
    """Stretch the password into the 32-byte file key."""
    return hashlib.scrypt(
        password.encode("utf-8"), salt=salt, n=costs["n"], r=costs["r"], p=costs["p"], maxmem=2**28, dklen=32
    )


class Archive:
    """An open backup file. Use `Archive.create` or `Archive.open`, and close it when done."""

    def __init__(self, path, handle, aes, end, snapshot_at):
        self.path = Path(path)
        self._f = handle
        self._aes = aes
        self._end = end  # where the next record goes (just after the last complete snapshot)
        self._latest = snapshot_at  # position of the newest snapshot record, or None
        self._known = {}  # sha256 -> {"size": n, "pieces": [positions]} for every file stored
        if snapshot_at is not None:
            self._known = dict(self.snapshot()["blobs"])

    # ------------------------------------------------------------ opening

    @classmethod
    def create(cls, path, password, costs=None):
        """Start a new, empty backup file. Refuses to overwrite anything."""
        if not password:
            raise MigrationError("Choose a password for the backup file.")
        costs = costs or SCRYPT
        salt = os.urandom(16)
        aes = AESGCM(_key(password, salt, costs))
        nonce = os.urandom(NONCE)
        header = {
            "kdf": "scrypt",
            **costs,
            "salt": base64.b64encode(salt).decode(),
            # Lets a wrong password be told apart from a damaged file straight away.
            "check": base64.b64encode(nonce + aes.encrypt(nonce, CHECK, MAGIC)).decode(),
        }
        try:
            # "x": fail rather than replace an existing file.
            f = open(path, "x+b")
        except FileExistsError:
            raise MigrationError(f"{path} already exists. Open it instead, or pick another name.") from None
        os.chmod(path, 0o600)
        f.write(MAGIC + json.dumps(header).encode() + b"\n")
        f.flush()
        os.fsync(f.fileno())
        return cls(path, f, aes, f.tell(), None)

    @classmethod
    def open(cls, path, password, write=False):
        """Open an existing backup file. With `write`, leftovers of a cut-short backup are removed."""
        try:
            f = open(path, "r+b" if write else "rb")
        except OSError as e:
            raise MigrationError(f"Can't open {path}: {e.strerror}") from None
        try:
            if f.readline() != MAGIC:
                raise MigrationError(f"{Path(path).name} isn't a TRANSCRIBR backup file.")
            try:
                header = json.loads(f.readline(4096))
                salt = base64.b64decode(header["salt"])
                check = base64.b64decode(header["check"])
                costs = {k: int(header[k]) for k in ("n", "r", "p")}
                if header.get("kdf") != "scrypt" or costs["n"] > 2**20 or costs["r"] > 16 or costs["p"] > 4:
                    raise ValueError
            except (ValueError, KeyError, TypeError):
                raise MigrationError(
                    f"{Path(path).name} is damaged at its very start and can't be opened."
                ) from None
            aes = AESGCM(_key(password, salt, costs))
            try:
                aes.decrypt(check[:NONCE], check[NONCE:], MAGIC)
            except InvalidTag:
                raise WrongPassword("That password doesn't open this backup file.") from None
            # Walk the records (headers only, so this is quick) to find the last
            # complete snapshot. Anything after it is an unfinished backup.
            start = f.tell()
            size = os.fstat(f.fileno()).st_size
            pos, latest, end = start, None, start
            while pos + HEAD.size <= size:
                f.seek(pos)
                kind, length = HEAD.unpack(f.read(HEAD.size))
                after = pos + HEAD.size + length
                if kind not in (b"B", b"S") or length < NONCE + 16 or after > size:
                    break
                if kind == b"S":
                    latest, end = pos, after
                pos = after
            if write and end < size:
                f.truncate(end)
            return cls(path, f, aes, end, latest)
        except BaseException:
            f.close()
            raise

    def close(self):
        self._f.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    # ------------------------------------------------------------ records

    def _write(self, kind, plain):
        """Append one encrypted record and return its position."""
        pos = self._end
        nonce = os.urandom(NONCE)
        # The kind and position are authenticated, so records can't be swapped about.
        sealed = nonce + self._aes.encrypt(nonce, plain, kind + struct.pack(">Q", pos))
        self._f.seek(pos)
        self._f.write(HEAD.pack(kind, len(sealed)) + sealed)
        self._end = pos + HEAD.size + len(sealed)
        return pos

    def _read(self, kind, pos):
        """Decrypt the record at `pos`, which must be of this kind."""
        self._f.seek(pos)
        head = self._f.read(HEAD.size)
        if len(head) != HEAD.size:
            raise MigrationError("The backup file is damaged (it ends early).")
        found, length = HEAD.unpack(head)
        sealed = self._f.read(length)
        try:
            if found != kind or len(sealed) != length:
                raise InvalidTag
            return self._aes.decrypt(sealed[:NONCE], sealed[NONCE:], kind + struct.pack(">Q", pos))
        except InvalidTag:
            raise MigrationError(f"The backup file is damaged at byte {pos}.") from None

    # ------------------------------------------------------------ storing

    def has(self, sha256):
        """Whether a file with this fingerprint is already stored."""
        return sha256 in self._known

    def add_file(self, path, sha256=None, tick=lambda n: None):
        """Store the file at `path` unless it is already stored. Returns (sha256, size).

        If `sha256` is given (the phone's own fingerprint of the file) the copy
        on disk must match it, so a file damaged on its way here is refused.
        """
        if sha256 and sha256 in self._known:
            return sha256, self._known[sha256]["size"]
        digest, pieces, size = hashlib.sha256(), [], 0
        start = self._end
        with open(path, "rb") as f:
            while True:
                data = f.read(PIECE)
                if not data:
                    break
                digest.update(data)
                pieces.append(self._write(b"B", data))
                size += len(data)
                tick(len(data))
        got = digest.hexdigest()
        if sha256 and got != sha256:
            self._end = start  # forget the pieces just written; they will be overwritten
            raise MigrationError(f"{Path(path).name} changed or was damaged while being backed up.")
        if got in self._known:
            self._end = start  # the same content was stored already under another name
        else:
            self._known[got] = {"size": size, "pieces": pieces}
        return got, size

    def add_bytes(self, data):
        """Store a small in-memory item (a list of contacts, say). Returns (sha256, size)."""
        got = hashlib.sha256(data).hexdigest()
        if got not in self._known:
            pieces = [self._write(b"B", data[i : i + PIECE]) for i in range(0, len(data), PIECE)]
            self._known[got] = {"size": len(data), "pieces": pieces}
        return got, len(data)

    def commit(self, contents):
        """Finish a backup: write its snapshot and make everything durable.

        `contents` is the snapshot's own description of what it holds (see
        transcribr.py). Only files it mentions are kept findable from it.
        """
        used = set(_fingerprints(contents))
        missing = used - set(self._known)
        if missing:
            raise MigrationError("Internal error: the snapshot mentions files that were never stored.")
        snap = {
            "format": 1,
            "time": int(time.time()),
            "previous": self._latest,
            "contents": contents,
            # Where each file's pieces are. Earlier snapshots keep their own copy of
            # this table, so each one can be restored without the others.
            "blobs": {h: self._known[h] for h in sorted(used)},
        }
        self._latest = self._write(b"S", json.dumps(snap, separators=(",", ":")).encode())
        self._f.truncate(self._end)  # drop anything left over from pieces that were given up on
        self._f.flush()
        os.fsync(self._f.fileno())
        # Later backups can reuse anything any snapshot still points at; start from this one.
        self._known = dict(snap["blobs"])
        return self._latest

    # ------------------------------------------------------------ reading

    def snapshot(self, at=None):
        """The snapshot at position `at` (default: the newest)."""
        at = self._latest if at is None else at
        if at is None:
            raise MigrationError("This backup file doesn't hold a backup yet.")
        return json.loads(self._read(b"S", at))

    def snapshots(self):
        """Every backup in the file, newest first: [(position, time, contents)]."""
        out, at = [], self._latest
        while at is not None:
            s = self.snapshot(at)
            out.append((at, s["time"], s["contents"]))
            at = s["previous"]
        return out

    def read_blob(self, snap, sha256):
        """Yield a stored file's bytes, piece by piece, checking them against its fingerprint."""
        entry = snap["blobs"].get(sha256)
        if entry is None:
            raise MigrationError("The backup doesn't hold that file.")
        digest, size = hashlib.sha256(), 0
        for pos in entry["pieces"]:
            data = self._read(b"B", pos)
            digest.update(data)
            size += len(data)
            yield data
        if digest.hexdigest() != sha256 or size != entry["size"]:
            raise MigrationError(
                "A file in the backup doesn't match its fingerprint; the backup file is damaged."
            )

    def extract(self, snap, sha256, dest, tick=lambda n: None):
        """Write a stored file out to `dest`."""
        dest = Path(dest)
        dest.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with open(dest, "wb") as f:
            for data in self.read_blob(snap, sha256):
                f.write(data)
                tick(len(data))

    def bytes_of(self, snap, sha256):
        """A small stored item, whole."""
        return b"".join(self.read_blob(snap, sha256))

    def verify(self, snap, tick=lambda done, total: None):
        """Read back every file in a snapshot and check it. Returns how many bytes were checked."""
        total = sum(b["size"] for b in snap["blobs"].values())
        done = 0
        for sha in snap["blobs"]:
            for data in self.read_blob(snap, sha):
                done += len(data)
                tick(done, total)
        return done


def _fingerprints(node):
    """Every "sha256" value anywhere inside a snapshot's contents."""
    if isinstance(node, dict):
        for k, v in node.items():
            if k == "sha256" and isinstance(v, str):
                yield v
            else:
                yield from _fingerprints(v)
    elif isinstance(node, list):
        for v in node:
            yield from _fingerprints(v)
