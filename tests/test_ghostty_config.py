import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).absolute().parents[1]
GHOSTTY = Path("/Applications/Ghostty.app/Contents/MacOS/ghostty")
TERMINAL_DATA = json.loads(
    (ROOT / "home/.chezmoidata/terminal.json").read_text(encoding="utf-8")
)
ANSI_KEYS = [
    "black",
    "red",
    "green",
    "yellow",
    "blue",
    "purple",
    "cyan",
    "white",
    "brightBlack",
    "brightRed",
    "brightGreen",
    "brightYellow",
    "brightBlue",
    "brightPurple",
    "brightCyan",
    "brightWhite",
]


def managed_paths(os_name: str, role: str) -> set[str]:
    override = json.dumps({"chezmoi": {"os": os_name}, "role": role})
    output = subprocess.run(
        [
            "chezmoi",
            "--source",
            str(ROOT),
            "--override-data",
            override,
            "managed",
            "--path-style=relative",
        ],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    return set(output.splitlines())


def render_template(relative: str, os_name: str, role: str) -> str:
    override = json.dumps({"chezmoi": {"os": os_name}, "role": role})
    return subprocess.run(
        [
            "chezmoi",
            "--source",
            str(ROOT),
            "--override-data",
            override,
            "execute-template",
            "--file",
            str(ROOT / "home" / relative),
        ],
        check=True,
        capture_output=True,
        text=True,
    ).stdout


@unittest.skipUnless(shutil.which("chezmoi"), "renders with the real chezmoi")
class GhosttyConfigTest(unittest.TestCase):
    def test_darwin_desktop_manages_and_renders_ghostty_config(self) -> None:
        managed = managed_paths("darwin", "desktop")
        expected = {
            ".config/ghostty/config",
            ".config/ghostty/themes/chezmoi-light",
            ".config/ghostty/themes/chezmoi-dark",
        }
        self.assertTrue(expected.issubset(managed), expected - managed)

        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            ghostty_dir = home / ".config/ghostty"
            (ghostty_dir / "themes").mkdir(parents=True)

            config_text = render_template(
                "dot_config/ghostty/config.tmpl", "darwin", "desktop"
            )
            (ghostty_dir / "config").write_text(config_text, encoding="utf-8")

            self.assertIn("theme = light:chezmoi-light,dark:chezmoi-dark", config_text)
            self.assertIn("font-family = Xiaolai Mono Nerd Font", config_text)
            self.assertIn("background-opacity = 0.70", config_text)
            self.assertIn("background-blur = macos-glass-regular", config_text)
            self.assertIn("copy-on-select = clipboard", config_text)
            self.assertIn("keybind = shift+enter=text:\\x1b\\r", config_text)
            self.assertIn("keybind = alt+shift+z=toggle_split_zoom", config_text)
            self.assertIn(
                "keybind = global:ctrl+cmd+grave_accent=toggle_quick_terminal",
                config_text,
            )

            for mode in ("light", "dark"):
                scheme = TERMINAL_DATA["terminalSchemes"]["defaults"][mode]
                theme_text = render_template(
                    f"dot_config/ghostty/themes/chezmoi-{mode}.tmpl",
                    "darwin",
                    "desktop",
                )
                (ghostty_dir / "themes" / f"chezmoi-{mode}").write_text(
                    theme_text, encoding="utf-8"
                )
                for index, key in enumerate(ANSI_KEYS):
                    self.assertIn(f"palette = {index}={scheme[key]}", theme_text)
                self.assertIn(f"background = {scheme['background']}", theme_text)
                self.assertIn(f"foreground = {scheme['foreground']}", theme_text)
                self.assertIn(f"cursor-color = {scheme['cursorColor']}", theme_text)
                self.assertIn(
                    f"selection-background = {scheme['selectionBackground']}",
                    theme_text,
                )

            if GHOSTTY.is_file():
                env = os.environ | {"XDG_CONFIG_HOME": str(home / ".config")}
                subprocess.run(
                    [
                        str(GHOSTTY),
                        "+validate-config",
                        f"--config-file={ghostty_dir / 'config'}",
                    ],
                    env=env,
                    check=True,
                    capture_output=True,
                    text=True,
                )

    def test_non_desktop_or_linux_skips_ghostty_config(self) -> None:
        for os_name, role in [("linux", "desktop"), ("darwin", "server")]:
            with self.subTest(os_name=os_name, role=role):
                managed = managed_paths(os_name, role)
                self.assertNotIn(".config/ghostty/config", managed)


if __name__ == "__main__":
    unittest.main()
