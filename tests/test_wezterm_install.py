import hashlib
import json
import os
import plistlib
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.script_loading import load_script

ROOT = Path(__file__).absolute().parents[1]


def render(name, os_name, arch, role="desktop"):
    data = {"chezmoi": {"os": os_name, "arch": arch}, "role": role}
    path = (
        ROOT
        / "home/.chezmoiscripts"
        / f"run_after_{name}-wezterm.{'ps1' if name == 'windows' else 'py'}.tmpl"
    )
    return subprocess.check_output(
        [
            "chezmoi",
            "--source",
            str(ROOT),
            "execute-template",
            "--override-data",
            json.dumps(data),
            "--file",
            str(path),
        ],
        text=True,
    )


class WindowsWezTermTest(unittest.TestCase):
    def test_only_x64_windows_desktops_install_the_release(self):
        script = render("windows", "windows", "amd64")
        self.assertIn("WezTerm-Windows-x64", script)
        self.assertIn("Get-FileHash", script)
        for os_name, arch, role in (
            ("windows", "arm64", "desktop"),
            ("windows", "amd64", "dev"),
            ("windows", "amd64", "server"),
            ("linux", "amd64", "desktop"),
            ("darwin", "arm64", "desktop"),
        ):
            with self.subTest(platform=(os_name, arch, role)):
                self.assertFalse(render("windows", os_name, arch, role).strip())


class MacWezTermTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.mac = load_script(ROOT / "home/.chezmoitemplates/install-macos-wezterm.py")
        self.mac.PREFIX = self.root
        self.mac.APP = self.root / "WezTerm.app"
        self.tap = self.root / "Library/Taps/matchy233/homebrew-local"
        self.recipe = self.tap / "Casks/wezterm-fork.rb"
        self.receipt = (
            self.root / "Caskroom/wezterm-fork/.metadata/INSTALL_RECEIPT.json"
        )
        self.gui = self.mac.APP / "Contents/MacOS/wezterm-gui"
        self.mac.build = mock.Mock(side_effect=self.build)
        self.mac.package = mock.Mock(return_value="new cask")
        self.mac.brew = mock.Mock(side_effect=self.brew)
        self.enterContext(mock.patch.dict(os.environ))
        self.enterContext(mock.patch.object(self.mac, "running", return_value=False))

    def build(self, work):
        app = work / "WezTerm.app"
        binary = app / "Contents/MacOS/wezterm-gui"
        binary.parent.mkdir(parents=True)
        binary.write_text("new")
        return app

    def brew(self, command, *args):
        if command == "uninstall":
            self.assertEqual(self.recipe.read_text(), "old cask")
            shutil.rmtree(self.mac.APP)
            self.receipt.unlink()
        if command == "install":
            self.assertIn("--adopt", args)
            self.assertTrue(self.gui.is_file())
            self.record(self.mac.VERSION if self.gui.read_text() == "new" else "old")

    def record(self, version):
        self.receipt.parent.mkdir(parents=True, exist_ok=True)
        self.receipt.write_text(
            json.dumps({"source": {"tap": self.mac.TAP, "version": version}})
        )

    def previous_install(self):
        self.record("old")
        self.gui.parent.mkdir(parents=True)
        self.gui.write_text("old")
        self.recipe.parent.mkdir(parents=True)
        self.recipe.write_text("old cask")

    def test_only_apple_silicon_desktops_build_the_fork(self):
        script = render("macos", "darwin", "arm64")
        compile(script, "macos-wezterm.py", "exec")
        self.assertIn(self.mac.REVISION, script)
        for os_name, arch, role in (
            ("darwin", "amd64", "desktop"),
            ("darwin", "arm64", "dev"),
            ("darwin", "arm64", "server"),
            ("linux", "arm64", "desktop"),
            ("windows", "arm64", "desktop"),
        ):
            with self.subTest(platform=(os_name, arch, role)):
                self.assertFalse(render("macos", os_name, arch, role).strip())

    def test_adopt_once(self):
        self.mac.main()
        self.assertEqual(self.gui.read_text(), "new")
        self.assertEqual(self.recipe.read_text(), "new cask")
        self.mac.brew.assert_called_with("install", "--cask", "--adopt", self.mac.CASK)
        self.mac.brew.reset_mock()
        self.mac.main()
        self.mac.build.assert_called_once()
        self.mac.brew.assert_not_called()

    def test_unmanaged_app_untouched(self):
        self.mac.APP.mkdir()
        self.mac.main()
        self.mac.build.assert_not_called()
        self.mac.brew.assert_not_called()

    def test_upgrade(self):
        self.previous_install()
        self.mac.main()
        self.assertEqual(self.gui.read_text(), "new")
        self.assertEqual(self.recipe.read_text(), "new cask")

    def test_running_app_survives_upgrade(self):
        self.previous_install()
        self.mac.running.return_value = True
        with self.assertRaisesRegex(RuntimeError, "Close WezTerm"):
            self.mac.main()
        self.assertEqual(self.gui.read_text(), "old")
        self.assertEqual(self.recipe.read_text(), "old cask")

    def test_failed_adoption_restores_previous_app_and_recipe(self):
        def fail_new(command, *args):
            if command == "install" and self.gui.read_text() == "new":
                raise RuntimeError("adoption failed")
            self.brew(command, *args)

        self.previous_install()
        self.mac.brew.side_effect = fail_new
        with self.assertRaisesRegex(RuntimeError, "adoption failed"):
            self.mac.main()
        self.assertEqual(self.gui.read_text(), "old")
        self.assertEqual(self.recipe.read_text(), "old cask")
        self.assertEqual(
            json.loads(self.receipt.read_text())["source"]["version"], "old"
        )

    def test_failed_fetch_keeps_old_installation(self):
        def fail_fetch(command, *args):
            if command == "fetch":
                raise RuntimeError("checksum failure")
            self.brew(command, *args)

        self.previous_install()
        self.mac.brew.side_effect = fail_fetch
        with self.assertRaisesRegex(RuntimeError, "checksum failure"):
            self.mac.main()
        self.assertEqual(self.recipe.read_text(), "old cask")
        self.assertEqual(self.gui.read_text(), "old")

    def test_other_tap_and_stale_receipt_cannot_claim_an_app(self):
        self.record("old")
        with self.assertRaisesRegex(RuntimeError, "Missing WezTerm"):
            self.mac.main()
        self.receipt.write_text(json.dumps({"source": {"tap": "another/local"}}))
        self.mac.APP.mkdir()
        self.mac.main()
        self.mac.build.assert_not_called()
        self.mac.brew.assert_not_called()

    def test_missing_previous_recipe_stops_upgrade(self):
        self.previous_install()
        self.recipe.unlink()
        with self.assertRaisesRegex(RuntimeError, "previous local cask"):
            self.mac.main()
        self.mac.brew.assert_not_called()
        self.assertEqual(self.gui.read_text(), "old")

    def test_app_opened_during_build_blocks_upgrade(self):
        self.previous_install()
        self.mac.running.side_effect = [False, True]
        with self.assertRaisesRegex(RuntimeError, "Close WezTerm"):
            self.mac.main()
        self.assertEqual(self.gui.read_text(), "old")
        self.assertEqual(self.recipe.read_text(), "old cask")

    def test_failed_first_install_does_not_restore_a_nonexistent_backup(self):
        def fail_install(command, *args):
            if command == "install":
                raise RuntimeError("install failed")

        self.mac.brew.side_effect = fail_install
        with self.assertRaisesRegex(RuntimeError, "install failed"):
            self.mac.main()
        self.assertFalse(self.mac.APP.exists())

    def test_failed_adoption_does_not_remove_a_replacement(self):
        def replace_app(command, *args):
            if command == "install":
                self.mac.APP.rename(self.root / "moved.app")
                self.mac.APP.mkdir()
                raise RuntimeError("replaced")

        self.mac.brew.side_effect = replace_app
        with self.assertRaisesRegex(RuntimeError, "replaced"):
            self.mac.main()
        self.assertTrue(self.mac.APP.is_dir())


class MacBundleTest(unittest.TestCase):
    def test_brew_errors_propagate_but_no_running_process_is_normal(self):
        mac = load_script(ROOT / "home/.chezmoitemplates/install-macos-wezterm.py")
        with mock.patch.object(subprocess, "run") as execute:
            mac.brew("fetch", mac.CASK)
            execute.assert_called_once_with(
                ("brew", "fetch", mac.CASK), cwd=None, check=True
            )
            for code in (0, 1):
                execute.return_value.returncode = code
                self.assertEqual(mac.running(), code == 0)
                execute.assert_called_with(["pgrep", "-x", "wezterm-gui"], check=False)

    def test_build_pins_source_and_packages_the_verified_cli(self):
        mac = load_script(ROOT / "home/.chezmoitemplates/install-macos-wezterm.py")
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            assets = root / "src/assets"
            info = assets / "macos/WezTerm.app/Contents/Info.plist"
            info.parent.mkdir(parents=True)
            info.write_bytes(plistlib.dumps({}))
            (info.parent / "Resources").mkdir()
            for folder in ("shell-integration", "shell-completion"):
                (assets / folder).mkdir()
            release = root / "target/release"
            release.mkdir(parents=True)
            for name in mac.BINARIES:
                (release / name).write_text(name)

            self.enterContext(mock.patch.object(shutil, "which", return_value=None))
            version = f"wezterm {mac.STAMP}-{mac.REVISION[:8]}"
            with (
                mock.patch.object(mac, "run") as commands,
                mock.patch.object(
                    subprocess, "check_output", return_value=version
                ) as cli,
            ):
                app = mac.build(root)
            self.assertTrue(cli.call_args.kwargs["text"])
            self.assertEqual(
                commands.call_args_list[1].args[0], Path.home() / ".cargo/bin/rustup"
            )
            self.assertIn(mac.REVISION, commands.call_args_list[0].args)
            self.assertIn("--locked", commands.call_args_list[1].args)
            commands.assert_called_with(
                "codesign", "--verify", "--deep", "--strict", app
            )
            for name in mac.BINARIES:
                self.assertEqual((app / "Contents/MacOS" / name).read_text(), name)

            def archive(*args):
                args[-1].write_bytes(b"local build")

            with mock.patch.object(mac, "run", side_effect=archive):
                recipe = mac.package(app, root / "tap")
                self.assertEqual(mac.package(app, root / "tap"), recipe)
            digest = hashlib.sha256(b"local build").hexdigest()
            self.assertIn(f'sha256 "{digest}"', recipe)
            self.assertIn(f"WezTerm-{digest}.zip", recipe)
            self.assertTrue((root / "tap/archives" / f"WezTerm-{digest}.zip").exists())
