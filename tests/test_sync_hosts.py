import base64
import contextlib
import io
import json
from pathlib import Path
import subprocess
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
                return subprocess.CompletedProcess(command, result, "", "went wrong")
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
            code = self.script.main()
        return code, output.getvalue()

    def command_for(self, destination: str) -> list[str]:
        return next(command for command in self.commands if destination in command)

    @staticmethod
    def decoded(remote_command: str) -> str:
        prefix = "pwsh -NoProfile -EncodedCommand "
        assert remote_command.startswith(prefix), remote_command
        return base64.b64decode(remote_command[len(prefix):]).decode("utf-16-le")

    def test_only_devices_marked_as_chezmoi_managed_are_synced(self) -> None:
        code, output = self.sync()

        self.assertEqual(code, 0)
        self.assertEqual(sorted(output.splitlines()), ["desk-wsl: ok", "desk: ok"])
        self.assertEqual(len(self.commands), 2)

    def test_this_windows_device_is_synced_without_ssh(self) -> None:
        self.sync()

        local = [command for command in self.commands if command[0] != "ssh"]
        self.assertEqual(local, [["pwsh", "-NoProfile", "-Command", self.script.SYNC]])

    def test_this_device_is_never_marked_as_a_remote_sync(self) -> None:
        for platform in ("win32", "linux"):
            with self.subTest(platform=platform):
                self.commands.clear()
                self.sync(platform=platform)

                local = next(command for command in self.commands if command[0] != "ssh")
                self.assertNotIn("CHEZMOI_SYNC_REMOTE", " ".join(local))

    def test_this_linux_device_is_synced_through_a_login_zsh(self) -> None:
        self.sync(platform="linux")

        self.assertIn(["zsh", "-ilc", self.script.SYNC], self.commands)

    def test_remote_linux_device_is_marked_remote_and_gets_its_login_path(self) -> None:
        self.sync()

        command = self.command_for("ssh://me@desk-wsl-alias")
        self.assertEqual(command[0], "ssh")
        self.assertIn("BatchMode=yes", command)
        self.assertEqual(command[-1], f"CHEZMOI_SYNC_REMOTE=1 zsh -ilc '{self.script.SYNC}'")

    def test_remote_windows_device_syncs_in_the_logged_in_session(self) -> None:
        self.sync(platform="linux")

        script = self.decoded(self.command_for("ssh://Me@desk-alias")[-1])
        self.assertIn("$env:CHEZMOI_SYNC_REMOTE = '1'", script)
        self.assertIn(self.script.SYNC, script)
        self.assertIn("-LogonType Interactive", script)
        self.assertIn("Unregister-ScheduledTask", script)
        self.assertIn("exit", script)
        wait = int(script.split("$i -lt ")[1].split()[0])
        self.assertLess(wait, self.script.TIMEOUT_SECONDS)
        self.assertGreater(wait, self.script.TIMEOUT_SECONDS / 2)

    def test_sync_pulls_then_applies_files_and_scripts_without_a_prompt(self) -> None:
        self.assertEqual(
            self.script.SYNC,
            "chezmoi update --apply=false && chezmoi apply --no-tty",
        )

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

    def test_nothing_is_synced_when_the_host_list_cannot_be_read(self) -> None:
        self.decrypt_code = 1

        code, output = self.sync()

        self.assertEqual(code, 1)
        self.assertIn("cannot decrypt the host list: no identity", output)
        self.assertEqual(self.commands, [])

    def test_list_without_managed_devices_is_a_failure(self) -> None:
        with mock.patch.dict(ENTRIES[1], {"chezmoi": False}):
            with mock.patch.dict(ENTRIES[2], {"chezmoi": False}):
                code, output = self.sync()

        self.assertEqual(code, 1)
        self.assertIn("no chezmoi-managed host", output)


if __name__ == "__main__":
    unittest.main()
