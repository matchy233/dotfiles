import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.script_loading import load_script

ROOT = Path(__file__).absolute().parents[1]
SCRIPT = ROOT / "home/.chezmoiscripts/run_onchange_after_25-paseo-daemon.py.tmpl"
NEW_UNIT = "ExecStart=%h/.local/share/paseo/npm/bin/paseo daemon run --home %h/.paseo\n"
OLD_UNIT = "ExecStart=/usr/bin/zsh -ilc 'exec %h/.local/share/paseo/npm/bin/paseo daemon run --home %h/.paseo'\n"
SHOW_LINGER = ["loginctl", "show-user", "paseo-user", "-p", "Linger", "--value"]
ENABLE_LINGER = ["loginctl", "--no-ask-password", "enable-linger", "paseo-user"]
FORK_VERSION = "0.18.1-matchy.12"
UPSTREAM_VERSION = "0.18.1"
FORK_URL = "https://github.com/matchy233/paseo/releases/latest/download/paseo-cli.tgz"


class DaemonTest(unittest.TestCase):
    def setUp(self):
        self.script = load_script(SCRIPT)
        self.commands = []
        self.failing = set()
        self.unit_active = True
        self.statuses = ["running"]
        self.npm = "/usr/bin/npm"
        self.command_envs = {}
        self.linger = "yes\n"
        self.loginctl_available = True
        self.unit_changed = False
        self.installed_version = None
        self.release_version = FORK_VERSION
        self.daemon_version = FORK_VERSION

    def fake_run(self, args, **kwargs):
        args = [str(arg) for arg in args]
        self.commands.append(args)
        self.command_envs[tuple(args)] = kwargs.get("env")
        self.assertTrue(kwargs.get("capture_output") and kwargs.get("text"))
        failed = any(word in self.failing for word in args)
        if failed and kwargs.get("check"):
            raise self.script.subprocess.CalledProcessError(1, args)
        if args[0] == "loginctl" and not self.loginctl_available:
            raise FileNotFoundError("loginctl")
        if args == SHOW_LINGER and not failed:
            return mock.Mock(returncode=0, stdout=self.linger, stderr="")
        if args[1:] == ["--version"]:
            return mock.Mock(returncode=int(failed), stdout=f"{self.installed_version}\n", stderr="")
        if args[:3] == ["systemctl", "--user", "show"]:
            return mock.Mock(returncode=int(failed), stdout="yes\n" if self.unit_changed else "no\n", stderr="")
        if args[:3] == ["systemctl", "--user", "is-active"]:
            return mock.Mock(returncode=0 if self.unit_active else 3, stdout="", stderr="")
        if args[1:3] == ["install", "-g"]:
            if not failed:
                (self.prefix / "bin").mkdir(parents=True, exist_ok=True)
                (self.prefix / "bin/paseo").write_text("npm build", encoding="utf-8")
                self.installed_version = self.release_version
            return mock.Mock(returncode=1 if failed else 0, stdout="", stderr="E404 not found" if failed else "")
        if args[1:3] == ["daemon", "status"]:
            state = self.statuses.pop(0) if len(self.statuses) > 1 else self.statuses[0]
            stdout = "Error: daemon not reachable" if state == "not json" else json.dumps(
                {"localDaemon": state, "daemonVersion": self.daemon_version}
            )
            return mock.Mock(returncode=0, stdout=stdout, stderr="")
        return mock.Mock(returncode=1 if failed else 0, stdout="", stderr="Failed to connect to bus" if failed else "")

    def run_main(self, home, platform="linux", installed=None, old_install=True, unit=NEW_UNIT):
        share = home / ".local/share/paseo"
        if unit is not None:
            (home / ".config/systemd/user").mkdir(parents=True, exist_ok=True)
            (home / ".config/systemd/user/paseo.service").write_text(unit, encoding="utf-8")
        self.prefix = share / "npm"
        if installed:
            (self.prefix / "bin").mkdir(parents=True, exist_ok=True)
            (self.prefix / "bin/paseo").write_text("npm build", encoding="utf-8")
            self.installed_version = installed
        if old_install:
            (share / "cli-0.17.4/node_modules/.bin").mkdir(parents=True, exist_ok=True)
            (share / "cli-0.17.4/node_modules/.bin/paseo").write_text("old", encoding="utf-8")
            (share / "node-v24.22.3-linux-x64/bin").mkdir(parents=True, exist_ok=True)
        with contextlib.redirect_stdout(io.StringIO()) as out, \
             mock.patch.object(self.script.sys, "platform", platform), \
             mock.patch.dict(self.script.os.environ, {"LOGNAME": "paseo-user", "USER": "paseo-user"}), \
             mock.patch.object(self.script.Path, "home", return_value=home), \
             mock.patch.object(self.script.shutil, "which", return_value=self.npm) as self.which, \
             mock.patch.object(self.script.time, "sleep") as self.sleep, \
             mock.patch.object(self.script.subprocess, "run", side_effect=self.fake_run):
            code = self.script.main()
        return code, out.getvalue()

    def systemctl(self):
        return [command[2:] for command in self.commands if command[:2] == ["systemctl", "--user"]]

    def npm_installs(self):
        return [command for command in self.commands if command[1:3] == ["install", "-g"]]

    def test_the_managed_unit_launches_paseo_directly_with_node_and_agent_clis_on_path(self):
        unit = ROOT / "home/dot_config/private_systemd/private_user/paseo.service"
        lines = unit.read_text(encoding="utf-8").splitlines()

        self.assertEqual([line for line in lines if line.startswith("ExecStart=")], [NEW_UNIT.strip()])
        self.assertIn(
            "Environment=PATH=%h/.local/share/paseo/npm/bin:%h/.local/share/mise/shims:%h/.local/bin:/usr/local/bin:/usr/bin:/bin",
            lines,
        )

    def test_install_and_status_can_find_mise_node_without_a_login_shell(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            code, _ = self.run_main(home)

        self.assertEqual(code, 0)
        path = self.which.call_args.kwargs["path"]
        self.assertEqual(path.split(self.script.os.pathsep)[0], str(home / ".local/share/mise/shims"))
        for command in self.commands:
            if command[1:] == ["--version"] or command[1:3] in (["install", "-g"], ["daemon", "status"]):
                self.assertEqual(self.command_envs[tuple(command)]["PATH"], path)

    def test_other_platforms_do_nothing(self):
        with tempfile.TemporaryDirectory() as directory:
            code, output = self.run_main(Path(directory), platform="win32")

        self.assertEqual((code, output, self.commands), (0, "", []))

    def test_a_missing_cli_is_installed_into_the_prefix_the_updater_expects(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            code, _ = self.run_main(home)

            self.assertEqual(code, 0)
            self.assertEqual(
                self.npm_installs(),
                [[
                    "/usr/bin/npm", "install", "-g", "--prefix", str(home / ".local/share/paseo/npm"),
                    "--allow-remote=all", "--allow-scripts=esbuild,node-pty,msgpackr-extract", FORK_URL,
                ]],
            )

    def test_an_installed_cli_is_never_reinstalled_so_updates_from_the_app_stick(self):
        with tempfile.TemporaryDirectory() as directory:
            code, _ = self.run_main(Path(directory), installed="0.19.0-matchy.23")

        self.assertEqual(code, 0)
        self.assertEqual(self.npm_installs(), [])
        self.assertNotIn(["restart", "paseo.service"], self.systemctl())

    def test_an_upstream_cli_is_replaced_and_the_service_restarted(self):
        with tempfile.TemporaryDirectory() as directory:
            code, _ = self.run_main(Path(directory), installed=UPSTREAM_VERSION)

        self.assertEqual(code, 0)
        self.assertEqual(len(self.npm_installs()), 1)
        self.assertIn(["restart", "paseo.service"], self.systemctl())

    def test_an_unreadable_version_does_not_overwrite_the_installed_cli(self):
        self.failing = {"--version"}
        with tempfile.TemporaryDirectory() as directory:
            code, output = self.run_main(Path(directory), installed=FORK_VERSION)

        self.assertEqual(code, 1)
        self.assertIn("installed CLI version", output)
        self.assertEqual(self.npm_installs(), [])
        self.assertEqual(self.systemctl(), [])

    def test_a_release_that_installs_upstream_is_rejected_before_restart(self):
        self.release_version = UPSTREAM_VERSION
        with tempfile.TemporaryDirectory() as directory:
            code, output = self.run_main(Path(directory), installed=UPSTREAM_VERSION)

        self.assertEqual(code, 1)
        self.assertIn("fork", output)
        self.assertNotIn(["restart", "paseo.service"], self.systemctl())

    def test_restarted_daemon_must_report_the_installed_fork_version(self):
        for version in (UPSTREAM_VERSION, "0.18.1-matchy.11"):
            with self.subTest(version=version), tempfile.TemporaryDirectory() as directory:
                self.daemon_version = version
                code, output = self.run_main(Path(directory))
                self.assertEqual(code, 1)
                self.assertIn(FORK_VERSION, output)
                self.assertTrue((Path(directory) / ".local/share/paseo/cli-0.17.4").exists())

    def test_a_failed_restart_is_retried_without_reinstalling_the_fork(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self.failing = {"restart"}
            self.assertEqual(self.run_main(home, installed=UPSTREAM_VERSION)[0], 1)
            self.failing.clear()
            self.assertEqual(self.run_main(home, installed=FORK_VERSION)[0], 0)
            self.assertEqual(self.run_main(home, installed=FORK_VERSION)[0], 0)

        self.assertEqual(len(self.npm_installs()), 1)
        self.assertEqual(self.systemctl().count(["restart", "paseo.service"]), 2)

    def test_without_npm_nothing_changes(self):
        self.npm = None
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            code, output = self.run_main(home)

            self.assertEqual(code, 1)
            self.assertIn("npm", output)
            self.assertEqual(self.systemctl(), [])
            self.assertEqual(self.commands, [])
            self.assertTrue((home / ".local/share/paseo/cli-0.17.4").exists())

    def test_a_failed_npm_install_is_reported_and_the_daemon_left_alone(self):
        self.failing = {FORK_URL}
        with tempfile.TemporaryDirectory() as directory:
            code, output = self.run_main(Path(directory))

        self.assertEqual(code, 1)
        self.assertIn("E404 not found", output)
        self.assertEqual(self.systemctl(), [])

    def test_the_unit_is_enabled_and_restarted_then_the_old_install_removed(self):
        self.unit_changed = True
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            code, _ = self.run_main(home, installed=FORK_VERSION)
            share = home / ".local/share/paseo"

            self.assertEqual(code, 0)
            self.assertEqual(
                self.systemctl(),
                [
                    ["show", "paseo.service", "-p", "NeedDaemonReload", "--value"], ["daemon-reload"],
                    ["is-active", "paseo.service"], ["enable", "paseo.service"], ["restart", "paseo.service"],
                ],
            )
            self.assertEqual(self.npm_installs(), [])
            self.assertFalse((share / "cli-0.17.4").exists())
            self.assertFalse((share / "node-v24.22.3-linux-x64").exists())
            self.assertTrue((share / "npm/bin/paseo").exists())

    def test_lingering_is_left_alone_when_already_enabled(self):
        with tempfile.TemporaryDirectory() as directory:
            code, output = self.run_main(Path(directory))

        self.assertEqual((code, output), (0, ""))
        self.assertEqual([command for command in self.commands if command[0] == "loginctl"], [SHOW_LINGER])

    def test_lingering_is_enabled_before_the_unit_when_off_or_unknown(self):
        for failing in (set(), {"show-user"}):
            with self.subTest(failing=failing), tempfile.TemporaryDirectory() as directory:
                self.commands.clear()
                self.failing = failing
                self.linger = "no\n"
                code, output = self.run_main(Path(directory))

                self.assertEqual((code, output), (0, ""))
                self.assertLess(self.commands.index(SHOW_LINGER), self.commands.index(ENABLE_LINGER))
                self.assertLess(
                    self.commands.index(ENABLE_LINGER),
                    self.commands.index(["systemctl", "--user", "enable", "paseo.service"]),
                )

    def test_when_enabling_linger_fails_the_daemon_starts_and_prints_the_sudo_command(self):
        self.linger = "no\n"
        self.failing = {"enable-linger"}
        with tempfile.TemporaryDirectory() as directory:
            code, output = self.run_main(Path(directory))

        self.assertEqual(code, 0)
        self.assertIn("sudo loginctl enable-linger paseo-user", output)
        self.assertIn(ENABLE_LINGER, self.commands)
        self.assertIn(["systemctl", "--user", "restart", "paseo.service"], self.commands)

    def test_missing_loginctl_does_not_block_starting_the_daemon(self):
        self.loginctl_available = False
        with tempfile.TemporaryDirectory() as directory:
            code, output = self.run_main(Path(directory))

        self.assertEqual(code, 0)
        self.assertIn("sudo loginctl enable-linger paseo-user", output)
        self.assertIn(["systemctl", "--user", "restart", "paseo.service"], self.commands)

    def test_a_daemon_started_outside_systemd_is_stopped_with_the_old_cli_first(self):
        self.unit_active = False
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self.run_main(home)
            old = str(home / ".local/share/paseo/cli-0.17.4/node_modules/.bin/paseo")
            stops = [index for index, command in enumerate(self.commands) if command[:3] == [old, "daemon", "stop"]]
            restart = self.commands.index(["systemctl", "--user", "restart", "paseo.service"])

            self.assertEqual(len(stops), 1)
            self.assertLess(stops[0], restart)
            self.assertEqual(self.commands[stops[0]][3:], ["--home", str(home / ".paseo")])

    def test_a_running_unit_is_not_stopped_with_the_old_cli(self):
        with tempfile.TemporaryDirectory() as directory:
            self.run_main(Path(directory))

        self.assertFalse(any(command[1:3] == ["daemon", "stop"] for command in self.commands))

    def test_the_old_install_is_kept_until_the_new_daemon_runs(self):
        self.statuses = ["stopped"]
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            code, output = self.run_main(home)

            self.assertEqual(code, 1)
            self.assertIn("service.log", output)
            self.assertTrue((home / ".local/share/paseo/cli-0.17.4").exists())

    def test_a_daemon_that_needs_a_few_seconds_to_start_counts_as_running(self):
        self.statuses = ["stopped", "not json", "running"]
        with tempfile.TemporaryDirectory() as directory:
            code, _ = self.run_main(Path(directory))

        self.assertEqual(code, 0)
        self.assertEqual(self.sleep.call_args_list, [mock.call(1), mock.call(1)])

    def test_a_unit_chezmoi_did_not_update_is_never_restarted(self):
        for unit in (OLD_UNIT, "ExecStart=%h/.local/bin/paseo daemon run --home %h/.paseo\n", None):
            with self.subTest(unit=unit), tempfile.TemporaryDirectory() as directory:
                self.commands.clear()
                home = Path(directory)
                code, output = self.run_main(home, installed=FORK_VERSION, unit=unit)

                self.assertEqual(code, 1)
                self.assertIn("chezmoi apply --force ~/.config/systemd/user/paseo.service", output)
                self.assertNotIn(["systemctl", "--user", "restart", "paseo.service"], self.commands)
                self.assertTrue((home / ".local/share/paseo/cli-0.17.4").exists())

    def test_without_a_user_systemd_nothing_is_restarted_or_removed(self):
        self.failing = {"daemon-reload"}
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            code, output = self.run_main(home)

            self.assertEqual(code, 0)
            self.assertEqual(self.systemctl()[-1], ["daemon-reload"])
            self.assertIn("no user systemd", output)
            self.assertTrue((home / ".local/share/paseo/cli-0.17.4").exists())

    def test_an_unavailable_systemd_manager_keeps_the_installed_fork_for_a_later_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self.failing = {"show"}
            code, output = self.run_main(home)
            self.assertEqual(code, 0)
            self.assertIn("no user systemd", output)
            self.assertNotIn(["restart", "paseo.service"], self.systemctl())
            self.failing.clear()
            self.assertEqual(self.run_main(home, installed=FORK_VERSION)[0], 0)

        self.assertEqual(len(self.npm_installs()), 1)
        self.assertEqual(self.systemctl().count(["restart", "paseo.service"]), 1)

    def test_a_failed_restart_fails_and_keeps_the_old_install(self):
        self.failing = {"restart"}
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            code, output = self.run_main(home)

            self.assertEqual(code, 1)
            self.assertIn("Failed to connect to bus", output)
            self.assertTrue((home / ".local/share/paseo/cli-0.17.4").exists())

    def test_a_host_without_an_old_install_just_starts_the_daemon(self):
        self.unit_active = False
        with tempfile.TemporaryDirectory() as directory:
            code, _ = self.run_main(Path(directory), old_install=False)

        self.assertEqual(code, 0)
        self.assertIn(["systemctl", "--user", "restart", "paseo.service"], self.commands)


if __name__ == "__main__":
    unittest.main()
