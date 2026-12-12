# SPDX-License-Identifier: GPL-3.0-or-later
"""Bounded, identity-pinned recovery of journalled media operations only."""

import re, time
from engine import MigrationError

TRANSIENT = re.compile(
    r"\b(?:disconnect(?:ed|ion)?|offline|unauthori[sz]ed|USB connection lost|USB (?:read|transfer|command) interrupted|device(?: '[^']+')? not found|no devices/emulators found|ADB did not respond|not uniquely connected|exit 255|error: closed|protocol fault|connection reset)\b",
    re.I,
)
UNSAFE = re.compile(
    r"\b(?:hash mismatch|conflict|corrupt|changed|integrity|unsafe|does not match|not match|insufficient|prefix differs|oversized|stopped|cancelled)\b",
    re.I,
)


def identity(d):
    return (d.serial, d.manufacturer, d.model, d.transport)


def wait_ready(adb, expected, stop, report, deadline, clock=time.monotonic, sleep=time.sleep, announce=True):
    serial = expected[0]
    if announce:
        report(
            f"USB interrupted. Waiting for {serial}: plug it back in, unlock it and approve USB debugging if asked. "
            "It carries on by itself when the phone is back; press Stop to give up (nothing is lost)."
        )
    while True:
        if stop():
            raise MigrationError("Stopped while waiting for reconnection; journal retained.")
        if deadline is not None and clock() >= deadline:
            raise MigrationError(
                "The phone didn't come back in time. Nothing is lost: reconnect it and press Transfer to carry on."
            )
        try:
            rows = adb.discover()
        except (MigrationError, OSError):
            rows = []
        matches = [d for d in rows if d.serial == serial]
        if len(matches) > 1:
            raise MigrationError("Ambiguous reconnect identity; manual recovery required.")
        if matches and matches[0].ready:
            if identity(matches[0]) != expected:
                raise MigrationError("Reconnected phone identity differs; refusing automatic recovery.")
            if announce:
                report(f"Same phone ready: {serial}. Revalidating saved files and resuming.")
            return
        sleep(2 if deadline is None else min(2, max(0, deadline - clock())))


def phase_ready(
    adb,
    expected,
    *,
    enabled=True,
    stop=lambda: False,
    report=lambda s: None,
    timeout=120,
    clock=time.monotonic,
    sleep=time.sleep,
):
    """Check the original device before allocating a new journal or writing files.
    A missing device can be awaited safely here because no operation has begun.
    """
    if stop():
        raise MigrationError("Stopped before transfer phase.")
    try:
        rows = adb.discover()
    except (MigrationError, OSError):
        rows = []
    matches = [d for d in rows if d.serial == expected[0]]
    if len(matches) > 1:
        raise MigrationError("Ambiguous device identity; refusing transfer.")
    if matches and matches[0].ready:
        if identity(matches[0]) != expected:
            raise MigrationError("Device identity changed before transfer; refusing transfer.")
        return
    if not enabled:
        raise MigrationError("Original phone is not ready; reconnect it before transfer.")
    wait_ready(adb, expected, stop, report, None if timeout is None else clock() + timeout, clock, sleep)


def journalled(
    operation,
    adb,
    expected,
    *,
    session=None,
    enabled=True,
    stop=lambda: False,
    report=lambda s: None,
    timeout=None,  # wait for the phone until Stop: the journal keeps everything safe
    max_retries=100,
    clock=time.monotonic,
    sleep=time.sleep,
):
    """Operation accepts (session, on_created). Retry only transport errors with a known journal.
    No blind retry of arbitrary failures, APK installations or provider imports.
    """
    retries = 0

    def created(path):
        nonlocal session
        session = path

    while True:
        if stop():
            raise MigrationError("Stopped; existing journal retained.")
        try:
            return operation(session, created)
        except MigrationError as exc:
            message = str(exc).split("\n", 1)[0]
            # With no journal yet, nothing was started, so waiting and starting again is safe too.
            if (
                not enabled
                or stop()
                or retries >= max_retries
                or UNSAFE.search(message)
                or not TRANSIENT.search(message)
            ):
                raise
            retries += 1
            wait_ready(
                adb, expected, stop, report, None if timeout is None else clock() + timeout, clock, sleep
            )
