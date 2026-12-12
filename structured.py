# SPDX-License-Identifier: GPL-3.0-or-later
"""User-authorised export handoff; deliberately never edits Android databases."""

from dataclasses import dataclass
from pathlib import Path
import hashlib, json, shutil, tempfile, uuid, zipfile
from engine import MigrationError
from migrate import save_json
from message_archive import inspect_messages


@dataclass(frozen=True)
class Adapter:
    label: str
    suffixes: tuple
    export: str
    restore: str
    upstream: str


ADAPTERS = {
    "contacts": Adapter(
        "Contacts (vCard)",
        (".vcf",),
        "On Samsung, export contacts as a VCF file using Contacts > Manage contacts. Save or move the file to internal Download.",
        "On Fairphone, open Contacts and import the VCF from the displayed destination. Choose local storage if available; check contact count and representative entries.",
        "https://www.samsung.com/uk/support/mobile-devices/how-to-import-and-export-contacts-on-your-samsung-galaxy-smartphone/",
    ),
    "calendar": Adapter(
        "Calendar (iCalendar)",
        (".ics",),
        "Use Calendar Import/Export or another trusted ICS exporter on the source. Export each calendar to internal Download.",
        "Use Calendar Import/Export or an ICS-compatible calendar on Fairphone. Select the intended local calendar and import. Check recurring events, time zones and reminders.",
        "https://github.com/SufficientlySecure/calendar-import-export",
    ),
    "messages": Adapter(
        "SMS and MMS (SMS Import / Export)",
        (".zip",),
        "Install the same current SMS Import / Export release on both phones. Export messages to internal Download with binary MMS data enabled. Do not wipe messages. Use an unencrypted export for this validator; keep it private.",
        "In SMS Import / Export on Fairphone choose Import messages, select the ZIP and approve the temporary default SMS role when requested. Restore your preferred SMS app afterwards. Compare SMS/MMS counts and attachments; imports may create duplicates.",
        "https://github.com/tmo1/sms-ie",
    ),
    "calls": Adapter(
        "Call history (SMS Import / Export)",
        (".json",),
        "In SMS Import / Export on Samsung, grant requested permissions and export call logs (unencrypted JSON) to internal Download.",
        "In SMS Import / Export on Fairphone, import call logs from the JSON; grant permissions as requested. Check recent and older calls. Imports may create duplicates.",
        "https://github.com/tmo1/sms-ie",
    ),
    "catima": Adapter(
        "Catima loyalty cards",
        (".zip",),
        "In Catima on Samsung, choose menu > Import/Export, export a ZIP backup to internal Download. A password-protected ZIP is accepted but cannot be inspected.",
        "In Catima on Fairphone choose Import/Export and import the ZIP, entering your password if set. Check card count and sample barcodes; inspect existing cards before importing.",
        "https://catima.app/faq/",
    ),
    "musicolet": Adapter(
        "Musicolet settings and playlists",
        (),
        "Use Musicolet’s own backup feature on Samsung. Save or copy the backup file to internal Download. Choose only the backup Musicolet created.",
        "After copying your music, use Musicolet’s restore feature and select this backup. Check playlists and remap missing tracks if necessary.",
        "https://krosbits.in/musicolet/docs/privacy_policy/musicolet_policy.htm",
    ),
    "companion_contacts": Adapter(
        "Companion preview — basic contact JSON",
        (".json",),
        "Requires a separately built and tested companion APK (source in companion/). Export basic contacts to local Download; retain a full VCF backup.",
        "Open the companion on the destination, choose Import basic contacts locally, select the copied JSON, and approve the import. Provider acceptance is not yet hardware verified; check actual records.",
        "https://developer.android.com/identity/providers/contacts-provider",
    ),
    "companion_calendar": Adapter(
        "Companion preview — simple event JSON",
        (".json",),
        "Requires a separately built and tested companion APK (source in companion/). Export simple events to local Download; retain a full ICS backup.",
        "Open the companion on the destination, choose Import into a local calendar and select the copied JSON. Requires exactly one writable local calendar. Verify events afterwards.",
        "https://developer.android.com/identity/providers/calendar-provider",
    ),
    "companion_calls": Adapter(
        "Companion preview — basic call history JSON",
        (".json",),
        "Requires a separately built and tested companion APK. Export basic calls to local Download. Call-log permissions may be unavailable; keep the SMS I/E export.",
        "Open the companion on Fairphone, select Import basic call history and approve the file. Read-back counts cover basic fields only; no voicemail or SIM metadata.",
        "https://developer.android.com/reference/android/provider/CallLog.Calls",
    ),
    "companion_messages": Adapter(
        "Companion preview — SMS/MMS ZIP",
        (".zip",),
        "Requires a compiled and tested companion. Grant read SMS permission, export SMS/MMS to local Download. Keep a separate upstream SMS I/E backup; this exporter may fail on unsupported provider rows.",
        "Use SMS Import / Export on Fairphone to import the verified ZIP and explicitly approve its temporary default SMS role. Native exporter interoperability is untested; test synthetic data first. Restore preferred SMS app after import.",
        "https://github.com/tmo1/sms-ie",
    ),
}

BASE = "/sdcard/Download/"
MARGIN = 16 * 1024**2


def filename(name):
    if (
        not isinstance(name, str)
        or not name
        or name in (".", "..")
        or name.startswith(".")
        or "/" in name
        or "\\" in name
        or any(ord(c) < 32 or ord(c) == 127 for c in name)
        or len(name.encode("utf-8")) > 240
    ):
        raise MigrationError("Choose a single visible filename in internal Download (no directories).")
    return name


def allowed(key, name):
    a = ADAPTERS[key]
    filename(name)
    return not a.suffixes or Path(name).suffix.lower() in a.suffixes


def list_exports(adb, source, key):
    adb.require(source)
    # Only direct, regular files; do not follow symlinks or recurse into other folders.
    output = adb.shell(source, "find", BASE.rstrip("/"), "-maxdepth", "1", "-type", "f", "-print", timeout=30)
    names = []
    for line in output.splitlines():
        if not line.startswith(BASE):
            continue
        n = line[len(BASE) :]
        try:
            if allowed(key, n):
                names.append(n)
        except MigrationError:
            pass
    return sorted(set(names), key=str.casefold)


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def validate(key, path):
    """Structural checks only. Never extract an archive or display personal records."""
    if not path.is_file() or path.is_symlink() or not path.stat().st_size:
        raise MigrationError("Export is empty or missing.")
    if key in ("contacts", "calendar"):
        token = b"VCARD" if key == "contacts" else b"VCALENDAR"
        starts = ends = 0
        with path.open("rb") as f:
            for line in f:
                line = line.strip().upper().removeprefix(b"\xef\xbb\xbf")
                starts += line == b"BEGIN:" + token
                ends += line == b"END:" + token
        if not starts or starts != ends:
            raise MigrationError("Expected balanced " + token.decode() + " records.")
        return {"structure": "basic markers checked", "records": starts}
    if key in ("companion_contacts", "companion_calendar", "companion_calls"):
        if path.stat().st_size > 32 * 1024**2:
            raise MigrationError("Companion export exceeds size limit.")
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            kind = key.removeprefix("companion_")
            if (
                not isinstance(data, dict)
                or data.get("format") != "localmigration/1"
                or data.get("kind") != kind
            ):
                raise ValueError("wrong format")
            records = data["records"]
            omitted = data["omitted"]
            if (
                not isinstance(records, list)
                or len(records) > 20000
                or type(omitted) is not int
                or omitted < 0
            ):
                raise ValueError("invalid records")

            def text(x):
                return isinstance(x, str) and len(x) <= 65536

            for row in records:
                if not isinstance(row, list):
                    raise ValueError("invalid record")
                if kind == "contacts":
                    if not 0 < len(row) <= 500:
                        raise ValueError("invalid contact")
                    for field in row:
                        if (
                            not isinstance(field, list)
                            or not field
                            or type(field[0]) is not int
                            or field[0] not in (0, 1, 2)
                            or len(field) != (10 if field[0] == 0 else 4)
                            or not all(text(x) for x in field[1:])
                        ):
                            raise ValueError("invalid contact field")
                        if field[0] > 0 and field[2]:
                            int(field[2])
                elif kind == "calendar":
                    if (
                        len(row) != 7
                        or not all(text(row[i]) for i in (0, 1, 2, 5))
                        or not row[5]
                        or any(type(row[i]) is not int for i in (3, 4, 6))
                        or row[4] <= row[3]
                        or row[6] not in (0, 1)
                    ):
                        raise ValueError("invalid event")
                    if row[6] and (row[5] != "UTC" or row[3] % 86400000 or row[4] % 86400000):
                        raise ValueError("invalid all-day event")
                else:
                    if (
                        len(row) != 5
                        or not text(row[0])
                        or any(type(v) is not int for v in row[1:])
                        or not 0 <= row[1] < 2**63
                        or not 0 <= row[2] < 2**63
                        or row[3] not in (1, 2, 3)
                        or row[4] not in (1, 2, 3, 4, 5)
                    ):
                        raise ValueError("invalid call")
        except (ValueError, TypeError, KeyError, UnicodeError) as e:
            raise MigrationError("Invalid companion export structure.") from e
        return {
            "structure": "Companion preview JSON checked; provider import not verified",
            "records": len(records),
            "omitted": omitted,
        }
    if key == "calls":
        try:
            with path.open(encoding="utf-8-sig") as f:
                data = json.load(f)
        except (UnicodeError, ValueError) as e:
            raise MigrationError("Invalid call log JSON.") from e
        if not isinstance(data, list) or any(not isinstance(x, dict) for x in data):
            raise MigrationError("Expected a JSON array of call records.")
        return {"structure": "JSON array checked", "records": len(data)}
    if key in ("messages", "companion_messages"):
        result, _ = inspect_messages(path, strict=key == "companion_messages")
        return dict(
            result,
            structure="ZIP metadata, referenced MMS attachment hashes and CRC checked; Android import pending",
        )
    if key == "catima":
        if not zipfile.is_zipfile(path):
            raise MigrationError("Expected a ZIP export.")
        with zipfile.ZipFile(path) as z:
            infos = z.infolist()
            if not infos:
                raise MigrationError("ZIP contains no entries.")
            return {"structure": "ZIP directory checked; contents and password not verified"}
    return {"structure": "Opaque app backup; file integrity only"}


def transfer_export(
    adb,
    source,
    target,
    key,
    name,
    parent,
    report=lambda s: None,
    progress=lambda n, t: None,
    stop=lambda: False,
):
    if key not in ADAPTERS or not allowed(key, name):
        raise MigrationError("Export filename does not match selected workflow.")
    adb.require_pair(source, target)
    parent = Path(parent).expanduser().resolve()
    if not parent.is_dir():
        raise MigrationError("Choose an existing private backup directory.")
    remote = BASE + name

    def checkpoint():
        if stop():
            raise MigrationError("Stopped; any local backup or destination copy is retained.")
        adb.require_pair(source, target)

    checkpoint()
    if name not in list_exports(adb, source, key):
        raise MigrationError("Export is no longer present in source Download.")
    # stat is a read-only shared-file probe. Fail closed on unexpected output.
    value = adb.shell(source, "stat", "-c", "%s", remote)
    if not value.isdecimal() or int(value) <= 0:
        raise MigrationError("Cannot establish a nonempty source export size.")
    size = int(value)
    if shutil.disk_usage(parent).free < 2 * size + MARGIN or adb.free(target) < size + MARGIN:
        raise MigrationError("Insufficient space for export copy and verification.")
    root = parent / ("Android-export-" + uuid.uuid4().hex[:12])
    root.mkdir(mode=0o700)
    local = root / name
    destination = None
    result = {
        "status": "incomplete",
        "adapter": key,
        "source": source,
        "target": target,
        "backup": str(root),
        "destination": None,
    }
    try:
        progress(0, 3 * size)
        report("Reading selected export from source…")
        adb.run("pull", remote, str(local), serial=source, timeout=None)
        if not local.is_file() or local.stat().st_size != size:
            raise MigrationError("Source size changed or read incomplete.")
        local.chmod(0o600)
        sha = digest(local)
        result.update(bytes=size, sha256=sha, validation=validate(key, local))
        progress(size, 3 * size)
        save_json(root / "manifest.json", result)
        checkpoint()
        if adb.free(target) < size + MARGIN:
            raise MigrationError("Destination storage changed.")
        folder = BASE + "Migration-" + root.name.removeprefix("Android-export-")
        adb.shell(target, "mkdir", "-p", BASE.rstrip("/"))
        adb.shell(target, "mkdir", folder)
        destination = folder + "/" + name
        result["destination"] = destination
        save_json(root / "manifest.json", result)
        report("Copying verified local export to destination…")
        adb.run("push", str(local), destination, serial=target, timeout=None)
        progress(2 * size, 3 * size)
        checkpoint()
        report("Reading destination file back for SHA-256 verification…")
        with tempfile.TemporaryDirectory(dir=root) as t:
            readback = Path(t) / "check"
            adb.run("pull", destination, str(readback), serial=target, timeout=None)
            if not readback.is_file() or readback.stat().st_size != size or digest(readback) != sha:
                raise MigrationError("Export read-back mismatch.")
        result["status"] = "file verified; import pending"
        save_json(root / "manifest.json", result)
        progress(3 * size, 3 * size)
        return result
    except Exception as e:
        result.update(error=str(e))
        save_json(root / "manifest.json", result)
        raise MigrationError(
            f'{e}\nBackup retained: {root}\nDestination: {destination or "not created"}'
        ) from e
