import contextlib
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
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
        self.remove_code = 0
        self.remove_error = "remove failed"
        self.update_code = 0
        self.update_stdout = json.dumps([{"id": "zerosub", "outcome": "current"}])
        self.update_error = ""
        self.role = "server"
        self.keeps_windows_awake = ""
        self.paseo = "/home/me/.local/bin/paseo"

    def _listing_entry(self, item):
        if isinstance(item, dict):
            return item
        entry = {"id": item, "enabled": True}
        if item == "zerosub":
            entry["remote"] = "https://github.com/matchy233/zerosub.git"
        return entry

    def fake_run(self, args, **kwargs):
        self.commands.append(list(args))
        self.assertTrue(kwargs.get("capture_output") and kwargs.get("text"))
        if args[1:] == ["plugin", "ls", "--json"]:
            listing = json.dumps([self._listing_entry(item) for item in self.installed])
            return mock.Mock(returncode=self.list_code, stdout=listing, stderr="connect ECONNREFUSED")
        if args[1:3] == ["plugin", "install"]:
            self.assertIs(kwargs.get("stdin"), subprocess.DEVNULL)
            return mock.Mock(returncode=self.install_code, stdout="{}", stderr=self.install_error)
        if args[1:3] == ["plugin", "remove"]:
            self.assertIs(kwargs.get("stdin"), subprocess.DEVNULL)
            return mock.Mock(returncode=self.remove_code, stdout="{}", stderr=self.remove_error)
        if args[1:3] == ["plugin", "update"]:
            self.assertIs(kwargs.get("stdin"), subprocess.DEVNULL)
            return mock.Mock(returncode=self.update_code, stdout=self.update_stdout, stderr=self.update_error)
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

    def plugin_commands(self, subcommand):
        return [command[3:] for command in self.commands if command[1:3] == ["plugin", subcommand]]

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
                expected_sources = [
                    spec.source if hasattr(spec, "source") else spec
                    for group in groups
                    for spec in group.values()
                ]
                self.assertEqual(self.installs(), expected_sources)
                self.assertIn(["git:matchy233/zerosub", "--ref", "matchy", "--json"], self.plugin_commands("install"))
                self.assertIn("installed zerosub", output)

    def test_fresh_install_omits_hostdeck(self):
        code, _ = self.run_main()

        self.assertEqual(code, 0)
        self.assertNotIn("npm:paseo-hostdeck", self.installs())

    def test_existing_installation_adds_only_the_local_pr_title_plugin(self):
        self.installed = ["zerosub", "token-tally", "turn-speed", "genui"]

        code, _ = self.run_main()

        self.assertEqual(code, 0)
        self.assertEqual(self.installs(), [str(Path.home() / ".paseo/local-plugins/pr-title")])

    def test_non_fork_plugins_are_left_alone_and_current_fork_stays_quiet(self):
        self.installed = ["zerosub", "token-tally", "pr-title", "turn-speed", "genui"]

        code, output = self.run_main()

        self.assertEqual((code, output, self.installs()), (0, "", []))
        self.assertEqual(self.plugin_commands("update"), [["zerosub", "--ref", "matchy", "--yes", "--json"]])

    def test_outdated_fork_branch_is_updated_and_logged(self):
        self.installed = ["zerosub", "token-tally", "pr-title", "turn-speed", "genui"]
        self.update_stdout = json.dumps([{"id": "zerosub", "outcome": "updated"}])

        code, output = self.run_main()

        self.assertEqual(code, 0)
        self.assertIn("updated zerosub to matchy", output)

    def test_wrong_or_non_git_zerosub_source_is_replaced_with_fork(self):
        for label, entry in (
            ("upstream git", {"id": "zerosub", "enabled": True, "remote": "https://github.com/kapybara-org/zerosub.git"}),
            ("npm without remote", {"id": "zerosub", "enabled": True, "installation": {"identity": {"kind": "npm"}}}),
        ):
            with self.subTest(label):
                self.commands.clear()
                self.installed = [entry, "token-tally", "pr-title", "turn-speed", "genui"]

                code, output = self.run_main()

                self.assertEqual(code, 0)
                self.assertEqual(self.plugin_commands("remove"), [["zerosub", "--json"]])
                self.assertEqual(
                    self.plugin_commands("install"),
                    [["git:matchy233/zerosub", "--ref", "matchy", "--json"]],
                )
                self.assertEqual(self.plugin_commands("update"), [])
                self.assertIn("switching zerosub to git:matchy233/zerosub", output)

    def test_disabled_zerosub_is_left_alone(self):
        self.installed = [
            {"id": "zerosub", "enabled": False, "remote": "https://github.com/kapybara-org/zerosub.git"},
            "token-tally",
            "pr-title",
            "turn-speed",
            "genui",
        ]

        code, output = self.run_main()

        self.assertEqual((code, output), (0, ""))
        self.assertEqual(self.plugin_commands("remove"), [])
        self.assertEqual(self.plugin_commands("update"), [])

    def test_failed_remove_stops_before_reinstalling(self):
        self.installed = [
            {"id": "zerosub", "enabled": True, "remote": "https://github.com/kapybara-org/zerosub.git"},
            "token-tally",
            "pr-title",
            "turn-speed",
            "genui",
        ]
        self.remove_code = 1

        code, output = self.run_main()

        self.assertEqual(code, 1)
        self.assertEqual(self.installs(), [])
        self.assertIn("removing zerosub failed: remove failed", output)

    def test_failed_update_reports_json_stdout_or_plain_error_and_fails(self):
        for label, stdout, expected in (
            ("json error", json.dumps([{"id": "zerosub", "outcome": "error", "error": "branch missing"}]), "branch missing"),
            ("plain stdout", "network timeout", "network timeout"),
        ):
            with self.subTest(label):
                self.commands.clear()
                self.installed = ["zerosub", "token-tally", "pr-title", "turn-speed", "genui"]
                self.update_code = 1
                self.update_stdout = stdout

                code, output = self.run_main()

                self.assertEqual(code, 1)
                self.assertIn(f"updating zerosub failed: {expected}", output)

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
        self.installed = [
            {"id": "zerosub", "enabled": True, "installation": {"identity": {"remote": "https://github.com/matchy233/zerosub.git"}}},
            {"id": "token-tally", "enabled": True},
            {"id": "pr-title", "enabled": True},
            {"id": "turn-speed", "enabled": True},
            {"id": "genui", "enabled": True},
            {"id": "t3-themes", "enabled": True},
            {"id": "retired-plugin", "enabled": False},
        ]

        code, output = self.run_main()

        self.assertEqual(code, 0)
        self.assertIn("t3-themes", output)
        self.assertNotIn("retired-plugin", output)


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


@unittest.skipUnless(shutil.which("chezmoi"), "applies with the real chezmoi")
class GenuiPreferencesTest(unittest.TestCase):
    def apply(self, home, role):
        subprocess.run(
            ["chezmoi", "--source", str(ROOT), "--destination", str(home),
             "--cache", str(home / ".cache/chezmoi"),
             "--persistent-state", str(home / ".local/state/chezmoi.boltdb"),
             "--override-data", json.dumps({"role": role}),
             "apply", "--no-tty", "--exclude=scripts", str(home / ".paseo")],
            stdin=subprocess.DEVNULL, check=True, capture_output=True, text=True,
        )

    def test_instructions_start_off_and_a_later_choice_survives_apply(self):
        for role in ("dev", "desktop"):
            with self.subTest(role=role), tempfile.TemporaryDirectory() as directory:
                home = Path(directory)
                preferences = home / ".paseo/plugin-settings/genui/preferences.json"

                self.apply(home, role)
                self.assertEqual(
                    json.loads(preferences.read_text(encoding="utf-8")),
                    {"version": 1, "values": {"autoInstructions": False}},
                )

                # Paseo replaces the file with a new one that only the user can read.
                chosen = '{"version":1,"values":{"autoInstructions":true}}'
                preferences.unlink()
                preferences.write_text(chosen, encoding="utf-8")
                preferences.chmod(0o600)
                self.apply(home, role)
                self.assertEqual(preferences.read_text(encoding="utf-8"), chosen)


if __name__ == "__main__":
    unittest.main()
