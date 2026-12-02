import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).absolute().parents[1]
EXTENSION = ROOT / "home/private_dot_pi/private_agent/extensions/model-instructions.ts"
DEEPSEEK_MD = ROOT / "home/private_dot_pi/private_agent/instructions/deepseek.md"


@unittest.skipUnless(shutil.which("node"), "runs with Node.js")
class PiModelInstructionsTest(unittest.TestCase):
    def run_extension(self, cases: list[dict], *, with_instruction_file: bool = True) -> list:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            if with_instruction_file:
                target = home / ".pi/agent/instructions/deepseek.md"
                target.parent.mkdir(parents=True)
                target.write_text(
                    DEEPSEEK_MD.read_text(encoding="utf-8"),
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

    def test_deepseek_models_receive_instructions_and_others_do_not(self) -> None:
        expected = DEEPSEEK_MD.read_text(encoding="utf-8").strip()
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
                "ctx": {"model": {"provider": "moonshotai-cn", "id": "kimi-k3.1-pro"}},
            },
            {
                "event": {"systemPrompt": "BASE"},
                "ctx": {},
            },
            {
                "event": {"systemPrompt": f"BASE\n\n{expected}"},
                "ctx": {"model": {"provider": "deepseek", "id": "deepseek-flash"}},
            },
        ]

        results = self.run_extension(cases)

        self.assertEqual(results[0], {"systemPrompt": f"BASE\n\n{expected}"})
        self.assertEqual(results[1], {"systemPrompt": f"BASE\n\n{expected}"})
        self.assertIsNone(results[2])
        self.assertIsNone(results[3])
        self.assertIsNone(results[4])

    def test_missing_instruction_file_is_ignored_gracefully(self) -> None:
        results = self.run_extension(
            [{"event": {"systemPrompt": "BASE"}, "ctx": {"model": {"provider": "deepseek", "id": "deepseek-flash"}}}],
            with_instruction_file=False,
        )
        self.assertIsNone(results[0])


if __name__ == "__main__":
    unittest.main()
