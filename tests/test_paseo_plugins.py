import contextlib
import io
import json
from pathlib import Path
import subprocess
import unittest
from unittest import mock

from tests.script_loading import load_script


ROOT = Path(__file__).absolute().parents[1]
SCRIPT = ROOT / "home/.chezmoiscripts/run_after_95-install-paseo-plugins.py.tmpl"


class PluginTest(unittest.TestCase):
    def setUp(self):
        self.script = load_script(SCRIPT)
        self.commands = []
        self.installed = []
        self.list_code = 0
        self.install_code = 0
        self.install_error = "registry unreachable"
        self.role = "server"
        self.keeps_windows_awake = ""
        self.paseo = "/home/me/.local/bin/paseo"

    def fake_run(self, args, **kwargs):
        self.commands.append(list(args))
        self.assertTrue(kwargs.get("capture_output") and kwargs.get("text"))
        if args[1:] == ["plugin", "ls", "--json"]:
            listing = json.dumps([{"id": plugin, "enabled": True} for plugin in self.installed])
            return mock.Mock(returncode=self.list_code, stdout=listing, stderr="connect ECONNREFUSED")
        if args[1:3] == ["plugin", "install"]:
            self.assertIs(kwargs.get("stdin"), subprocess.DEVNULL)
            return mock.Mock(returncode=self.install_code, stdout="{}", stderr=self.install_error)
        raise AssertionError(f"unexpected command: {args}")

    def run_main(self):
        with contextlib.redirect_stdout(io.StringIO()) as out, \
             mock.patch.object(self.script, "ROLE", self.role), \
             mock.patch.object(self.script, "KEEPS_WINDOWS_AWAKE", self.keeps_windows_awake), \
             mock.patch.object(self.script.shutil, "which", return_value=self.paseo), \
             mock.patch.object(self.script.subprocess, "run", side_effect=self.fake_run):
            code = self.script.main()
        return code, out.getvalue()

    def installs(self):
        return [command[3] for command in self.commands if command[1:3] == ["plugin", "install"]]

    def test_role_and_keep_awake_decide_which_missing_plugins_are_installed(self):
        script = self.script
        for role, keeps_awake, groups in (
            ("server", "", [script.EVERYWHERE]),
            ("desktop", "", [script.EVERYWHERE, script.DESKTOP]),
            ("server", "true", [script.EVERYWHERE, script.KEEP_AWAKE]),
        ):
            with self.subTest(role=role, keeps_awake=keeps_awake):
                self.commands.clear()
                self.role, self.keeps_windows_awake = role, keeps_awake

                code, output = self.run_main()

                self.assertEqual(code, 0)
                self.assertEqual(self.installs(), [source for group in groups for source in group.values()])
                self.assertIn("installed zerosub", output)

    def test_existing_installation_adds_only_the_local_pr_title_plugin(self):
        self.installed = ["zerosub", "token-tally", "turn-speed", "hostdeck"]

        code, _ = self.run_main()

        self.assertEqual(code, 0)
        self.assertEqual(self.installs(), [str(Path.home() / ".paseo/local-plugins/pr-title")])

    def test_an_installed_plugin_is_left_alone_so_its_updates_stick(self):
        self.installed = ["zerosub", "token-tally", "pr-title", "turn-speed", "hostdeck"]

        code, output = self.run_main()

        self.assertEqual((code, output, self.installs()), (0, "", []))

    def test_without_the_cli_or_a_reachable_daemon_nothing_is_installed(self):
        for paseo, list_code, message in ((None, 0, "paseo CLI not found"), (self.paseo, 1, "ECONNREFUSED")):
            with self.subTest(message):
                self.paseo, self.list_code = paseo, list_code

                code, output = self.run_main()

                self.assertEqual((code, self.installs()), (0, []))
                self.assertIn(message, output)

    def test_a_plugin_that_an_interrupted_run_finished_installing_is_not_a_failure(self):
        self.install_code = 1
        self.install_error = r'"message": "Plugin ID \"zerosub\" is already configured; choose another ID with --id"'

        code, output = self.run_main()

        self.assertEqual(code, 0)
        self.assertNotIn("failed", output)
        self.assertIn("zerosub is already installed", output)

    def test_a_failed_install_fails_the_script(self):
        self.install_code = 1

        code, output = self.run_main()

        self.assertEqual(code, 1)
        self.assertIn("registry unreachable", output)

    def test_unlisted_enabled_plugins_are_reported_while_disabled_ones_stay_quiet(self):
        listing = json.dumps([
            {"id": "zerosub", "enabled": True},
            {"id": "token-tally", "enabled": True},
            {"id": "pr-title", "enabled": True},
            {"id": "turn-speed", "enabled": True},
            {"id": "hostdeck", "enabled": True},
            {"id": "t3-themes", "enabled": True},
            {"id": "retired-plugin", "enabled": False},
        ])
        with contextlib.redirect_stdout(io.StringIO()) as out, \
             mock.patch.object(self.script, "ROLE", "server"), \
             mock.patch.object(self.script, "KEEPS_WINDOWS_AWAKE", ""), \
             mock.patch.object(self.script.shutil, "which", return_value=self.paseo), \
             mock.patch.object(
                 self.script.subprocess,
                 "run",
                 return_value=mock.Mock(returncode=0, stdout=listing, stderr=""),
             ):
            code = self.script.main()

        output = out.getvalue()
        self.assertEqual(code, 0)
        self.assertIn("t3-themes", output)
        self.assertNotIn("retired-plugin", output)


if __name__ == "__main__":
    unittest.main()
