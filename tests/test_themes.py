import json
from pathlib import Path
import shutil
import subprocess
import tomllib
import unittest
import xml.etree.ElementTree as ET


ROOT = Path(__file__).absolute().parents[1]
PARSE_POWERSHELL = (
    "$e=$null; [void][System.Management.Automation.Language.Parser]::ParseInput($input, [ref]$null, [ref]$e); "
    "exit [int]($e.Count -gt 0)"
)
THEMED = {
    "dot_config/starship.toml.tmpl": tomllib.loads,
    "dot_config/fsh/overlay.ini.tmpl": None,
    "dot_config/zsh/theme.zsh.tmpl": None,
    "dot_config/tmux/tmux.conf.tmpl": None,
    "dot_config/lazygit/config.yml.tmpl": None,
    "dot_config/powershell/theme.ps1.tmpl": None,
    "dot_codex/themes/chezmoi.tmTheme.tmpl": ET.fromstring,
    "dot_agents/claude/themes/chezmoi.json.tmpl": json.loads,
    "private_dot_pi/private_agent/themes/chezmoi.json.tmpl": json.loads,
}


def execute_template(*arguments: str, stdin: str | None = None) -> str:
    return subprocess.run(
        ["chezmoi", "--source", str(ROOT), "execute-template", *arguments],
        input=stdin,
        capture_output=True,
        encoding="utf-8",
        check=True,
    ).stdout


@unittest.skipUnless(shutil.which("chezmoi"), "renders with the real chezmoi")
class ThemeTest(unittest.TestCase):
    def test_every_themed_file_renders_and_parses_in_light_and_dark(self) -> None:
        for source, parse in THEMED.items():
            with self.subTest(source):
                rendered = {}
                for mode in ("light", "dark"):
                    os_name = "windows" if source.endswith(".ps1.tmpl") else "linux"
                    data = json.dumps({"themeMode": mode, "chezmoi": {"os": os_name}})
                    rendered[mode] = execute_template("--override-data", data, "--file", str(ROOT / "home" / source))
                    if parse:
                        parse(rendered[mode])
                self.assertNotEqual(rendered["light"], rendered["dark"])
                if source.endswith(".ps1.tmpl") and (pwsh := shutil.which("pwsh")):
                    subprocess.run(
                        [pwsh, "-NoProfile", "-NonInteractive", "-Command", PARSE_POWERSHELL],
                        input=rendered["light"],
                        text=True,
                        check=True,
                    )

    def test_zsh_autosuggest_uses_muted_theme_color(self) -> None:
        expected = {"light": 'ZSH_AUTOSUGGEST_HIGHLIGHT_STYLE="fg=#8f8070"', "dark": 'ZSH_AUTOSUGGEST_HIGHLIGHT_STYLE="fg=#9f86bd"'}
        for mode, line in expected.items():
            data = json.dumps({"themeMode": mode, "chezmoi": {"os": "linux"}})
            rendered = execute_template("--override-data", data, "--file", str(ROOT / "home/dot_config/zsh/theme.zsh.tmpl"))
            self.assertIn(line, rendered)

    def test_choosing_the_pi_theme_keeps_local_settings(self) -> None:
        script = ROOT / "home/private_dot_pi/private_agent/modify_private_settings.json"

        merged = json.loads(
            execute_template("--file", "--with-stdin", str(script), stdin='{"defaultModel": "deepseek-v4-pro"}\n')
        )

        self.assertEqual((merged["theme"], merged["defaultModel"]), ("chezmoi", "deepseek-v4-pro"))


if __name__ == "__main__":
    unittest.main()
