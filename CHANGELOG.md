# Changelog

## 0.19.0

- New: **TRANSCRIBR**, in its own window. Back a phone up into one encrypted file; plug in any phone and restore it. The file grows: later backups add only what changed and every backup in it stays restorable. Covers files, contacts, call history, calendars, texts and picture messages, and apps.
- Restore only adds, never replaces, and can be run again safely. A backup that is cut short leaves the file as it was.
- Check backup reads everything back and verifies it.
- Experimental: app data, by having Seedvault back up to TRANSCRIBR through the USB cable. TRANSCRIBR types the address, login and Seedvault's 12 words for you and keeps the words inside the backup file.
- Needs the Python `cryptography` package (`python-cryptography` on Arch, `python3-cryptography` on Debian/Ubuntu).


## 0.18.0

- Contacts, call history and calendars now really copy to a Fairphone 6 on Android 16. That phone lets USB debugging read them but not add them, so every contact failed and call history looked stuck (it tried each of 2,000 calls one by one, slowly, and each was refused). TRANSLTR's helper app now adds them, with the contacts, call log and calendar permissions granted while it's installed, hundreds at a time, with progress shown.
- When something can't be added, the summary shows Android's own reason instead of only a count.
- The SMS app switch now only happens for texts.


## 0.17.2

Fixes for a phone dropping off USB part-way through (seen on a real S24, 12 Dec):

- From and To no longer change when a phone drops out. Its box shows nothing until it's back, and the other phone never moves into it.
- What you ticked is kept: it no longer gets wiped or mixed with the standard folders. Ticks are remembered per phone.
- Transfer offers to continue an unfinished transfer even when nothing is ticked, using the folders ticked when it started. Before, it would skip the files and only copy contacts and the rest.
- A dropped phone is waited for until it's back or you press Stop (it used to give up after two minutes), and up to 100 drop-outs in one transfer are ridden out.
- The "manual recovery" message, with its temporary path, is gone: pressing Transfer carries on.


## 0.17.1

- Fix for the Fairphone 6 on Android 16: the SMS app switch worked, but the helper asked Android whether it was the default SMS app, got the wrong answer and gave up. It now goes by whether messages really get added: before any real message, it adds one test message and deletes it, and it reads back every message it adds.
- `transltr-check --exercise` does that same test and shows what Android reports, for diagnosis.


## 0.17.0

- Texts and picture messages now really copy. Android only lets the default SMS app add messages, so TRANSLTR includes a small helper app (`android/sms-helper`, GPL-3.0) that it installs on the new phone, makes the SMS app for the minute it takes, then removes, putting your own SMS app back. Picture messages keep their photos, text and group chat.
- If a message copy is cut short, the next Transfer or `transltr-check` puts the SMS app back and removes the helper.
- `transltr-check --exercise` rehearses the SMS app switch without adding any messages.
- Fix: 0.16.0's package left out `personal.py`, so the installed app would fail when copying contacts and the rest.


## 0.16.0

- One Transfer now moves everything it can, like Smart Switch: your chosen files, then contacts, call history, calendars, text messages and apps, phone to phone. Each has a tick box under **Also move**, ticked to begin with.
- Contacts, call history, calendars and text messages are copied through Android's `content` command, with nothing installed on either phone. Only additions are made; a second run adds nothing twice. Calendar events go into a local "From the old phone" calendar with their reminders.
- Apps: every app the new phone lacks is installed (apps only, not their data).
- Anything a phone blocks is reported at the end without stopping the rest; the export route in **Contacts, messages & more…** remains.
- `transltr-check` reports whether the old phone lets each kind of data be read.
- Fix: **To** could switch to the same phone as **From** when a phone dropped out of the list for a moment, greying out Transfer. The chosen pair is now remembered and the two can never be the same phone.


## 0.15.0

- **What to move** is now a browser of the source phone's storage, starting at its root with nothing ticked: open folders, go back up, and tick any folders or single files at any depth, with a running total of what is ticked. Your own folders (a music collection, an app's export folder) are there to choose or leave alone.
- Single files can be copied, not only folders, and they go back to the same path on the new phone.
- Fix: reading the phone's storage failed with "exit 81" on real phones, because Android's `/sdcard` is a link. The fake phones in the tests now use the same link, so this is covered.
- `Android/` and hidden items are never shown or accepted.
- If the phone's storage cannot be read, the usual folders are offered instead.

## 0.14.0

- Files are restored to the same folders they were in on the old phone (`DCIM/Camera`, `Music`, `Download`…), not into new `Migration-<id>` subfolders, so galleries, music players, playlists and app backup folders find them where they expect.
- Still never overwrites: an identical file already on the new phone is left alone and counted as done; a different file with the same name is kept and the copy is saved alongside as `name (2).ext`, listed in the log.
- Every destination is decided and saved in the journal before anything is written, so a resumed restore puts each file exactly where the first attempt planned to.
- Unfinished restores started by an older version still resume into their Migration folders.
- The folder-copy modes under Advanced are unchanged.


## 0.13.1

- Fix: TRANSLTR could start and disappear without a word. The main window now opens first and the vault question appears on top of it; closing that question says so in the terminal instead of vanishing.
- Every start, exit and unexpected error is written to `~/.local/state/transltr/transltr.log`, so nothing is lost if the terminal closes.


## 0.13.0

- The window is now GTK 4 instead of Tk, in dark mode by default, with the same layout: Phones, What to move, Transfer, and a footer with Apps, Contacts and messages, the Leaving Google checklist and Advanced.
- Choosing apps uses tick boxes and choosing an export uses radio buttons, so nothing is picked until you pick it.
- Confirmation dialogs answer to the y and n keys.
- Fix: pressing Transfer (or any action) while the routine background check for phones was running did nothing. Actions now only wait for a running transfer.
- The page scrolls on small screens; the footer stays visible.
- Packages now depend on GTK 4 and PyGObject instead of Tk; the desktop file is named after the app ID.


## 0.12.0

- One **Transfer** button: it checks both phones and free space, asks once, then copies. The old two-step check-then-start flow is gone from the main window.
- Pressing **Transfer** after an interrupted transfer offers to continue it; the manual resume dialogs moved under **Advanced**.
- Plainer progress: which step is running, gigabytes done, speed and time left.
- The vault location is remembered; later launches only ask for the passphrase, and a wrong passphrase can be retried.
- Files up to 64 MiB now travel in batches with adb's file protocol (`adb pull`/`adb push`), still checked against SHA-256 hashes taken on both phones. On the 302-file test, the S24 side went from 45 ADB commands to 18 and the Fairphone side from 326 to 26. Big videos keep the byte-resumable path.
- Resuming a restore checks what is already on the destination many files per command.
- ⇄ button to swap source and destination; clearer messages when a phone is not ready.


## 0.11.0

- Much faster on real photo libraries: the source is indexed and hashed many files per phone command, small files are read and written in far fewer commands, and the destination needs about one command per small file. On a 302-file test the S24 side went from 2,430 ADB commands to 45, and the Fairphone side from 3,348 to 326.
- Restored files keep their original dates, in the local backup and on the Fairphone, so galleries sort correctly.
- Gallery thumbnail caches (`.thumbnails`), Android's recycle bin (`.trashed-*`) and unfinished files (`.pending-*`) are no longer copied.
- Photos taken or files added on the source during a backup no longer stop it; they are listed for a later run.
- Automatic recovery now also covers cable pulls before a journal exists and errors adb reports as `closed` or exit 255.
- `transltr-check`: checks both phones' shells for every command TRANSLTR uses, and with `--exercise` rehearses a transfer without writing to the source or needing a fixture copied onto it. Confirmation is a single y/n keypress.
- **Check readiness & space** also checks both phones' shells.
- New **Leaving Google: checklist** for things a USB copy cannot move.
- Tests: fake phones that run Android's own shell (mksh) and toybox, with disconnects injected at many points; a GUI test through the real ADB wrapper; real gocryptfs vault tests. Tests moved to `tests/`; code reformatted with black.


## 0.10.1 — TRANSLTR
- Adopt TRANSLTR project, UI, command, desktop entry and package names.
- Preserve existing data formats and recovery paths.
- Reconstruct Git history from ten saved development archives.

## Archived development snapshots

| Tag | Main changes |
| --- | --- |
| v0.10.0 | Managed gocryptfs workspace; Arch and Debian packaging |
| v0.9.0 | Remove custom APK; USB reconnection, application labels and icons |
| v0.8.0 | Message reconciliation and hardware check runner; experimental companion |
| v0.7.0 | Source-side resumable backup |
| v0.6.0 | Byte-offset restoration and experimental companion source |
| v0.5.0 | Guided structured exports and resumable file restoration |
| v0.4.0 | Standard Android directory placement |
| v0.3.0 | Selected APK transfer and backup recovery |
| v0.2.0 | GUI, device detection and readiness checks |
| v0.1.0 | Initial CLI proof of concept |

All ten historical tags represent archive snapshots reconstructed together, not the original commit timestamps. Historical test reports are preserved in the corresponding snapshots. No physical handset certification is implied.
