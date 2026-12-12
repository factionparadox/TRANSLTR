# SPDX-License-Identifier: GPL-3.0-or-later
"""The installed copy must contain every module the app imports, and the message helper."""

import ast
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class Packaging(unittest.TestCase):
    def test_install_tree_has_everything_the_app_needs(self):
        with tempfile.TemporaryDirectory() as t:
            subprocess.run(["sh", str(ROOT / "packaging/install-tree.sh"), t], check=True)
            share = Path(t) / "usr/share/transltr"
            local = {p.stem for p in ROOT.glob("*.py")}
            needed, todo = set(), ["desktop", "hardware_check"]
            while todo:
                name = todo.pop()
                if name in needed:
                    continue
                needed.add(name)
                tree = ast.parse((ROOT / f"{name}.py").read_text())
                for node in ast.walk(tree):
                    if isinstance(node, ast.Import):
                        todo += [a.name for a in node.names if a.name in local]
                    elif isinstance(node, ast.ImportFrom) and node.module in local:
                        todo.append(node.module)
            for name in sorted(needed):
                self.assertTrue((share / f"{name}.py").is_file(), f"{name}.py is not installed")
            self.assertTrue((share / "android/transltr-sms-helper.apk").is_file())
            probe = "import sys; sys.path.insert(0, '.'); import desktop, hardware_check, texts; assert texts.HELPER.is_file()"
            subprocess.run([sys.executable, "-I", "-c", probe], cwd=share, check=True)


if __name__ == "__main__":
    unittest.main()
