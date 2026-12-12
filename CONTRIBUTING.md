# Development

TRANSLTR is an independent GPL-3.0-or-later project. Keep migration local, explicit and non-destructive. Do not commit phone exports, backup journals, personal data, credentials or vault contents. The ignore file is a convenience, not a security boundary; review `git status` and staged diffs before committing.

Run the unit tests with `python3 -m unittest discover -v`. GUI smoke tests require Tk and a display (or `xvfb-run -a python3 gui_smoke.py`, repeated for each `gui_*smoke.py`). Consult HARDWARE-TESTS.md for actual device and vault validation; simulated tests do not substitute for these.

## Hosting

The project repository is [factionparadox/TRANSLTR](https://github.com/factionparadox/TRANSLTR). For the initial publication from the reconstructed Git bundle, clone the bundle, set your own author identity locally for future commits, and replace the bundle origin with the GitHub remote:

```sh
git remote set-url origin https://github.com/factionparadox/TRANSLTR.git
git push -u origin main
git push origin --tags
```

The archive-reconstruction author is a placeholder for the reconstructed snapshots, not a claim about original authorship. The repository URL is the destination supplied by the project owner.
