import json
from pathlib import Path
import subprocess
import tempfile
import tomllib
import unittest

from tests.platform_support import (
    renders_windows_documents,
    WINDOWS_WITHOUT_SYMBOLIC_LINKS,
)


ROOT = Path(__file__).absolute().parents[1]


@unittest.skipIf(
    WINDOWS_WITHOUT_SYMBOLIC_LINKS,
    "Windows symbolic-link privilege is unavailable",
)
class TargetLayoutTest(unittest.TestCase):
    def apply(self, home: Path) -> None:
        subprocess.run(
            [
                "chezmoi",
                "--source",
                str(ROOT),
                "--destination",
                str(home),
                "--cache",
                str(home / ".cache/chezmoi"),
                "--persistent-state",
                str(home / ".local/state/chezmoi.boltdb"),
                "apply",
                "--exclude=scripts",
            ],
            check=True,
            capture_output=True,
            text=True,
        )

    def test_expected_files_and_links_are_created(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            local_rules = home / ".codex/rules/default.rules"
            local_rules.parent.mkdir(parents=True)
            local_rules.write_text('device_local = "preserved"\n', encoding="utf-8")
            self.apply(home)

            self.assertEqual(
                local_rules.read_text(encoding="utf-8"),
                'device_local = "preserved"\n',
            )

            for relative in [
                ".zshrc",
                ".dircolors",
                ".agents/AGENTS.md",
                ".agents/providers/claude.md",
                ".agents/providers/openai.md",
                ".agents/providers/gemini.md",
                ".agents/providers/deepseek.md",
                ".agents/codex/config.shared.toml",
                ".agents/claude/themes/chezmoi.json",
                ".agents/install-skills.py",
                ".claude/CLAUDE.md",
                ".codex/AGENTS.md",
                ".codex/themes/chezmoi.tmTheme",
                ".gemini/AGENTS.md",
                ".gemini/GEMINI.md",
                ".pi/agent/AGENTS.md",
                ".pi/agent/extensions/model-instructions.ts",
                ".pi/agent/themes/chezmoi.json",
                ".config/fontconfig/fonts.conf",
                ".config/fsh/overlay.ini",
                ".config/mise/config.toml",
                ".config/starship.toml",
                ".config/zsh/theme.zsh",
            ]:
                self.assertTrue((home / relative).is_file(), relative)
            # conda is not used; pixi manages scientific packages per project.
            self.assertFalse((home / ".condarc").exists())
            self.assertFalse((home / ".codex/rules/git.rules").exists())

            shared_agents = (home / ".agents/AGENTS.md").read_text(encoding="utf-8")
            for copy_name in [
                ".codex/AGENTS.md",
                ".gemini/AGENTS.md",
                ".pi/agent/AGENTS.md",
            ]:
                copy_path = home / copy_name
                self.assertFalse(copy_path.is_symlink(), copy_name)
                self.assertEqual(copy_path.read_text(encoding="utf-8"), shared_agents)

            claude_md = home / ".claude/CLAUDE.md"
            self.assertFalse(claude_md.is_symlink())
            self.assertEqual(
                claude_md.read_text(encoding="utf-8"),
                "@../.agents/AGENTS.md\n@../.agents/providers/claude.md\n",
            )

            links = {
                ".codex/agents": ".agents/codex/agents",
                ".claude/docs": ".agents/docs",
                ".claude/keybindings.json": ".agents/claude/keybindings.json",
                ".claude/settings.json": ".agents/claude/settings.json",
                ".claude/skills": ".agents/skills",
                ".claude/themes": ".agents/claude/themes",
                ".claude.tesla/docs": ".agents/docs",
                ".claude.tesla/keybindings.json": ".agents/claude/keybindings.json",
                ".claude.tesla/themes": ".agents/claude/themes",
                ".gemini/config/docs": ".agents/docs",
                ".gemini/config/skills": ".agents/skills",
            }
            for link_name, target_name in links.items():
                link = home / link_name
                self.assertTrue(link.is_symlink(), link_name)
                self.assertEqual(link.resolve(), (home / target_name).resolve())

    def test_paseo_config_merge_keeps_device_providers_and_claude_tesla_settings(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            config = home / ".paseo/config.json"
            config.parent.mkdir()
            config.write_text(json.dumps({"agents": {"providers": {
                "mine": {"extends": "claude"},
            }}}), encoding="utf-8")
            account = home / ".claude.tesla"
            account.mkdir()
            (account / "settings.json").write_text('{"from": "zerosub"}', encoding="utf-8")

            self.apply(home)

            merged = json.loads(config.read_text(encoding="utf-8"))
            self.assertIn("mine", merged["agents"]["providers"])
            self.assertEqual(
                (account / "settings.json").read_text(encoding="utf-8"),
                '{"from": "zerosub"}',
            )

    def test_repository_only_files_are_absent(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self.apply(home)

            for relative in ["README.md", "setup.ps1"]:
                self.assertFalse((home / relative).exists(), relative)

            windows_profiles = [
                home
                / "Documents/WindowsPowerShell/Microsoft.PowerShell_profile.ps1",
                home / "Documents/PowerShell/Microsoft.PowerShell_profile.ps1",
            ]
            shared_profile = home / ".config/powershell/shared-profile.ps1"
            if renders_windows_documents():
                self.assertTrue(shared_profile.is_file(), shared_profile)
                for profile in windows_profiles:
                    self.assertTrue(profile.is_file(), profile)
            else:
                self.assertFalse((home / "Documents").exists(), "Documents")
                self.assertFalse(shared_profile.exists(), shared_profile)

    def test_second_apply_preserves_codex_projects(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self.apply(home)
            config_path = home / ".codex/config.toml"
            with config_path.open("a", encoding="utf-8") as file:
                file.write(
                    '\n[projects."/device/second-project"]\n'
                    'trust_level = "trusted"\n'
                )

            self.apply(home)

            with config_path.open("rb") as file:
                config = tomllib.load(file)
            self.assertEqual(
                config["projects"]["/device/second-project"]["trust_level"],
                "trusted",
            )

if __name__ == "__main__":
    unittest.main()
