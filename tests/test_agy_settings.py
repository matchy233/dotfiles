import json
from pathlib import Path
import shutil
import subprocess
import unittest


ROOT = Path(__file__).absolute().parents[1]
MODIFY = ROOT / "home/dot_gemini/antigravity-cli/modify_settings.json"
SHARED = ROOT / "home/.chezmoitemplates/agy-settings.json"


@unittest.skipUnless(shutil.which("chezmoi"), "renders with the real chezmoi")
class AgySettingsTest(unittest.TestCase):
    def apply_to(self, live: str) -> str:
        result = subprocess.run(
            ["chezmoi", "--source", str(ROOT), "execute-template", "--file", "--with-stdin", str(MODIFY)],
            input=live,
            capture_output=True,
            encoding="utf-8",
            check=True,
        )
        return result.stdout

    def shared(self) -> dict:
        return json.loads(SHARED.read_text(encoding="utf-8"))

    def test_device_keeps_local_model_and_trusted_workspaces(self) -> None:
        live = {
            "colorScheme": "tokyo night",
            "model": "Gemini 4 Neon (High)",
            "trustedWorkspaces": ["/device/local/workspace"],
        }

        written = json.loads(self.apply_to(json.dumps(live)))

        self.assertEqual(
            written,
            {
                **live,
                **self.shared(),
            },
        )

    def test_new_device_gets_shared_settings(self) -> None:
        self.assertEqual(json.loads(self.apply_to("")), self.shared())

    def test_unchanged_file_is_left_byte_for_byte(self) -> None:
        live = (
            json.dumps(
                {
                    "trustedWorkspaces": ["/device/local/workspace"],
                    "model": "Gemini 4 Neon (High)",
                    **self.shared(),
                },
                indent=4,
            )
            + "\n"
        )

        self.assertEqual(self.apply_to(live), live)

    def test_shared_settings_carry_no_device_local_keys(self) -> None:
        shared = self.shared()
        self.assertNotIn("model", shared)
        self.assertNotIn("trustedWorkspaces", shared)
        self.assertEqual(shared.get("colorScheme"), "terminal")


if __name__ == "__main__":
    unittest.main()
