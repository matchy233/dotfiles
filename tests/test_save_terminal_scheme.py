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
SCRIPT = ROOT / "scripts/save-terminal-scheme.py"
DATA = "home/.chezmoidata/terminal.json"
NIGHT = {"name": "Night", "background": "#000000"}


class FakeShell:
    """Answers the commands save() runs and records them."""

    def __init__(self, picked: dict, branch: str = "main", fail: str | None = None) -> None:
        self.picked = picked
        self.branch = branch
        self.fail = fail
        self.commands: list[list[str]] = []
        self.captured: dict[str, bool] = {}

    def __call__(self, command, **kwargs):
        command = [str(part) for part in command]
        self.commands.append(command)
        words = " ".join(command)
        self.captured[words] = kwargs.get("capture_output")
        if self.fail and self.fail in words:
            raise subprocess.CalledProcessError(1, command, stderr="rejected by the remote")
        if "branch" in command:
            out = self.branch + "\n"
        elif "execute-template" in command:
            out = "rendered script"
        elif "--capture" in command:
            out = json.dumps(self.picked)
        else:
            out = ""
        return subprocess.CompletedProcess(command, 0, stdout=out)

    def ran(self, word: str) -> bool:
        return any(word in " ".join(command) for command in self.commands)


class SaveTerminalSchemeTest(unittest.TestCase):
    def setUp(self) -> None:
        self.script = load_script(SCRIPT)
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        for part in (DATA, "home/.chezmoiscripts/run_after_windows-terminal-settings.py.tmpl"):
            (self.root / part).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(ROOT / part, self.root / part)
        self.data = self.root / DATA
        self.data.write_text(
            json.dumps({"terminalSchemes": {"defaults": {"dark": NIGHT, "light": NIGHT}, "profiles": {}}}),
            encoding="utf-8",
        )

    def save(
        self, shell: FakeShell, mode: str = "light", push: bool = True, profile: str | None = None
    ) -> tuple[int, str]:
        output = io.StringIO()
        with (
            mock.patch("subprocess.run", shell),
            contextlib.redirect_stdout(output),
            contextlib.redirect_stderr(output),
        ):
            code = self.script.save(mode, push, self.root, profile)
        return code, output.getvalue()

    def schemes(self) -> dict:
        return json.loads(self.data.read_text(encoding="utf-8"))["terminalSchemes"]

    def test_the_picked_scheme_is_saved_committed_pushed_and_synced(self) -> None:
        shell = FakeShell({"name": "One Half Light"})

        code, _ = self.save(shell)

        self.assertEqual(code, 0)
        self.assertEqual(self.schemes()["defaults"], {"dark": NIGHT, "light": {"name": "One Half Light"}})
        commit = next(c for c in shell.commands if "commit" in c)
        self.assertIn("One Half Light", " ".join(commit))
        self.assertEqual(commit[-2:], ["--", DATA])
        steps = [w for w in ("commit", "push", "sync-hosts.py") if shell.ran(w)]
        self.assertEqual(steps, ["commit", "push", "sync-hosts.py"])
        order = [i for i, c in enumerate(shell.commands) for w in ("commit", "push", "sync-hosts") if w in " ".join(c)]
        self.assertEqual(order, sorted(order))

    def test_the_other_mode_is_left_as_it_was(self) -> None:
        self.save(FakeShell({"name": "Campbell"}), mode="dark")

        self.assertEqual(self.schemes()["defaults"], {"dark": {"name": "Campbell"}, "light": NIGHT})

    def test_a_profile_pick_is_saved_under_that_profile_only(self) -> None:
        shell = FakeShell({"name": "Vintage"})

        self.save(shell, mode="dark", profile="Command Prompt")
        self.save(FakeShell({"name": "Campbell"}), mode="light", profile="Command Prompt")

        schemes = self.schemes()
        self.assertEqual(schemes["defaults"], {"dark": NIGHT, "light": NIGHT})
        self.assertEqual(
            schemes["profiles"],
            {"Command Prompt": {"dark": {"name": "Vintage"}, "light": {"name": "Campbell"}}},
        )
        capture = next(c for c in shell.commands if "--capture" in c)
        self.assertEqual(capture[-4:], ["--capture", "dark", "--profile", "Command Prompt"])
        commit = next(c for c in shell.commands if "commit" in c)
        self.assertIn("Vintage for Command Prompt in dark mode", " ".join(commit))

    def test_an_unchanged_pick_commits_nothing(self) -> None:
        shell = FakeShell(NIGHT)

        code, output = self.save(shell)

        self.assertEqual(code, 0)
        self.assertIn("Already saved", output)
        self.assertFalse(shell.ran("commit"))

    def test_pushing_from_another_branch_is_refused_before_anything_changes(self) -> None:
        shell = FakeShell({"name": "Campbell"}, branch="feature")

        code, output = self.save(shell)

        self.assertNotEqual(code, 0)
        self.assertIn("main", output)
        self.assertEqual(self.schemes()["defaults"]["light"], NIGHT)
        self.assertFalse(shell.ran("commit"))

    def test_a_failed_push_is_reported_and_stops_the_sync(self) -> None:
        shell = FakeShell({"name": "Campbell"}, fail="push")

        code, output = self.save(shell)

        self.assertNotEqual(code, 0)
        self.assertIn("push", output)
        self.assertIn("rejected by the remote", output)
        self.assertFalse(shell.ran("sync-hosts"))

class MainTest(unittest.TestCase):
    def setUp(self) -> None:
        self.script = load_script(SCRIPT)

    def call(self, *arguments: str) -> mock.Mock:
        save = mock.Mock(return_value=0)
        with mock.patch.object(self.script, "save", save), mock.patch("sys.argv", ["s", *arguments]):
            self.assertEqual(self.script.main(), 0)
        return save

    def test_pushes_by_default(self) -> None:
        self.call("dark").assert_called_once_with("dark", True, profile=None)

if __name__ == "__main__":
    unittest.main()
