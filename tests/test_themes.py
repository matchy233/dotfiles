import json
from pathlib import Path
import re
import shutil
import subprocess
import tomllib
import unittest


ROOT = Path(__file__).absolute().parents[1]
HEX_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")
REQUIRED_ROLES = (
    "bg",
    "fg",
    "accent",
    "accent2",
    "danger",
    "warn",
    "subtle",
    "muted",
    "faint",
    "selection",
)


@unittest.skipUnless(shutil.which("chezmoi"), "renders with the real chezmoi")
class UnifiedThemeTest(unittest.TestCase):
    def render(self, source: str, *, mode: str = "light", os_name: str = "linux") -> str:
        data = json.dumps({"windowsTheme": mode, "chezmoi": {"os": os_name}})
        return subprocess.run(
            [
                "chezmoi",
                "--source",
                str(ROOT),
                "execute-template",
                "--override-data",
                data,
                "--file",
                str(ROOT / "home" / source),
            ],
            capture_output=True,
            encoding="utf-8",
            check=True,
        ).stdout

    def test_themes_data_defines_valid_light_and_dark_palettes(self) -> None:
        raw = subprocess.run(
            [
                "chezmoi",
                "--source",
                str(ROOT),
                "execute-template",
                "{{ .themes | toJson }}",
            ],
            capture_output=True,
            encoding="utf-8",
            check=True,
        ).stdout
        themes = json.loads(raw)
        for mode in ("light", "dark"):
            self.assertIn(mode, themes)
            palette = themes[mode]["palette"]
            for role in REQUIRED_ROLES:
                self.assertIn(role, palette)
                self.assertRegex(palette[role], HEX_COLOR, f"{mode}.{role}")

    def test_starship_renders_valid_toml_for_light_and_dark(self) -> None:
        for mode in ("light", "dark"):
            rendered = self.render("dot_config/starship.toml.tmpl", mode=mode)
            parsed = tomllib.loads(rendered)
            self.assertEqual(parsed["palette"], mode)
            self.assertIn("light", parsed["palettes"])
            self.assertIn("dark", parsed["palettes"])

    def test_fsh_zsh_tmux_lazygit_and_ps_reflect_active_mode(self) -> None:
        light_fsh = self.render("dot_config/fsh/overlay.ini.tmpl", mode="light")
        dark_fsh = self.render("dot_config/fsh/overlay.ini.tmpl", mode="dark")
        self.assertIn("path = #", light_fsh)
        self.assertNotEqual(light_fsh, dark_fsh)

        light_zsh = self.render("dot_config/zsh/theme.zsh.tmpl", mode="light")
        dark_zsh = self.render("dot_config/zsh/theme.zsh.tmpl", mode="dark")
        self.assertIn("FZF_DEFAULT_OPTS=", light_zsh)
        self.assertIn("HSMW_HIGHLIGHT_STYLES[path]=", light_zsh)
        self.assertNotEqual(light_zsh, dark_zsh)

        light_tmux = self.render("dot_config/tmux/tmux.conf.tmpl", mode="light")
        dark_tmux = self.render("dot_config/tmux/tmux.conf.tmpl", mode="dark")
        self.assertIn("status-style", light_tmux)
        self.assertNotEqual(light_tmux, dark_tmux)

        light_lg = self.render("dot_config/lazygit/config.yml.tmpl", mode="light")
        dark_lg = self.render("dot_config/lazygit/config.yml.tmpl", mode="dark")
        self.assertIn("activeBorderColor:", light_lg)
        self.assertNotEqual(light_lg, dark_lg)

        light_ps = self.render("dot_config/powershell/theme.ps1.tmpl", mode="light", os_name="windows")
        dark_ps = self.render("dot_config/powershell/theme.ps1.tmpl", mode="dark", os_name="windows")
        self.assertIn("Set-PSReadLineOption", light_ps)
        self.assertIn("FZF_DEFAULT_OPTS", light_ps)
        self.assertNotEqual(light_ps, dark_ps)

        if pwsh := shutil.which("pwsh"):
            subprocess.run(
                [
                    pwsh,
                    "-NoProfile",
                    "-NonInteractive",
                    "-Command",
                    "$e=$null; [void][System.Management.Automation.Language.Parser]::ParseInput($input, [ref]$null, [ref]$e); exit [int]($e.Count -gt 0)",
                ],
                input=light_ps,
                text=True,
                check=True,
            )


if __name__ == "__main__":
    unittest.main()
