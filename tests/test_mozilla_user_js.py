from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

from tests.script_loading import load_script

ROOT = Path(__file__).absolute().parents[1]
SCRIPT = ROOT / "home/.chezmoitemplates/sync-mozilla-profiles.py"
TEMPLATE = ROOT / "home/.chezmoiscripts/run_after_mozilla-user-js.py.tmpl"
FIREFOX_USER_JS = ROOT / "home/.chezmoitemplates/firefox-user.js"
FIREFOX_USER_CONTENT_CSS = ROOT / "home/.chezmoitemplates/firefox-userContent.css"
THUNDERBIRD_USER_JS = ROOT / "home/.chezmoitemplates/thunderbird-user.js"
USER_PREF = re.compile(r'^user_pref\("([^"]+)",\s*(?:true|false|-?\d+|"(?:[^"\\]|\\.)*")\);$')


def _make_profile(root: Path, name: str, *, initialized: bool = True) -> Path:
    profile = root / name
    profile.mkdir(parents=True, exist_ok=True)
    if initialized:
        (profile / "prefs.js").write_text("// prefs\n", encoding="utf-8")
    return profile


class SyncMozillaProfilesTest(unittest.TestCase):
    def test_syncs_initialized_macos_profiles_and_is_idempotent(self) -> None:
        mod = load_script(SCRIPT)
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            ff_root = home / "Library/Application Support/Firefox/Profiles"
            tb_root = home / "Library/Thunderbird/Profiles"
            ff_active = _make_profile(ff_root, "aaa.default-release")
            ff_second = _make_profile(ff_root, "bbb.Profile 1")
            ff_unused = _make_profile(ff_root, "ccc.default", initialized=False)
            tb_active = _make_profile(tb_root, "ddd.default-release")
            (ff_root / "not-a-dir").write_text("x", encoding="utf-8")

            configs = {
                "firefox": {"user.js": "// ff\n", "chrome/userContent.css": "/* css */\n"},
                "thunderbird": {"user.js": "// tb\n"},
            }
            changed = mod.sync_mozilla_profiles(configs, home=home, platform="darwin")

            self.assertEqual(
                changed,
                [
                    ff_active / "user.js",
                    ff_active / "chrome/userContent.css",
                    ff_second / "user.js",
                    ff_second / "chrome/userContent.css",
                    tb_active / "user.js",
                ],
            )
            self.assertEqual((ff_active / "user.js").read_text(encoding="utf-8"), "// ff\n")
            self.assertEqual((ff_active / "chrome/userContent.css").read_text(encoding="utf-8"), "/* css */\n")
            self.assertEqual((ff_second / "user.js").read_text(encoding="utf-8"), "// ff\n")
            self.assertEqual((ff_second / "chrome/userContent.css").read_text(encoding="utf-8"), "/* css */\n")
            self.assertEqual((tb_active / "user.js").read_text(encoding="utf-8"), "// tb\n")
            self.assertFalse((ff_unused / "user.js").exists())

            self.assertEqual(mod.sync_mozilla_profiles(configs, home=home, platform="darwin"), [])

    def test_syncs_windows_profiles_using_appdata_and_default_fallback(self) -> None:
        mod = load_script(SCRIPT)
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            custom_appdata = Path(tmp) / "roaming"
            ff_custom = _make_profile(custom_appdata / "Mozilla/Firefox/Profiles", "p1.default-release")
            tb_default = _make_profile(home / "AppData/Roaming/Thunderbird/Profiles", "p2.default-release")

            configs = {"firefox": {"user.js": "// ff\n"}, "thunderbird": {"user.js": "// tb\n"}}
            changed_custom = mod.sync_mozilla_profiles(
                configs, home=home, platform="win32", appdata=custom_appdata
            )
            self.assertEqual(changed_custom, [ff_custom / "user.js"])
            self.assertEqual((ff_custom / "user.js").read_text(encoding="utf-8"), "// ff\n")

            changed_default = mod.sync_mozilla_profiles(configs, home=home, platform="win32")
            self.assertEqual(changed_default, [tb_default / "user.js"])
            self.assertEqual((tb_default / "user.js").read_text(encoding="utf-8"), "// tb\n")

    def test_dry_run_and_linux_noop_do_not_write(self) -> None:
        mod = load_script(SCRIPT)
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            ff_active = _make_profile(
                home / "Library/Application Support/Firefox/Profiles", "aaa.default-release"
            )
            configs = {
                "firefox": {"user.js": "// ff\n", "chrome/userContent.css": "/* css */\n"},
                "thunderbird": {"user.js": "// tb\n"},
            }

            planned = mod.sync_mozilla_profiles(configs, home=home, platform="darwin", dry_run=True)
            self.assertEqual(planned, [ff_active / "user.js", ff_active / "chrome/userContent.css"])
            self.assertFalse((ff_active / "user.js").exists())
            self.assertFalse((ff_active / "chrome").exists())
            self.assertEqual(mod.sync_mozilla_profiles(configs, home=home, platform="linux"), [])

    def test_updates_drifted_user_js_and_cli_diff_reports_status(self) -> None:
        mod = load_script(SCRIPT)
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            ff_active = _make_profile(
                home / "Library/Application Support/Firefox/Profiles", "aaa.default-release"
            )
            (ff_active / "user.js").write_text("// old\n", encoding="utf-8")
            configs = {"firefox": {"user.js": "// new\n", "chrome/userContent.css": "/* css */\n"}}

            buf = io.StringIO()
            with redirect_stdout(buf):
                self.assertEqual(mod.run_cli(configs, home=home, argv=["--diff"], platform="darwin"), 0)
            self.assertEqual(
                buf.getvalue().splitlines(),
                [str(ff_active / "user.js"), str(ff_active / "chrome/userContent.css")],
            )
            self.assertEqual((ff_active / "user.js").read_text(encoding="utf-8"), "// old\n")
            self.assertFalse((ff_active / "chrome").exists())

            buf = io.StringIO()
            with redirect_stdout(buf):
                self.assertEqual(mod.run_cli(configs, home=home, argv=[], platform="darwin"), 0)
            self.assertIn("updated", buf.getvalue())
            self.assertEqual((ff_active / "user.js").read_text(encoding="utf-8"), "// new\n")
            self.assertEqual((ff_active / "chrome/userContent.css").read_text(encoding="utf-8"), "/* css */\n")

            buf = io.StringIO()
            with redirect_stdout(buf):
                self.assertEqual(mod.run_cli(configs, home=home, argv=["--diff"], platform="darwin"), 0)
            self.assertEqual(buf.getvalue().strip(), "No changes needed.")

    def test_user_js_templates_have_valid_unique_prefs(self) -> None:
        for path in (FIREFOX_USER_JS, THUNDERBIRD_USER_JS):
            with self.subTest(path=path.name):
                seen: set[str] = set()
                lines = path.read_text(encoding="utf-8").splitlines()
                self.assertGreater(len(lines), 0)
                for line in lines:
                    stripped = line.strip()
                    if not stripped or stripped.startswith("//"):
                        continue
                    match = USER_PREF.match(stripped)
                    self.assertIsNotNone(match, f"invalid pref line: {line}")
                    key = match.group(1)
                    self.assertNotIn(key, seen, f"duplicate pref: {key}")
                    seen.add(key)

    @unittest.skipUnless(shutil.which("chezmoi"), "renders with the real chezmoi")
    def test_rendered_script_writes_exact_templates_and_respects_ignore(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            if sys.platform == "darwin":
                ff_profile = _make_profile(
                    home / "Library/Application Support/Firefox/Profiles", "aaa.default-release"
                )
                tb_profile = _make_profile(home / "Library/Thunderbird/Profiles", "bbb.default-release")
            elif sys.platform == "win32":
                ff_profile = _make_profile(
                    home / "AppData/Roaming/Mozilla/Firefox/Profiles", "aaa.default-release"
                )
                tb_profile = _make_profile(
                    home / "AppData/Roaming/Thunderbird/Profiles", "bbb.default-release"
                )
            else:
                self.skipTest("rendered execution applies to desktop macOS/Windows")

            rendered = subprocess.run(
                [
                    "chezmoi",
                    "--source",
                    str(ROOT),
                    "execute-template",
                    "--override-data",
                    json.dumps({"chezmoi": {"homeDir": str(home)}}),
                    "--file",
                    str(TEMPLATE),
                ],
                capture_output=True,
                encoding="utf-8",
                check=True,
            ).stdout
            script_path = home / "run_mozilla.py"
            script_path.write_text(rendered, encoding="utf-8")
            env = {k: v for k, v in os.environ.items() if k != "APPDATA"}
            done = subprocess.run([sys.executable, str(script_path)], capture_output=True, text=True, env=env)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertEqual(
                (ff_profile / "user.js").read_text(encoding="utf-8"),
                FIREFOX_USER_JS.read_text(encoding="utf-8"),
            )
            self.assertEqual(
                (ff_profile / "chrome/userContent.css").read_text(encoding="utf-8"),
                FIREFOX_USER_CONTENT_CSS.read_text(encoding="utf-8"),
            )
            self.assertEqual(
                (tb_profile / "user.js").read_text(encoding="utf-8"),
                THUNDERBIRD_USER_JS.read_text(encoding="utf-8"),
            )

        for os_name, role, expect_ignored in (
            ("darwin", "desktop", False),
            ("windows", "desktop", False),
            ("darwin", "dev", True),
            ("windows", "server", True),
            ("linux", "desktop", True),
        ):
            with self.subTest(os=os_name, role=role):
                ignored = subprocess.run(
                    [
                        "chezmoi",
                        "--source",
                        str(ROOT),
                        "execute-template",
                        "--override-data",
                        json.dumps({"chezmoi": {"os": os_name}, "role": role}),
                        "--file",
                        str(ROOT / "home/.chezmoiignore"),
                    ],
                    capture_output=True,
                    encoding="utf-8",
                    check=True,
                ).stdout.splitlines()
                self.assertEqual(".chezmoiscripts/mozilla-user-js.py" in ignored, expect_ignored)


if __name__ == "__main__":
    unittest.main()
