import importlib.util
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
from types import ModuleType
from typing import Any, List, Optional
import unittest
from unittest import mock


# absolute(), not resolve(): mutator runs tests from a worker dir of symlinks, and
# resolving them would load the real installer instead of the mutated copy.
ROOT = Path(__file__).absolute().parents[1]
INSTALLER_PATH = ROOT / "home/dot_agents/install-skills.py"


def load_installer() -> ModuleType:
    if not INSTALLER_PATH.is_file():
        raise AssertionError(f"missing installer: {INSTALLER_PATH}")
    spec = importlib.util.spec_from_file_location("install_skills", INSTALLER_PATH)
    if spec is None or spec.loader is None:
        raise AssertionError(f"cannot load installer: {INSTALLER_PATH}")
    module = importlib.util.module_from_spec(spec)
    previous = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = previous
    return module


class SkillInstallerTest(unittest.TestCase):
    def write_lock(
        self,
        home: Path,
        names: List[str],
        skill_path: str = "skills/{name}/SKILL.md",
    ) -> None:
        lock_path = home / ".agents/skills-lock.json"
        lock_path.parent.mkdir(parents=True)
        lock_path.write_text(
            json.dumps(
                {
                    "version": 2,
                    "skills": {
                        name: {
                            "source": "owner/repository",
                            "sourceType": "github",
                            "commit": "test-commit",
                            "skillPath": skill_path.format(name=name),
                            "computedHash": "test-hash",
                        }
                        for name in names
                    },
                }
            ),
            encoding="utf-8",
        )

    def make_skill(self, stage: Path, name: str, body: str) -> None:
        skill = stage / ".agents/skills" / name
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text(
            f'---\nname: "{name}"\ndescription: "d"\n---\n\n{body}\n',
            encoding="utf-8",
        )

    def test_missing_npx_exits_before_installing(self) -> None:
        installer = load_installer()
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self.write_lock(home, ["alpha"])

            with mock.patch.object(installer.shutil, "which", return_value=None):
                with self.assertRaisesRegex(SystemExit, "npx"):
                    installer.install_skills(home)

            self.assertFalse((home / ".agents/skills").exists())

    def fake_which(self, command: str, path: Optional[str] = None) -> Any:
        for directory in (os.environ["PATH"] if path is None else path).split(":"):
            if directory in {"/mnt/c/scoop/nodejs", "/home/me/.nvs/default/bin"}:
                return f"{directory}/{command}"
        return None

    def test_wsl_ignores_windows_npx(self) -> None:
        installer = load_installer()
        calls: List[Any] = []
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self.write_lock(home, [])

            with mock.patch.object(installer.sys, "platform", "linux"), \
                    mock.patch.object(installer.shutil, "which", self.fake_which), \
                    mock.patch.dict(installer.os.environ, {
                        "PATH": "/mnt/c/scoop/nodejs:/home/me/.nvs/default/bin",
                    }):
                installer.install_skills(
                    home, runner=lambda command, **kwargs: calls.append(command)
                )

        self.assertEqual(calls[0][0], "/home/me/.nvs/default/bin/npx")

    def test_wsl_with_only_windows_npx_exits(self) -> None:
        installer = load_installer()
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self.write_lock(home, ["alpha"])

            with mock.patch.object(installer.sys, "platform", "linux"), \
                    mock.patch.object(installer.shutil, "which", self.fake_which), \
                    mock.patch.dict(installer.os.environ, {"PATH": "/mnt/c/scoop/nodejs"}):
                with self.assertRaisesRegex(SystemExit, "npx"):
                    installer.install_skills(home)

    def test_finds_npx_in_mise_shims_even_when_missing_from_path(self) -> None:
        installer = load_installer()
        calls: List[Any] = []
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self.write_lock(home, [])
            expected_shim = str(home / ".local/share/mise/shims")

            def which_mise(command: str, path: Optional[str] = None) -> Optional[str]:
                if path and path.startswith(expected_shim):
                    return f"{expected_shim}/{command}"
                return None

            with mock.patch.object(installer.sys, "platform", "linux"), \
                    mock.patch.object(installer.shutil, "which", which_mise), \
                    mock.patch.dict(installer.os.environ, {"PATH": "/usr/bin:/bin"}):
                installer.install_skills(
                    home, runner=lambda command, **kwargs: calls.append(command)
                )

        self.assertEqual(calls[0][0], f"{expected_shim}/npx")

    def test_darwin_finds_npx_in_zerobrew_or_homebrew(self) -> None:
        installer = load_installer()
        calls: List[Any] = []
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self.write_lock(home, [])

            def which_zb(command: str, path: Optional[str] = None) -> Optional[str]:
                entries = (path or "").split(":")
                if "/opt/zerobrew/prefix/bin" in entries:
                    return f"/opt/zerobrew/prefix/bin/{command}"
                return None

            with mock.patch.object(installer.sys, "platform", "darwin"), \
                    mock.patch.object(installer.shutil, "which", which_zb), \
                    mock.patch.dict(installer.os.environ, {"PATH": "/usr/bin:/bin"}):
                installer.install_skills(
                    home, runner=lambda command, **kwargs: calls.append(command)
                )

        self.assertEqual(calls[0][0], "/opt/zerobrew/prefix/bin/npx")

    def test_windows_finds_npx_in_mise_shims(self) -> None:
        installer = load_installer()
        calls: List[Any] = []
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self.write_lock(home, [])
            local_app = home / "AppData/Local"
            expected = str(local_app / "mise/shims")

            def which_win(command: str, path: Optional[str] = None) -> Optional[str]:
                if path and expected in path.split(";"):
                    return f"{expected}/{command}"
                return None

            with mock.patch.object(installer.sys, "platform", "win32"), \
                    mock.patch.object(installer.shutil, "which", which_win), \
                    mock.patch.dict(installer.os.environ, {"PATH": r"C:\Windows\System32", "LOCALAPPDATA": str(local_app)}):
                installer.install_skills(
                    home, runner=lambda command, **kwargs: calls.append(command)
                )

        self.assertEqual(calls[0][0], f"{expected}/npx")

    def test_windows_falls_back_to_home_appdata_when_localappdata_missing(self) -> None:
        installer = load_installer()
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            expected = str(home / "AppData/Local/mise/shims")
            with mock.patch.object(installer.sys, "platform", "win32"), \
                    mock.patch.dict(installer.os.environ, {"PATH": ""}, clear=True):
                dirs = installer._preferred_npx_dirs(home)
        self.assertEqual(dirs[0], expected)

    def test_installs_declared_skills_and_preserves_undeclared(self) -> None:
        installer = load_installer()
        calls: List[Any] = []

        def fake_runner(command: List[str], **kwargs: Any) -> None:
            calls.append((command, kwargs))
            stage = Path(kwargs["cwd"])
            staged_lock = json.loads(
                (stage / "skills-lock.json").read_text(encoding="utf-8")
            )
            self.assertEqual(set(staged_lock["skills"]), {"alpha", "beta"})
            for name in staged_lock["skills"]:
                skill = stage / ".agents/skills" / name
                skill.mkdir(parents=True)
                (skill / "SKILL.md").write_text(name, encoding="utf-8")

        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self.write_lock(home, ["alpha", "beta"])
            skills = home / ".agents/skills"
            (skills / "alpha").mkdir(parents=True)
            (skills / "alpha/obsolete.txt").write_text("old", encoding="utf-8")
            (skills / "local").mkdir()
            (skills / "local/SKILL.md").write_text("local", encoding="utf-8")

            installer.install_skills(
                home,
                npx_path="/fake/npx",
                runner=fake_runner,
            )

            self.assertEqual(len(calls), 1)
            command, kwargs = calls[0]
            self.assertEqual(
                command,
                ["/fake/npx", "--yes", "skills", "experimental_install"],
            )
            self.assertTrue(kwargs["check"])
            self.assertEqual((skills / "alpha/SKILL.md").read_text(), "alpha")
            self.assertFalse((skills / "alpha/obsolete.txt").exists())
            self.assertEqual((skills / "beta/SKILL.md").read_text(), "beta")
            self.assertEqual((skills / "local/SKILL.md").read_text(), "local")

    def test_incomplete_staging_does_not_replace_existing_skills(self) -> None:
        installer = load_installer()

        def fake_runner(command: List[str], **kwargs: Any) -> None:
            stage = Path(kwargs["cwd"])
            skill = stage / ".agents/skills/alpha"
            skill.mkdir(parents=True)
            (skill / "SKILL.md").write_text("new", encoding="utf-8")

        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self.write_lock(home, ["alpha", "beta"])
            existing = home / ".agents/skills/alpha/SKILL.md"
            existing.parent.mkdir(parents=True)
            existing.write_text("old", encoding="utf-8")

            with self.assertRaisesRegex(RuntimeError, "beta"):
                installer.install_skills(
                    home,
                    npx_path="/fake/npx",
                    runner=fake_runner,
                )

            self.assertEqual(existing.read_text(encoding="utf-8"), "old")

    def test_manual_skills_are_hidden_from_every_agent_menu(self) -> None:
        installer = load_installer()

        def fake_runner(command: List[str], **kwargs: Any) -> None:
            stage = Path(kwargs["cwd"])
            for name in ("alpha", "beta"):
                skill = stage / ".agents/skills" / name
                skill.mkdir(parents=True)
                (skill / "SKILL.md").write_text(
                    f'---\nname: "{name}"\ndescription: "d"\n---\n\n# {name}\n',
                    encoding="utf-8",
                )

        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self.write_lock(home, ["alpha", "beta"])
            (home / ".agents/manual-skills.json").write_text(
                json.dumps(["alpha"]), encoding="utf-8"
            )

            for _ in range(2):
                installer.install_skills(home, npx_path="/fake/npx", runner=fake_runner)

            skills = home / ".agents/skills"
            alpha = (skills / "alpha/SKILL.md").read_text(encoding="utf-8")
            self.assertEqual(alpha.count("disable-model-invocation: true"), 1)
            self.assertTrue(alpha.startswith("---\n"))
            self.assertIn("# alpha", alpha)
            self.assertEqual(
                (skills / "alpha/agents/openai.yaml").read_text(encoding="utf-8"),
                "policy:\n  allow_implicit_invocation: false\n",
            )
            self.assertNotIn(
                "disable-model-invocation",
                (skills / "beta/SKILL.md").read_text(encoding="utf-8"),
            )
            self.assertFalse((skills / "beta/agents").exists())

    def test_manual_skill_missing_from_lock_is_rejected(self) -> None:
        installer = load_installer()
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self.write_lock(home, ["alpha"])
            (home / ".agents/manual-skills.json").write_text(
                json.dumps(["ghost"]), encoding="utf-8"
            )

            with self.assertRaisesRegex(RuntimeError, "ghost"):
                installer.install_skills(
                    home, npx_path="/fake/npx", runner=lambda *a, **k: None
                )

    def test_rate_limited_install_is_retried(self) -> None:
        installer = load_installer()
        attempts: List[int] = []

        def flaky_runner(command: List[str], **kwargs: Any) -> None:
            attempts.append(1)
            if len(attempts) < 3:
                raise installer.subprocess.CalledProcessError(1, command)
            skill = Path(kwargs["cwd"]) / ".agents/skills/alpha"
            skill.mkdir(parents=True)
            (skill / "SKILL.md").write_text("alpha", encoding="utf-8")

        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self.write_lock(home, ["alpha"])
            with mock.patch.object(installer.time, "sleep") as sleep:
                installer.install_skills(home, npx_path="/fake/npx", runner=flaky_runner)

            self.assertEqual(len(attempts), 3)
            self.assertEqual(sleep.call_count, 2)
            self.assertTrue((home / ".agents/skills/alpha/SKILL.md").is_file())

    def test_install_gives_up_after_three_attempts(self) -> None:
        installer = load_installer()
        attempts: List[int] = []

        def failing_runner(command: List[str], **kwargs: Any) -> None:
            attempts.append(1)
            raise installer.subprocess.CalledProcessError(1, command)

        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self.write_lock(home, ["alpha"])
            with mock.patch.object(installer.time, "sleep"):
                with self.assertRaises(installer.subprocess.CalledProcessError):
                    installer.install_skills(
                        home, npx_path="/fake/npx", runner=failing_runner
                    )

        self.assertEqual(len(attempts), 3)

    def test_installs_docs_that_skills_link_to(self) -> None:
        installer = load_installer()
        fetched: List[Any] = []

        def fake_runner(command: List[str], **kwargs: Any) -> None:
            self.make_skill(
                Path(kwargs["cwd"]),
                "alpha",
                "Read [the adapter](../../docs/harness/claude-code.md).",
            )

        def fake_fetch(source: str, commit: str, path: str) -> bytes:
            fetched.append((source, commit, path))
            return b"adapter"

        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self.write_lock(home, ["alpha"])

            installer.install_skills(
                home, npx_path="/fake/npx", runner=fake_runner, fetch=fake_fetch
            )

            self.assertEqual(
                fetched,
                [("owner/repository", "test-commit", "docs/harness/claude-code.md")],
            )
            self.assertEqual(
                (home / ".agents/docs/harness/claude-code.md").read_bytes(),
                b"adapter",
            )

    def test_self_contained_skills_do_not_fetch_docs(self) -> None:
        installer = load_installer()
        fetched: List[Any] = []

        def fake_runner(command: List[str], **kwargs: Any) -> None:
            self.make_skill(
                Path(kwargs["cwd"]), "alpha", "Read [notes](references/notes.md)."
            )

        def fake_fetch(source: str, commit: str, path: str) -> bytes:
            fetched.append(path)
            raise AssertionError("docs must not be fetched")

        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self.write_lock(home, ["alpha"])

            installer.install_skills(
                home, npx_path="/fake/npx", runner=fake_runner, fetch=fake_fetch
            )

        self.assertEqual(fetched, [])
        self.assertFalse((home / ".agents/docs").exists())

    def test_link_escaping_the_config_dir_is_rejected(self) -> None:
        installer = load_installer()

        def fake_runner(command: List[str], **kwargs: Any) -> None:
            self.make_skill(
                Path(kwargs["cwd"]), "alpha", "Read [outside](../../../outside.md)."
            )

        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self.write_lock(home, ["alpha"])

            with self.assertRaisesRegex(RuntimeError, "escapes"):
                installer.install_skills(
                    home,
                    npx_path="/fake/npx",
                    runner=fake_runner,
                    fetch=lambda *args: b"",
                )

        self.assertFalse((home / "outside.md").exists())

    def test_failed_docs_install_keeps_existing_skills(self) -> None:
        installer = load_installer()

        def fake_runner(command: List[str], **kwargs: Any) -> None:
            self.make_skill(
                Path(kwargs["cwd"]),
                "alpha",
                "Read [the adapter](../../docs/harness/claude-code.md).",
            )

        def fake_fetch(source: str, commit: str, path: str) -> bytes:
            raise RuntimeError("network down")

        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self.write_lock(home, ["alpha"])
            existing = home / ".agents/skills/alpha/SKILL.md"
            existing.parent.mkdir(parents=True)
            existing.write_text("old", encoding="utf-8")

            with self.assertRaisesRegex(RuntimeError, "network down"):
                installer.install_skills(
                    home, npx_path="/fake/npx", runner=fake_runner, fetch=fake_fetch
                )

            self.assertEqual(existing.read_text(encoding="utf-8"), "old")

    def test_loading_installer_does_not_pollute_chezmoi_source(self) -> None:
        cache = INSTALLER_PATH.parent / "__pycache__"
        shutil.rmtree(cache, ignore_errors=True)

        load_installer()

        self.assertFalse(cache.exists())


if __name__ == "__main__":
    unittest.main()
