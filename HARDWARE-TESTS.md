# Physical validation checklist — not executed in development environment

Use disposable test devices or backed-up data and a private Linux computer. Keep the S24 intact. Do not wipe, unlock/relock, root or change its normal operating system to test this project. Do not use valuable data as the first test. No test below is marked passed.

| Case | Expected outcome |
|---|---|
| ADB missing, disconnected, USB debugging off | Helpful blocker, no transfer |
| Unauthorised, offline, normal boot incomplete | Correct state, no write |
| Two USB devices ready | Auto-select Samsung source and Fairphone destination; confirm direction |
| Synthetic file read / intentional stop and resume | `hardware_check.py --exercise` verifies source hash, byte offset and target hash; no source writes |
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

The development environment has neither ADB nor access to either phone. Running the prerequisite probe returned a missing-ADB error. Automated desktop tests use simulated devices. No custom APK is needed. Provider roundtrip testing is manual, not Android instrumentation.

## Encrypted vault — real Linux validation required

Run as a normal user on Linux with gocryptfs and FUSE installed. Create a new private vault in a test directory. Use synthetic, non-sensitive data first. Check that the GUI only allows backup and recovery paths in the mounted workspace. Perform a small media backup with an interrupted USB connection; exit normally and verify that the decrypted mount disappears and only ciphertext remains. Reopen with the correct passphrase and resume the same journal. Test a wrong passphrase: no mount or plaintext backup should be created. Test unavailable FUSE: encrypted mode must refuse to start. Test closing while a file is held open: the app must report unmount failure, preserve data, and permit retry. Verify that reopening shows the expected files and SHA-256 hashes. Do not use lazy or forced unmount during a transfer. Keep both phones and their original files intact.

These physical encryption/mount and phone checks were not executed in the development environment.
