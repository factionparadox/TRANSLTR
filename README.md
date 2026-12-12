# TRANSLTR

**Your escape hatch from Google.**

TRANSLTR transfers accessible data from ordinary Android phones to privacy-focused Android systems such as iodéOS, without a Google account, root or a proprietary migration service. Named after the supercomputer in Dan Brown’s *Digital Fortress*, with the purpose inverted: moving personal data back under its owner’s control.

Project repository: [factionparadox/TRANSLTR](https://github.com/factionparadox/TRANSLTR).

Independent GPL-3.0-or-later local Linux application. Development build; not hardware-certified. No custom Android companion APK is required or shipped. The optional app-metadata utility is a desktop command, not an application installed on a phone.

## Version and history

Current version: **0.10.1** (naming and packaging update to v0.10.0). The Git history reconstructs ten development snapshots from the original archives; those tags are not original historical commits or release certifications. Earlier backup directory names, journals, format identifiers and vault behaviour are intentionally unchanged. The new package conflicts with the former `android-migration` package; remove the old package before installing if your package manager asks. Keep your backup vault separately.

See [CHANGELOG.md](CHANGELOG.md) for snapshot history and [CONTRIBUTING.md](CONTRIBUTING.md) for development and publication.

## Requirements and starting

* Linux, Python 3.11+, Tkinter and Android Platform-Tools (`adb`). Verify using `python3 -m tkinter` and `adb version`. Linux USB access may require the distribution's Android udev rules. Do not run as root.
* Optional: Android build-tools `aapt2` (or `aapt`) on PATH, or in an existing Android SDK under `ANDROID_SDK_ROOT`, `ANDROID_HOME` or `~/Android/Sdk`. It is used only to read APK labels and icon paths. Optional Pillow (`python3 -c 'import PIL'`) enables raster icon resizing. No Gradle, compilation or SDK platform is needed for migration. If unavailable, the package ID and generic icon are shown.
* Two data-capable USB cables and enough private local computer storage for a full backup. The GUI uses a managed gocryptfs encrypted workspace by default. Never choose a cloud-sync directory.

Extract the archive, open its directory and run `python3 desktop.py`, or use the packaged `transltr` launcher. Install gocryptfs and FUSE first. The main window automatically discovers serials, identifies a unique ready Samsung and Fairphone, and asks you to confirm the source/destination direction. Other devices can be selected manually. No terminal commands or serial typing are needed for normal GUI transfers after launch.

## Encrypted backups (v0.10)

The main GUI opens in encrypted mode. Choose **Yes** to initialise a private, empty ciphertext directory (mode 0700, owned by your user), or **No** to unlock an existing vault. Enter a strong passphrase; creation requires confirmation. Do not run the GUI as root. Keep the ciphertext directory and its `gocryptfs.conf` together and keep your passphrase safe. A lost passphrase may mean permanent loss of the backup. Back up the whole ciphertext directory when the vault is locked.

The utility delegates encryption to upstream gocryptfs (default forward-mode configuration, encrypted names). The passphrase is sent over an anonymous stdin pipe; it is not stored in command-line arguments, a password file, application logs or environment variables. The application checks the mount identity, restricts managed backup and recovery paths to the mounted workspace, and stores media, APKs, export files, journals, manifests, verification scratch files and temporary metadata APKs there. Reopening the same vault makes saved journals available again, despite a new temporary mountpoint. The application refuses to start encrypted mode when the dependencies or mount are unavailable; there is no silent plaintext fallback. Closing the GUI normally unmounts the vault; a failed unmount is reported and can be retried. Do not force/lazy-unmount the vault during an operation. After a crash or forced exit, it may still be mounted; use `findmnt -t fuse.gocryptfs` and `fusermount3 -u <mountpoint>` (or `fusermount -u`) once no program is using it. No automatic recursive deletion is performed.

This protects stored backups while locked, not against a compromised or privileged host while unlocked. File sizes, counts and some filesystem metadata remain visible; plaintext can exist in RAM, swap, crash dumps, phone exports, and other programs' files or logs. Use encrypted swap/full-disk encryption for stronger host protection. The utility does not encrypt data on either phone or previously created v0.9 backups. `--unencrypted` explicitly opts out (with confirmation) for a user-managed filesystem. The legacy `migrate.py` CLI is not a managed encrypted workflow; use the GUI instead. Do not import old plaintext backups by pointing to them outside the vault; copy them into an unlocked vault manually and handle old copies separately. Export comparison inputs must also be inside the vault in encrypted mode. This is not a cryptographic audit. See HARDWARE-TESTS.md for real vault checks; the development environment lacks FUSE and gocryptfs.

## Linux packages

* Debian/Ubuntu: `sudo apt install ./transltr_0.10.1-1_all.deb` from the package directory. Tested package construction and extraction on Debian, not a clean dependency installation.
* Arch: extract the separate Arch build bundle, enter its directory and run `makepkg -si` as a normal user. The recipe declares dependencies and verifies the bundled source checksum. `makepkg` is unavailable in the development environment; this recipe has not been built by Arch's toolchain here.
* Other Linux: extract source and run `python3 desktop.py` after installing Python 3.11+, Tk, ADB, gocryptfs and FUSE. `sh packaging/install-tree.sh STAGING_ROOT` stages the application, launcher, desktop entry, icon and docs for your own packaging. Do not run it against the live filesystem root.

Launch `transltr` from the desktop menu or terminal after installation. No Android companion APK, Gradle or SDK platform is needed. AAPT/AAPT2 and Pillow remain optional for app metadata.

## Phone preparation

1. Both phones must have completed setup and be running normal Android, user 0. Unlock them after boot. Do not use recovery, fastboot, Samsung Download Mode, work profiles or Secure Folder. No root or bootloader changes are needed.
2. Samsung: Settings > About phone > Software information > tap Build number seven times; Settings > Developer options > USB debugging. If USB commands are blocked, temporarily disable Auto Blocker in Security and privacy. Settings names may vary by version.
3. Fairphone: Settings > About phone > tap Build number seven times; Settings > System > Developer options > USB debugging. Search Settings if necessary.
4. Connect both to your Linux computer and approve the debugging authorisation prompts. The app only uses USB devices. ADB alone cannot distinguish unplugged phones from debugging disabled; check cables, ports and permissions if absent.
5. On completion, disable USB debugging, revoke the computer's debugging permission if desired, and restore Auto Blocker if changed. Keep the Samsung intact until you have independently checked your data.

## Media migration

Select shared directories and an existing private backup location. Click **Check readiness & space**, then **Begin verified transfer** and confirm direction. Default **Resumable standard folders** mode creates a source snapshot inventory of paths, sizes and SHA-256 hashes, transfers files in 4 MiB chunks, checks the local backup, and restores into `Music/Migration-<id>`, `DCIM/Migration-<id>`, etc. Existing destination files are not merged, deduplicated or overwritten. Both directions preserve verified partial files and rehash partial prefixes before continuing. Avoid modifying either device's migration files during the operation. No atomic source snapshot is possible. Source files are never deleted. The other two legacy layouts perform folder-level backup/copy/readback and do not support automatic reconnection. Android media scanning and application indexing are not guaranteed.

**Automatic USB recovery (new in v0.9)** is enabled by default for resumable media workflows. After a recognised transport interruption with an established journal, the worker polls device discovery, checks the original serial, manufacturer, model and USB transport, and resumes the original journal if that same device is ready. It waits up to roughly two minutes per attempt (individual ADB probes can extend this), up to three retries per phase. Cancel stops the wait cooperatively; retry count is bounded. Corruption, changed files, conflicts and other non-transport failures stop instead of retrying. The app does not silently select a different destination; idle selections are remembered when a device disappears. The initial source and destination phases also check the original device identity and wait for it to return before allocating a new journal. Automatic retry is not applied to errors during initial folder allocation after that check, to APK installs, export copying or provider imports. After a failed automatic recovery, manually select the existing backup or journal. Restarting the process does not automatically restart a transfer. ADB commands can block until their timeout or completion.

Use **Resume interrupted source backup** for the saved source directory containing `source-journal.json`. Use **Resumable file restore** for a completed backup (`manifest.json` and `files/`) and its `resume-*.json` journal. A new restore creates new import directories. Use **Restore verified backup** for the legacy full-folder readback workflow; it creates new directories instead of resuming. Local files and reports are retained after failure; read the operation log. Progress is at chunk boundaries for resumable mode; estimates include overhead and may change or be unknown. Verification checks files against hashes, not whether apps can open them.

## Applications

Choose **Select and migrate apps**. Missing third-party apps appear with package ID, name (when resolvable) and a raster icon (when supported). The program uses `pm path`, copies the base APK temporarily, and calls `aapt2 dump badging` or `aapt dump badging` locally; it never executes the APK. The scan can be slow and skips base APKs larger than 256 MiB. Adaptive/vector icons, split-only resources, missing metadata and localized labels may be unresolved; generic icons and package IDs are displayed instead. No online metadata lookup or SDK download occurs. Temporary APKs are removed after inspection. The app list does not classify applications by privacy; deselect any you don't want. Nothing is selected by default.

Confirmed installation extracts base and split APKs and records hashes. Existing packages are skipped and ADB's `-R` option prevents replacement. Installation is not proof of app launch or account compatibility. Private data, authentication tokens, DRM, banking and credentials cannot be cloned by this process. APK copies and reports remain in the host backup folder.

## Personal data and app backups — no custom APK

In **Personal data & app backups**, choose a category. Export on the S24 to internal Download using the appropriate app, find the export with the desktop utility, select it explicitly, copy/verify, then import it on iodéOS with the relevant app. Follow prompts and permissions yourself. Verify the actual imported records. The GUI shows `import pending` after a verified copy, never `import successful`. Existing records may duplicate.

| Data | Existing app / workflow |
|---|---|
| Contacts | Export/import a VCF from the Contacts application |
| Calendars | An ICS-compatible calendar export/import application, e.g. Calendar Import/Export |
| SMS/MMS | SMS Import / Export on both phones; ZIP with attachments; temporarily grant default SMS role for import and restore preferred SMS app afterwards |
| Call history | SMS Import / Export JSON; restricted permissions can prevent import |
| Catima | Built-in ZIP backup export/import |
| Musicolet | Built-in backup/restore, after music migration |
| WhatsApp | Native Android-to-Android chat transfer (not read by desktop tool) |

No custom APK or provider writes from desktop. Historical companion-export format validators remain in source for backwards compatibility with v0.6–v0.8 exports; the native companion source and its GUI menu entries are removed. Third-party applications are not bundled.

### Independent export comparison (new in v0.9)

After importing, make a fresh independent export of the destination on the phone and copy it to the computer. Select the source and destination files in the comparison dialog. Contacts and calendar comparisons use unfolded VCF/ICS records. Contacts compare all exact unfolded properties without ordering; calendar compares exact event lines including nested alarms, in order. Regenerated IDs, formatting, timestamps and property ordering can cause unmatched records; this is not semantic equivalence, and calendar-level timezone definitions are outside its scope. Calls compare number, type, date and duration (not other fields). SMS/MMS comparison checks selected metadata and referenced attachment hashes from SMS I/E v2 ZIP files. All comparisons count duplicates as separate records, report matching/unmatched counts, and do not display personal content. They cannot prove that providers behave correctly or that every field was preserved. Unmatched records need manual inspection. For exact comparison use matching export formats and versions.

## Validation

`python3 -m unittest discover -v` runs desktop unit tests. On a Linux display or Xvfb, run the `gui_*smoke.py` tests individually. The included `test-results.txt` records actual executed tests. These are simulated phone tests and synthetic archives/metadata, not physical Android tests. ADB and AAPT2 are unavailable in the development environment. Actual badging output from the S24, real USB operations and Android provider imports are unverified. Run `python3 hardware_check.py` for read-only readiness, or see HARDWARE-TESTS.md for the opt-in synthetic-file hardware exercise and manual provider roundtrip checks. Native provider instrumentation is out of scope now that no custom APK is required; no provider test is marked passed.

## References

* gocryptfs: https://github.com/rfjakob/gocryptfs/blob/master/Documentation/MANPAGE.md ; https://nuetzlich.net/gocryptfs/forward_mode_crypto/
* Packaging: https://www.debian.org/doc/debian-policy/ap-pkg-binarypkg.html ; https://man.archlinux.org/man/PKGBUILD.5.en.html
* Android ADB: https://developer.android.com/tools/adb and https://android.googlesource.com/platform/packages/modules/adb/+/HEAD/docs/user/adb.1.md
* Android AAPT2: https://developer.android.com/tools/aapt2 ; badging implementation: https://android.googlesource.com/platform/frameworks/base/+/9d3dff4ab84820404b6b130bd5435cf578dc87cf/tools/aapt2/dump/DumpManifest.cpp
* SMS Import / Export: https://github.com/tmo1/sms-ie
* Calendar Import/Export: https://github.com/SufficientlySecure/calendar-import-export
* RFC 6350: https://www.rfc-editor.org/rfc/rfc6350 ; RFC 5545: https://www.rfc-editor.org/rfc/rfc5545
* Android private app data restriction: https://developer.android.com/about/versions/12/behavior-changes-12#adb-backup-restrictions
* Catima: https://catima.app/faq/ ; WhatsApp transfer: https://faq.whatsapp.com/209942271778103/

GPL-3.0-or-later; see COPYING. No affiliation with Platinum Linux, Samsung, Fairphone or iodéOS.
