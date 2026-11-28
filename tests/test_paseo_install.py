import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from tests.script_loading import load_script


ROOT = Path(__file__).absolute().parents[1]
SCRIPT = ROOT / "home/.chezmoiscripts/run_after_89-install-paseo.py"

FORK_FEED = "owner: matchy233\nrepo: paseo\nprovider: github\n"
OFFICIAL_FEED = "owner: getpaseo\nrepo: paseo\nprovider: github\nreleaseType: release\n"
RELEASE = {
    "tag_name": "v0.18.1-matchy.1",
    "assets": [
        {"name": "latest.yml", "browser_download_url": "https://example.test/latest.yml"},
        {"name": "Paseo-Setup-0.18.1-matchy.1-x64.exe.blockmap", "browser_download_url": "https://example.test/x64.blockmap"},
        {"name": "Paseo-Setup-0.18.1-matchy.1-x64.exe", "browser_download_url": "https://example.test/x64.exe"},
    ],
}


class FeedTest(unittest.TestCase):
    def setUp(self):
        self.script = load_script(SCRIPT)

    def test_the_update_feed_names_the_repository_the_app_was_built_from(self):
        self.assertEqual(self.script.feed_repository(FORK_FEED), "matchy233/paseo")
        self.assertEqual(self.script.feed_repository(OFFICIAL_FEED), "getpaseo/paseo")

    def test_a_feed_without_owner_or_repo_names_nothing(self):
        self.assertIsNone(self.script.feed_repository("provider: github\n"))
        self.assertIsNone(self.script.feed_repository("owner: matchy233\n"))
        self.assertIsNone(self.script.feed_repository("repo: paseo\n"))
        self.assertIsNone(self.script.feed_repository(""))


class AssetTest(unittest.TestCase):
    def setUp(self):
        self.script = load_script(SCRIPT)

    def test_the_installer_for_this_architecture_is_chosen(self):
        self.assertEqual(self.script.installer_url(RELEASE, "AMD64"), "https://example.test/x64.exe")

    def test_a_release_without_an_installer_for_this_architecture_has_none(self):
        self.assertIsNone(self.script.installer_url(RELEASE, "ARM64"))


class MainTest(unittest.TestCase):
    def setUp(self):
        self.script = load_script(SCRIPT)
        self.commands = []
        self.running = False
        self.installed_feed = FORK_FEED
        self.install_code = 0

    def fake_run(self, args, **kwargs):
        self.commands.append(list(args))
        if args[0] == "tasklist":
            self.assertTrue(kwargs.get("capture_output") and kwargs.get("text"))
            listing = '"Paseo.exe","4242","Console","1","200,000 K"\n' if self.running else "INFO: No tasks are running.\n"
            return mock.Mock(returncode=0, stdout=listing, stderr="")
        if args[1:] == ["/S"]:
            self.feed.parent.mkdir(parents=True, exist_ok=True)
            self.feed.write_text(self.installed_feed, encoding="utf-8")
            return mock.Mock(returncode=self.install_code, stdout="", stderr="")
        raise AssertionError(f"unexpected command: {args}")

    def fake_download(self, url, destination):
        self.downloads.append(url)
        Path(destination).write_bytes(b"installer")

    def run_main(self, feed_text=None, platform="win32", machine="AMD64"):
        self.downloads = []
        with tempfile.TemporaryDirectory() as local:
            self.feed = Path(local) / "Programs/Paseo/resources/app-update.yml"
            if feed_text is not None:
                self.feed.parent.mkdir(parents=True)
                self.feed.write_text(feed_text, encoding="utf-8")
            release = io.BytesIO(json.dumps(RELEASE).encode("utf-8"))
            with contextlib.redirect_stdout(io.StringIO()) as out, \
                 mock.patch.dict(self.script.os.environ, {"LOCALAPPDATA": local}), \
                 mock.patch.object(self.script.sys, "platform", platform), \
                 mock.patch.object(self.script.platform, "machine", return_value=machine), \
                 mock.patch.object(self.script.subprocess, "run", side_effect=self.fake_run), \
                 mock.patch.object(self.script, "download", side_effect=self.fake_download), \
                 mock.patch.object(self.script.urllib.request, "urlopen", return_value=release):
                code = self.script.main()
        return code, out.getvalue()

    def test_other_platforms_do_nothing(self):
        code, output = self.run_main(OFFICIAL_FEED, platform="linux")

        self.assertEqual((code, output, self.commands), (0, "", []))

    def test_the_fork_build_is_left_alone(self):
        code, output = self.run_main(FORK_FEED)

        self.assertEqual((code, output, self.commands), (0, "", []))

    def test_a_missing_app_is_installed_from_the_fork_release(self):
        code, output = self.run_main(None)

        self.assertEqual(code, 0)
        self.assertEqual(self.downloads, ["https://example.test/x64.exe"])
        self.assertTrue(any(command[1:] == ["/S"] for command in self.commands))
        self.assertIn("installed v0.18.1-matchy.1", output)

    def test_the_official_build_is_replaced_by_the_fork(self):
        code, output = self.run_main(OFFICIAL_FEED)

        self.assertEqual(code, 0)
        self.assertEqual(self.downloads, ["https://example.test/x64.exe"])
        self.assertIn("installed v0.18.1-matchy.1", output)

    def test_a_running_app_is_never_replaced(self):
        self.running = True

        code, output = self.run_main(OFFICIAL_FEED)

        self.assertEqual(code, 0)
        self.assertEqual(self.downloads, [])
        self.assertIn("getpaseo/paseo", output)
        self.assertIn("quit Paseo", output)

    def test_a_release_without_this_architecture_installs_nothing(self):
        code, output = self.run_main(None, machine="ARM64")

        self.assertEqual(code, 1)
        self.assertEqual(self.downloads, [])
        self.assertIn("v0.18.1-matchy.1 has no installer for ARM64", output)

    def test_a_failed_install_is_reported(self):
        self.install_code = 2

        code, output = self.run_main(None)

        self.assertEqual(code, 1)
        self.assertIn("installer exited with 2", output)

    def test_an_install_that_does_not_end_on_the_fork_is_reported(self):
        self.installed_feed = OFFICIAL_FEED

        code, output = self.run_main(OFFICIAL_FEED)

        self.assertEqual(code, 1)
        self.assertIn("still updates from getpaseo/paseo", output)


if __name__ == "__main__":
    unittest.main()
