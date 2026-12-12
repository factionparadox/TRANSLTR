# SPDX-License-Identifier: GPL-3.0-or-later
"""Selective APK migration and verified-backup recovery; no private data extraction."""

import json, re, shutil, tempfile, uuid
from pathlib import Path, PurePosixPath
from engine import MigrationError, destination_layout, inside, normalise
from migrate import tree_hash, save_json

PKG = re.compile(r"[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+\Z")


def packages(adb, serial, third_party=False):
    adb.require(serial)
    args = ["pm", "list", "packages", "--user", "0"] + (["-3"] if third_party else [])
    return {
        s[8:]
        for s in adb.shell(serial, *args).splitlines()
        if s.startswith("package:") and PKG.fullmatch(s[8:])
    }


def apk_paths(adb, serial, package):
    if not PKG.fullmatch(package):
        raise MigrationError("Invalid package name.")
    lines = adb.shell(serial, "pm", "path", "--user", "0", package).splitlines()
    paths = [s[8:] for s in lines if s.startswith("package:")]
    names = [PurePosixPath(p).name for p in paths]
    if (
        not paths
        or len(set(names)) != len(paths)
        or "base.apk" not in names
        or any(
            not p.startswith("/data/app/") or not p.endswith(".apk") or ".." in PurePosixPath(p).parts
            for p in paths
        )
    ):
        raise MigrationError("Unexpected or inaccessible APK paths; package skipped.")
    return sorted(paths, key=lambda p: (PurePosixPath(p).name != "base.apk", p))


def transfer_apps(
    adb, source, target, chosen, parent, report=lambda s: None, progress=lambda n, t: None, stop=lambda: False
):
    adb.require_pair(source, target)
    chosen = sorted(set(chosen))
    available = packages(adb, source, True)
    if not chosen or not set(chosen) <= available:
        raise MigrationError("Select existing third-party applications on the source.")
    parent = Path(parent).resolve()
    root = parent / ("Android-apps-" + uuid.uuid4().hex[:12])
    root.mkdir(mode=0o700)
    results = {}
    progress(0, len(chosen))
    for i, pkg in enumerate(chosen, 1):
        if stop():
            break
        adb.require_pair(source, target)
        try:
            if pkg in packages(adb, target):
                results[pkg] = {"status": "skipped", "detail": "Already installed; not replaced."}
            else:
                paths = apk_paths(adb, source, pkg)
                folder = root / pkg
                folder.mkdir(mode=0o700)
                for path in paths:
                    if stop():
                        raise MigrationError("Cancelled before installation.")
                    adb.require(source)
                    local = folder / PurePosixPath(path).name
                    adb.run("pull", path, str(local), serial=source, timeout=None)
                    if not local.is_file() or not local.stat().st_size:
                        raise MigrationError("APK extraction failed.")
                hashes = tree_hash(folder)
                save_json(root / (pkg + ".json"), hashes)
                if stop():
                    raise MigrationError("Cancelled before installation.")
                adb.require_pair(source, target)
                if pkg in packages(adb, target):
                    raise MigrationError("Package appeared on destination; not replaced.")
                if adb.free(target) < 2 * sum(v["bytes"] for v in hashes.values()) + 16 * 1024**2:
                    raise MigrationError("Insufficient destination storage estimate.")
                args = ["install-multiple" if len(paths) > 1 else "install", "-R", "--user", "0"] + [
                    str(folder / PurePosixPath(p).name) for p in paths
                ]
                result = adb.run(*args, serial=target, timeout=None)
                if "Success" not in result.splitlines() or pkg not in packages(adb, target):
                    raise MigrationError("Installation not confirmed: " + result)
                results[pkg] = {
                    "status": "installed",
                    "detail": "Package present; private data and launch compatibility not verified.",
                }
        except Exception as e:
            results[pkg] = {"status": "failed", "detail": str(e)}
        save_json(root / "results.json", results)
        report(f'{pkg}: {results[pkg]["status"]} — {results[pkg]["detail"]}')
        progress(i, len(chosen))
    for pkg in chosen:
        if pkg not in results:
            results[pkg] = {"status": "not attempted", "detail": "Stopped before package."}
    save_json(root / "results.json", results)
    return {"backup": str(root), "results": results}


def inspect_backup(root):
    root = Path(root).resolve()
    data = root / "files"
    manifest = json.loads((root / "manifest.json").read_text())
    folders = manifest["folders"]
    hashes = manifest["files"]
    if (
        manifest.get("format") != 1
        or not isinstance(folders, list)
        or not folders
        or len(folders) != len(set(folders))
        or not all(isinstance(f, str) for f in folders)
    ):
        raise MigrationError("Invalid backup manifest.")
    try:
        if normalise(folders) != folders or not all(inside(k, folders) for k in hashes):
            raise MigrationError("Invalid backup manifest.")
    except MigrationError as e:
        raise MigrationError("Invalid backup manifest.") from e
    tops = {f.split("/")[0] for f in folders}
    if (
        data.is_symlink()
        or not data.is_dir()
        or any(p.is_symlink() or not p.is_dir() or p.name not in tops for p in data.iterdir())
        or set(p.name for p in data.iterdir()) != tops
    ):
        raise MigrationError("Unexpected backup structure.")
    if not hashes or tree_hash(data) != hashes:
        raise MigrationError("Backup integrity check failed; destination untouched.")
    return root, manifest


def recover(
    adb, target, root, report=lambda s: None, progress=lambda n, t: None, stop=lambda: False, layout="staged"
):
    root, manifest = inspect_backup(root)
    if target == manifest["source"]:
        raise MigrationError("Refusing to restore onto original source.")
    rows = [d for d in adb.discover() if d.serial == target and d.ready]
    if len(rows) != 1:
        raise MigrationError("Destination not ready.")
    hashes = manifest["files"]
    folders = manifest["folders"]
    size = sum(x["bytes"] for x in hashes.values())
    largest = max(sum(x["bytes"] for k, x in hashes.items() if k.startswith(f + "/")) for f in folders)
    if adb.free(target) < size + 16 * 1024**2 or shutil.disk_usage(root).free < largest + 16 * 1024**2:
        raise MigrationError("Insufficient free space for recovery.")
    remote = None
    destinations = {}
    attempt = root / ("recovery-" + uuid.uuid4().hex[:12] + ".json")
    completed = []

    def check():
        if stop():
            raise MigrationError("Recovery stopped; existing files retained.")
        adb.require(target)

    try:
        destination_layout(adb, target, folders, layout, check, destinations)
        remote = (
            next(iter(destinations.values())).rsplit("/", 1)[0]
            if layout == "staged"
            else "Standard Android folders"
        )
        save_json(
            attempt,
            {
                "status": "incomplete",
                "destination": remote,
                "destinations": destinations,
                "verified_folders": completed,
            },
        )
        progress(0, 2 * size)
        done = 0
        for f in folders:
            check()
            report("Restoring " + f)
            expected = {k[len(f) + 1 :]: v for k, v in hashes.items() if k.startswith(f + "/")}
            n = sum(x["bytes"] for x in expected.values())
            adb.run(
                "push",
                str(root / "files" / f),
                destinations[f].rsplit("/", 1)[0] + "/",
                serial=target,
                timeout=None,
            )
            done += n
            progress(done, 2 * size)
            check()
            report("Verifying " + f)
            with tempfile.TemporaryDirectory(prefix="verify-", dir=root) as tmp:
                local = Path(tmp) / f
                adb.run("pull", destinations[f], str(local), serial=target, timeout=None)
                if tree_hash(local) != expected:
                    raise MigrationError("Verification failed for " + f)
            done += n
            completed.append(f)
            progress(done, 2 * size)
            save_json(
                attempt,
                {
                    "status": "incomplete",
                    "destination": remote,
                    "destinations": destinations,
                    "verified_folders": completed,
                },
            )
        result = {
            "status": "verified",
            "backup": str(root),
            "destination": remote,
            "destinations": destinations,
            "files": len(hashes),
            "bytes": size,
            "verified_folders": completed,
        }
        save_json(attempt, result)
        for f, path in destinations.items():
            report(f"{f}: {path}")
        return result
    except Exception as e:
        save_json(
            attempt,
            {
                "status": "incomplete",
                "destination": remote,
                "destinations": destinations,
                "verified_folders": completed,
                "error": str(e),
            },
        )
        raise MigrationError(f"{e}\nBackup retained: {root}\nAttempt destination: {remote}") from e
