import base64
import contextlib
import io
import json
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

from tests.script_loading import load_script


ROOT = Path(__file__).absolute().parents[1]
SCRIPT = ROOT / "scripts/sync-hosts.py"

ENTRIES = [
    {"label": "shared", "connection": "ssh://me@shared"},
    {
        "label": "desk",
        "connection": "ssh://Me@desk-alias",
        "machine": "Desk",
        "os": "windows",
        "chezmoi": True,
    },
    {
        "label": "desk-wsl",
        "connection": "ssh://me@desk-wsl-alias?daemonPort=7000",
        "machine": "desk",
        "os": "linux",
        "chezmoi": True,
    },
    {
        "label": "work",
        "connection": "ssh://me@work-alias",
        "machine": "work",
        "os": "windows",
    },
]


DARWIN_ENTRY = {
    "label": "mini",
    "connection": "ssh://me@mini-alias",
    "machine": "mini",
    "os": "darwin",
    "chezmoi": True,
}


class SyncHostsTest(unittest.TestCase):
    """Runs the script with the chezmoi and ssh commands replaced."""

    def setUp(self) -> None:
        self.script = load_script(SCRIPT)
        self.commands: list[list[str]] = []
        self.results: dict[str, object] = {}
        self.decrypt_code = 0

    def fake_run(self, command, **options):
        command = list(command)
        if command[:2] == ["chezmoi", "decrypt"]:
            self.assertEqual(
                Path(command[2]), ROOT / "home/.encrypted/paseo-hosts.json.age"
            )
            self.assertTrue(options["capture_output"] and options["text"])
            return subprocess.CompletedProcess(
                command,
                self.decrypt_code,
                json.dumps({"paseoHosts": ENTRIES}),
                "no identity",
            )
        self.assertTrue(options["capture_output"])
        self.assertEqual(options["stdin"], subprocess.DEVNULL)
        self.assertGreater(options["timeout"], 0)
        self.commands.append(command)
        for part, result in self.results.items():
            if part in " ".join(command):
                if isinstance(result, BaseException):
                    raise result
                if isinstance(result, tuple):
                    code, stdout, *rest = result
                    stderr = rest[0] if rest else "went wrong"
                else:
                    code, stdout, stderr = result, "", "went wrong"
                return subprocess.CompletedProcess(command, code, stdout, stderr)
        return subprocess.CompletedProcess(command, 0, "", "")

    def sync(self, hostname="desk", platform="win32") -> tuple[int, str]:
        output = io.StringIO()
        with (
            mock.patch.object(self.script.subprocess, "run", self.fake_run),
            mock.patch.object(
                self.script.socket, "gethostname", return_value=hostname.upper()
            ),
            mock.patch.object(self.script.sys, "platform", platform),
            contextlib.redirect_stdout(output),
        ):
            code = self.script.main([])
        return code, output.getvalue()

    def command_for(self, destination: str) -> list[str]:
        return next(command for command in self.commands if destination in command)

    @staticmethod
    def decoded(remote_command: str) -> str:
        prefix = "pwsh -NoProfile -OutputFormat Text -EncodedCommand "
        assert remote_command.startswith(prefix), remote_command
        return base64.b64decode(remote_command[len(prefix):]).decode("utf-16-le")

    def test_only_devices_marked_as_chezmoi_managed_are_synced(self) -> None:
        code, output = self.sync()

        self.assertEqual(code, 0)
        self.assertEqual(sorted(output.splitlines()), ["desk-wsl: ok", "desk: ok"])
        self.assertEqual(len(self.commands), 2)

    def test_each_host_is_printed_and_flushed_as_it_finishes(self) -> None:
        fast_flushed = threading.Event()
        slow_released = False

        class TrackingStream(io.StringIO):
            def flush(self) -> None:
                super().flush()
                if "desk: ok\n" in self.getvalue():
                    fast_flushed.set()

        orig_fake_run = self.fake_run

        def staged_run(command, **options):
            nonlocal slow_released
            if "desk-wsl-alias" in " ".join(command):
                slow_released = fast_flushed.wait(timeout=0.5)
            return orig_fake_run(command, **options)

        output = TrackingStream()
        with (
            mock.patch.object(self.script.subprocess, "run", staged_run),
            mock.patch.object(self.script.socket, "gethostname", return_value="DESK"),
            mock.patch.object(self.script.sys, "platform", "win32"),
            contextlib.redirect_stdout(output),
        ):
            code = self.script.main([])

        self.assertEqual(code, 0)
        self.assertTrue(slow_released, "fast host output was buffered until slow host finished")
        self.assertEqual(output.getvalue().splitlines(), ["desk: ok", "desk-wsl: ok"])

    def test_this_device_is_synced_locally_and_never_marked_remote(self) -> None:
        for platform, expected in (
            ("win32", ["pwsh", "-NoProfile", "-Command", self.script.SYNC_PWSH]),
            ("linux", ["zsh", "-ilc", self.script.SYNC_POSIX]),
        ):
            with self.subTest(platform):
                self.commands.clear()
                self.sync(platform=platform)
                self.assertEqual([command for command in self.commands if command[0] != "ssh"], [expected])

        # macOS reports "name.local".
        self.commands.clear()
        code, output = self._sync_with_entries([*ENTRIES, DARWIN_ENTRY], hostname="MINI.local", platform="darwin")
        self.assertEqual(code, 0)
        self.assertIn(["zsh", "-ilc", self.script.SYNC_POSIX], self.commands)
        self.assertEqual([c for c in self.commands if "ssh://me@mini-alias" in c], [])
        self.assertIn("mini: ok", output)

    def _sync_with_entries(self, entries: list[dict], *, hostname: str, platform: str) -> tuple[int, str]:
        orig_fake_run = self.fake_run

        def fake_run_entries(command, **options):
            if list(command)[:2] == ["chezmoi", "decrypt"]:
                return subprocess.CompletedProcess(
                    list(command),
                    self.decrypt_code,
                    json.dumps({"paseoHosts": entries}),
                    "no identity",
                )
            return orig_fake_run(command, **options)

        output = io.StringIO()
        with (
            mock.patch.object(self.script.subprocess, "run", fake_run_entries),
            mock.patch.object(self.script.socket, "gethostname", return_value=hostname),
            mock.patch.object(self.script.sys, "platform", platform),
            contextlib.redirect_stdout(output),
        ):
            code = self.script.main([])
        return code, output.getvalue()

    def test_other_devices_are_synced_over_ssh_with_no_input(self) -> None:
        remote_posix = f"CHEZMOI_SYNC_REMOTE=1 zsh -ilc '{self.script.SYNC_POSIX}'"
        code, _ = self._sync_with_entries([*ENTRIES, DARWIN_ENTRY], hostname="DESK", platform="win32")
        self.assertEqual(code, 0)
        mac = self.command_for("ssh://me@mini-alias")
        self.assertEqual((mac[0], mac[-1]), ("ssh", remote_posix))

        self.commands.clear()
        self.sync()
        linux = self.command_for("ssh://me@desk-wsl-alias")
        self.assertEqual((linux[0], linux[-1]), ("ssh", remote_posix))
        self.assertIn("BatchMode=yes", linux)
        self.assertIn("-n", linux)

        # A Windows target runs in the logged-in session, through a one-off task.
        self.commands.clear()
        self.sync(platform="linux")
        windows = self.command_for("ssh://Me@desk-alias")
        self.assertIn("-n", windows)
        script = self.decoded(windows[-1])
        for part in (
            "$ProgressPreference = 'SilentlyContinue'",
            "$env:CHEZMOI_SYNC_REMOTE = '1'",
            self.script.SYNC_PWSH,
            "-Execute 'conhost.exe'",
            "--headless ",
            "-LogonType Interactive",
            "-AllowStartIfOnBatteries -DontStopIfGoingOnBatteries",
            "Unregister-ScheduledTask",
            "exit",
        ):
            self.assertIn(part, script)
        self.assertNotIn("-Execute 'cmd.exe'", script)
        wait = int(script.split("$i -lt ")[1].split()[0])
        self.assertLess(wait, self.script.TIMEOUT_SECONDS)
        self.assertGreater(wait, self.script.TIMEOUT_SECONDS / 2)

    def test_both_shells_pull_first_and_then_apply(self) -> None:
        for sync in (self.script.SYNC_POSIX, self.script.SYNC_PWSH):
            pull, _, apply = sync.partition(" && ")
            self.assertEqual(pull, "chezmoi update --apply=false")
            self.assertIn("chezmoi apply --no-tty --keep-going", apply)

    def test_files_with_local_edits_are_named_instead_of_a_raw_tail(self) -> None:
        prompt = "{} has changed since chezmoi last wrote it (diff/overwrite/skip/quit)? "
        stdout = (
            "Updating 1..2\n"
            + prompt.format(".agents/claude/settings.json")
            + "chezmoi: .agents/claude/settings.json: EOF\n"
            + prompt.format("AppData/Roaming/Paseo/desktop-settings.json")
            + "chezmoi: AppData/Roaming/Paseo/desktop-settings.json: EOF\n"
        )
        self.results = {"desk-wsl-alias": (1, stdout, "")}

        code, output = self.sync()

        self.assertEqual(code, 1)
        self.assertIn(
            "desk-wsl: local edits kept, not applied: .agents/claude/settings.json, "
            "AppData/Roaming/Paseo/desktop-settings.json",
            output,
        )

    def test_local_edits_do_not_hide_other_failures(self) -> None:
        stdout = (
            ".agents/claude/settings.json has changed since chezmoi last wrote it (diff/overwrite/skip/quit)? "
            "chezmoi: .agents/claude/settings.json: EOF\n"
            "chezmoi: .chezmoiscripts/run_onchange_95.ps1: exit status 1\n"
        )
        self.results = {"desk-wsl-alias": (1, stdout, "")}

        code, output = self.sync()

        self.assertEqual(code, 1)
        self.assertIn("local edits kept, not applied: .agents/claude/settings.json", output)
        self.assertIn("exit status 1", output)

    def test_clixml_progress_does_not_hide_stdout_errors_and_clixml_errors_are_kept(self) -> None:
        clixml_progress = (
            "#< CLIXML\r\n"
            '<Objs Version="1.1.0.1" xmlns="http://schemas.microsoft.com/powershell/2004/04">'
            '<Obj S="progress" RefId="0"><MS><I64 N="SourceId">1</I64></MS></Obj></Objs>'
        )
        stdout = (
            "EPERM: operation not permitted, rename config.json\n"
            + ("post-step detail line\n" * 30)
        )
        self.results = {"desk-wsl-alias": (1, stdout, clixml_progress)}

        code, output = self.sync()

        self.assertEqual(code, 1)
        self.assertIn("EPERM: operation not permitted, rename config.json", output)
        self.assertNotIn("CLIXML", output)
        self.assertNotIn("<Objs", output)

        clixml_error = (
            "#< CLIXML\r\n"
            '<Objs Version="1.1.0.1" xmlns="http://schemas.microsoft.com/powershell/2004/04">'
            '<S S="Error">Access is denied_x000D__x000A_</S></Objs>'
        )
        self.results = {"desk-wsl-alias": (1, "", clixml_error)}

        code, output = self.sync()

        self.assertEqual(code, 1)
        self.assertIn("Access is denied", output)
        self.assertNotIn("<Objs", output)

        plain_long = ("head-detail-" * 40) + "tail-detail"
        self.results = {"desk-wsl-alias": (1, plain_long, "")}

        code, output = self.sync()

        self.assertEqual(code, 1)
        summary = output.split("exit 1: ", 1)[1].strip()
        self.assertEqual(len(summary), 300)
        self.assertTrue(summary.endswith("tail-detail"))
        self.assertLess(len(summary), len(plain_long))

        exact_limit = "error: start\n" + ("x" * (300 - len("error: start\n")))
        self.assertEqual(len(exact_limit), 300)
        self.results = {"desk-wsl-alias": (1, exact_limit, "")}

        code, output = self.sync()

        self.assertEqual(code, 1)
        self.assertEqual(output.split("exit 1: ", 1)[1].strip(), exact_limit)

    def test_each_kind_of_failure_is_named_and_fails_the_run(self) -> None:
        for result, expected in (
            (1, "desk-wsl: exit 1: went wrong"),
            (255, "desk-wsl: unreachable: went wrong"),
            (subprocess.TimeoutExpired("ssh", 1200), "desk-wsl: timed out after 1200s"),
            (FileNotFoundError("no ssh"), "desk-wsl: cannot start: no ssh"),
        ):
            with self.subTest(expected):
                self.results = {"desk-wsl-alias": result}

                code, output = self.sync()

                self.assertEqual(code, 1)
                self.assertIn(expected, output)
                self.assertIn("desk: ok", output)

    def test_help_and_unknown_arguments_never_touch_a_device(self) -> None:
        for argument, expected_code, expected_text in (
            ("--help", 0, "apply it on every managed device"),
            ("-h", 0, "apply it on every managed device"),
            ("--dry-run", 2, "unrecognized arguments"),
            ("desk", 2, "unrecognized arguments"),
        ):
            with self.subTest(argument):
                code, output = self.run_command_line(argument)

                self.assertEqual(code, expected_code)
                self.assertIn(expected_text, output)
                self.assertEqual(self.commands, [])

    def run_command_line(self, *arguments: str) -> tuple[object, str]:
        """Run the file as a script, with every external command replaced."""
        output = io.StringIO()
        with (
            mock.patch.object(subprocess, "run", self.fake_run),
            mock.patch.object(sys, "argv", [str(SCRIPT), *arguments]),
            contextlib.redirect_stdout(output),
            contextlib.redirect_stderr(output),
            self.assertRaises(SystemExit) as stopped,
        ):
            runpy.run_path(str(SCRIPT), run_name="__main__")
        return stopped.exception.code, output.getvalue()

    def test_an_unusable_host_list_fails_and_syncs_nothing(self) -> None:
        with mock.patch.dict(ENTRIES[1], {"chezmoi": False}), mock.patch.dict(ENTRIES[2], {"chezmoi": False}):
            code, output = self.sync()
        self.assertEqual((code, self.commands), (1, []))
        self.assertIn("no chezmoi-managed host", output)

        self.decrypt_code = 1
        code, output = self.sync()
        self.assertEqual((code, self.commands), (1, []))
        self.assertIn("cannot decrypt the host list: no identity", output)

@unittest.skipUnless(shutil.which("chezmoi"), "runs the real chezmoi")
class LocalEditTest(unittest.TestCase):
    """The apply step on a device where a managed file was edited locally."""

    def setUp(self) -> None:
        self.script = load_script(SCRIPT)
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.base = Path(directory.name)
        for name in ("src", "dst"):
            (self.base / name).mkdir()
        self.flags = " ".join(
            f"--{flag} {self.base / name}"
            for flag, name in (
                ("source", "src"),
                ("destination", "dst"),
                ("persistent-state", "state.boltdb"),
                ("config", "none.toml"),
            )
        )
        self.write("src", "edited.txt", "one")
        self.write("src", "other.txt", "two")
        subprocess.run(f"chezmoi {self.flags} apply", shell=True, check=True, capture_output=True)
        self.write("dst", "edited.txt", "local edit")
        self.write("src", "edited.txt", "one, changed")
        self.write("src", "other.txt", "two, changed")

    def write(self, root: str, name: str, text: str) -> None:
        (self.base / root / name).write_text(text, encoding="utf-8")

    def run_apply(self, shell: list[str], sync: str) -> subprocess.CompletedProcess:
        apply = sync.partition(" && ")[2].replace("chezmoi apply", f"chezmoi {self.flags} apply")
        started = time.monotonic()
        done = subprocess.run([*shell, apply], capture_output=True, encoding="utf-8", timeout=60)
        self.assertLess(time.monotonic() - started, 30)
        return done

    def check(self, done: subprocess.CompletedProcess) -> None:
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("edited.txt has changed since chezmoi last wrote it", done.stdout + done.stderr)
        self.assertEqual((self.base / "dst/edited.txt").read_text(encoding="utf-8"), "local edit")
        self.assertEqual((self.base / "dst/other.txt").read_text(encoding="utf-8"), "two, changed")

    def test_a_locally_edited_file_is_kept_and_the_rest_applied(self) -> None:
        shells = []
        if shutil.which("pwsh"):
            shells.append((["pwsh", "-NoProfile", "-Command"], self.script.SYNC_PWSH))
        if sys.platform != "win32":
            shells.append((["sh", "-c"], self.script.SYNC_POSIX))
        if not shells:
            self.skipTest("needs PowerShell 7 or a POSIX shell")
        for index, (shell, sync) in enumerate(shells):
            with self.subTest(shell[0]):
                if index:
                    self.setUp()
                self.check(self.run_apply(shell, sync))

if __name__ == "__main__":
    unittest.main()
