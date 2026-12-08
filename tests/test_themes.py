import json
from pathlib import Path
import re
import shutil
import subprocess
import tomllib
import unittest
import xml.etree.ElementTree as ET


ROOT = Path(__file__).absolute().parents[1]
ANSI_KEYS = [
    "black", "red", "green", "yellow", "blue", "purple", "cyan", "white",
    "brightBlack", "brightRed", "brightGreen", "brightYellow", "brightBlue", "brightPurple", "brightCyan", "brightWhite",
]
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


def _luminance(color: str) -> float:
    raw = color.lstrip("#")
    channels = [int(raw[i : i + 2], 16) / 255.0 for i in (0, 2, 4)]
    linear = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def contrast_ratio(a: str, b: str) -> float:
    la, lb = _luminance(a), _luminance(b)
    return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)


def xterm256_hex(index: int, ansi16: list[str]) -> str:
    if 0 <= index < 16:
        return ansi16[index]
    if 16 <= index <= 231:
        n = index - 16
        b, n = n % 6, n // 6
        g, r = n % 6, n // 6
        steps = (0, 95, 135, 175, 215, 255)
        return f"#{steps[r]:02x}{steps[g]:02x}{steps[b]:02x}"
    gray = 8 + (index - 232) * 10
    return f"#{gray:02x}{gray:02x}{gray:02x}"


def resolve_style_colors(spec: str, ansi16: list[str], default_fg: str, default_bg: str) -> tuple[str, str]:
    fg, bg = default_fg, default_bg
    for token in (part.strip() for part in spec.split(",") if part.strip()):
        if token in ("none", "bold", "underline", "standout", "italic", "reverse"):
            continue
        is_bg = token.startswith("bg:") or token.startswith("bg=")
        val = token[3:] if is_bg else (token[3:] if token.startswith("fg=") else token)
        if val.startswith("#"):
            resolved = val
        elif val.isdigit():
            resolved = xterm256_hex(int(val), ansi16)
        else:
            continue
        if is_bg:
            bg = resolved
        else:
            fg = resolved
    return fg, bg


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
        terminal = json.loads((ROOT / "home/.chezmoidata/terminal.json").read_text(encoding="utf-8"))
        expected = {"light": 'ZSH_AUTOSUGGEST_HIGHLIGHT_STYLE="fg=#8f8070"', "dark": 'ZSH_AUTOSUGGEST_HIGHLIGHT_STYLE="fg=#9f86bd"'}
        for mode, line in expected.items():
            scheme = terminal["terminalSchemes"]["defaults"][mode]
            ansi16 = [scheme[k] for k in ANSI_KEYS]
            data = json.dumps({"themeMode": mode, "chezmoi": {"os": "linux"}})
            rendered = execute_template("--override-data", data, "--file", str(ROOT / "home/dot_config/zsh/theme.zsh.tmpl"))
            self.assertIn(line, rendered)
            for match in re.finditer(r'(?:ZSH_AUTOSUGGEST_HIGHLIGHT_STYLE|HSMW_HIGHLIGHT_STYLES\[[^\]]+\])="([^"]+)"', rendered):
                fg, bg = resolve_style_colors(match.group(1), ansi16, scheme["foreground"], scheme["background"])
                self.assertGreaterEqual(contrast_ratio(fg, bg), 2.5, match.group(0))
            sug_hex = line.split("fg=")[1].rstrip('"')
            self.assertGreaterEqual(contrast_ratio(sug_hex, scheme["foreground"]), 2.5)

    def test_light_terminal_and_fsh_overlay_meet_contrast_floor(self) -> None:
        terminal = json.loads((ROOT / "home/.chezmoidata/terminal.json").read_text(encoding="utf-8"))
        light = terminal["terminalSchemes"]["defaults"]["light"]
        ansi16 = [light[k] for k in ANSI_KEYS]
        for key in ANSI_KEYS:
            self.assertGreaterEqual(contrast_ratio(light[key], light["background"]), 2.5, key)
        self.assertGreaterEqual(contrast_ratio(light["brightBlack"], light["foreground"]), 2.5)

        overlay = execute_template(
            "--override-data",
            json.dumps({"themeMode": "light", "chezmoi": {"os": "linux"}}),
            "--file",
            str(ROOT / "home/dot_config/fsh/overlay.ini.tmpl"),
        )
        for line in overlay.splitlines():
            line = line.split(";", 1)[0].strip()
            if "=" not in line:
                continue
            key, spec = (part.strip() for part in line.split("=", 1))
            fg, bg = resolve_style_colors(spec, ansi16, light["foreground"], light["background"])
            self.assertGreaterEqual(contrast_ratio(fg, bg), 2.5, f"{key} = {spec}")

    def test_choosing_the_pi_theme_keeps_local_settings(self) -> None:
        script = ROOT / "home/private_dot_pi/private_agent/modify_private_settings.json"

        merged = json.loads(
            execute_template("--file", "--with-stdin", str(script), stdin='{"defaultModel": "deepseek-v4-pro"}\n')
        )

        self.assertEqual((merged["theme"], merged["defaultModel"]), ("chezmoi", "deepseek-v4-pro"))


if __name__ == "__main__":
    unittest.main()
