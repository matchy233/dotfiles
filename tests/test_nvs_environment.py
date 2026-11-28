import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).absolute().parents[1]
CLEAN_PATH = "/usr/bin:/bin"
SYSTEMD_GENERATOR = Path(
    "/usr/lib/systemd/user-environment-generators/30-systemd-environment-d-generator"
)


@unittest.skipUnless(shutil.which("chezmoi"), "renders with the real chezmoi")
class NvsEnvironmentTest(unittest.TestCase):
    def render(self, source, *, live="", os_name="linux", release="generic"):
        data = json.dumps(
            {"chezmoi": {"os": os_name, "kernel": {"osrelease": release}}}
        )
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

    def test_login_and_ssh_startup_files_keep_local_content_and_add_one_block(self):
        for source, live in (
            ("modify_dot_profile", 'export LOCAL_SETTING="profile"\n'),
            (
                "modify_dot_bashrc",
                'case $- in *i*) ;; *) return;; esac\nexport LOCAL_SETTING="bash"',
            ),
        ):
            with self.subTest(source=source):
                modified = self.render(source, live=live)
                self.assertTrue(modified.endswith(live))
                self.assertIn('export NVS_HOME="$HOME/.nvs"', modified[: -len(live)])
                self.assertEqual(self.render(source, live=modified), modified)

    def test_noninteractive_zsh_gets_nvs_only_on_native_linux(self):
        linux = self.render("dot_zshenv.tmpl")
        windows = self.render("dot_zshenv.tmpl", os_name="windows")
        wsl = self.render("dot_zshenv.tmpl", release="microsoft-standard-WSL2")

        self.assertIn('export NVS_HOME="$HOME/.nvs"', linux)
        self.assertEqual(windows, wsl)
        self.assertNotIn("NVS_HOME", wsl)
        self.assertIn('export PATH="$HOME/.local/bin:$PATH"', wsl)

    @unittest.skipUnless(shutil.which("sh"), "runs a POSIX shell")
    def test_startup_exports_nvs_before_noninteractive_bashrc_returns(self):
        startup = self.render("modify_dot_bashrc", live="return\n")
        with tempfile.TemporaryDirectory() as directory:
            rc = Path(directory) / ".bashrc"
            rc.write_text(startup, encoding="utf-8")
            result = subprocess.run(
                [
                    "sh",
                    "-c",
                    'HOME=$1; PATH=$2; . "$3"; . "$3"; printf "%s\\n" "$NVS_HOME" "$PATH"',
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
            [f"{directory}/.nvs", f"{directory}/.nvs/default/bin:{CLEAN_PATH}"],
        )

    @unittest.skipUnless(
        SYSTEMD_GENERATOR.is_file(), "runs the systemd environment generator"
    )
    def test_systemd_user_environment_exposes_nvs_and_preserves_the_existing_path(self):
        source = ROOT / "home/dot_config/environment.d/zz-nvs.conf"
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
        self.assertIn(f"NVS_HOME={directory}/.nvs", result.stdout.splitlines())
        self.assertIn(
            f"PATH={directory}/.nvs/default/bin:{baseline_path}",
            result.stdout.splitlines(),
        )
