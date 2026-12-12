# SPDX-License-Identifier: GPL-3.0-or-later
"""Byte-offset resumable restore of a fully verified host backup."""

import fcntl
import hashlib
import json
import os
import re
import shutil
import time
import uuid
from pathlib import Path, PurePosixPath

from chunks import (
    BATCH_FILE,
    HASH,
    MARGIN,
    batches,
    explain,
    finalise_script,
    status_script,
    transfer_partial,
    transfer_timeout,
    q,
)
from engine import FOLDERS, MigrationError
from extensions import inspect_backup
from migrate import save_json

ID = re.compile(r"[0-9a-f]{12}\Z")
SPACE_CHECK = 1024**3  # re-check destination free space after this many bytes
JOURNAL_INTERVAL = 5.0  # seconds between journal saves
STATUS_BATCH = 128  # destination files checked per phone command when resuming
STAGE = ".transltr-stage"  # hidden folder in /sdcard that receives batched pushes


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


def legacy_path(token, key):
    """Where restores before 0.14 put files: a new Migration-<id> folder in each top folder."""
    p = PurePosixPath(key)
    return "/sdcard/" + p.parts[0] + "/Migration-" + token + "/" + str(PurePosixPath(*p.parts[1:]))


def temp_path(token, key, final):
    # Deterministic hidden name next to the final file, tied to this session and path.
    digest = hashlib.sha256((token + "\0" + key).encode()).hexdigest()
    return final.rsplit("/", 1)[0] + "/.transltr-" + digest + ".part"


def alternative(path, n):
    """photo.jpg -> photo (2).jpg"""
    p = PurePosixPath(path)
    return str(p.with_name(f"{p.stem} ({n}){p.suffix}"))


PLAN = (
    'if [ -L {f} ]; then echo OTHER; elif [ -f {f} ]; then h=$(sha256sum < {f}) && echo "FILE ${{h%% *}}" '
    "|| echo OTHER; elif [ -e {f} ]; then echo OTHER; else echo NONE; fi"
)


def plan_destinations(adb, target, keys, files, report):
    """Put each file back where it was on the source, never over a different file.

    Returns (destinations, already): files identical to ones already on the
    destination are left alone; a different file with the same name gets the
    copy saved alongside as "name (2).ext".
    """
    dest, already, conflicts = {}, [], []
    taken = {"/sdcard/" + k for k in keys}
    for i in range(0, len(keys), STATUS_BATCH):
        group = keys[i : i + STATUS_BATCH]
        script = "\n".join(PLAN.format(f=q("/sdcard/" + k)) for k in group)
        lines = adb.script(target, script + "\n", timeout=3600).splitlines()
        if len(lines) != len(group):
            raise MigrationError("Incomplete destination check response.")
        for k, line in zip(group, lines):
            natural = "/sdcard/" + k
            if line == "NONE":
                dest[k] = natural
            elif line == "FILE " + files[k]["sha256"]:
                dest[k] = natural
                already.append(k)
            else:
                conflicts.append(k)
    for k in conflicts:
        n = 2
        while True:
            candidate = alternative("/sdcard/" + k, n)
            if candidate not in taken and adb.raw(target, PLAN.format(f=q(candidate))) == "NONE":
                break
            n += 1
            if n > 999:
                raise MigrationError("No free name for " + k)
        dest[k] = candidate
        taken.add(candidate)
        report(
            f"A different file called {k} is already on the destination; this copy is saved as {candidate[8:]}."
        )
    return dest, already


def _resume_restore(adb, target, root, session, report, progress, stop, telemetry, on_created):
    report("Checking the local backup before writing to the destination…")
    root, m = inspect_backup(root)
    keys = list(m["files"])
    for k in keys:
        safe_relative(k)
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
        # Decide every destination before writing anything: files go back to the
        # folders they came from, never over a different file.
        adb.require(target, fresh=True)
        report("Checking what is already on the destination…")
        dest, already = plan_destinations(adb, target, keys, m["files"], report)
        state.update(layout="original", dest=dest, already=already)
        save_json(session, state)
    on_created(session)
    if not ID.fullmatch(token):
        raise MigrationError("Invalid resume identifier.")
    if "dest" in state:
        dest = state["dest"]
        if set(dest) != set(keys) or any(
            not v.startswith("/sdcard/") or ".." in PurePosixPath(v).parts or any(ord(c) < 32 for c in v)
            for v in dest.values()
        ):
            raise MigrationError("Resume journal has unexpected destinations.")
    else:  # an unfinished restore started by an older version
        dest = {k: legacy_path(token, k) for k in keys}
    stage = "/sdcard/" + STAGE + "-" + token

    total = sum(v["bytes"] for v in m["files"].values())
    counts = {"done": 0, "newly": 0, "skipped": 0, "sent": 0}
    start = time.monotonic()
    last = {"save": start, "space": 0}
    verified = []

    def check():
        if stop():
            raise MigrationError("Stopped; resume using the saved journal.")
        adb.require(target)

    def ensure_space(needed):
        if adb.free(target) < needed + MARGIN:
            raise MigrationError("Insufficient destination space for the remaining files.")

    def tell(key, file_bytes, file_total):
        rate = counts["sent"] / max(time.monotonic() - start, 0.001)
        progress(counts["done"] + file_bytes, max(total, 1))
        telemetry(
            {
                "file": key,
                "file_bytes": file_bytes,
                "file_total": file_total,
                "bytes": counts["done"] + file_bytes,
                "total": total,
                "rate": rate,
                "eta": (total - counts["done"] - file_bytes) / rate if rate else None,
                "phase": "copying to the destination and checking each file",
            }
        )

    def finished(done_keys, new):
        for key in done_keys:
            verified.append(key)
            counts["done"] += m["files"][key]["bytes"]
            last["space"] += m["files"][key]["bytes"]
        counts["newly" if new else "skipped"] += len(done_keys)
        tell(done_keys[-1], 0, 0)
        if last["space"] >= SPACE_CHECK:
            ensure_space(total - counts["done"])
            last["space"] = 0
        if time.monotonic() - last["save"] >= JOURNAL_INTERVAL:
            save_json(session, state)
            last["save"] = time.monotonic()
            rate = counts["sent"] / max(time.monotonic() - start, 0.001)
            eta = (total - counts["done"]) / rate if rate else 0
            report(
                f"{len(verified)}/{len(keys)} files copied and checked; {rate / 1024**2:.1f} MiB/s; "
                f"about {eta / 60:.0f} min left."
            )

    copied_before = sum(m["files"][k]["bytes"] for k in set(state.get("verified") or []) if k in m["files"])
    try:
        progress(0, max(total, 1))
        state["verified"] = verified
        state["status"] = "incomplete"
        save_json(session, state)
        ensure_space(total - copied_before)
        status = {k: "NONE" for k in keys}
        if resumed:
            report("Checking what is already on the destination…")
            status = _statuses(adb, target, token, keys, dest, check)
            finals = [k for k in keys if status[k] == "FINAL"]
            for group in batches(finals, m["files"]):
                check()
                _verify_existing(adb, target, group, dest, m["files"])
                finished(group, new=False)
        else:
            for k in state.get("already", []):
                status[k] = "FINAL"
            already = [k for k in keys if status[k] == "FINAL"]
            for group in batches(already, m["files"]):
                finished(group, new=False)
        small = [k for k in keys if status[k] == "NONE" and m["files"][k]["bytes"] <= BATCH_FILE]
        large = [k for k in keys if status[k] != "FINAL" and k not in set(small)]
        if small:
            adb.raw(target, f"mkdir -p {q(stage)}")
        for group in batches(small, m["files"]):
            check()
            report("Copying " + group[0] + (f" and {len(group) - 1} more" if len(group) > 1 else ""))
            _push_batch(adb, target, root, stage, group, dest, m["files"], mtimes)
            counts["sent"] += sum(m["files"][k]["bytes"] for k in group)
            finished(group, new=True)
        for key in large:
            check()
            info = m["files"][key]
            final = dest[key]
            temp = temp_path(token, key, final)
            offset = int(status[key].split()[1]) if status[key].startswith("PART") else 0
            report("Copying " + key)
            adb.raw(target, f"mkdir -p {q(final.rsplit('/', 1)[0])}")

            def update(offset, delta, key=key, info=info):
                counts["sent"] += delta
                tell(key, offset, info["bytes"])

            transfer_partial(adb, target, root / "files" / key, temp, info, check, update, offset=offset)
            _finalise(adb, target, temp, final, info, mtimes.get(key))
            finished([key], new=True)
        # Remove our own hidden staging folder, with any leftovers of interrupted batches.
        adb.raw(
            target,
            f"if [ -d {q(stage)} ] && [ ! -L {q(stage)} ]; then rm -f {q(stage)}/* {q(stage)}/.??*; rmdir {q(stage)}; fi; true",
        )
        state.update(
            status="verified", files=len(verified), newly_copied=counts["newly"], reused=counts["skipped"]
        )
        state.pop("error", None)
        save_json(session, state)
        return {
            "files": len(verified),
            "destination": (
                "their original folders"
                if state.get("layout") == "original"
                else "Standard folders / Migration-" + token
            ),
            "backup": str(root),
            "journal": str(session),
            "reused": counts["skipped"],
            "newly_copied": counts["newly"],
        }
    except Exception as e:
        state.update(status="incomplete", error=str(e))
        save_json(session, state)
        raise MigrationError(
            f"{e}\nResume journal: {session}\nPartial .part files are retained; original backup unchanged."
        ) from e


def _statuses(adb, target, token, keys, dest, check):
    """FINAL, NONE or PART <n> for each file, many files per phone command."""
    out = {}
    for i in range(0, len(keys), STATUS_BATCH):
        check()
        group = keys[i : i + STATUS_BATCH]
        script = "\n".join(
            f"( {status_script(dest[k], temp_path(token, k, dest[k]))} ) || echo BAD" for k in group
        )
        lines = adb.script(target, script + "\n").splitlines()
        if len(lines) != len(group):
            raise MigrationError("Incomplete destination status response.")
        for k, line in zip(group, lines):
            if line == "BAD":
                raise MigrationError("Unexpected destination object: " + dest[k])
            if line not in ("FINAL", "NONE") and not re.fullmatch(r"PART [0-9]+", line):
                raise MigrationError("Unexpected destination status: " + dest[k])
            out[k] = line
    return out


def _verify_existing(adb, target, group, dest, files):
    """Hash files already on the destination; any difference stops the restore."""
    script = "\n".join(f"h=$(sha256sum < {q(dest[k])}) && echo ${{h%% *}} || echo ERR" for k in group)
    lines = adb.script(target, script + "\n", timeout=3600).splitlines()
    if len(lines) != len(group):
        raise MigrationError("Incomplete destination hash response.")
    for k, line in zip(group, lines):
        if not HASH.fullmatch(line) or line != files[k]["sha256"]:
            raise MigrationError("Existing file conflicts; not overwritten: " + dest[k])


def _push_batch(adb, target, root, stage, group, dest, files, mtimes):
    """Push several files into our hidden staging folder, then check and publish each."""
    batch = uuid.uuid4().hex[:12]
    local = root / (".push-" + batch)
    local.mkdir(mode=0o700)
    names = []
    try:
        for i, key in enumerate(group):
            name = f"{batch}-{i}"
            source = root / "files" / key
            try:
                os.link(source, local / name)
            except OSError:
                shutil.copyfile(source, local / name)
            names.append(name)
        size = sum(files[k]["bytes"] for k in group)
        adb.run(
            "push",
            *[str(local / n) for n in names],
            stage + "/",
            serial=target,
            timeout=transfer_timeout(size),
        )
    finally:
        for n in names:
            (local / n).unlink(missing_ok=True)
        local.rmdir()
    lines = []
    for i, key in enumerate(group):
        final = dest[key]
        publish = finalise_script(
            stage + "/" + names[i], final, files[key]["bytes"], files[key]["sha256"], mtimes.get(key)
        )
        lines.append(
            f"( mkdir -p {q(final.rsplit('/', 1)[0])} || exit 82; {publish} ) >/dev/null "
            f"|| {{ echo FAIL {i} $?; exit 0; }}"
        )
    out = adb.script(target, "\n".join(lines) + "\necho ALL\n", timeout=transfer_timeout(size) + 600).split()
    if out[:1] == ["FAIL"] and len(out) >= 3 and out[1].isdecimal() and int(out[1]) < len(group):
        key = group[int(out[1])]
        raise MigrationError(f"{explain(MigrationError('', int(out[2])))}: {dest[key]}", int(out[2]))
    if out != ["ALL"]:
        raise MigrationError("Unexpected response while checking copied files.")


def _finalise(adb, target, temp, final, info, mtime):
    try:
        out = adb.raw(
            target, finalise_script(temp, final, info["bytes"], info["sha256"], mtime), timeout=None
        )
    except MigrationError as e:
        raise MigrationError(explain(e) + "; retained: " + temp, getattr(e, "code", None)) from e
    if out != "DONE":
        raise MigrationError("Final file could not be verified: " + final)
