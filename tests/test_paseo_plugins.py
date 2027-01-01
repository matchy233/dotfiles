import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.script_loading import load_script

ROOT = Path(__file__).absolute().parents[1]
SCRIPT = ROOT / "home/.chezmoiscripts/run_after_95-install-keep-awake.py.tmpl"


class PluginTest(unittest.TestCase):
    def setUp(self):
        self.script = load_script(SCRIPT)
        self.commands = []
        self.installed = []
        self.list_code = 0
        self.install_code = 0
        self.install_error = "registry unreachable"
        self.keeps_windows_awake = "true"
        self.paseo = "paseo"

    def fake_run(self, args, **kwargs):
        self.commands.append(list(args))
        self.assertTrue(kwargs.get("capture_output") and kwargs.get("text"))
        if args[1:] == ["plugin", "ls", "--json"]:
            listing = json.dumps(self.installed)
            return mock.Mock(returncode=self.list_code, stdout=listing, stderr="connect ECONNREFUSED")
        if args[1:3] == ["plugin", "install"]:
            self.assertIs(kwargs.get("stdin"), subprocess.DEVNULL)
            return mock.Mock(returncode=self.install_code, stdout="{}", stderr=self.install_error)
        raise AssertionError(f"unexpected command: {args}")

    def run_main(self):
        with contextlib.redirect_stdout(io.StringIO()) as out, \
             mock.patch.object(self.script, "KEEPS_WINDOWS_AWAKE", self.keeps_windows_awake), \
             mock.patch.object(self.script.shutil, "which", return_value=self.paseo), \
             mock.patch.object(self.script.subprocess, "run", side_effect=self.fake_run):
            code = self.script.main()
        return code, out.getvalue()

    def installs(self):
        return [command[3] for command in self.commands if command[1:3] == ["plugin", "install"]]

    def test_windows_cli_lookup_uses_local_app_data_or_its_default(self):
        for local in (None, str(Path.home() / "custom")):
            env = {"LOCALAPPDATA": local} if local else {}
            with mock.patch.dict(os.environ, env, clear=True), \
                 mock.patch.object(sys, "platform", "win32"), \
                 mock.patch.object(self.script.shutil, "which") as which:
                self.script.find_paseo()
                paths = which.call_args.kwargs["path"].split(os.pathsep)
                base = Path(local) if local else Path.home() / "AppData/Local"
                self.assertIn(str(base / "Programs/Paseo/resources/bin"), paths)

    def test_no_plugin_management_without_keep_awake(self):
        self.keeps_windows_awake = ""
        self.assertEqual(self.run_main(), (0, ""))
        self.assertEqual(self.commands, [])

    def test_only_installs_keep_awake(self):
        self.installed = [{"id": "other", "enabled": True}]
        self.assertEqual(self.run_main()[0], 0)
        self.assertEqual(self.installs(), ["hichamboushaba/keep-awake"])
        self.assertEqual(len(self.commands), 2)

    def test_existing_keep_awake_is_preserved_even_when_disabled(self):
        for enabled in (True, False):
            self.installed = [{"id": "keep-awake", "enabled": enabled}]
            self.assertEqual(self.run_main(), (0, ""))
            self.assertEqual(self.installs(), [])

    def test_without_the_cli_or_a_reachable_daemon_nothing_is_installed(self):
        for paseo, list_code, message in ((None, 0, "paseo CLI not found"), (self.paseo, 1, "ECONNREFUSED")):
            with self.subTest(message):
                self.paseo, self.list_code = paseo, list_code

                code, output = self.run_main()

                self.assertEqual((code, self.installs()), (0, []))
                self.assertIn(message, output)

    def test_a_plugin_that_an_interrupted_run_finished_installing_is_not_a_failure(self):
        self.install_code = 1
        self.install_error = r'"message": "Plugin ID \"keep-awake\" is already configured; choose another ID with --id"'

        code, output = self.run_main()

        self.assertEqual(code, 0)
        self.assertNotIn("failed", output)
        self.assertIn("keep-awake is already installed", output)

    def test_a_failed_install_fails_the_script(self):
        self.install_code = 1

        code, output = self.run_main()

        self.assertEqual(code, 1)
        self.assertIn("registry unreachable", output)


class HostdeckRemovalTest(unittest.TestCase):
    def setUp(self):
        self.script = load_script(ROOT / "home/.chezmoiscripts/run_once_after_96-remove-hostdeck.py")
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name)
        self.data = self.home / ".paseo/plugin-data/hostdeck"
        self.data.mkdir(parents=True)
        self.config = self.home / ".paseo/config.json"

    def test_no_paseo_or_already_removed_needs_no_daemon(self):
        with mock.patch.object(subprocess, "run") as run:
            self.script.remove_hostdeck(self.home)
            self.config.write_text('{"plugins":{"other":{}}}')
            self.script.remove_hostdeck(self.home)
        run.assert_not_called()

    def test_removes_only_hostdeck_even_if_disabled(self):
        self.config.write_text('{"plugins":{"hostdeck":{"enabled":false},"other":{}}}')
        with mock.patch.object(subprocess, "run") as run:
            self.script.remove_hostdeck(self.home)
        self.assertEqual(run.call_count, 1)
        command = run.call_args.args[0]
        cli = "paseo.cmd" if sys.platform == "win32" else "paseo"
        self.assertEqual(Path(command[0]), self.home / ".local/bin" / cli)
        self.assertEqual(run.call_args.kwargs["creationflags"], getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.assertEqual(command[1:], ["plugin", "remove", "hostdeck", "--json"])
        self.assertTrue(run.call_args.kwargs["check"])
        self.assertFalse(self.data.exists())

    def test_offline_daemon_leaves_the_migration_retryable(self):
        self.config.write_text('{"plugins":{"hostdeck":{}}}')
        error = subprocess.CalledProcessError(1, "paseo")
        with (
            mock.patch.object(subprocess, "run", side_effect=error),
            self.assertRaises(subprocess.CalledProcessError),
        ):
            self.script.remove_hostdeck(self.home)
        self.assertTrue(self.data.is_dir())

    def test_leaves_nonempty_plugin_data_alone(self):
        self.config.write_text('{"plugins":{"hostdeck":{}}}')
        note = self.data / "note"
        note.write_text("keep")
        with mock.patch.object(subprocess, "run"):
            self.script.remove_hostdeck(self.home)
        self.assertEqual(note.read_text(), "keep")


if __name__ == "__main__":
    unittest.main()
