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
| Native companion build | Android compile succeeds; verify manifest and install only on test device |
| SMS permission denied or restricted | Explain failure; no role change, no outgoing SMS |
| Native SMS export | Compare synthetic sent/received text including non-ASCII, multiline, dates and counts against independent SMS I/E export |
| Native MMS export | Compare test group, image, audio and multipart messages; validate attachment hashes; test missing part and unsupported report handling |
| SMS I/E import | On disposable destination only, approve role, import synthetic messages, restore normal SMS app; check incoming delivery after role restoration |
| Post-import comparison | Re-export destination, compare counts and selected fields, then manually inspect all synthetic records and attachments |
| Contacts/calendar/calls | Test permissions denied, unsupported fields, read-back, duplicates and provider normalisation, local-account choice |
| Actual S24 → Fairphone | Only after prior tests pass, migrate representative data then verify all important apps/data independently; keep source intact |

The development environment has neither ADB nor access to either phone. Running the prerequisite probe returned a missing-ADB error. Automated desktop tests use simulated devices. Java syntax parsing is not Android compilation.
