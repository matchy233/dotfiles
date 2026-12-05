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

    def test_a_missing_theme_plugin_is_installed_from_the_registry(self):
        code, output = self.run_main()

        self.assertEqual(code, 0)
        self.assertEqual(self.installs(), ["matchy233/t3-themes", "kapybara-org/zerosub", "matchy233/token-tally"])
        self.assertIn("installed t3-themes", output)

    def test_a_desktop_also_gets_the_app_plugins(self):
        self.role = "desktop"

        self.run_main()

        self.assertEqual(
            self.installs(),
            ["matchy233/t3-themes", "kapybara-org/zerosub", "matchy233/token-tally", "lthieu96/chat-polish", "matchy233/better-alerts"],
        )

    def test_a_machine_that_keeps_windows_awake_also_gets_that_plugin(self):
        self.keeps_windows_awake = "true"

        self.run_main()

        self.assertEqual(self.installs(), ["matchy233/t3-themes", "kapybara-org/zerosub", "matchy233/token-tally", "hichamboushaba/keep-awake"])

    def test_an_installed_plugin_is_left_alone_so_its_updates_stick(self):
        self.installed = ["t3-themes", "zerosub", "token-tally"]

        code, output = self.run_main()

        self.assertEqual((code, output, self.installs()), (0, "", []))

    def test_without_the_paseo_cli_nothing_happens(self):
        self.paseo = None

        code, output = self.run_main()

        self.assertEqual((code, self.commands), (0, []))
        self.assertIn("paseo CLI not found", output)

    def test_an_unreachable_daemon_is_skipped(self):
        self.list_code = 1

        code, output = self.run_main()

        self.assertEqual(code, 0)
        self.assertEqual(self.installs(), [])
        self.assertIn("ECONNREFUSED", output)

    def test_each_install_is_announced_before_it_starts_so_it_does_not_look_hung(self):
        seen = []
        fake_run = self.fake_run

        def watching_run(args, **kwargs):
            if args[1:3] == ["plugin", "install"]:
                seen.append(self.script.sys.stdout.getvalue())
            return fake_run(args, **kwargs)

        self.fake_run = watching_run

        self.run_main()

        self.assertIn("installing t3-themes", seen[0])
        self.assertIn("installing zerosub", seen[1])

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


if __name__ == "__main__":
    unittest.main()
