# SPDX-License-Identifier: GPL-3.0-or-later
"""Text and picture messages, old phone to new.

Reading them over USB works. Adding them doesn't: Android lets only the
default SMS app add messages. So TRANSLTR briefly installs its own small helper
app (android/transltr-sms-helper.apk) on the new phone, makes it the default
SMS app, has it add the messages, then puts the phone's own SMS app back and
uninstalls the helper. The old phone is only read.

If a run is cut short (cable pulled, computer off), the next run or
transltr-check puts the SMS app back first.
"""

import base64
import json
import os
import re
import shlex
from pathlib import Path

from engine import MigrationError
from personal import query

HELPER = Path(__file__).resolve().parent / "android" / "transltr-sms-helper.apk"
PACKAGE = "io.github.factionparadox.transltr.sms"
RUNNER = f"{PACKAGE}/.Import"
ROLE = "android.app.role.SMS"
BATCH_BYTES = 8 * 1024 * 1024  # message file size handed to the helper at a time
READ_PARTS = 40  # attachments read from the old phone per command
MARK = "@@TRANSLTR@@"

SMS_COLUMNS = ["address", "date", "date_sent", "type", "read", "seen", "status", "subject", "body"]
SMS_INTEGERS = {"date", "date_sent", "type", "read", "seen", "status"}
MMS_COLUMNS = [
    "msg_box",
    "date",
    "thread_id",
    "date_sent",
    "read",
    "seen",
    "sub",
    "sub_cs",
    "ct_t",
    "m_type",
    "m_id",
    "tr_id",
    "m_cls",
    "v",
    "pri",
    "m_size",
    "exp",
    "resp_st",
    "st",
    "d_rpt",
    "rr",
    "read_status",
    "ct_l",
    "text_only",
]
MMS_INTEGERS = {
    "msg_box",
    "date",
    "date_sent",
    "read",
    "seen",
    "sub_cs",
    "m_type",
    "v",
    "pri",
    "m_size",
    "exp",
    "resp_st",
    "st",
    "d_rpt",
    "rr",
    "read_status",
    "text_only",
}
ADDR_COLUMNS = ["address", "type", "charset"]
ADDR_INTEGERS = {"type", "charset"}
PART_COLUMNS = [
    "mid",
    "seq",
    "ct",
    "name",
    "chset",
    "cid",
    "cl",
    "fn",
    "cd",
    "ctt_s",
    "ctt_t",
    "text",
    "_data",
]
PART_INTEGERS = {"seq", "chset"}
TEXT_TYPES = {"text/plain", "application/smil"}


def typed(row, integers):
    out = {}
    for k, v in row.items():
        if v is None:
            continue
        if k in integers and re.fullmatch(r"-?\d+", v):
            v = int(v)
        out[k] = v
    return out


# ------------------------------------------------------------------ reading


def query_many(adb, serial, uris, columns):
    """The rows of many small provider URIs, a few commands in all: {uri: [row, ...]}."""
    found = {u: {} for u in uris}
    for col in columns:
        for i in range(0, len(uris), 200):
            chunk = uris[i : i + 200]
            lines = [
                f"echo {MARK}{n}; content query --uri {shlex.quote(u)} --projection _id:{col} 2>&1"
                for n, u in enumerate(chunk)
            ]
            out = adb.script(serial, "\n".join(lines) + "\n", timeout=1800)
            pieces = re.split(rf"^{re.escape(MARK)}(\d+)\n", out, flags=re.M)
            for n, text in zip(pieces[1::2], pieces[2::2]):
                rows = re.split(r"^Row: \d+ _id=(\d+), ", text, flags=re.M)
                for rid, body in zip(rows[1::2], rows[2::2]):
                    if body.endswith("\n"):
                        body = body[:-1]
                    if body.startswith(col + "="):
                        value = body[len(col) + 1 :]
                        found[chunk[int(n)]].setdefault(int(rid), {})[col] = (
                            None if value == "NULL" else value
                        )
    return {u: [rows[k] for k in sorted(rows)] for u, rows in found.items()}


def read_attachments(adb, serial, part_ids):
    """{part id: bytes} for attachments; ones the phone won't hand over are left out."""
    data = {}
    for i in range(0, len(part_ids), READ_PARTS):
        chunk = part_ids[i : i + READ_PARTS]
        lines = [
            f"echo {MARK}{p}; content read --uri content://mms/part/{p} 2>/dev/null | base64 -w 0; echo"
            for p in chunk
        ]
        out = adb.script(serial, "\n".join(lines) + "\n", timeout=1800)
        pieces = re.split(rf"^{re.escape(MARK)}(\d+)\n", out, flags=re.M)
        for p, text in zip(pieces[1::2], pieces[2::2]):
            try:
                raw = base64.b64decode(text.strip(), validate=True)
            except ValueError:
                continue
            if raw:
                data[int(p)] = raw
    return data


def conversation_members(adb, serial):
    """{thread id: [addresses]} from the old phone, or {} if it won't say."""
    try:
        threads = query(adb, serial, "content://mms-sms/conversations?simple=true", ["recipient_ids"])
        people = query(adb, serial, "content://mms-sms/canonical-addresses", ["address"])
    except MigrationError:
        return {}
    out = {}
    for tid, row in threads.items():
        ids = (row.get("recipient_ids") or "").split()
        addresses = [people.get(int(x), {}).get("address") for x in ids if x.isdigit()]
        if addresses and all(addresses):
            out[str(tid)] = addresses
    return out


def read_sms(adb, serial):
    return [
        dict(typed(r, SMS_INTEGERS), kind="sms")
        for r in query(adb, serial, "content://sms", SMS_COLUMNS, required=4).values()
    ]


def read_mms(adb, serial, report=lambda s: None):
    """Picture messages with their addresses, text and attachments, as helper records."""
    messages = query(adb, serial, "content://mms", MMS_COLUMNS, required=2)
    if not messages:
        return [], 0
    ids = sorted(messages)
    report(f"Text messages: reading {len(ids)} picture messages…")
    members = conversation_members(adb, serial)
    addrs = query_many(adb, serial, [f"content://mms/{i}/addr" for i in ids], ADDR_COLUMNS)
    parts = {}
    for pid, row in query(adb, serial, "content://mms/part", PART_COLUMNS).items():
        if row.get("mid") is not None:
            parts.setdefault(int(row["mid"]), []).append((pid, row))
    wanted = [
        pid
        for rows in parts.values()
        for pid, row in rows
        if row.get("ct") not in TEXT_TYPES and row.get("_data")
    ]
    blobs = read_attachments(adb, serial, wanted)
    records, missing = [], 0
    for i in ids:
        m = messages[i]
        rec = {"kind": "mms", "mms": typed({k: v for k, v in m.items() if k != "thread_id"}, MMS_INTEGERS)}
        if m.get("thread_id") in members:
            rec["recipients"] = members[m["thread_id"]]
        rec["addr"] = [typed(a, ADDR_INTEGERS) for a in addrs[f"content://mms/{i}/addr"]]
        rec["parts"] = []
        for pid, row in sorted(parts.get(i, []), key=lambda x: x[0]):
            p = typed({k: v for k, v in row.items() if k not in ("mid", "_data")}, PART_INTEGERS)
            if pid in blobs:
                p["data"] = base64.b64encode(blobs[pid]).decode()
            elif row.get("ct") not in TEXT_TYPES and row.get("_data"):
                missing += 1
            rec["parts"].append(p)
        records.append(rec)
    return records, missing


def sms_key(r):
    return ("sms", str(r.get("address")), str(r.get("date")), str(r.get("type")), r.get("body"))


def mms_key(r):
    return ("mms", str(r.get("date")), str(r.get("msg_box")), r.get("m_id"), r.get("sub"))


# ------------------------------------------------------------- the helper


def pending_file(serial):
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "transltr" / f"sms-app-{re.sub(r'[^A-Za-z0-9._-]', '_', serial)}.json"


def role_holder(adb, serial):
    try:
        out = adb.shell(serial, "cmd", "role", "get-role-holders", "--user", "0", ROLE)
    except MigrationError:
        out = adb.shell(serial, "settings", "get", "secure", "sms_default_application")
    out = out.strip().strip("[]").split(",")[0].split(";")[0].strip()
    return "" if out in ("", "null") else out


def installed(adb, serial):
    try:
        return bool(adb.shell(serial, "pm", "path", PACKAGE).strip())
    except MigrationError:
        return False


def instrument(adb, serial, file=None, probe=False):
    cmd = (
        ["am", "instrument", "-w"]
        + (["-e", "file", file] if file else [])
        + (["-e", "probe", "1"] if probe else [])
    )
    cmd.append(RUNNER)
    out = adb.raw(serial, shlex.join(cmd), timeout=1800)
    result = dict(re.findall(r"^INSTRUMENTATION_RESULT: (\w+)=(.*?)\s*$", out, re.M))
    if "error" in result or "dir" not in result:
        problem = result.get("error") or (out.strip().splitlines() or ["no reply"])[-1]
        raise MigrationError(f"The message helper on the new phone failed: {problem}")
    return result


def restore(adb, serial, old, report=lambda s: None):
    """Put the phone's own SMS app back and remove the helper. Safe to repeat."""
    problems = []
    try:
        holder = role_holder(adb, serial)
        if old and old != PACKAGE and holder != old:
            adb.shell(serial, "cmd", "role", "add-role-holder", "--user", "0", ROLE, old, timeout=60)
        elif not old and holder == PACKAGE:
            adb.shell(serial, "cmd", "role", "remove-role-holder", "--user", "0", ROLE, PACKAGE, timeout=60)
    except MigrationError as e:
        problems.append(str(e).splitlines()[0])
    try:
        if installed(adb, serial):
            adb.shell(serial, "pm", "uninstall", PACKAGE, timeout=120)
    except MigrationError as e:
        problems.append(str(e).splitlines()[0])
    try:
        now = role_holder(adb, serial)
    except MigrationError as e:
        now, problems = None, problems + [str(e).splitlines()[0]]
    if problems or (old and now != old) or now == PACKAGE or installed(adb, serial):
        raise MigrationError(
            "Couldn't put the new phone's own SMS app back as the default. On the new phone, go to "
            "Settings → Apps → Default apps → SMS app and choose it"
            + (f" ({old})" if old else "")
            + ", then uninstall “TRANSLTR messages” if it is still there."
            + (f" Detail: {problems[0]}" if problems else "")
        )
    pending_file(serial).unlink(missing_ok=True)
    report(
        "TRANSLTR's helper app is removed from the new phone"
        + (", and its own SMS app is the default." if old else ".")
    )


def recover(adb, serial, report=lambda s: None):
    """Undo an earlier run that was cut short. Returns True if there was anything to undo."""
    record = pending_file(serial)
    if not record.exists() and not installed(adb, serial):
        return False
    old = ""
    if record.exists():
        try:
            old = json.loads(record.read_text()).get("old", "")
        except (OSError, ValueError):
            pass
    report("Text messages: tidying up after an earlier run that was cut short…")
    restore(adb, serial, old, report)
    return True


class Helper:
    """`with Helper(adb, serial) as h:` — TRANSLTR's helper app is installed, with permission
    to add contacts, calls and calendar events, inside the block. With sms=True it is also
    the default SMS app inside the block."""

    def __init__(self, adb, serial, report=lambda s: None, sms=True):
        self.adb, self.serial, self.report, self.sms = adb, serial, report, sms

    def __enter__(self):
        adb, serial = self.adb, self.serial
        if not HELPER.is_file():
            raise MigrationError(f"The message helper app is missing ({HELPER}). Reinstall TRANSLTR.")
        recover(adb, serial, self.report)
        self.old = role_holder(adb, serial)
        record = pending_file(serial)
        record.parent.mkdir(parents=True, exist_ok=True)
        record.write_text(json.dumps({"old": self.old}))
        try:
            self.report("Installing TRANSLTR's helper app on the new phone for a moment…")
            # -g grants the permissions it asks for: contacts, call history, calendars.
            out = adb.run("install", "-r", "-g", str(HELPER), serial=serial, timeout=300)
            if "Success" not in out.splitlines() or not installed(adb, serial):
                raise MigrationError("The new phone wouldn't install TRANSLTR's helper app: " + out)
            if not self.sms:
                self.info = instrument(adb, serial)
                self.dir = self.info["dir"]
                return self
            try:
                adb.shell(serial, "cmd", "role", "add-role-holder", "--user", "0", ROLE, PACKAGE, timeout=60)
            except MigrationError as e:
                raise MigrationError(
                    "The new phone wouldn't let TRANSLTR's message helper be the SMS app for a moment, "
                    "so messages weren't added. " + str(e).splitlines()[0]
                ) from e
            if role_holder(adb, serial) != PACKAGE:
                raise MigrationError(
                    "The new phone wouldn't let TRANSLTR's message helper be the SMS app for a moment, "
                    "so messages weren't added."
                )
            self.info = instrument(adb, serial)
            self.dir = self.info["dir"]
            return self
        except BaseException:
            self.__exit__(None, None, None)
            raise

    def probe(self):
        """Add one test message and delete it again, proving messages can be added."""
        try:
            r = instrument(self.adb, self.serial, probe=True)
        except MigrationError as e:
            raise MigrationError(
                f"{e} (Android says the default SMS app is {self.info.get('default')}; "
                f"write permission {self.info.get('write_sms')})"
            ) from e
        if r.get("probe") != "ok":
            raise MigrationError(
                f"The test message wasn't deleted: {r.get('probe')}. Delete it in your SMS app."
            )
        return r

    def add(self, name, data):
        """Hand one file of messages to the helper; returns its INSTRUMENTATION_RESULT values."""
        path = f"{self.dir.rstrip('/')}/{name}"
        self.adb.binary_input(self.serial, f"cat > {shlex.quote(path)}", data, timeout=900)
        try:
            return instrument(self.adb, self.serial, name)
        finally:
            self.adb.raw(self.serial, f"rm -f {shlex.quote(path)}", timeout=60)

    def __exit__(self, kind, value, tb):
        try:
            restore(self.adb, self.serial, self.old, self.report)
        except MigrationError as e:
            if kind is None:
                raise
            self.report(str(e))  # don't hide the error that got us here
        return False


def deliver(adb, target, records, name, report=lambda s: None, sms=False):
    """Have the helper add these records; {'copied', 'failed', 'problem'}."""
    done = failed = 0
    problem = None
    with Helper(adb, target, report, sms=sms) as h:
        if sms:
            h.probe()
        for n, data in enumerate(batches(records), 1):
            r = h.add(f"batch-{n}.jsonl", data)
            done += int(r.get("copied", 0))
            failed += int(r.get("failed", 0))
            problem = problem or r.get("problem")
            report(f"{name}: {done} of {len(records)} added…")
    return {"copied": done, "failed": failed, "problem": problem}


def batches(records):
    batch, size = [], 0
    for r in records:
        line = (json.dumps(r, ensure_ascii=False) + "\n").encode("utf-8")
        if batch and size + len(line) > BATCH_BYTES:
            yield b"".join(batch)
            batch, size = [], 0
        batch.append(line)
        size += len(line)
    if batch:
        yield b"".join(batch)


def read_messages(adb, source, report=lambda s: None):
    """Every text and picture message on the phone: (helper records, attachments that couldn't be read)."""
    sms = read_sms(adb, source)
    try:
        mms, missing = read_mms(adb, source, report)
    except MigrationError as e:
        report(f"Text messages: picture messages can't be read on the old phone ({str(e).splitlines()[0]}).")
        mms, missing = [], 0
    return sms + mms, missing


def new_messages(adb, target, records):
    """The messages the target phone doesn't already have."""
    existing = {
        sms_key(r) for r in query(adb, target, "content://sms", ["address", "date", "type", "body"]).values()
    }
    try:
        existing |= {
            mms_key(r)
            for r in query(adb, target, "content://mms", ["date", "msg_box", "m_id", "sub"]).values()
        }
    except MigrationError:
        pass  # a phone that won't list picture messages: none are treated as present
    return [r for r in records if (sms_key(r) if r["kind"] == "sms" else mms_key(r["mms"])) not in existing]


def send_messages(adb, target, found, todo, missing, report=lambda s: None):
    """Add `todo` through the helper (as the SMS app, briefly) and return the usual summary."""
    out = (
        deliver(adb, target, todo, "Texts", report, sms=True)
        if todo
        else {"copied": 0, "failed": 0, "problem": None}
    )
    result = {"found": found, "copied": out["copied"], "already": found - len(todo), "failed": out["failed"]}
    if missing:
        result["note"] = f"{missing} picture attachments couldn't be read on the old phone"
    if out["problem"]:
        result["problem"] = out["problem"]
    return result


def copy_messages(adb, source, target, report=lambda s: None):
    found, missing = read_messages(adb, source, report)
    todo = new_messages(adb, target, found)
    report(f"Text messages: {len(found)} on the old phone, {len(found) - len(todo)} already there.")
    return send_messages(adb, target, len(found), todo, missing, report)
