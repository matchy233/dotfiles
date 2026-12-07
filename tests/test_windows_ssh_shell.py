from pathlib import Path
import subprocess
import sys
import types
import unittest
from unittest import mock

from tests.script_loading import load_script


SCRIPT = Path(__file__).absolute().parents[1] / "home/.chezmoiscripts/run_after_windows-ssh-shell.py"


class FakeKey:
    def __enter__(self) -> "FakeKey":
        return self

    def __exit__(self, *_exc: object) -> None:
        return None


class FakeWinreg(types.ModuleType):
    HKEY_LOCAL_MACHINE = object()
    KEY_SET_VALUE = 2
    REG_SZ = 1

    def __init__(self, shell: str | None, elevated: bool) -> None:
        super().__init__("winreg")
        self.shell = shell
        self.elevated = elevated

    def OpenKey(self, _hive: object, _path: str) -> FakeKey:
        return FakeKey()

    def CreateKeyEx(self, _hive: object, _path: str, _reserved: int, _access: int) -> FakeKey:
        if not self.elevated:
            raise PermissionError("access is denied")
        return FakeKey()

    def QueryValueEx(self, _key: FakeKey, _name: str) -> tuple[str, int]:
        if self.shell is None:
            raise FileNotFoundError
        return self.shell, self.REG_SZ

    def SetValueEx(self, _key: FakeKey, _name: str, _reserved: int, _type: int, value: str) -> None:
        self.shell = value


class WindowsSshShellTest(unittest.TestCase):
    def setUp(self) -> None:
        self.script = load_script(SCRIPT)
        self.pwsh = str(Path("C:/Program Files") / "PowerShell/7/pwsh.exe")

    def apply(self, registry: FakeWinreg, installed: bool = True, approve_uac: bool = False) -> tuple[list, str]:
        def elevate(command: list[str], **kwargs: object) -> None:
            if approve_uac:
                registry.shell = self.pwsh
            elif kwargs.get("check"):
                raise subprocess.CalledProcessError(1, command)

        with (
            mock.patch.object(self.script, "winreg", registry),
            mock.patch.object(sys, "platform", "win32"),
            mock.patch.dict("os.environ", {"ProgramFiles": "C:/Program Files"}),
            mock.patch.object(Path, "is_file", return_value=installed),
            mock.patch.object(self.script.subprocess, "run", side_effect=elevate) as run,
            mock.patch("builtins.print") as printed,
        ):
            self.assertEqual(self.script.main(), 0)
        return run.call_args_list, " ".join(str(call.args[0]) for call in printed.call_args_list)

    def test_new_machine_gets_pwsh_as_ssh_shell_once(self) -> None:
        registry = FakeWinreg(shell=None, elevated=True)
        self.apply(registry)
        self.assertEqual(registry.shell, self.pwsh)
        self.assertEqual(self.apply(registry), ([], ""))

    def test_unelevated_apply_asks_for_admin(self) -> None:
        registry = FakeWinreg(shell=None, elevated=False)
        calls, output = self.apply(registry, approve_uac=True)
        self.assertIn("-Verb RunAs", calls[0].args[0][-1])
        self.assertEqual(registry.shell, self.pwsh)
        self.assertEqual(output, "")

    def test_declined_admin_prompt_is_reported_without_failing_apply(self) -> None:
        registry = FakeWinreg(shell=None, elevated=False)
        _calls, output = self.apply(registry)
        self.assertIsNone(registry.shell)
        self.assertIn("not set", output)

    def test_missing_pwsh_never_points_sshd_at_it(self) -> None:
        registry = FakeWinreg(shell=None, elevated=True)
        _calls, output = self.apply(registry, installed=False)
        self.assertIsNone(registry.shell)
        self.assertIn("install-packages.py --desktop", output)


if __name__ == "__main__":
    unittest.main()
