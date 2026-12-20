import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).absolute().parents[1]
MODIFY = ROOT / "home/private_dot_pi/private_agent/modify_private_settings.json"


@unittest.skipUnless(shutil.which("chezmoi"), "renders with the real chezmoi")
class PiSettingsTest(unittest.TestCase):
    def apply_to(
        self,
        live: str,
        models_store: dict | None = None,
        *,
        tokens: int = 200000,
    ) -> str:
        with tempfile.TemporaryDirectory() as directory:
            dest = Path(directory)
            if models_store is not None:
                store = dest / ".pi/agent/models-store.json"
                store.parent.mkdir(parents=True)
                store.write_text(json.dumps(models_store), encoding="utf-8")
            override = json.dumps({"autoCompact": {"tokens": tokens}})
            result = subprocess.run(
                [
                    "chezmoi",
                    "--source",
                    str(ROOT),
                    "--destination",
                    str(dest),
                    "execute-template",
                    "--override-data",
                    override,
                    "--file",
                    "--with-stdin",
                    str(MODIFY),
                ],
                input=live,
                capture_output=True,
                encoding="utf-8",
                check=True,
            )
            return result.stdout

    def test_removes_stale_model_overrides_when_models_become_ineligible(self) -> None:
        live = json.dumps(
            {
                "theme": "chezmoi",
                "defaultProvider": "openai",
                "defaultModel": "gpt-5",
                "compaction": {
                    "keepRecentTokens": 8000,
                    "modelOverrides": {
                        "openai/retired": {"reserveTokens": 50000},
                        "openai/now-small": {"reserveTokens": 25000},
                        "openai/still-big": {"reserveTokens": 99999},
                    },
                },
            }
        )
        store = {
            "openai": {
                "models": [
                    {"id": "now-small", "contextWindow": 216384},
                    {"id": "still-big", "contextWindow": 250000},
                ]
            }
        }

        rendered = json.loads(self.apply_to(live, store, tokens=200000))

        self.assertEqual(rendered["defaultProvider"], "openai")
        self.assertEqual(rendered["defaultModel"], "gpt-5")
        self.assertEqual(rendered["compaction"]["keepRecentTokens"], 8000)
        self.assertEqual(
            rendered["compaction"]["modelOverrides"],
            {"openai/still-big": {"reserveTokens": 50000}},
        )

    def test_clears_empty_compaction_on_already_themed_file_when_no_models_qualify(self) -> None:
        live = json.dumps(
            {
                "theme": "chezmoi",
                "defaultProvider": "openai",
                "compaction": {
                    "modelOverrides": {"openai/old": {"reserveTokens": 40000}},
                },
            }
        )
        store = {"openai": {"models": [{"id": "small", "contextWindow": 216384}]}}

        rendered = json.loads(self.apply_to(live, store, tokens=200000))

        self.assertEqual(rendered, {"theme": "chezmoi", "defaultProvider": "openai"})

    def test_preserves_custom_compaction_keys_when_all_model_overrides_clear(self) -> None:
        live = json.dumps(
            {
                "theme": "chezmoi",
                "compaction": {
                    "keepRecentTokens": 4096,
                    "modelOverrides": {"openai/old": {"reserveTokens": 40000}},
                },
            }
        )

        rendered = json.loads(self.apply_to(live, models_store=None, tokens=200000))

        self.assertEqual(rendered["compaction"], {"keepRecentTokens": 4096})

    def test_reserve_boundary_and_byte_stable_idempotence(self) -> None:
        store = {
            "prov": {
                "models": [
                    {"id": "at-threshold", "contextWindow": 216384},
                    {"id": "above-threshold", "contextWindow": 216385},
                ]
            }
        }
        first = json.loads(self.apply_to("{}", store, tokens=200000))
        self.assertEqual(
            first["compaction"]["modelOverrides"],
            {"prov/above-threshold": {"reserveTokens": 16385}},
        )

        reformatted = (
            '{\n'
            '    "compaction": {"modelOverrides": {"prov/above-threshold": {"reserveTokens": 16385}}},\n'
            '    "defaultModel": "custom",\n'
            '    "theme": "chezmoi"\n'
            '}\n\n'
        )
        self.assertEqual(self.apply_to(reformatted, store, tokens=200000), reformatted)


if __name__ == "__main__":
    unittest.main()
