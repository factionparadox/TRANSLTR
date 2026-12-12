# Android migration — desktop prototype v0.8

An unnamed, independent GPL-3.0-or-later project. This is a real Linux desktop program, not a mock-up. It is **not hardware-tested** and is not a complete phone-cloning product. It uses Python's standard library and Tk, plus Android platform-tools ADB. No microSD card, root, bootloader change, Google account, cloud service or companion app is required for the shared-file feature.

## New in v0.8: messaging and hardware validation

- `companion/` now contains an experimental **read-only** native SMS/MMS export path using the Telephony provider. It requests READ_SMS only for this operation and does not request the default SMS role, send messages or insert/delete messages. It streams MMS binary data into a ZIP in private cache before publishing through the local document picker. It targets the documented SMS Import / Export v2 ZIP format, but neither interoperability nor provider coverage is tested on Android. It can fail on unsupported rows (e.g. incomplete MMS reports), restricted permissions, missing attachments or insufficient free cache space. RCS is not supported. Keep an independent upstream backup.
- `Personal data & app backups…` includes **Companion preview — SMS/MMS ZIP**. The verified archive is copied through the existing protected workflow. Use the established SMS Import / Export application on the Fairphone for the actual provider import. This is intentional: a default SMS app is responsible for incoming SMS/MMS delivery, and this preview does not implement that responsibility. Restore the normal messaging app after import. No native provider writes for SMS/MMS are claimed.
- `message_archive.py` checks ZIP member names, duplicates, encryption flags, referenced attachments, CRC and SHA-256, without extracting the archive. Native preview exports are checked more strictly; the upstream workflow accepts records with missing comparison fields but reports them as uncomparable. Missing referenced binary data fails validation. Files in the archive may still be semantically incomplete; verification is not evidence of full provider coverage.
- **Compare pre/post-import SMS/MMS backups** compares two distinct local ZIP files. Export again from the destination after importing, then select the original and the new export. It compares multisets of selected fields (SMS address/body/date/type; MMS date/box/subject/addresses and part MIME/text/binary hash), not raw provider IDs, filenames or full metadata. It reports matching, missing and additional records without showing message contents. This is not proof of provider import completeness: normalisation may affect results and the comparison covers only selected fields, ignoring part ordering, read/unread state, SIM information and RCS. No automatic changes occur.
- `hardware_check.py` is a separate opt-in physical test runner. Default execution only probes readiness and USB identity. No physical phone tests have been executed. Neither ADB nor the Android SDK/Gradle is installed in this development environment. The SDK download host could not be resolved. Java source has only been syntax-parsed, not Android-type-checked or compiled.

### Physical USB smoke test (synthetic data only)

Connect the two phones following the instructions below. With ADB installed, run `python3 hardware_check.py` to check both are ready. Then run `python3 hardware_check.py --make-fixture /path/to/private/local/directory` (existing directory). Manually copy the resulting `migration-hardware-fixture.bin` to the Samsung internal Download folder. Run `python3 hardware_check.py --exercise`. This reads only that known fixture on the source, checks byte ranges and hashes, asks for explicit confirmation, writes a unique test directory on the Fairphone, stops after one chunk and resumes. The destination test file and source fixture are retained. This tests a deliberate stop, not a real cable disconnect. It does not access messages, install apps or move valuable files. Follow `HARDWARE-TESTS.md` for the remaining validation matrix.

### Android build

See `companion/README.md` for build commands and requirements. `companion/check-build.sh` checks an installed API 35 SDK and compatible Gradle and invokes an offline debug build. No APK is included. Native messaging export, contacts, calendar and call-log operations must be compiled and tested before use on valuable data.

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

Click **Begin verified transfer**, read the direction confirmation, then approve. Each device command is explicitly addressed to its detected serial. The software copies selected directories into a new private host backup directory, creates SHA-256 hashes and a third-party application inventory, then copies each directory using the selected destination layout (see v0.4 below). In the two legacy layouts it pulls each destination directory back and compares all file lengths and SHA-256 values to the local backup; in the default resumable layout it uses destination-side hashes. The default v0.7 layout additionally verifies against independently calculated source hashes; the legacy layouts verify against the backup only. No mode produces an atomic filesystem snapshot. Avoid modifying source files during migration. Empty folders are not counted as verified files. Existing destination media are not merged or overwritten. The default v0.7 layout uses the resumable engine described below, placing imports inside standard Android folders in separate subdirectories. The earlier two layouts retain the folder copy/read-back workflow. A media library may need rescanning afterwards.

No source deletion, no device wipe, no root, no bootloader commands, no automatic APK installation during media transfer, no network pairing. The GUI never requests Google credentials. It uses an existing local ADB server if present; the app itself initiates no network connections to external services. The local backup persists after completion or failure. `manifest.json`, `inventory.json` and `result.json` document the copy. Logs may contain sensitive file paths. The backup root is mode 0700 on a filesystem supporting Unix permissions. Do not choose a cloud-synchronised directory.

Stop is cooperative: it waits until the current ADB operation finishes. The initial backup and legacy layouts report progress at folder boundaries. The default resumable destination phase reports confirmed byte progress and estimated rate and ETA at chunk boundaries, resetting the progress bar when the backup stage ends. If a cable is disconnected, partial output may remain; do not consider it verified unless the result says so. If ADB hangs indefinitely during a file operation, the GUI cannot guarantee that Stop will interrupt it. Use recovery below when the complete local backup exists. Do not remove the source data on the basis of this program alone.

## New in v0.3: selected apps

Select two ready phones, choose an existing local backup directory, then click **Select and migrate apps…**. The list contains third-party package IDs from the source that are not already installed on the destination. Nothing is selected by default; select only the apps you want, then confirm. The program extracts the base and split APKs returned by `pm path`, saves their hashes locally, checks destination package presence again, and calls ADB `install` or `install-multiple` with `-R` (disallow replacement) and `--user 0`. It does not request an automatic grant of runtime permissions, bypass signature checks, enable downgrade, or launch apps. It checks that Android reports success and the package appears on the destination; this does not test launch, login, split-resource compatibility, app signatures independently, or app data. Android may reject a package; failures are logged. Source APKs are not modified. The package-name list is not a privacy classifier: manually omit Google/Samsung apps you do not want. The APK folder and per-package results remain on the computer. Never share your private backup archive publicly.

## New in v0.3: recovery from a complete backup

Select a ready destination phone (source is not required for this operation), then click **Restore verified backup…** and choose the local `Android-migration-…` directory containing `manifest.json` and `files/`. The program checks the manifest, folder structure, file hashes, destination identity and capacity before attempting the copy. It refuses the original source serial. Each retry uses new destination directories in the selected layout; prior incomplete output remains untouched. It records verified folders and the attempt outcome in a separate `recovery-….json` report. This restarts the destination copy from the local backup; it does NOT resume a file or incomplete source backup, or skip folders copied during an earlier attempt. There must be enough space for a fresh attempt. Do not delete any partial copy until you have independently verified the data.


## New in v0.4: destination placement

Choose the layout in section 3 of the GUI, before preflight or recovery. The legacy **Standard Android folders** puts each selected folder into a new subdirectory of the matching Android folder, for example `/sdcard/Music/Migration-<id>/Music/album/song.flac`. The repeated folder name is deliberate: the program creates a new exclusive destination directory first, then uses ADB directory copying to preserve the complete source tree. **Single Download import folder** preserves the old behaviour. Each import uses a fresh identifier, and an existing directory with that identifier causes an error instead of being reused. This is conflict avoidance, not in-place merge/deduplication. Do not modify destination import folders while transferring. Android media indexing may require a scan or app refresh; indexing itself is not verified. Both layouts work for complete backups and recovery, and reports now record exact per-folder destination paths and which folders passed verification. Failed and partial directories are retained; no deletion is performed.

## New in v0.5: personal-data exports and app backup handoff

Click **Personal data & app backups…** with two ready USB devices selected. Choose a workflow and follow the on-screen instructions on the source phone. Save the export in internal Download (not a cloud provider, a subdirectory or an SD card). Click **Find exports in source Download**, select the exact exported file, and confirm direction. The desktop program filters visible regular files by extension, performs a storage preflight, pulls the file into a new private host backup directory, checks basic file structure where possible, copies it into a new destination Download/Migration-* directory, and pulls it back for SHA-256 verification. It saves the exact paths, size, hash, basic validation and status to `manifest.json`. An empty export file is rejected. Export files and local backups are not deleted.

The six guided workflows are: contacts (VCF via Samsung Contacts), calendars (ICS via Calendar Import/Export), SMS/MMS (SMS Import / Export v2 ZIP), call history (SMS Import / Export JSON), Catima (ZIP), and Musicolet (its own backup file). You must obtain any companion apps yourself from their official sources; no APK is bundled or automatically downloaded. Use compatible versions on both phones. On the destination, open the corresponding app, select Import/Restore and choose the displayed file. SMS import may require temporary default SMS role and explicit permission approval. Re-select your regular messaging app after import. Call log permission and other vendor restrictions may prevent access. Do not wipe or reset either phone to resolve a problem. Duplicate handling and account assignment depend on the importing app. Prefer local destination accounts. Compare counts and representative records before considering migration complete.

For WhatsApp, a separate button shows instructions for its official QR-code chat transfer; the desktop app does not extract or restore its database. Banking and authenticators still require their own migration flows.

**Important:** status `file verified; import pending` means that the exported file matches the read-back copy, not that the Android provider accepted the records. VCF/ICS checks are only matching start/end markers; JSON checks array/object structure; SMS ZIP checks unencrypted `messages.ndjson` objects, not the completeness or correctness of attachments or Android database fields. Catima ZIP checks the archive directory only and may contain encrypted entries. Musicolet files are opaque and require the user to select the correct backup. File names and extensions do not establish provenance. Encrypted SMS I/E exports are not supported by this validator. No native Android companion was compiled or shipped; these are guided integrations with independent existing apps, not unattended provider migration. Keep backups on an encrypted/private filesystem, since the desktop creates plaintext copies of unencrypted exports. Do not share logs or backup files.

## New in v0.6: byte-offset resumption and in-file progress

**Resumable standard folders** is now the default option. It first creates a complete local backup without writing destination media, then uses the resumable engine. For an existing backup, click **Resumable file restore…**, choose the backup directory and select Yes to start a fresh session or No to choose its existing `resume-*.json` journal. The source does not need to be attached for this recovery operation. The local backup is revalidated and the journal binds the destination serial/model/manufacturer and manifest SHA-256. Keep the original backup and journal until the migration has been independently checked.

Destination files are staged in deterministic `.migration-*.part` files and sent via binary non-PTY ADB shell input in chunks of up to 4 MiB. After an interruption, the existing partial file is measured and its SHA-256 compared with the corresponding prefix of the local file. Only a matching prefix is reused. The next write starts at the actual verified byte offset, even if the interruption occurred inside a chunk. Mismatching partials and conflicting final files stop the operation without intentional overwrite. A full destination SHA-256 must match before the final no-clobber move; the final path is then hashed again. Already completed files are reused only after rehashing. A local lock prevents simultaneous restores using the same backup. Do not modify either backup or destination during a transfer; no protection is claimed against malicious concurrent changes on the phone. Old orphan partial files from v0.5 are not automatically recovered or deleted.

The interface reports the current file, confirmed bytes, aggregate restore progress, effective transfer rate and estimated remaining time after each completed chunk. These are measured/estimated at the application level, not raw USB link speed. Bytes copied but not yet fully verified are labelled accordingly. A Stop request is checked between chunks and other operations; an individual chunk has a timeout, but the initial folder backup and hashing may still take time. In v0.6 the initial source-to-computer backup was not byte-resumable. The v0.7 default adds this capability (see below). Resume is user-initiated, not an automatic reconnect loop. This mode checks hashes on the destination rather than pulling every file back independently. Android shell behaviour and actual cable recovery remain untested on physical hardware.

## Native Android companion — source preview

The `companion/` directory is a separate Gradle Android application project. No compiled APK is included: the development environment has a JDK but not an Android SDK or Gradle, and SDK/Gradle downloads were unavailable. The Java source was syntax-parsed with the JDK, but it has not been Android-type-checked, built, installed or provider-tested. **Do not rely on this preview for a real migration.** The desktop adapters for its JSON format are implemented and tested with simulated exports; they do not launch or operate the companion automatically.

The companion requests only the contact/calendar/call-log permissions needed for the selected operation, uses Android's Storage Access Framework, and declares no internet permission. Its current code exports/imports basic names, phone numbers, emails, simple non-recurring calendar events, and basic call-log entries. It requires explicit file selection and import confirmation on the phone. It attempts local contacts and requires exactly one writable local calendar; it skips exact basic matches and does not intentionally edit existing records. Unsupported contact data and complex events are omitted; preserve full VCF and ICS exports. Calendar grouping, reminders, attendees, recurrence, contact photos and other metadata are not preserved. v0.7 adds provider read-back code for each newly inserted basic record, but it has not been executed against Android. The established SMS/MMS and call-log workflows remain available as separate guided exports. Native SMS/MMS export source has been added in v0.8; provider imports still use the upstream messaging companion.

See `companion/README.md` for build requirements and the test plan. Continue using the established VCF/ICS and messaging-app export workflows for real data until this preview is built and validated.

## New in v0.7: resumable source backup

The default layout now creates `source-journal.json` on the host before copying data. It lists selected shared files, records original sizes and SHA-256 hashes calculated on the source, and reads files using bounded binary ADB shell operations. The application does not write to the source phone. Data is staged in `.source-parts`, synced in chunks of up to 4 MiB and published without overwriting an existing backup file. A completed manifest is written only after the backup matches the initial inventory. Each file is checked on the source before and after copying, but this is not an atomic snapshot of the entire phone: avoid creating, editing or deleting source files during transfer. Newly added or removed file names cause the operation to stop. Empty folders are represented in the manifest; empty files are supported. Shared-storage symlinks are not copied.

If the source transfer fails, reconnect the original source and select **Resume interrupted source backup…**. Select the interrupted `Android-migration-*` directory. The software verifies the saved source identity and original snapshot. Existing complete files are rechecked. A partial prefix is checked using a remote SHA-256 calculation without retransmitting the prefix; it then resumes at the saved local byte offset. An incomplete read is discarded; already flushed bytes remain. A corrupted local partial or changed source file stops the backup and preserves files for inspection. Select **Resumable file restore…** after the source backup finishes. The normal uninterrupted workflow performs both phases automatically. Only the resumable layout has this new source engine; the two legacy layouts still use folder-level copies.

The new source path requires a modern ADB shell, Toybox `dd` with `iflag=skip_bytes,count_bytes`, `find -print0`, `stat`, `sha256sum` and shell `pipefail` support. These interfaces were checked against upstream Android source, but actual One UI and iodéOS builds have not been probed. Source and destination rate/ETA updates are per chunk, not continuous per-byte USB link measurements; source hashing/indexing can take considerable additional time. Preflight still uses the conservative folder-based estimate. The host backup is plaintext and requires a private or encrypted filesystem that supports hard links. No automatic reconnection or background service is used.

Companion source now includes basic call-history export/import with a desktop JSON validator and per-insert read-back checks for contacts, calendar events and calls. Android call-log permissions are hard restricted and may not be available to the companion. Existing SMS Import / Export remains the recommended guided workflow. No APK is shipped. The companion's `check-build.sh` performs explicit SDK checks and an offline Gradle build attempt on a prepared development machine. Syntax parsing does not establish Android compilation or runtime correctness.

## Scope and remaining work

- **Implemented:** automatic serial discovery, authorisation/connection states, Android boot and primary-user probes, shared storage access checks, device selection, unique direction confirmation, storage estimates, local shared-file backup, application package-name inventory, staged destination copy, read-back checksums, operation log, cooperative stop, folder-level byte progress, explicit APK selection and installation, recovery from a complete validated backup.
- **Added in v0.6:** destination-side byte-offset recovery, chunk-level progress/rate/ETA, default integrated resumable restore, companion JSON validation, native contacts/calendar companion source preview.
- **Added in v0.7:** source-side byte-offset recovery, source checksum validation, source chunk telemetry, source recovery GUI, native call-log source preview and provider read-back source code.
- **Not implemented or not validated:** truly continuous raw USB telemetry, unattended reconnect, direct folder merging, full provider round-trip validation, compiled native companion APK, native SMS/MMS integration; native call-log source is uncompiled, human-readable app names, unattended app-specific settings or WhatsApp/banking/2FA/private application data migration.
- Android's app sandbox prevents a universal private app-data migration on stock modern Android. No claim of a complete clone is made.
- The legacy `migrate.py` is retained from v0.1 for its shared hash functions and regression tests; the supported v0.8 entry point is `desktop.py`.

## Tests

```sh
python3 -m unittest -v
# For an X11 display (or via xvfb-run -a):
python3 gui_smoke.py
python3 gui_extensions_smoke.py
python3 gui_structured_smoke.py
python3 gui_resume_smoke.py
python3 gui_chunked_smoke.py
python3 gui_source_resume_smoke.py
python3 gui_messages_smoke.py
```

See `test-results.txt` for the executed results. Unit tests simulate phones with local directories; GUI smoke tests run the real Tk interface using the same simulated devices. No real ADB binary or physical phones were available in the development environment. No real device permissions, cable behaviour, Android vendor policy, or file sync semantics have been validated. First real test should use one small, replaceable folder (e.g. Music with a few tracks), not a full migration.

## Technical references

- Samsung contacts export: https://www.samsung.com/uk/support/mobile-devices/how-to-import-and-export-contacts-on-your-samsung-galaxy-smartphone/
- Calendar Import/Export: https://github.com/SufficientlySecure/calendar-import-export
- Android contacts provider: https://developer.android.com/identity/providers/contacts-provider
- Android Storage Access Framework: https://developer.android.com/training/data-storage/shared/documents-files
- Android calendar provider: https://developer.android.com/identity/providers/calendar-provider
- Android default handlers: https://developer.android.com/guide/topics/permissions/default-handlers
- Catima backup: https://catima.app/faq/
- Musicolet backup: https://krosbits.in/musicolet/docs/privacy_policy/musicolet_policy.htm
- WhatsApp transfer: https://faq.whatsapp.com/209942271778103/


- Android Toybox commands: https://android.googlesource.com/platform/external/toybox/+/refs/heads/main/Android.bp
- Android Toybox no-clobber move: https://android.googlesource.com/platform/external/toybox/+/master/toys/posix/cp.c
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

- AOSP Toybox byte-offset `dd` flags: https://android.googlesource.com/platform/external/toybox/+/72ec050c9e4ff3772c55a20a9068994529d562e9%5E1..72ec050c9e4ff3772c55a20a9068994529d562e9/
- Android shell `pipefail`: https://android.googlesource.com/platform/external/mksh/+/refs/heads/android15-automotiveos-dev/src/sh_flags.opt
- Android call log: https://developer.android.com/reference/android/provider/CallLog.Calls
- Android restricted permissions: https://developer.android.com/reference/android/Manifest.permission

License: GPL-3.0-or-later; see COPYING.
