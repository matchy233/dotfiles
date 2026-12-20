import base64
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

from tests.script_loading import load_script


SCRIPT = Path(__file__).absolute().parents[1] / "home/.chezmoiscripts/run_after_windows-dev-drive.py"
GIB = 1024**3
DEV_DRIVE = ("DevDrive", "ReFS")
REAL_RUN = subprocess.run


class FakeKey:
    def __enter__(self) -> "FakeKey":
        return self

    def __exit__(self, *_exc: object) -> None:
        return None


class FakeWinreg(types.ModuleType):
    HKEY_CURRENT_USER = object()
    KEY_READ = 1
    KEY_SET_VALUE = 2
    REG_SZ = 1

    def __init__(self) -> None:
        super().__init__("winreg")
        self.values: dict[str, str] = {}
        self.writes = 0

    def OpenKey(self, _hive: object, _subkey: str, reserved: int = 0, access: int = KEY_READ) -> FakeKey:
        return FakeKey()

    def QueryValueEx(self, _key: FakeKey, name: str) -> tuple[str, int]:
        if name not in self.values:
            raise FileNotFoundError(name)
        return self.values[name], self.REG_SZ

    def SetValueEx(self, _key: FakeKey, name: str, _reserved: int, _type: int, value: str) -> None:
        self.values[name] = value
        self.writes += 1


class Machine:
    def __init__(
        self,
        volume: tuple[str, str] | None,
        free_gib: int = 1000,
        approve_uac: bool = True,
        total_gib: int = 4000,
    ) -> None:
        self.volume = volume
        self.free_bytes = free_gib * GIB
        self.approve_uac = approve_uac
        self.total_gib = total_gib
        self.registry = FakeWinreg()
        self.admin_scripts: list[str] = []


class WindowsDevDriveTest(unittest.TestCase):
    def setUp(self) -> None:
        self.script = load_script(SCRIPT)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.system_drive = Path(temp.name) / "system"
        self.dev_drive = Path(temp.name) / "dev"
        self.system_drive.mkdir()
        self.dev_drive.mkdir()
        self.vhd = self.system_drive / "DevDrive" / "DevDrive.vhdx"

    def apply(self, machine: Machine) -> str:
        def run(command: list[str], **kwargs: object) -> subprocess.CompletedProcess:
            encoded = re.search(r"-EncodedCommand','([A-Za-z0-9+/=]+)'", command[-1])
            self.assertIsNotNone(encoded, command)
            machine.admin_scripts.append(base64.b64decode(encoded.group(1)).decode("utf-16-le"))
            if not machine.approve_uac:
                # Start-Process fails the same way for a declined UAC prompt and a missing program.
                failing = command[-1].replace("Start-Process powershell.exe -Verb RunAs", "Start-Process missing.exe")
                return REAL_RUN([*command[:-1], failing], **kwargs)
            machine.volume = DEV_DRIVE
            return subprocess.CompletedProcess(command, 0)

        usage = types.SimpleNamespace(total=0, used=0, free=machine.free_bytes)
        with (
            mock.patch.object(sys, "platform", "win32"),
            mock.patch.dict("os.environ", {"SystemDrive": str(self.system_drive), "TEMP": str(self.system_drive)}),
            mock.patch.object(self.script, "DRIVE", str(self.dev_drive)),
            mock.patch.object(self.script, "winreg", machine.registry),
            mock.patch.object(self.script, "volume_info", side_effect=lambda _root: machine.volume),
            mock.patch.object(self.script, "system_disk_bytes", return_value=machine.total_gib * GIB),
            mock.patch.object(self.script, "broadcast_environment_change"),
            mock.patch.object(self.script.shutil, "disk_usage", return_value=usage),
            mock.patch.object(self.script.subprocess, "run", side_effect=run),
            mock.patch("builtins.print") as printed,
        ):
            self.assertEqual(self.script.main(), 0)
        return " ".join(str(call.args[0]) for call in printed.call_args_list)

    def assert_reported_without_npm_cache(self, machine: Machine, *messages: str) -> None:
        output = self.apply(machine)
        self.assertEqual(machine.registry.values, {})
        for message in messages:
            self.assertIn(message, output)

    def test_new_machine_gets_a_trusted_dev_drive_that_mounts_at_boot(self) -> None:
        machine = Machine(volume=None)
        self.apply(machine)
        [admin] = machine.admin_scripts
        self.assertIn(str(self.vhd), admin)
        self.assertIn(f"maximum={256 * 1024}", admin)
        self.assertRegex(admin, rf"Format-Volume .*-DevDrive -NewFileSystemLabel '{DEV_DRIVE[0]}'")
        self.assertIn("Set-Partition -NewDriveLetter V", admin)
        self.assertIn("fsutil devdrv trust V:", admin)
        self.assertIn("New-ScheduledTaskTrigger -AtStartup", admin)
        self.assertIn("Set-MpPreference -PerformanceModeStatus Enabled", admin)

    def test_npm_cache_moves_onto_the_dev_drive_once(self) -> None:
        machine = Machine(volume=None)
        self.apply(machine)
        cache = self.dev_drive / "caches" / "npm"
        self.assertEqual(machine.registry.values, {"npm_config_cache": str(cache)})
        self.assertTrue(cache.is_dir())
        writes = machine.registry.writes
        self.assertEqual(self.apply(machine), "")
        self.assertEqual(machine.registry.writes, writes)
        self.assertEqual(len(machine.admin_scripts), 1)

    def test_vhd_takes_at_most_half_the_free_space(self) -> None:
        for free_gib in (300, 100):
            with self.subTest(free_gib=free_gib):
                machine = Machine(volume=None, free_gib=free_gib)
                self.apply(machine)
                self.assertIn(f"maximum={free_gib // 2 * 1024}", machine.admin_scripts[0])

    def test_vhd_size_follows_system_disk_capacity(self) -> None:
        machine = Machine(volume=None, free_gib=300, total_gib=954)
        self.apply(machine)
        self.assertIn(f"maximum={128 * 1024}", machine.admin_scripts[0])

    def test_existing_dev_drive_needs_no_admin_prompt(self) -> None:
        machine = Machine(volume=DEV_DRIVE)
        self.assertEqual(self.apply(machine), "")
        self.assertEqual(machine.admin_scripts, [])
        self.assertIn("npm_config_cache", machine.registry.values)

    def test_too_little_free_space_skips_without_admin_prompt(self) -> None:
        machine = Machine(volume=None, free_gib=80)
        self.assert_reported_without_npm_cache(machine, "free")
        self.assertEqual(machine.admin_scripts, [])

    def test_existing_vhd_is_mounted_again_whatever_the_free_space(self) -> None:
        self.vhd.parent.mkdir()
        self.vhd.write_bytes(b"")
        machine = Machine(volume=None, free_gib=10)
        self.apply(machine)
        self.assertEqual(len(machine.admin_scripts), 1)
        self.assertEqual(machine.volume, DEV_DRIVE)

    @unittest.skipUnless(sys.platform == "win32", "runs PowerShell")
    def test_declined_admin_prompt_is_reported_and_npm_cache_stays(self) -> None:
        machine = Machine(volume=None, approve_uac=False)
        self.assert_reported_without_npm_cache(machine, "chezmoi apply", "dev-drive-setup.log")

    def test_letter_used_by_another_volume_is_left_alone(self) -> None:
        machine = Machine(volume=("USB", "NTFS"))
        self.assert_reported_without_npm_cache(machine, "V:")
        self.assertEqual(machine.admin_scripts, [])

    def test_other_platforms_do_nothing(self) -> None:
        with mock.patch.object(sys, "platform", "linux"), mock.patch.object(self.script.subprocess, "run") as run:
            self.assertEqual(self.script.main(), 0)
        run.assert_not_called()

    def test_resolve_system_root_appends_backslash_only_for_drive_letters(self) -> None:
        self.assertEqual(self.script.resolve_system_root("C:"), Path("C:\\"))
        self.assertEqual(self.script.resolve_system_root("/tmp/system"), Path("/tmp/system"))


if __name__ == "__main__":
    unittest.main()
