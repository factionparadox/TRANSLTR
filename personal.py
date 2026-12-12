# SPDX-License-Identifier: GPL-3.0-or-later
"""Contacts, call history, calendars and text messages, copied phone to phone.

Android keeps these in content providers. Its debugging shell may read and
write them with the `content` command, so nothing has to be installed on
either phone. Phone makers can restrict this, so every category reports
whether it worked, and anything blocked is left to the guided export.

Nothing is ever deleted or changed on either phone; records are only added
to the new phone. Each added record carries a marker of where it came from
(or is matched on its own details), so running this again does not make
duplicates.
"""

import re
import shlex

from engine import MigrationError

ROW = re.compile(r"^Row: (\d+) _id=(\d+), ", re.M)
BATCH = 80  # records written per phone command

CONTACT_COLUMNS = ["raw_contact_id", "mimetype", "is_primary", "is_super_primary"] + [
    f"data{i}" for i in range(1, 15)
]
# Group memberships point at groups that don't exist on the new phone; photos are blobs.
SKIP_MIMETYPES = {
    "vnd.android.cursor.item/group_membership",
    "vnd.android.cursor.item/photo",
}
CALL_COLUMNS = [
    "number",
    "date",
    "duration",
    "type",
    "presentation",
    "features",
    "countryiso",
    "geocoded_location",
    "numbertype",
    "numberlabel",
    "name",
]
CALL_INTEGERS = {"date", "duration", "type", "presentation", "features", "numbertype"}
EVENT_COLUMNS = [
    "title",
    "description",
    "eventLocation",
    "dtstart",
    "dtend",
    "duration",
    "allDay",
    "rrule",
    "rdate",
    "exrule",
    "exdate",
    "eventTimezone",
    "eventEndTimezone",
    "availability",
    "deleted",
]
EVENT_INTEGERS = {"dtstart", "dtend", "allDay", "availability"}
SMS_COLUMNS = ["address", "date", "date_sent", "type", "read", "seen", "status", "subject", "body"]
SMS_INTEGERS = {"date", "date_sent", "type", "read", "seen", "status"}
LOCAL_CALENDAR = "TRANSLTR"


def query(adb, serial, uri, columns, where=None, required=1):
    """Rows of a content provider as dicts keyed by _id, one column per command.

    One column per query keeps parsing exact: everything after "col=" up to the
    next row is the value, commas and line breaks included. The first `required`
    columns must exist; later ones that a phone lacks are skipped.
    """
    rows = {}
    for n, col in enumerate(columns):
        cmd = ["content", "query", "--uri", uri, "--projection", "_id:" + col, "--sort", "_id"]
        if where:
            cmd += ["--where", where]
        try:
            text = adb.raw(serial, shlex.join(cmd), timeout=600)
        except MigrationError as e:  # some phones exit with an error status, some just print it
            if getattr(e, "code", None) in (None, 255):
                raise
            text = str(e)
        if text.strip() in ("", "No result found."):
            return {}
        if not text.startswith("Row: "):
            if n >= required and "column" in text.lower():
                continue  # this phone's provider has no such column
            raise MigrationError(f"The phone refused to share {uri}: {text.splitlines()[0][:160]}")
        starts = list(ROW.finditer(text))
        for i, m in enumerate(starts):
            end = starts[i + 1].start() if i + 1 < len(starts) else len(text)
            body = text[m.end() : end]
            if body.endswith("\n"):
                body = body[:-1]
            if not body.startswith(col + "="):
                raise MigrationError(f"Unexpected reply from the phone for {uri}.")
            value = body[len(col) + 1 :]
            rows.setdefault(int(m[2]), {})[col] = None if value == "NULL" else value
    return rows


def bind(col, value, integer=False):
    kind = "i" if integer else "s"
    if integer:
        value = str(int(float(value)))
    return shlex.quote(f"{col}:{kind}:{value}")


def insert(uri, values, integers=()):
    binds = " ".join(f"--bind {bind(k, v, k in integers)}" for k, v in values.items() if v is not None)
    return f"content insert --uri {shlex.quote(uri)} {binds}"


def run_script(adb, serial, lines):
    """Run insert commands; each record prints OK or FAIL so the result is checked."""
    out = adb.script(serial, "\n".join(lines) + "\n", timeout=1800)
    return out.split().count("OK"), out.split().count("FAIL")


# ---------------------------------------------------------------- contacts


def copy_contacts(adb, source, target, report=lambda s: None):
    data = query(adb, source, "content://com.android.contacts/data", CONTACT_COLUMNS, required=2)
    raw = {}
    for row in data.values():
        if row.get("mimetype") in SKIP_MIMETYPES or not row.get("raw_contact_id"):
            continue
        raw.setdefault(row["raw_contact_id"], []).append(row)
    present = {
        r.get("sync1")
        for r in query(
            adb, target, "content://com.android.contacts/raw_contacts", ["sync1"], "sync1 LIKE 'transltr:%'"
        ).values()
    }
    todo = {rid: rows for rid, rows in raw.items() if f"transltr:{source}:{rid}" not in present}
    report(f"Contacts: {len(raw)} on the old phone, {len(raw) - len(todo)} already copied.")
    done = failed = 0
    items = list(todo.items())
    for i in range(0, len(items), BATCH):
        lines = []
        for rid, rows in items[i : i + BATCH]:
            marker = f"transltr:{source}:{rid}"
            # Written as a sync adapter so the marker column is kept.
            lines.append(
                f"{insert('content://com.android.contacts/raw_contacts?caller_is_syncadapter=true', {'sync1': marker})}"
                " >/dev/null 2>&1"
            )
            lines.append(
                "id=$(content query --uri content://com.android.contacts/raw_contacts --projection _id "
                f"--where \"sync1='{marker}'\" | sed -n 's/^Row: [0-9]* _id=\\([0-9]*\\).*/\\1/p' | head -n 1)"
            )
            parts = []
            for row in rows:
                values = {k: v for k, v in row.items() if k != "raw_contact_id"}
                parts.append(
                    insert(
                        "content://com.android.contacts/data", values, {"is_primary", "is_super_primary"}
                    ).replace("content insert", 'content insert --bind raw_contact_id:i:"$id"', 1)
                    + " >/dev/null 2>&1 || ok=0"
                )
            lines.append(
                'if [ -n "$id" ]; then ok=1; '
                + "; ".join(parts or [":"])
                + "; [ $ok = 1 ] && echo OK || echo FAIL; else echo FAIL; fi"
            )
        ok, bad = run_script(adb, target, lines)
        done += ok
        failed += bad
    return {"found": len(raw), "copied": done, "already": len(raw) - len(todo), "failed": failed}


# ---------------------------------------------------------------- call history


def copy_calls(adb, source, target, report=lambda s: None):
    calls = list(query(adb, source, "content://call_log/calls", CALL_COLUMNS, required=4).values())
    key = lambda r: (r.get("number"), r.get("date"), r.get("duration"), r.get("type"))
    existing = {
        key(r)
        for r in query(
            adb, target, "content://call_log/calls", ["number", "date", "duration", "type"]
        ).values()
    }
    todo = [c for c in calls if key(c) not in existing]
    report(f"Call history: {len(calls)} calls on the old phone, {len(calls) - len(todo)} already there.")
    done = failed = 0
    for i in range(0, len(todo), BATCH):
        lines = [
            f"{insert('content://call_log/calls', dict(c, new='0'), CALL_INTEGERS | {'new'})} >/dev/null 2>&1 && echo OK || echo FAIL"
            for c in todo[i : i + BATCH]
        ]
        ok, bad = run_script(adb, target, lines)
        done += ok
        failed += bad
    added = len(query(adb, target, "content://call_log/calls", ["date"])) - len(existing)
    if todo and added <= 0:
        raise MigrationError("The new phone did not accept call history from the computer.")
    return {"found": len(calls), "copied": done, "already": len(calls) - len(todo), "failed": failed}


# ---------------------------------------------------------------- calendars


def local_calendar(adb, target):
    """The new phone's TRANSLTR calendar, created as a local calendar if needed."""
    uri = (
        "content://com.android.calendar/calendars?caller_is_syncadapter=true"
        f"&account_name={LOCAL_CALENDAR}&account_type=LOCAL"
    )
    where = f"account_name='{LOCAL_CALENDAR}' AND account_type='LOCAL'"
    found = query(adb, target, "content://com.android.calendar/calendars", ["name"], where)
    if not found:
        values = {
            "account_name": LOCAL_CALENDAR,
            "account_type": "LOCAL",
            "name": "From the old phone",
            "calendar_displayName": "From the old phone",
            "calendar_color": "-12627531",
            "calendar_access_level": "700",
            "ownerAccount": LOCAL_CALENDAR,
            "visible": "1",
            "sync_events": "1",
        }
        adb.raw(
            target, insert(uri, values, {"calendar_color", "calendar_access_level", "visible", "sync_events"})
        )
        found = query(adb, target, "content://com.android.calendar/calendars", ["name"], where)
        if not found:
            raise MigrationError("The new phone did not accept a calendar from the computer.")
    return min(found)


def copy_calendars(adb, source, target, report=lambda s: None):
    events = {
        i: e
        for i, e in query(
            adb, source, "content://com.android.calendar/events", EVENT_COLUMNS, required=4
        ).items()
        if e.get("deleted") in (None, "0") and e.get("dtstart")
    }
    reminders = query(
        adb, source, "content://com.android.calendar/reminders", ["event_id", "minutes", "method"]
    )
    calendar = local_calendar(adb, target)
    present = {
        e.get("uid2445")
        for e in query(
            adb, target, "content://com.android.calendar/events", ["uid2445"], f"calendar_id={calendar}"
        ).values()
    }
    todo = {i: e for i, e in events.items() if f"transltr:{source}:{i}" not in present}
    report(f"Calendars: {len(events)} events on the old phone, {len(events) - len(todo)} already copied.")
    by_event = {}
    for r in reminders.values():
        by_event.setdefault(int(r["event_id"]), []).append(r)
    done = failed = 0
    items = list(todo.items())
    for i in range(0, len(items), BATCH):
        lines = []
        for eid, e in items[i : i + BATCH]:
            marker = f"transltr:{source}:{eid}"
            values = {k: v for k, v in e.items() if k != "deleted"}
            if values.get("rrule") or values.get("rdate"):
                # Android wants a duration, not an end time, for repeating events.
                if not values.get("duration"):
                    start, end = int(values["dtstart"]), int(values.get("dtend") or 0)
                    values["duration"] = (
                        f"P{max(1, (end - start) // 1000)}S"
                        if end > start
                        else ("P1D" if values.get("allDay") == "1" else "PT1H")
                    )
                values.pop("dtend", None)
            else:
                values.pop("duration", None)
                if not values.get("dtend"):
                    values["dtend"] = str(
                        int(values["dtstart"]) + (86400000 if values.get("allDay") == "1" else 3600000)
                    )
            values.update(
                calendar_id=str(calendar), uid2445=marker, eventTimezone=values.get("eventTimezone") or "UTC"
            )
            line = f"{insert('content://com.android.calendar/events', values, EVENT_INTEGERS | {'calendar_id'})} >/dev/null 2>&1"
            rem = []
            for r in by_event.get(eid, []):
                rem.append(
                    insert(
                        "content://com.android.calendar/reminders",
                        {"minutes": r["minutes"], "method": r["method"]},
                        {"minutes", "method"},
                    ).replace("content insert", 'content insert --bind event_id:i:"$id"', 1)
                    + " >/dev/null 2>&1"
                )
            find = (
                "id=$(content query --uri content://com.android.calendar/events --projection _id "
                f"--where \"uid2445='{marker}'\" | sed -n 's/^Row: [0-9]* _id=\\([0-9]*\\).*/\\1/p' | head -n 1)"
            )
            lines.append(
                f"if {line}; then {find}; "
                + "; ".join(rem or [":"])
                + '; [ -n "$id" ] && echo OK || echo FAIL; else echo FAIL; fi'
            )
        ok, bad = run_script(adb, target, lines)
        done += ok
        failed += bad
    return {"found": len(events), "copied": done, "already": len(events) - len(todo), "failed": failed}


# ---------------------------------------------------------------- text messages


def copy_messages(adb, source, target, report=lambda s: None):
    messages = list(query(adb, source, "content://sms", SMS_COLUMNS, required=4).values())
    key = lambda r: (r.get("address"), r.get("date"), r.get("type"), r.get("body"))
    existing = {
        key(r) for r in query(adb, target, "content://sms", ["address", "date", "type", "body"]).values()
    }
    todo = [m for m in messages if key(m) not in existing]
    report(f"Text messages: {len(messages)} on the old phone, {len(messages) - len(todo)} already there.")
    done = failed = 0
    for i in range(0, len(todo), BATCH):
        lines = [
            f"{insert('content://sms', m, SMS_INTEGERS)} >/dev/null 2>&1 && echo OK || echo FAIL"
            for m in todo[i : i + BATCH]
        ]
        ok, bad = run_script(adb, target, lines)
        done += ok
        failed += bad
        if i == 0 and todo:
            # Android quietly ignores message writes from anything but the default SMS app.
            if len(query(adb, target, "content://sms", ["date"])) <= len(existing):
                raise MigrationError(
                    "The new phone only accepts text messages from its SMS app. "
                    "Use Contacts, messages & more… → SMS and MMS instead."
                )
    return {"found": len(messages), "copied": done, "already": len(messages) - len(todo), "failed": failed}


CATEGORIES = {
    "contacts": ("Contacts", copy_contacts),
    "calls": ("Call history", copy_calls),
    "calendars": ("Calendars", copy_calendars),
    "messages": ("Text messages", copy_messages),
}


def copy_personal(adb, source, target, which, report=lambda s: None, stop=lambda: False):
    """Copy each chosen category; a blocked one is reported, not fatal to the others."""
    results = {}
    for key in which:
        if stop():
            break
        name, copy = CATEGORIES[key]
        report(f"{name}: reading the old phone…")
        try:
            r = copy(adb, source, target, report)
            r["status"] = "copied" if not r["failed"] else "partly copied"
        except Exception as e:  # one blocked category must not stop the others
            r = {"status": "not copied", "detail": str(e).split("\n")[0] or type(e).__name__}
        results[key] = r
        report(f"{name}: {summary_line(r)}")
    return results


def summary_line(r):
    if r["status"] == "not copied":
        return "not copied — " + r["detail"]
    text = f"{r['copied']} copied"
    if r["already"]:
        text += f", {r['already']} were already there"
    if r["failed"]:
        text += f", {r['failed']} could not be added"
    return text
