# SPDX-License-Identifier: GPL-3.0-or-later
"""TRANSCRIBR: back a phone up into one encrypted file, and restore a phone from it.

A backup holds the chosen folders, contacts, call history, calendars, text and
picture messages, the phone's apps (the apps themselves, not their data) and,
when Seedvault has been pointed at TRANSCRIBR (see appdata.py), Seedvault's
own encrypted app-data backup.

Everything reuses TRANSLTR's proven paths: files are fingerprinted on the phone
and checked again here; records are read with Android's `content` command and
added on restore by the helper app. The phone being backed up is only read.

The backup file is the only thing kept. While a backup or restore runs, files
pass through a working folder; the TRANSLTR window puts that inside its
unlocked vault, so nothing personal is ever on disk unencrypted. The working
copy is deleted as soon as it has been stored or restored.
"""

import json
import re
import shutil
import time
from pathlib import Path, PurePosixPath

import texts
from archive import Archive
from chunks import q
from engine import MigrationError, normalise
from extensions import apk_paths, packages
from migrate import save_json
from personal import (
    new_calls,
    new_contacts,
    new_events,
    read_calls,
    read_contacts,
    read_events,
)
from resume import resume_restore, safe_relative
from source_backup import list_files, source_backup

STAT_BATCH = 200  # files asked about per phone command when looking for changes
FEW = 400  # up to this many changed files are fetched one by one; more, and whole folders are
KINDS = ("contacts", "calls", "calendars", "messages")  # the record types, in backup order
TITLES = {
    "contacts": "Contacts",
    "calls": "Call history",
    "calendars": "Calendars",
    "messages": "Texts & picture messages",
}


def _safe(serial):
    """A phone's serial made safe to use in a folder name."""
    return re.sub(r"[^A-Za-z0-9._-]", "_", serial)


def stat_many(adb, serial, names):
    """{name: (size, modified time)} for files on the phone, without reading their contents."""
    out = {}
    for i in range(0, len(names), STAT_BATCH):
        batch = names[i : i + STAT_BATCH]
        # One line per file, in order. A file that has vanished prints "-" so the lines stay aligned.
        script = "".join(f"stat -c '%s %Y' -- {q('/sdcard/' + n)} 2>/dev/null || echo -\n" for n in batch)
        lines = adb.script(serial, script, timeout=600).splitlines()
        if len(lines) != len(batch):
            raise MigrationError("The phone gave an unexpected answer while files were being listed.")
        for name, line in zip(batch, lines):
            parts = line.split()
            if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
                out[name] = (int(parts[0]), int(parts[1]))
    return out


def _unfinished_pull(work, serial, selection):
    """A cut-short fetch of exactly these files from this phone, to carry on with, or None."""
    for root in sorted(Path(work).glob("Android-migration-*")):
        try:
            state = json.loads((root / "source-journal.json").read_text())
        except (OSError, ValueError):
            continue
        if (
            state.get("source") == serial
            and state.get("folders") == selection
            and state.get("status") != "verified"
        ):
            return root
    return None


def _backup_files(adb, serial, archive, previous, work, folders, report, progress, stop):
    """Store the chosen folders. Returns {phone path: {"sha256", "size", "mtime"}}."""

    def check():
        if stop():
            raise MigrationError(
                "Stopped. Nothing was added to the backup file; earlier backups are untouched."
            )
        adb.require(serial)

    report("Looking at what is on the phone…")
    names = list_files(adb, serial, folders)
    stats = stat_many(adb, serial, names)
    # A file with the same name, size and date as last time hasn't changed: reuse
    # what is stored and don't read it again. Everything else is fetched and fingerprinted.
    files, changed = {}, []
    for name in names:
        if name not in stats:
            continue  # deleted between listing and looking
        old = previous.get(name)
        if old and (old["size"], old.get("mtime")) == stats[name] and archive.has(old["sha256"]):
            files[name] = old
        else:
            changed.append(name)
    report(
        f"{len(names)} files on the phone: {len(files)} unchanged since the last backup, {len(changed)} to copy."
    )
    if not changed:
        return files
    check()
    # Fetch through TRANSLTR's verified, resumable phone-to-computer copy.
    selection = normalise(changed) if len(changed) <= FEW else normalise(folders)
    session = _unfinished_pull(work, serial, selection)
    if session:
        report("Carrying on with a copy that was cut short…")
    result = source_backup(
        adb,
        serial,
        work,
        folders=selection,
        session=str(session) if session else None,
        report=report,
        progress=progress,
        stop=stop,
    )
    root = Path(result["backup"])
    manifest = json.loads((root / "manifest.json").read_text())
    mtimes = manifest.get("mtimes") or {}
    report("Adding the copied files to the backup file…")
    total = sum(v["bytes"] for v in manifest["files"].values())
    done = 0
    for name, info in manifest["files"].items():
        check()
        local = root / "files" / safe_relative(name)
        sha, size = archive.add_file(local, info["sha256"])
        files[name] = {"sha256": sha, "size": size, "mtime": mtimes.get(name)}
        local.unlink()  # free the working copy as we go, so disk use doesn't double
        done += size
        progress(done, total)
    shutil.rmtree(root, ignore_errors=True)
    return files


def _backup_records(adb, serial, archive, kinds, report):
    """Store contacts, calls, calendars and messages. Returns (data listing, {kind: why skipped})."""
    data, skipped = {}, {}
    for kind in KINDS:
        if kind not in kinds:
            continue
        report(f"{TITLES[kind]}: reading from the phone…")
        try:
            note = None
            if kind == "contacts":
                records = read_contacts(adb, serial)
            elif kind == "calls":
                records = read_calls(adb, serial)
            elif kind == "calendars":
                records = read_events(adb, serial)
            else:
                records, missing = texts.read_messages(adb, serial, report)
                note = f"{missing} picture attachments couldn't be read" if missing else None
            # One JSON record per line: the same form the helper app takes on restore.
            blob = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records).encode("utf-8")
            sha, size = archive.add_bytes(blob)
            data[kind] = {"sha256": sha, "size": size, "count": len(records)}
            if note:
                data[kind]["note"] = note
            report(f"{TITLES[kind]}: {len(records)} saved.")
        except Exception as e:  # one unreadable category mustn't lose the rest of the backup
            skipped[kind] = str(e).split("\n")[0] or type(e).__name__
            report(f"{TITLES[kind]}: not saved ({skipped[kind]}).")
    return data, skipped


def _backup_apps(adb, serial, archive, previous, work, report, stop):
    """Store every app the user installed (the APK files). Returns {package: {...}}."""
    apps = {}
    scratch = Path(work) / f"apks-{_safe(serial)}"
    wanted = sorted(packages(adb, serial, third_party=True) - {texts.PACKAGE})
    for i, pkg in enumerate(wanted, 1):
        if stop():
            raise MigrationError(
                "Stopped. Nothing was added to the backup file; earlier backups are untouched."
            )
        try:
            paths = apk_paths(adb, serial, pkg)
            # An app's install folder is renamed whenever it is updated, so the same
            # paths mean the same version, already stored.
            old = previous.get(pkg)
            if old and old.get("paths") == paths and all(archive.has(a["sha256"]) for a in old["apks"]):
                apps[pkg] = old
                continue
            report(f"Apps: saving {pkg} ({i} of {len(wanted)})")
            shutil.rmtree(scratch, ignore_errors=True)
            scratch.mkdir(mode=0o700, parents=True)
            apks = []
            for path in paths:
                local = scratch / PurePosixPath(path).name
                adb.run("pull", path, str(local), serial=serial, timeout=None)
                if not local.is_file() or not local.stat().st_size:
                    raise MigrationError("the phone didn't hand over the app's file")
                sha, size = archive.add_file(local)
                apks.append({"name": local.name, "sha256": sha, "size": size})
            apps[pkg] = {"paths": paths, "apks": apks}
        except Exception as e:
            report(f"Apps: {pkg} not saved ({str(e).splitlines()[0]})")
    shutil.rmtree(scratch, ignore_errors=True)
    return apps


def seedvault_dir(work, serial):
    """Where Seedvault's own backup for this phone sits while TRANSCRIBR is serving it."""
    return Path(work) / f"seedvault-{_safe(serial)}"


def _backup_seedvault(archive, work, serial, report):
    """Store whatever Seedvault has written through TRANSCRIBR's server. Returns its file listing."""
    root = seedvault_dir(work, serial)
    listing = {}
    if not root.is_dir():
        return listing
    for path in sorted(root.rglob("*")):
        if path.is_file() and not path.is_symlink():
            sha, size = archive.add_file(path)
            listing[path.relative_to(root).as_posix()] = {"sha256": sha, "size": size}
    if listing:
        report(f"App data: Seedvault's backup saved ({len(listing)} files).")
    return listing


def backup(
    adb,
    serial,
    path,
    password,
    work,
    folders=(),
    kinds=KINDS,
    apps=True,
    seedvault_code=None,
    report=lambda s: None,
    progress=lambda done, total: None,
    stop=lambda: False,
):
    """Add a backup of the phone to the file at `path`, creating the file if it doesn't exist.

    Returns a summary dict. If anything stops the backup, the file is left
    exactly as it was before: a backup is all there or not there at all.
    """
    device = next((d for d in adb.discover() if d.serial == serial and d.ready), None)
    if device is None:
        raise MigrationError("The phone isn't connected and ready. Unlock it and approve USB debugging.")
    folders = normalise(folders) if folders else []
    path, work = Path(path), Path(work)
    work.mkdir(parents=True, exist_ok=True, mode=0o700)
    new = not path.exists()
    archive = Archive.create(path, password) if new else Archive.open(path, password, write=True)
    try:
        # The newest earlier backup of this same phone, to find what hasn't changed.
        previous = next(
            (c for _, _, c in archive.snapshots() if c.get("device", {}).get("serial") == serial), {}
        )
        files = (
            _backup_files(
                adb, serial, archive, previous.get("files", {}), work, folders, report, progress, stop
            )
            if folders
            else {}
        )
        data, skipped = _backup_records(adb, serial, archive, set(kinds), report)
        stored_apps = (
            _backup_apps(adb, serial, archive, previous.get("apps", {}), work, report, stop) if apps else {}
        )
        seedvault = _backup_seedvault(archive, work, serial, report)
        if not (files or data or stored_apps or seedvault):
            raise MigrationError("There was nothing to back up. Tick some folders or kinds of data.")
        contents = {
            "device": {
                "serial": serial,
                "manufacturer": device.manufacturer,
                "model": device.model,
                "label": device.label,
            },
            "folders": folders,
            "files": files,
            "data": data,
            "apps": stored_apps,
            "seedvault": seedvault,
            "skipped": skipped,
        }
        # Seedvault's recovery words, kept so a restore never asks for them. They are
        # as safe as everything else in this file: encrypted under the file's password.
        code = seedvault_code or previous.get("seedvault_code")
        if code and seedvault:
            contents["seedvault_code"] = code
        archive.commit(contents)
        # Seedvault's working copy is in the file now; it is put back when next needed.
        shutil.rmtree(seedvault_dir(work, serial), ignore_errors=True)
    except BaseException:
        archive.close()
        if new:
            path.unlink(missing_ok=True)  # don't leave an empty file that looks like a backup
        raise
    archive.close()
    summary = describe(contents)
    summary["size"] = path.stat().st_size
    return summary


def describe(contents):
    """Counts for showing a backup to a person."""
    return {
        "device": contents.get("device", {}).get("label", "Unknown phone"),
        "files": len(contents.get("files", {})),
        "bytes": sum(f["size"] for f in contents.get("files", {}).values()),
        "data": {k: v["count"] for k, v in contents.get("data", {}).items()},
        "apps": len(contents.get("apps", {})),
        "appdata": bool(contents.get("seedvault")),
        "skipped": contents.get("skipped", {}),
    }


def list_backups(path, password):
    """Every backup in the file, newest first: [{"at", "time", "when", **describe()}]."""
    with Archive.open(path, password) as archive:
        return [
            dict(
                describe(contents),
                at=at,
                time=when,
                when=time.strftime("%d %b %Y, %H:%M", time.localtime(when)),
            )
            for at, when, contents in archive.snapshots()
        ]


def verify(path, password, at=None, progress=lambda done, total: None):
    """Read back and check every item of a backup. Returns the number of bytes checked."""
    with Archive.open(path, password) as archive:
        return archive.verify(archive.snapshot(at), progress)


def _restore_files(adb, serial, archive, snap, at, work, report, progress, stop):
    """Put the backup's files back in the folders they came from. Returns a summary line."""
    files = snap["contents"].get("files", {})
    if not files:
        return None
    # Lay the files out as a TRANSLTR backup folder, then use its verified, resumable restore.
    root = Path(work) / f"Android-restore-{at}-{_safe(serial)}"
    data = root / "files"
    data.mkdir(parents=True, exist_ok=True, mode=0o700)
    total = sum(f["size"] for f in files.values())
    done = 0
    report("Getting the files out of the backup file…")
    for name, info in files.items():
        if stop():
            raise MigrationError("Stopped. Press Restore again to carry on.")
        local = data / safe_relative(name)
        # After a cut-short restore, what is already out and the right size is kept.
        if not (local.is_file() and local.stat().st_size == info["size"]):
            archive.extract(snap, info["sha256"], local)
        done += info["size"]
        progress(done, total)
    manifest = {
        "format": 1,
        # Not a real serial, so restoring onto the very phone the backup came from is allowed.
        "source": "transcribr-backup",
        "folders": normalise(sorted({name.split("/")[0] for name in files})),
        "files": {n: {"bytes": i["size"], "sha256": i["sha256"]} for n, i in files.items()},
        "mtimes": {n: i["mtime"] for n, i in files.items() if i.get("mtime") is not None},
    }
    if not (root / "manifest.json").exists():
        save_json(root / "manifest.json", manifest)
    # Carry on a restore to this phone that was cut short, if there is one.
    sessions = sorted(root.glob("resume-*.json"))
    result = resume_restore(
        adb,
        serial,
        root,
        session=str(sessions[-1]) if sessions else None,
        report=report,
        progress=progress,
        stop=stop,
    )
    shutil.rmtree(root, ignore_errors=True)
    return f"Files: {result.get('files', len(files))} checked on the phone"


def _restore_records(adb, serial, archive, snap, kinds, report):
    """Add the backup's contacts, calls, events and messages that the phone lacks. Returns lines."""
    lines = []
    finders = {"contacts": new_contacts, "calls": new_calls, "calendars": new_events}
    for kind in KINDS:
        entry = snap["contents"].get("data", {}).get(kind)
        if kind not in kinds or not entry:
            continue
        try:
            text = archive.bytes_of(snap, entry["sha256"]).decode("utf-8")
            records = [json.loads(line) for line in text.splitlines() if line]
            if kind == "messages":
                todo = texts.new_messages(adb, serial, records)
                r = texts.send_messages(adb, serial, len(records), todo, 0, report)
            else:
                todo = finders[kind](adb, serial, records)
                out = (
                    texts.deliver(adb, serial, todo, TITLES[kind], report)
                    if todo
                    else {"copied": 0, "failed": 0}
                )
                r = {
                    "copied": out["copied"],
                    "already": len(records) - len(todo),
                    "failed": out["failed"],
                    "problem": out.get("problem"),
                }
            line = f"{TITLES[kind]}: {r['copied']} added, {r['already']} already there"
            if r["failed"]:
                line += f", {r['failed']} could not be added" + (
                    f" ({r['problem'][:120]})" if r.get("problem") else ""
                )
        except Exception as e:  # one blocked category must not stop the others
            line = f"{TITLES[kind]}: not restored — {str(e).splitlines()[0]}"
        report(line)
        lines.append(line)
    return lines


def _restore_apps(adb, serial, archive, snap, work, report, stop):
    """Install the backup's apps that the phone doesn't have. Returns a summary line or None."""
    apps = snap["contents"].get("apps", {})
    if not apps:
        return None
    present = packages(adb, serial)
    scratch = Path(work) / f"apks-{_safe(serial)}"
    installed = failed = 0
    for pkg in sorted(set(apps) - present):
        if stop():
            break
        try:
            shutil.rmtree(scratch, ignore_errors=True)
            scratch.mkdir(mode=0o700, parents=True)
            locals_ = []
            for apk in apps[pkg]["apks"]:
                local = scratch / PurePosixPath(apk["name"]).name
                archive.extract(snap, apk["sha256"], local)
                locals_.append(str(local))
            # Apps made of several files (most are, now) must be installed together.
            args = ["install-multiple" if len(locals_) > 1 else "install", "--user", "0"] + locals_
            out = adb.run(*args, serial=serial, timeout=None)
            if "Success" not in out.splitlines():
                raise MigrationError(out.strip().splitlines()[-1] if out.strip() else "no reply")
            installed += 1
            report(f"Apps: installed {pkg}")
        except Exception as e:
            failed += 1
            report(f"Apps: {pkg} not installed ({str(e).splitlines()[0][:160]})")
    shutil.rmtree(scratch, ignore_errors=True)
    line = f"Apps: {installed} installed, {len(set(apps) & present)} already there"
    return line + (f", {failed} could not be installed" if failed else "")


def restore_seedvault(archive, snap, work, serial):
    """Put Seedvault's backup back in the working folder for TRANSCRIBR's server to offer. Returns its folder or None."""
    listing = snap["contents"].get("seedvault", {})
    if not listing:
        return None
    root = seedvault_dir(work, serial)
    for name, info in listing.items():
        local = root / safe_relative(name)
        if not (local.is_file() and local.stat().st_size == info["size"]):
            archive.extract(snap, info["sha256"], local)
    return root


def restore(
    adb,
    serial,
    path,
    password,
    work,
    at=None,
    files=True,
    kinds=KINDS,
    apps=True,
    report=lambda s: None,
    progress=lambda done, total: None,
    stop=lambda: False,
):
    """Restore a backup (default: the newest) onto the connected phone.

    Only adds: nothing on the phone is replaced or removed, and running it
    again adds nothing twice. Returns the summary lines.
    """
    adb.require(serial, fresh=True)
    work = Path(work)
    work.mkdir(parents=True, exist_ok=True, mode=0o700)
    lines = []
    with Archive.open(path, password) as archive:
        snap = archive.snapshot(at)
        at = at if at is not None else archive.snapshots()[0][0]
        if files:
            line = _restore_files(adb, serial, archive, snap, at, work, report, progress, stop)
            if line:
                lines.append(line)
        # A message copy cut short earlier would have left the helper as the SMS app: put that right first.
        try:
            texts.recover(adb, serial, report)
        except Exception as e:
            report(str(e))
        lines += _restore_records(adb, serial, archive, snap, set(kinds), report)
        if apps:
            line = _restore_apps(adb, serial, archive, snap, work, report, stop)
            if line:
                lines.append(line)
    if not lines:
        raise MigrationError("That backup holds nothing of what was ticked.")
    return lines
