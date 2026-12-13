# SPDX-License-Identifier: GPL-3.0-or-later
"""Contacts, call history, calendars and text messages, copied phone to phone.

They are read from the old phone's content providers with Android's `content`
command over USB. Android 16 doesn't let that command add records, so on the
new phone TRANSLTR's helper app (see texts.py) adds them, with the permissions
TRANSLTR grants it while it is installed.

Nothing is ever deleted or changed on either phone; records are only added
to the new phone. Each added record carries a marker of where it came from
(or is matched on its own details), so running this again does not make
duplicates.
"""

import re
import shlex

from engine import MigrationError

ROW = re.compile(r"^Row: (\d+) _id=(\d+), ", re.M)

CONTACT_COLUMNS = ["raw_contact_id", "mimetype", "is_primary", "is_super_primary"] + [
    f"data{i}" for i in range(1, 15)
]
CONTACT_INTEGERS = {"is_primary", "is_super_primary"}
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


def typed(row, integers):
    out = {}
    for k, v in row.items():
        if v is None:
            continue
        if k in integers and re.fullmatch(r"-?\d+", v):
            v = int(v)
        out[k] = v
    return out


def deliver(adb, target, records, name, report):
    from texts import deliver as run  # texts uses query() from here

    return run(adb, target, records, name, report)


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
    records = [
        {
            "kind": "contact",
            "marker": f"transltr:{source}:{rid}",
            "rows": [
                typed({k: v for k, v in r.items() if k != "raw_contact_id"}, CONTACT_INTEGERS) for r in rows
            ],
        }
        for rid, rows in todo.items()
    ]
    out = deliver(adb, target, records, "Contacts", report) if records else {"copied": 0, "failed": 0}
    result = {
        "found": len(raw),
        "copied": out["copied"],
        "already": len(raw) - len(todo),
        "failed": out["failed"],
    }
    if out.get("problem"):
        result["problem"] = out["problem"]
    return result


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
    records = [dict(typed(c, CALL_INTEGERS), kind="call", new=0) for c in todo]
    out = deliver(adb, target, records, "Call history", report) if records else {"copied": 0, "failed": 0}
    result = {
        "found": len(calls),
        "copied": out["copied"],
        "already": len(calls) - len(todo),
        "failed": out["failed"],
    }
    if out.get("problem"):
        result["problem"] = out["problem"]
    return result


# ---------------------------------------------------------------- calendars


def local_calendar(adb, target):
    """The id of the new phone's TRANSLTR calendar, or None before the helper has made it."""
    where = f"account_name='{LOCAL_CALENDAR}' AND account_type='LOCAL'"
    found = query(adb, target, "content://com.android.calendar/calendars", ["name"], where)
    return min(found) if found else None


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
    present = set()
    if calendar is not None:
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
    records = []
    for eid, e in todo.items():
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
        values.update(uid2445=f"transltr:{source}:{eid}", eventTimezone=values.get("eventTimezone") or "UTC")
        reminders = [
            typed({"minutes": r["minutes"], "method": r["method"]}, {"minutes", "method"})
            for r in by_event.get(eid, [])
        ]
        records.append({"kind": "event", "event": typed(values, EVENT_INTEGERS), "reminders": reminders})
    out = deliver(adb, target, records, "Calendars", report) if records else {"copied": 0, "failed": 0}
    result = {
        "found": len(events),
        "copied": out["copied"],
        "already": len(events) - len(todo),
        "failed": out["failed"],
    }
    if out.get("problem"):
        result["problem"] = out["problem"]
    return result


# ---------------------------------------------------------------- text messages


def copy_messages(adb, source, target, report=lambda s: None):
    from texts import copy_messages as copy  # texts uses query() from here

    return copy(adb, source, target, report)


CATEGORIES = {
    "contacts": ("Contacts", copy_contacts),
    "calls": ("Call history", copy_calls),
    "calendars": ("Calendars", copy_calendars),
    "messages": ("Texts & picture messages", copy_messages),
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
        if r.get("problem"):
            text += f" ({r['problem'][:120]})"
    if r.get("note"):
        text += f"; {r['note']}"
    return text
