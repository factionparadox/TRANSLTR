# Android migration — desktop prototype v0.4

An unnamed, independent GPL-3.0-or-later project. This is a real Linux desktop program, not a mock-up. It is **not hardware-tested** and is not a complete phone-cloning product. It uses Python's standard library and Tk, plus Android platform-tools ADB. No microSD card, root, bootloader change, Google account, cloud service or companion app is required for the shared-file feature.

## Run

Install Python 3.11+ with Tk support and current Android SDK Platform-Tools (ADB). The exact package names depend on your Linux distribution. `python3 -m tkinter` checks Tk; `adb version` checks ADB. Download platform-tools from https://developer.android.com/tools/releases/platform-tools if needed. Linux USB permissions may require distro-specific udev rules. Do not run the application as root. Extract this archive and run:

```sh
python3 desktop.py
```

The graphical application automatically refreshes the device list. You do not enter serials or issue ADB commands. If a unique ready Samsung and Fairphone are detected, they are preselected as source and destination; inspect them before accepting. For other pairs, choose both devices from the menus. A physical USB connection is required and the program errs on the side of refusal if ADB's USB metadata and Linux sysfs cannot establish USB identity. Devices in recovery, offline, unauthorised or with inaccessible shared storage are not selectable.

## Required phone states

1. Both phones must have finished their setup wizards and be booted normally, not in fastboot/recovery/download mode. Use the primary Android user, not a work profile or Secure Folder. Unlock both screens after boot.
2. **Samsung S24:** Settings → About phone → Software information → tap Build number seven times. Then Settings → Developer options → USB debugging. If the setting is unavailable, Samsung Auto Blocker may be blocking USB commands: temporarily disable it under Security and privacy. Menu names may vary by firmware.
3. **Fairphone / iodéOS:** Settings → About phone → tap Build number seven times. Then Settings → System → Developer options → USB debugging. Search Settings if the labels differ. Bootloader lock status is not a requirement for this transfer; the program never attempts to change it.
4. Connect both phones to separate computer USB ports using data-capable cables. Approve the RSA authorisation prompt on each phone, only for your own trusted computer. Keep the phones connected. If a device does not appear, check the data cable, USB port, debugging setting, Auto Blocker and Linux USB permissions. ADB alone cannot tell unplugged from debugging disabled. If unauthorised, unlock and approve the prompt. If offline, reconnect.
5. After migration, disable USB debugging on both phones, and restore Auto Blocker if you disabled it. Keep the S24 intact until you've verified every important item separately.

## Transfer workflow

Select desired shared folders and an existing **local** backup directory (prefer a private/encrypted filesystem; the backup itself is not encrypted). Click **Check readiness & space**. Estimates use Android `du -sk` and `df -k`; host capacity includes a second read-back of the largest selected folder, plus a small margin. Actual byte totals are checked again before destination writes. Estimates do not guarantee sufficient capacity; copying can fail if free space changes or accounting differs.

Click **Begin verified transfer**, read the direction confirmation, then approve. Each device command is explicitly addressed to its detected serial. The software copies selected directories into a new private host backup directory, creates SHA-256 hashes and a third-party application inventory, then copies each directory using the selected destination layout (see v0.4 below). It pulls each destination directory back and compares all file lengths and SHA-256 values to the local backup. This verifies the destination against the backup, **not** against a frozen snapshot or independently hashed original source. Avoid modifying source files during migration. Empty folders are not counted as verified files. Existing destination media are not merged or overwritten. The default layout places imports inside standard Android folders, in separate subdirectories. A media library may need rescanning afterwards.

No source deletion, no device wipe, no root, no bootloader commands, no automatic APK installation during media transfer, no network pairing. The GUI never requests Google credentials. It uses an existing local ADB server if present; the app itself initiates no network connections to external services. The local backup persists after completion or failure. `manifest.json`, `inventory.json` and `result.json` document the copy. Logs may contain sensitive file paths. The backup root is mode 0700 on a filesystem supporting Unix permissions. Do not choose a cloud-synchronised directory.

Stop is cooperative: it waits until the current ADB operation finishes. The progress indicator counts bytes in completed folder operations across backup, push and read-back, using an estimate until the backup is complete; it is not a live per-file transfer rate or ETA. If a cable is disconnected, partial output may remain; do not consider it verified unless the result says so. If ADB hangs indefinitely during a file operation, the GUI cannot guarantee that Stop will interrupt it. Use recovery below when the complete local backup exists. Do not remove the source data on the basis of this program alone.

## New in v0.3: selected apps

Select two ready phones, choose an existing local backup directory, then click **Select and migrate apps…**. The list contains third-party package IDs from the source that are not already installed on the destination. Nothing is selected by default; select only the apps you want, then confirm. The program extracts the base and split APKs returned by `pm path`, saves their hashes locally, checks destination package presence again, and calls ADB `install` or `install-multiple` with `-R` (disallow replacement) and `--user 0`. It does not request an automatic grant of runtime permissions, bypass signature checks, enable downgrade, or launch apps. It checks that Android reports success and the package appears on the destination; this does not test launch, login, split-resource compatibility, app signatures independently, or app data. Android may reject a package; failures are logged. Source APKs are not modified. The package-name list is not a privacy classifier: manually omit Google/Samsung apps you do not want. The APK folder and per-package results remain on the computer. Never share your private backup archive publicly.

## New in v0.3: recovery from a complete backup

Select a ready destination phone (source is not required for this operation), then click **Restore verified backup…** and choose the local `Android-migration-…` directory containing `manifest.json` and `files/`. The program checks the manifest, folder structure, file hashes, destination identity and capacity before attempting the copy. It refuses the original source serial. Each retry uses new destination directories in the selected layout; prior incomplete output remains untouched. It records verified folders and the attempt outcome in a separate `recovery-….json` report. This restarts the destination copy from the local backup; it does NOT resume a file or incomplete source backup, or skip folders copied during an earlier attempt. There must be enough space for a fresh attempt. Do not delete any partial copy until you have independently verified the data.


## New in v0.4: destination placement

Choose the layout in section 3 of the GUI, before preflight or recovery. The default **Standard Android folders** puts each selected folder into a new subdirectory of the matching Android folder, for example `/sdcard/Music/Migration-<id>/Music/album/song.flac`. The repeated folder name is deliberate: the program creates a new exclusive destination directory first, then uses ADB directory copying to preserve the complete source tree. **Single Download import folder** preserves the old behaviour. Each import uses a fresh identifier, and an existing directory with that identifier causes an error instead of being reused. This is conflict avoidance, not in-place merge/deduplication. Do not modify destination import folders while transferring. Android media indexing may require a scan or app refresh; indexing itself is not verified. Both layouts work for complete backups and recovery, and reports now record exact per-folder destination paths and which folders passed verification. Failed and partial directories are retained; no deletion is performed.

## Scope and remaining work

- **Implemented:** automatic serial discovery, authorisation/connection states, Android boot and primary-user probes, shared storage access checks, device selection, unique direction confirmation, storage estimates, local shared-file backup, application package-name inventory, staged destination copy, read-back checksums, operation log, cooperative stop, folder-level byte progress, explicit APK selection and installation, recovery from a complete validated backup.
- **Not implemented:** direct merging of file trees with per-file conflict resolution, live per-file byte progress, byte-level resume, human-readable application names, contacts, calendars, SMS, MMS, call history, app-specific settings migration, WhatsApp, banking, 2FA or private application data. The Android SMS Import / Export project is a possible independent companion, not integrated into this build. Its code is not bundled here.
- Android's app sandbox prevents a universal private app-data migration on stock modern Android. No claim of a complete clone is made.
- The legacy `migrate.py` is retained from v0.1 for its shared hash functions and regression tests; the supported v0.4 entry point is `desktop.py`.

## Tests

```sh
python3 -m unittest -v
# For an X11 display (or via xvfb-run -a):
python3 gui_smoke.py
python3 gui_extensions_smoke.py
```

See `test-results.txt` for the executed results. Unit tests simulate phones with local directories; GUI smoke tests run the real Tk interface using the same simulated devices. No real ADB binary or physical phones were available in the development environment. No real device permissions, cable behaviour, Android vendor policy, or file sync semantics have been validated. First real test should use one small, replaceable folder (e.g. Music with a few tracks), not a full migration.

## Technical references

- Android shared media directories: https://developer.android.com/training/data-storage/shared/media
- Android ADB documentation: https://developer.android.com/tools/adb
- AOSP upstream ADB manual (devices -l, -s, pull/push, install-multiple): https://android.googlesource.com/platform/packages/modules/adb/+/HEAD/docs/user/adb.1.md
- AOSP Package Manager implementation (`-R`): https://android.googlesource.com/platform/frameworks/base/+/6953b903c2457a26cd1288691261a2b02ac70a46/services/core/java/com/android/server/pm/PackageManagerShellCommand.java
- Android developer options: https://developer.android.com/studio/debug/dev-options
- Android USB device setup: https://developer.android.com/studio/run/device
- Samsung developer setup: https://developer.samsung.com/mobile/galaxy-sdk-getting-started.html
- Samsung Auto Blocker: https://www.samsung.com/us/support/answer/ANS10003636/
- Android backup restrictions: https://developer.android.com/about/versions/12/behavior-changes-12#adb-backup-restrictions
- Existing SMS/MMS/contact/call-log implementation: https://github.com/tmo1/sms-ie
- Python Tk threading: https://docs.python.org/3/library/tkinter.html

License: GPL-3.0-or-later; see COPYING.
