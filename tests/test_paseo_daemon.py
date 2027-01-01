import contextlib
import io
import json
import plistlib
import shutil
import subprocess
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
NIGHTLY_VERSION = "0.21.5-nightly.20261215.2"
STABLE_VERSION = "0.21.5"
FORK_VERSION = "0.20.3-matchy.1"
NIGHTLY_PACKAGE = "@getpaseo/cli@nightly"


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
        self.release_version = NIGHTLY_VERSION
        self.daemon_version = NIGHTLY_VERSION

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
        self.assertIn("Environment=PYTHONUTF8=1", lines)
        self.assertIn("Environment=PNPM_HOME=%h/.local/share/pnpm", lines)
        self.assertIn(
            "Environment=PATH=%h/.local/share/paseo/npm/bin:%h/.local/share/mise/shims:%h/.local/share/pnpm/bin:%h/.local/bin:%h/.pi/agent/bin:%h/.cargo/bin:%h/.pixi/bin:%h/.nix-profile/bin:/etc/profiles/per-user/%u/bin:/run/current-system/sw/bin:/run/wrappers/bin:/usr/local/bin:/usr/bin:/bin",
            lines,
        )

    def test_install_and_status_can_find_mise_node_without_a_login_shell(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            code, _ = self.run_main(home)

        self.assertEqual(code, 0)
        path = self.which.call_args.kwargs["path"]
        parts = path.split(self.script.os.pathsep)
        self.assertEqual(parts[0], str(home / ".local/share/mise/shims"))
        self.assertIn(str(home / ".nix-profile/bin"), parts)
        self.assertIn("/run/current-system/sw/bin", parts)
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
                    "--allow-scripts=esbuild,node-pty,msgpackr-extract", NIGHTLY_PACKAGE,
                ]],
            )

    def test_an_installed_cli_is_never_reinstalled_so_updates_from_the_app_stick(self):
        with tempfile.TemporaryDirectory() as directory:
            code, _ = self.run_main(Path(directory), installed="0.21.6-nightly.20261216.1")

        self.assertEqual(code, 0)
        self.assertEqual(self.npm_installs(), [])
        self.assertNotIn(["restart", "paseo.service"], self.systemctl())

    def test_a_fork_or_stable_cli_is_replaced_and_the_service_restarted(self):
        for installed in (FORK_VERSION, STABLE_VERSION):
            with self.subTest(installed=installed), tempfile.TemporaryDirectory() as directory:
                self.setUp()
                code, _ = self.run_main(Path(directory), installed=installed)

                self.assertEqual(code, 0)
                self.assertEqual(len(self.npm_installs()), 1)
                self.assertIn(["restart", "paseo.service"], self.systemctl())

    def test_a_cli_with_an_unreadable_or_wrong_version_is_never_restarted(self):
        with tempfile.TemporaryDirectory() as directory:
            self.failing = {"--version"}
            code, output = self.run_main(Path(directory), installed=NIGHTLY_VERSION)
        self.assertEqual(code, 1)
        self.assertIn("installed CLI version", output)
        self.assertEqual((self.npm_installs(), self.systemctl()), ([], []))

        self.setUp()
        self.release_version = STABLE_VERSION
        with tempfile.TemporaryDirectory() as directory:
            code, output = self.run_main(Path(directory), installed=STABLE_VERSION)
        self.assertEqual(code, 1)
        self.assertIn("nightly", output)
        self.assertNotIn(["restart", "paseo.service"], self.systemctl())

    def test_the_old_install_is_kept_until_the_new_daemon_runs(self):
        for case, attribute, value, message in (
            ("never starts", "statuses", ["stopped"], "service.log"),
            ("still stable", "daemon_version", STABLE_VERSION, NIGHTLY_VERSION),
            ("older nightly", "daemon_version", "0.21.5-nightly.20261215.1", NIGHTLY_VERSION),
            ("restart fails", "failing", {"restart"}, "Failed to connect to bus"),
        ):
            with self.subTest(case), tempfile.TemporaryDirectory() as directory:
                self.setUp()
                setattr(self, attribute, value)
                home = Path(directory)
                code, output = self.run_main(home)
                self.assertEqual(code, 1)
                self.assertIn(message, output)
                self.assertTrue((home / ".local/share/paseo/cli-0.17.4").exists())

    def test_a_failed_restart_is_retried_without_reinstalling_the_cli(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self.failing = {"restart"}
            self.assertEqual(self.run_main(home, installed=FORK_VERSION)[0], 1)
            self.failing.clear()
            self.assertEqual(self.run_main(home, installed=NIGHTLY_VERSION)[0], 0)
            self.assertEqual(self.run_main(home, installed=NIGHTLY_VERSION)[0], 0)

        self.assertEqual(len(self.npm_installs()), 1)
        self.assertEqual(self.systemctl().count(["restart", "paseo.service"]), 2)

    def test_when_npm_is_missing_or_fails_the_daemon_is_left_alone(self):
        for npm, failing, message in ((None, set(), "npm"), ("/usr/bin/npm", {NIGHTLY_PACKAGE}, "E404 not found")):
            with self.subTest(message), tempfile.TemporaryDirectory() as directory:
                self.setUp()
                self.npm, self.failing = npm, failing
                home = Path(directory)
                code, output = self.run_main(home)
                self.assertEqual(code, 1)
                self.assertIn(message, output)
                self.assertEqual(self.systemctl(), [])
                self.assertTrue((home / ".local/share/paseo/cli-0.17.4").exists())
                if npm is None:
                    self.assertEqual(self.commands, [])

    def test_the_unit_is_enabled_and_restarted_then_the_old_install_removed(self):
        self.unit_changed = True
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            code, _ = self.run_main(home, installed=NIGHTLY_VERSION)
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

    def test_lingering_is_enabled_only_when_needed_and_never_blocks_the_daemon(self):
        with tempfile.TemporaryDirectory() as directory:
            self.assertEqual(self.run_main(Path(directory)), (0, ""))
        self.assertEqual([command for command in self.commands if command[0] == "loginctl"], [SHOW_LINGER])

        unit_enable = ["systemctl", "--user", "enable", "paseo.service"]
        for state, failing in (("off", set()), ("unknown", {"show-user"})):
            with self.subTest(state), tempfile.TemporaryDirectory() as directory:
                self.setUp()
                self.linger, self.failing = "no\n", failing
                self.assertEqual(self.run_main(Path(directory)), (0, ""))
                self.assertLess(self.commands.index(SHOW_LINGER), self.commands.index(ENABLE_LINGER))
                self.assertLess(self.commands.index(ENABLE_LINGER), self.commands.index(unit_enable))

        for problem, failing, loginctl_available in (("refused", {"enable-linger"}, True), ("no loginctl", set(), False)):
            with self.subTest(problem), tempfile.TemporaryDirectory() as directory:
                self.setUp()
                self.linger, self.failing, self.loginctl_available = "no\n", failing, loginctl_available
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
                code, output = self.run_main(home, installed=NIGHTLY_VERSION, unit=unit)

                self.assertEqual(code, 1)
                self.assertIn("chezmoi apply --force ~/.config/systemd/user/paseo.service", output)
                self.assertNotIn(["systemctl", "--user", "restart", "paseo.service"], self.commands)
                self.assertTrue((home / ".local/share/paseo/cli-0.17.4").exists())

    def test_without_a_usable_systemd_nothing_is_restarted_until_a_later_apply(self):
        restart = ["restart", "paseo.service"]
        for step in ("daemon-reload", "show"):
            with self.subTest(step), tempfile.TemporaryDirectory() as directory:
                self.setUp()
                self.failing = {step}
                home = Path(directory)
                code, output = self.run_main(home)
                self.assertEqual(code, 0)
                self.assertIn("no user systemd", output)
                self.assertNotIn(restart, self.systemctl())
                self.assertTrue((home / ".local/share/paseo/cli-0.17.4").exists())

                self.failing.clear()
                self.assertEqual(self.run_main(home, installed=NIGHTLY_VERSION)[0], 0)
                self.assertEqual(len(self.npm_installs()), 1)
                self.assertEqual(self.systemctl().count(restart), 1)

    def test_a_host_without_an_old_install_just_starts_the_daemon(self):
        self.unit_active = False
        with tempfile.TemporaryDirectory() as directory:
            code, _ = self.run_main(Path(directory), old_install=False)

        self.assertEqual(code, 0)
        self.assertIn(["systemctl", "--user", "restart", "paseo.service"], self.commands)


PLIST = ROOT / "home/private_Library/private_LaunchAgents/sh.paseo.daemon.plist.tmpl"
AGENT = "gui/501/sh.paseo.daemon"


def rendered_plist(home):
    return PLIST.read_text(encoding="utf-8").replace("{{ .chezmoi.homeDir }}", Path(home).as_posix())


class LaunchAgentTest(unittest.TestCase):
    def setUp(self):
        self.script = load_script(SCRIPT)
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name)
        self.paseo = self.home / ".local/share/paseo/npm/bin/paseo"
        self.plist = self.home / "Library/LaunchAgents/sh.paseo.daemon.plist"
        self.plist.parent.mkdir(parents=True)
        self.plist.write_text(rendered_plist(self.home), encoding="utf-8")
        self.logged_in = True
        self.loaded = False
        self.polls_until_unloaded = 0
        self.failing = set()
        self.version = None
        self.daemon_version = NIGHTLY_VERSION
        self.commands = []

    def install(self, version):
        self.paseo.parent.mkdir(parents=True, exist_ok=True)
        self.paseo.write_text("npm build", encoding="utf-8")
        self.version = version

    def fake_run(self, args, **kwargs):
        args = [str(arg) for arg in args]
        self.commands.append(args)
        code, stdout = 0, ""
        if args[0] == "launchctl":
            code = self.fake_launchctl(args[1:])
        elif args[1:] == ["--version"]:
            stdout = f"{self.version}\n"
        elif args[1:3] == ["install", "-g"]:
            self.install(NIGHTLY_VERSION)
        elif args[1:3] == ["daemon", "status"]:
            stdout = json.dumps({"localDaemon": "running", "daemonVersion": self.daemon_version})
        return mock.Mock(returncode=code, stdout=stdout, stderr="Input/output error" if code else "")

    def fake_launchctl(self, args):
        verb = args[0]
        if verb in self.failing:
            return 5
        if args == ["print", "gui/501"]:
            return 0 if self.logged_in else 113
        if args == ["print", AGENT]:
            if self.polls_until_unloaded:
                self.polls_until_unloaded -= 1
                return 0
            return 0 if self.loaded else 113
        if verb == "bootout":
            self.loaded = False
        if verb == "bootstrap":
            if self.loaded or self.polls_until_unloaded:
                return 37
            self.loaded = True
        return 0

    def apply(self):
        self.commands.clear()
        with contextlib.redirect_stdout(io.StringIO()) as out, \
             mock.patch.object(self.script.sys, "platform", "darwin"), \
             mock.patch.object(self.script.os, "getuid", return_value=501, create=True), \
             mock.patch.object(self.script.Path, "home", return_value=self.home), \
             mock.patch.object(self.script.shutil, "which", return_value="/usr/bin/npm"), \
             mock.patch.object(self.script.time, "sleep") as self.sleep, \
             mock.patch.object(self.script.subprocess, "run", side_effect=self.fake_run):
            code = self.script.main()
        return code, out.getvalue()

    def reload_steps(self):
        steps = []
        for command in self.commands:
            if command[0] == "launchctl" and command[1] != "print":
                steps.append(command[1])
            elif command[1:3] == ["daemon", "stop"]:
                steps.append("stop stray")
        return steps

    def test_the_agent_stays_up_and_finds_node_and_agent_clis(self):
        agent = plistlib.loads(rendered_plist("/Users/someone").encode())

        self.assertEqual(
            (agent["Label"], agent["RunAtLoad"], agent["KeepAlive"]), ("sh.paseo.daemon", True, True)
        )
        self.assertEqual(agent["EnvironmentVariables"]["PASEO_HOME"], "/Users/someone/.paseo")
        self.assertEqual(agent["EnvironmentVariables"]["PYTHONUTF8"], "1")
        self.assertEqual(agent["EnvironmentVariables"]["PNPM_HOME"], "/Users/someone/Library/pnpm")
        self.assertEqual(
            agent["EnvironmentVariables"]["PATH"].split(":"),
            [
                "/Users/someone/.local/share/paseo/npm/bin", "/Users/someone/.local/share/mise/shims",
                "/Users/someone/.local/bin", "/Users/someone/.pi/agent/bin",
                "/Users/someone/.cargo/bin", "/Users/someone/.pixi/bin",
                "/opt/homebrew/bin", "/Users/someone/Library/pnpm/bin",
                "/usr/local/bin", "/usr/bin", "/bin",
            ],
        )

    def test_the_agent_is_loaded_once_and_reloaded_only_after_a_change(self):
        self.assertEqual(self.apply(), (0, ""))
        self.assertEqual(self.version, NIGHTLY_VERSION)
        self.assertEqual(self.reload_steps(), ["bootout", "stop stray", "enable", "bootstrap", "kickstart"])
        self.assertIn(["launchctl", "bootstrap", "gui/501", str(self.plist)], self.commands)
        self.assertIn(["launchctl", "kickstart", "-k", AGENT], self.commands)

        self.assertEqual(self.apply(), (0, ""))
        self.assertEqual(self.reload_steps(), [])

        self.plist.write_text(rendered_plist(self.home) + "<!-- changed -->\n", encoding="utf-8")
        self.polls_until_unloaded = 2
        self.assertEqual(self.apply(), (0, ""))
        self.assertEqual(self.sleep.call_args_list, [mock.call(1), mock.call(1)])
        self.assertIn("kickstart", self.reload_steps())
        self.assertTrue(self.loaded)

        self.install(FORK_VERSION)
        self.assertEqual(self.apply()[0], 0)
        self.assertIn("kickstart", self.reload_steps())

    def test_without_a_gui_login_the_agent_is_left_for_the_next_one(self):
        self.logged_in = False

        code, output = self.apply()

        self.assertEqual(code, 0)
        self.assertIn("log in", output)
        self.assertEqual(self.reload_steps(), [])

    def test_a_failed_load_is_reported_and_retried_on_the_next_apply(self):
        self.failing = {"bootstrap"}
        code, output = self.apply()
        self.assertEqual(code, 1)
        self.assertIn("launchctl bootstrap failed", output)
        self.assertIn("Input/output error", output)

        self.failing = set()
        self.assertEqual(self.apply(), (0, ""))
        self.assertTrue(self.loaded)

    def test_a_daemon_on_the_wrong_version_fails_the_apply(self):
        self.daemon_version = STABLE_VERSION

        code, output = self.apply()

        self.assertEqual(code, 1)
        self.assertIn("service.log", output)

    def test_a_plist_chezmoi_did_not_update_is_never_loaded(self):
        for content in ("<plist><dict/></plist>", "not a plist", None):
            with self.subTest(content=content):
                if content is None:
                    self.plist.unlink()
                else:
                    self.plist.write_text(content, encoding="utf-8")

                code, output = self.apply()

                self.assertEqual(code, 1)
                self.assertIn("chezmoi apply --force ~/Library/LaunchAgents/sh.paseo.daemon.plist", output)
                self.assertEqual(self.commands, [])


@unittest.skipUnless(shutil.which("chezmoi"), "renders with the real chezmoi")
class DarwinDesktopLayoutTest(unittest.TestCase):
    def managed(self, os_name: str, role: str) -> set[str]:
        output = subprocess.run(
            [
                "chezmoi", "--source", str(ROOT), "managed",
                "--override-data", json.dumps({"chezmoi": {"os": os_name}, "role": role}),
            ],
            capture_output=True, encoding="utf-8", check=True,
        ).stdout
        return set(output.splitlines())

    def test_darwin_desktop_uses_paseo_app_without_npm_daemon_or_launch_agent(self) -> None:
        desktop = self.managed("darwin", "desktop")
        self.assertNotIn(".chezmoiscripts/25-paseo-daemon.py", desktop)
        self.assertNotIn("Library/LaunchAgents/sh.paseo.daemon.plist", desktop)
        self.assertIn("Library/Application Support/Paseo/desktop-settings.json", desktop)
        self.assertIn(".local/bin/paseo", desktop)

        dev = self.managed("darwin", "dev")
        self.assertIn(".chezmoiscripts/25-paseo-daemon.py", dev)
        self.assertIn("Library/LaunchAgents/sh.paseo.daemon.plist", dev)
        self.assertNotIn("Library/Application Support/Paseo/desktop-settings.json", dev)

        rendered = subprocess.run(
            [
                "chezmoi", "--source", str(ROOT), "execute-template",
                "--override-data", json.dumps({"chezmoi": {"os": "darwin"}, "role": "desktop"}),
                "--file", str(ROOT / "home/dot_local/bin/executable_paseo.tmpl"),
            ],
            capture_output=True, encoding="utf-8", check=True,
        ).stdout
        self.assertIn("Paseo.app/Contents/Resources/bin/paseo", rendered)
        self.assertNotIn(".local/share/paseo/npm", rendered)


if __name__ == "__main__":
    unittest.main()
