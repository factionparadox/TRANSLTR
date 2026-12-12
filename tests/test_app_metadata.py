# SPDX-License-Identifier: GPL-3.0-or-later
import io, tempfile, unittest, zipfile
from pathlib import Path
from unittest.mock import patch
from app_metadata import badging, raster_icon, metadata
from test_extensions import AppFake


class MetadataTests(unittest.TestCase):
    def test_badging(self):
        self.assertEqual(
            badging(
                "package: name='org.example.app' versionCode='2'\napplication-label:'Example Music'\napplication-icon-160:'res/a.png'\napplication-icon-640:'res/b.png'",
                "org.example.app",
            ),
            ("Example Music", ["res/b.png", "res/a.png"]),
        )

    def test_wrong_package(self):
        with self.assertRaises(ValueError):
            badging("package: name='org.other.app'", "org.example.app")

    def test_fallback(self):
        with patch("app_metadata.find_tool", return_value=None):
            self.assertEqual(metadata(None, "s", ["org.example.app"])[0].label, "org.example.app")

    def test_icon(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("Optional Pillow unavailable")
        with tempfile.TemporaryDirectory() as t:
            p = Path(t) / "base.apk"
            b = io.BytesIO()
            Image.new("RGB", (96, 96), "blue").save(b, "PNG")
            with zipfile.ZipFile(p, "w") as z:
                z.writestr("res/icon.png", b.getvalue())
            icon = raster_icon(p, ["res/adaptive.xml", "res/icon.png"])
            self.assertEqual(Image.open(io.BytesIO(icon)).size, (32, 32))
            self.assertIsNone(raster_icon(p, ["res/adaptive.xml"]))

    def test_metadata_flow(self):
        with tempfile.TemporaryDirectory() as t:

            class Fake(AppFake):
                def shell(self, s, *args):
                    if args[:2] == ("stat", "-c"):
                        return str(len("/data/app/example/base.apk"))
                    return super().shell(s, *args)

            f = Fake(Path(t))
            with patch("app_metadata.subprocess.run") as proc:
                proc.return_value.stdout = "package: name='org.example.app'\napplication-label:'Example App'"
                result = metadata(f, "S24", ["org.example.app"], tool="/fake/aapt2")
                self.assertEqual(result[0].label, "Example App")
                self.assertFalse(f.writes)
                self.assertEqual(proc.call_args.args[0][:3], ["/fake/aapt2", "dump", "badging"])
