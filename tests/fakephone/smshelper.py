#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Stand-in for TRANSLTR's Android message helper (android/sms-helper/.../Import.java)
when `am instrument` runs it on a fake phone. It does what the real one does:
reports its folder, refuses unless it's the default SMS app, adds each message
line by line, and never changes existing messages."""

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


def main(file):
    os.makedirs(DIR, exist_ok=True)
    default = (
        open("/phone/sms_role").read().strip() == PACKAGE if os.path.exists("/phone/sms_role") else False
    )
    if file is None:
        return out(dir=DIR, default=str(default).lower(), copied=0, failed=0)
    if not default:
        return out(dir=DIR, error="java.lang.Exception: not the default SMS app")
    store = json.load(open(STORE)) if os.path.exists(STORE) else {}
    copied = failed = 0
    problem = None
    for line in open(os.path.join(DIR, file), encoding="utf-8"):
        if not line.strip():
            continue
        try:
            o = json.loads(line)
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
    values = dict(dir=DIR, default="true", copied=copied, failed=failed)
    if problem:
        values["problem"] = problem
    out(**values)


if __name__ == "__main__":
    a = sys.argv[1:]
    main(a[a.index("-e") + 2] if "-e" in a else None)
