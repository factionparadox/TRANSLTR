# SPDX-License-Identifier: GPL-3.0-or-later
"""Conservative offline comparison of independent exports. Not a provider test."""

from collections import Counter
import hashlib, json, re
from pathlib import Path
from engine import MigrationError

MAX = 64 * 1024**2


def load(path):
    p = Path(path)
    if not p.is_file() or p.stat().st_size > MAX:
        raise MigrationError("Export missing or exceeds the 64 MiB comparison limit.")
    return p.read_bytes()


def fingerprint(obj):
    return hashlib.sha256(json.dumps(obj, ensure_ascii=True, separators=(",", ":")).encode()).hexdigest()


def components(path, kind):
    data = load(path).removeprefix(b"\xef\xbb\xbf")
    lines = re.split(rb"\r\n|\n|\r", data)
    unfolded = []
    for line in lines:
        if line.startswith((b" ", b"\t")):
            if not unfolded:
                raise MigrationError("Invalid folded content line.")
            unfolded[-1] += line[1:]
        elif line:
            unfolded.append(line)
    target = b"VCARD" if kind == "contacts" else b"VEVENT"
    stack = []
    record = None
    out = Counter()
    containers = 0
    for line in unfolded:
        upper = line.upper()
        if upper.startswith(b"BEGIN:"):
            component = upper[6:]
            stack.append(component)
            if component == (b"VCARD" if kind == "contacts" else b"VCALENDAR"):
                containers += 1
            if component == target:
                if (
                    record is not None
                    or (kind == "calendar" and stack[:-1] != [b"VCALENDAR"])
                    or (kind == "contacts" and len(stack) != 1)
                ):
                    raise MigrationError("Unexpected nested record.")
                record = []
            elif record is not None:
                record.append(line)
        elif upper.startswith(b"END:"):
            component = upper[4:]
            if not stack or stack.pop() != component:
                raise MigrationError("Unbalanced export component.")
            if component == target:
                if record is None:
                    raise MigrationError("Missing record content.")
                # Preserve all unfolded record fields. vCard properties may be reordered.
                if kind == "contacts":
                    record.sort()
                out[fingerprint([x.hex() for x in record])] += 1
                record = None
            elif record is not None:
                record.append(line)
        elif record is not None:
            record.append(line)
        elif not stack:
            raise MigrationError("Content outside export component.")
    if stack or record is not None or not containers:
        raise MigrationError("Invalid or incomplete export.")
    return out


def calls(path):
    try:
        rows = json.loads(load(path).decode("utf-8-sig"))
    except (UnicodeError, ValueError) as e:
        raise MigrationError("Invalid call log JSON.") from e
    if not isinstance(rows, list):
        raise MigrationError("Expected an array of call records.")
    result = Counter()
    for r in rows:
        if not isinstance(r, dict) or not isinstance(r.get("number"), str):
            raise MigrationError("Missing call number or unsupported export schema.")
        fields = [r["number"]]
        for k in ("type", "date", "duration"):
            v = r.get(k)
            if not (type(v) is int or isinstance(v, str) and re.fullmatch(r"\d+", v)):
                raise MigrationError("Missing or invalid call field: " + k)
            if int(v) < 0:
                raise MigrationError("Negative call field: " + k)
            fields.append(int(v))
        result[fingerprint(fields)] += 1
    return result


def compare_exports(kind, before, after):
    if kind not in ("contacts", "calendar", "calls"):
        raise MigrationError("Unsupported comparison category.")
    if Path(before).resolve() == Path(after).resolve():
        raise MigrationError("Choose two distinct exports.")
    reader = calls if kind == "calls" else lambda p: components(p, kind)
    a, b = reader(before), reader(after)
    scope = {
        "contacts": "Exact unfolded vCard properties (order-independent). Formatting or regenerated fields may differ; not semantic identity.",
        "calendar": "Exact unfolded VEVENT content including nested alarms, in original line order. Time zone definitions outside events, non-event components and semantic equivalence are not compared.",
        "calls": "Number, type, date and duration only. No number normalization or other metadata comparison.",
    }[kind]
    return dict(
        kind=kind,
        matching=sum((a & b).values()),
        missing=sum((a - b).values()),
        additional=sum((b - a).values()),
        scope=scope,
    )
