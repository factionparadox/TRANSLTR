#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Check both real phones before a migration, without risking any data.

Default: read-only discovery and a check that each phone's shell has the
commands TRANSLTR relies on.

--exercise: also rehearse a transfer. On the source it only reads one existing
file (its name and contents are never printed). On the destination it writes a
synthetic test file into one new folder, stops half-way on purpose, resumes,
and checks that the file's date can be restored. Your own data is not used on
the destination, and nothing is written to the source.
"""

import argparse
import hashlib
import json
import shlex
import sys
import tempfile
import uuid
from pathlib import Path, PurePosixPath

from chunks import (
    CHUNK,
    check_tools,
    explain,
    finalise_script,
    remote_hash,
    remote_prefix_hash,
    transfer_partial,
    q,
)
from engine import USBADB, MigrationError, default_pair
from personal import query
import texts
from source_backup import index, list_files, pull_many, read_range

NAME = "transltr-hardware-fixture.bin"
# Every byte value, NUL and CR/LF; more than two chunks and a non-aligned tail.
FIXTURE = bytes(range(256)) * ((2 * CHUNK) // 256) + bytes(range(37))
SHA = hashlib.sha256(FIXTURE).hexdigest()
MTIME = 1500000000


def confirm(question):
    """A single y/n keypress; anything else counts as no."""
    print(question + " [y/N] ", end="", flush=True)
    if not sys.stdin.isatty():
        answer = sys.stdin.read(1)
    else:
        import termios
        import tty

        fd = sys.stdin.fileno()
        old = termios.tcgetattr(fd)
        try:
            tty.setcbreak(fd)
            answer = sys.stdin.read(1)
        finally:
            termios.tcsetattr(fd, termios.TCSADRAIN, old)
    print(answer if answer.isprintable() else "")
    return answer.lower() == "y"


def probe(adb):
    devices = adb.discover()
    print(
        json.dumps(
            [
                {
                    "manufacturer": d.manufacturer,
                    "model": d.model,
                    "android": d.android,
                    "state": d.state,
                    "transport": d.transport,
                    "detail": d.detail,
                }
                for d in devices
            ],
            indent=2,
        )
    )
    source, target = default_pair(devices)
    if not source or not target:
        raise MigrationError("Expected one ready Samsung and one ready Fairphone; nothing was written.")
    adb.require_pair(source, target)
    for serial in (source, target):
        check_tools(adb, serial)
    print("PASS: both phones are ready over USB and their shells have every command TRANSLTR uses.")
    return source, target


def check_personal(adb, source):
    """Read-only: can the old phone's contacts, calls, calendars and messages be read?"""
    for name, uri, col in (
        ("Contacts", "content://com.android.contacts/raw_contacts", "_id"),
        ("Call history", "content://call_log/calls", "date"),
        ("Calendars", "content://com.android.calendar/events", "dtstart"),
        ("Text messages", "content://sms", "date"),
    ):
        try:
            rows = query(adb, source, uri, [col])
            print(f"PASS: {name} can be read ({len(rows)} found).")
        except MigrationError as e:
            print(f"BLOCKED: {name} can't be read over USB here ({str(e).splitlines()[0][:120]}).")


def exercise_source(adb, source):
    """Read one real file in ranges and in a batch; compare hashes. Read-only."""
    names = []
    for folder in ("DCIM", "Download", "Pictures", "Music", "Documents"):
        if adb.folder_size(source, folder) is not None:
            names += list_files(adb, source, [folder])
    if not names:
        raise MigrationError("No files found on the source to test reading with.")
    records = {}
    big, small = None, []
    # Hash only as many files as needed to find one large and a few small ones.
    for i in range(0, min(len(names), 128), 16):
        records.update(index(adb, source, names[i : i + 16]))
        big = next((n for n, r in records.items() if r["bytes"] > CHUNK + 3), None)
        small = [n for n, r in records.items() if r["bytes"] <= 64 * 1024][:8]
        if big and small:
            break
    if big:
        info = records[big]
        path = "/sdcard/" + big
        first = read_range(adb, source, path, 0, CHUNK)
        second = read_range(adb, source, path, CHUNK, min(CHUNK, info["bytes"] - CHUNK))
        if hashlib.sha256(first + second[:3]).hexdigest() != remote_prefix_hash(adb, source, path, CHUNK + 3):
            raise MigrationError("A ranged read and the phone's own prefix hash disagree.")
        if info["bytes"] <= 2 * CHUNK and hashlib.sha256(first + second).hexdigest() != info["sha256"]:
            raise MigrationError("Ranged reads from the source did not match its hash.")
        print(f"PASS: ranged reads of a {info['bytes'] / 1024**2:.1f} MiB source file.")
    if small:
        with tempfile.TemporaryDirectory(prefix="transltr-hardware-") as tmp:
            pull_many(adb, source, small, records, Path(tmp))
            for n in small:
                if (
                    hashlib.sha256((Path(tmp) / PurePosixPath(n).name).read_bytes()).hexdigest()
                    != records[n]["sha256"]
                ):
                    raise MigrationError("A batched pull from the source did not match the phone's own hash.")
        print(f"PASS: one batched pull of {len(small)} small source files.")
    print(f"PASS: indexed {len(records)} source files (sizes, dates and SHA-256 on the phone).")


def exercise_target(adb, target):
    folder = "/sdcard/Download/TRANSLTR-hardware-test-" + uuid.uuid4().hex[:12]
    print(f"This creates one new folder on the destination, {folder}, with a synthetic test file in it.")
    if not confirm("Continue?"):
        raise MigrationError("Cancelled before any destination writes.")
    adb.raw(target, f"mkdir -p /sdcard/Download && mkdir {q(folder)}")
    part, final = folder + "/." + NAME + ".part", folder + "/" + NAME
    info = {"bytes": len(FIXTURE), "sha256": SHA}
    with tempfile.TemporaryDirectory(prefix="transltr-hardware-") as tmp:
        local = Path(tmp) / NAME
        local.write_bytes(FIXTURE)

        class IntentionalStop(Exception):
            pass

        def pause(offset, delta):
            if offset >= CHUNK:
                raise IntentionalStop()

        try:
            transfer_partial(adb, target, local, part, info, lambda: None, pause)
            raise MigrationError("Expected intentional stop did not occur.")
        except IntentionalStop:
            pass
        print("PASS: intentional stop left a 4 MiB partial file.")
        offsets = []
        transfer_partial(
            adb, target, local, part, info, lambda: None, lambda n, d: offsets.append((n, d)), offset=CHUNK
        )
        if not offsets or offsets[0] != (CHUNK, 0):
            raise MigrationError("Resume did not start from the verified offset.")
    try:
        out = adb.raw(target, finalise_script(part, final, len(FIXTURE), SHA, MTIME), timeout=None)
    except MigrationError as e:
        raise MigrationError("Publishing the test file failed: " + explain(e)) from e
    if out != "DONE" or remote_hash(adb, target, final) != SHA:
        raise MigrationError("Final hash mismatch.")
    print("PASS: resumed from the verified offset; the final file's SHA-256 matches.")
    when = adb.raw(target, "stat -c %Y " + shlex.quote(final))
    if when.strip() == str(MTIME):
        print("PASS: file dates can be restored on the destination.")
    else:
        print(
            "WARNING: this phone did not accept the restored file date. Files will copy correctly, "
            "but may show today's date in some apps."
        )
    print("Test folder kept so you can look at it:", folder)


def exercise_messages(adb, target):
    print(
        "TRANSLTR's helper app adds contacts, calls, calendars and texts on the new phone; for texts it must be "
        "the SMS app for a moment. This installs it, "
        "makes it the SMS app, adds one test message and deletes it straight away, then puts your SMS app back "
        "and uninstalls the helper."
    )
    if not confirm("Continue?"):
        print("SKIPPED: message helper rehearsal.")
        return
    old = texts.role_holder(adb, target)
    print(f"Your SMS app now: {old or 'none set'}")
    with texts.Helper(adb, target, print) as h:
        print(
            f"Android says the SMS app is {h.info.get('default')}; write permission {h.info.get('write_sms')}."
        )
        h.probe()
        h.add("empty.jsonl", b"")
        print("PASS: the helper added a test message, deleted it, and can read files TRANSLTR gives it.")
    if texts.role_holder(adb, target) != old:
        raise MigrationError("The SMS app wasn't put back. Set it in Settings → Apps → Default apps.")
    print(f"PASS: {old or 'the original setting'} is the SMS app again and the helper is uninstalled.")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--exercise", action="store_true", help="also rehearse a transfer (see above)")
    p.add_argument("--adb", default="adb", help=argparse.SUPPRESS)
    a = p.parse_args()
    try:
        adb = USBADB(a.adb)
        source, target = probe(adb)
        if texts.recover(adb, target, print):
            print("PASS: tidied up after an earlier message copy that was cut short.")
        check_personal(adb, source)
        if a.exercise:
            exercise_source(adb, source)
            exercise_target(adb, target)
            exercise_messages(adb, target)
        return 0
    except (MigrationError, OSError, EOFError) as e:
        print("NOT PASSED:", e)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
