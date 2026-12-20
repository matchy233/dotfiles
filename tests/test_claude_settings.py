import json
from pathlib import Path
import shutil
import subprocess
import unittest


ROOT = Path(__file__).absolute().parents[1]
MODIFY = ROOT / "home/dot_agents/claude/modify_settings.json"
SHARED = ROOT / "home/.chezmoitemplates/claude-settings.json"


@unittest.skipUnless(shutil.which("chezmoi"), "renders with the real chezmoi")
class ClaudeSettingsTest(unittest.TestCase):
    def apply_to(self, live: str) -> str:
        """What chezmoi apply writes when the device's file holds live."""
        result = subprocess.run(
            ["chezmoi", "--source", str(ROOT), "execute-template", "--file", "--with-stdin", str(MODIFY)],
            input=live,
            capture_output=True,
            encoding="utf-8",
            check=True,
        )
        return result.stdout

    def shared(self) -> dict:
        settings = json.loads(SHARED.read_text(encoding="utf-8"))
        data = json.loads(
            subprocess.run(
                ["chezmoi", "--source", str(ROOT), "data", "--format", "json"],
                capture_output=True,
                encoding="utf-8",
                check=True,
            ).stdout
        )
        return {**settings, "autoCompactWindow": int(data["autoCompact"]["tokens"]) + 33_000}

    def test_the_device_keeps_its_own_default_model(self) -> None:
        live = {**self.shared(), "model": "haiku", "statusLine": {"type": "stale"}}

        written = json.loads(self.apply_to(json.dumps(live)))

        self.assertEqual(written, {**self.shared(), "model": "haiku"})

    def test_a_device_without_a_model_gets_exactly_the_shared_settings(self) -> None:
        written = json.loads(self.apply_to(json.dumps({**self.shared(), "theme": "local"})))

        self.assertEqual(written, self.shared())

    def test_an_unchanged_file_is_left_byte_for_byte(self) -> None:
        live = json.dumps({"model": "opus", **self.shared()}, indent=4) + "\n"

        self.assertEqual(self.apply_to(live), live)

if __name__ == "__main__":
    unittest.main()
