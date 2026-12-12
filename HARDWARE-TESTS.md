# Physical validation checklist — not yet run on real phones

Keep the S24 intact. Do not wipe, unlock/relock, root or change its normal operating system to test this project. TRANSLTR only reads from the source, so a spare phone is not needed; the destination only receives new folders.

## Suggested order with your own two phones

1. `transltr-check`: both phones detected, the right one chosen as source, and every shell command TRANSLTR uses present on each.
2. `transltr-check --exercise`: a read-only rehearsal on the S24 and a synthetic file on the Fairphone, including an intentional stop and resume. Note whether it reports that file dates can be restored.
3. A small real run in the GUI: select one small folder (for example Ringtones or Documents), transfer it, and check the files on the Fairphone in its file manager and gallery, including their dates.
4. Pull a cable during a second small run and plug it back in; it should continue by itself.
5. The full migration. Keep the S24 until you have checked everything on the Fairphone.

## Full checklist

| Case | Expected outcome |
|---|---|
| ADB missing, disconnected, USB debugging off | Helpful blocker, no transfer |
| Unauthorised, offline, normal boot incomplete | Correct state, no write |
| Two USB devices ready | Auto-select Samsung source and Fairphone destination; confirm direction |
| Rehearsal | `transltr-check --exercise` verifies ranged and batched source reads against the phone's own hashes, a synthetic destination file stopped and resumed at a byte offset, and date restoration; no source writes |
| Dates in the gallery | After a small run, photos, screenshots and videos appear under their original dates on the Fairphone |
| Caches skipped | `DCIM/.thumbnails` and `.trashed-*` files are not on the Fairphone |
| Actual cable disconnect during synthetic transfer | Retain partials; reconnect and retry; verify no overwrite, hashes and journal |
| Empty files, Unicode names, 4 GiB+ file | Verify size and byte contents with selected fixture only |
| Destination full / conflicting file | Fail safely, source retained |
| APK migration | Use disposable third-party app; split APK installation and launch; no private data promise |
| SMS permission denied or restricted | Explain failure; no role change, no outgoing SMS |
| SMS I/E export | Create synthetic sent/received text including non-ASCII and multiline; export and compare counts and dates |
| MMS export via SMS I/E | Export synthetic group, image, audio and multipart messages; validate attachment hashes and inspect received attachments |
| SMS I/E import | On disposable destination only, approve role, import synthetic messages, restore normal SMS app; check incoming delivery after role restoration |
| Post-import comparison | Re-export destination, compare counts and selected fields, then manually inspect all synthetic records and attachments |
| Contacts/calendar/calls | Use existing exporter/importer apps; create synthetic records with multiple numbers, recurring calendar events, reminders and known calls. Export before and after import, compare with desktop, inspect differences and provider UI. Test denied permissions and duplicates; do not send actual calls or messages without consent. |
| Application labels/icons | Install optional aapt2 and Pillow; test installed app names, raster icons, package-ID fallback and selected install. |
| Automatic recovery | Enable checkbox; disconnect source and destination separately after journal creation; reconnect the same phone; confirm journal reuse and final hashes. Test cancellation during wait and wrong device refusal. |
| Actual S24 → Fairphone | Only after prior tests pass, migrate representative data then verify all important apps/data independently; keep source intact |

No row above has been run on real phones yet. The automated tests use simulated phones and fake phones that run Android's shell and toybox (see README, Validation); they do not reproduce Android's storage permissions, MediaStore or Samsung-specific behaviour. No custom APK is needed. Provider roundtrip testing is manual, not Android instrumentation.

## Encrypted vault — real Linux validation required

Run as a normal user on Linux with gocryptfs and FUSE installed. Create a new private vault in a test directory. Use synthetic, non-sensitive data first. Check that the GUI only allows backup and recovery paths in the mounted workspace. Perform a small media backup with an interrupted USB connection; exit normally and verify that the decrypted mount disappears and only ciphertext remains. Reopen with the correct passphrase and resume the same journal. Test a wrong passphrase: no mount or plaintext backup should be created. Test unavailable FUSE: encrypted mode must refuse to start. Test closing while a file is held open: the app must report unmount failure, preserve data, and permit retry. Verify that reopening shows the expected files and SHA-256 hashes. Do not use lazy or forced unmount during a transfer. Keep both phones and their original files intact.

The vault's creation, locking, reopening, wrong-passphrase refusal and a migration into it pass with real gocryptfs and FUSE in the test suite. Repeat the checks above on your own computer, since FUSE setups differ.
