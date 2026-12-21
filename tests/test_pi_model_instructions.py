import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).absolute().parents[1]
EXTENSION = ROOT / "home/private_dot_pi/private_agent/extensions/model-instructions.ts"
PROVIDERS_DIR = ROOT / "home/dot_agents/providers"


@unittest.skipUnless(shutil.which("node"), "runs with Node.js")
class PiModelInstructionsTest(unittest.TestCase):
    def run_extension(
        self,
        cases: list[dict],
        *,
        provider_files: dict[str, str] | None = None,
    ) -> list:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            if provider_files:
                target_dir = home / ".agents/providers"
                target_dir.mkdir(parents=True)
                for name, content in provider_files.items():
                    (target_dir / name).write_text(
                        content,
                        encoding="utf-8",
                        newline="\n",
                    )

            script = (
                "import { pathToFileURL } from 'node:url';\n"
                "const mod = await import(pathToFileURL(process.argv[1]).href);\n"
                "const handlers = {};\n"
                "mod.default({ on(name, fn) { handlers[name] = fn; } });\n"
                "const cases = JSON.parse(process.argv[2]);\n"
                "const out = [];\n"
                "for (const c of cases) {\n"
                "  out.push(await handlers.before_agent_start(c.event, c.ctx) ?? null);\n"
                "}\n"
                "process.stdout.write(JSON.stringify(out));\n"
            )
            env = {
                **os.environ,
                "HOME": str(home),
                "USERPROFILE": str(home),
            }
            result = subprocess.run(
                ["node", "--input-type=module", "-e", script, str(EXTENSION), json.dumps(cases)],
                env=env,
                capture_output=True,
                encoding="utf-8",
                check=True,
            )
            return json.loads(result.stdout)

    def test_provider_models_receive_matching_instructions_and_others_do_not(self) -> None:
        source_files = {
            "claude.md": "empty_claude.md",
            "openai.md": "openai.md",
            "gemini.md": "gemini.md",
            "deepseek.md": "deepseek.md",
        }
        files = {
            target: (PROVIDERS_DIR / source).read_text(encoding="utf-8")
            for target, source in source_files.items()
        }
        deepseek_expected = files["deepseek.md"].strip()
        openai_expected = files["openai.md"].strip()
        gemini_expected = files["gemini.md"].strip()
        cases = [
            {
                "event": {"systemPrompt": "BASE"},
                "ctx": {"model": {"provider": "deepseek", "id": "deepseek-flash"}},
            },
            {
                "event": {"systemPrompt": "BASE"},
                "ctx": {"model": {"provider": "openrouter", "id": "deepseek/deepseek-r1"}},
            },
            {
                "event": {"systemPrompt": "BASE"},
                "ctx": {"model": {"provider": "openai-codex", "id": "gpt-6.2-sol"}},
            },
            {
                "event": {"systemPrompt": "BASE"},
                "ctx": {"model": {"provider": "google", "id": "gemini-3-pro"}},
            },
            {
                "event": {"systemPrompt": "BASE"},
                "ctx": {"model": {"provider": "anthropic", "id": "claude-opus-5.5"}},
            },
            {
                "event": {"systemPrompt": "BASE"},
                "ctx": {"model": {"provider": "moonshotai-cn", "id": "kimi-k3.1-pro"}},
            },
            {
                "event": {"systemPrompt": "BASE"},
                "ctx": {},
            },
            {
                "event": {"systemPrompt": f"BASE\n\n{deepseek_expected}"},
                "ctx": {"model": {"provider": "deepseek", "id": "deepseek-flash"}},
            },
        ]

        results = self.run_extension(cases, provider_files=files)

        self.assertEqual(results[0], {"systemPrompt": f"BASE\n\n{deepseek_expected}"})
        self.assertEqual(results[1], {"systemPrompt": f"BASE\n\n{deepseek_expected}"})
        self.assertEqual(results[2], {"systemPrompt": f"BASE\n\n{openai_expected}"})
        self.assertEqual(results[3], {"systemPrompt": f"BASE\n\n{gemini_expected}"})
        self.assertIsNone(results[4])
        self.assertIsNone(results[5])
        self.assertIsNone(results[6])
        self.assertIsNone(results[7])

    def test_missing_instruction_file_is_ignored_gracefully(self) -> None:
        results = self.run_extension(
            [{"event": {"systemPrompt": "BASE"}, "ctx": {"model": {"provider": "deepseek", "id": "deepseek-flash"}}}],
            provider_files=None,
        )
        self.assertIsNone(results[0])


if __name__ == "__main__":
    unittest.main()