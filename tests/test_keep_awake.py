from pathlib import Path
import json
import shutil
import subprocess
import unittest
from unittest import mock

from tests.script_loading import load_script


ROOT = Path(__file__).absolute().parents[1]
SETTINGS = ".paseo/plugin-settings/keep-awake"
LINGER = ".paseo/keep-awake-linger.ps1"
WSL_HOLD = ".paseo/keep-awake-windows.py"


def machine(os_name: str, home: str, wsl: bool = False) -> dict:
    kernel = {"osrelease": "6.6.0-microsoft-standard-WSL2"} if wsl else {}
    return {"os": os_name, "homeDir": home, "osRelease": {}, "kernel": kernel}


WINDOWS = machine("windows", "C:/Users/me")
WSL = machine("linux", "/home/me", wsl=True)
LINUX = machine("linux", "/home/me")
MAC = machine("darwin", "/Users/me")


def render(source: str, chezmoi: dict, role: str = "desktop", opted_in: bool = True) -> str:
    data = {"role": role, "keepAwakeLinger": opted_in, "chezmoi": chezmoi}
    return subprocess.run(
        ["chezmoi", "--source", str(ROOT), "execute-template",
         "--override-data", json.dumps(data), "--file", str(ROOT / "home" / source)],
        capture_output=True,
        encoding="utf-8",
        check=True,
    ).stdout


@unittest.skipUnless(shutil.which("chezmoi"), "renders with the real chezmoi")
class KeepAwakeTargetTest(unittest.TestCase):
    def ignored(self, chezmoi: dict, role: str, opted_in: bool = True) -> set:
        return set(render(".chezmoiignore", chezmoi, role, opted_in).split())

    def assert_gets_nothing(self, ignored: set) -> None:
        self.assertLessEqual({LINGER, WSL_HOLD}, ignored)
        self.assertTrue({SETTINGS, ".paseo/plugin-settings"} & ignored)
        self.assertNotIn("!" + SETTINGS, ignored)

    def test_a_machine_that_did_not_opt_in_gets_nothing(self) -> None:
        for chezmoi, role in ((WINDOWS, "desktop"), (WSL, "server")):
            with self.subTest(os=chezmoi["os"]):
                ignored = self.ignored(chezmoi, role, opted_in=False)
                self.assertLessEqual({LINGER, WSL_HOLD}, ignored)
                self.assertNotIn("!" + SETTINGS, ignored)
                if role == "desktop":
                    self.assertIn(SETTINGS, ignored)
                else:
                    self.assertIn(".paseo/plugin-settings", ignored)

    def test_windows_gets_the_holder_and_its_settings(self) -> None:
        ignored = self.ignored(WINDOWS, "desktop")
        self.assertNotIn(LINGER, ignored)
        self.assertNotIn(SETTINGS, ignored)
        self.assertIn(WSL_HOLD, ignored)

    def test_wsl_gets_its_wrapper_and_settings_even_as_a_server(self) -> None:
        ignored = self.ignored(WSL, "server")
        self.assertNotIn(WSL_HOLD, ignored)
        self.assertNotIn(SETTINGS, ignored)
        self.assertIn("!" + SETTINGS, ignored)
        self.assertIn(LINGER, ignored)

    def test_opting_in_does_nothing_where_there_is_no_windows_to_hold(self) -> None:
        for chezmoi, role in ((LINUX, "server"), (LINUX, "desktop"), (MAC, "desktop"), (MAC, "dev")):
            with self.subTest(os=chezmoi["os"], role=role):
                self.assert_gets_nothing(self.ignored(chezmoi, role))


@unittest.skipUnless(shutil.which("chezmoi"), "renders with the real chezmoi")
class KeepAwakeSettingsTest(unittest.TestCase):
    def modify(self, chezmoi: dict, current: str) -> str:
        source = "private_dot_paseo/plugin-settings/keep-awake/modify_keep-awake.json"
        return render(source, {**chezmoi, "stdin": current})

    def values(self, chezmoi: dict, current: str) -> dict:
        return json.loads(self.modify(chezmoi, current))["values"]

    def test_a_new_windows_machine_runs_the_holder(self) -> None:
        self.assertEqual(
            self.values(WINDOWS, ""),
            {"mode": "auto", "keepDisplayAwake": False, "customCommand":
             'powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass '
             '-File "C:/Users/me/.paseo/keep-awake-linger.ps1" -WatchPid {pid}'},
        )

    def test_wsl_runs_its_wrapper(self) -> None:
        self.assertEqual(
            self.values(WSL, "")["customCommand"],
            '/usr/bin/python3 "/home/me/.paseo/keep-awake-windows.py" {pid}',
        )

    def test_the_mode_chosen_in_the_app_survives_apply(self) -> None:
        current = json.dumps({"version": 2, "values": {
            "mode": "always", "keepDisplayAwake": True, "customCommand": "old"}})

        values = self.values(WSL, current)

        self.assertEqual((values["mode"], values["keepDisplayAwake"]), ("always", True))
        self.assertIn("keep-awake-windows.py", values["customCommand"])

    def test_a_file_the_plugin_rewrote_is_left_byte_for_byte(self) -> None:
        applied = json.loads(self.modify(WINDOWS, ""))
        applied["values"]["mode"] = "off"
        rewritten = json.dumps(applied, separators=(",", ":"))

        self.assertEqual(self.modify(WINDOWS, rewritten), rewritten)


class WslHoldTest(unittest.TestCase):
    def run_hold(self, plugin_checks: list, powershell_exit):
        script = load_script(ROOT / "home/private_dot_paseo/keep-awake-windows.py")
        child = mock.Mock(returncode=powershell_exit)
        child.poll.return_value = powershell_exit
        with mock.patch.object(script.sys, "argv", ["keep-awake-windows.py", "42"]), \
             mock.patch.object(script.os.path, "exists", side_effect=plugin_checks), \
             mock.patch.object(script.time, "sleep"), \
             mock.patch.object(script.subprocess, "Popen", return_value=child) as popen:
            return script.main(), popen.call_args

    def test_it_runs_the_linger_script_until_the_plugin_is_gone(self) -> None:
        code, call = self.run_hold([True, False], None)

        self.assertEqual(code, 0)
        self.assertTrue(call.args[0][-1].endswith("keep-awake-linger.ps1') -Stdin"))
        self.assertIs(call.kwargs["stdin"], subprocess.PIPE)

    def test_a_dead_powershell_is_reported_to_the_plugin(self) -> None:
        code, _ = self.run_hold([True], 3)

        self.assertEqual(code, 3)


if __name__ == "__main__":
    unittest.main()
