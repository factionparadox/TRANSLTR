# TRANSLTR

**Your escape hatch from Google.**

TRANSLTR transfers accessible data from ordinary Android phones to privacy-focused Android systems such as iodéOS, without a Google account, root or a proprietary migration service. Named after the supercomputer in Dan Brown’s *Digital Fortress*, with the purpose inverted: moving personal data back under its owner’s control.

Project repository: [factionparadox/TRANSLTR](https://github.com/factionparadox/TRANSLTR).

Independent GPL-3.0-or-later local Linux application. Development build; not hardware-certified. No custom Android companion APK is required or shipped. The optional app-metadata utility is a desktop command, not an application installed on a phone.

## Version and history

Current version: **0.19.0**. The Git history reconstructs ten development snapshots from the original archives; those tags are not original historical commits or release certifications. Earlier backup directory names, journals, format identifiers and vault behaviour are intentionally unchanged. The new package conflicts with the former `android-migration` package; remove the old package before installing if your package manager asks. Keep your backup vault separately.

See [CHANGELOG.md](CHANGELOG.md) for snapshot history and [CONTRIBUTING.md](CONTRIBUTING.md) for development and publication.

## Requirements and starting

* Linux, Python 3.11+, GTK 4 with PyGObject, and Android Platform-Tools (`adb`). On Arch: `sudo pacman -S python-gobject gtk4 android-tools gocryptfs`. On Debian/Ubuntu: `sudo apt install python3-gi gir1.2-gtk-4.0 adb gocryptfs`. Verify using `adb version`. Linux USB access may require the distribution's Android udev rules. Do not run as root.
* Optional: Android build-tools `aapt2` (or `aapt`) on PATH, or in an existing Android SDK under `ANDROID_SDK_ROOT`, `ANDROID_HOME` or `~/Android/Sdk`. It is used only to read APK labels and icon paths. Optional Pillow (`python3 -c 'import PIL'`) enables raster icon resizing. No Gradle, compilation or SDK platform is needed for migration. If unavailable, the package ID and generic icon are shown.
* Two data-capable USB cables and enough private local computer storage for a full backup. The GUI uses a managed gocryptfs encrypted workspace by default. Never choose a cloud-sync directory.

Run `transltr` (or `python3 desktop.py` from the source folder). Install gocryptfs and FUSE first.

## Using it

1. The first time, TRANSLTR offers to create an encrypted vault in `~/TRANSLTR-vault` and asks for a passphrase. After that it remembers where the vault is and only asks for the passphrase. Only the vault's location is stored, never the passphrase.
2. Plug in both phones (see Phone preparation). TRANSLTR finds them and picks the Samsung as **From** and the Fairphone as **To**; the ⇄ button swaps them.
3. Tick what to move and press **Transfer**. It checks both phones and the free space, asks you to confirm once, then works in two steps: copying from the S24 into the vault, then copying to the Fairphone and checking every file.
4. If a cable comes out, plug it back in: it carries on by itself. If it stops for any other reason, press **Transfer** again and it offers to continue where it stopped.

Apps, contacts, messages and the Leaving Google checklist are on the buttons along the bottom. **Advanced** has the folder-copy modes, the backup location for unencrypted mode, and manual recovery tools.

## Encrypted backups

The main GUI opens in encrypted mode. Choose **Yes** to initialise a private, empty ciphertext directory (mode 0700, owned by your user), or **No** to unlock an existing vault. Enter a strong passphrase; creation requires confirmation. Do not run the GUI as root. Keep the ciphertext directory and its `gocryptfs.conf` together and keep your passphrase safe. A lost passphrase may mean permanent loss of the backup. Back up the whole ciphertext directory when the vault is locked.

The utility delegates encryption to upstream gocryptfs (default forward-mode configuration, encrypted names). The passphrase is sent over an anonymous stdin pipe; it is not stored in command-line arguments, a password file, application logs or environment variables. The application checks the mount identity, restricts managed backup and recovery paths to the mounted workspace, and stores media, APKs, export files, journals, manifests, verification scratch files and temporary metadata APKs there. Reopening the same vault makes saved journals available again, despite a new temporary mountpoint. The application refuses to start encrypted mode when the dependencies or mount are unavailable; there is no silent plaintext fallback. Closing the GUI normally unmounts the vault; a failed unmount is reported and can be retried. Do not force/lazy-unmount the vault during an operation. After a crash or forced exit, it may still be mounted; use `findmnt -t fuse.gocryptfs` and `fusermount3 -u <mountpoint>` (or `fusermount -u`) once no program is using it. No automatic recursive deletion is performed.

This protects stored backups while locked, not against a compromised or privileged host while unlocked. File sizes, counts and some filesystem metadata remain visible; plaintext can exist in RAM, swap, crash dumps, phone exports, and other programs' files or logs. Use encrypted swap/full-disk encryption for stronger host protection. The utility does not encrypt data on either phone or previously created v0.9 backups. `--unencrypted` explicitly opts out (with confirmation) for a user-managed filesystem. The legacy `migrate.py` CLI is not a managed encrypted workflow; use the GUI instead. Do not import old plaintext backups by pointing to them outside the vault; copy them into an unlocked vault manually and handle old copies separately. Export comparison inputs must also be inside the vault in encrypted mode. This is not a cryptographic audit. Creating, writing, locking, reopening, wrong-passphrase refusal and a whole migration into the vault are tested with real gocryptfs and FUSE (`tests/test_vault_real.py`); HARDWARE-TESTS.md lists the checks to repeat on your own computer.

## Linux packages

* Debian/Ubuntu: `sudo apt install ./transltr_0.19.0-1_all.deb` from the package directory. Tested package construction and extraction on Debian, not a clean dependency installation.
* Arch: extract the separate Arch build bundle, enter its directory and run `makepkg -si` as a normal user. The recipe declares dependencies and verifies the bundled source checksum. `makepkg` is unavailable in the development environment; this recipe has not been built by Arch's toolchain here.
* Other Linux: extract source and run `python3 desktop.py` after installing Python 3.11+, GTK 4 with PyGObject, ADB, gocryptfs and FUSE. `sh packaging/install-tree.sh STAGING_ROOT` stages the application, launcher, desktop entry, icon and docs for your own packaging. Do not run it against the live filesystem root.

Launch `transltr` from the desktop menu or terminal after installation. No Android companion APK, Gradle or SDK platform is needed. AAPT/AAPT2 and Pillow remain optional for app metadata.

## Check your phones first

With both phones prepared and connected (below), run:

```
transltr-check --exercise
```

(or `python3 hardware_check.py --exercise` from the source folder). It confirms both phones are ready and that their shells have every command TRANSLTR uses. It then rehearses a transfer: on the S24 it only reads one existing file and never prints its name, and on the Fairphone it writes a synthetic test file into one new folder in Download, after a single y/n keypress. Without `--exercise` it only checks readiness. Nothing is ever written to the S24.

You do not need a spare phone. TRANSLTR never writes to, moves or deletes anything on the source phone; the only phone it writes to is the destination, and only into new folders.

## Phone preparation

1. Both phones must have completed setup and be running normal Android, user 0. Unlock them after boot. Do not use recovery, fastboot, Samsung Download Mode, work profiles or Secure Folder. No root or bootloader changes are needed.
2. Samsung: Settings > About phone > Software information > tap Build number seven times; Settings > Developer options > USB debugging. If USB commands are blocked, temporarily disable Auto Blocker in Security and privacy. Settings names may vary by version.
3. Fairphone: Settings > About phone > tap Build number seven times; Settings > System > Developer options > USB debugging. Search Settings if necessary.
4. Connect both to your Linux computer and approve the debugging authorisation prompts. The app only uses USB devices. ADB alone cannot distinguish unplugged phones from debugging disabled; check cables, ports and permissions if absent.
5. On completion, disable USB debugging, revoke the computer's debugging permission if desired, and restore Auto Blocker if changed. Keep the Samsung intact until you have independently checked your data.

## Media migration

**What to move** is a browser of the source phone's storage, starting at its root, with nothing ticked. Click a folder to open it, **‹ Up** to go back, and tick any folders or single files to copy, at any depth; the line underneath lists what is ticked and its total size. Ticking a folder includes everything inside it. `Android/` (app internals) and hidden items are never shown. If the phone's storage cannot be read, the usual folders are offered instead. Then press **Transfer**. The default mode creates a source snapshot inventory of paths, sizes, dates and SHA-256 hashes (hashed on the phone, many files per command), copies files to the computer (files up to 64 MiB in batches with adb's own file protocol, bigger ones in resumable 4 MiB chunks), checks the local backup, and restores each file to the same path it had on the source: `DCIM/Camera/IMG_1234.jpg` goes to `DCIM/Camera/IMG_1234.jpg`. Nothing on the destination is ever overwritten: a file that is already there and identical is left alone, and a different file with the same name is kept, with the copy saved alongside as `IMG_1234 (2).jpg` and listed in the log. Each restored file keeps its original date, so galleries sort old photos and screenshots correctly; if a phone refuses the date, the file is still copied and verified. Gallery thumbnail caches (`.thumbnails`) and Android's recycle bin (`.trashed-*`) are not copied. Photos taken or files downloaded on the S24 after indexing are listed in the log and left for a later run; they do not stop the backup. Both directions preserve verified partial files and rehash partial prefixes before continuing. Avoid changing files on either phone during the transfer. No atomic source snapshot is possible. Source files are never deleted. The two folder-copy modes under **Advanced** still put files in new `Migration-<id>` folders; they perform folder-level backup/copy/readback and do not support automatic reconnection. Android media scanning and application indexing are not guaranteed.

**Automatic USB recovery (new in v0.9)** is enabled by default for resumable media workflows. After a recognised transport interruption with an established journal, the worker polls device discovery, checks the original serial, manufacturer, model and USB transport, and resumes the original journal if that same device is ready. It waits up to roughly two minutes per attempt (individual ADB probes can extend this), up to three retries per phase. Cancel stops the wait cooperatively; retry count is bounded. Corruption, changed files, conflicts and other non-transport failures stop instead of retrying. The app does not silently select a different destination; idle selections are remembered when a device disappears. The initial source and destination phases also check the original device identity and wait for it to return before allocating a new journal. Automatic retry is not applied to errors during initial folder allocation after that check, to APK installs, export copying or provider imports. After a failed automatic recovery, manually select the existing backup or journal. Restarting the process does not automatically restart a transfer. ADB commands can block until their timeout or completion.

Use **Resume interrupted source backup** for the saved source directory containing `source-journal.json`. Use **Resumable file restore** for a completed backup (`manifest.json` and `files/`) and its `resume-*.json` journal. A new restore creates new import directories. Use **Restore verified backup** for the legacy full-folder readback workflow; it creates new directories instead of resuming. Local files and reports are retained after failure; read the operation log. Progress is at chunk boundaries for resumable mode; estimates include overhead and may change or be unknown. Verification checks files against hashes, not whether apps can open them.

## Applications

Choose **Select and migrate apps**. Missing third-party apps appear with package ID, name (when resolvable) and a raster icon (when supported). The program uses `pm path`, copies the base APK temporarily, and calls `aapt2 dump badging` or `aapt dump badging` locally; it never executes the APK. The scan can be slow and skips base APKs larger than 256 MiB. Adaptive/vector icons, split-only resources, missing metadata and localized labels may be unresolved; generic icons and package IDs are displayed instead. No online metadata lookup or SDK download occurs. Temporary APKs are removed after inspection. The app list does not classify applications by privacy; deselect any you don't want. Nothing is selected by default.

Confirmed installation extracts base and split APKs and records hashes. Existing packages are skipped and ADB's `-R` option prevents replacement. Installation is not proof of app launch or account compatibility. Private data, authentication tokens, DRM, banking and credentials cannot be cloned by this process. APK copies and reports remain in the host backup folder.

## Everything in one Transfer

Under the file browser, **Also move** has tick boxes for **Contacts**, **Call history**, **Calendars**, **Texts & picture messages** and **Apps**, all ticked to begin with. One press of **Transfer** copies your chosen files, then all of those, phone to phone, like Samsung's Smart Switch. The old phone is only ever read.

* **Contacts, call history and calendars** are read from the old phone's own databases over USB. Android 16 doesn't let a USB connection add them, so TRANSLTR's small helper app (below) adds them on the new phone, with permission TRANSLTR grants it while it's installed. Records are only added, never changed or deleted, and running it again adds nothing twice. Calendar events go into a new local calendar called "From the old phone". Contact photos and group memberships are not copied.
* **Texts and picture messages (SMS and MMS)**, with their photos and group chats. Android only lets the default SMS app add messages, so the helper app is made the SMS app for the minute or so it takes, then puts your own SMS app back and uninstalls the helper. If the run is cut short, the next Transfer or `transltr-check` puts your SMS app back first. A text that arrives during that minute is kept; a picture message that arrives then may not be, so avoid sending yourself any while it runs. The helper's source is in `android/sms-helper`; `android/build-sms-helper.sh` rebuilds it.
* **Apps**: every app on the old phone that the new one doesn't have is installed. Only the apps, not their data or sign-ins.
* Phone makers can restrict what USB access may do. `transltr-check` shows what your old phone lets TRANSLTR read, and `transltr-check --exercise` rehearses the SMS app switch on the new phone, adding one test message and deleting it straight away. Anything blocked is reported at the end without stopping the rest.

## TRANSCRIBR: back a phone up into one file

**TRANSCRIBR: back up to a file…** opens a second window. It keeps a whole phone in one encrypted file on your computer or any drive, and restores any phone from it. No server, and no spare room needed on the phone.

* **Back Up** stores everything in the phone's storage, contacts, call history, calendars, texts and picture messages, and your apps (the apps, not their data). Untick anything you don't want. The phone is only read.
* **The file grows.** A later backup into the same file adds only what changed, as a new dated backup inside it. Any of them can be restored. Unchanged files are found by name, size and date, so a second backup doesn't re-read the whole phone.
* **Restore…** puts a backup onto whichever phone is plugged in, including the one it came from after a reset. It only adds: nothing is replaced or removed, and running it twice adds nothing twice.
* **Check backup** reads back every item in the newest backup and checks it against its fingerprint.
* **One password** opens the file. It is asked for twice when the file is made and is never stored. If it is forgotten, nobody can open the backup.
* The file is encrypted throughout, names included (AES-256-GCM, with the password stretched by scrypt). A backup that is cut short leaves the file exactly as it was.
* While it works, files pass through a working folder inside TRANSLTR's unlocked vault, and are removed from it as they are stored or restored.

### App data (experimental)

Android lets only its own backup system read apps' private data. On iodéOS that is Seedvault. **App data…** points Seedvault at TRANSCRIBR through the USB cable: TRANSCRIBR runs a small server on the computer that only the cabled phone can reach, Seedvault backs up to it as if it were a cloud, and what it stores goes into your backup file at the next **Back Up**. Nothing goes over Wi-Fi and nothing is kept on the phone.

Seedvault asks for an address, a user name, a password and shows its own 12 recovery words. Tap a box on the phone and press the matching button, and TRANSCRIBR types it; it can read the 12 words off the phone's screen and keeps them inside the backup file, so a restore can type them back.

This part has only been tested against a stand-in for the phone. Seedvault's WebDAV support is itself marked beta, it may refuse an unencrypted address, and its screens may hide the words from being read. Some apps (Signal, most banking apps) refuse to be backed up by any means.

## Leaving Google: what a USB copy cannot move

Some things are not files on the S24. The **Leaving Google: checklist** button lists them: two-factor codes (move them before anything else), photos that exist only in Google Photos, Google account data (use Google Takeout), Samsung Notes and Health, chats with their own transfer, banking apps, wallet cards and eSIMs. Keep the S24 intact until you have checked everything on the Fairphone.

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

`python3 -m unittest discover -s tests -v` runs the tests. Most use simulated phones in Python. The end-to-end tests go further: they use fake phones (`tests/fakephone`) where every command TRANSLTR sends is run by Android's own shell (mksh) and toybox utilities, in a private mount namespace. These tests pull the "cable" on either phone at many different moments and check that each migration still completes with identical contents and dates, and that no command that could write was ever sent to the source. They need `mksh`, `toybox`, `unshare` and coreutils `dd`, and skip themselves otherwise. `TRANSLTR_THOROUGH=1` tests every disconnect point (about ten minutes). The encrypted vault is tested with real gocryptfs and FUSE where available. On a Linux display or Xvfb, run the `tests/gui_*smoke.py` files individually; `tests/gui_endtoend_smoke.py` drives the real GUI and ADB wrapper against the fake phones.

What is still unverified: real phones. The fake phones run the same shell and tools as Android but are not Android: storage permissions, MediaStore indexing and Samsung-specific behaviour are not reproduced. `transltr-check --exercise` (above) is the real-hardware check; HARDWARE-TESTS.md has the full checklist. No provider test is marked passed.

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
