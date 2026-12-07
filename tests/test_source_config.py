import json
from pathlib import Path
import re
import subprocess
import tomllib
import unittest


ROOT = Path(__file__).resolve().parents[1]


class SourceConfigTest(unittest.TestCase):
    def test_json_files_parse(self) -> None:
        shared = [
            ROOT / "home/.chezmoitemplates/claude-settings.json",
            ROOT / "home/.chezmoitemplates/agy-settings.json",
        ]
        for path in [*(ROOT / "home/dot_agents").rglob("*.json"), *shared]:
            if path.name.startswith("modify_"):
                continue
            with self.subTest(path=path.name):
                json.loads(path.read_text(encoding="utf-8"))

    def test_toml_files_parse(self) -> None:
        for path in (ROOT / "home/dot_agents").rglob("*.toml"):
            with path.open("rb") as file:
                tomllib.load(file)

    def test_shared_agent_rules_stay_under_byte_cap(self) -> None:
        path = ROOT / "home/dot_agents/AGENTS.md"
        size = len(path.read_bytes())
        self.assertLessEqual(
            size,
            12_288,
            f"{path.name} is {size} bytes; trim a rule or move one into a skill before adding more",
        )

    def test_shared_codex_config_has_no_projects(self) -> None:
        path = ROOT / "home/dot_agents/codex/config.shared.toml"
        with path.open("rb") as file:
            config = tomllib.load(file)
        self.assertNotIn("projects", config)
        self.assertNotIn("model", config)
        self.assertNotIn("model_reasoning_effort", config)

    def test_shared_source_has_no_absolute_linux_home_paths(self) -> None:
        absolute_home = re.compile(r"/home/[A-Za-z0-9._-]+")
        tracked_files = subprocess.run(
            ["git", "ls-files", "-z", "--", "home"],
            cwd=ROOT,
            check=True,
            capture_output=True,
        ).stdout.split(b"\0")
        for relative in tracked_files:
            if not relative or relative.endswith(b".age"):
                continue
            path = ROOT / relative.decode()
            content = path.read_text(encoding="utf-8")
            self.assertIsNone(absolute_home.search(content), path)

    def test_local_only_source_paths_are_gitignored(self) -> None:
        gitignore = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()

        for path in [
            "home/dot_zshrc.local",
            "home/dot_config/powershell/local-profile.ps1",
            "home/dot_codex/rules/default.rules",
        ]:
            self.assertIn(path, gitignore)


if __name__ == "__main__":
    unittest.main()
