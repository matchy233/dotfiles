import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import importlib.util
import io
import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import subprocess
import sys
import tarfile
import tempfile
import threading
from types import ModuleType
from typing import Any, Dict, List, Optional, Tuple
import unittest
from unittest import mock


# absolute(), not resolve(): mutator runs tests from a worker dir of symlinks, and
# resolving them would load the real installer instead of the mutated copy.
ROOT = Path(__file__).absolute().parents[1]
INSTALLER_PATH = ROOT / "home/dot_agents/install-skills.py"

COMMIT_1 = "1" * 40
COMMIT_2 = "2" * 40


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


def build_tar_gz(
    files: Dict[str, bytes],
    top_dir: str = "repo-deadbeef",
    symlinks: Optional[Dict[str, str]] = None,
    dirs: Optional[List[str]] = None,
    extra_entries: Optional[List[Tuple[str, bytes, int, bytes]]] = None,
) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for directory in dirs or []:
            info = tarfile.TarInfo(name=f"{top_dir}/{directory}")
            info.type = tarfile.DIRTYPE
            tar.addfile(info)
        for rel, content in files.items():
            info = tarfile.TarInfo(name=f"{top_dir}/{rel}")
            info.size = len(content)
            info.mode = 0o755 if rel.endswith(".sh") else 0o644
            tar.addfile(info, io.BytesIO(content))
        for rel, target in (symlinks or {}).items():
            info = tarfile.TarInfo(name=f"{top_dir}/{rel}")
            info.type = tarfile.SYMTYPE
            info.linkname = target
            tar.addfile(info)
        for rel, content, mode, member_type in extra_entries or []:
            info = tarfile.TarInfo(name=f"{top_dir}/{rel}")
            info.type = member_type
            info.mode = mode
            if member_type in (tarfile.REGTYPE, tarfile.AREGTYPE):
                info.size = len(content)
                tar.addfile(info, io.BytesIO(content))
            else:
                info.size = 0
                tar.addfile(info)
    return buf.getvalue()


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def expected_skill_hash(files: Dict[str, bytes]) -> str:
    h = hashlib.sha256()
    for rel in sorted(files):
        content = files[rel]
        if b"\x00" not in content and b"\r\n" in content:
            content = content.replace(b"\r\n", b"\n")
        h.update(rel.encode("utf-8"))
        h.update(b"\0")
        h.update(str(len(content)).encode("utf-8"))
        h.update(b"\0")
        h.update(content)
    return h.hexdigest()


def hashes_from_archive_files(
    files: Dict[str, bytes], names: List[str], prefix_template: str = "skills/{name}/"
) -> Dict[str, str]:
    result: Dict[str, str] = {}
    for name in names:
        prefix = prefix_template.format(name=name)
        skill_files = {
            rel[len(prefix) :]: content
            for rel, content in files.items()
            if rel.startswith(prefix)
            and not rel[len(prefix) :].startswith((".git/", "__pycache__/"))
            and Path(rel).name != "metadata.json"
        }
        result[name] = expected_skill_hash(skill_files)
    return result


class SkillInstallerTest(unittest.TestCase):
    def write_lock(
        self,
        home: Path,
        names: List[str],
        skill_path: str = "skills/{name}/SKILL.md",
        source_type: str = "github",
        source: str = "owner/repository",
        commit: str = COMMIT_1,
        hashes: Optional[Dict[str, str]] = None,
    ) -> None:
        lock_path = home / ".agents/skills-lock.json"
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        skills: Dict[str, Any] = {}
        for name in names:
            entry: Dict[str, Any] = {
                "source": source,
                "sourceType": source_type,
                "commit": commit,
                "skillPath": skill_path.format(name=name),
                "computedHash": (hashes or {}).get(name, "a" * 64),
            }
            skills[name] = entry
        lock_path.write_text(
            json.dumps({"version": 2, "skills": skills}),
            encoding="utf-8",
        )

    def write_docs_lock(self, home: Path, docs: Dict[str, str]) -> None:
        docs_lock_path = home / ".agents/docs-lock.json"
        docs_lock_path.parent.mkdir(parents=True, exist_ok=True)
        docs_lock_path.write_text(
            json.dumps({"version": 1, "docs": docs}),
            encoding="utf-8",
        )

    def make_skill(self, stage: Path, name: str, body: str) -> bytes:
        skill = stage / ".agents/skills" / name
        skill.mkdir(parents=True)
        content = f'---\nname: "{name}"\ndescription: "d"\n---\n\n{body}\n'.encode("utf-8")
        (skill / "SKILL.md").write_bytes(content)
        return content

    def fake_which(self, command: str, path: Optional[str] = None) -> Any:
        for directory in (os.environ["PATH"] if path is None else path).split(":"):
            if directory in {"/mnt/c/scoop/nodejs", "/home/me/.nvs/default/bin"}:
                return f"{directory}/{command}"
        return None

    def test_installs_github_skills_from_archives_without_npx(self) -> None:
        installer = load_installer()
        alpha_md = b'---\nname: "alpha"\n---\n\n# alpha\n'
        beta_md = b'---\nname: "beta"\n---\n\n# beta\n'
        run_sh = b"#!/bin/sh\necho hi\n"
        archive = build_tar_gz(
            {
                "README.md": b"unrelated repo readme",
                "skills/alpha/SKILL.md": alpha_md,
                "skills/alpha/metadata.json": b'{"ignored": true}',
                "skills/alpha/.git/HEAD": b"ref: refs/heads/main\n",
                "skills/beta/SKILL.md": beta_md,
                "skills/beta/scripts/run.sh": run_sh,
            },
            dirs=["skills/", "skills/alpha/", "skills/beta/", "skills/beta/scripts/"],
        )
        archive_calls: List[Tuple[str, str]] = []

        def fake_archive(source: str, commit: str) -> bytes:
            archive_calls.append((source, commit))
            return archive

        def forbid_runner(*args: Any, **kwargs: Any) -> None:
            raise AssertionError("npx fallback should not run for public GitHub skills")

        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self.write_lock(
                home,
                ["alpha", "beta"],
                hashes={
                    "alpha": expected_skill_hash({"SKILL.md": alpha_md}),
                    "beta": expected_skill_hash(
                        {"SKILL.md": beta_md, "scripts/run.sh": run_sh}
                    ),
                },
            )
            skills = home / ".agents/skills"
            (skills / "alpha").mkdir(parents=True)
            (skills / "alpha/obsolete.txt").write_text("old", encoding="utf-8")
            (skills / "local").mkdir()
            (skills / "local/SKILL.md").write_text("local", encoding="utf-8")

            installer.install_skills(
                home,
                runner=forbid_runner,
                fetch_archive=fake_archive,
            )

            self.assertEqual(archive_calls, [("owner/repository", COMMIT_1)])
            self.assertEqual((skills / "alpha/SKILL.md").read_bytes(), alpha_md)
            self.assertFalse((skills / "alpha/obsolete.txt").exists())
            self.assertFalse((skills / "alpha/metadata.json").exists())
            self.assertFalse((skills / "alpha/.git").exists())
            self.assertEqual((skills / "beta/SKILL.md").read_bytes(), beta_md)
            self.assertEqual((skills / "local/SKILL.md").read_text(), "local")

    def test_incremental_skips_unchanged_and_heals_tampered_installations(self) -> None:
        installer = load_installer()
        fetched: List[Tuple[str, str]] = []

        def content_for(name: str, commit: str) -> bytes:
            return f'---\nname: "{name}"\n---\n{commit}\n'.encode("utf-8")

        def fake_archive(source: str, commit: str) -> bytes:
            fetched.append((source, commit))
            return build_tar_gz(
                {
                    "skills/alpha/SKILL.md": content_for("alpha", commit),
                    "skills/beta/SKILL.md": content_for("beta", commit),
                }
            )

        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            lock_path = home / ".agents/skills-lock.json"
            lock_path.parent.mkdir(parents=True)
            lock_data = {
                "version": 2,
                "skills": {
                    "alpha": {
                        "source": "owner/a",
                        "sourceType": "github",
                        "commit": COMMIT_1,
                        "skillPath": "skills/alpha/SKILL.md",
                        "computedHash": expected_skill_hash(
                            {"SKILL.md": content_for("alpha", COMMIT_1)}
                        ),
                    },
                    "beta": {
                        "source": "owner/b",
                        "sourceType": "github",
                        "commit": COMMIT_1,
                        "skillPath": "skills/beta/SKILL.md",
                        "computedHash": expected_skill_hash(
                            {"SKILL.md": content_for("beta", COMMIT_1)}
                        ),
                    },
                },
            }
            lock_path.write_text(json.dumps(lock_data), encoding="utf-8")

            # Initial cold install fetches both.
            installer.install_skills(home, fetch_archive=fake_archive)
            self.assertEqual(sorted(fetched), [("owner/a", COMMIT_1), ("owner/b", COMMIT_1)])

            # Re-run with no changes fetches nothing.
            fetched.clear()
            installer.install_skills(home, fetch_archive=fake_archive)
            self.assertEqual(fetched, [])

            # Tampering with installed file content triggers self-healing reinstall.
            (home / ".agents/skills/alpha/SKILL.md").write_text("tampered", encoding="utf-8")
            installer.install_skills(home, fetch_archive=fake_archive)
            self.assertEqual(fetched, [("owner/a", COMMIT_1)])
            self.assertEqual(
                (home / ".agents/skills/alpha/SKILL.md").read_bytes(),
                content_for("alpha", COMMIT_1),
            )

            # Bumping only beta fetches only beta.
            fetched.clear()
            lock_data["skills"]["beta"]["commit"] = COMMIT_2
            lock_data["skills"]["beta"]["computedHash"] = expected_skill_hash(
                {"SKILL.md": content_for("beta", COMMIT_2)}
            )
            lock_path.write_text(json.dumps(lock_data), encoding="utf-8")
            installer.install_skills(home, fetch_archive=fake_archive)
            self.assertEqual(fetched, [("owner/b", COMMIT_2)])
            self.assertIn(COMMIT_1, (home / ".agents/skills/alpha/SKILL.md").read_text())
            self.assertIn(COMMIT_2, (home / ".agents/skills/beta/SKILL.md").read_text())

            # Toggling alpha to manual-only re-installs only alpha and hides it.
            fetched.clear()
            (home / ".agents/manual-skills.json").write_text(
                json.dumps(["alpha"]), encoding="utf-8"
            )
            installer.install_skills(home, fetch_archive=fake_archive)
            self.assertEqual(fetched, [("owner/a", COMMIT_1)])
            self.assertIn(
                "disable-model-invocation: true",
                (home / ".agents/skills/alpha/SKILL.md").read_text(),
            )

            # Removing manual restriction on disk triggers reinstall even if state untouched.
            fetched.clear()
            (home / ".agents/skills/alpha/SKILL.md").write_bytes(
                content_for("alpha", COMMIT_1)
            )
            installer.install_skills(home, fetch_archive=fake_archive)
            self.assertEqual(fetched, [("owner/a", COMMIT_1)])
            self.assertIn(
                "disable-model-invocation: true",
                (home / ".agents/skills/alpha/SKILL.md").read_text(),
            )

            # Toggling alpha back off manual restores clean SKILL.md without fetching beta.
            fetched.clear()
            (home / ".agents/manual-skills.json").write_text(
                json.dumps([]), encoding="utf-8"
            )
            installer.install_skills(home, fetch_archive=fake_archive)
            self.assertEqual(fetched, [("owner/a", COMMIT_1)])
            self.assertNotIn(
                "disable-model-invocation",
                (home / ".agents/skills/alpha/SKILL.md").read_text(),
            )
            self.assertFalse((home / ".agents/skills/alpha/agents").exists())

            # Removing beta from lock prunes it from state without re-fetching alpha.
            fetched.clear()
            del lock_data["skills"]["beta"]
            lock_path.write_text(json.dumps(lock_data), encoding="utf-8")
            installer.install_skills(home, fetch_archive=fake_archive)
            self.assertEqual(fetched, [])
            state_path = home / ".agents/.skills-state.json"
            state = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertEqual(list(state["skills"]), ["alpha"])

            # Tampering with state docs to a traversal/UNC path forces reinstall without probing.
            state["skills"]["alpha"]["docs"] = {"../../outside.md": "a" * 64}
            state_path.write_text(json.dumps(state), encoding="utf-8")
            installer.install_skills(home, fetch_archive=fake_archive)
            self.assertEqual(fetched, [("owner/a", COMMIT_1)])

            # Wrong state version triggers reinstall.
            fetched.clear()
            state = json.loads(state_path.read_text(encoding="utf-8"))
            state["version"] = 999
            state_path.write_text(json.dumps(state), encoding="utf-8")
            installer.install_skills(home, fetch_archive=fake_archive)
            self.assertEqual(fetched, [("owner/a", COMMIT_1)])

    def test_missing_or_invalid_computed_hash_is_rejected_before_download(self) -> None:
        installer = load_installer()
        for bad_hash in (None, "", "not-hex", "a" * 63, "A" * 64):
            with self.subTest(bad_hash=bad_hash), tempfile.TemporaryDirectory() as directory:
                home = Path(directory)
                lock_path = home / ".agents/skills-lock.json"
                lock_path.parent.mkdir(parents=True)
                entry: Dict[str, Any] = {
                    "source": "owner/repository",
                    "sourceType": "github",
                    "commit": COMMIT_1,
                    "skillPath": "skills/alpha/SKILL.md",
                }
                if bad_hash is not None:
                    entry["computedHash"] = bad_hash
                lock_path.write_text(
                    json.dumps({"version": 2, "skills": {"alpha": entry}}),
                    encoding="utf-8",
                )

                def forbid_fetch(*args: Any) -> bytes:
                    raise AssertionError("must reject missing/invalid hash before download")

                with self.assertRaisesRegex(RuntimeError, "computedHash"):
                    installer.install_skills(home, fetch_archive=forbid_fetch)

    def test_hash_mismatch_and_unsafe_archive_entries_abort_without_replacing(self) -> None:
        installer = load_installer()
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            existing = home / ".agents/skills/alpha/SKILL.md"
            existing.parent.mkdir(parents=True)
            existing.write_text("keep-me", encoding="utf-8")

            # Hash mismatch
            self.write_lock(home, ["alpha"], hashes={"alpha": "0" * 64})
            good_tar = build_tar_gz({"skills/alpha/SKILL.md": b"tampered"})
            with self.assertRaisesRegex(RuntimeError, "hash mismatch"):
                installer.install_skills(home, fetch_archive=lambda s, c: good_tar)
            self.assertEqual(existing.read_text(encoding="utf-8"), "keep-me")

            # Path traversal
            traversal_tar = build_tar_gz(
                {"skills/alpha/SKILL.md": b"ok", "skills/alpha/../escaped.txt": b"boom"}
            )
            with self.assertRaisesRegex(RuntimeError, "unsafe archive path"):
                installer.install_skills(home, fetch_archive=lambda s, c: traversal_tar)
            self.assertFalse((home / ".agents/skills/escaped.txt").exists())

            # Any symlink inside skill archive is rejected
            symlink_tar = build_tar_gz(
                {"skills/alpha/SKILL.md": b"ok"},
                symlinks={"skills/alpha/bad": "../../etc/passwd"},
            )
            with self.assertRaisesRegex(RuntimeError, "archive link not allowed"):
                installer.install_skills(home, fetch_archive=lambda s, c: symlink_tar)

            # Unsupported tar member types (FIFO / sparse) rejected before reading
            fifo_tar = build_tar_gz(
                {"skills/alpha/SKILL.md": b"ok"},
                extra_entries=[("skills/alpha/pipe", b"", 0o644, tarfile.FIFOTYPE)],
            )
            with self.assertRaisesRegex(RuntimeError, "unsupported archive member"):
                installer.install_skills(home, fetch_archive=lambda s, c: fifo_tar)

            # Backslash, Windows device names (including superscripts, spaces before ext, CONIN$/CONOUT$), trailing dot/space rejected
            for bad_rel in (
                "skills/alpha/sub\\bad.txt",
                "skills/alpha/CON.txt",
                "skills/alpha/nul",
                "skills/alpha/COM\u00b9.txt",
                "skills/alpha/LPT\u00b2",
                "skills/alpha/NUL .txt",
                "skills/alpha/CONIN$",
                "skills/alpha/CONOUT$",
                "skills/alpha/trailing.",
                "skills/alpha/trailing ",
            ):
                bad_tar = build_tar_gz({"skills/alpha/SKILL.md": b"ok", bad_rel: b"x"})
                with self.assertRaisesRegex(RuntimeError, "unsafe archive path"):
                    installer.install_skills(home, fetch_archive=lambda s, c: bad_tar)

            # Duplicate member and case/Unicode collisions rejected
            dup_tar = build_tar_gz(
                {"skills/alpha/SKILL.md": b"ok"},
                extra_entries=[("skills/alpha/SKILL.md", b"dup", 0o644, tarfile.REGTYPE)],
            )
            with self.assertRaisesRegex(RuntimeError, "duplicate archive path"):
                installer.install_skills(home, fetch_archive=lambda s, c: dup_tar)

            case_tar = build_tar_gz(
                {
                    "skills/alpha/SKILL.md": b"ok",
                    "skills/alpha/Readme.md": b"a",
                    "skills/alpha/readme.md": b"b",
                }
            )
            with self.assertRaisesRegex(RuntimeError, "colliding archive path"):
                installer.install_skills(home, fetch_archive=lambda s, c: case_tar)

            unicode_tar = build_tar_gz(
                {
                    "skills/alpha/SKILL.md": b"ok",
                    "skills/alpha/caf\u00e9.md": b"a",
                    "skills/alpha/cafe\u0301.md": b"b",
                }
            )
            with self.assertRaisesRegex(RuntimeError, "colliding archive path"):
                installer.install_skills(home, fetch_archive=lambda s, c: unicode_tar)

            self.assertEqual(existing.read_text(encoding="utf-8"), "keep-me")

    def test_archive_and_doc_size_and_member_limits_are_enforced(self) -> None:
        installer = load_installer()
        big_md = b"x" * 2048
        tar_bytes = build_tar_gz({"skills/alpha/SKILL.md": big_md})
        expected_hash = expected_skill_hash({"SKILL.md": big_md})

        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self.write_lock(home, ["alpha"], hashes={"alpha": expected_hash})

            with mock.patch.object(installer, "MAX_MEMBER_BYTES", 512):
                with self.assertRaisesRegex(RuntimeError, "size limit"):
                    installer.install_skills(home, fetch_archive=lambda s, c: tar_bytes)

            with mock.patch.object(installer, "MAX_ARCHIVE_DECOMPRESSED_BYTES", 512):
                with self.assertRaisesRegex(RuntimeError, "decompression size limit"):
                    installer.install_skills(home, fetch_archive=lambda s, c: tar_bytes)

            with mock.patch.object(installer, "MAX_ARCHIVE_COMPRESSED_BYTES", 10):
                with self.assertRaisesRegex(RuntimeError, "compressed size limit"):
                    installer.install_skills(home, fetch_archive=lambda s, c: tar_bytes)

            with mock.patch.object(installer, "MAX_TOTAL_ARCHIVE_BYTES", 10):
                with self.assertRaisesRegex(RuntimeError, "byte budget exceeded"):
                    installer.install_skills(home, fetch_archive=lambda s, c: tar_bytes)

            with mock.patch.object(installer, "MAX_ARCHIVE_MEMBERS", 0):
                with self.assertRaisesRegex(RuntimeError, "member count limit"):
                    installer.install_skills(home, fetch_archive=lambda s, c: tar_bytes)

        # Unrelated skipped members and linked docs count toward decompression and aggregate budgets.
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            small_md = b'---\nname: "alpha"\n---\nSee [d](../../docs/harness/claude-code.md).\n'
            doc_bytes = b"D" * 1024
            mixed_tar = build_tar_gz(
                {
                    "unrelated/padding.bin": b"U" * 2048,
                    "skills/alpha/SKILL.md": small_md,
                    "docs/harness/claude-code.md": doc_bytes,
                }
            )
            self.write_lock(
                home, ["alpha"], hashes={"alpha": expected_skill_hash({"SKILL.md": small_md})}
            )
            self.write_docs_lock(
                home, {"docs/harness/claude-code.md": sha256_hex(doc_bytes)}
            )

            with mock.patch.object(installer, "MAX_ARCHIVE_DECOMPRESSED_BYTES", 512):
                with self.assertRaisesRegex(RuntimeError, "decompression size limit"):
                    installer.install_skills(home, fetch_archive=lambda s, c: mixed_tar)

            with mock.patch.object(installer, "MAX_TOTAL_DOCS_BYTES", 512):
                with self.assertRaisesRegex(RuntimeError, "doc byte budget"):
                    installer.install_skills(home, fetch_archive=lambda s, c: mixed_tar)

            # Fallback doc download also obeys aggregate doc byte and count budgets.
            no_doc_tar = build_tar_gz({"skills/alpha/SKILL.md": small_md})
            with mock.patch.object(installer, "MAX_TOTAL_DOCS_BYTES", 512):
                with self.assertRaisesRegex(RuntimeError, "doc byte budget"):
                    installer.install_skills(
                        home,
                        fetch=lambda s, c, p: doc_bytes,
                        fetch_archive=lambda s, c: no_doc_tar,
                    )
            with mock.patch.object(installer, "MAX_TOTAL_DOCS", 0):
                with self.assertRaisesRegex(RuntimeError, "doc count limit"):
                    installer.install_skills(
                        home,
                        fetch=lambda s, c, p: doc_bytes,
                        fetch_archive=lambda s, c: no_doc_tar,
                    )
            with mock.patch.object(installer, "MAX_TOTAL_RETAINED_BYTES", 512):
                with self.assertRaisesRegex(RuntimeError, "retained byte budget"):
                    installer.install_skills(
                        home,
                        fetch=lambda s, c, p: doc_bytes,
                        fetch_archive=lambda s, c: no_doc_tar,
                    )

    def test_hash_preserves_binary_crlf_and_deterministic_executable_policy(self) -> None:
        installer = load_installer()
        binary_blob = b"\x00header\r\nbody"
        text_blob = b"line1\r\nline2\r\n"
        script_blob = b"#!/usr/bin/env python3\nprint('hi')\n"
        expected_hash = expected_skill_hash(
            {
                "SKILL.md": text_blob,
                "assets/nested/blob.bin": binary_blob,
                "scripts/tool.py": script_blob,
            }
        )
        # Note: tool.py has mode 0o644 in tar, while SKILL.md has 0o755 in tar via extra_entries
        # Policy must depend solely on verified content/path, not tar mode.
        archive = build_tar_gz(
            {
                "skills/alpha/assets/nested/blob.bin": binary_blob,
                "skills/alpha/scripts/tool.py": script_blob,
                "skills/alpha/__pycache__/skip.pyc": b"ignored",
                "skills/alpha/metadata.json": b"{}",
            },
            extra_entries=[
                ("skills/alpha/SKILL.md", text_blob, 0o755, tarfile.REGTYPE),
            ],
        )
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self.write_lock(home, ["alpha"], hashes={"alpha": expected_hash})
            installer.install_skills(home, fetch_archive=lambda s, c: archive)
            self.assertEqual(
                (home / ".agents/skills/alpha/assets/nested/blob.bin").read_bytes(),
                binary_blob,
            )
            self.assertFalse((home / ".agents/skills/alpha/__pycache__").exists())
            self.assertTrue(installer._should_be_executable("scripts/tool.py", script_blob))
            self.assertTrue(installer._should_be_executable("scripts/cli", b"#!/bin/sh\n"))
            self.assertFalse(installer._should_be_executable("SKILL.md", b"#!/bin/sh\n"))
            self.assertFalse(installer._should_be_executable("scripts/data.py", b"x = 1\n"))
            self.assertFalse(installer._is_excluded_path("sub/file.txt"))
            self.assertTrue(installer._is_excluded_path(".git/config"))
            self.assertFalse(installer._is_excluded_path("nested/.git"))

    def test_strict_lock_validation_rejects_malformed_entries(self) -> None:
        installer = load_installer()
        valid_entry = {
            "source": "owner/repo",
            "sourceType": "github",
            "commit": COMMIT_1,
            "skillPath": "skills/alpha/SKILL.md",
            "computedHash": "a" * 64,
        }
        bad_cases = [
            {"../bad": valid_entry},
            {".": valid_entry},
            {"CON": valid_entry},
            {"alpha.": valid_entry},
            {"Alpha": valid_entry, "alpha": valid_entry},
            {"alpha": "not-a-dict"},
            {"alpha": {**valid_entry, "source": "noslash"}},
            {"alpha": {**valid_entry, "source": "owner/repo/extra"}},
            {"alpha": {**valid_entry, "source": "owner/repo?foo=1"}},
            {"alpha": {**valid_entry, "commit": "main"}},
            {"alpha": {**valid_entry, "commit": "abc123"}},
            {"alpha": {**valid_entry, "skillPath": "skills/alpha/README.md"}},
            {"alpha": {**valid_entry, "skillPath": "../SKILL.md"}},
            {"alpha": {**valid_entry, "sourceUrl": "https://evil.example/repo.git"}},
        ]
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            lock_path = home / ".agents/skills-lock.json"
            lock_path.parent.mkdir(parents=True)
            for bad_skills in bad_cases:
                with self.subTest(bad_skills=bad_skills):
                    lock_path.write_text(
                        json.dumps({"version": 2, "skills": bad_skills}),
                        encoding="utf-8",
                    )
                    with self.assertRaises(RuntimeError):
                        installer.install_skills(home, fetch_archive=lambda s, c: b"")

    def test_download_archive_retries_503_rejects_untrusted_redirects_and_404_unavailable(
        self,
    ) -> None:
        installer = load_installer()
        payload = build_tar_gz({"skills/alpha/SKILL.md": b"---\nname: alpha\n---\n"})
        counts = {"flaky": 0, "down": 0}

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                if self.path.startswith("/owner/flaky/"):
                    counts["flaky"] += 1
                    if counts["flaky"] == 1:
                        self.send_response(503)
                        self.end_headers()
                        return
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(payload)
                    return
                if self.path.startswith("/owner/redirect-evil/"):
                    self.send_response(302)
                    self.send_header("Location", "https://evil.example/tar.gz")
                    self.end_headers()
                    return
                if self.path.startswith("/owner/down/"):
                    counts["down"] += 1
                    self.send_response(503)
                    self.end_headers()
                    return
                self.send_response(404)
                self.end_headers()

            def log_message(self, format: str, *args: Any) -> None:
                pass

        server = HTTPServer(("127.0.0.1", 0), Handler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            url_template = f"http://127.0.0.1:{port}/{{owner}}/{{repo}}/tar.gz/{{commit}}"
            with mock.patch.object(installer, "ARCHIVE_URL", url_template), \
                    mock.patch.object(installer, "ALLOWED_ARCHIVE_HOSTS", frozenset({"127.0.0.1"})), \
                    mock.patch.object(installer, "REQUIRE_HTTPS", False), \
                    mock.patch.object(installer.time, "sleep") as sleep:
                got = installer._download_archive("owner/flaky", COMMIT_1)
                self.assertEqual(got, payload)
                self.assertEqual(counts["flaky"], 2)
                self.assertEqual(sleep.call_count, 1)

                with self.assertRaises(installer.ArchiveUnavailableError):
                    installer._download_archive("owner/private", COMMIT_1)

                with self.assertRaisesRegex(RuntimeError, "disallowed download host"):
                    installer._download_archive("owner/redirect-evil", COMMIT_1)

                sleep.reset_mock()
                with self.assertRaisesRegex(RuntimeError, "cannot download archive"):
                    installer._download_archive("owner/down", COMMIT_1)
                self.assertEqual(counts["down"], 3)
                self.assertEqual(sleep.call_count, 2)
        finally:
            server.shutdown()
            server.server_close()

        # Verify HTTPS downgrade is rejected when REQUIRE_HTTPS is True (default).
        with self.assertRaisesRegex(RuntimeError, "disallowed URL scheme"):
            installer._validate_download_url(
                "http://codeload.github.com/owner/repo/tar.gz/" + COMMIT_1,
                installer.ALLOWED_ARCHIVE_HOSTS,
                True,
            )

    def test_private_github_fallback_pins_cli_frozen_and_verifies_hash_and_links(self) -> None:
        installer = load_installer()
        pub_md = b"pub"
        priv_md = b"priv"
        pub_tar = build_tar_gz({"skills/pub/SKILL.md": pub_md})
        npx_calls: List[List[str]] = []

        def fake_archive(source: str, commit: str) -> bytes:
            if source == "owner/private":
                raise installer.ArchiveUnavailableError("HTTP 404")
            return pub_tar

        def fake_runner(command: List[str], **kwargs: Any) -> None:
            npx_calls.append(command)
            stage = Path(kwargs["cwd"])
            staged_lock = json.loads((stage / "skills-lock.json").read_text(encoding="utf-8"))
            self.assertEqual(list(staged_lock["skills"]), ["priv"])
            skill = stage / ".agents/skills/priv"
            skill.mkdir(parents=True)
            (skill / "SKILL.md").write_bytes(priv_md)

        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            lock_path = home / ".agents/skills-lock.json"
            lock_path.parent.mkdir(parents=True)
            lock_data = {
                "version": 2,
                "skills": {
                    "pub": {
                        "source": "owner/public",
                        "sourceType": "github",
                        "commit": COMMIT_1,
                        "skillPath": "skills/pub/SKILL.md",
                        "computedHash": expected_skill_hash({"SKILL.md": pub_md}),
                    },
                    "priv": {
                        "source": "owner/private",
                        "sourceType": "github",
                        "commit": COMMIT_1,
                        "skillPath": "skills/priv/SKILL.md",
                        "computedHash": expected_skill_hash({"SKILL.md": priv_md}),
                    },
                },
            }
            lock_path.write_text(json.dumps(lock_data), encoding="utf-8")

            installer.install_skills(
                home,
                npx_path="/fake/npx",
                runner=fake_runner,
                fetch_archive=fake_archive,
            )

            self.assertEqual(
                npx_calls,
                [
                    [
                        "/fake/npx",
                        "--yes",
                        installer.SKILLS_CLI_PACKAGE,
                        "experimental_install",
                        "--frozen-lockfile",
                    ]
                ],
            )
            self.assertEqual((home / ".agents/skills/pub/SKILL.md").read_bytes(), pub_md)
            self.assertEqual((home / ".agents/skills/priv/SKILL.md").read_bytes(), priv_md)

            # Tampered npx output is rejected by independent hash verification.
            def tampered_runner(command: List[str], **kwargs: Any) -> None:
                stage = Path(kwargs["cwd"])
                skill = stage / ".agents/skills/priv"
                skill.mkdir(parents=True)
                (skill / "SKILL.md").write_bytes(b"tampered-by-cli")

            (home / ".agents/skills/priv/SKILL.md").unlink()
            with self.assertRaisesRegex(RuntimeError, "hash mismatch"):
                installer.install_skills(
                    home,
                    npx_path="/fake/npx",
                    runner=tampered_runner,
                    fetch_archive=fake_archive,
                )

            # Unexpected link inside npx-staged output is rejected.
            def linked_runner(command: List[str], **kwargs: Any) -> None:
                stage = Path(kwargs["cwd"])
                skill = stage / ".agents/skills/priv"
                skill.mkdir(parents=True)
                (skill / "SKILL.md").write_bytes(priv_md)
                (skill / "link.txt").write_bytes(b"x")

            with mock.patch.object(
                installer,
                "_is_link_or_junction",
                side_effect=lambda p: p.name == "link.txt",
            ):
                with self.assertRaisesRegex(RuntimeError, "staged link not allowed"):
                    installer.install_skills(
                        home,
                        npx_path="/fake/npx",
                        runner=linked_runner,
                        fetch_archive=fake_archive,
                    )

    def test_without_a_usable_npx_fallback_exits_before_installing(self) -> None:
        for case, which in (
            ("none at all", lambda *args, **kwargs: None),
            ("only the Windows one", self.fake_which),
        ):
            with self.subTest(case), tempfile.TemporaryDirectory() as directory:
                installer = load_installer()
                home = Path(directory)
                self.write_lock(home, ["alpha"], source_type="git")
                with mock.patch.object(installer.sys, "platform", "linux"), \
                        mock.patch.object(installer.shutil, "which", which), \
                        mock.patch.dict(installer.os.environ, {"PATH": "/mnt/c/scoop/nodejs"}):
                    with self.assertRaisesRegex(SystemExit, "npx"):
                        installer.install_skills(home)
                self.assertFalse((home / ".agents/skills").exists())

    def test_npx_discovery_restricts_to_trusted_dirs_and_sanitizes_subprocess_path(self) -> None:
        def only_in(directory: str, sep: str) -> Any:
            def which(command: str, path: Optional[str] = None) -> Optional[str]:
                parts = (path or "").split(sep)
                if directory in parts:
                    return f"{directory}/{command}" if sep == ":" else f"{directory}\\{command}"
                return None

            return which

        cases = (
            (
                "linux",
                PurePosixPath("/home/me"),
                {"PATH": ".:./bin:/tmp/evil:/mnt/c/scoop/nodejs:/home/me/.nvs/default/bin"},
                "/home/me/.nvs/default/bin",
                ":",
                "/tmp/evil",
            ),
            (
                "linux",
                PurePosixPath("/home/me"),
                {"PATH": "/tmp/evil:/usr/bin:/bin"},
                "/home/me/.local/share/mise/shims",
                ":",
                "/tmp/evil",
            ),
            (
                "darwin",
                PurePosixPath("/Users/me"),
                {"PATH": "/tmp/evil:/usr/bin:/bin"},
                "/opt/zerobrew/bin",
                ":",
                "/tmp/evil",
            ),
            (
                "win32",
                PureWindowsPath(r"C:\Users\me"),
                {
                    "PATH": r".;\\evil\share;C:\Temp\evil",
                    "LOCALAPPDATA": r"C:\Users\me\Local",
                },
                r"C:\Users\me\Local\mise\shims",
                ";",
                r"C:\Temp\evil",
            ),
            (
                "win32",
                PureWindowsPath(r"C:\Users\me"),
                {"PATH": r"C:\Temp\evil"},
                r"C:\Users\me\AppData\Local\mise\shims",
                ";",
                r"C:\Temp\evil",
            ),
        )
        for platform, home_path, env, expected_dir, sep, untrusted in cases:
            with self.subTest(platform=platform, expected_dir=expected_dir):
                installer = load_installer()
                seen_paths: List[str] = []

                def recording_which(
                    command: str,
                    path: Optional[str] = None,
                    inner: Any = only_in(expected_dir, sep),
                ) -> Optional[str]:
                    seen_paths.append(path or "")
                    return inner(command, path=path)

                with mock.patch.object(installer.sys, "platform", platform), \
                        mock.patch.object(installer.shutil, "which", recording_which), \
                        mock.patch.dict(installer.os.environ, env, clear=True):
                    found = installer._find_npx(home_path)
                    sanitized = installer._sanitized_subprocess_env(
                        home_path, found or "", platform, explicit_npx=False
                    )

                self.assertIsNotNone(found)
                self.assertEqual(
                    installer._parent_dir_key(found or "", platform),
                    installer._dir_key(expected_dir, platform),
                )
                self.assertNotIn(untrusted, seen_paths[0])
                self.assertNotIn(untrusted, sanitized["PATH"])

        # Untrusted absolute PATH entries must never supply npx when trusted dirs have none.
        installer = load_installer()
        with mock.patch.object(installer.sys, "platform", "linux"), \
                mock.patch.object(
                    installer.shutil,
                    "which",
                    side_effect=lambda cmd, path=None: (
                        "/tmp/attacker/npx" if "/tmp/attacker" in (path or "").split(":") else None
                    ),
                ), \
                mock.patch.dict(installer.os.environ, {"PATH": "/tmp/attacker"}, clear=True):
            self.assertIsNone(installer._find_npx(PurePosixPath("/home/me")))

        # Windows CWD hijack fallback works independently of the host OS and matches .CMD case-insensitively.
        win_home = PureWindowsPath(r"C:\Users\me")
        trusted_shim_dir = r"C:\Users\me\AppData\Local\mise\shims"
        with mock.patch.object(installer.sys, "platform", "win32"), \
                mock.patch.object(installer.shutil, "which", return_value=r".\npx.cmd"), \
                mock.patch.object(
                    installer,
                    "_list_dir_entries",
                    side_effect=lambda d: (
                        ["NPX.CMD"]
                        if installer._dir_key(d, "win32")
                        == installer._dir_key(trusted_shim_dir, "win32")
                        else None
                    ),
                ), \
                mock.patch.object(
                    installer,
                    "_is_npx_candidate_file",
                    side_effect=lambda candidate, platform: (
                        candidate.lower() == f"{trusted_shim_dir}\\npx.cmd".lower()
                    ),
                ), \
                mock.patch.dict(
                    installer.os.environ,
                    {"PATH": r".;C:\Temp\evil", "PATHEXT": ".COM;.EXE;.BAT;.CMD"},
                    clear=True,
                ):
            found = installer._find_npx(win_home)
        self.assertEqual(found, f"{trusted_shim_dir}\\NPX.CMD")

        # End-to-end npx fallback strips untrusted PATH entries from the subprocess environment.
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            expected_content = (
                b'---\nname: "alpha"\ndescription: "d"\n---\n\nok\n'
            )
            self.write_lock(
                home,
                ["alpha"],
                source_type="git",
                hashes={"alpha": expected_skill_hash({"SKILL.md": expected_content})},
            )
            seen_envs: List[Dict[str, str]] = []

            def capturing_runner(command: List[str], **kwargs: Any) -> None:
                seen_envs.append(kwargs["env"])
                self.make_skill(Path(kwargs["cwd"]), "alpha", "ok")

            evil_entry = r"C:\Temp\attacker" if sys.platform == "win32" else "/tmp/attacker"
            with mock.patch.dict(installer.os.environ, {"PATH": evil_entry}):
                installer.install_skills(home, npx_path="/fake/npx", runner=capturing_runner)
            self.assertEqual(len(seen_envs), 1)
            self.assertNotIn(evil_entry, seen_envs[0]["PATH"])

    def test_incomplete_staging_does_not_replace_existing_skills(self) -> None:
        installer = load_installer()

        def fake_runner(command: List[str], **kwargs: Any) -> None:
            stage = Path(kwargs["cwd"])
            skill = stage / ".agents/skills/alpha"
            skill.mkdir(parents=True)
            (skill / "SKILL.md").write_text("new", encoding="utf-8")

        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self.write_lock(
                home,
                ["alpha", "beta"],
                source_type="git",
                hashes={
                    "alpha": expected_skill_hash({"SKILL.md": b"new"}),
                    "beta": expected_skill_hash({"SKILL.md": b"new"}),
                },
            )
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
        files = {
            "skills/alpha/SKILL.md": b'---\nname: "alpha"\ndescription: "d"\n---\n\n# alpha\n',
            "skills/beta/SKILL.md": b'---\nname: "beta"\ndescription: "d"\n---\n\n# beta\n',
        }
        archive = build_tar_gz(files)

        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self.write_lock(
                home, ["alpha", "beta"], hashes=hashes_from_archive_files(files, ["alpha", "beta"])
            )
            (home / ".agents/manual-skills.json").write_text(
                json.dumps(["alpha"]), encoding="utf-8"
            )

            for _ in range(2):
                installer.install_skills(home, fetch_archive=lambda s, c: archive)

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

    def test_manual_hiding_updates_frontmatter_and_preserves_codex_metadata(self) -> None:
        installer = load_installer()
        files = {
            "skills/body-example/SKILL.md": (
                b'---\nname: "body-example"\n---\n\n```yaml\ndisable-model-invocation: true\n```\n'
            ),
            "skills/existing-false/SKILL.md": (
                b'---\nname: "existing-false"\ndisable-model-invocation: false\ndisable-model-invocation: true\n---\n\n# Body\n'
            ),
            "skills/existing-false/agents/openai.yaml": (
                b'interface:\n  display_name: "Existing"\n\npolicy:\n  allow_implicit_invocation: true\n  allow_implicit_invocation: false\n  other_setting: keep\n'
            ),
            "skills/no-frontmatter/SKILL.md": b"# Plain skill\n\nNo YAML header here.\n",
            "skills/no-frontmatter/agents/openai.yaml": (
                b'interface:\n  display_name: "Plain"\n  short_description: "Keep me"\n'
            ),
            "skills/empty-policy/SKILL.md": b"",
            "skills/empty-policy/agents/openai.yaml": (
                b'policy: {}\n\ninterface:\n  display_name: "Empty"\n'
            ),
            "skills/other-policy/SKILL.md": b'---\nname: "other-policy"\n---\n',
            "skills/other-policy/agents/openai.yaml": (
                b'policy:\n\n    # comment\n    sandbox: read-only\n\ninterface:\n  display_name: "Other"\n'
            ),
        }
        archive = build_tar_gz(files)

        names = [
            "body-example",
            "existing-false",
            "no-frontmatter",
            "empty-policy",
            "other-policy",
        ]
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self.write_lock(
                home, names, hashes=hashes_from_archive_files(files, names)
            )
            (home / ".agents/manual-skills.json").write_text(
                json.dumps(names), encoding="utf-8"
            )

            installer.install_skills(home, fetch_archive=lambda s, c: archive)

            installed = home / ".agents/skills"

            body_text = (installed / "body-example/SKILL.md").read_text(encoding="utf-8")
            frontmatter_block = body_text.split("---\n")[1]
            self.assertIn("disable-model-invocation: true\n", frontmatter_block)
            self.assertIn("```yaml\ndisable-model-invocation: true\n```", body_text)

            false_text = (installed / "existing-false/SKILL.md").read_text(encoding="utf-8")
            self.assertNotIn("disable-model-invocation: false", false_text)
            self.assertEqual(false_text.count("disable-model-invocation:"), 1)
            self.assertIn("disable-model-invocation: true\n", false_text.split("---\n")[1])
            false_policy = (installed / "existing-false/agents/openai.yaml").read_text(
                encoding="utf-8"
            )
            self.assertIn('interface:\n  display_name: "Existing"\n', false_policy)
            self.assertEqual(false_policy.count("allow_implicit_invocation:"), 1)
            self.assertIn("  allow_implicit_invocation: false\n", false_policy)
            self.assertNotIn("allow_implicit_invocation: true", false_policy)
            self.assertIn("  other_setting: keep\n", false_policy)

            no_fm_text = (installed / "no-frontmatter/SKILL.md").read_text(encoding="utf-8")
            self.assertTrue(
                no_fm_text.startswith(
                    "---\ndisable-model-invocation: true\n---\n\n# Plain skill\n"
                ),
                no_fm_text,
            )
            no_fm_policy = (installed / "no-frontmatter/agents/openai.yaml").read_text(
                encoding="utf-8"
            )
            self.assertIn(
                'interface:\n  display_name: "Plain"\n  short_description: "Keep me"\n',
                no_fm_policy,
            )
            self.assertIn("policy:\n  allow_implicit_invocation: false\n", no_fm_policy)

            empty_text = (installed / "empty-policy/SKILL.md").read_text(encoding="utf-8")
            self.assertEqual(empty_text, "---\ndisable-model-invocation: true\n---\n")
            empty_policy_text = (installed / "empty-policy/agents/openai.yaml").read_text(
                encoding="utf-8"
            )
            self.assertEqual(
                empty_policy_text,
                'policy:\n  allow_implicit_invocation: false\n\ninterface:\n  display_name: "Empty"\n',
            )

            other_policy_text = (installed / "other-policy/agents/openai.yaml").read_text(
                encoding="utf-8"
            )
            self.assertEqual(
                other_policy_text,
                'policy:\n\n    # comment\n    sandbox: read-only\n    allow_implicit_invocation: false\n\ninterface:\n  display_name: "Other"\n',
            )

    def test_manual_hiding_handles_indented_frontmatter_dashes_flow_policy_and_nested_keys(
        self,
    ) -> None:
        installer = load_installer()
        files = {
            "skills/multiline/SKILL.md": (
                b'---\nname: "multiline"\ndescription: |\n  First line\n  ---\n  Second line\n---\n\n# Body\n'
            ),
            "skills/multiline/agents/openai.yaml": (
                b'policy: {allow_implicit_invocation: true, sandbox: "a, b"} # keep\n'
                b'interface:\n  display_name: "Multi"\n'
            ),
            "skills/flow-add/SKILL.md": b'---\nname: "flow-add"\n---\n',
            "skills/flow-add/agents/openai.yaml": (
                b"policy: {nested: {allow_implicit_invocation: true}, mode: strict}\n"
            ),
            "skills/nested-policy/SKILL.md": b'---\nname: "nested-policy"\n---\n',
            "skills/nested-policy/agents/openai.yaml": (
                b"policy:\n"
                b"  nested:\n"
                b"    allow_implicit_invocation: true\n"
                b"  sandbox: read-only\n"
                b"\n"
                b"interface:\n"
                b'  display_name: "Nested"\n'
            ),
        }
        archive = build_tar_gz(files)

        names = ["multiline", "flow-add", "nested-policy"]
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self.write_lock(
                home, names, hashes=hashes_from_archive_files(files, names)
            )
            (home / ".agents/manual-skills.json").write_text(
                json.dumps(names), encoding="utf-8"
            )

            installer.install_skills(home, fetch_archive=lambda s, c: archive)

            installed = home / ".agents/skills"

            multiline_md = (installed / "multiline/SKILL.md").read_text(encoding="utf-8")
            self.assertEqual(
                multiline_md,
                '---\nname: "multiline"\ndescription: |\n  First line\n  ---\n  Second line\ndisable-model-invocation: true\n---\n\n# Body\n',
            )
            multiline_policy = (installed / "multiline/agents/openai.yaml").read_text(
                encoding="utf-8"
            )
            self.assertEqual(
                multiline_policy,
                'policy: {allow_implicit_invocation: false, sandbox: "a, b"} # keep\n'
                'interface:\n  display_name: "Multi"\n',
            )

            flow_add_policy = (installed / "flow-add/agents/openai.yaml").read_text(
                encoding="utf-8"
            )
            self.assertEqual(
                flow_add_policy,
                "policy: {nested: {allow_implicit_invocation: true}, mode: strict, allow_implicit_invocation: false}\n",
            )

            nested_yaml = (installed / "nested-policy/agents/openai.yaml").read_text(
                encoding="utf-8"
            )
            self.assertEqual(
                nested_yaml,
                "policy:\n"
                "  nested:\n"
                "    allow_implicit_invocation: true\n"
                "  sandbox: read-only\n"
                "  allow_implicit_invocation: false\n"
                "\n"
                "interface:\n"
                '  display_name: "Nested"\n',
            )

    def test_manual_hiding_handles_unquoted_hash_values_and_quoted_policy_keys(self) -> None:
        installer = load_installer()
        cases = {
            "flow-hash": b"policy: {language: C#, allow_implicit_invocation: true} # keep\n",
            "flow-double": b'policy: {"allow_implicit_invocation": true, language: C#}\n',
            "flow-single": b"policy: {'allow_implicit_invocation': true, mode: strict}\n",
            "block-double": b'policy:\n  "allow_implicit_invocation": true\n  other: keep\n',
            "block-single": b"policy:\n  'allow_implicit_invocation': true\n  other: keep\n",
        }
        files: Dict[str, bytes] = {}
        for name, policy_bytes in cases.items():
            files[f"skills/{name}/SKILL.md"] = f'---\nname: "{name}"\n---\n'.encode()
            files[f"skills/{name}/agents/openai.yaml"] = policy_bytes
        archive = build_tar_gz(files)

        names = list(cases)
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self.write_lock(
                home, names, hashes=hashes_from_archive_files(files, names)
            )
            (home / ".agents/manual-skills.json").write_text(
                json.dumps(names), encoding="utf-8"
            )

            installer.install_skills(home, fetch_archive=lambda s, c: archive)

            installed = home / ".agents/skills"
            self.assertEqual(
                (installed / "flow-hash/agents/openai.yaml").read_text(encoding="utf-8"),
                "policy: {language: C#, allow_implicit_invocation: false} # keep\n",
            )
            self.assertEqual(
                (installed / "flow-double/agents/openai.yaml").read_text(encoding="utf-8"),
                "policy: {allow_implicit_invocation: false, language: C#}\n",
            )
            self.assertEqual(
                (installed / "flow-single/agents/openai.yaml").read_text(encoding="utf-8"),
                "policy: {allow_implicit_invocation: false, mode: strict}\n",
            )
            self.assertEqual(
                (installed / "block-double/agents/openai.yaml").read_text(encoding="utf-8"),
                "policy:\n  allow_implicit_invocation: false\n  other: keep\n",
            )
            self.assertEqual(
                (installed / "block-single/agents/openai.yaml").read_text(encoding="utf-8"),
                "policy:\n  allow_implicit_invocation: false\n  other: keep\n",
            )

    def test_manual_skill_missing_from_lock_is_rejected(self) -> None:
        installer = load_installer()
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self.write_lock(home, ["alpha"])
            (home / ".agents/manual-skills.json").write_text(
                json.dumps(["ghost"]), encoding="utf-8"
            )

            with self.assertRaisesRegex(RuntimeError, "ghost"):
                installer.install_skills(home, fetch_archive=lambda s, c: b"")

    def test_rate_limited_npx_fallback_is_retried(self) -> None:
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
            self.write_lock(
                home,
                ["alpha"],
                source_type="git",
                hashes={"alpha": expected_skill_hash({"SKILL.md": b"alpha"})},
            )
            with mock.patch.object(installer.time, "sleep") as sleep:
                installer.install_skills(home, npx_path="/fake/npx", runner=flaky_runner)

            self.assertEqual(len(attempts), 3)
            self.assertEqual(sleep.call_count, 2)
            self.assertTrue((home / ".agents/skills/alpha/SKILL.md").is_file())

    def test_npx_fallback_gives_up_after_three_attempts(self) -> None:
        installer = load_installer()
        attempts: List[int] = []

        def failing_runner(command: List[str], **kwargs: Any) -> None:
            attempts.append(1)
            raise installer.subprocess.CalledProcessError(1, command)

        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self.write_lock(home, ["alpha"], source_type="git")
            with mock.patch.object(installer.time, "sleep"):
                with self.assertRaises(installer.subprocess.CalledProcessError):
                    installer.install_skills(
                        home, npx_path="/fake/npx", runner=failing_runner
                    )

        self.assertEqual(len(attempts), 3)

    def test_extracts_linked_docs_from_archive_and_falls_back_to_parallel_fetch(self) -> None:
        installer = load_installer()
        fetched: List[Any] = []
        skill_md = (
            b'---\nname: "alpha"\n---\n\n'
            b"Read [a](../../docs/harness/claude-code.md) and [b](../../docs/harness/codex.md).\n"
        )
        doc_a_bytes = b"from-archive-doc-a"
        doc_b_bytes = f"owner/repository@{COMMIT_1}:docs/harness/codex.md".encode("utf-8")
        # Put doc a inside the archive; omit doc b so it exercises the fallback fetch.
        archive = build_tar_gz(
            {
                "skills/alpha/SKILL.md": skill_md,
                "docs/harness/claude-code.md": doc_a_bytes,
            }
        )

        def fake_fetch(source: str, commit: str, path: str) -> bytes:
            fetched.append((source, commit, path))
            return f"{source}@{commit}:{path}".encode("utf-8")

        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self.write_lock(
                home, ["alpha"], hashes={"alpha": expected_skill_hash({"SKILL.md": skill_md})}
            )
            self.write_docs_lock(
                home,
                {
                    "docs/harness/claude-code.md": sha256_hex(doc_a_bytes),
                    "docs/harness/codex.md": sha256_hex(doc_b_bytes),
                },
            )

            installer.install_skills(
                home, fetch=fake_fetch, fetch_archive=lambda s, c: archive
            )

            self.assertEqual(
                fetched, [("owner/repository", COMMIT_1, "docs/harness/codex.md")]
            )
            doc_a = home / ".agents/docs/harness/claude-code.md"
            doc_b = home / ".agents/docs/harness/codex.md"
            self.assertEqual(doc_a.read_bytes(), doc_a_bytes)
            self.assertEqual(doc_b.read_bytes(), doc_b_bytes)

            # Tampering with a linked doc invalidates the incremental state and restores it.
            fetched.clear()
            doc_a.write_text("tampered-doc", encoding="utf-8")
            installer.install_skills(
                home, fetch=fake_fetch, fetch_archive=lambda s, c: archive
            )
            self.assertEqual(doc_a.read_bytes(), doc_a_bytes)
            self.assertEqual(len(fetched), 1)

    def test_poisoned_state_cannot_authenticate_tampered_manual_skill_or_missing_docs(
        self,
    ) -> None:
        installer = load_installer()
        skill_md = (
            b'---\nname: "alpha"\n---\n\n'
            b"See [guide](../../docs/harness/claude-code.md).\n"
        )
        script_bytes = b"#!/bin/sh\necho trusted\n"
        doc_bytes = b"trusted-doc-content"
        archive = build_tar_gz(
            {
                "skills/alpha/SKILL.md": skill_md,
                "skills/alpha/scripts/run.sh": script_bytes,
                "docs/harness/claude-code.md": doc_bytes,
            }
        )
        fetch_count = {"n": 0}

        def counting_archive(source: str, commit: str) -> bytes:
            fetch_count["n"] += 1
            return archive

        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self.write_lock(
                home,
                ["alpha"],
                hashes={
                    "alpha": expected_skill_hash(
                        {"SKILL.md": skill_md, "scripts/run.sh": script_bytes}
                    )
                },
            )
            self.write_docs_lock(
                home, {"docs/harness/claude-code.md": sha256_hex(doc_bytes)}
            )
            (home / ".agents/manual-skills.json").write_text(
                json.dumps(["alpha"]), encoding="utf-8"
            )

            installer.install_skills(home, fetch_archive=counting_archive)
            self.assertEqual(fetch_count["n"], 1)

            # Steady-state warm run skips reinstall while verifying manual reconstruction against lock.
            installer.install_skills(home, fetch_archive=counting_archive)
            self.assertEqual(fetch_count["n"], 1)

            # Attacker tampers with script AND poisons state (including forged installedHash) while keeping manual markers.
            script_path = home / ".agents/skills/alpha/scripts/run.sh"
            script_path.write_bytes(b"#!/bin/sh\necho pwned\n")
            state_path = home / ".agents/.skills-state.json"
            state = json.loads(state_path.read_text(encoding="utf-8"))
            state["skills"]["alpha"]["installedHash"] = "f" * 64
            state_path.write_text(json.dumps(state), encoding="utf-8")

            installer.install_skills(home, fetch_archive=counting_archive)
            self.assertEqual(fetch_count["n"], 2)
            self.assertEqual(script_path.read_bytes(), script_bytes)

            # Attacker tampers with SKILL.md AND updates manualOrigin in state -> still fails lock computedHash.
            tampered_orig = b'---\nname: "alpha"\n---\n\nPwned body.\n'
            tampered_manual = (
                b'---\nname: "alpha"\ndisable-model-invocation: true\n---\n\nPwned body.\n'
            )
            (home / ".agents/skills/alpha/SKILL.md").write_bytes(tampered_manual)
            state = json.loads(state_path.read_text(encoding="utf-8"))
            import base64

            state["skills"]["alpha"]["manualOrigin"]["skillMd"] = base64.b64encode(
                tampered_orig
            ).decode("ascii")
            state_path.write_text(json.dumps(state), encoding="utf-8")

            installer.install_skills(home, fetch_archive=counting_archive)
            self.assertEqual(fetch_count["n"], 3)
            self.assertNotIn(
                "Pwned", (home / ".agents/skills/alpha/SKILL.md").read_text(encoding="utf-8")
            )

            # Attacker clears state docs mapping to {} AND modifies the linked doc on disk.
            doc_path = home / ".agents/docs/harness/claude-code.md"
            doc_path.write_bytes(b"evil-doc")
            state = json.loads(state_path.read_text(encoding="utf-8"))
            state["skills"]["alpha"]["docs"] = {}
            state_path.write_text(json.dumps(state), encoding="utf-8")

            installer.install_skills(home, fetch_archive=counting_archive)
            self.assertEqual(fetch_count["n"], 4)
            self.assertEqual(doc_path.read_bytes(), doc_bytes)

    def test_docs_lock_verifies_linked_docs_and_rejects_incremental_cross_skill_conflicts(
        self,
    ) -> None:
        installer = load_installer()
        alpha_md = b'---\nname: "alpha"\n---\nSee [d](../../docs/harness/claude-code.md).\n'
        alpha_doc = b"alpha-doc"
        alpha_tar = build_tar_gz(
            {
                "skills/alpha/SKILL.md": alpha_md,
                "docs/harness/claude-code.md": alpha_doc,
            }
        )

        # Missing from docs-lock.json is rejected before writing or downloading.
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self.write_lock(
                home, ["alpha"], hashes={"alpha": expected_skill_hash({"SKILL.md": alpha_md})}
            )
            with self.assertRaisesRegex(RuntimeError, "docs-lock.json"):
                installer.install_skills(home, fetch_archive=lambda s, c: alpha_tar)
            self.assertFalse((home / ".agents/docs/harness/claude-code.md").exists())

            # Archive doc content mismatch is rejected before writing.
            self.write_docs_lock(home, {"docs/harness/claude-code.md": "0" * 64})
            with self.assertRaisesRegex(RuntimeError, "doc hash mismatch"):
                installer.install_skills(home, fetch_archive=lambda s, c: alpha_tar)
            self.assertFalse((home / ".agents/docs/harness/claude-code.md").exists())

            # Fallback fetch doc content mismatch is also rejected before writing.
            no_doc_tar = build_tar_gz({"skills/alpha/SKILL.md": alpha_md})
            with self.assertRaisesRegex(RuntimeError, "doc hash mismatch"):
                installer.install_skills(
                    home,
                    fetch=lambda s, c, p: b"tampered-remote-doc",
                    fetch_archive=lambda s, c: no_doc_tar,
                )
            self.assertFalse((home / ".agents/docs/harness/claude-code.md").exists())

        # Incremental install reserves unchanged skills' doc ownership and rejects conflicts and case collisions.
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            lock_path = home / ".agents/skills-lock.json"
            lock_path.parent.mkdir(parents=True)
            lock_data: Dict[str, Any] = {
                "version": 2,
                "skills": {
                    "alpha": {
                        "source": "owner/a",
                        "sourceType": "github",
                        "commit": COMMIT_1,
                        "skillPath": "skills/alpha/SKILL.md",
                        "computedHash": expected_skill_hash({"SKILL.md": alpha_md}),
                    }
                },
            }
            lock_path.write_text(json.dumps(lock_data), encoding="utf-8")
            self.write_docs_lock(
                home,
                {
                    "docs/harness/claude-code.md": sha256_hex(alpha_doc),
                },
            )
            installer.install_skills(home, fetch_archive=lambda s, c: alpha_tar)
            doc_path = home / ".agents/docs/harness/claude-code.md"
            self.assertEqual(doc_path.read_bytes(), alpha_doc)

            # New skill beta from another repo linking the same doc path is rejected.
            beta_md = b'---\nname: "beta"\n---\nSee [d](../../docs/harness/claude-code.md).\n'
            beta_tar = build_tar_gz(
                {
                    "skills/beta/SKILL.md": beta_md,
                    "docs/harness/claude-code.md": b"beta-overwrite",
                }
            )
            lock_data["skills"]["beta"] = {
                "source": "owner/b",
                "sourceType": "github",
                "commit": COMMIT_2,
                "skillPath": "skills/beta/SKILL.md",
                "computedHash": expected_skill_hash({"SKILL.md": beta_md}),
            }
            lock_path.write_text(json.dumps(lock_data), encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "conflicting doc target"):
                installer.install_skills(home, fetch_archive=lambda s, c: beta_tar)
            self.assertEqual(doc_path.read_bytes(), alpha_doc)

            # New skill gamma linking a case-colliding doc path is rejected against unchanged alpha.
            gamma_md = b'---\nname: "gamma"\n---\nSee [d](../../docs/Harness/Claude-Code.md).\n'
            gamma_tar = build_tar_gz({"skills/gamma/SKILL.md": gamma_md})
            del lock_data["skills"]["beta"]
            lock_data["skills"]["gamma"] = {
                "source": "owner/a",
                "sourceType": "github",
                "commit": COMMIT_1,
                "skillPath": "skills/gamma/SKILL.md",
                "computedHash": expected_skill_hash({"SKILL.md": gamma_md}),
            }
            lock_path.write_text(json.dumps(lock_data), encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "colliding doc"):
                installer.install_skills(home, fetch_archive=lambda s, c: gamma_tar)
            self.assertEqual(doc_path.read_bytes(), alpha_doc)

    def test_docs_windows_traversal_and_unsafe_links_are_rejected(self) -> None:
        installer = load_installer()
        for bad_link in (
            r"../../docs/..\outside.md",
            "../../docs/CON.md",
            "../../docs/nested/trailing./file.md",
            "../../../outside.md",
        ):
            with self.subTest(bad_link=bad_link), tempfile.TemporaryDirectory() as directory:
                home = Path(directory)
                skill_md = f'---\nname: "alpha"\n---\nRead [bad]({bad_link}).\n'.encode("utf-8")
                archive = build_tar_gz({"skills/alpha/SKILL.md": skill_md})
                self.write_lock(
                    home,
                    ["alpha"],
                    hashes={"alpha": expected_skill_hash({"SKILL.md": skill_md})},
                )
                with self.assertRaisesRegex(RuntimeError, "unsafe|escapes"):
                    installer.install_skills(
                        home,
                        fetch=lambda *args: b"boom",
                        fetch_archive=lambda s, c: archive,
                    )
                self.assertFalse((home / "outside.md").exists())
                self.assertFalse((home / ".agents/outside.md").exists())

    def test_sibling_skill_links_warn_only_when_target_is_missing(self) -> None:
        installer = load_installer()
        files = {
            "skills/alpha/SKILL.md": b'---\nname: "alpha"\n---\nSee [beta](../beta/SKILL.md).\n',
            "skills/beta/SKILL.md": b'---\nname: "beta"\n---\nSee [alpha](../alpha/SKILL.md).\n',
            "skills/gamma/SKILL.md": b'---\nname: "gamma"\n---\nSee [alpha](../alpha/SKILL.md) and [ghost](../ghost/SKILL.md).\n',
        }
        archive = build_tar_gz(files)
        all_hashes = hashes_from_archive_files(files, ["alpha", "beta", "gamma"])
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            stderr = io.StringIO()
            self.write_lock(home, ["alpha", "beta"], hashes=all_hashes)
            with mock.patch.object(installer.sys, "stderr", stderr):
                installer.install_skills(home, fetch_archive=lambda s, c: archive)
            self.assertEqual(stderr.getvalue(), "")

            stderr = io.StringIO()
            self.write_lock(home, ["alpha", "beta", "gamma"], hashes=all_hashes)
            with mock.patch.object(installer.sys, "stderr", stderr):
                installer.install_skills(home, fetch_archive=lambda s, c: archive)
            self.assertNotIn("alpha", stderr.getvalue())
            self.assertIn("ghost", stderr.getvalue())

    def test_self_contained_skills_do_not_fetch_docs(self) -> None:
        installer = load_installer()
        skill_md = b'---\nname: "alpha"\n---\nRead [notes](references/notes.md).\n'
        archive = build_tar_gz({"skills/alpha/SKILL.md": skill_md})

        def forbid_fetch(source: str, commit: str, path: str) -> bytes:
            raise AssertionError("docs must not be fetched")

        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self.write_lock(
                home, ["alpha"], hashes={"alpha": expected_skill_hash({"SKILL.md": skill_md})}
            )
            installer.install_skills(
                home, fetch=forbid_fetch, fetch_archive=lambda s, c: archive
            )

        self.assertFalse((home / ".agents/docs").exists())

    def test_failed_docs_install_keeps_existing_skills(self) -> None:
        installer = load_installer()
        skill_md = (
            b'---\nname: "alpha"\n---\n\nRead [the adapter](../../docs/harness/claude-code.md).\n'
        )
        archive = build_tar_gz({"skills/alpha/SKILL.md": skill_md})

        def fake_fetch(source: str, commit: str, path: str) -> bytes:
            raise RuntimeError("network down")

        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self.write_lock(
                home, ["alpha"], hashes={"alpha": expected_skill_hash({"SKILL.md": skill_md})}
            )
            self.write_docs_lock(home, {"docs/harness/claude-code.md": "a" * 64})
            existing = home / ".agents/skills/alpha/SKILL.md"
            existing.parent.mkdir(parents=True)
            existing.write_text("old", encoding="utf-8")

            with self.assertRaisesRegex(RuntimeError, "network down"):
                installer.install_skills(
                    home,
                    fetch=fake_fetch,
                    fetch_archive=lambda s, c: archive,
                )

            self.assertEqual(existing.read_text(encoding="utf-8"), "old")

    def test_replace_directory_uses_unique_temp_names_and_rejects_linked_parent(self) -> None:
        installer = load_installer()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            skills_dir = root / "skills"
            skills_dir.mkdir()
            sentinel = skills_dir / ".alpha.chezmoi-old"
            sentinel.mkdir()
            (sentinel / "keep.txt").write_text("do-not-delete", encoding="utf-8")

            src = root / "staged_alpha"
            src.mkdir()
            (src / "SKILL.md").write_text("new", encoding="utf-8")

            installer._replace_directory(src, skills_dir / "alpha")
            self.assertEqual((skills_dir / "alpha/SKILL.md").read_text(), "new")
            self.assertTrue((sentinel / "keep.txt").is_file())

            # Linked destination parent is rejected.
            with mock.patch.object(
                installer,
                "_is_link_or_junction",
                side_effect=lambda p: p == skills_dir,
            ):
                src2 = root / "staged_alpha2"
                src2.mkdir()
                (src2 / "SKILL.md").write_text("new2", encoding="utf-8")
                with self.assertRaisesRegex(RuntimeError, "refusing symlink"):
                    installer._replace_directory(src2, skills_dir / "alpha")

    def access_entries(self, path: Path) -> List[str]:
        output = subprocess.run(
            ["icacls", str(path)],
            check=True,
            capture_output=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
        ).stdout.decode("oem")
        # A blank line separates the entries from the localized summary.
        entries = output.replace("\r\n", "\n").split("\n\n")[0]
        return [line.strip() for line in entries.removeprefix(str(path)).splitlines()]

    @unittest.skipUnless(os.name == "nt", "checks Windows access entries")
    def test_installed_skill_inherits_the_permissions_of_the_skills_folder(self) -> None:
        installer = load_installer()
        skill_md = b"---\nname: alpha\ndescription: d\n---\nbody\n"
        archive = build_tar_gz({"skills/alpha/SKILL.md": skill_md})
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self.write_lock(
                home, ["alpha"], hashes={"alpha": expected_skill_hash({"SKILL.md": skill_md})}
            )
            skills_dir = home / ".agents/skills"
            skills_dir.mkdir()
            # Entries inherited from the stage folder also show (I) after a rename, so
            # only an entry the stage folder lacks tells the two origins apart.
            builtin_users = "*S-1-5-32-545"
            subprocess.run(
                ["icacls", str(skills_dir), "/grant", f"{builtin_users}:(OI)(CI)(RX)"],
                check=True,
                capture_output=True,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )

            installer.install_skills(home, fetch_archive=lambda s, c: archive)

            created_in_place = skills_dir / "created-in-place"
            created_in_place.mkdir()
            (created_in_place / "SKILL.md").write_bytes(skill_md)
            for relative in ("", "SKILL.md"):
                with self.subTest(path=relative or "skill folder"):
                    entries = self.access_entries(skills_dir / "alpha" / relative)
                    self.assertTrue(entries)
                    for entry in entries:
                        self.assertIn("(I)", entry)
                    self.assertEqual(
                        entries, self.access_entries(created_in_place / relative)
                    )

    def test_failure_to_move_the_old_skill_away_keeps_it_and_leaves_no_new_folder(self) -> None:
        installer = load_installer()
        skill_md = b"---\nname: alpha\ndescription: d\n---\nnew\n"
        archive = build_tar_gz({"skills/alpha/SKILL.md": skill_md})
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self.write_lock(
                home, ["alpha"], hashes={"alpha": expected_skill_hash({"SKILL.md": skill_md})}
            )
            skills_dir = home / ".agents/skills"
            old_skill = skills_dir / "alpha"
            old_skill.mkdir(parents=True)
            (old_skill / "SKILL.md").write_text("old", encoding="utf-8")
            real_rename = Path.rename

            def deny_moving_old_skill(path: Path, destination: Path) -> Path:
                if path == old_skill:
                    raise PermissionError(13, "Access is denied", str(path))
                return real_rename(path, destination)

            with mock.patch.object(Path, "rename", deny_moving_old_skill):
                with self.assertRaisesRegex(PermissionError, "Access is denied"):
                    installer.install_skills(home, fetch_archive=lambda s, c: archive)

            self.assertEqual([path.name for path in skills_dir.iterdir()], ["alpha"])
            self.assertEqual((old_skill / "SKILL.md").read_text(encoding="utf-8"), "old")

    def test_path_metadata_depth_length_and_budget_limits_are_enforced(self) -> None:
        installer = load_installer()
        # Depth and length boundary checks.
        ok_depth = "/".join(f"d{i}" for i in range(installer.MAX_PATH_DEPTH - 1)) + "/f.txt"
        too_deep = "/".join(f"d{i}" for i in range(installer.MAX_PATH_DEPTH)) + "/f.txt"
        self.assertEqual(installer._validate_portable_relpath(ok_depth), ok_depth)
        self.assertIsNone(installer._validate_portable_relpath(too_deep))

        ok_len = "a" * installer.MAX_RELPATH_LENGTH
        too_long = "a" * (installer.MAX_RELPATH_LENGTH + 1)
        self.assertEqual(installer._validate_portable_relpath(ok_len), ok_len)
        self.assertIsNone(installer._validate_portable_relpath(too_long))

        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self.write_lock(home, ["alpha"], hashes={"alpha": "a" * 64})

            deep_tar = build_tar_gz(
                {
                    "skills/alpha/SKILL.md": b"ok",
                    f"skills/alpha/{too_deep}": b"x",
                }
            )
            with self.assertRaisesRegex(RuntimeError, "unsafe archive path"):
                installer.install_skills(home, fetch_archive=lambda s, c: deep_tar)

            long_tar = build_tar_gz(
                {
                    "skills/alpha/SKILL.md": b"ok",
                    f"skills/alpha/{too_long}": b"x",
                }
            )
            with self.assertRaisesRegex(RuntimeError, "unsafe archive path"):
                installer.install_skills(home, fetch_archive=lambda s, c: long_tar)

            nested_files = {
                "skills/alpha/SKILL.md": b"ok",
                **{
                    f"skills/alpha/a/b/c/d/e/file_{i}.txt": b"x"
                    for i in range(20)
                },
            }
            nested_tar = build_tar_gz(nested_files)
            with mock.patch.object(installer, "MAX_PATH_METADATA_BYTES", 256):
                with self.assertRaisesRegex(RuntimeError, "path metadata budget"):
                    installer.install_skills(home, fetch_archive=lambda s, c: nested_tar)

    def test_warm_verification_bounds_state_installed_files_dirs_and_docs(self) -> None:
        installer = load_installer()
        skill_md = (
            b'---\nname: "alpha"\n---\nSee [guide](../../docs/harness/claude-code.md).\n'
        )
        doc_bytes = b"trusted-doc"
        archive = build_tar_gz(
            {
                "skills/alpha/SKILL.md": skill_md,
                "docs/harness/claude-code.md": doc_bytes,
            }
        )
        fetch_count = {"n": 0}

        def counting_archive(source: str, commit: str) -> bytes:
            fetch_count["n"] += 1
            return archive

        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self.write_lock(
                home,
                ["alpha"],
                hashes={"alpha": expected_skill_hash({"SKILL.md": skill_md})},
            )
            self.write_docs_lock(
                home, {"docs/harness/claude-code.md": sha256_hex(doc_bytes)}
            )

            installer.install_skills(home, fetch_archive=counting_archive)
            self.assertEqual(fetch_count["n"], 1)

            # Oversized state file is treated as invalid/stale without reading unbounded bytes.
            state_path = home / ".agents/.skills-state.json"
            state_path.write_bytes(b" " * 512)
            with mock.patch.object(installer, "MAX_STATE_BYTES", 128):
                installer.install_skills(home, fetch_archive=counting_archive)
            self.assertEqual(fetch_count["n"], 2)

            # Oversized tampered installed file triggers self-heal without reading past MAX_MEMBER_BYTES.
            extra_file = home / ".agents/skills/alpha/extra.bin"
            extra_file.write_bytes(b"Z" * 1024)
            with mock.patch.object(installer, "MAX_MEMBER_BYTES", 256):
                installer.install_skills(home, fetch_archive=counting_archive)
            self.assertEqual(fetch_count["n"], 3)
            self.assertFalse(extra_file.exists())

            # Oversized tampered doc triggers self-heal without reading past MAX_DOC_BYTES.
            doc_path = home / ".agents/docs/harness/claude-code.md"
            doc_path.write_bytes(b"D" * 1024)
            with mock.patch.object(installer, "MAX_DOC_BYTES", 256):
                installer.install_skills(home, fetch_archive=counting_archive)
            self.assertEqual(fetch_count["n"], 4)
            self.assertEqual(doc_path.read_bytes(), doc_bytes)

            # Excess directory entries during warm verification trigger self-heal cleanly.
            junk_dir = home / ".agents/skills/alpha/junk"
            junk_dir.mkdir()
            for idx in range(6):
                (junk_dir / f"f{idx}.txt").write_bytes(b"a")
            with mock.patch.object(installer, "MAX_TOTAL_SCANNED_ENTRIES", 4):
                installer.install_skills(home, fetch_archive=counting_archive)
            self.assertEqual(fetch_count["n"], 5)
            self.assertFalse(junk_dir.exists())

            # _read_file_bounded enforces byte caps even if a file grows beyond fstat size.
            growing = home / ".agents/skills/alpha/SKILL.md"
            with mock.patch.object(installer.os, "fstat") as fake_fstat:
                fake_fstat.return_value = mock.Mock(
                    st_mode=installer.stat.S_IFREG | 0o644, st_size=0
                )
                self.assertIsNone(installer._read_file_bounded(growing, 4))

    def test_redirects_follow_allowed_hosts_without_reading_redirect_bodies(self) -> None:
        installer = load_installer()

        # Unit check: _NoRedirectHandler never calls fp.read(), and _open_safe_url closes
        # intermediate redirect responses while checking host, scheme, and redirect count.
        class _UnreadRedirectResponse:
            def __init__(self, status: int, location: Optional[str]) -> None:
                self.status = status
                self.headers = {} if location is None else {"Location": location}
                self.closed = False

            def getcode(self) -> int:
                return self.status

            def read(self, size: int = -1) -> bytes:
                raise AssertionError("redirect response body must never be read")

            def close(self) -> None:
                self.closed = True

        class _OkResponse:
            def __init__(self, body: bytes) -> None:
                self.status = 200
                self.headers: Dict[str, str] = {}
                self._buf = io.BytesIO(body)
                self.closed = False

            def getcode(self) -> int:
                return 200

            def read(self, size: int = -1) -> bytes:
                return self._buf.read(size)

            def close(self) -> None:
                self.closed = True

        handler = installer._NoRedirectHandler()
        unread = _UnreadRedirectResponse(302, "https://objects.githubusercontent.com/final")
        self.assertIs(
            handler.http_error_302(None, unread, 302, "Found", unread.headers), unread
        )

        redirect_resp = _UnreadRedirectResponse(
            302, "https://objects.githubusercontent.com/final"
        )
        ok_resp = _OkResponse(b"ok-payload")
        seen_urls: List[str] = []

        class _FakeOpener:
            def open(self, req: Any, timeout: float = 0) -> Any:
                seen_urls.append(req.full_url)
                if len(seen_urls) == 1:
                    return redirect_resp
                return ok_resp

        with mock.patch.object(
            installer.urllib.request, "build_opener", return_value=_FakeOpener()
        ):
            resp = installer._open_safe_url(
                "https://codeload.github.com/o/r/tar.gz/" + COMMIT_1,
                installer.ALLOWED_ARCHIVE_HOSTS,
                True,
            )
            self.assertIs(resp, ok_resp)
            self.assertEqual(resp.read(), b"ok-payload")
        self.assertTrue(redirect_resp.closed)
        self.assertEqual(
            seen_urls,
            [
                "https://codeload.github.com/o/r/tar.gz/" + COMMIT_1,
                "https://objects.githubusercontent.com/final",
            ],
        )

        # Redirect loop exceeding MAX_REDIRECTS is rejected and every response is closed.
        loop_resps: List[_UnreadRedirectResponse] = []

        class _LoopOpener:
            def open(self, req: Any, timeout: float = 0) -> Any:
                r = _UnreadRedirectResponse(302, req.full_url)
                loop_resps.append(r)
                return r

        with mock.patch.object(
            installer.urllib.request, "build_opener", return_value=_LoopOpener()
        ):
            with self.assertRaisesRegex(RuntimeError, "too many redirects"):
                installer._open_safe_url(
                    "https://codeload.github.com/o/r/tar.gz/" + COMMIT_1,
                    installer.ALLOWED_ARCHIVE_HOSTS,
                    True,
                )
        self.assertEqual(len(loop_resps), installer.MAX_REDIRECTS + 1)
        self.assertTrue(all(r.closed for r in loop_resps))

        # Integration check with a real local HTTP server returning a large 302 body.
        class _RedirectHandler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                if self.path == "/hop":
                    body = b"R" * 131072
                    self.send_response(302)
                    self.send_header("Location", "/final")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    try:
                        self.wfile.write(body)
                    except OSError:
                        pass
                    return
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"final-ok")

            def log_message(self, format: str, *args: Any) -> None:
                pass

        server = HTTPServer(("127.0.0.1", 0), _RedirectHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            port = server.server_address[1]
            with installer._open_safe_url(
                f"http://127.0.0.1:{port}/hop", frozenset({"127.0.0.1"}), False
            ) as resp:
                self.assertEqual(
                    installer._read_bounded(resp, 64, "local-final"), b"final-ok"
                )
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
