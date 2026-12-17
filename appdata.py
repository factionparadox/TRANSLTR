# SPDX-License-Identifier: GPL-3.0-or-later
"""App data, by having Seedvault back up to TRANSCRIBR down the USB cable.

Without root, only Android's own backup system (Seedvault, on iodéOS) can read
apps' private data. Seedvault can send its backup to a WebDAV server, so this
module makes the computer that server for as long as a backup takes:

    phone: Seedvault  ->  http://127.0.0.1:PORT  (the phone's own localhost)
                              |  adb reverse: carried down the USB cable
    computer: webdav.Server  ->  working folder  ->  the TRANSCRIBR backup file

Seedvault insists on a server address, a user name, a password and its own
12-word recovery code. So that nobody has to type any of them, this module can
type text into whichever box is selected on the phone, and read the 12 words
off the phone's screen. Those two tricks depend on Seedvault's screens and are
the least certain part of TRANSCRIBR.
"""

import re
import secrets
import shlex

import webdav
from engine import MigrationError
from transcribr import seedvault_dir

USER = "transcribr"
SEEDVAULT = "com.stevesoltys.seedvault"
# A word of the recovery code as it appears on screen: on its own, lower case, a real word's length.
WORD = re.compile(r"[a-z]{3,8}\Z")


class Session:
    """TRANSCRIBR's server running and reachable from the phone. Always `stop()` it."""

    def __init__(self, adb, serial, work):
        self.adb, self.serial = adb, serial
        self.user = USER
        # A fresh password each time; it only has to hold while the cable is in.
        self.password = secrets.token_urlsafe(9)
        self.server = webdav.Server(seedvault_dir(work, serial), self.user, self.password)
        self.port = self.server.port
        self.url = f"http://127.0.0.1:{self.port}/"
        try:
            # Make the phone's localhost:PORT reach this computer's localhost:PORT over USB.
            adb.run("reverse", f"tcp:{self.port}", f"tcp:{self.port}", serial=serial)
        except BaseException:
            self.server.stop()
            raise

    @property
    def activity(self):
        """How many files the phone has written or changed so far."""
        return self.server.writes

    def stop(self):
        try:
            self.adb.run("reverse", "--remove", f"tcp:{self.port}", serial=self.serial)
        except MigrationError:
            pass  # the phone was unplugged: the forwarding went with it
        self.server.stop()


def open_backup_settings(adb, serial):
    """Bring up the phone's backup settings, where the backup location is chosen."""
    adb.raw(
        serial,
        "am start -a android.settings.PRIVACY_SETTINGS >/dev/null 2>&1; am start -n "
        f"{SEEDVAULT}/.settings.SettingsActivity >/dev/null 2>&1; true",
    )


def type_text(adb, serial, text):
    """Type `text` into whichever box is selected on the phone."""
    if not text or any(ord(c) < 32 or ord(c) > 126 for c in text):
        raise MigrationError("Only plain letters, digits and symbols can be typed on the phone.")
    # `input text` takes %s for a space; everything else is passed through the phone's shell quoted.
    adb.raw(serial, "input text " + shlex.quote(text.replace(" ", "%s")), timeout=30)


def press(adb, serial, key):
    """Press a key on the phone: "next" moves to the next box, "enter" confirms."""
    adb.raw(serial, "input keyevent " + {"next": "61", "enter": "66"}[key], timeout=15)


def screen_texts(adb, serial):
    """Every piece of text showing on the phone's screen, top to bottom."""
    path = "/sdcard/.transcribr-screen.xml"
    xml = adb.raw(
        serial, f"uiautomator dump {path} >/dev/null 2>&1; cat {path} 2>/dev/null; rm -f {path}", timeout=30
    )
    return [t for t in re.findall(r'\btext="([^"]*)"', xml) if t]


def read_words(adb, serial):
    """Seedvault's 12 recovery words, read from the screen showing them, or None if they aren't there."""
    words = [t for t in screen_texts(adb, serial) if WORD.fullmatch(t)]
    return " ".join(words) if len(words) == 12 else None


def type_words(adb, serial, code):
    """Type the 12 words into Seedvault's 12 boxes, starting from the selected one."""
    words = code.split()
    if len(words) != 12 or not all(WORD.fullmatch(w) for w in words):
        raise MigrationError("The stored recovery code isn't 12 words.")
    for i, word in enumerate(words):
        type_text(adb, serial, word)
        if i < 11:
            press(adb, serial, "next")
