# SPDX-License-Identifier: GPL-3.0-or-later
"""Strict structural + attachment verification for SMS I/E v2 ZIPs. No extraction."""

import hashlib, json, re, stat, zipfile, zlib
from collections import Counter
from engine import MigrationError

MAX_LINE = 4 * 1024 * 1024
MAX_UNPACKED = 32 * 1024**3
MAX_RECORDS = 200000


def inspect_messages(path, strict=False):
    """Return counts and semantic multiset; not proof of Android provider import."""
    try:
        with zipfile.ZipFile(path) as z:
            entries = {}
            total = 0
            for info in z.infolist():
                n = info.filename
                if n in entries or info.flag_bits & 1 or stat.S_ISLNK(info.external_attr >> 16):
                    raise ValueError("duplicate, encrypted or symbolic-link ZIP entry")
                if n not in ("messages.ndjson", "data/") and not re.fullmatch(r"data/[^/\\\x00-\x1f]+", n):
                    raise ValueError("unexpected ZIP member")
                if n.split("/")[-1] in (".", ".."):
                    raise ValueError("unsafe ZIP member")
                if n != "data/" and info.is_dir():
                    raise ValueError("unexpected directory")
                total += info.file_size
                if total > MAX_UNPACKED:
                    raise ValueError("archive exceeds validation size limit")
                entries[n] = info
            if "messages.ndjson" not in entries:
                raise ValueError("missing messages.ndjson")
            refs = set()
            hashes = {}
            records = sms = mms = unknown = 0
            fingerprints = Counter()

            def attachment(p):
                data = p.get("_data")
                if data is None or data == "":
                    return None
                if not isinstance(data, str):
                    raise ValueError("invalid attachment reference")
                n = "data/" + data.rsplit("/", 1)[-1]
                if n not in entries or entries[n].is_dir():
                    raise ValueError("referenced MMS attachment missing")
                refs.add(n)
                if n not in hashes:
                    with z.open(entries[n]) as stream:
                        hashes[n] = hashlib.file_digest(stream, "sha256").hexdigest()
                return hashes[n]

            def integer(v):
                if isinstance(v, bool) or not (
                    isinstance(v, int) or isinstance(v, str) and re.fullmatch(r"-?\d+", v)
                ):
                    raise ValueError("invalid numeric message field")
                return int(v)

            def signature(row):
                return hashlib.sha256(
                    json.dumps(row, sort_keys=True, ensure_ascii=True, separators=(",", ":")).encode()
                ).hexdigest()

            def address(a):
                if not isinstance(a, dict) or not isinstance(a.get("address"), str):
                    raise ValueError("invalid MMS address")
                return (integer(a["type"]), a["address"])

            with z.open(entries["messages.ndjson"]) as f:
                while True:
                    line = f.readline(MAX_LINE + 1)
                    if not line:
                        break
                    if len(line) > MAX_LINE:
                        raise ValueError("message exceeds metadata limit")
                    r = json.loads(line)
                    if not isinstance(r, dict):
                        raise ValueError("message is not an object")
                    records += 1
                    if records > MAX_RECORDS:
                        raise ValueError("too many records")
                    if "__parts" in r or "msg_box" in r:
                        mms += 1
                        parts = r.get("__parts")
                        recipients = r.get("__recipient_addresses")
                        if not isinstance(parts, list) or not isinstance(recipients, list):
                            raise ValueError("invalid MMS parts or recipients")
                        pp = []
                        for p in parts:
                            if not isinstance(p, dict):
                                raise ValueError("invalid MMS part")
                            h = attachment(p)
                            if strict and (
                                not isinstance(p.get("ct"), str)
                                or (h is None and not isinstance(p.get("text"), str))
                            ):
                                raise ValueError("incomplete MMS part")
                            pp.append([p.get("ct"), p.get("text"), h])
                        if strict and (not pp or not recipients):
                            raise ValueError("incomplete MMS")
                        try:
                            key = [
                                "mms",
                                integer(r["date"]),
                                integer(r["msg_box"]),
                                r.get("sub"),
                                address(r["__sender_address"]),
                                sorted(address(a) for a in recipients),
                                sorted(pp, key=lambda x: json.dumps(x)),
                            ]
                            fingerprints[signature(key)] += 1
                        except (KeyError, ValueError, TypeError):
                            if strict:
                                raise ValueError("missing MMS fields for comparison")
                            unknown += 1
                    elif "type" in r:
                        sms += 1
                        try:
                            if not isinstance(r["address"], str) or not isinstance(r["body"], str):
                                raise ValueError("invalid SMS text")
                            key = ["sms", integer(r["date"]), integer(r["type"]), r["address"], r["body"]]
                            fingerprints[signature(key)] += 1
                        except (KeyError, ValueError, TypeError):
                            if strict:
                                raise ValueError("missing SMS fields for comparison")
                            unknown += 1
                    else:
                        if strict:
                            raise ValueError("unknown message type")
                        unknown += 1
            orphan = set(entries) - refs - {"messages.ndjson", "data/"}
            if strict and orphan:
                raise ValueError("unreferenced MMS attachment")
            # Validate CRC for any unreferenced files too, without materialising contents.
            for n in orphan:
                with z.open(entries[n]) as f:
                    hashlib.file_digest(f, "sha256")
            return {
                "records": records,
                "sms": sms,
                "mms": mms,
                "attachments": len(refs),
                "unreferenced_attachments": len(orphan),
                "uncomparable_records": unknown,
            }, fingerprints
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        UnicodeError,
        RuntimeError,
        zipfile.BadZipFile,
        NotImplementedError,
        OverflowError,
        zlib.error,
    ) as e:
        raise MigrationError("Message archive validation failed: " + str(e)) from e


def compare_messages(source, destination):
    a, aa = inspect_messages(source, strict=True)
    b, bb = inspect_messages(destination, strict=True)
    return {
        "source_records": a["records"],
        "destination_records": b["records"],
        "matching": sum((aa & bb).values()),
        "missing": sum((aa - bb).values()),
        "additional": sum((bb - aa).values()),
        "scope": "selected SMS/MMS fields and binary attachment hashes; not full provider equivalence",
    }
