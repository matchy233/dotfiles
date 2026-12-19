import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock
import urllib.error

from tests.script_loading import load_script


ROOT = Path(__file__).absolute().parents[1]
SCRIPT = ROOT / "home/.chezmoiscripts/run_after_89-install-paseo.py"

FORK_FEED = "owner: matchy233\nrepo: paseo\nprovider: github\n"
OFFICIAL_FEED = "owner: getpaseo\nrepo: paseo\nprovider: github\nreleaseType: release\n"
STABLE_LATEST = "0.21.5"
NIGHTLY_OLDER = "0.21.6-nightly.20261215.1"
NIGHTLY_LATEST = "0.21.6-nightly.20261216.1"
STABLE_RELEASE = {
    "tag_name": f"v{STABLE_LATEST}",
    "draft": False,
    "prerelease": False,
    "assets": [
        {"name": "latest.yml", "browser_download_url": "https://example.test/latest.yml"},
        {"name": f"Paseo-Setup-{STABLE_LATEST}-x64.exe.blockmap", "browser_download_url": "https://example.test/stable-x64.blockmap"},
        {"name": f"Paseo-Setup-{STABLE_LATEST}-x64.exe", "browser_download_url": "https://example.test/stable-x64.exe"},
    ],
}
NIGHTLY_RELEASE = {
    "tag_name": f"v{NIGHTLY_LATEST}",
    "draft": False,
    "prerelease": True,
    "assets": [
        {"name": "nightly.yml", "browser_download_url": "https://example.test/nightly.yml"},
        {"name": f"Paseo-Setup-{NIGHTLY_LATEST}.exe", "browser_download_url": "https://example.test/nightly-combined.exe"},
        {"name": f"Paseo-Setup-{NIGHTLY_LATEST}-x64.exe.blockmap", "browser_download_url": "https://example.test/nightly-x64.blockmap"},
        {"name": f"Paseo-Setup-{NIGHTLY_LATEST}-x64.exe", "browser_download_url": "https://example.test/nightly-x64.exe"},
    ],
}
RELEASES_LIST = [
    {"tag_name": "v0.21.6-nightly.20261217.1", "draft": True, "prerelease": True, "assets": []},
    {"tag_name": "v0.21.6-beta.1", "draft": False, "prerelease": True, "assets": []},
    STABLE_RELEASE,
    {
        "tag_name": f"v{NIGHTLY_OLDER}",
        "draft": False,
        "prerelease": True,
        "assets": [
            {"name": f"Paseo-Setup-{NIGHTLY_OLDER}-x64.exe", "browser_download_url": "https://example.test/nightly-older-x64.exe"},
        ],
    },
    NIGHTLY_RELEASE,
]


class VersionOrderTest(unittest.TestCase):
    def test_releases_are_ordered_as_semantic_versions(self):
        ordered = [
            "0.9.0",
            "0.21.5-nightly.20261214.1",
            "0.21.5-nightly.20261215.2",
            "0.21.5-nightly.20261215.10",
            "v0.21.5",
        ]
        version_key = load_script(SCRIPT).version_key

        self.assertEqual(sorted(reversed(ordered), key=version_key), ordered)


class MainTest(unittest.TestCase):
    def setUp(self):
        self.script = load_script(SCRIPT)
        self.commands = []
        self.running = False
        self.version = NIGHTLY_LATEST
        self.installed_feed = OFFICIAL_FEED
        self.install_code = 0
        self.launched = []
        self.polls_after_kill = 0
        self.exiting = None
        self.release_error = None
        self.channel = None

    def fake_run(self, args, **kwargs):
        args = [str(arg) for arg in args]
        self.commands.append(args)
        if args[1:] == ["--version"]:
            self.assertTrue(args[0].endswith("paseo.cmd"))
            self.assertTrue(kwargs.get("capture_output") and kwargs.get("text"))
            return mock.Mock(returncode=0, stdout=f"{self.version}\n", stderr="")
        if args[0] == "taskkill":
            self.assertEqual(args[1:], ["/F", "/IM", "Paseo.exe"])
            self.assertTrue(kwargs.get("capture_output") and kwargs.get("text"))
            self.exiting = self.polls_after_kill
            return mock.Mock(returncode=0, stdout="", stderr="")
        if args[0] == "tasklist":
            self.assertTrue(kwargs.get("capture_output") and kwargs.get("text"))
            if self.exiting is not None:
                self.running = self.exiting > 0
                self.exiting -= 1
            listing = '"Paseo.exe","4242","Console","1","200,000 K"\n' if self.running else "INFO: No tasks are running.\n"
            return mock.Mock(returncode=0, stdout=listing, stderr="")
        if args[1:] == ["/S"]:
            self.feed.parent.mkdir(parents=True, exist_ok=True)
            self.feed.write_text(self.installed_feed, encoding="utf-8")
            return mock.Mock(returncode=self.install_code, stdout="", stderr="")
        raise AssertionError(f"unexpected command: {args}")

    def fake_popen(self, args, **kwargs):
        for stream in ("stdin", "stdout", "stderr"):
            self.assertIs(kwargs.get(stream), self.script.subprocess.DEVNULL)
        self.launched.append([str(arg) for arg in args])

    def fake_download(self, url, destination):
        self.downloads.append(url)
        Path(destination).write_bytes(b"installer")

    def fake_urlopen(self, url, **_):
        if self.release_error:
            raise self.release_error
        if url.endswith("/releases/latest"):
            return io.BytesIO(json.dumps(STABLE_RELEASE).encode("utf-8"))
        self.assertIn("/releases?per_page=", url)
        return io.BytesIO(json.dumps(RELEASES_LIST).encode("utf-8"))

    def run_main(self, feed_text=None, platform="win32", machine="AMD64", remote=False):
        self.downloads = []
        env = {"CHEZMOI_SYNC_REMOTE": "1"} if remote else {}
        with tempfile.TemporaryDirectory() as local:
            env["LOCALAPPDATA"] = env["APPDATA"] = local
            if self.channel:
                settings = Path(local) / "Paseo/desktop-settings.json"
                settings.parent.mkdir()
                settings.write_text(json.dumps({"settings": {"releaseChannel": self.channel}}), encoding="utf-8")
            self.feed = Path(local) / "Programs/Paseo/resources/app-update.yml"
            if feed_text is not None:
                self.feed.parent.mkdir(parents=True)
                self.feed.write_text(feed_text, encoding="utf-8")
                (self.feed.parent / "bin").mkdir()
                (self.feed.parent / "bin/paseo.cmd").write_text("@echo off", encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()) as out, \
                 mock.patch.dict(self.script.os.environ, env, clear=True), \
                 mock.patch.object(self.script.sys, "platform", platform), \
                 mock.patch.object(self.script.platform, "machine", return_value=machine), \
                 mock.patch.object(self.script.subprocess, "run", side_effect=self.fake_run), \
                 mock.patch.object(self.script.subprocess, "Popen", side_effect=self.fake_popen), \
                 mock.patch.object(self.script.time, "sleep") as self.sleep, \
                 mock.patch.object(self.script, "download", side_effect=self.fake_download), \
                 mock.patch.object(self.script.urllib.request, "urlopen", side_effect=self.fake_urlopen):
                code = self.script.main()
        return code, out.getvalue()

    def killed(self):
        return ["taskkill", "/F", "/IM", "Paseo.exe"] in self.commands

    def installed(self):
        return any(command[1:] == ["/S"] for command in self.commands)

    def test_other_platforms_do_nothing(self):
        code, output = self.run_main(OFFICIAL_FEED, platform="linux")

        self.assertEqual((code, output, self.commands), (0, "", []))

    def test_an_up_to_date_nightly_is_left_alone_even_while_running(self):
        self.running = True

        code, output = self.run_main(OFFICIAL_FEED, remote=True)

        self.assertEqual((code, output), (0, ""))
        self.assertFalse(self.killed() or self.installed())

    def test_a_missing_app_is_installed_from_the_official_nightly_release(self):
        code, output = self.run_main(None)

        self.assertEqual(code, 0)
        self.assertEqual(self.downloads, ["https://example.test/nightly-x64.exe"])
        self.assertIn(f"installed v{NIGHTLY_LATEST}", output)
        self.assertEqual(self.launched, [])

    def test_a_fork_or_older_stable_app_is_replaced_when_configured_for_nightly(self):
        for feed, version in [(FORK_FEED, "0.20.3-matchy.1"), (OFFICIAL_FEED, STABLE_LATEST)]:
            with self.subTest(version=version):
                self.commands.clear()
                self.version = version

                code, _ = self.run_main(feed)

                self.assertEqual(code, 0)
                self.assertTrue(self.installed())
                self.assertFalse(self.killed())

    def test_a_build_newer_than_the_nightly_feed_is_never_downgraded(self):
        self.running = True
        for version in [NIGHTLY_LATEST, "0.21.7-nightly.20261217.1", "0.22.0"]:
            with self.subTest(version=version):
                self.commands.clear()
                self.version = version

                code, output = self.run_main(OFFICIAL_FEED, remote=True)

                self.assertEqual((code, output), (0, ""))
                self.assertFalse(self.killed() or self.installed())

    def test_the_stable_channel_uses_releases_latest(self):
        self.channel = "stable"
        self.version = "0.21.5-nightly.20261215.2"

        code, output = self.run_main(OFFICIAL_FEED)

        self.assertEqual(code, 0)
        self.assertEqual(self.downloads, ["https://example.test/stable-x64.exe"])
        self.assertIn(f"installed v{STABLE_LATEST}", output)

    def test_unreadable_app_settings_default_to_nightly(self):
        for text in ["", "{}", "[]", "null"]:
            with self.subTest(text=text), tempfile.TemporaryDirectory() as directory:
                settings = Path(directory) / "desktop-settings.json"
                settings.write_text(text, encoding="utf-8")

                self.assertEqual(self.script.release_channel(settings), "nightly")

    def test_a_running_outdated_app_on_this_machine_is_never_killed(self):
        self.running = True
        for feed, version in [(FORK_FEED, "0.20.3-matchy.1"), (OFFICIAL_FEED, "0.21.4-nightly.20261214.1")]:
            with self.subTest(feed=feed):
                self.commands.clear()
                self.version = version

                code, output = self.run_main(feed)

                self.assertEqual(code, 0)
                self.assertFalse(self.killed() or self.installed())
                self.assertIn(version, output)
                self.assertIn(NIGHTLY_LATEST, output)
                self.assertIn("quit Paseo", output)

    def test_a_running_outdated_app_on_a_synced_host_is_killed_replaced_and_started_again(self):
        self.running = True
        self.version = "0.20.3-matchy.1"

        code, output = self.run_main(FORK_FEED, remote=True)

        self.assertEqual(code, 0)
        kill = self.commands.index(["taskkill", "/F", "/IM", "Paseo.exe"])
        install = next(i for i, command in enumerate(self.commands) if command[1:] == ["/S"])
        self.assertLess(kill, install)
        self.assertIn("stopping Paseo", output)
        self.assertEqual(len(self.launched), 1)
        self.assertTrue(self.launched[0][0].endswith("Paseo.exe"))

    def test_the_install_waits_until_the_killed_processes_are_gone(self):
        self.running = True
        self.version = "0.20.3-matchy.1"
        self.polls_after_kill = 1

        code, _ = self.run_main(FORK_FEED, remote=True)

        self.assertEqual(code, 0)
        self.assertEqual(self.sleep.call_args_list, [mock.call(1)])

    def test_a_killed_app_whose_install_failed_is_still_started_again(self):
        self.running = True
        self.version = "0.20.3-matchy.1"
        self.install_code = 2

        code, output = self.run_main(FORK_FEED, remote=True)

        self.assertEqual(code, 1)
        self.assertIn("installer exited with 2", output)
        self.assertEqual(len(self.launched), 1)

    def test_without_the_release_list_an_installed_app_is_left_alone(self):
        self.release_error = urllib.error.URLError("offline")

        code, output = self.run_main(FORK_FEED, remote=True)

        self.assertEqual(code, 0)
        self.assertIn("cannot read the latest release", output)
        self.assertFalse(self.killed() or self.installed())

    def test_without_the_release_list_a_missing_app_fails(self):
        self.release_error = urllib.error.URLError("offline")

        code, _ = self.run_main(None)

        self.assertEqual(code, 1)

    def test_a_release_without_this_architecture_installs_nothing(self):
        code, output = self.run_main(None, machine="ARM64")

        self.assertEqual(code, 1)
        self.assertEqual(self.downloads, [])
        self.assertIn(f"{NIGHTLY_LATEST} has no installer for ARM64", output)

    def test_an_install_that_does_not_end_on_official_is_reported(self):
        self.installed_feed = FORK_FEED
        self.version = "0.20.3-matchy.1"

        code, output = self.run_main(FORK_FEED)

        self.assertEqual(code, 1)
        self.assertIn("still updates from matchy233/paseo", output)


if __name__ == "__main__":
    unittest.main()
