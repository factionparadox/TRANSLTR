# SPDX-License-Identifier: GPL-3.0-or-later
"""Byte-offset resumable restore of a fully verified host backup."""

import fcntl
import hashlib
import json
import re
import time
import uuid
from pathlib import Path, PurePosixPath

from chunks import (
    CHUNK,
    MARGIN,
    explain,
    finalise_script,
    put_small_script,
    remote_hash,
    status_script,
    transfer_partial,
    q,
)
from engine import FOLDERS, MigrationError
from extensions import inspect_backup
from migrate import save_json

ID = re.compile(r"[0-9a-f]{12}\Z")
SPACE_CHECK = 1024**3  # re-check destination free space after this many bytes
JOURNAL_INTERVAL = 5.0  # seconds between journal saves


def manifest_digest(root):
    return hashlib.sha256((root / "manifest.json").read_bytes()).hexdigest()


def safe_relative(name):
    p = PurePosixPath(name)
    if (
        p.is_absolute()
        or str(p) != name
        or len(p.parts) < 2
        or p.parts[0] not in FOLDERS
        or any(x in (".", "..") for x in p.parts)
        or any(ord(c) < 32 or ord(c) == 127 for c in name)
    ):
        raise MigrationError("Unsupported backup path: " + repr(name))
    return p


def exists(adb, target, path):
    p = q(path)
    value = adb.raw(
        target,
        f"if [ -L {p} ]; then echo UNSAFE; elif [ -f {p} ]; then echo FILE; "
        f"elif [ -e {p} ]; then echo OTHER; else echo ABSENT; fi",
    )
    if value not in ("FILE", "ABSENT"):
        raise MigrationError("Unexpected destination object: " + path)
    return value == "FILE"


def resume_restore(
    adb,
    target,
    root,
    session=None,
    report=lambda s: None,
    progress=lambda n, t: None,
    stop=lambda: False,
    telemetry=lambda x: None,
    on_created=lambda p: None,
):
    # Host-side exclusive lock serializes restores of the same backup.
    root = Path(root).resolve()
    with (root / ".restore.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as e:
            raise MigrationError("Another restore is using this backup.") from e
        return _resume_restore(adb, target, root, session, report, progress, stop, telemetry, on_created)


def _resume_restore(adb, target, root, session, report, progress, stop, telemetry, on_created):
    report("Checking the local backup before writing to the destination…")
    root, m = inspect_backup(root)
    paths = {k: safe_relative(k) for k in m["files"]}
    mtimes = m.get("mtimes") or {}
    signature = manifest_digest(root)
    rows = [d for d in adb.discover() if d.serial == target and d.ready]
    if target == m["source"]:
        raise MigrationError("Choose a destination different from the original source.")
    if len(rows) != 1:
        raise MigrationError("Destination phone is not uniquely connected, authorised and ready.")
    identity = [rows[0].manufacturer, rows[0].model]
    resumed = bool(session)
    if session:
        session = Path(session).resolve()
        if session.parent != root or not re.fullmatch(r"resume-[0-9a-f]{12}\.json", session.name):
            raise MigrationError("Select a resume journal inside the chosen backup.")
        token = session.stem.removeprefix("resume-")
        state = json.loads(session.read_text())
        if (
            state.get("format") != 1
            or state.get("target") != target
            or state.get("identity") != identity
            or state.get("manifest_sha256") != signature
            or state.get("id") != token
        ):
            raise MigrationError("Resume journal does not match the backup or destination.")
    else:
        token = uuid.uuid4().hex[:12]
        session = root / ("resume-" + token + ".json")
        state = {
            "format": 1,
            "id": token,
            "target": target,
            "identity": identity,
            "manifest_sha256": signature,
            "status": "incomplete",
            "verified": [],
        }
        # Fresh folders are created before any file is written; mkdir without
        # -p fails if the folder already exists, so nothing is ever reused.
        adb.require(target, fresh=True)
        script = "; ".join(
            f"mkdir -p {q('/sdcard/' + f)} && mkdir {q('/sdcard/' + f + '/Migration-' + token)}"
            for f in m["folders"]
        )
        try:
            adb.raw(target, script)
        except MigrationError as e:
            raise MigrationError("Could not create new import folders: " + str(e)) from e
        save_json(session, state)
    on_created(session)
    if not ID.fullmatch(token):
        raise MigrationError("Invalid resume identifier.")

    total = sum(v["bytes"] for v in m["files"].values())
    done = newly = skipped = transmitted = 0
    since_space = 0
    start = last_save = time.monotonic()
    verified = []

    def check():
        if stop():
            raise MigrationError("Stopped; resume using the saved journal.")
        adb.require(target)

    def ensure_space(needed):
        if adb.free(target) < needed + MARGIN:
            raise MigrationError("Insufficient destination space for the remaining files.")

    already = sum(m["files"][k]["bytes"] for k in set(state.get("verified") or []) if k in m["files"])
    try:
        progress(0, max(total, 1))
        state["verified"] = verified
        state["status"] = "incomplete"
        save_json(session, state)
        ensure_space(total - already)
        for key, p in paths.items():
            check()
            info = m["files"][key]
            mtime = mtimes.get(key)
            local = root / "files" / key
            final = "/sdcard/" + p.parts[0] + "/Migration-" + token + "/" + str(PurePosixPath(*p.parts[1:]))
            # Deterministic hidden name tied to this session and relative path.
            temp = (
                final.rsplit("/", 1)[0]
                + "/.migration-"
                + hashlib.sha256((token + "\0" + key).encode()).hexdigest()
                + ".part"
            )

            def update(offset, delta):
                nonlocal transmitted
                transmitted += delta
                rate = transmitted / max(time.monotonic() - start, 0.001)
                progress(done + offset, max(total, 1))
                telemetry(
                    {
                        "file": key,
                        "file_bytes": offset,
                        "file_total": info["bytes"],
                        "bytes": done + offset,
                        "total": total,
                        "rate": rate,
                        "eta": (total - done - offset) / rate if rate else None,
                        "phase": "copying (not yet verified)",
                    }
                )

            state_now = "NONE"
            if resumed:
                state_now = _status(adb, target, final, temp)
            if state_now == "FINAL":
                if remote_hash(adb, target, final) != info["sha256"]:
                    raise MigrationError("Existing file conflicts; not overwritten: " + final)
                skipped += 1
            elif state_now == "NONE" and info["bytes"] <= CHUNK:
                report("Copying " + key)
                _put_small(adb, target, local, temp, final, info, mtime)
                transmitted += info["bytes"]
                newly += 1
            else:
                offset = 0 if state_now == "NONE" else int(state_now.split()[1])
                report("Copying " + key)
                adb.raw(target, f"mkdir -p {q(final.rsplit('/', 1)[0])}")
                transfer_partial(adb, target, local, temp, info, check, update, offset=offset)
                _finalise(adb, target, temp, final, info, mtime)
                newly += 1
            verified.append(key)
            done += info["bytes"]
            since_space += info["bytes"]
            progress(done, max(total, 1))
            if since_space >= SPACE_CHECK:
                ensure_space(total - done)
                since_space = 0
            if time.monotonic() - last_save >= JOURNAL_INTERVAL:
                save_json(session, state)
                last_save = time.monotonic()
                rate = transmitted / max(time.monotonic() - start, 0.001)
                eta = (total - done) / rate if rate else 0
                report(
                    f"{len(verified)}/{len(paths)} verified; {rate / 1024**2:.2f} MiB/s; "
                    f"about {eta / 60:.0f} min remaining."
                )
        state.update(status="verified", files=len(verified), newly_copied=newly, reused=skipped)
        state.pop("error", None)
        save_json(session, state)
        return {
            "files": len(verified),
            "destination": "Standard folders / Migration-" + token,
            "backup": str(root),
            "journal": str(session),
            "reused": skipped,
            "newly_copied": newly,
        }
    except Exception as e:
        state.update(status="incomplete", error=str(e))
        save_json(session, state)
        raise MigrationError(
            f"{e}\nResume journal: {session}\nPartial .part files are retained; original backup unchanged."
        ) from e


def _status(adb, target, final, temp):
    try:
        value = adb.raw(target, status_script(final, temp))
    except MigrationError as e:
        if getattr(e, "code", None) == 81:
            raise MigrationError("Unexpected destination object: " + final) from e
        raise
    if value in ("FINAL", "NONE") or re.fullmatch(r"PART [0-9]+", value):
        return value
    raise MigrationError("Unexpected destination status: " + final)


def _put_small(adb, target, local, temp, final, info, mtime):
    data = local.read_bytes()
    if len(data) != info["bytes"]:
        raise MigrationError("Local backup changed: " + str(local))
    try:
        out = adb.binary_input(
            target, put_small_script(temp, final, info["bytes"], info["sha256"], mtime), data
        )
    except MigrationError as e:
        raise MigrationError(explain(e) + ": " + final, getattr(e, "code", None)) from e
    if out != "DONE":
        raise MigrationError("Final file could not be verified: " + final)


def _finalise(adb, target, temp, final, info, mtime):
    try:
        out = adb.raw(
            target, finalise_script(temp, final, info["bytes"], info["sha256"], mtime), timeout=None
        )
    except MigrationError as e:
        raise MigrationError(explain(e) + "; retained: " + temp, getattr(e, "code", None)) from e
    if out != "DONE":
        raise MigrationError("Final file could not be verified: " + final)
