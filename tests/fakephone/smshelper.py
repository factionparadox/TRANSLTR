#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Stand-in for TRANSLTR's Android message helper (android/sms-helper/.../Import.java)
when `am instrument` runs it on a fake phone. It does what the real one does:
reports its folder and what Android says, adds each message line by line and
reads it back, can add-and-delete one test message (probe), and never changes
existing messages. Android ignores its writes unless it is the SMS role holder.

/phone/default_lies makes "which app is the default" answer wrongly, as the
Fairphone 6 on Android 16 did."""

import base64
import json
import os
import sys

PACKAGE = "io.github.factionparadox.transltr.sms"
DIR = f"/storage/emulated/0/Android/data/{PACKAGE}/files"
STORE = "/phone/providers.json"
SMS = ["address", "date", "date_sent", "type", "read", "seen", "status", "subject", "body"]
MMS = [
    "msg_box",
    "date",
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
ADDR = ["address", "type", "charset"]
PART = ["seq", "ct", "name", "chset", "cid", "cl", "fn", "cd", "ctt_s", "ctt_t", "text"]
IGNORED = "Android ignored the message (it only accepts them from the default SMS app)"


def out(**values):
    for k, v in values.items():
        print(f"INSTRUMENTATION_RESULT: {k}={v}")
    print("INSTRUMENTATION_CODE: " + ("0" if "error" in values else "-1"))


def pick(o, allowed):
    return {k: o[k] for k in allowed if o.get(k) is not None}


def add(store, table, row):
    t = store.setdefault(table, {"next": 1, "rows": {}})
    rid = t["next"]
    t["rows"][str(rid)] = row
    t["next"] += 1
    return rid


CALL = [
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
]
DATA = ["mimetype", "is_primary", "is_super_primary"] + [f"data{i}" for i in range(1, 15)]
EVENT = [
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
    "accessLevel",
    "eventStatus",
    "hasAlarm",
    "uid2445",
]


def granted():
    if not os.path.exists(f"/phone/granted-{PACKAGE}"):
        raise PermissionError("java.lang.SecurityException: Permission Denial (not granted)")


def calendar(store):
    for cid, row in store.get("com.android.calendar/calendars", {}).get("rows", {}).items():
        if row.get("account_name") == "TRANSLTR" and row.get("account_type") == "LOCAL":
            return int(cid)
    return add(
        store,
        "com.android.calendar/calendars",
        {
            "account_name": "TRANSLTR",
            "account_type": "LOCAL",
            "name": "From the old phone",
            "calendar_displayName": "From the old phone",
        },
    )


def other(store, o):
    """Contacts, calls and events, as Import.java adds them."""
    granted()
    kind = o["kind"]
    if kind == "contact":
        rid = add(store, "com.android.contacts/raw_contacts", {"sync1": o["marker"]})
        for r in o["rows"]:
            add(store, "com.android.contacts/data", dict(pick(r, DATA), raw_contact_id=rid))
    elif kind == "call":
        add(store, "call_log/calls", pick(o, CALL))
    elif kind == "event":
        e = dict(pick(o["event"], EVENT), calendar_id=calendar(store))
        if e.get("dtstart") is None or not (e.get("dtend") or e.get("duration")):
            raise ValueError("event refused")
        if e.get("rrule") and not e.get("duration"):
            raise ValueError("repeating events need a duration")
        eid = add(store, "com.android.calendar/events", e)
        for r in o.get("reminders", []):
            add(store, "com.android.calendar/reminders", dict(pick(r, ["minutes", "method"]), event_id=eid))
    else:
        raise ValueError(f"unknown record {kind}")


def main(file, probe):
    os.makedirs(DIR, exist_ok=True)
    holder = open("/phone/sms_role").read().strip() if os.path.exists("/phone/sms_role") else ""
    allowed = holder == PACKAGE
    said = "null" if os.path.exists("/phone/default_lies") else (holder or "null")
    info = dict(dir=DIR, default=said, write_sms=0 if allowed else 1)
    if probe:
        if not allowed:
            return out(**info, error="java.lang.Exception: " + IGNORED)
        info["probe"] = "ok"  # added, read back and deleted: nothing left behind
    if file is None:
        return out(**info, copied=0, failed=0)
    store = json.load(open(STORE)) if os.path.exists(STORE) else {}
    copied = failed = 0
    problem = None
    for line in open(os.path.join(DIR, file), encoding="utf-8"):
        if not line.strip():
            continue
        try:
            o = json.loads(line)
            if o.get("kind") in ("contact", "call", "event"):
                other(store, o)
                copied += 1
                continue
            if not allowed:
                raise ValueError(IGNORED)
            if o.get("kind") == "mms":
                people = o.get("recipients") or [
                    a["address"]
                    for a in o.get("addr", [])
                    if a.get("address") not in (None, "", "insert-address-token")
                    and ((a.get("type") == 137) == (o["mms"].get("msg_box", 1) == 1))
                ]
                if not people:
                    raise ValueError("picture message without any phone numbers")
                mid = add(store, "mms", dict(pick(o["mms"], MMS), thread_id=" ".join(sorted(people))))
                for a in o.get("addr", []):
                    add(store, "mms/addr", dict(pick(a, ADDR), msg_id=mid))
                for p in o.get("parts", []):
                    row = dict(pick(p, PART), mid=mid)
                    if "data" in p:
                        base64.b64decode(p["data"], validate=True)
                        row["_bin"] = p["data"]
                        row["_data"] = f"/data/user_de/0/com.android.providers.telephony/app_parts/PART_{mid}"
                    add(store, "mms/part", row)
            else:
                if "address" not in o:
                    raise ValueError("message refused")
                add(store, "sms", pick(o, SMS))
            copied += 1
        except Exception as e:
            failed += 1
            problem = problem or f"java.lang.Exception: {e}"
    json.dump(store, open(STORE, "w"))
    values = dict(info, copied=copied, failed=failed)
    if problem:
        values["problem"] = problem
    out(**values)


if __name__ == "__main__":
    a = sys.argv[1:]
    opts = {a[i + 1]: a[i + 2] for i in range(len(a) - 2) if a[i] == "-e"}
    main(opts.get("file"), opts.get("probe") == "1")
