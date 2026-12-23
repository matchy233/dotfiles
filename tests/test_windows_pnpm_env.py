from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest import mock

from tests.script_loading import load_script


ROOT = Path(__file__).absolute().parents[1]
SCRIPT = ROOT / "home/.chezmoiscripts/run_after_windows-pnpm-env.py"


class FakeWinreg(types.ModuleType):
    HKEY_CURRENT_USER = object()
    KEY_READ = 1
    KEY_SET_VALUE = 2
    REG_SZ = 1
    REG_EXPAND_SZ = 2

    def __init__(self, values: dict[str, tuple[str, int]]) -> None:
        super().__init__("winreg")
        self.values = dict(values)

    def OpenKey(self, _hive: object, _subkey: str, _reserved: int, _access: int) -> "FakeKey":
        return FakeKey(self.values)

    def QueryValueEx(self, key: "FakeKey", name: str) -> tuple[str, int]:
        if name not in key.values:
            raise FileNotFoundError(name)
        return key.values[name]

    def SetValueEx(self, key: "FakeKey", name: str, _reserved: int, reg_type: int, value: str) -> None:
        key.values[name] = (value, reg_type)

    def DeleteValue(self, key: "FakeKey", name: str) -> None:
        if name not in key.values:
            raise FileNotFoundError(name)
        del key.values[name]


class FakeKey:
    def __init__(self, values: dict[str, tuple[str, int]]) -> None:
        self.values = values

    def __enter__(self) -> "FakeKey":
        return self

    def __exit__(self, *_exc: object) -> None:
        return None


class WindowsPnpmEnvTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.script = load_script(SCRIPT)

    def test_replaces_scoop_pnpm_home_and_keeps_custom_home(self) -> None:
        default_home = r"C:\Users\Alex\AppData\Local\pnpm"
        self.assertEqual(self.script.desired_pnpm_home(None, default_home), default_home)
        self.assertEqual(self.script.desired_pnpm_home("   ", default_home), default_home)
        self.assertEqual(
            self.script.desired_pnpm_home(r"C:\Users\Alex\scoop\apps\pnpm\current", default_home),
            default_home,
        )
        self.assertEqual(
            self.script.desired_pnpm_home(r"C:\Users\Alex\scoop\apps\pnpm\12.27.0", default_home),
            default_home,
        )
        self.assertEqual(
            self.script.desired_pnpm_home(r"D:\tools\pnpm", default_home),
            r"D:\tools\pnpm",
        )

    def test_user_path_drops_scoop_pnpm_entries_keeps_shims_and_adds_global_bin_once(self) -> None:
        pnpm_bin = r"C:\Users\Alex\AppData\Local\pnpm\bin"
        raw = ";".join([
            r"C:\Users\Alex\scoop\apps\pnpm\12.27.0\bin",
            r"C:\Users\Alex\scoop\apps\pnpm\current\bin",
            r"C:\Users\Alex\scoop\shims",
            r"C:\Users\Alex\.local\bin",
            "",
        ])
        updated = self.script.desired_user_path(raw, pnpm_bin)
        self.assertEqual(
            updated,
            ";".join([
                r"C:\Users\Alex\scoop\shims",
                r"C:\Users\Alex\.local\bin",
                pnpm_bin,
            ]),
        )
        self.assertEqual(self.script.desired_user_path(updated, pnpm_bin), updated)
        # Case- and slash-insensitive deduplication when already present.
        already = r"C:\Users\Alex\AppData\Local\PNPM\bin/;C:\Users\Alex\scoop\shims"
        self.assertEqual(self.script.desired_user_path(already, pnpm_bin), already)

        mise_shims = r"C:\Users\Alex\AppData\Local\mise\shims"
        with_mise = self.script.desired_user_path(
            rf"C:\Users\Alex\scoop\shims;{mise_shims.upper()}\;C:\Users\Alex\AppData\Local\pnpm\bin",
            pnpm_bin,
            mise_shims=mise_shims,
        )
        self.assertEqual(
            with_mise,
            rf"{mise_shims};C:\Users\Alex\scoop\shims;{pnpm_bin}",
        )

    def test_reconcile_config_removes_only_scoop_dir_overrides(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / "config.yaml"
            self.assertFalse(self.script.reconcile_config_file(config))

            config.write_text(
                "cacheDir: C:\\Users\\Alex\\scoop\\apps\\pnpm\\current\\cache\n"
                "stateDir: 'C:\\Users\\Alex\\scoop\\apps\\pnpm\\12.27.0\\state'\n"
                "storeDir: \"C:\\Users\\Alex\\scoop\\apps\\pnpm\\current\\store\"\n"
                "auto-install-peers: true\n",
                encoding="utf-8",
            )
            self.assertTrue(self.script.reconcile_config_file(config))
            self.assertEqual(config.read_text(encoding="utf-8"), "auto-install-peers: true\n")
            self.assertFalse(self.script.reconcile_config_file(config))

            config.write_text(
                "cacheDir: C:\\Users\\Alex\\scoop\\apps\\pnpm\\current\\cache\n"
                "store-dir: C:\\Users\\Alex\\scoop\\apps\\pnpm\\current\\store\n",
                encoding="utf-8",
            )
            self.assertTrue(self.script.reconcile_config_file(config))
            self.assertFalse(config.exists())

    def test_apply_updates_registry_creates_bin_cleans_config_and_is_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            local_appdata = Path(directory)
            (local_appdata / "mise" / "shims").mkdir(parents=True)
            config = local_appdata / "pnpm" / "config" / "config.yaml"
            config.parent.mkdir(parents=True)
            config.write_text(
                "storeDir: C:\\Users\\Alex\\scoop\\apps\\pnpm\\12.27.0\\store\n",
                encoding="utf-8",
            )
            fake_winreg = FakeWinreg({
                "PNPM_HOME": (r"C:\Users\Alex\scoop\apps\pnpm\12.27.0", FakeWinreg.REG_SZ),
                "BAT_CONFIG_DIR": (r"C:\Users\Alex\scoop\apps\bat\current", FakeWinreg.REG_SZ),
                "Path": (
                    r"C:\Users\Alex\scoop\apps\pnpm\12.27.0\bin;C:\Users\Alex\scoop\shims",
                    FakeWinreg.REG_EXPAND_SZ,
                ),
            })
            with mock.patch.dict(sys.modules, {"winreg": fake_winreg}), \
                 mock.patch.object(self.script, "_broadcast_environment_change") as broadcast:
                changed_first = self.script.apply_windows_pnpm_env(local_appdata)
                changed_second = self.script.apply_windows_pnpm_env(local_appdata)

            expected_home = str(local_appdata / "pnpm")
            expected_bin = str(local_appdata / "pnpm" / "bin")
            expected_mise = str(local_appdata / "mise" / "shims")
            self.assertTrue(changed_first)
            self.assertFalse(changed_second)
            self.assertEqual(broadcast.call_count, 1)
            self.assertEqual(fake_winreg.values["PNPM_HOME"], (expected_home, FakeWinreg.REG_SZ))
            self.assertNotIn("BAT_CONFIG_DIR", fake_winreg.values)
            self.assertEqual(
                fake_winreg.values["Path"],
                (f"{expected_mise};C:\\Users\\Alex\\scoop\\shims;{expected_bin}", FakeWinreg.REG_EXPAND_SZ),
            )
            self.assertTrue(Path(expected_bin).is_dir())
            self.assertFalse(config.exists())

    def test_main_does_nothing_off_windows(self) -> None:
        with mock.patch.object(self.script.sys, "platform", "darwin"), \
             mock.patch.object(self.script, "apply_windows_pnpm_env") as apply_fn:
            self.assertEqual(self.script.main(), 0)
            apply_fn.assert_not_called()


if __name__ == "__main__":
    unittest.main()
