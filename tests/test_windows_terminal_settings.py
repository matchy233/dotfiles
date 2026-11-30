import contextlib
import copy
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

from tests.script_loading import load_script


ROOT = Path(__file__).absolute().parents[1]
SCRIPT = ROOT / "home/.chezmoiscripts/run_after_windows-terminal-settings.py.tmpl"
REAL_DATA = ROOT / "home/.chezmoidata/terminal.json"
# The tests pin the script's behaviour, not the schemes the user saved, which
# Save-TerminalScheme changes at any time.
DIWALI = {"name": "Diwali", "background": "#311652", "foreground": "#fdf6f6"}
FIXED_SCHEMES = {"defaults": {"light": DIWALI, "dark": DIWALI}, "profiles": {}}
SCHEMES_FIELD = "{{ .terminalSchemes | toJson | quote }}"
SOUND = Path("/home/someone/.local/share/sounds/bell.wav")

LOCAL = {
    "defaultProfile": "{pwsh}",
    "keybindings": [
        {"id": "Terminal.CopyToClipboard", "keys": "ctrl+c"},
        {"id": "Old.Binding", "keys": "shift+enter"},
    ],
    "profiles": {
        "defaults": {"font": {"face": "Sarasa Mono TC", "size": 14}, "opacity": 80},
        "list": [
            {"name": "PowerShell", "guid": "{pwsh}", "opacity": 80},
            {
                "name": "Ubuntu-26.04",
                "source": "Microsoft.WSL",
                "font": {"face": "XiaolaiMono Nerd Font"},
                "hidden": False,
            },
            {
                "name": "Ubuntu-custom",
                "source": "Microsoft.WSL",
                "colorScheme": "Campbell",
                "font": {"face": "Consolas", "size": 9},
                "bellStyle": "none",
            },
        ],
    },
    "schemes": [{"name": "Local", "background": "#000000"}],
}


def render_script(case: unittest.TestCase, schemes: dict | None = None):
    """Fill in the data the way chezmoi does, then import the result."""
    source = SCRIPT.read_text(encoding="utf-8")
    case.assertIn(SCHEMES_FIELD, source)
    schemes = FIXED_SCHEMES if schemes is None else schemes
    source = source.replace(SCHEMES_FIELD, json.dumps(json.dumps(schemes)))
    directory = tempfile.TemporaryDirectory()
    case.addCleanup(directory.cleanup)
    rendered = Path(directory.name) / "windows_terminal_settings.py"
    rendered.write_text(source, encoding="utf-8")
    return load_script(rendered)


class WindowsTerminalSettingsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.script = render_script(self)

    def profiles(self, settings: dict) -> dict:
        return {profile["name"]: profile for profile in settings["profiles"]["list"]}

    def test_shared_look_and_bell_become_the_defaults(self) -> None:
        result = self.script.merge(LOCAL, SOUND)

        defaults = result["profiles"]["defaults"]
        self.assertEqual(defaults["colorScheme"], {"light": "Diwali", "dark": "Diwali"})
        self.assertEqual(result["theme"], "system")
        self.assertEqual(
            defaults["font"], {"face": "Xiaolai Mono Nerd Font", "size": 14}
        )
        self.assertEqual(defaults["opacity"], 70)
        self.assertIs(defaults["useAcrylic"], True)
        self.assertEqual(defaults["bellStyle"], "audible")
        self.assertEqual(defaults["bellSound"], [str(SOUND)])
        schemes = {scheme["name"]: scheme for scheme in result["schemes"]}
        self.assertEqual(schemes["Diwali"]["background"], "#311652")
        self.assertEqual(schemes["Local"]["background"], "#000000")

    def test_profile_overrides_do_not_hide_the_shared_defaults(self) -> None:
        profiles = self.profiles(self.script.merge(LOCAL, SOUND))

        self.assertEqual(
            profiles["PowerShell"], {"name": "PowerShell", "guid": "{pwsh}"}
        )
        self.assertEqual(profiles["Ubuntu-custom"]["font"], {"size": 9})
        self.assertNotIn("bellStyle", profiles["Ubuntu-custom"])
        self.assertNotIn("font", profiles["Ubuntu-26.04"])

    def test_ubuntu_profiles_keep_their_scheme(self) -> None:
        profiles = self.profiles(self.script.merge(LOCAL, SOUND))

        self.assertEqual(profiles["Ubuntu-26.04"]["colorScheme"], "Ubuntu")
        self.assertEqual(profiles["Ubuntu-custom"]["colorScheme"], "Campbell")
        self.assertNotIn("colorScheme", profiles["PowerShell"])

    def test_shift_enter_sends_a_newline_and_other_settings_stay(self) -> None:
        result = self.script.merge(LOCAL, SOUND)

        self.assertEqual(result["defaultProfile"], "{pwsh}")
        self.assertEqual(
            result["keybindings"],
            [
                {"id": "Terminal.CopyToClipboard", "keys": "ctrl+c"},
                {"id": "User.claudeShiftEnterNewline", "keys": "shift+enter"},
                {"id": "Terminal.TogglePaneZoom", "keys": "alt+shift+z"},
            ],
        )
        self.assertEqual(result["actions"][-1]["command"]["input"], "\x1b\r")

    def test_alt_shift_z_zooms_the_pane_in_place_of_a_local_binding(self) -> None:
        local = {
            "keybindings": [
                {"id": "User.mine", "keys": "alt+shift+z"},
                {"id": "Terminal.TogglePaneZoom", "keys": "ctrl+z"},
            ]
        }

        result = self.script.merge(local, SOUND)

        self.assertNotIn({"id": "User.mine", "keys": "alt+shift+z"}, result["keybindings"])
        self.assertIn({"id": "Terminal.TogglePaneZoom", "keys": "ctrl+z"}, result["keybindings"])
        self.assertIn({"id": "Terminal.TogglePaneZoom", "keys": "alt+shift+z"}, result["keybindings"])

    def test_selecting_text_copies_it_as_plain_text(self) -> None:
        local = {**LOCAL, "copyOnSelect": False, "copyFormatting": "all"}

        result = self.script.merge(local, SOUND)

        self.assertIs(result["copyOnSelect"], True)
        self.assertEqual(result["copyFormatting"], "none")

    def test_an_earlier_shift_enter_action_is_replaced_not_duplicated(self) -> None:
        old = {"id": "User.claudeShiftEnterNewline", "command": {"action": "sendInput", "input": "\n"}}
        kept = {"id": "User.other", "command": "closePane"}

        result = self.script.merge({**LOCAL, "actions": [old, kept]}, SOUND)

        self.assertEqual(
            result["actions"],
            [kept, {"id": "User.claudeShiftEnterNewline", "command": {"action": "sendInput", "input": "\x1b\r"}}],
        )

    def test_only_ubuntu_wsl_profiles_are_given_the_ubuntu_scheme(self) -> None:
        local = {
            "profiles": {
                "list": [
                    {"name": "Debian", "source": "Microsoft.WSL"},
                    {"name": "Ubuntu over ssh"},
                ]
            }
        }

        result = self.script.merge(local, SOUND)

        for profile in result["profiles"]["list"]:
            self.assertNotIn("colorScheme", profile, profile["name"])

    def test_without_the_sound_file_the_local_bell_is_kept(self) -> None:
        local = copy.deepcopy(LOCAL)
        local["profiles"]["defaults"]["bellSound"] = ["C:\\old.wav"]

        result = self.script.merge(local, None)

        self.assertEqual(result["profiles"]["defaults"]["bellSound"], ["C:\\old.wav"])
        self.assertEqual(self.profiles(result)["Ubuntu-custom"]["bellStyle"], "none")

    def test_merging_twice_is_stable_and_leaves_the_input_alone(self) -> None:
        local = copy.deepcopy(LOCAL)

        once = self.script.merge(local, SOUND)

        self.assertEqual(local, LOCAL)
        self.assertEqual(self.script.merge(once, SOUND), once)

    def test_empty_settings_receive_the_shared_values(self) -> None:
        result = self.script.merge({}, SOUND)

        self.assertEqual(
            result["profiles"]["defaults"]["colorScheme"], {"light": "Diwali", "dark": "Diwali"}
        )


class RealDataTest(unittest.TestCase):
    def test_the_saved_schemes_render_and_merge(self) -> None:
        saved = json.loads(REAL_DATA.read_text(encoding="utf-8"))["terminalSchemes"]
        script = render_script(self, saved)

        defaults = script.merge({}, None)["profiles"]["defaults"]

        self.assertEqual(set(defaults["colorScheme"]), {"light", "dark"})


NIGHT = {"name": "Night", "background": "#000000", "foreground": "#ffffff"}
MINE = {"name": "Mine", "background": "#fafafa"}
SCHEMES = {
    "defaults": {"light": {"name": "One Half Light"}, "dark": NIGHT},
    "profiles": {"PowerShell": {"light": MINE}, "Elsewhere": {"dark": {"name": "Campbell"}}},
}


class SchemePairTest(unittest.TestCase):
    def setUp(self) -> None:
        self.script = render_script(self, SCHEMES)
        self.result = self.script.merge(LOCAL, SOUND)
        self.by_name = {profile["name"]: profile for profile in self.result["profiles"]["list"]}

    def test_defaults_get_the_light_and_dark_pair(self) -> None:
        self.assertEqual(
            self.result["profiles"]["defaults"]["colorScheme"],
            {"light": "One Half Light", "dark": "Night"},
        )

    def test_terminal_follows_the_windows_mode(self) -> None:
        self.assertEqual(self.result["theme"], "system")

    def test_a_listed_profile_gets_its_pair_with_the_defaults_filling_the_gap(self) -> None:
        self.assertEqual(self.by_name["PowerShell"]["colorScheme"], {"light": "Mine", "dark": "Night"})

    def test_an_ubuntu_profile_falls_back_to_the_ubuntu_scheme(self) -> None:
        script = render_script(
            self, {**SCHEMES, "profiles": {"Ubuntu-26.04": {"light": {"name": "VSCode Light Modern"}}}}
        )

        result = script.merge(LOCAL, SOUND)

        ubuntu = next(p for p in result["profiles"]["list"] if p["name"] == "Ubuntu-26.04")
        self.assertEqual(ubuntu["colorScheme"], {"light": "VSCode Light Modern", "dark": "Ubuntu"})

    def test_unlisted_profiles_keep_following_the_defaults(self) -> None:
        self.assertEqual(self.by_name["Ubuntu-26.04"]["colorScheme"], "Ubuntu")
        self.assertEqual(self.by_name["Ubuntu-custom"]["colorScheme"], "Campbell")

    def test_a_listed_profile_missing_on_this_machine_adds_nothing(self) -> None:
        self.assertNotIn("Elsewhere", self.by_name)

    def test_every_custom_scheme_is_defined_once(self) -> None:
        self.assertEqual(self.result["schemes"], [LOCAL["schemes"][0], NIGHT, MINE])

    def test_the_same_custom_scheme_used_twice_is_written_once(self) -> None:
        edited = {**NIGHT, "background": "#111111"}
        script = render_script(self, {"defaults": {"light": NIGHT, "dark": edited}})

        self.assertEqual(script.merge({}, SOUND)["schemes"], [edited])

    def test_defaults_without_both_modes_stop_the_apply(self) -> None:
        with self.assertRaisesRegex(SystemExit, "dark"):
            render_script(self, {"defaults": {"light": NIGHT}})


class CaptureTest(unittest.TestCase):
    def setUp(self) -> None:
        self.script = render_script(self, SCHEMES)

    def settings(self, defaults=None, powershell=None) -> dict:
        profile = {"name": "PowerShell"}
        if powershell:
            profile["colorScheme"] = powershell
        result = {"profiles": {"defaults": {}, "list": [profile]}, "schemes": [NIGHT, MINE]}
        if defaults:
            result["profiles"]["defaults"]["colorScheme"] = defaults
        return result

    def test_a_built_in_scheme_picked_in_defaults_is_saved_by_name(self) -> None:
        picked = self.script.picked_scheme(self.settings("Solarized Light"), "light")

        self.assertEqual(picked, {"name": "Solarized Light"})

    def test_a_custom_scheme_is_saved_with_its_colors(self) -> None:
        picked = self.script.picked_scheme(self.settings("Mine"), "dark")

        self.assertEqual(picked, MINE)

    def test_a_pair_gives_the_scheme_for_the_asked_mode(self) -> None:
        settings = self.settings({"light": "One Half Light", "dark": "Night"})

        self.assertEqual(self.script.picked_scheme(settings, "dark"), NIGHT)
        self.assertEqual(self.script.picked_scheme(settings, "light"), {"name": "One Half Light"})

    def test_a_profile_pick_is_read_from_that_profile_only(self) -> None:
        settings = self.settings("Night", powershell="Campbell")

        self.assertEqual(self.script.picked_scheme(settings, "light", "PowerShell"), {"name": "Campbell"})
        self.assertEqual(self.script.picked_scheme(settings, "light"), NIGHT)

    def test_a_scheme_another_app_installed_is_saved_with_its_colors(self) -> None:
        app = {"name": "Termius - Day", "background": "#ffffff"}

        picked = self.script.picked_scheme(self.settings("Termius - Day"), "light", known=[app])

        self.assertEqual(picked, app)

    def test_settings_json_wins_over_another_app_for_the_same_name(self) -> None:
        stale = {"name": "Mine", "background": "#123456"}

        picked = self.script.picked_scheme(self.settings("Mine"), "light", known=[stale])

        self.assertEqual(picked, MINE)

    def test_an_unknown_profile_is_refused(self) -> None:
        with self.assertRaisesRegex(SystemExit, "Nope"):
            self.script.picked_scheme(self.settings("Night"), "light", "Nope")

    def test_nothing_picked_is_refused_with_where_to_pick(self) -> None:
        with self.assertRaisesRegex(SystemExit, "PowerShell"):
            self.script.picked_scheme(self.settings("Night"), "light", "PowerShell")
        with self.assertRaisesRegex(SystemExit, "Defaults"):
            self.script.picked_scheme(self.settings(), "dark")

    def test_capture_outside_windows_says_so(self) -> None:
        with mock.patch("sys.platform", "linux"), mock.patch("sys.argv", ["s", "--capture", "light"]):
            with self.assertRaisesRegex(SystemExit, "only on Windows"):
                self.script.main()


@unittest.skipUnless(sys.platform == "win32", "Windows Terminal runs on Windows")
class WindowsTerminalApplyTest(unittest.TestCase):
    def setUp(self) -> None:
        self.script = render_script(self)
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.packages = Path(directory.name) / "Packages"
        self.sound = Path(directory.name) / "bell.wav"
        self.sound.write_bytes(b"wav")
        self.script.BELL_SOUND = self.sound
        patcher = mock.patch.dict("os.environ", {"LOCALAPPDATA": directory.name})
        patcher.start()
        self.addCleanup(patcher.stop)

    def settings_path(self, suffix: str = "abc") -> Path:
        package = self.packages / f"Microsoft.WindowsTerminal_{suffix}"
        (package / "LocalState").mkdir(parents=True)
        return package / "LocalState" / "settings.json"

    def run_script(self, *arguments: str) -> str:
        output = io.StringIO()
        with mock.patch("sys.argv", ["script", *arguments]):
            with contextlib.redirect_stdout(output):
                self.script.main()
        return output.getvalue()

    def test_apply_rewrites_the_file_once(self) -> None:
        path = self.settings_path()
        path.write_text('{"defaultProfile": "x"}', encoding="utf-8-sig")

        self.run_script()

        settings = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(settings["defaultProfile"], "x")
        self.assertEqual(
            settings["profiles"]["defaults"]["bellSound"], [str(self.sound)]
        )
        self.assertIn("No changes needed", self.run_script("--diff"))
        written = path.stat().st_mtime_ns
        self.run_script()
        self.assertEqual(path.stat().st_mtime_ns, written)
        self.assertEqual(list(path.parent.iterdir()), [path])

    def test_terminal_that_never_started_gets_a_settings_file(self) -> None:
        package = self.packages / "Microsoft.WindowsTerminal_abc"
        package.mkdir(parents=True)

        self.run_script()

        path = package / "LocalState" / "settings.json"
        self.assertIn('"Diwali"', path.read_text(encoding="utf-8"))

    def test_non_ascii_names_are_written_as_they_are(self) -> None:
        path = self.settings_path()
        path.write_text(
            '{"profiles": {"list": [{"name": "终端"}]}}', encoding="utf-8"
        )

        self.run_script()

        self.assertIn("终端", path.read_text(encoding="utf-8"))

    def test_preview_shows_the_change_without_writing(self) -> None:
        path = self.settings_path()

        self.assertIn('"Diwali"', self.run_script("--diff"))
        self.assertFalse(path.exists())

    def test_machine_without_windows_terminal_is_left_alone(self) -> None:
        self.assertEqual(self.run_script(), "")
        self.assertIn("No Windows Terminal", self.run_script("--diff"))
        self.assertFalse(self.packages.exists())

    def test_capture_prints_the_scheme_picked_in_settings(self) -> None:
        path = self.settings_path()
        path.write_text(
            '{"profiles": {"defaults": {"colorScheme": "Campbell"}}}', encoding="utf-8-sig"
        )

        self.assertEqual(json.loads(self.run_script("--capture", "dark")), {"name": "Campbell"})

    def test_capture_reads_the_named_profile(self) -> None:
        path = self.settings_path()
        path.write_text(
            '{"profiles": {"list": [{"name": "Cmd", "colorScheme": "Vintage"}]}}',
            encoding="utf-8",
        )

        captured = self.run_script("--capture", "light", "--profile", "Cmd")

        self.assertEqual(json.loads(captured), {"name": "Vintage"})

    def test_capture_finds_schemes_from_app_fragments(self) -> None:
        path = self.settings_path()
        path.write_text('{"profiles": {"defaults": {"colorScheme": "App Day"}}}', encoding="utf-8")
        fragments = Path(os.environ["LOCALAPPDATA"]) / "Microsoft/Windows Terminal/Fragments"
        (fragments / "App").mkdir(parents=True)
        day = {"name": "App Day", "background": "#fefefe"}
        (fragments / "App/schemes.json").write_text(json.dumps({"schemes": [day]}), encoding="utf-8-sig")
        (fragments / "App/broken.json").write_text("{not json", encoding="utf-8")

        self.assertEqual(json.loads(self.run_script("--capture", "light")), day)

    def test_capture_without_windows_terminal_fails(self) -> None:
        with self.assertRaisesRegex(SystemExit, "No Windows Terminal"):
            self.run_script("--capture", "light")

    def test_two_installs_stop_the_apply(self) -> None:
        self.settings_path("one")
        self.settings_path("two")

        with self.assertRaisesRegex(SystemExit, "multiple"):
            self.run_script()


if __name__ == "__main__":
    unittest.main()
