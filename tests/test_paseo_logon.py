import contextlib
import io
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from tests.script_loading import load_script


ROOT = Path(__file__).absolute().parents[1]
SCRIPT = ROOT / "home/.chezmoiscripts/run_after_90-keep-paseo-daemon.py"
MODIFY_SETTINGS = ROOT / "home/AppData/Roaming/Paseo/modify_desktop-settings.json"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"

TASK_XML = (
    '<?xml version="1.0" encoding="UTF-16"?>'
    '<Task version="1.3" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">'
    "<Principals><Principal><LogonType>InteractiveToken</LogonType></Principal></Principals>"
    "<Settings>"
    "<DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>"
    "<StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>"
    "</Settings>"
    "<Actions><Exec>"
    "<Command>COMMAND</Command><Arguments>ARGUMENTS</Arguments>"
    "</Exec></Actions>"
    "</Task>"
)
HIDDEN_TASK = TASK_XML.replace("COMMAND", "conhost.exe").replace(
    "ARGUMENTS", '--headless "{pwsh}" -NoProfile -File "{script}"'
)
VISIBLE_TASK = TASK_XML.replace("COMMAND", "{pwsh}").replace(
    "ARGUMENTS", '-NoProfile -WindowStyle Hidden -File "{script}"'
)


def desktop_settings(keep_running):
    return {
        "version": 3,
        "settings": {
            "releaseChannel": "beta",
            "daemon": {"manageBuiltInDaemon": True, "keepRunningAfterQuit": keep_running},
        },
        "migrations": {"legacy": True},
    }


class FakeRegistry:
    HKEY_CURRENT_USER = "HKCU"
    KEY_SET_VALUE = 2
    REG_SZ = 1

    def __init__(self):
        self.values = {}

    @contextlib.contextmanager
    def OpenKey(self, root, path, reserved, access):
        assert (root, reserved, access) == ("HKCU", 0, 2)
        yield path

    def SetValueEx(self, key, name, reserved, kind, value):
        assert (reserved, kind) == (0, 1)
        self.values[(key, name)] = value


class KeepPaseoDaemonTest(unittest.TestCase):
    def setUp(self):
        self.script = load_script(SCRIPT)
        self.registry = FakeRegistry()
        self.commands = []
        self.task_xml = ""

    def run_main(self, settings=None, installed=True, platform="win32"):
        settings = desktop_settings(False) if settings is None else settings
        with tempfile.TemporaryDirectory() as directory:
            local, roaming = Path(directory, "Local"), Path(directory, "Roaming")
            self.app = local / "Programs/Paseo/Paseo.exe"
            settings_file = roaming / "Paseo/desktop-settings.json"
            if installed:
                self.app.parent.mkdir(parents=True)
                self.app.write_bytes(b"")
            pwsh = Path(directory, "Program Files/PowerShell/7/pwsh.exe")
            pwsh.parent.mkdir(parents=True)
            pwsh.write_bytes(b"")
            self.pwsh = pwsh
            self.restart_script = Path(directory) / ".config/powershell/restart-paseo.ps1"
            if settings:
                settings_file.parent.mkdir(parents=True)
                settings_file.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")
            env = {"LOCALAPPDATA": str(local), "APPDATA": str(roaming), "USERPROFILE": directory,
                   "ProgramFiles": str(Path(directory, "Program Files"))}
            with contextlib.redirect_stdout(io.StringIO()) as out, \
                 mock.patch.dict(self.script.os.environ, env, clear=True), \
                 mock.patch.object(self.script.sys, "platform", platform), \
                 mock.patch.object(self.script, "winreg", self.registry), \
                 mock.patch.object(self.script.subprocess, "run", self.record):
                code = self.script.main()
            saved = json.loads(settings_file.read_text(encoding="utf-8")) if settings else None
        self.home = Path(directory)
        return code, out.getvalue(), saved

    def record(self, args, **kwargs):
        self.commands.append(args)
        if args and args[0] == "schtasks":
            if self.task_xml:
                xml = self.task_xml.format(pwsh=self.pwsh, script=self.restart_script)
                return mock.Mock(returncode=0, stdout=xml, stderr="")
            return mock.Mock(returncode=1, stdout="", stderr="ERROR: The system cannot find the file specified.")
        return mock.Mock(returncode=0, stdout="", stderr="")

    def test_existing_matching_restart_task_skips_powershell_registration(self):
        self.task_xml = HIDDEN_TASK

        code, _, _ = self.run_main(desktop_settings(True))

        self.assertEqual(code, 0)
        self.assertEqual(len(self.commands), 1)
        self.assertEqual(self.commands[0][0], "schtasks")

    def test_missing_or_mismatched_restart_task_registers_via_powershell(self):
        for name, task_xml in (("missing", ""), ("opens a window", VISIBLE_TASK)):
            with self.subTest(name):
                self.task_xml = task_xml
                self.commands.clear()

                code, _, _ = self.run_main(desktop_settings(True))

                self.assertEqual(code, 0)
                self.assertEqual(len(self.commands), 2)
                self.assertEqual(self.commands[0][0], "schtasks")
                self.assertEqual(Path(self.commands[1][0]).name, "pwsh.exe")
                self.assertIn("-Execute 'conhost.exe' -Argument '--headless ", self.commands[1][3])
                self.assertIn("-AllowStartIfOnBatteries -DontStopIfGoingOnBatteries", self.commands[1][3])

    def test_paseo_starts_at_logon_and_its_settings_are_left_to_the_app(self):
        code, _, saved = self.run_main()

        self.assertEqual(code, 0)
        self.assertEqual(self.registry.values, {(RUN_KEY, "Paseo"): f'"{self.app}"'})
        self.assertEqual(saved, desktop_settings(False))

    def test_the_user_is_told_to_keep_the_daemon_after_quit_until_it_is_on(self):
        cases = (("off", desktop_settings(False), True), ("never ran", {}, True), ("on", desktop_settings(True), False))
        for name, settings, told in cases:
            with self.subTest(name):
                _, output, _ = self.run_main(settings)

                self.assertEqual("Keep daemon running after quit" in output, told)

    def test_nothing_happens_without_the_app_or_off_windows(self):
        for name, options in (("no app", {"installed": False}), ("linux", {"platform": "linux"})):
            with self.subTest(name):
                code, output, _ = self.run_main(**options)

                self.assertEqual((code, output, self.registry.values, self.commands), (0, "", {}, []))

    @unittest.skipUnless(shutil.which("chezmoi"), "renders with the real chezmoi")
    def test_desktop_settings_modify_keeps_migrations_and_enables_keep_running(self):
        live = json.dumps(desktop_settings(False))
        rendered = subprocess.run(
            ["chezmoi", "--source", str(ROOT), "execute-template", "--file", "--with-stdin", str(MODIFY_SETTINGS)],
            input=live,
            capture_output=True,
            encoding="utf-8",
            check=True,
        ).stdout
        parsed = json.loads(rendered)
        self.assertEqual(parsed["version"], 3)
        self.assertEqual(parsed["migrations"], {"legacy": True})
        self.assertEqual(parsed["settings"]["releaseChannel"], "nightly")
        self.assertTrue(parsed["settings"]["daemon"]["keepRunningAfterQuit"])


if __name__ == "__main__":
    unittest.main()
