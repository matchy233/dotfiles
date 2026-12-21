import builtins
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from tests.doc_guards import (
    check_doc_references,
    check_packages_invariants,
    check_personal_home_paths,
    check_skill_manifest,
    check_test_hygiene,
    gfm_heading_slugs,
)
from tests.script_loading import load_script

ROOT = Path(__file__).absolute().parents[1]
REPO_DOCS = (
    ROOT / "README.md",
    ROOT / "home/dot_agents/skills/python/SKILL.md",
    ROOT / "home/dot_agents/providers/deepseek.md",
    ROOT / "home/dot_agents/providers/gemini.md",
    ROOT / "home/dot_agents/providers/openai.md",
)


def _chezmoi_data() -> dict:
    output = subprocess.run(
        ["chezmoi", "--source", str(ROOT), "data", "--format", "json"],
        capture_output=True,
        encoding="utf-8",
        check=True,
    ).stdout
    return json.loads(output)


class DocReferenceGuardTest(unittest.TestCase):
    def test_valid_paths_anchors_special_filenames_and_exemptions_pass(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "docs").mkdir()
            (root / "home/sounds").mkdir(parents=True)
            (root / "home/sounds/Iota +4.5 dB.wav").write_bytes(b"")
            (root / "home/tool-v1.2.3-nightly.1.py").write_text("", encoding="utf-8")
            target = root / "docs/guide.md"
            target.write_text(
                "# Guide\n\n## Shell, tmux & Userscripts\n\n## Repeat\n\n## Repeat\n\n"
                "```sh\n# fake-heading-in-code\ncat home/not/a/real/file.txt\n```\n",
                encoding="utf-8",
            )
            readme = root / "README.md"
            readme.write_text(
                "See [guide](docs/guide.md#shell-tmux--userscripts) and [second](docs/guide.md#repeat-1).\n"
                "External [site](https://example.com/x) is skipped.\n"
                "Sound: `home/sounds/Iota +4.5 dB.wav`, prerelease: `home/tool-v1.2.3-nightly.1.py`.\n"
                "Exemptions: `docs/*.md`, `home/<name>/file`, `scripts/sync.py --dry-run`, `home/`.\n"
                "```sh\npython home/nonexistent/in-fence.py\n```\n",
                encoding="utf-8",
            )
            self.assertEqual(check_doc_references(root, [readme, target]), [])
            self.assertNotIn("fake-heading-in-code", gfm_heading_slugs(target.read_text(encoding="utf-8")))

    def test_broken_links_anchors_and_missing_paths_are_reported(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "docs").mkdir()
            (root / "docs/guide.md").write_text("# Real Heading\n", encoding="utf-8")
            readme = root / "README.md"
            readme.write_text(
                "Missing file [nope](docs/missing.md)\n"
                "Bad anchor [bad](docs/guide.md#missing-anchor)\n"
                "Missing path `home/does_not_exist.py`\n",
                encoding="utf-8",
            )
            errors = check_doc_references(root, [readme])
            self.assertEqual(len(errors), 3)
            self.assertTrue(any("docs/missing.md" in e for e in errors))
            self.assertTrue(any("missing-anchor" in e for e in errors))
            self.assertTrue(any("home/does_not_exist.py" in e for e in errors))

    def test_links_escaping_repo_via_parent_absolute_or_symlink_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as outer_dir:
            outer = Path(outer_dir)
            outside = outer / "secret.md"
            outside.write_text("# Secret\n", encoding="utf-8")
            root = outer / "repo"
            (root / "docs").mkdir(parents=True)
            (root / "docs/local.md").write_text("# Local\n", encoding="utf-8")
            (root / "docs/escape.md").symlink_to(outside)
            (root / "docs/safe-link.md").symlink_to(root / "docs/local.md")
            readme = root / "README.md"
            readme.write_text(
                f"[parent](../secret.md#secret)\n"
                f"[abs]({outside.as_posix()}#secret)\n"
                f"[symlink](docs/escape.md#secret)\n"
                f"[safe](docs/safe-link.md#local)\n",
                encoding="utf-8",
            )
            errors = check_doc_references(root, [readme])
            self.assertEqual(len(errors), 3, errors)
            self.assertTrue(any("../secret.md" in e for e in errors))
            self.assertTrue(any(outside.as_posix() in e for e in errors))
            self.assertTrue(any("docs/escape.md" in e for e in errors))

    def test_repository_docs_have_valid_references(self) -> None:
        self.assertEqual(check_doc_references(ROOT, REPO_DOCS), [])


class SkillManifestGuardTest(unittest.TestCase):
    def test_valid_manifest_custom_skills_and_prerelease_names_pass(self) -> None:
        lock = {
            "skills": {
                "pr-workflow": {"source": "org/skills", "computedHash": "abc"},
                "tool-v2.0.0-beta.1": {"source": "org/skills", "computedHash": "def"},
            }
        }
        agents_md = (
            "- read `~/.agents/skills/pr-workflow/SKILL.md` first (manual-only).\n"
            "- use `~/.agents/skills/python/SKILL.md` for Python.\n"
            "- Run `~/.agents/tools/unclebob/<tool>/<tool>` for `crapper`/`dryer`/`mutator`.\n"
        )
        errors = check_skill_manifest(
            lock, ["pr-workflow"], {"python"}, agents_md, {"crapper", "dryer", "mutator"}
        )
        self.assertEqual(errors, [])

    def test_stale_manual_entries_duplicates_and_drift_are_reported(self) -> None:
        lock = {
            "skills": {
                "auto-only": {"source": "org/skills", "computedHash": "abc"},
                "../escape": {"source": "org/skills", "computedHash": "abc"},
                "incomplete": {"source": "org/skills"},
            }
        }
        agents_md = (
            "- read `~/.agents/skills/ghost/SKILL.md` first (manual-only).\n"
            "- read `~/.agents/skills/auto-only/SKILL.md` (manual-only).\n"
            "- Run `~/.agents/tools/unclebob/<tool>/<tool>` for `crapper`/`missingtool`.\n"
        )
        errors = check_skill_manifest(
            lock, ["stale", "stale"], set(), agents_md, {"crapper"}
        )
        for needle in ("../escape", "incomplete", "duplicate", "stale", "ghost", "auto-only", "missingtool"):
            self.assertTrue(any(needle in err for err in errors), (needle, errors))

    def test_multiple_skill_references_on_same_line_are_all_validated(self) -> None:
        lock = {
            "skills": {
                "pr-workflow": {"source": "org/skills", "computedHash": "abc"},
                "auto-only": {"source": "org/skills", "computedHash": "def"},
            }
        }
        valid_line = (
            "- use `~/.agents/skills/auto-only/SKILL.md` and "
            "`~/.agents/skills/pr-workflow/SKILL.md` (manual-only).\n"
        )
        self.assertEqual(check_skill_manifest(lock, ["pr-workflow"], set(), valid_line, set()), [])

        missing_second = (
            "- use `~/.agents/skills/pr-workflow/SKILL.md` (manual-only) or "
            "`~/.agents/skills/missing-second/SKILL.md`.\n"
        )
        errors = check_skill_manifest(lock, ["pr-workflow"], set(), missing_second, set())
        self.assertEqual(len(errors), 1, errors)
        self.assertIn("missing-second", errors[0])

    @unittest.skipUnless(shutil.which("chezmoi"), "reads ub-tools.yaml via chezmoi")
    def test_repository_skills_and_agents_refs_stay_in_sync(self) -> None:
        lock = json.loads((ROOT / "home/dot_agents/skills-lock.json").read_text(encoding="utf-8"))
        manual = json.loads((ROOT / "home/dot_agents/manual-skills.json").read_text(encoding="utf-8"))
        custom = {p.name for p in (ROOT / "home/dot_agents/skills").iterdir() if p.is_dir()}
        agents_md = (ROOT / "home/dot_agents/AGENTS.md").read_text(encoding="utf-8")
        ub_tools = set(_chezmoi_data().get("ubTools", {}))
        self.assertEqual(check_skill_manifest(lock, manual, custom, agents_md, ub_tools), [])


class PersonalHomePathGuardTest(unittest.TestCase):
    def test_placeholders_relative_paths_and_urls_pass(self) -> None:
        samples = [
            (
                "doc.md",
                "Use ~/age-key.txt, ~/home/tools, ~/Users/demo, $HOME/.local/bin, %USERPROFILE%, "
                "/home/<user>, /home/..., C:\\Users\\<user>, -I/home/<user>/include, -IC:\\Users\\<user>\\include, "
                "foo/home/bar, ./home/dot_agents, foo-a/home/bar, 目录/home/bar, "
                "https://example.com/home/docs, http://home/index.",
            ),
        ]
        self.assertEqual(check_personal_home_paths(samples), [])

    def test_platform_and_flag_prefixed_home_paths_are_reported(self) -> None:
        samples = [
            ("a.txt", "path=/Users/alice/repo"),
            ("b.txt", "path=/home/bob/.config"),
            ("c.txt", r"path=C:\Users\carol\AppData"),
            ("d.txt", r"path=C:\\Users\\dave\\file"),
            ("e.txt", "CFLAGS=-I/home/alice/include"),
            ("f.txt", "LDFLAGS=-L/home/bob/lib"),
            ("g.txt", "CFLAGS='-I/Users/alice/include -L/Users/bob/lib'"),
            ("h.txt", r"CFLAGS=-IC:\Users\alice\include"),
            ("i.txt", r"CFLAGS=/IC:\Users\bob\include"),
            ("j.txt", "path=/home/小明/config"),
            ("k.txt", r"path=C:\Users\小明\AppData"),
        ]
        errors = check_personal_home_paths(samples)
        self.assertEqual(len(errors), 12, errors)

    def test_tracked_non_test_repo_files_contain_no_personal_home_paths(self) -> None:
        tracked = subprocess.run(
            ["git", "ls-files", "-z"],
            cwd=ROOT,
            check=True,
            capture_output=True,
        ).stdout.split(b"\0")
        entries: list[tuple[str, str]] = []
        for raw in tracked:
            if not raw:
                continue
            rel = raw.decode("utf-8")
            if rel.endswith(".age") or rel.startswith("tests/"):
                continue
            entries.append((rel, (ROOT / rel).read_text(encoding="utf-8", errors="ignore")))
        self.assertEqual(check_personal_home_paths(entries), [])


class PackagesAndPaseoConfigInvariantTest(unittest.TestCase):
    def test_valid_packages_and_prerelease_python_version_pass(self) -> None:
        sample = {
            "python": {"version": "3.15.0rc1"},
            "packages": {
                "base": [{"name": "git", "winget": "Git.Git", "brew": "git"}],
                "desktop": [{"name": "Winc", "winget": "DEEIX-AI.Winc", "login": True}],
            },
        }
        self.assertEqual(check_packages_invariants(sample), [])

    def test_winc_on_scoop_or_brew_and_bad_keys_are_reported(self) -> None:
        sample = {
            "python": {"version": "latest"},
            "packages": {
                "desktop": [
                    {"name": "Winc", "scoop": "winc", "brew": "winc"},
                    {"name": "bad", "choco": "bad"},
                ],
            },
        }
        errors = check_packages_invariants(sample)
        self.assertEqual(len(errors), 3)

    @unittest.skipUnless(shutil.which("chezmoi"), "reads packages.yaml via chezmoi")
    def test_repository_packages_and_paseo_profiles_satisfy_invariants(self) -> None:
        data = _chezmoi_data()
        self.assertEqual(check_packages_invariants(data), [])
        self.assertGreater(int(data["autoCompact"]["tokens"]), 0)
        rendered = subprocess.run(
            [
                "chezmoi",
                "--source",
                str(ROOT),
                "execute-template",
                "--file",
                str(ROOT / "home/.chezmoitemplates/paseo-config.json"),
            ],
            capture_output=True,
            encoding="utf-8",
            check=True,
        ).stdout
        paseo = json.loads(rendered)
        profile_list = paseo["daemon"]["agentProfiles"]
        ids = [p["id"] for p in profile_list]
        self.assertEqual(len(ids), len(set(ids)))
        unattended = {
            "claude": "bypassPermissions",
            "codex": "full-access",
            "antigravity": "full-access",
        }
        for profile in profile_list:
            for field in ("id", "name", "provider", "model", "notes"):
                self.assertTrue(profile.get(field), f"{profile.get('id')} missing {field}")
            if "modeId" in profile and not profile["id"].startswith("review-"):
                self.assertEqual(profile["modeId"], unattended[profile["provider"]])
        profiles = {p["id"]: p for p in profile_list}
        self.assertTrue(profiles["review-codex"].get("options", {}).get("plan_mode"))
        self.assertEqual(profiles["review-codex"]["thinkingOptionId"], "max")
        self.assertEqual(profiles["review-claude"]["modeId"], "plan")


class TestHygieneGuardTest(unittest.TestCase):
    def test_path_absolute_and_non_file_resolve_pass(self) -> None:
        source = (
            "from pathlib import Path\n"
            "from tests.script_loading import load_script\n"
            "ROOT = Path(__file__).absolute().parents[1]\n"
            "def check(link: Path) -> Path:\n"
            "    return link.resolve()\n"
        )
        self.assertEqual(check_test_hygiene([("tests/ok.py", source)]), [])

    def test_file_resolve_and_bare_script_loading_import_are_reported(self) -> None:
        source = (
            "import pathlib\n"
            "from pathlib import Path\n"
            "from script_loading import load_script\n"
            "ROOT = Path(__file__).resolve().parents[1]\n"
            "ALT = pathlib.Path(__file__).resolve().parents[1]\n"
        )
        errors = check_test_hygiene([("tests/bad.py", source)])
        self.assertEqual(len(errors), 3)

    def test_nonportable_colon_path_with_os_pathsep_is_reported(self) -> None:
        bad = (
            "import os\n"
            "from unittest import mock\n"
            "def test_lookup():\n"
            "    with mock.patch.dict(os.environ, {'PATH': '/usr/bin:/bin'}):\n"
            "        assert '/usr/bin' in os.environ['PATH'].split(os.pathsep)\n"
        )
        bad_fstring = (
            "import os\n"
            "def test_fstring(a, b):\n"
            "    env = {'PATH': f'{a}:{b}'}\n"
            "    return env['PATH'].split(os.pathsep)\n"
        )
        bad_subscript = (
            "import os\n"
            "def test_subscript():\n"
            "    env = {}\n"
            "    env['PATH'] = '/a:/b'\n"
            "    return env['PATH'].split(os.pathsep)\n"
        )
        bad_out_of_scope_mock = (
            "import os\n"
            "from unittest import mock\n"
            "def test_out_of_scope_mock():\n"
            "    with mock.patch.object(os, 'pathsep', ':'):\n"
            "        pass\n"
            "    env = {'PATH': '/a:/b'}\n"
            "    return env['PATH'].split(os.pathsep)\n"
        )
        bad_unrelated_mock = (
            "import os\n"
            "from unittest import mock\n"
            "def test_unrelated_mock(other):\n"
            "    with mock.patch.object(other, 'pathsep', ':'):\n"
            "        env = {'PATH': '/a:/b'}\n"
            "        return env['PATH'].split(os.pathsep)\n"
        )
        bad_assign_inside_split_outside = (
            "import os\n"
            "from unittest import mock\n"
            "def test_assign_inside_split_outside():\n"
            "    env = {}\n"
            "    with mock.patch.object(os, 'pathsep', ':'):\n"
            "        env['PATH'] = '/a:/b'\n"
            "    return env['PATH'].split(os.pathsep)\n"
        )
        self.assertEqual(len(check_test_hygiene([("tests/bad_path.py", bad)])), 1)
        self.assertEqual(len(check_test_hygiene([("tests/bad_f.py", bad_fstring)])), 1)
        self.assertEqual(len(check_test_hygiene([("tests/bad_sub.py", bad_subscript)])), 1)
        self.assertEqual(len(check_test_hygiene([("tests/bad_scope.py", bad_out_of_scope_mock)])), 1)
        self.assertEqual(len(check_test_hygiene([("tests/bad_unrel.py", bad_unrelated_mock)])), 1)
        self.assertEqual(len(check_test_hygiene([("tests/bad_escape.py", bad_assign_inside_split_outside)])), 1)

    def test_portable_pathsep_join_and_windows_drive_paths_pass(self) -> None:
        good = (
            "import os\n"
            "from unittest import mock\n"
            "def test_portable(a, b):\n"
            "    with mock.patch.dict(os.environ, {'PATH': os.pathsep.join([a, b])}):\n"
            "        assert a in os.environ['PATH'].split(os.pathsep)\n"
            "def test_windows_drive(name):\n"
            "    env1 = {'PATH': r'C:\\Windows\\System32'}\n"
            "    env2 = {'PATH': r'C:\\bin;D:\\tools'}\n"
            "    env3 = {'PATH': f'C:/tools/{name}'}\n"
            "    return env1['PATH'].split(os.pathsep), env2['PATH'].split(os.pathsep), env3['PATH'].split(os.pathsep)\n"
            "def test_mocked_pathsep():\n"
            "    env = {}\n"
            "    with mock.patch.object(os, 'pathsep', ':'):\n"
            "        env['PATH'] = '/usr/bin:/bin'\n"
            "        return env['PATH'].split(os.pathsep)\n"
        )
        self.assertEqual(check_test_hygiene([("tests/good_path.py", good)]), [])

    def test_repository_tests_pass_hygiene_checks(self) -> None:
        entries = [
            (f"tests/{p.name}", p.read_text(encoding="utf-8"))
            for p in sorted((ROOT / "tests").glob("*.py"))
        ]
        self.assertEqual(check_test_hygiene(entries), [])


class WindowsPythonLfHookTest(unittest.TestCase):
    def test_sitecustomize_forces_lf_on_windows_text_writes_only(self) -> None:
        script_path = ROOT / "home/dot_config/python/sitecustomize.py"
        calls: list[tuple[str, str | None]] = []

        def fake_open(file, mode="r", buffering=-1, encoding=None, errors=None, newline=None, closefd=True, opener=None):
            calls.append((mode, newline))
            return io.StringIO()

        orig_builtins_open = builtins.open
        orig_io_open = io.open
        try:
            with mock.patch.object(os, "name", "nt"), mock.patch.object(io, "open", fake_open):
                load_script(script_path)
                builtins.open("a.txt", "w")
                builtins.open("b.txt", "a")
                builtins.open("c.txt", "x")
                builtins.open("d.txt", "w", newline="\r\n")
                builtins.open("e.bin", "wb")
                builtins.open("f.txt", "r")
        finally:
            builtins.open = orig_builtins_open
            io.open = orig_io_open

        self.assertEqual(
            calls,
            [("w", "\n"), ("a", "\n"), ("x", "\n"), ("w", "\r\n"), ("wb", None), ("r", None)],
        )

    def test_sitecustomize_is_noop_on_posix(self) -> None:
        script_path = ROOT / "home/dot_config/python/sitecustomize.py"
        orig_builtins_open = builtins.open
        orig_io_open = io.open
        with mock.patch.object(os, "name", "posix"):
            load_script(script_path)
        self.assertIs(builtins.open, orig_builtins_open)
        self.assertIs(io.open, orig_io_open)

    @unittest.skipUnless(shutil.which("chezmoi"), "renders with the real chezmoi")
    def test_34_windows_python_lf_renders_only_on_windows_and_checks_exit_code(self) -> None:
        template = ROOT / "home/.chezmoiscripts/run_onchange_after_34-windows-python-lf.py.tmpl"
        for os_name, expect_empty in (("linux", True), ("darwin", True), ("windows", False)):
            rendered = subprocess.run(
                [
                    "chezmoi",
                    "--source",
                    str(ROOT),
                    "execute-template",
                    "--override-data",
                    json.dumps({"chezmoi": {"os": os_name}}),
                    "--file",
                    str(template),
                ],
                capture_output=True,
                encoding="utf-8",
                check=True,
            ).stdout
            if expect_empty:
                self.assertEqual(rendered.strip(), "", os_name)
            else:
                compile(rendered, str(template), "exec")
                self.assertIn("check=True", rendered)


if __name__ == "__main__":
    unittest.main()
