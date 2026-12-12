# Development

TRANSLTR is an independent GPL-3.0-or-later project. Keep migration local, explicit and non-destructive. Do not commit phone exports, backup journals, personal data, credentials or vault contents. The ignore file is a convenience, not a security boundary; review `git status` and staged diffs before committing.

Run the tests with `python3 -m unittest discover -s tests -v`. The end-to-end tests need `mksh`, `toybox`, `unshare` and coreutils `dd` (they skip themselves otherwise); set `TRANSLTR_THOROUGH=1` to test every disconnect point. GUI smoke tests require GTK 4 (PyGObject) and a display: `for f in tests/gui_*smoke.py; do xvfb-run -a python3 $f; done`. Format with `black -l 110`. Consult HARDWARE-TESTS.md for actual device and vault validation; simulated tests do not substitute for these.

## Hosting

The project repository is [factionparadox/TRANSLTR](https://github.com/factionparadox/TRANSLTR). For the initial publication from the reconstructed Git bundle, clone the bundle, set your own author identity locally for future commits, and replace the bundle origin with the GitHub remote:

```sh
git remote set-url origin https://github.com/factionparadox/TRANSLTR.git
git push -u origin main
git push origin --tags
```

The archive-reconstruction author is a placeholder for the reconstructed snapshots, not a claim about original authorship. The repository URL is the destination supplied by the project owner.

## The message helper app

`android/transltr-sms-helper.apk` is built from `android/sms-helper` and committed so that building TRANSLTR needs no Android tools. After changing the helper, rebuild it with `android/build-sms-helper.sh` (it lists the Debian/Ubuntu packages it needs) and commit the new APK. `tests/fakephone/smshelper.py` stands in for it on the test phones and must keep doing what `Import.java` does.
