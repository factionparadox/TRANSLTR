#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""A stand-in for Android's `content` command, for the fake phones.

Providers live in /phone/providers.json. It supports what TRANSLTR uses:
query with --projection, simple --where clauses and --sort, and insert with
--bind. Like a real phone it can refuse text message writes from anything
but the default SMS app (when /phone/sms_blocked exists).
"""

import json
import os
import re
import sys

STORE = "/phone/providers.json"
SCHEMA = {
    "com.android.contacts/data": ["raw_contact_id", "mimetype", "is_primary", "is_super_primary"]
    + [f"data{i}" for i in range(1, 16)],
    "com.android.contacts/raw_contacts": ["sync1", "account_name", "account_type", "deleted"],
    "call_log/calls": [
        "number",
        "date",
        "duration",
        "type",
        "new",
        "presentation",
        "features",
        "countryiso",
        "geocoded_location",
        "numbertype",
        "numberlabel",
        "name",
    ],
    "com.android.calendar/calendars": [
        "account_name",
        "account_type",
        "name",
        "calendar_displayName",
        "calendar_color",
        "calendar_access_level",
        "ownerAccount",
        "visible",
        "sync_events",
    ],
    "com.android.calendar/events": [
        "calendar_id",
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
        "uid2445",
    ],
    "com.android.calendar/reminders": ["event_id", "minutes", "method"],
    "sms": ["address", "date", "date_sent", "type", "read", "seen", "status", "subject", "body", "thread_id"],
    "mms": [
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
    ],
    "mms/addr": ["msg_id", "address", "type", "charset"],
    "mms/part": [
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
    ],
    "mms-sms/conversations": ["recipient_ids"],
    "mms-sms/canonical-addresses": ["address"],
}
# content://mms/<id>/addr and content://mms/<id>/part are that message's rows of these tables.
OWNED = {"addr": ("mms/addr", "msg_id"), "part": ("mms/part", "mid")}


def fail(msg):
    print(f"Error while accessing provider:{msg}", file=sys.stderr)
    sys.exit(1)


def table_of(uri):
    """(table, query parameters, the owning message's column and id or None, row id or None)"""
    m = re.match(r"content://([^?]+)(\?(.*))?$", uri)
    if not m:
        fail(f"unknown uri {uri}")
    path, params = m[1], (m[3] or "")
    owned = re.fullmatch(r"mms/(\d+)/(addr|part)", path)
    if owned:
        table, col = OWNED[owned[2]]
        return table, params, (col, owned[1]), None
    single = re.fullmatch(r"(mms/part)/(\d+)", path)
    if single:
        return single[1], params, None, single[2]
    if path not in SCHEMA:
        fail(f"unknown uri {uri}")
    return path, params, None, None


def matches(row, where):
    if not where:
        return True
    for clause in re.split(r"\s+AND\s+", where):
        m = re.fullmatch(r"(\w+)\s*(=|LIKE)\s*'?(.*?)'?", clause.strip())
        if not m:
            fail(f"unsupported where {where}")
        col, op, val = m.groups()
        have = row.get(col)
        have = "" if have is None else str(have)
        if op == "LIKE":
            if not have.startswith(val.rstrip("%")):
                return False
        elif have != val:
            return False
    return True


def main(args):
    store = json.load(open(STORE)) if os.path.exists(STORE) else {}
    command, opts, binds = args[0], {}, []
    i = 1
    while i < len(args):
        if args[i] == "--bind":
            binds.append(args[i + 1])
        else:
            opts[args[i]] = args[i + 1]
        i += 2
    table, params, owner, single = table_of(opts["--uri"])
    data = store.setdefault(table, {"next": 1, "rows": {}})
    columns = SCHEMA[table]
    if owner:
        clause = f"{owner[0]}={owner[1]}"
        opts["--where"] = f"{opts['--where']} AND {clause}" if opts.get("--where") else clause
    if command == "read":
        row = data["rows"].get(single or "")
        if row is None or "_bin" not in row:
            fail(" no such file")
        import base64

        sys.stdout.buffer.write(base64.b64decode(row["_bin"]))
        return
    if command == "query":
        projection = opts.get("--projection", "_id:" + ":".join(columns)).split(":")
        for col in projection:
            if col != "_id" and col not in columns:
                fail(f" no such column: {col}")
        rows = [
            (int(k), r) for k, r in data["rows"].items() if matches(dict(r, _id=int(k)), opts.get("--where"))
        ]
        rows.sort()
        if not rows:
            print("No result found.")
            return
        for n, (rid, row) in enumerate(rows):
            full = dict(row, _id=rid)
            values = ", ".join(f"{c}={'NULL' if full.get(c) is None else full.get(c)}" for c in projection)
            print(f"Row: {n} {values}")
    elif command == "insert":
        row = {}
        for b in binds:
            col, kind, value = b.split(":", 2)
            if col not in columns:
                fail(f" no such column: {col}")
            row[col] = None if kind == "n" else (int(value) if kind in "il" else value)
        if table in ("sms", "mms", "mms/addr", "mms/part"):
            return  # silently ignored: Android only lets the default SMS app add messages
        if table.startswith(("com.android.contacts/", "call_log/", "com.android.calendar/")):
            # What the Fairphone 6 on Android 16 does: USB debugging may read these, not add to them.
            fail(" java.lang.SecurityException: Permission Denial: writing from the shell")
        if owner:
            row[owner[0]] = int(owner[1])
        if table == "com.android.contacts/raw_contacts" and "caller_is_syncadapter=true" not in params:
            row.pop("sync1", None)
        if table == "com.android.contacts/data" and str(row.get("raw_contact_id")) not in data_ids(store):
            fail(" raw_contact_id required")
        if table == "com.android.calendar/events":
            if (
                not row.get("calendar_id")
                or row.get("dtstart") is None
                or not (row.get("dtend") or row.get("duration"))
            ):
                fail(" calendar_id, dtstart and dtend or duration are required")
            if row.get("rrule") and not row.get("duration"):
                fail(" repeating events need a duration")
        data["rows"][str(data["next"])] = row
        data["next"] += 1
        json.dump(store, open(STORE, "w"))
    else:
        fail(f"unsupported command {command}")


def data_ids(store):
    return set(store.get("com.android.contacts/raw_contacts", {}).get("rows", {}))


if __name__ == "__main__":
    main(sys.argv[1:])
