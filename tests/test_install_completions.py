import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from tests.script_loading import load_script


ROOT = Path(__file__).absolute().parents[1]
TEMPLATE = ROOT / "home/.chezmoitemplates/install-completions.py"
SCRIPT = ROOT / "home/.chezmoiscripts/run_after_97-install-completions.py.tmpl"


class InstallCompletionsTest(unittest.TestCase):
    def test_generates_zsh_completions_on_unix_and_caches_unchanged_binaries(self) -> None:
        module = load_script(TEMPLATE)
        calls: list[list[str]] = []

        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            mise_bin = home / ".local/bin/mise"
            mise_bin.parent.mkdir(parents=True)
            mise_bin.write_text("#!/bin/sh\n", encoding="utf-8")

            shim_dir = home / ".local/share/mise/shims"
            shim_dir.mkdir(parents=True)
            codex_shim = shim_dir / "codex"
            codex_shim.write_text("#!/bin/sh\n", encoding="utf-8")

            found = {"mise": str(mise_bin), "codex": str(codex_shim)}

            def fake_run(command, **kwargs):
                calls.append(list(command))
                tool = Path(command[0]).name
                return subprocess.CompletedProcess(command, 0, stdout=f"#compdef {tool}\n_{tool}() {{}}\n", stderr="")

            with (
                mock.patch.object(module.shutil, "which", side_effect=lambda name, path=None: found.get(name)),
                mock.patch.object(module.subprocess, "run", side_effect=fake_run),
            ):
                rc1 = module.install_completions(home, platform_name="darwin")
                self.assertEqual(rc1, 0)
                first_calls = len(calls)
                self.assertEqual(first_calls, 2)

                mise_comp = home / ".local/share/zsh/site-functions/_mise"
                codex_comp = home / ".local/share/zsh/site-functions/_codex"
                self.assertEqual(mise_comp.read_text(encoding="utf-8"), "#compdef mise\n_mise() {}\n")
                self.assertEqual(codex_comp.read_text(encoding="utf-8"), "#compdef codex\n_codex() {}\n")

                # Second run: non-shim binary is skipped via stamp; shim re-runs but leaves unchanged mtime untouched.
                mise_mtime = mise_comp.stat().st_mtime_ns
                codex_mtime = codex_comp.stat().st_mtime_ns
                stamp_mtime = (home / ".cache/chezmoi-completions.json").stat().st_mtime_ns
                rc2 = module.install_completions(home, platform_name="darwin")
                self.assertEqual(rc2, 0)
                self.assertEqual(len(calls), first_calls + 1)
                self.assertEqual(Path(calls[-1][0]).name, "codex")
                self.assertEqual(mise_comp.stat().st_mtime_ns, mise_mtime)
                self.assertEqual(codex_comp.stat().st_mtime_ns, codex_mtime)
                self.assertEqual((home / ".cache/chezmoi-completions.json").stat().st_mtime_ns, stamp_mtime)

    def test_generates_powershell_completions_on_windows_and_skips_zsh_only_tools(self) -> None:
        module = load_script(TEMPLATE)
        calls: list[list[str]] = []

        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            scoop = home / "scoop/shims"
            scoop.mkdir(parents=True)
            rustup = scoop / "rustup.exe"
            pnpm = scoop / "pnpm.exe"
            rustup.write_text("exe", encoding="utf-8")
            pnpm.write_text("exe", encoding="utf-8")

            found = {"rustup": str(rustup), "pnpm": str(pnpm)}

            def fake_run(command, **kwargs):
                calls.append(list(command))
                self.assertTrue(kwargs.get("capture_output"))
                self.assertTrue(kwargs.get("text"))
                self.assertFalse(kwargs.get("check", True))
                name = Path(command[0]).stem
                return subprocess.CompletedProcess(command, 0, stdout=f"# {name} completer\n", stderr="")

            with (
                mock.patch.object(module.shutil, "which", side_effect=lambda name, path=None: found.get(name)),
                mock.patch.object(module.subprocess, "run", side_effect=fake_run),
            ):
                rc = module.install_completions(home, platform_name="win32")
                self.assertEqual(rc, 0)

            comp_dir = home / ".local/share/powershell/Completions"
            self.assertTrue((comp_dir / "rustup.ps1").is_file())
            self.assertTrue((comp_dir / "pnpm.ps1").is_file())
            # cargo has no PowerShell completion in rustup; must not create cargo.ps1
            self.assertFalse((comp_dir / "cargo.ps1").exists())
            self.assertIn([str(pnpm), "completion", "pwsh"], calls)

    def test_caches_scoop_and_mise_shims_until_underlying_target_changes(self) -> None:
        module = load_script(TEMPLATE)
        calls: list[list[str]] = []

        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            # Scoop shim backed by a .shim file pointing at the real binary
            scoop_app_v1 = home / "scoop/apps/gh/1.0/gh.exe"
            scoop_app_v2 = home / "scoop/apps/gh/2.0/gh.exe"
            scoop_app_v1.parent.mkdir(parents=True)
            scoop_app_v2.parent.mkdir(parents=True)
            scoop_app_v1.write_text("v1", encoding="utf-8")
            scoop_app_v2.write_text("v2-longer", encoding="utf-8")
            scoop_shims = home / "scoop/shims"
            scoop_shims.mkdir(parents=True)
            gh_shim = scoop_shims / "gh.exe"
            gh_shim.write_text("shim", encoding="utf-8")
            (scoop_shims / "gh.shim").write_text(f'path = "{scoop_app_v1}"\n', encoding="utf-8")

            # mise shim backed by ../installs/<tool>/global (with rg -> ripgrep mapping)
            mise_root = home / "AppData/Local/mise"
            mise_shims = mise_root / "shims"
            mise_shims.mkdir(parents=True)
            rg_shim = mise_shims / "rg.exe"
            rg_shim.write_text("shim", encoding="utf-8")
            rg_global = mise_root / "installs/ripgrep/global"
            rg_global.mkdir(parents=True)

            found = {"gh": str(gh_shim), "rg": str(rg_shim)}

            def fake_run(command, **kwargs):
                calls.append(list(command))
                return subprocess.CompletedProcess(command, 0, stdout=f"# {Path(command[0]).stem}\n", stderr="")

            with (
                mock.patch.object(module.shutil, "which", side_effect=lambda name, path=None: found.get(name)),
                mock.patch.object(module.subprocess, "run", side_effect=fake_run),
            ):
                self.assertEqual(module.install_completions(home, platform_name="win32"), 0)
                self.assertEqual(len(calls), 2)

                # Unchanged scoop .shim target and mise global dir: zero invocations on second run.
                self.assertEqual(module.install_completions(home, platform_name="win32"), 0)
                self.assertEqual(len(calls), 2)

                # Upgrading gh via Scoop updates gh.shim to point at v2: only gh regenerates.
                (scoop_shims / "gh.shim").write_text(f'path = "{scoop_app_v2}"\n', encoding="utf-8")
                self.assertEqual(module.install_completions(home, platform_name="win32"), 0)
                self.assertEqual(len(calls), 3)
                self.assertEqual(Path(calls[-1][0]).stem, "gh")

    def test_failed_or_empty_completion_does_not_overwrite_or_abort(self) -> None:
        module = load_script(TEMPLATE)

        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            exe = home / ".local/bin/mise"
            exe.parent.mkdir(parents=True)
            exe.write_text("#!/bin/sh\n", encoding="utf-8")
            existing = home / ".local/share/zsh/site-functions/_mise"
            existing.parent.mkdir(parents=True)
            existing.write_text("#compdef mise\n# existing\n", encoding="utf-8")

            def fail_run(command, **kwargs):
                # Cover both non-zero exit and zero exit with whitespace-only output.
                if Path(command[0]).name == "uv":
                    return subprocess.CompletedProcess(command, 0, stdout="   \n", stderr="")
                return subprocess.CompletedProcess(command, 1, stdout="", stderr="boom")

            uv_exe = home / ".local/bin/uv"
            uv_exe.write_text("#!/bin/sh\n", encoding="utf-8")
            with (
                mock.patch.object(
                    module.shutil,
                    "which",
                    side_effect=lambda name, path=None: str(exe) if name == "mise" else (str(uv_exe) if name == "uv" else None),
                ),
                mock.patch.object(module.subprocess, "run", side_effect=fail_run),
            ):
                rc = module.install_completions(home, platform_name="linux")
                self.assertEqual(rc, 0)
            self.assertEqual(existing.read_text(encoding="utf-8"), "#compdef mise\n# existing\n")
            self.assertFalse((home / ".local/share/zsh/site-functions/_uv").exists())
            self.assertFalse((home / ".cache/chezmoi-completions.json").exists())

    def test_search_path_includes_platform_package_dirs_and_excludes_wsl_mnt(self) -> None:
        module = load_script(TEMPLATE)
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            with mock.patch.dict(module.os.environ, {"PATH": "/mnt/c/Windows/System32:/usr/local/bin:/usr/bin"}, clear=True):
                linux_dirs = module._search_path(home, "linux").split(":")
                self.assertNotIn("/mnt/c/Windows/System32", linux_dirs)
                self.assertIn("/usr/local/bin", linux_dirs)
                self.assertLess(linux_dirs.index(str(home / ".local/share/mise/shims")), linux_dirs.index(str(home / ".local/bin")))

                darwin_dirs = module._search_path(home, "darwin").split(":")
                self.assertIn("/opt/zerobrew/bin", darwin_dirs)
                self.assertIn("/Applications/Tailscale.app/Contents/MacOS", darwin_dirs)
                self.assertLess(darwin_dirs.index(str(home / ".local/share/mise/shims")), darwin_dirs.index(str(home / ".local/bin")))

            with mock.patch.dict(module.os.environ, {"PATH": r"C:\Windows\System32", "LOCALAPPDATA": r"C:\Users\u\AppData\Local", "ProgramFiles": r"C:\Program Files"}, clear=True):
                win_dirs = module._search_path(home, "win32").split(";")
                self.assertIn(str(home / "scoop/shims"), win_dirs)
                self.assertIn(str(Path(r"C:\Users\u\AppData\Local") / "mise/shims"), win_dirs)
                self.assertLess(win_dirs.index(str(Path(r"C:\Users\u\AppData\Local") / "mise/shims")), win_dirs.index(str(home / ".local/bin")))
                self.assertLess(win_dirs.index(str(Path(r"C:\Users\u\AppData\Local") / "mise/shims")), win_dirs.index(str(home / "scoop/shims")))
                self.assertIn(str(Path(r"C:\Program Files") / "Tailscale"), win_dirs)

    @unittest.skipUnless(shutil.which("chezmoi"), "renders with the real chezmoi")
    def test_chezmoi_wrapper_renders_cleanly_and_profiles_wire_completions(self) -> None:
        rendered = subprocess.run(
            ["chezmoi", "--source", str(ROOT), "execute-template", "--file", str(SCRIPT)],
            capture_output=True, encoding="utf-8", check=True,
        ).stdout
        compile(rendered, str(SCRIPT), "exec")
        self.assertIn("install_completions", rendered)

        zshrc = (ROOT / "home/dot_zshrc").read_text(encoding="utf-8")
        self.assertIn("zsh/site-functions", zshrc)
        self.assertIn("mise completion zsh", zshrc)

        ps_profile = (ROOT / "home/dot_config/powershell/shared-profile.ps1").read_text(encoding="utf-8")
        self.assertIn("Completions", ps_profile)


if __name__ == "__main__":
    unittest.main()
