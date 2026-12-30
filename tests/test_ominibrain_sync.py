import json
from pathlib import Path
import plistlib
import subprocess
import tempfile
import unittest
from unittest import mock

from tests.script_loading import load_script

ROOT = Path(__file__).absolute().parents[1]
SCRIPT = ROOT / "home/.chezmoiscripts/run_after_98-sync-ominibrain.py"


def ok(stdout: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess([], 0, stdout, "")


def fail(stderr: str = "boom") -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess([], 1, "", stderr)


class OminibrainSyncTest(unittest.TestCase):
    def setUp(self) -> None:
        self.script = load_script(SCRIPT)

    def test_ensure_cloned_skips_existing_repo_and_non_git_directory(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory) / ".agents/ominibrain"
            repo.mkdir(parents=True)
            with mock.patch.object(self.script, "run") as run, mock.patch("builtins.print"):
                self.assertFalse(self.script.ensure_cloned(repo, "ssh://git@example.invalid:2222/u/r.git"))
            run.assert_not_called()

            (repo / ".git").mkdir()
            with mock.patch.object(self.script, "run") as run:
                self.assertTrue(self.script.ensure_cloned(repo, "ssh://git@example.invalid:2222/u/r.git"))
            run.assert_not_called()

    def test_ensure_cloned_clones_missing_repo_and_tolerates_failure(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory) / ".agents/ominibrain"
            with mock.patch.object(self.script, "run", return_value=fail("offline")) as run, mock.patch("builtins.print"):
                self.assertFalse(self.script.ensure_cloned(repo, "ssh://git@example.invalid:2222/u/r.git"))
            self.assertEqual(
                run.call_args.args[0],
                ["git", "clone", "-q", "ssh://git@example.invalid:2222/u/r.git", repo],
            )
            with mock.patch.object(self.script, "run", return_value=ok()):
                self.assertTrue(self.script.ensure_cloned(repo, "ssh://git@example.invalid:2222/u/r.git"))

    def test_load_remote_decrypts_config_from_source_dir(self) -> None:
        with tempfile.TemporaryDirectory() as source:
            chezmoi_data = json.dumps({"chezmoi": {"sourceDir": source}})
            remote_json = json.dumps({"remote": "ssh://git@example.invalid:2222/u/r.git"})
            with mock.patch.object(self.script, "run", side_effect=[ok(chezmoi_data), ok(remote_json)]) as run:
                self.assertEqual(self.script.load_remote(), "ssh://git@example.invalid:2222/u/r.git")
            self.assertEqual(
                run.call_args_list[1].args[0],
                ["chezmoi", "decrypt", Path(source) / ".encrypted/ominibrain.json.age"],
            )

    def test_launchd_uses_automation_signing_only_on_configured_hosts(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            repo = home / ".agents/ominibrain"

            def environment():
                data = self.script.build_launchd_plist(home, "python3", repo / "scripts/sync.py", repo)
                return plistlib.loads(data)["EnvironmentVariables"]

            original = environment()
            self.assertEqual(set(original), {"PATH"})
            signing_home = home / ".gnupg-automation"
            signing_home.mkdir()
            config = signing_home / "gitconfig"
            config.touch()
            self.assertEqual(environment(), {
                **original,
                "GNUPGHOME": str(signing_home),
                "GIT_CONFIG_COUNT": "1",
                "GIT_CONFIG_KEY_0": "include.path",
                "GIT_CONFIG_VALUE_0": str(config),
            })

    def test_launchd_plist_schedules_hourly_run_and_skips_reload_when_unchanged(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            repo = home / ".agents/ominibrain"
            sync_py = repo / "scripts/sync.py"
            plist = home / "Library/LaunchAgents/local.ominibrain.sync.plist"

            with (
                mock.patch.object(self.script.os, "getuid", return_value=501),
                mock.patch.object(self.script, "run", side_effect=[fail(), ok()]) as run,
            ):
                self.script.install_launchd(home, "/usr/bin/python3", sync_py, repo)

            parsed = plistlib.loads(plist.read_bytes())
            self.assertEqual(parsed["Label"], "local.ominibrain.sync")
            self.assertEqual(parsed["ProgramArguments"], ["/usr/bin/python3", str(sync_py)])
            self.assertEqual(parsed["WorkingDirectory"], str(repo))
            self.assertEqual(parsed["StartCalendarInterval"], {"Minute": 30})
            self.assertEqual(run.call_args_list[1].args[0], ["launchctl", "bootstrap", "gui/501", plist])

            with (
                mock.patch.object(self.script.os, "getuid", return_value=501),
                mock.patch.object(self.script, "run", return_value=ok()) as run,
            ):
                self.script.install_launchd(home, "/usr/bin/python3", sync_py, repo)
            self.assertEqual(len(run.call_args_list), 1)
            self.assertEqual(run.call_args_list[0].args[0][1], "print")

    def test_systemd_units_schedule_persistent_daily_timer(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            repo = home / ".agents/ominibrain"
            sync_py = repo / "scripts/sync.py"
            real_is_dir = Path.is_dir

            def fake_is_dir(path: Path) -> bool:
                if str(path) == "/run/systemd/system":
                    return True
                return real_is_dir(path)

            with (
                mock.patch.object(Path, "is_dir", fake_is_dir),
                mock.patch.object(self.script, "run", side_effect=[ok(), fail(), ok()]) as run,
            ):
                self.script.install_systemd(home, "/usr/bin/python3", sync_py, repo)

            unit_dir = home / ".config/systemd/user"
            service = (unit_dir / "ominibrain-sync.service").read_text(encoding="utf-8")
            timer = (unit_dir / "ominibrain-sync.timer").read_text(encoding="utf-8")
            self.assertIn(f'ExecStart="/usr/bin/python3" "{sync_py}"', service)
            self.assertIn("OnCalendar=*-*-* 04:30:00", timer)
            self.assertIn("Persistent=true", timer)
            self.assertEqual(run.call_args_list[0].args[0], ["systemctl", "--user", "daemon-reload"])
            self.assertEqual(run.call_args_list[2].args[0], ["systemctl", "--user", "enable", "--now", "ominibrain-sync.timer"])

    def test_windows_uses_pythonw_and_registers_again_only_when_not_hourly(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            python_exe = base / "python.exe"
            pythonw = base / "pythonw.exe"
            python_exe.write_text("", encoding="utf-8")
            pythonw.write_text("", encoding="utf-8")
            pwsh = base / "PowerShell/7/pwsh.exe"
            pwsh.parent.mkdir(parents=True)
            pwsh.write_text("", encoding="utf-8")
            repo = base / "repo"
            sync_py = repo / "scripts/sync.py"

            with (
                mock.patch.dict("os.environ", {"ProgramFiles": str(base)}),
                mock.patch.object(self.script, "run", side_effect=[fail(), ok()]) as run,
            ):
                self.script.install_windows(str(python_exe), sync_py, repo)
            register_cmd = run.call_args_list[1].args[0][3]
            self.assertIn(str(pythonw), register_cmd)
            self.assertIn("-Once -At '00:30' -RepetitionInterval (New-TimeSpan -Hours 1)", register_cmd)
            self.assertIn("-StartWhenAvailable", register_cmd)
            self.assertIn("-AllowStartIfOnBatteries", register_cmd)

            for interval, calls in (("PT1H", 1), (None, 2)):
                current = json.dumps({
                    "Execute": str(pythonw),
                    "Arguments": f'"{sync_py}"',
                    "WorkingDirectory": str(repo),
                    "Interval": interval,
                })
                with (
                    self.subTest(interval=interval),
                    mock.patch.dict("os.environ", {"ProgramFiles": str(base)}),
                    mock.patch.object(self.script, "run", return_value=ok(current)) as run,
                ):
                    self.script.install_windows(str(python_exe), sync_py, repo)
                    self.assertEqual(len(run.call_args_list), calls)

    def test_windows_skips_without_pythonw_to_avoid_flashing_console(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            python_exe = Path(directory) / "python.exe"
            python_exe.write_text("", encoding="utf-8")
            with mock.patch.object(self.script, "run") as run, mock.patch("builtins.print") as printed:
                self.script.install_windows(str(python_exe), Path(directory) / "scripts/sync.py", Path(directory))
            run.assert_not_called()
            self.assertIn("pythonw.exe", printed.call_args.args[0])

    def test_windows_skips_without_powershell_7(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            python_exe = base / "python.exe"
            pythonw = base / "pythonw.exe"
            python_exe.write_text("", encoding="utf-8")
            pythonw.write_text("", encoding="utf-8")
            with (
                mock.patch.dict("os.environ", {"ProgramFiles": str(base)}),
                mock.patch.object(self.script, "run") as run,
                mock.patch("builtins.print") as printed,
            ):
                self.script.install_windows(str(python_exe), base / "scripts/sync.py", base)
            run.assert_not_called()
            self.assertIn("PowerShell 7", printed.call_args.args[0])

    def test_load_remote_skips_on_errors_or_empty_remote(self) -> None:
        with mock.patch.object(self.script, "run", return_value=fail("no chezmoi")), mock.patch("builtins.print"):
            self.assertIsNone(self.script.load_remote())
        chezmoi_data = json.dumps({"chezmoi": {"sourceDir": "/tmp/src"}})
        with mock.patch.object(self.script, "run", side_effect=[ok(chezmoi_data), fail("locked")]), mock.patch("builtins.print"):
            self.assertIsNone(self.script.load_remote())
        with mock.patch.object(self.script, "run", side_effect=[ok(chezmoi_data), ok("{}")]), mock.patch("builtins.print"):
            self.assertIsNone(self.script.load_remote())

    def test_launchd_reloads_when_plist_changes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            repo = home / ".agents/ominibrain"
            sync_py = repo / "scripts/sync.py"
            plist = home / "Library/LaunchAgents/local.ominibrain.sync.plist"
            plist.parent.mkdir(parents=True)
            plist.write_bytes(b"stale")
            with (
                mock.patch.object(self.script.os, "getuid", return_value=501),
                mock.patch.object(self.script.time, "sleep"),
                mock.patch.object(self.script, "run", side_effect=[ok(), ok(), fail(), ok()]) as run,
            ):
                self.script.install_launchd(home, "/usr/bin/python3", sync_py, repo)
            self.assertEqual([call.args[0][1] for call in run.call_args_list], ["print", "bootout", "print", "bootstrap"])

    def test_systemd_skips_without_systemd_and_when_unchanged_and_enabled(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            repo = home / ".agents/ominibrain"
            sync_py = repo / "scripts/sync.py"
            real_is_dir = Path.is_dir
            with (
                mock.patch.object(Path, "is_dir", lambda path: False if str(path) == "/run/systemd/system" else real_is_dir(path)),
                mock.patch.object(self.script, "run") as run,
                mock.patch("builtins.print") as printed,
            ):
                self.script.install_systemd(home, "/usr/bin/python3", sync_py, repo)
            run.assert_not_called()
            self.assertIn("systemd", printed.call_args.args[0])

            unit_dir = home / ".config/systemd/user"
            unit_dir.mkdir(parents=True)
            service_text, timer_text = self.script.build_systemd_units("/usr/bin/python3", sync_py, repo)
            (unit_dir / "ominibrain-sync.service").write_text(service_text, encoding="utf-8")
            (unit_dir / "ominibrain-sync.timer").write_text(timer_text, encoding="utf-8")
            with (
                mock.patch.object(Path, "is_dir", lambda path: True if str(path) == "/run/systemd/system" else real_is_dir(path)),
                mock.patch.object(self.script, "run", return_value=ok()) as run,
            ):
                self.script.install_systemd(home, "/usr/bin/python3", sync_py, repo)
            self.assertEqual(run.call_args_list[0].args[0], ["systemctl", "--user", "is-enabled", "ominibrain-sync.timer"])
            self.assertEqual(len(run.call_args_list), 1)

    def test_schedule_sync_dispatches_by_platform_and_requires_sync_py(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            repo = home / ".agents/ominibrain"
            repo.mkdir(parents=True)
            with mock.patch.object(self.script, "install_launchd") as mac, mock.patch("builtins.print"):
                self.script.schedule_sync(home, "/usr/bin/python3", repo)
            mac.assert_not_called()

            (repo / "scripts").mkdir()
            (repo / "scripts/sync.py").write_text("", encoding="utf-8")
            for plat, attr in (
                ("darwin", "install_launchd"),
                ("linux", "install_systemd"),
                ("win32", "install_windows"),
            ):
                with (
                    mock.patch.object(self.script.sys, "platform", plat),
                    mock.patch.object(self.script, attr) as installer,
                ):
                    self.script.schedule_sync(home, "/usr/bin/python3", repo)
                installer.assert_called_once()

    def test_main_clones_when_missing_and_schedules_when_present(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            repo = home / ".agents/ominibrain"
            with (
                mock.patch.object(Path, "home", return_value=home),
                mock.patch.object(self.script, "load_remote", return_value=None),
                mock.patch.object(self.script, "schedule_sync") as schedule,
            ):
                self.script.main()
            schedule.assert_not_called()

            with (
                mock.patch.object(Path, "home", return_value=home),
                mock.patch.object(self.script, "load_remote", return_value="ssh://git@example.invalid:2222/u/r.git"),
                mock.patch.object(self.script, "ensure_cloned", return_value=True) as clone,
                mock.patch.object(self.script, "schedule_sync") as schedule,
            ):
                self.script.main()
            clone.assert_called_once()
            schedule.assert_called_once_with(home, self.script.sys.executable, repo)

            (repo / ".git").mkdir(parents=True)
            with (
                mock.patch.object(Path, "home", return_value=home),
                mock.patch.object(self.script, "load_remote") as load,
                mock.patch.object(self.script, "schedule_sync") as schedule,
            ):
                self.script.main()
            load.assert_not_called()
            schedule.assert_called_once_with(home, self.script.sys.executable, repo)

    def test_run_uses_devnull_utf8_and_no_window_only_on_windows(self) -> None:
        with (
            mock.patch.object(self.script.sys, "platform", "darwin"),
            mock.patch.object(self.script.subprocess, "run", return_value=ok()) as sp_run,
        ):
            self.script.run(["git", Path("/tmp/x")])
        self.assertEqual(sp_run.call_args.args[0], ["git", "/tmp/x"])
        self.assertEqual(sp_run.call_args.kwargs["stdin"], self.script.subprocess.DEVNULL)
        self.assertEqual(sp_run.call_args.kwargs["encoding"], "utf-8")
        self.assertEqual(sp_run.call_args.kwargs["creationflags"], 0)
        self.assertFalse(sp_run.call_args.kwargs["check"])

        with (
            mock.patch.object(self.script.sys, "platform", "win32"),
            mock.patch.object(self.script.subprocess, "CREATE_NO_WINDOW", 0x08000000, create=True),
            mock.patch.object(self.script.subprocess, "run", return_value=ok()) as sp_run,
        ):
            self.script.run(["git"])
        self.assertEqual(sp_run.call_args.kwargs["creationflags"], 0x08000000)

    def test_scheduler_error_paths_report_instead_of_crashing(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            repo = base / ".agents/ominibrain"
            sync_py = repo / "scripts/sync.py"
            with (
                mock.patch.object(self.script.os, "getuid", return_value=501),
                mock.patch.object(self.script, "run", side_effect=[fail(), fail("denied")]),
                mock.patch("builtins.print") as printed,
            ):
                self.script.install_launchd(base, "/usr/bin/python3", sync_py, repo)
            self.assertIn("bootstrap failed", printed.call_args.args[0])

            real_is_dir = Path.is_dir
            with (
                mock.patch.object(Path, "is_dir", lambda path: True if str(path) == "/run/systemd/system" else real_is_dir(path)),
                mock.patch.object(self.script, "run", return_value=fail("no bus")),
                mock.patch("builtins.print") as printed,
            ):
                self.script.install_systemd(base, "/usr/bin/python3", sync_py, repo)
            self.assertIn("daemon-reload failed", printed.call_args.args[0])

            with (
                mock.patch.object(Path, "is_dir", lambda path: True if str(path) == "/run/systemd/system" else real_is_dir(path)),
                mock.patch.object(self.script, "run", side_effect=[fail(), fail("no unit")]),
                mock.patch("builtins.print") as printed,
            ):
                self.script.install_systemd(base, "/usr/bin/python3", sync_py, repo)
            self.assertIn("could not enable", printed.call_args.args[0])

            python_exe = base / "python.exe"
            pythonw = base / "pythonw.exe"
            python_exe.write_text("", encoding="utf-8")
            pythonw.write_text("", encoding="utf-8")
            pwsh = base / "PowerShell/7/pwsh.exe"
            pwsh.parent.mkdir(parents=True)
            pwsh.write_text("", encoding="utf-8")
            with (
                mock.patch.dict("os.environ", {"ProgramFiles": str(base)}),
                mock.patch.object(self.script, "run", side_effect=[ok("not-json"), fail("access denied")]),
                mock.patch("builtins.print") as printed,
            ):
                self.script.install_windows(str(python_exe), sync_py, repo)
            self.assertIn("could not register", printed.call_args.args[0])


if __name__ == "__main__":
    unittest.main()
