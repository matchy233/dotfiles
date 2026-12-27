import hashlib
import json
import plistlib
import shutil
import tempfile
import unittest
from pathlib import Path

from tests.script_loading import load_script

ROOT = Path(__file__).absolute().parents[1]
gpui = load_script(ROOT / "home/dot_local/bin/executable_update-paseo-gpui.py")


def nightly(day: str) -> dict:
    version = f"1.2.3-nightly.{day}.1"
    return {
        "tag_name": f"v{version}",
        "draft": False,
        "published_at": f"{day}T12:00:00Z",
        "assets": [
            {"name": name}
            for name in [
                f"Paseo-{version}-arm64.dmg",
                f"Paseo-GPUI-NATIVE-EXPERIMENTAL-macOS-arm64-{version}.dmg",
                f"Paseo-GPUI-NATIVE-EXPERIMENTAL-SHA256SUMS-{version}.txt",
            ]
        ],
    }


class GpuiUpdateTest(unittest.TestCase):
    def test_only_published_gpui_nightly_with_matching_sums(self) -> None:
        latest = nightly("20260102")
        missing_sums = nightly("20260103")
        missing_sums["assets"].pop()
        releases = [
            missing_sums,
            dict(nightly("20260104"), draft=True),
            nightly("20260101"),
            latest,
        ]
        self.assertEqual(gpui.latest_pair(releases), tuple(latest["assets"][1:]))

    def test_modified_or_mismatched_dmg_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            image = Path(directory) / "package.dmg"
            image.write_bytes(b"release")
            checksum = hashlib.sha256(b"release").hexdigest()
            sums = f"{checksum}  other.dmg\n{checksum}  package.dmg\n"
            gpui.check_image(image, sums, f"sha256:{checksum}")
            for invalid in [sums.splitlines()[0], sums + sums, ""]:
                with self.assertRaises(ValueError):
                    gpui.check_image(image, invalid, f"sha256:{checksum}")
            with self.assertRaises(ValueError):
                gpui.check_image(image, sums, "sha256:invalid")
            image.write_bytes(b"modified")
            with self.assertRaises(ValueError):
                gpui.check_image(image, sums, f"sha256:{checksum}")

    def test_compare_build_numbers_when_display_version_does_not_change(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            app = Path(directory) / "GPUI.app"
            contents = app / "Contents"
            contents.mkdir(parents=True)
            for version, expected in [
                ("20260102.000301", (20260102, 301)),
                ("1.10", (1, 10)),
            ]:
                info = {
                    "CFBundleVersion": version,
                    "CFBundleShortVersionString": "0.0.0",
                }
                (contents / "Info.plist").write_bytes(plistlib.dumps(info))
                self.assertEqual(gpui.build(app), expected)

    def test_same_build_is_cached_and_newer_local_build_is_never_downgraded(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            release = nightly("20260102")
            image, sums = release["assets"][1:]
            candidate = plistlib.dumps({"CFBundleVersion": "2.0"})
            checksum = hashlib.sha256(candidate).hexdigest()
            image.update(browser_download_url="image", digest=f"sha256:{checksum}")
            sums["browser_download_url"] = "checksums"
            files = {
                gpui.RELEASES: json.dumps([release]).encode(),
                "image": candidate,
                "checksums": f"{checksum}  {image['name']}".encode(),
            }

            def fetch(url: str, path: Path) -> None:
                path.write_bytes(files[url])

            def unpack(package: Path, path: Path) -> None:
                (path / "Contents").mkdir(parents=True)
                shutil.copyfile(package, path / "Contents/Info.plist")

            app = root / gpui.APP_NAME
            receipt = root / "Library/Caches/receipt"
            (app / "Contents").mkdir(parents=True)
            installed = app / "Contents/Info.plist"
            installed.write_bytes(plistlib.dumps({"CFBundleVersion": "3.0"}))
            gpui.update(app, receipt, fetch, unpack)
            self.assertEqual(gpui.build(app), (3, 0))
            self.assertFalse(receipt.exists())
            installed.write_bytes(candidate)
            original = app.stat().st_ino
            result = gpui.update(app, receipt, fetch, unpack)
            self.assertIn("Verified", result)
            self.assertEqual(app.stat().st_ino, original)
            receipt.unlink()
            gpui.update(app, receipt, fetch, unpack)
            self.assertTrue(receipt.is_file())
            del files["image"]
            gpui.update(app, receipt, fetch, unpack)
            self.assertEqual(gpui.build(app), (2, 0))
