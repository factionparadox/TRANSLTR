# SPDX-License-Identifier: GPL-3.0-or-later
"""Optional offline APK metadata, using Android's aapt2/aapt badging output.
No APK is executed. Raster icon support only; resource splits may not resolve.
"""

from dataclasses import dataclass
from pathlib import Path
import io, os, re, shutil, subprocess, tempfile, zipfile
from extensions import apk_paths
from engine import MigrationError


@dataclass(frozen=True)
class AppInfo:
    package: str
    label: str
    icon: bytes | None = None
    note: str = ""


def find_tool():
    for name in ("aapt2", "aapt"):
        found = shutil.which(name)
        if found:
            return found
    for base in (
        os.environ.get("ANDROID_SDK_ROOT"),
        os.environ.get("ANDROID_HOME"),
        str(Path.home() / "Android/Sdk"),
    ):
        if not base:
            continue
        for path in sorted((Path(base) / "build-tools").glob("*/aapt2"), reverse=True):
            if path.is_file() and os.access(path, os.X_OK):
                return str(path)
    return None


def badging(text, pkg):
    match = re.search(r"^package: name='([^']+)'", text, re.M)
    if not match or match[1] != pkg:
        raise ValueError("APK package identity not confirmed")
    label = re.search(r"^application-label:'(.*)'$", text, re.M)
    name = label[1].strip() if label else pkg
    name = "".join(c for c in name if c.isprintable())[:160] or pkg
    icons = []
    for density, path in re.findall(r"^application-icon-(\d+):'([^']+)'$", text, re.M):
        icons.append((int(density), path))
    return name, [p for _, p in sorted(icons, reverse=True)]


def raster_icon(apk, paths):
    try:
        from PIL import Image
    except ImportError:
        return None
    with zipfile.ZipFile(apk) as archive:
        for path in paths:
            if not path.lower().endswith((".png", ".webp", ".jpg", ".jpeg")):
                continue
            try:
                info = archive.getinfo(path)
                if info.file_size > 2 * 1024**2:
                    continue
                with archive.open(info) as f:
                    raw = f.read(2 * 1024**2 + 1)
                with Image.open(io.BytesIO(raw)) as im:
                    if im.width * im.height > 1024**2:
                        continue
                    im = im.convert("RGBA")
                    im.thumbnail((32, 32))
                    out = io.BytesIO()
                    im.save(out, "PNG")
                    return out.getvalue()
            except (KeyError, OSError, ValueError, Image.DecompressionBombError):
                continue
    return None


def metadata(adb, serial, available, tool=None, report=lambda s: None, stop=lambda: False, temp_root=None):
    tool = tool or find_tool()
    if not tool:
        return [AppInfo(p, p, note="Install optional aapt2 for app labels and icons.") for p in available]
    result = []
    for i, p in enumerate(available, 1):
        if stop():
            raise MigrationError("Application scan stopped.")
        report(f"Reading APK metadata {i}/{len(available)}: {p}")
        adb.require(serial)
        try:
            base = apk_paths(adb, serial, p)[0]
            size = adb.shell(serial, "stat", "-c", "%s", base)
            if not size.isdecimal() or not 0 < int(size) <= 256 * 1024**2:
                raise ValueError("Base APK exceeds metadata scan limit or size unknown")
            with tempfile.TemporaryDirectory(prefix="migration-app-info-", dir=temp_root) as tmp:
                apk = Path(tmp) / "base.apk"
                adb.run("pull", base, str(apk), serial=serial, timeout=120)
                if apk.stat().st_size != int(size):
                    raise ValueError("APK copy size mismatch")
                proc = subprocess.run(
                    [tool, "dump", "badging", str(apk)],
                    capture_output=True,
                    text=True,
                    errors="replace",
                    timeout=30,
                    check=True,
                )
                label, paths = badging(proc.stdout, p)
                try:
                    icon = raster_icon(apk, paths)
                except (OSError, ValueError, zipfile.BadZipFile):
                    icon = None
                result.append(
                    AppInfo(p, label, icon, "" if icon else "Icon unavailable; generic icon shown.")
                )
        except (MigrationError, ValueError, OSError, subprocess.SubprocessError) as e:
            adb.require(serial)  # connection failure is not silently downgraded to a metadata error
            result.append(AppInfo(p, p, note="Metadata unavailable: " + str(e).split("\n", 1)[0][:180]))
    return sorted(result, key=lambda a: (a.label.casefold(), a.package))
