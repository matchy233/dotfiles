import json
from pathlib import Path
import subprocess
import tomllib
import unittest

from tests.doc_guards import check_personal_home_paths


ROOT = Path(__file__).absolute().parents[1]
TEMPLATE_JSON_FILES = frozenset(
    {
        "home/.chezmoitemplates/paseo-config.json",
        "home/.chezmoitemplates/paseo-desktop-settings.json",
    }
)


class SourceConfigTest(unittest.TestCase):
    def test_json_files_parse(self) -> None:
        for path in sorted((ROOT / "home").rglob("*.json")):
            rel = path.relative_to(ROOT).as_posix()
            if path.name.startswith("modify_") or rel in TEMPLATE_JSON_FILES:
                continue
            with self.subTest(path=rel):
                json.loads(path.read_text(encoding="utf-8"))

    def test_toml_files_parse(self) -> None:
        for path in (ROOT / "home").rglob("*.toml"):
            with path.open("rb") as file:
                tomllib.load(file)

    def test_shared_source_has_no_personal_home_paths(self) -> None:
        tracked_files = subprocess.run(
            ["git", "ls-files", "-z", "--", "home"],
            cwd=ROOT,
            check=True,
            capture_output=True,
        ).stdout.split(b"\0")
        entries = []
        for relative in tracked_files:
            if not relative or relative.endswith(b".age"):
                continue
            content = (ROOT / relative.decode()).read_bytes()
            if b"\0" not in content:
                entries.append((relative.decode(), content.decode("utf-8")))
        self.assertEqual(check_personal_home_paths(entries), [])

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
