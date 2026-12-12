# Android migration proof of concept (unnamed)

GPL-3.0-or-later. Python 3.11+ and Android SDK Platform-Tools (`adb`). No root, no cloud, no account, no third-party Python packages. This is a CLI proof of concept, not a complete migration product. It has not been tested on real Android hardware. The included tests use a simulated ADB filesystem and mocked subprocess calls; the build environment has no ADB executable or attached phones.

## What it implements

* Lists ADB devices and checks authorisation, targets commands by serial.
* Inventories device model, Android version, manufacturer and third-party package IDs.
* Copies selected ordinary shared-storage folders to a new local directory using `adb pull`.
* Creates a JSON manifest with file sizes and SHA-256 checksums; flags absent folders.
* Checks backup integrity before restore; refuses to restore to the recorded source serial.
* Restores into a new, randomly named directory under the destination's Download folder, not the original live media directories. Existing data is not intentionally overwritten. Reads files back and verifies their bytes against the local manifest. This does not prove source-to-host integrity independently of ADB, nor verify empty directories.

## Try a small transfer first

Enable USB debugging on the two devices and authorise your trusted Linux computer. Use only your own devices. Install platform-tools from your distro or the official Android download. Unlock screens during transfers. Do not factory reset either phone.

```
python3 migrate.py devices
python3 migrate.py inventory SOURCE_SERIAL
python3 migrate.py backup SOURCE_SERIAL ./migration-test --folders Music
python3 migrate.py restore DESTINATION_SERIAL ./migration-test
```

Replace serial placeholders with actual IDs. The backup path must not already exist. Omit `--folders Music` to copy all supported ordinary shared folders. Ensure enough computer storage for the backup AND temporary read-back copy, and enough phone storage for the restore. Disconnecting devices or running out of space can leave a partial copy; the program stops with an error and does not delete it. Do not change source files while copying. Files are plaintext on the computer (and temporarily during verification): use a trusted encrypted disk if appropriate. Disable USB debugging when finished. After verifying the files, you can move them to the intended folders with the phone's file manager; the program deliberately does not do this automatically.

## Not implemented

GUI, APK extraction/installation, contacts/SMS/MMS/call logs/calendar, WhatsApp, private app data, encryption, progress percentage, resume and collision-aware merge. `inventory` does not extract apps. For messages/contacts/call logs, the separate open-source SMS Import / Export application is a currently available option; no code from it has been incorporated. No claim of compatibility with the S24 or iodéOS 7.11 has been established by a hardware test.

## Evidence (official interfaces and upstream project)

- https://developer.android.com/tools/adb — serial selection, device listing, pull/push and package manager.
- https://android.googlesource.com/platform/packages/modules/adb/+/HEAD/docs/user/adb.1.md — ADB command syntax.
- https://developer.android.com/reference/android/provider/Telephony — default SMS app restriction on writing provider.
- https://github.com/tmo1/sms-ie — separate working open-source implementation for messages, call logs and contacts.
- https://developer.android.com/about/versions/12/behavior-changes-12#adb-backup-restrictions — modern app-private backup restrictions.

## Tests

`python3 -m unittest -v` runs five simulated tests. See test-results.txt for the run included in this archive.
