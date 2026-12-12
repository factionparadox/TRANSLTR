# Native Android companion — uncompiled source preview

This GPL-3.0-or-later companion is intentionally separate from the desktop executable. No APK or Gradle wrapper binary is included. Java syntax was checked, but Android compilation and on-device tests have not been run. Do not use it with valuable data until verified.

## Build on a suitable development machine

Requires JDK 17, an Android SDK with API 35, Android build tools and Gradle compatible with Android Gradle Plugin 8.9.2 (Gradle 8.11.1). Configure `ANDROID_HOME` or `local.properties` to locate your SDK. From this directory use `gradle :app:assembleDebug`. Dependencies are resolved by Gradle from the declared repositories; the app itself declares no network permission. The debug APK, if the build succeeds, will be under `app/build/outputs/apk/debug/`. The initial build requires locally available dependencies or access to the repositories. No build result is claimed here.

## Design and test workflow

- Only contacts, calendar or call-log provider access is requested, according to the selected task. Select a local document through Android's file picker; approve imports explicitly. No root, network, private app data or SMS permission. Call-log permissions are hard restricted and may not be granted by Android.
- Export basic contacts or simple events into internal Download on the source. Desktop `Personal data & app backups…` has matching companion JSON adapters to validate and transfer the file. Open the companion on the destination, choose the corresponding import, select the transferred file, review the confirmation. This is a guided, not unattended, workflow.
- Format is `localmigration/1`; records have a `kind` of `contacts`, `calendar` or `calls`, a `records` array and an `omitted` count. Contact fields are limited to structured names, phones and emails. Events are simple, non-recurring entries without reminders/attendees; calendar grouping and other metadata are not preserved. Retain complete VCF/ICS originals.
- The companion attempts to create local contacts and refuses calendar import without exactly one writable local calendar. Exact basic-record matching is not comprehensive deduplication; account/provider normalisation can alter matching. Basic call entries preserve number, timestamp, duration, incoming/outgoing/missed type and number presentation; voicemail, SIM/account metadata and other fields are excluded. Imports mark calls as read, not new. An error can leave a partial import. No source records are intentionally modified and no existing destination records are intentionally updated.
- First build, Android-type-check and run on disposable devices or an emulator. Test denied permissions, invalid files, local account selection, existing records, unsupported field omissions, all-day/time zone behaviour, partial failure and duplicate reimport. Read the provider back independently and compare every imported field. v0.7 adds exact basic-field read-back checks for each new insert. These are source only and not provider-tested. Normalisation can produce a reported mismatch; records are retained rather than removed. Do not equate a successful insert result with verified migration. Only after tests should it be tried on real data, initially with synthetic records.

## Official documentation

- https://developer.android.com/identity/providers/contacts-provider
- https://developer.android.com/identity/providers/calendar-provider
- https://developer.android.com/training/data-storage/shared/documents-files
- https://developer.android.com/build/releases/past-releases/agp-8-9-0-release-notes

## Offline build check

Run `./check-build.sh` after configuring Android SDK 35, JDK and Gradle. It checks prerequisites and runs `gradle --offline :app:assembleDebug`. Dependencies must already be cached. `java tools/ParseMigrationJava.java app/src/main/java/org/localmigration/companion/MainActivity.java` runs syntax parsing only. Neither is a substitute for provider/emulator testing.

- https://developer.android.com/reference/android/provider/CallLog.Calls
- https://developer.android.com/reference/android/Manifest.permission
