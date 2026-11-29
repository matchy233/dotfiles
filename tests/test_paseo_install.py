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
LATEST = "0.18.1-matchy.2"
RELEASE = {
    "tag_name": f"v{LATEST}",
    "assets": [
        {"name": "latest.yml", "browser_download_url": "https://example.test/latest.yml"},
        {"name": f"Paseo-Setup-{LATEST}-x64.exe.blockmap", "browser_download_url": "https://example.test/x64.blockmap"},
        {"name": f"Paseo-Setup-{LATEST}-x64.exe", "browser_download_url": "https://example.test/x64.exe"},
    ],
}


def listed(version, draft=False):
    url = f"https://example.test/{version}.exe"
    asset = {"name": f"Paseo-Setup-{version}-x64.exe", "browser_download_url": url}
    return {"tag_name": f"v{version}", "draft": draft, "assets": [asset]}


# GitHub does not list releases in version order.
LISTED = [
    listed("0.18.1-matchy.9"),
    listed("0.18.1-matchy.10"),
    listed(LATEST),
    listed("0.18.1-matchy.11", draft=True),
]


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


class VersionOrderTest(unittest.TestCase):
    def test_releases_are_ordered_as_semantic_versions(self):
        ordered = [
            "0.9.0",
            "0.18.1-1",
            "0.18.1-matchy",
            "0.18.1-matchy.2",
            "0.18.1-matchy.10",
            "0.18.1-matchy.rc",
            "v0.18.1",
        ]
        version_key = load_script(SCRIPT).version_key

        self.assertEqual(sorted(reversed(ordered), key=version_key), ordered)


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
        self.version = LATEST
        self.installed_feed = FORK_FEED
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
            body = RELEASE
        else:
            self.assertIn("/releases?", url)
            body = LISTED
        return io.BytesIO(json.dumps(body).encode("utf-8"))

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

    def test_an_up_to_date_fork_is_left_alone_even_while_running(self):
        self.running = True

        code, output = self.run_main(FORK_FEED, remote=True)

        self.assertEqual((code, output), (0, ""))
        self.assertFalse(self.killed() or self.installed())

    def test_a_missing_app_is_installed_from_the_fork_release(self):
        code, output = self.run_main(None)

        self.assertEqual(code, 0)
        self.assertEqual(self.downloads, ["https://example.test/x64.exe"])
        self.assertIn(f"installed v{LATEST}", output)
        self.assertEqual(self.launched, [])

    def test_an_outdated_fork_that_is_not_running_is_updated_here_too(self):
        self.version = "0.18.1-matchy.1"

        code, output = self.run_main(FORK_FEED)

        self.assertEqual(code, 0)
        self.assertTrue(self.installed())
        self.assertFalse(self.killed())

    def test_a_fork_newer_than_the_release_is_never_downgraded(self):
        self.running = True
        for version in ["0.18.1-matchy.10", "0.19.0-matchy.1", "0.18.1"]:
            with self.subTest(version=version):
                self.commands.clear()
                self.version = version

                code, output = self.run_main(FORK_FEED, remote=True)

                self.assertEqual((code, output), (0, ""))
                self.assertFalse(self.killed() or self.installed())

    def test_the_beta_channel_installs_the_newest_release_including_pre_releases(self):
        self.channel = "beta"
        self.version = LATEST

        code, output = self.run_main(FORK_FEED)

        self.assertEqual(code, 0)
        self.assertEqual(self.downloads, ["https://example.test/0.18.1-matchy.10.exe"])
        self.assertIn("installed v0.18.1-matchy.10", output)

    def test_the_stable_channel_ignores_pre_releases(self):
        self.channel = "stable"

        code, output = self.run_main(FORK_FEED)

        self.assertEqual((code, output, self.downloads), (0, "", []))

    def test_unreadable_app_settings_mean_the_stable_channel(self):
        for text in ["", "{}", "[]", "null"]:
            with self.subTest(text=text), tempfile.TemporaryDirectory() as directory:
                settings = Path(directory) / "desktop-settings.json"
                settings.write_text(text, encoding="utf-8")

                self.assertEqual(self.script.release_channel(settings), "stable")

    def test_a_running_outdated_app_on_this_machine_is_never_killed(self):
        self.running = True
        for feed, version in [(FORK_FEED, "0.18.1-matchy.1"), (OFFICIAL_FEED, "0.18.1")]:
            with self.subTest(feed=feed):
                self.commands.clear()
                self.version = version

                code, output = self.run_main(feed)

                self.assertEqual(code, 0)
                self.assertFalse(self.killed() or self.installed())
                self.assertIn(version, output)
                self.assertIn(f"v{LATEST}", output)
                self.assertIn("quit Paseo", output)

    def test_a_running_outdated_app_on_a_synced_host_is_killed_replaced_and_started_again(self):
        self.running = True
        self.version = "0.18.1"

        code, output = self.run_main(OFFICIAL_FEED, remote=True)

        self.assertEqual(code, 0)
        kill = self.commands.index(["taskkill", "/F", "/IM", "Paseo.exe"])
        install = next(i for i, command in enumerate(self.commands) if command[1:] == ["/S"])
        self.assertLess(kill, install)
        self.assertIn("stopping Paseo", output)
        self.assertEqual(len(self.launched), 1)
        self.assertTrue(self.launched[0][0].endswith("Paseo.exe"))

    def test_the_install_waits_until_the_killed_processes_are_gone(self):
        self.running = True
        self.version = "0.18.1"
        self.polls_after_kill = 1

        code, _ = self.run_main(OFFICIAL_FEED, remote=True)

        self.assertEqual(code, 0)
        self.assertEqual(self.sleep.call_args_list, [mock.call(1)])

    def test_a_killed_app_whose_install_failed_is_still_started_again(self):
        self.running = True
        self.version = "0.18.1"
        self.install_code = 2

        code, output = self.run_main(OFFICIAL_FEED, remote=True)

        self.assertEqual(code, 1)
        self.assertIn("installer exited with 2", output)
        self.assertEqual(len(self.launched), 1)

    def test_without_the_release_list_an_installed_app_is_left_alone(self):
        self.release_error = urllib.error.URLError("offline")

        code, output = self.run_main(OFFICIAL_FEED, remote=True)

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
        self.assertIn(f"v{LATEST} has no installer for ARM64", output)

    def test_an_install_that_does_not_end_on_the_fork_is_reported(self):
        self.installed_feed = OFFICIAL_FEED
        self.version = "0.18.1"

        code, output = self.run_main(OFFICIAL_FEED)

        self.assertEqual(code, 1)
        self.assertIn("still updates from getpaseo/paseo", output)


if __name__ == "__main__":
    unittest.main()
