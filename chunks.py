# SPDX-License-Identifier: GPL-3.0-or-later
"""Phone-side shell scripts and bounded binary transfers.

Every script here runs in Android's shell (mksh) with toybox tools. Paths are
always quoted with shlex.quote, and every script refuses symbolic links.
Exit codes are mapped to messages by `explain`.
"""

import hashlib
import re
import shlex
from pathlib import PurePosixPath

from engine import MigrationError

CHUNK = 4 * 1024 * 1024
BATCH_FILE = 64 * 1024**2  # files up to this size are copied in batches, not chunks
BATCH_COUNT = 64  # files per adb pull or push
BATCH_BYTES = 256 * 1024**2  # bytes per adb pull or push
MARGIN = 16 * 1024**2
HASH = re.compile(r"[0-9a-f]{64}")

EXIT = {
    81: "Unexpected link or object on the phone",
    82: "Could not create the destination folder",
    83: "Could not create a new file without overwriting",
    84: "Unexpected partial length",
    85: "Destination appeared during transfer; not overwritten",
    86: "Partial file already present",
    87: "Temporary file hash mismatch",
    88: "Could not move the verified file into place",
    89: "Final file could not be verified",
}


def explain(error):
    """Turn a phone script's exit status into a readable message."""
    return EXIT.get(getattr(error, "code", None), str(error).split("\n", 1)[0])


def batches(names, records, max_files=BATCH_COUNT, max_bytes=BATCH_BYTES):
    """Group files for one adb pull/push: bounded count and size, unique base names."""
    batch, size, seen = [], 0, set()
    for n in names:
        base = PurePosixPath(n).name
        if batch and (len(batch) >= max_files or size + records[n]["bytes"] > max_bytes or base in seen):
            yield batch
            batch, size, seen = [], 0, set()
        batch.append(n)
        size += records[n]["bytes"]
        seen.add(base)
    if batch:
        yield batch


def transfer_timeout(size):
    """Generous: two minutes plus 2 MiB/s, slower than any working USB link."""
    return 120 + size // (2 * 1024 * 1024)


def q(path):
    return shlex.quote(path)


def prefix_hash(local, length):
    h = hashlib.sha256()
    with local.open("rb") as f:
        remaining = length
        while remaining:
            block = f.read(min(remaining, CHUNK))
            if not block:
                raise MigrationError("Local backup shortened during verification.")
            h.update(block)
            remaining -= len(block)
    return h.hexdigest()


def status_script(final, temp):
    """Report FINAL, NONE or PART <size>; refuse links and odd objects."""
    f, t = q(final), q(temp)
    return (
        f"if [ -L {f} ] || [ -L {t} ]; then exit 81; fi; "
        f"if [ -e {f} ]; then [ -f {f} ] || exit 81; echo FINAL; "
        f"elif [ -e {t} ]; then [ -f {t} ] || exit 81; echo PART $(stat -c %s {t}); "
        f"else echo NONE; fi"
    )


def append_script(path, offset):
    """Append stdin to a partial file, but only if its length is exactly `offset`.

    Creates the file without clobbering when offset is 0, and prints the new
    length so a separate size check is not needed.
    """
    p = q(path)
    return (
        f"if [ -L {p} ]; then exit 81; fi; "
        f"if [ ! -e {p} ]; then [ {offset} -eq 0 ] || exit 84; "
        f"(set -C; : > {p}) || exit 83; fi; "
        f'[ -f {p} ] && [ "$(stat -c %s {p})" = {offset} ] || exit 84; '
        f"cat >> {p} || exit 84; stat -c %s {p}"
    )


def finalise_script(temp, final, size, sha256, mtime=None):
    """Check a completed temporary file, restore its date and publish it."""
    t, f = q(temp), q(final)
    touch = f"touch -d @{int(mtime)} {t} 2>/dev/null; " if mtime is not None else ""
    return (
        f"if [ -L {t} ] || [ -L {f} ]; then exit 81; fi; "
        f'[ -f {t} ] && [ "$(stat -c %s {t})" = {size} ] || exit 84; '
        f'h=$(sha256sum < {t}) && [ "${{h%% *}}" = {sha256} ] || exit 87; '
        f"{touch}"
        f"[ -e {f} ] && exit 85; "
        f"mv -n -T {t} {f} || exit 88; "
        f'[ -f {f} ] && [ ! -e {t} ] && [ "$(stat -c %s {f})" = {size} ] || exit 89; '
        f"echo DONE"
    )


def remote_hash(adb, serial, path):
    # stdin avoids filename escaping in sha256sum output.
    value = adb.raw(serial, "sha256sum < " + q(path), timeout=None)
    m = re.fullmatch(r"([a-fA-F0-9]{64})\s+-", value.strip())
    if not m:
        raise MigrationError("Unexpected remote SHA-256 response.")
    return m.group(1).lower()


def remote_prefix_hash(adb, serial, path, length):
    p = q(path)
    # pipefail ensures a failed dd cannot look like a successful hash of short input.
    cmd = (
        f"set -o pipefail || exit 80; [ ! -L {p} ] && [ -f {p} ] && "
        f"dd if={p} bs=4194304 count={length} iflag=count_bytes status=none | sha256sum"
    )
    result = adb.raw(serial, cmd, timeout=None)
    match = re.fullmatch(r"([a-fA-F0-9]{64})\s+-", result.strip())
    if not match:
        raise MigrationError("Unexpected prefix SHA-256 response.")
    return match[1].lower()


def transfer_partial(adb, target, local, temp, info, check, progress, offset=0, chunk_size=CHUNK):
    """Send `local` to `temp` in chunks, starting from a verified `offset`."""
    if not 0 < chunk_size <= CHUNK:
        raise ValueError("Invalid chunk size")
    size = info["bytes"]
    if offset:
        check()
        if offset > size or remote_prefix_hash(adb, target, temp, offset) != prefix_hash(local, offset):
            raise MigrationError("Partial file hash mismatch; retained without changes: " + temp)
    progress(offset, 0)
    with local.open("rb") as f:
        f.seek(offset)
        if size == 0:
            _append(adb, target, temp, 0, b"")
        while offset < size:
            check()
            data = f.read(min(chunk_size, size - offset))
            if not data:
                raise MigrationError("Local file shortened during transfer.")
            confirmed = _append(adb, target, temp, offset, data)
            if confirmed != offset + len(data):
                raise MigrationError("Unexpected partial length; retained: " + temp)
            offset = confirmed
            progress(offset, len(data))


def _append(adb, target, temp, offset, data):
    try:
        out = adb.binary_input(target, append_script(temp, offset), data)
    except MigrationError as e:
        raise MigrationError(explain(e) + "; retained: " + temp) from e
    if not out.isdecimal():
        raise MigrationError("Unexpected partial length; retained: " + temp)
    return int(out)


# Read-only: proves the shell features the transfer scripts use.
TOOLS = (
    "set -o pipefail || exit 71; "
    'x=$(dd if=/dev/zero bs=4194304 count=5 iflag=count_bytes status=none | wc -c) && [ "$x" -eq 5 ] || exit 72; '
    'x=$(dd if=/dev/zero bs=4194304 skip=3 count=2 iflag=skip_bytes,count_bytes status=none | wc -c) && [ "$x" -eq 2 ] || exit 72; '
    'h=$(echo x | sha256sum) && [ "${h%% *}" = 73cb3858a687a8494ca3323053016282f3dad39d42cf62ca4e79dda2aac7d9ac ] || exit 73; '
    "stat -c %s /sdcard >/dev/null || exit 74; "
    "find /sdcard -maxdepth 0 -print0 >/dev/null || exit 75; "
    "echo OK"
)
TOOL_ERRORS = {
    71: "set -o pipefail",
    72: "dd byte offsets",
    73: "sha256sum",
    74: "stat -c",
    75: "find -print0",
}


def check_tools(adb, serial):
    try:
        if adb.raw(serial, TOOLS) != "OK":
            raise MigrationError("unexpected reply")
    except MigrationError as e:
        missing = TOOL_ERRORS.get(getattr(e, "code", None), str(e).split("\n", 1)[0])
        raise MigrationError(f"{serial}: the phone's shell lacks a needed feature ({missing}).") from e
