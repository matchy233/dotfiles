import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).absolute().parents[1]
CLEAN_PATH = "/usr/bin:/bin"
SYSTEMD_GENERATOR = Path(
    "/usr/lib/systemd/user-environment-generators/30-systemd-environment-d-generator"
)


@unittest.skipUnless(shutil.which("chezmoi"), "renders with the real chezmoi")
class MiseEnvironmentTest(unittest.TestCase):
    def render(
        self,
        source: str,
        *,
        live: str = "",
        os_name: str = "linux",
        release: str = "generic",
        os_id: str = "",
        role: str = "desktop",
    ) -> str:
        chezmoi_data: dict[str, object] = {
            "os": os_name,
            "kernel": {"osrelease": release},
        }
        if os_id:
            chezmoi_data["osRelease"] = {"id": os_id}
        data = json.dumps({"chezmoi": chezmoi_data, "role": role})
        result = subprocess.run(
            [
                "chezmoi",
                "--source",
                str(ROOT),
                "execute-template",
                "--override-data",
                data,
                "--file",
                "--with-stdin",
                str(ROOT / "home" / source),
            ],
            input=live,
            capture_output=True,
            encoding="utf-8",
            check=True,
        )
        return result.stdout

    def test_login_and_ssh_startup_files_keep_local_content_and_update_mise_block(self) -> None:
        existing_block = (
            "# >>> chezmoi mise >>>\n"
            'export OLD_MISE_SETTING="1"\n'
            "# <<< chezmoi mise <<<\n"
        )
        for source, live in (
            ("modify_dot_profile", 'export LOCAL_SETTING="profile"\n'),
            (
                "modify_dot_bashrc",
                f'{existing_block}case $- in *i*) ;; *) return;; esac\nexport LOCAL_SETTING="bash"',
            ),
        ):
            with self.subTest(source=source):
                modified = self.render(source, live=live)
                self.assertNotIn("OLD_MISE_SETTING", modified)
                self.assertIn('"$HOME/.local/share/mise/shims"', modified)
                self.assertTrue(modified.endswith('export LOCAL_SETTING="profile"\n' if "profile" in source else 'case $- in *i*) ;; *) return;; esac\nexport LOCAL_SETTING="bash"'))
                self.assertEqual(self.render(source, live=modified), modified)

    def test_noninteractive_zsh_gets_mise_on_unix_and_homebrew_on_darwin(self) -> None:
        linux = self.render("dot_zshenv.tmpl")
        wsl = self.render("dot_zshenv.tmpl", release="microsoft-standard-WSL2")
        darwin = self.render("dot_zshenv.tmpl", os_name="darwin")
        windows = self.render("dot_zshenv.tmpl", os_name="windows")

        self.assertEqual(linux.splitlines().count("export PYTHONUTF8=1"), 1)
        self.assertEqual(darwin.splitlines().count("export PYTHONUTF8=1"), 1)
        self.assertEqual(windows.splitlines().count("export PYTHONUTF8=1"), 1)
        self.assertIn('"$HOME/.local/share/mise/shims"', linux)
        self.assertIn('export PNPM_HOME="${PNPM_HOME:-${XDG_DATA_HOME:-$HOME/.local/share}/pnpm}"', linux)
        self.assertIn('"$PNPM_HOME/bin"', linux)
        self.assertEqual(linux, wsl)
        self.assertIn("/opt/homebrew/bin", darwin)
        self.assertIn('export HOMEBREW_PREFIX="/opt/homebrew"', darwin)
        self.assertIn("export HOMEBREW_NO_ANALYTICS=1", darwin)
        self.assertIn("export HOMEBREW_NO_ENV_HINTS=1", darwin)
        self.assertIn("export HOMEBREW_NO_GITHUB_API=1", darwin)
        self.assertIn("export HOMEBREW_CLEANUP_MAX_AGE_DAYS=30", darwin)
        self.assertIn('export PNPM_HOME="${PNPM_HOME:-$HOME/Library/pnpm}"', darwin)
        self.assertIn('"$PNPM_HOME/bin"', darwin)
        self.assertIn('"$HOME/.local/share/mise/shims"', darwin)
        self.assertNotIn("mise/shims", windows)
        self.assertNotIn("PNPM_HOME", windows)
        self.assertIn('export PATH="$HOME/.local/bin:$HOME/.pi/agent/bin:$PATH"', windows)

    @unittest.skipUnless(shutil.which("sh"), "runs a POSIX shell")
    def test_startup_exports_mise_shims_before_noninteractive_bashrc_returns(self) -> None:
        startup = self.render("modify_dot_bashrc", live="return\n")
        with tempfile.TemporaryDirectory() as directory:
            rc = Path(directory) / ".bashrc"
            rc.write_text(startup, encoding="utf-8")
            result = subprocess.run(
                [
                    "sh",
                    "-c",
                    'HOME=$1; PATH=$2; unset PNPM_HOME XDG_DATA_HOME PYTHONUTF8; . "$3"; . "$3"; printf "%s\\n%s\\n%s\\n" "$PYTHONUTF8" "$PNPM_HOME" "$PATH"',
                    "sh",
                    directory,
                    CLEAN_PATH,
                    str(rc),
                ],
                capture_output=True,
                encoding="utf-8",
                check=True,
            )
        self.assertEqual(
            result.stdout.splitlines(),
            [
                "1",
                f"{directory}/.local/share/pnpm",
                f"{directory}/.local/share/mise/shims:{directory}/.local/share/pnpm/bin:{CLEAN_PATH}",
            ],
        )

    @unittest.skipUnless(
        SYSTEMD_GENERATOR.is_file(), "runs the systemd environment generator"
    )
    def test_systemd_user_environment_exposes_mise_shims_and_preserves_path(self) -> None:
        source = ROOT / "home/dot_config/environment.d/zz-mise.conf"
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / "environment.d"
            config.mkdir()
            env = {
                **os.environ,
                "HOME": directory,
                "XDG_CONFIG_HOME": directory,
                "PATH": CLEAN_PATH,
            }
            baseline = subprocess.run(
                [SYSTEMD_GENERATOR],
                env=env,
                capture_output=True,
                encoding="utf-8",
                check=True,
            )
            baseline_path = next(
                (
                    line.removeprefix("PATH=")
                    for line in baseline.stdout.splitlines()
                    if line.startswith("PATH=")
                ),
                CLEAN_PATH,
            )
            shutil.copyfile(source, config / source.name)
            result = subprocess.run(
                [SYSTEMD_GENERATOR],
                env=env,
                capture_output=True,
                encoding="utf-8",
                check=True,
            )
        self.assertIn(
            f"PNPM_HOME={directory}/.local/share/pnpm",
            result.stdout.splitlines(),
        )
        self.assertIn(
            f"PATH={directory}/.local/share/mise/shims:{directory}/.local/share/pnpm/bin:{baseline_path}",
            result.stdout.splitlines(),
        )

    def test_darwin_package_installer_template_renders_valid_python(self) -> None:
        data = json.dumps({"chezmoi": {"os": "darwin", "homeDir": "/Users/someone"}, "role": "dev"})
        rendered = subprocess.run(
            [
                "chezmoi",
                "--source",
                str(ROOT),
                "execute-template",
                "--override-data",
                data,
                "--file",
                str(ROOT / "home/.chezmoiscripts/run_onchange_after_20-install-packages.py.tmpl"),
            ],
            capture_output=True,
            encoding="utf-8",
            check=True,
        ).stdout
        self.assertIn("install_darwin_packages", rendered)
        namespace = {"__name__": "__main__"}
        patched = rendered.replace("    install_darwin_packages(", "    (lambda *a: None)(")
        self.assertNotEqual(patched, rendered)
        exec(compile(patched, "20-install-packages.py", "exec"), namespace)
        self.assertIn("json", namespace)

    def test_nixos_skips_mise_shell_config_and_keeps_desktop_paseo_daemon(self) -> None:
        zshenv = self.render("dot_zshenv.tmpl", os_id="nixos")
        self.assertNotIn("mise/shims", zshenv)
        self.assertIn('export PNPM_HOME="${PNPM_HOME:-${XDG_DATA_HOME:-$HOME/.local/share}/pnpm}"', zshenv)
        self.assertIn('"$PNPM_HOME/bin"', zshenv)
        self.assertEqual(self.render(".chezmoitemplates/mise-native-linux", os_id="nixos"), "")

        ignored_desktop = self.render(".chezmoiignore", os_id="nixos", role="desktop")
        self.assertNotIn("!.config/mise\n", ignored_desktop)
        self.assertIn(".chezmoiscripts/22-mise-install.py", ignored_desktop)
        self.assertNotIn(".chezmoiscripts/96-install-default-python.py", ignored_desktop)
        self.assertNotIn(".chezmoiscripts/25-paseo-daemon.py", ignored_desktop)
        self.assertIn("!.config/systemd/user/paseo.service", ignored_desktop)

        ignored_dev = self.render(".chezmoiignore", os_id="nixos", role="dev")
        self.assertIn("!.config/systemd/user/paseo.service", ignored_dev)

        ub_tools = self.render(".chezmoiscripts/run_onchange_after_91-bootstrap-ub-tools.py.tmpl", os_id="nixos")
        self.assertIn('.nix-profile/bin', ub_tools)
        self.assertIn('PYTHON = "3.12"', ub_tools)
