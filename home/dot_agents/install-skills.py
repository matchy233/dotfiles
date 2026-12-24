#!/usr/bin/env python3

import base64
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import gzip
import hashlib
import io
import json
import os
from pathlib import Path, PurePath, PurePosixPath, PureWindowsPath
import posixpath
import re
import secrets
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
from typing import Any, Callable, Dict, FrozenSet, Iterator, List, Optional, Set, Tuple
import unicodedata
import urllib.error
import urllib.parse
import urllib.request


Runner = Callable[..., Any]
Fetcher = Callable[[str, str, str], bytes]
ArchiveFetcher = Callable[[str, str], bytes]

# Skills installed from the same package link into that package's docs/ tree,
# for example ../../docs/harness/claude-code.md. Only the skills/ directory is
# installed by default, so those links break unless the docs come along.
LINK_TARGET = re.compile(r"\]\((\.[^)\s#]+)")
FRONTMATTER_KEY = re.compile(
    r"""^(?:disable-model-invocation|"disable-model-invocation"|'disable-model-invocation')[ \t]*:"""
)
POLICY_HEADER = re.compile(r"^policy[ \t]*:(.*)$")
_POLICY_KEY_NAME = (
    r"""(?:allow_implicit_invocation|"allow_implicit_invocation"|'allow_implicit_invocation')"""
)
POLICY_KEY = re.compile(rf"^([ \t]+){_POLICY_KEY_NAME}[ \t]*:")
FLOW_POLICY_KEY = re.compile(rf"^{_POLICY_KEY_NAME}[ \t]*:")
FLOW_TOKEN = re.compile(
    r'"(?:\\.|[^"\\])*"|\'(?:\'\'|[^\'])*\'|[{}[\],]|(?:^|(?<=[ \t]))#[^\r\n]*'
)
TOP_LEVEL_KEY = re.compile(r"^[^\s#]")

GITHUB_SOURCE = re.compile(r"^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$")
COMMIT_SHA = re.compile(r"^[0-9a-f]{40}$")
SHA256_HEX = re.compile(r"^[0-9a-f]{64}$")

WINDOWS_RESERVED_NAMES = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        "CONIN$",
        "CONOUT$",
        *(
            f"COM{i}"
            for i in ("1", "2", "3", "4", "5", "6", "7", "8", "9", "\u00b9", "\u00b2", "\u00b3")
        ),
        *(
            f"LPT{i}"
            for i in ("1", "2", "3", "4", "5", "6", "7", "8", "9", "\u00b9", "\u00b2", "\u00b3")
        ),
    }
)
WINDOWS_INVALID_CHARS = frozenset('<>:"/\\|?*')
EXECUTABLE_SUFFIXES = frozenset(
    {"", ".sh", ".bash", ".zsh", ".py", ".mjs", ".js", ".ts"}
)

INTERNET_TIMEOUT_SECONDS = 60
ARCHIVE_WORKERS = 8
ARCHIVE_RETRY_DELAYS = (2, 5)
STATE_VERSION = 3
STATE_FILENAME = ".skills-state.json"
DOCS_LOCK_FILENAME = "docs-lock.json"
LOCK_FILENAME = ".skills-install.lock"
SKILLS_CLI_PACKAGE = "skills@1.12.2"

READ_CHUNK_SIZE = 65536
MAX_REDIRECTS = 5
MAX_RELPATH_LENGTH = 512
MAX_PATH_DEPTH = 32
MAX_PATH_METADATA_BYTES = 16 * 1024 * 1024
MAX_STATE_BYTES = 16 * 1024 * 1024
MAX_ARCHIVE_COMPRESSED_BYTES = 50 * 1024 * 1024
MAX_TOTAL_ARCHIVE_BYTES = 200 * 1024 * 1024
MAX_ARCHIVE_DECOMPRESSED_BYTES = 100 * 1024 * 1024
MAX_TOTAL_DECOMPRESSED_BYTES = 512 * 1024 * 1024
MAX_TOTAL_RETAINED_BYTES = 100 * 1024 * 1024
MAX_TOTAL_RETAINED_FILES = 20_000
MAX_TOTAL_SCANNED_ENTRIES = 50_000
MAX_MEMBER_BYTES = 20 * 1024 * 1024
MAX_ARCHIVE_MEMBERS = 20_000
MAX_SKILL_FILES = 5_000
MAX_DOC_BYTES = 2 * 1024 * 1024
MAX_TOTAL_DOCS = 200
MAX_TOTAL_DOCS_BYTES = 20 * 1024 * 1024

EXCLUDE_FILES = frozenset({"metadata.json"})
EXCLUDE_DIRS = frozenset({".git", "__pycache__", "__pypackages__"})
FINGERPRINT_FIELDS = ("source", "sourceType", "commit", "skillPath", "computedHash")
FORWARDED_LOCK_FIELDS = (
    "source",
    "sourceType",
    "commit",
    "skillPath",
    "computedHash",
    "installMode",
)

REQUIRE_HTTPS = True
ALLOWED_ARCHIVE_HOSTS = frozenset(
    {"codeload.github.com", "github.com", "objects.githubusercontent.com"}
)
ALLOWED_DOCS_HOSTS = frozenset({"raw.githubusercontent.com"})

DOCS_HOSTS = ("https://raw.githubusercontent.com/{owner}/{repo}/{commit}/{path}",)
ARCHIVE_URL = "https://codeload.github.com/{owner}/{repo}/tar.gz/{commit}"


class ArchiveUnavailableError(RuntimeError):
    """Raised when a GitHub tarball cannot be fetched anonymously (e.g. private repo)."""


class _ByteBudget:
    def __init__(self, limit: int, kind: str = "byte budget") -> None:
        self._limit = limit
        self._kind = kind
        self._used = 0
        self._lock = threading.Lock()

    def consume(self, count: int, label: str) -> None:
        with self._lock:
            self._used += count
            if self._used > self._limit:
                raise RuntimeError(f"{self._kind} exceeded for {label}")


class _InstallBudgets:
    def __init__(self) -> None:
        self.archive_bytes = _ByteBudget(MAX_TOTAL_ARCHIVE_BYTES, "download byte budget")
        self.decompressed_bytes = _ByteBudget(
            MAX_TOTAL_DECOMPRESSED_BYTES, "decompression byte budget"
        )
        self.retained_bytes = _ByteBudget(
            MAX_TOTAL_RETAINED_BYTES, "retained byte budget"
        )
        self.retained_files = _ByteBudget(
            MAX_TOTAL_RETAINED_FILES, "retained file count limit"
        )
        self.scanned_entries = _ByteBudget(
            MAX_TOTAL_SCANNED_ENTRIES, "directory scan limit"
        )
        self.path_metadata_bytes = _ByteBudget(
            MAX_PATH_METADATA_BYTES, "path metadata budget"
        )
        self.doc_bytes = _ByteBudget(MAX_TOTAL_DOCS_BYTES, "doc byte budget")
        self.doc_count = _ByteBudget(MAX_TOTAL_DOCS, "doc count limit")


class _BoundedStream:
    def __init__(
        self,
        stream: Any,
        max_bytes: int,
        label: str,
        budget: Optional[_ByteBudget] = None,
    ) -> None:
        self._stream = stream
        self._remaining = max_bytes
        self._label = label
        self._budget = budget

    def read(self, size: int = -1) -> bytes:
        to_read = (
            self._remaining + 1
            if size is None or size < 0
            else min(size, self._remaining + 1)
        )
        data = self._stream.read(to_read)
        if not data:
            return b""
        if len(data) > self._remaining:
            raise RuntimeError(f"decompression size limit exceeded for {self._label}")
        self._remaining -= len(data)
        if self._budget is not None:
            self._budget.consume(len(data), self._label)
        return data


def _charge_path_metadata(
    budget: _ByteBudget, raw: str, norm: str, label: str
) -> None:
    budget.consume(len(raw.encode("utf-8")) + len(norm.encode("utf-8")), label)


class _DocOwnershipRegistry:
    def __init__(self, metadata_budget: Optional[_ByteBudget] = None) -> None:
        self._owners: Dict[str, Tuple[str, Tuple[str, str, str]]] = {}
        self._dir_norms: Dict[str, str] = {}
        self._metadata_budget = metadata_budget or _ByteBudget(
            MAX_PATH_METADATA_BYTES, "path metadata budget"
        )

    def register(self, installed: str, owner: Tuple[str, str, str]) -> bool:
        norm = _norm_collision_key(installed)
        if norm in self._dir_norms:
            raise RuntimeError(f"colliding doc target {installed!r}")
        parts = installed.split("/")
        for depth in range(1, len(parts)):
            prefix = "/".join(parts[:depth])
            prefix_norm = _norm_collision_key(prefix)
            if prefix_norm in self._owners:
                raise RuntimeError(f"colliding doc target {installed!r}")
            existing_dir = self._dir_norms.get(prefix_norm)
            if existing_dir is not None and existing_dir != prefix:
                raise RuntimeError(f"colliding doc directory {installed!r}")
        existing = self._owners.get(norm)
        if existing is not None:
            existing_path, existing_owner = existing
            if existing_path != installed:
                raise RuntimeError(f"colliding doc target {installed!r}")
            if existing_owner != owner:
                raise RuntimeError(f"conflicting doc target {installed!r}")
            return False
        for depth in range(1, len(parts)):
            prefix = "/".join(parts[:depth])
            prefix_norm = _norm_collision_key(prefix)
            if prefix_norm not in self._dir_norms:
                _charge_path_metadata(self._metadata_budget, prefix, prefix_norm, installed)
                self._dir_norms[prefix_norm] = prefix
        _charge_path_metadata(self._metadata_budget, installed, norm, installed)
        self._owners[norm] = (installed, owner)
        return True


class _PathRegistry:
    def __init__(self, metadata_budget: Optional[_ByteBudget] = None) -> None:
        self._files: Set[str] = set()
        self._file_norms: Set[str] = set()
        self._dir_norms: Dict[str, str] = {}
        self._metadata_budget = metadata_budget or _ByteBudget(
            MAX_PATH_METADATA_BYTES, "path metadata budget"
        )

    def add(self, safe_rel: str, skill_name: str) -> None:
        if safe_rel in self._files:
            raise RuntimeError(f"duplicate archive path in {skill_name}: {safe_rel!r}")
        norm = _norm_collision_key(safe_rel)
        if norm in self._file_norms or norm in self._dir_norms:
            raise RuntimeError(f"colliding archive path in {skill_name}: {safe_rel!r}")
        parts = safe_rel.split("/")
        for depth in range(1, len(parts)):
            prefix = "/".join(parts[:depth])
            prefix_norm = _norm_collision_key(prefix)
            if prefix_norm in self._file_norms:
                raise RuntimeError(
                    f"colliding archive path in {skill_name}: {safe_rel!r}"
                )
            existing = self._dir_norms.get(prefix_norm)
            if existing is not None and existing != prefix:
                raise RuntimeError(
                    f"colliding directory path in {skill_name}: {safe_rel!r}"
                )
            if existing is None:
                _charge_path_metadata(self._metadata_budget, prefix, prefix_norm, skill_name)
                self._dir_norms[prefix_norm] = prefix
        _charge_path_metadata(self._metadata_budget, safe_rel, norm, skill_name)
        self._files.add(safe_rel)
        self._file_norms.add(norm)


def _norm_collision_key(path: str) -> str:
    return unicodedata.normalize("NFC", path).casefold()


def _validate_portable_segment(segment: str) -> bool:
    if not segment or segment in {".", ".."} or segment.endswith((".", " ")):
        return False
    if any(ord(c) < 0x20 or ord(c) == 0x7F or c in WINDOWS_INVALID_CHARS for c in segment):
        return False
    return segment.partition(".")[0].rstrip(" ").upper() not in WINDOWS_RESERVED_NAMES


def _validate_portable_relpath(raw: str) -> Optional[str]:
    if (
        not isinstance(raw, str)
        or not raw
        or len(raw) > MAX_RELPATH_LENGTH
        or "\\" in raw
        or "\x00" in raw
        or raw.startswith("/")
        or raw.endswith("/")
    ):
        return None
    parts = raw.split("/")
    if len(parts) > MAX_PATH_DEPTH or not all(
        _validate_portable_segment(part) for part in parts
    ):
        return None
    return "/".join(parts)


def _is_link_or_junction(path: Path) -> bool:
    if path.is_symlink():
        return True
    is_junction = getattr(path, "is_junction", None)
    if callable(is_junction) and is_junction():
        return True
    if os.name == "nt":
        try:
            attrs = os.lstat(path).st_file_attributes
        except (OSError, AttributeError):
            return False
        return bool(attrs & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))
    return False


def _ensure_unlinked_dir(root: Path, relative: Optional[Path] = None) -> Path:
    if _is_link_or_junction(root):
        raise RuntimeError(f"refusing symlink or junction directory: {root}")
    root.mkdir(parents=True, exist_ok=True)
    if _is_link_or_junction(root) or not root.is_dir():
        raise RuntimeError(f"invalid directory path: {root}")
    current = root
    if relative is not None:
        for part in relative.parts:
            current = current / part
            if _is_link_or_junction(current):
                raise RuntimeError(f"refusing symlink or junction directory: {current}")
            current.mkdir(exist_ok=True)
            if _is_link_or_junction(current) or not current.is_dir():
                raise RuntimeError(f"invalid directory path: {current}")
    return current


@contextmanager
def _install_lock(agents_dir: Path) -> Iterator[None]:
    _ensure_unlinked_dir(agents_dir)
    lock_path = agents_dir / LOCK_FILENAME
    if _is_link_or_junction(lock_path):
        raise RuntimeError(f"refusing symlink lock file: {lock_path}")
    flags = os.O_CREAT | os.O_RDWR
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    fd = os.open(str(lock_path), flags, 0o600)
    try:
        if os.name == "nt":
            import msvcrt

            os.lseek(fd, 0, os.SEEK_SET)
            if os.fstat(fd).st_size == 0:
                os.write(fd, b"0")
            os.lseek(fd, 0, os.SEEK_SET)
            deadline = time.monotonic() + INTERNET_TIMEOUT_SECONDS
            while True:
                try:
                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise RuntimeError(f"timed out waiting for lock: {lock_path}")
                    time.sleep(0.05)
        else:
            import fcntl

            fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            yield
        finally:
            if os.name == "nt":
                import msvcrt

                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def _is_valid_github_source(source: Any) -> bool:
    if not isinstance(source, str) or not GITHUB_SOURCE.fullmatch(source):
        return False
    owner, repo = source.split("/", 1)
    return owner not in {".", ".."} and repo not in {".", ".."}


def _validate_github_entry(name: str, entry: Dict[str, Any]) -> None:
    if not _is_valid_github_source(entry.get("source")):
        raise RuntimeError(f"invalid GitHub source for {name}: {entry.get('source')!r}")
    commit = entry.get("commit")
    if not isinstance(commit, str) or not COMMIT_SHA.fullmatch(commit):
        raise RuntimeError(f"invalid commit SHA for {name}: {commit!r}")
    if "sourceUrl" in entry:
        raise RuntimeError(f"unexpected sourceUrl override for GitHub skill {name}")


def _validate_non_github_entry(name: str, entry: Dict[str, Any]) -> None:
    source = entry.get("source")
    if not isinstance(source, str) or not source or any(ord(c) < 0x20 for c in source):
        raise RuntimeError(f"invalid source for {name}: {source!r}")
    if "sourceUrl" in entry:
        source_url = entry["sourceUrl"]
        if not isinstance(source_url, str) or not source_url.startswith("https://"):
            raise RuntimeError(f"invalid sourceUrl for {name}: {source_url!r}")


def _validate_lock_entry(name: str, entry: Any) -> None:
    if not isinstance(entry, dict):
        raise RuntimeError(f"invalid skill name in lock: {name!r}")
    computed_hash = entry.get("computedHash")
    if not isinstance(computed_hash, str) or not SHA256_HEX.fullmatch(computed_hash):
        raise RuntimeError(f"invalid or missing computedHash for {name}")
    skill_path = entry.get("skillPath")
    if (
        not isinstance(skill_path, str)
        or _validate_portable_relpath(skill_path) != skill_path
        or not (skill_path == "SKILL.md" or skill_path.endswith("/SKILL.md"))
    ):
        raise RuntimeError(f"invalid skillPath for {name}: {skill_path!r}")
    source_type = entry.get("sourceType")
    if not isinstance(source_type, str) or not source_type:
        raise RuntimeError(f"invalid sourceType for {name}: {source_type!r}")
    if source_type == "github":
        _validate_github_entry(name, entry)
    else:
        _validate_non_github_entry(name, entry)


def _load_lock(lock_path: Path) -> Tuple[Dict[str, Any], Dict[str, Dict[str, Any]], List[str]]:
    data: Dict[str, Any] = json.loads(lock_path.read_text(encoding="utf-8"))
    skills = data.get("skills")
    if not isinstance(skills, dict):
        raise RuntimeError(f"invalid skills lock: {lock_path}")

    names = sorted(skills)
    seen_norms: Set[str] = set()
    for name in names:
        if not isinstance(name, str) or not _validate_portable_segment(name):
            raise RuntimeError(f"invalid skill name in lock: {name!r}")
        norm = _norm_collision_key(name)
        if norm in seen_norms:
            raise RuntimeError(f"colliding skill name in lock: {name!r}")
        seen_norms.add(norm)
        _validate_lock_entry(name, skills[name])
    return data, skills, names


def _load_manual_names(manual_path: Path, declared: List[str]) -> List[str]:
    if not manual_path.is_file():
        return []
    names = json.loads(manual_path.read_text(encoding="utf-8"))
    if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
        raise RuntimeError(f"invalid manual skills list: {manual_path}")
    unknown = [name for name in names if name not in declared]
    if unknown:
        raise RuntimeError(f"manual skills missing from the lock: {', '.join(unknown)}")
    return names


def _load_docs_lock(docs_lock_path: Path) -> Dict[str, str]:
    if _is_link_or_junction(docs_lock_path):
        raise RuntimeError(f"refusing symlink docs lock: {docs_lock_path}")
    if not docs_lock_path.is_file():
        return {}
    data = json.loads(docs_lock_path.read_text(encoding="utf-8"))
    if (
        not isinstance(data, dict)
        or data.get("version") != 1
        or not isinstance(data.get("docs"), dict)
    ):
        raise RuntimeError(f"invalid docs lock: {docs_lock_path}")
    registry = _PathRegistry()
    verified: Dict[str, str] = {}
    for rel, digest in data["docs"].items():
        if (
            not isinstance(rel, str)
            or not rel.startswith("docs/")
            or _validate_portable_relpath(rel) != rel
            or not isinstance(digest, str)
            or not SHA256_HEX.fullmatch(digest)
        ):
            raise RuntimeError(f"invalid doc lock entry: {rel!r}")
        registry.add(rel, DOCS_LOCK_FILENAME)
        verified[rel] = digest
    return verified


def _skill_fingerprint(entry: Dict[str, Any], is_manual: bool) -> Dict[str, Any]:
    fp: Dict[str, Any] = {field: entry.get(field) for field in FINGERPRINT_FIELDS}
    fp["manual"] = is_manual
    return fp


def _read_file_bounded(
    path: Path,
    max_bytes: int,
    budgets: Tuple[_ByteBudget, ...] = (),
) -> Optional[bytes]:
    if _is_link_or_junction(path):
        return None
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(str(path), flags)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > max_bytes:
            return None
        with os.fdopen(fd, "rb") as handle:
            fd = -1
            return _read_bounded(handle, max_bytes, str(path), budgets=budgets)
    except (OSError, RuntimeError):
        return None
    finally:
        if fd >= 0:
            os.close(fd)


def _load_state(state_path: Path) -> Dict[str, Dict[str, Any]]:
    raw = _read_file_bounded(state_path, MAX_STATE_BYTES)
    if raw is None:
        return {}
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return {}
    if not isinstance(data, dict) or data.get("version") != STATE_VERSION:
        return {}
    skills = data.get("skills")
    return skills if isinstance(skills, dict) else {}


def _save_state(state_path: Path, skills_state: Dict[str, Dict[str, Any]]) -> None:
    _ensure_unlinked_dir(state_path.parent)
    if _is_link_or_junction(state_path):
        raise RuntimeError(f"refusing symlink state file: {state_path}")
    payload = (
        json.dumps(
            {"version": STATE_VERSION, "skills": skills_state},
            indent=2,
            sort_keys=True,
        )
        + "\n"
    )
    fd, tmp_name = tempfile.mkstemp(prefix=".skills-state-", dir=state_path.parent)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
        os.replace(tmp_path, state_path)
    except Exception:
        _remove_path(tmp_path)
        raise


def _should_be_executable(rel: str, content: bytes) -> bool:
    return (
        content.startswith(b"#!")
        and b"\x00" not in content
        and Path(rel).suffix.lower() in EXECUTABLE_SUFFIXES
    )


def _verify_unlinked_ancestors(root: Path, rel_path: str) -> Optional[Path]:
    current = root
    if _is_link_or_junction(current) or not current.is_dir():
        return None
    parts = rel_path.split("/")
    for part in parts[:-1]:
        current = current / part
        if _is_link_or_junction(current) or not current.is_dir():
            return None
    target = current / parts[-1]
    if _is_link_or_junction(target) or not target.is_file():
        return None
    return target


def _try_consume(budget: _ByteBudget, count: int, label: str) -> bool:
    try:
        budget.consume(count, label)
    except RuntimeError:
        return False
    return True


def _read_installed_file(
    entry: os.DirEntry[str],
    skill_dir: Path,
    remaining_bytes: int,
    file_count: int,
    budgets: _InstallBudgets,
) -> Optional[Tuple[str, bytes]]:
    if (
        not entry.is_file(follow_symlinks=False)
        or file_count >= MAX_SKILL_FILES
        or not _try_consume(budgets.retained_files, 1, skill_dir.name)
    ):
        return None
    entry_path = Path(entry.path)
    rel = entry_path.relative_to(skill_dir).as_posix()
    if _validate_portable_relpath(rel) != rel:
        return None
    if not _try_consume(budgets.path_metadata_bytes, len(rel.encode("utf-8")), rel):
        return None
    max_file_bytes = min(MAX_MEMBER_BYTES, remaining_bytes)
    if max_file_bytes < 0:
        return None
    content = _read_file_bounded(
        entry_path, max_file_bytes, budgets=(budgets.retained_bytes,)
    )
    if content is None:
        return None
    if os.name != "nt":
        try:
            is_exec = bool(entry.stat(follow_symlinks=False).st_mode & 0o111)
        except OSError:
            return None
        if is_exec != _should_be_executable(rel, content):
            return None
    return rel, content


def _queue_installed_dir(
    entry_path: Path,
    skill_dir: Path,
    depth: int,
    stack: List[Tuple[Path, int]],
) -> bool:
    if depth + 1 >= MAX_PATH_DEPTH:
        return False
    rel = entry_path.relative_to(skill_dir).as_posix()
    if _validate_portable_relpath(rel) != rel:
        return False
    stack.append((entry_path, depth + 1))
    return True


def _read_installed_files(
    skill_dir: Path, budgets: _InstallBudgets
) -> Optional[Dict[str, bytes]]:
    files: Dict[str, bytes] = {}
    stack = [(skill_dir, 0)]
    visited = 0
    skill_bytes = 0
    while stack:
        current, depth = stack.pop()
        try:
            scanner = os.scandir(current)
        except OSError:
            return None
        with scanner as entries:
            for entry in entries:
                visited += 1
                if visited > MAX_ARCHIVE_MEMBERS or not _try_consume(
                    budgets.scanned_entries, 1, skill_dir.name
                ):
                    return None
                entry_path = Path(entry.path)
                if _is_link_or_junction(entry_path):
                    return None
                if entry.is_dir(follow_symlinks=False):
                    if not _queue_installed_dir(entry_path, skill_dir, depth, stack):
                        return None
                    continue
                loaded = _read_installed_file(
                    entry,
                    skill_dir,
                    MAX_ARCHIVE_DECOMPRESSED_BYTES - skill_bytes,
                    len(files),
                    budgets,
                )
                if loaded is None:
                    return None
                skill_bytes += len(loaded[1])
                files[loaded[0]] = loaded[1]
    return files


def _encode_manual_origin(files: Dict[str, bytes]) -> Dict[str, Optional[str]]:
    policy = files.get("agents/openai.yaml")
    return {
        "skillMd": base64.b64encode(files["SKILL.md"]).decode("ascii"),
        "openaiYaml": None if policy is None else base64.b64encode(policy).decode("ascii"),
    }


def _decode_b64_text_bytes(raw: Any) -> Optional[bytes]:
    if not isinstance(raw, str) or len(raw) > MAX_MEMBER_BYTES * 2:
        return None
    try:
        decoded = base64.b64decode(raw.encode("ascii"), validate=True)
        if len(decoded) > MAX_MEMBER_BYTES:
            return None
        decoded.decode("utf-8")
    except (UnicodeError, ValueError):
        return None
    return decoded


def _reconstruct_manual_origin(
    files: Dict[str, bytes], manual_origin: Any
) -> Optional[Dict[str, bytes]]:
    if not isinstance(manual_origin, dict) or "agents/openai.yaml" not in files:
        return None
    orig_skill = _decode_b64_text_bytes(manual_origin.get("skillMd"))
    if orig_skill is None:
        return None
    raw_policy = manual_origin.get("openaiYaml")
    orig_policy = None if raw_policy is None else _decode_b64_text_bytes(raw_policy)
    if raw_policy is not None and orig_policy is None:
        return None
    expected_skill = _set_frontmatter_flag(orig_skill.decode("utf-8")).encode("utf-8")
    expected_policy = _set_openai_policy(
        "" if orig_policy is None else orig_policy.decode("utf-8")
    ).encode("utf-8")
    if files["SKILL.md"] != expected_skill or files["agents/openai.yaml"] != expected_policy:
        return None
    reconstructed = dict(files)
    reconstructed["SKILL.md"] = orig_skill
    if orig_policy is None:
        reconstructed.pop("agents/openai.yaml", None)
    else:
        reconstructed["agents/openai.yaml"] = orig_policy
    return reconstructed


def _verify_installed_dir(
    skill_dir: Path,
    expected_hash: str,
    is_manual: bool,
    recorded: Dict[str, Any],
    budgets: _InstallBudgets,
) -> Optional[Dict[str, bytes]]:
    if _is_link_or_junction(skill_dir) or not skill_dir.is_dir():
        return None
    files = _read_installed_files(skill_dir, budgets)
    if files is None or "SKILL.md" not in files:
        return None
    verified_source = (
        _reconstruct_manual_origin(files, recorded.get("manualOrigin"))
        if is_manual
        else files
    )
    if verified_source is None or _hash_skill_files(verified_source) != expected_hash:
        return None
    return verified_source


def _verify_on_disk_docs(
    agents_dir: Path,
    expected_docs: Dict[str, str],
    budgets: _InstallBudgets,
    verified_doc_cache: Dict[str, str],
) -> bool:
    for rel, expected_hash in expected_docs.items():
        if verified_doc_cache.get(rel) == expected_hash:
            continue
        target = _verify_unlinked_ancestors(agents_dir, rel)
        if target is None:
            return False
        try:
            budgets.doc_count.consume(1, rel)
            budgets.retained_files.consume(1, rel)
        except RuntimeError:
            return False
        raw = _read_file_bounded(
            target, MAX_DOC_BYTES, budgets=(budgets.doc_bytes, budgets.retained_bytes)
        )
        if raw is None or hashlib.sha256(raw).hexdigest() != expected_hash:
            return False
        verified_doc_cache[rel] = expected_hash
    return True


def _verify_required_docs(
    agents_dir: Path,
    name: str,
    entry: Dict[str, Any],
    verified_source: Dict[str, bytes],
    docs_lock: Dict[str, str],
    recorded_docs: Any,
    budgets: _InstallBudgets,
    verified_doc_cache: Dict[str, str],
) -> Optional[List[Tuple[str, str, str, str]]]:
    try:
        doc_links, _ = _scan_skill_doc_links(name, entry, verified_source)
    except RuntimeError:
        return None
    source = entry.get("source") or ""
    commit = entry.get("commit") or ""
    if doc_links and (not _is_valid_github_source(source) or not COMMIT_SHA.fullmatch(commit)):
        return None
    expected_docs: Dict[str, str] = {}
    owners: List[Tuple[str, str, str, str]] = []
    for target_path, installed in doc_links:
        expected_hash = docs_lock.get(installed)
        if expected_hash is None:
            return None
        expected_docs[installed] = expected_hash
        owners.append((source, commit, target_path, installed))
    if recorded_docs != expected_docs or not _verify_on_disk_docs(
        agents_dir, expected_docs, budgets, verified_doc_cache
    ):
        return None
    return owners


def _check_installed_current(
    home: Path,
    name: str,
    entry: Dict[str, Any],
    is_manual: bool,
    recorded: Optional[Dict[str, Any]],
    docs_lock: Dict[str, str],
    budgets: _InstallBudgets,
    verified_doc_cache: Dict[str, str],
) -> Optional[List[Tuple[str, str, str, str]]]:
    if not isinstance(recorded, dict):
        return None
    expected = _skill_fingerprint(entry, is_manual)
    if any(recorded.get(k) != v for k, v in expected.items()):
        return None
    agents_dir = home / ".agents"
    skills_dir = agents_dir / "skills"
    if _is_link_or_junction(agents_dir) or _is_link_or_junction(skills_dir):
        return None
    verified_source = _verify_installed_dir(
        skills_dir / name, entry["computedHash"], is_manual, recorded, budgets
    )
    if verified_source is None:
        return None
    return _verify_required_docs(
        agents_dir,
        name,
        entry,
        verified_source,
        docs_lock,
        recorded.get("docs"),
        budgets,
        verified_doc_cache,
    )


def _split_frontmatter(lines: List[str]) -> Optional[Tuple[List[str], int]]:
    if not lines or lines[0].rstrip(" \t\r\n") != "---":
        return None
    for index in range(1, len(lines)):
        if lines[index].rstrip(" \t\r\n") in {"---", "..."}:
            return lines[1:index], index
    return None


def _set_frontmatter_flag(text: str) -> str:
    newline = "\r\n" if "\r\n" in text else "\n"
    flag_line = f"disable-model-invocation: true{newline}"
    lines = text.splitlines(keepends=True)
    parsed = _split_frontmatter(lines)
    if parsed is None:
        if not text:
            return f"---{newline}{flag_line}---{newline}"
        return f"---{newline}{flag_line}---{newline}{newline}{text}"
    fm_lines, close_idx = parsed
    updated: List[str] = []
    replaced = False
    for line in fm_lines:
        if FRONTMATTER_KEY.match(line):
            if not replaced:
                updated.append(flag_line)
                replaced = True
        else:
            updated.append(line)
    if not replaced:
        updated.append(flag_line)
    return "".join([lines[0], *updated, *lines[close_idx:]])


def _find_policy_span(lines: List[str]) -> Optional[Tuple[int, int]]:
    for start, line in enumerate(lines):
        if POLICY_HEADER.match(line):
            end = start + 1
            while end < len(lines) and not TOP_LEVEL_KEY.match(lines[end]):
                end += 1
            return start, end
    return None


def _block_indent(body: List[str]) -> str:
    for line in body:
        stripped = line.lstrip(" \t")
        if stripped.strip() and not stripped.startswith("#"):
            return line[: len(line) - len(stripped)] or "  "
    return "  "


def _insert_policy_flag(body: List[str], indent: str, newline: str) -> List[str]:
    insert_at = len(body)
    while insert_at > 0 and not body[insert_at - 1].strip():
        insert_at -= 1
    return [
        *body[:insert_at],
        f"{indent}allow_implicit_invocation: false{newline}",
        *body[insert_at:],
    ]


def _strip_flow_comment(text: str) -> Tuple[str, str]:
    for match in FLOW_TOKEN.finditer(text):
        if match.group(0).startswith("#"):
            return text[: match.start()].rstrip(), text[match.start() :]
    return text.rstrip(), ""


def _split_flow_entries(inner: str) -> List[str]:
    entries: List[str] = []
    depth = 0
    start = 0
    for match in FLOW_TOKEN.finditer(inner):
        token = match.group(0)
        if token in {"{", "["}:
            depth += 1
        elif token in {"}", "]"}:
            depth -= 1
        elif token == "," and depth == 0:
            entries.append(inner[start : match.start()].strip())
            start = match.end()
    entries.append(inner[start:].strip())
    return [entry for entry in entries if entry]


def _update_flow_policy(rest: str, newline: str) -> Optional[str]:
    code, comment = _strip_flow_comment(rest)
    if not (code.startswith("{") and code.endswith("}")):
        return None
    updated: List[str] = []
    replaced = False
    for entry in _split_flow_entries(code[1:-1]):
        if FLOW_POLICY_KEY.match(entry):
            if not replaced:
                updated.append("allow_implicit_invocation: false")
                replaced = True
        else:
            updated.append(entry)
    if not replaced:
        updated.append("allow_implicit_invocation: false")
    suffix = f" {comment}" if comment else ""
    return f"policy: {{{', '.join(updated)}}}{suffix}{newline}"


def _update_policy_block(block: List[str], newline: str) -> List[str]:
    match = POLICY_HEADER.match(block[0])
    rest = match.group(1).strip() if match else ""
    if rest not in {"", "{}", "null", "~"}:
        flow_header = _update_flow_policy(rest, newline)
        if flow_header is not None:
            return [flow_header, *block[1:]]
    header = f"policy:{newline}" if rest in {"{}", "null", "~"} else block[0]
    body = block[1:]
    child_indent = _block_indent(body)
    updated: List[str] = []
    replaced = False
    for line in body:
        key_match = POLICY_KEY.match(line)
        if key_match and key_match.group(1) == child_indent:
            if not replaced:
                updated.append(
                    f"{child_indent}allow_implicit_invocation: false{newline}"
                )
                replaced = True
        else:
            updated.append(line)
    if not replaced:
        updated = _insert_policy_flag(updated, child_indent, newline)
    return [header, *updated]


def _set_openai_policy(text: str) -> str:
    newline = "\r\n" if "\r\n" in text else "\n"
    default_block = f"policy:{newline}  allow_implicit_invocation: false{newline}"
    if not text.strip():
        return default_block
    normalized = text if text.endswith(("\n", "\r\n")) else f"{text}{newline}"
    lines = normalized.splitlines(keepends=True)
    span = _find_policy_span(lines)
    if span is None:
        return f"{normalized}{default_block}"
    start, end = span
    return "".join(
        [*lines[:start], *_update_policy_block(lines[start:end], newline), *lines[end:]]
    )


def _apply_manual_hiding(files: Dict[str, bytes], skill_name: str) -> None:
    # Claude Code and pi read the frontmatter flag; Codex reads agents/openai.yaml.
    skill_text = files["SKILL.md"].decode("utf-8")
    files["SKILL.md"] = _set_frontmatter_flag(skill_text).encode("utf-8")
    policy_rel = "agents/openai.yaml"
    if policy_rel not in files:
        registry = _PathRegistry()
        for existing in files:
            registry.add(existing, skill_name)
        registry.add(policy_rel, skill_name)
    existing_policy = files[policy_rel].decode("utf-8") if policy_rel in files else ""
    files[policy_rel] = _set_openai_policy(existing_policy).encode("utf-8")


def _remove_path(path: Path) -> None:
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif _is_link_or_junction(path):
        path.rmdir()
    elif path.is_dir():
        shutil.rmtree(path)


def _replace_directory(source: Path, target: Path) -> None:
    if _is_link_or_junction(target.parent) or not target.parent.is_dir():
        raise RuntimeError(f"refusing symlink or invalid destination parent: {target.parent}")
    if _is_link_or_junction(target):
        raise RuntimeError(f"refusing symlink or junction destination: {target}")
    token = secrets.token_hex(8)
    incoming = target.parent / f".{target.name}.{token}.new"
    backup = target.parent / f".{target.name}.{token}.old"
    had_target = target.exists()
    try:
        # Never rename out of the stage: on Windows a rename keeps the ACL of the stage folder.
        shutil.copytree(source, incoming, symlinks=False)
        if had_target:
            target.rename(backup)
        incoming.rename(target)
    except Exception:
        if had_target and backup.exists():
            backup.rename(target)
        raise
    finally:
        _remove_path(incoming)
    _remove_path(backup)


def _is_excluded_path(relative_posix: str) -> bool:
    parts = [part for part in relative_posix.split("/") if part]
    for index, part in enumerate(parts):
        if index < len(parts) - 1 and part in EXCLUDE_DIRS:
            return True
        if part in EXCLUDE_FILES:
            return True
    return False


def _hash_skill_files(files: Dict[str, bytes]) -> str:
    entries: List[Tuple[bytes, bytes]] = []
    for rel, content in files.items():
        if b"\x00" not in content and b"\r\n" in content:
            content = content.replace(b"\r\n", b"\n")
        entries.append((rel.encode("utf-8"), content))
    entries.sort(key=lambda item: item[0])
    digest = hashlib.sha256()
    for path_bytes, content in entries:
        digest.update(path_bytes)
        digest.update(b"\0")
        digest.update(str(len(content)).encode("utf-8"))
        digest.update(b"\0")
        digest.update(content)
    return digest.hexdigest()


def _validate_download_url(
    url: str, allowed_hosts: FrozenSet[str], require_https: bool
) -> str:
    if any(ord(c) < 0x20 or ord(c) == 0x7F for c in url):
        raise RuntimeError(f"disallowed control character in URL {url!r}")
    parsed = urllib.parse.urlparse(url)
    allowed_schemes = {"https"} if require_https else {"https", "http"}
    if parsed.scheme not in allowed_schemes:
        raise RuntimeError(f"disallowed URL scheme in {url!r}")
    if parsed.username is not None or parsed.password is not None:
        raise RuntimeError(f"disallowed credentials in URL {url!r}")
    host = (parsed.hostname or "").lower()
    if not host or host not in allowed_hosts:
        raise RuntimeError(f"disallowed download host {host!r} in {url!r}")
    return url


REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> Optional[urllib.request.Request]:
        return None

    def http_error_302(
        self, req: Any, fp: Any, code: int, msg: str, headers: Any
    ) -> Any:
        # Return without fp.read() so redirect bodies are never buffered in memory.
        return fp

    http_error_301 = http_error_303 = http_error_307 = http_error_308 = http_error_302


def _read_bounded(
    stream: Any,
    max_bytes: int,
    label: str,
    budgets: Tuple[_ByteBudget, ...] = (),
) -> bytes:
    chunks: List[bytes] = []
    total = 0
    while True:
        chunk = stream.read(min(READ_CHUNK_SIZE, max_bytes - total + 1))
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise RuntimeError(f"size limit exceeded reading {label}")
        for budget in budgets:
            budget.consume(len(chunk), label)
        chunks.append(chunk)
    return b"".join(chunks)


def _open_safe_url(
    url: str, allowed_hosts: FrozenSet[str], require_https: bool
) -> Any:
    opener = urllib.request.build_opener(_NoRedirectHandler())
    current_url = url
    for redirects in range(MAX_REDIRECTS + 1):
        _validate_download_url(current_url, allowed_hosts, require_https)
        request = urllib.request.Request(
            current_url, headers={"User-Agent": "chezmoi-agent-skills"}
        )
        response = opener.open(request, timeout=INTERNET_TIMEOUT_SECONDS)
        status = getattr(response, "status", None) or response.getcode()
        if status not in REDIRECT_STATUSES:
            return response
        location = response.headers.get("Location") or response.headers.get("location")
        response.close()
        if not location:
            raise RuntimeError(f"redirect without Location header from {current_url!r}")
        if redirects >= MAX_REDIRECTS:
            raise RuntimeError(f"too many redirects fetching {url!r}")
        current_url = urllib.parse.urljoin(current_url, location)
    raise RuntimeError(f"too many redirects fetching {url!r}")


def _is_github_archivable(entry: Dict[str, Any]) -> bool:
    return entry.get("sourceType") == "github"


def _quote_github_parts(source: str, commit: str) -> Tuple[str, str, str]:
    if not _is_valid_github_source(source) or not COMMIT_SHA.fullmatch(commit):
        raise RuntimeError(f"invalid GitHub coordinates: {source!r}@{commit!r}")
    owner, repo = source.split("/", 1)
    return (
        urllib.parse.quote(owner, safe=""),
        urllib.parse.quote(repo, safe=""),
        urllib.parse.quote(commit, safe=""),
    )


def _download_archive(
    source: str, commit: str, budget: Optional[_ByteBudget] = None
) -> bytes:
    owner, repo, quoted_commit = _quote_github_parts(source, commit)
    url = ARCHIVE_URL.format(owner=owner, repo=repo, commit=quoted_commit)
    budgets = (budget,) if budget is not None else ()
    last_error: Optional[Exception] = None
    for attempt in range(len(ARCHIVE_RETRY_DELAYS) + 1):
        try:
            with _open_safe_url(url, ALLOWED_ARCHIVE_HOSTS, REQUIRE_HTTPS) as response:
                return _read_bounded(
                    response, MAX_ARCHIVE_COMPRESSED_BYTES, url, budgets=budgets
                )
        except urllib.error.HTTPError as error:
            code = error.code
            error.close()
            if code in {401, 403, 404}:
                raise ArchiveUnavailableError(f"HTTP {code} fetching {url}") from error
            last_error = error
        except OSError as error:
            last_error = error
        if attempt < len(ARCHIVE_RETRY_DELAYS):
            time.sleep(ARCHIVE_RETRY_DELAYS[attempt])
    raise RuntimeError(f"cannot download archive {url}: {last_error}") from last_error


def _skill_dir_prefix(skill_path: str) -> str:
    parent = posixpath.dirname(skill_path).strip("/")
    return "" if parent in {"", "."} else f"{parent}/"


def _validate_archive_member_type(
    member: tarfile.TarInfo, rel: str, skill_name: str
) -> None:
    if member.issym() or member.islnk():
        raise RuntimeError(f"archive link not allowed in {skill_name}: {rel!r}")
    if member.issparse() or member.type not in (tarfile.REGTYPE, tarfile.AREGTYPE):
        raise RuntimeError(f"unsupported archive member in {skill_name}: {rel!r}")
    if member.size < 0 or member.size > MAX_MEMBER_BYTES:
        raise RuntimeError(f"archive member exceeds size limit in {skill_name}: {rel!r}")


def _filter_member_matches(
    member: tarfile.TarInfo,
    rel_in_repo: str,
    prefixes: List[Tuple[str, str]],
) -> List[Tuple[str, str]]:
    active: List[Tuple[str, str]] = []
    for name, prefix in prefixes:
        if not rel_in_repo.startswith(prefix):
            continue
        rel = rel_in_repo[len(prefix) :]
        if not rel:
            continue
        safe_rel = _validate_portable_relpath(rel)
        if safe_rel is None:
            raise RuntimeError(f"unsafe archive path in {name}: {rel!r}")
        if _is_excluded_path(safe_rel):
            continue
        _validate_archive_member_type(member, safe_rel, name)
        active.append((name, safe_rel))
    return active


def _verify_skill_files_hash(
    name: str, files: Dict[str, bytes], expected_hash: str
) -> None:
    if "SKILL.md" not in files:
        raise RuntimeError(f"archive did not contain SKILL.md for {name}")
    actual_hash = _hash_skill_files(files)
    if actual_hash != expected_hash:
        raise RuntimeError(
            f"hash mismatch for {name}: expected {expected_hash}, got {actual_hash}"
        )


@contextmanager
def _open_bounded_tar(
    archive: bytes,
    label: str,
    decomp_budget: Optional[_ByteBudget] = None,
) -> Iterator[tarfile.TarFile]:
    if len(archive) > MAX_ARCHIVE_COMPRESSED_BYTES:
        raise RuntimeError("archive exceeds compressed size limit")
    with gzip.GzipFile(fileobj=io.BytesIO(archive), mode="rb") as gz:
        bounded = _BoundedStream(
            gz, MAX_ARCHIVE_DECOMPRESSED_BYTES, label, budget=decomp_budget
        )
        with tarfile.open(fileobj=bounded, mode="r|") as tar:
            yield tar


def _record_extracted_member(
    active: List[Tuple[str, str]],
    content: bytes,
    collected_by_skill: Dict[str, Dict[str, bytes]],
    registries: Dict[str, _PathRegistry],
    budgets: _InstallBudgets,
) -> None:
    for name, safe_rel in active:
        if len(collected_by_skill[name]) >= MAX_SKILL_FILES:
            raise RuntimeError(f"skill {name} exceeds file count limit")
        budgets.retained_files.consume(1, name)
        budgets.retained_bytes.consume(len(content), name)
        registries[name].add(safe_rel, name)
        collected_by_skill[name][safe_rel] = content


def _extract_archive_skills(
    archive: bytes,
    targets: List[Tuple[str, Dict[str, Any]]],
    budgets: _InstallBudgets,
    label: str = "archive",
) -> Dict[str, Dict[str, bytes]]:
    prefixes = [(name, _skill_dir_prefix(entry["skillPath"])) for name, entry in targets]
    collected_by_skill: Dict[str, Dict[str, bytes]] = {name: {} for name, _ in targets}
    registries: Dict[str, _PathRegistry] = {
        name: _PathRegistry(budgets.path_metadata_bytes) for name, _ in targets
    }
    member_count = 0

    # Stream through a pre-tar bounded gzip wrapper so skipped members and tar
    # metadata count toward MAX_ARCHIVE_DECOMPRESSED_BYTES, and hash in memory
    # before writing so Windows antivirus does not block on immediate re-reads.
    with _open_bounded_tar(archive, label, budgets.decompressed_bytes) as tar:
        for member in tar:
            member_count += 1
            if member_count > MAX_ARCHIVE_MEMBERS:
                raise RuntimeError("archive exceeds member count limit")
            if member.isdir() or "/" not in member.name:
                continue
            active = _filter_member_matches(member, member.name.split("/", 1)[1], prefixes)
            if not active:
                continue
            extracted = tar.extractfile(member)
            if extracted is None:
                continue
            content = _read_bounded(extracted, MAX_MEMBER_BYTES, member.name)
            _record_extracted_member(
                active, content, collected_by_skill, registries, budgets
            )

    for name, entry in targets:
        _verify_skill_files_hash(name, collected_by_skill[name], entry["computedHash"])
    return collected_by_skill


def _extract_archive_docs(
    archive: bytes,
    needed_paths: Set[str],
    budgets: _InstallBudgets,
    label: str = "archive",
) -> Dict[str, bytes]:
    if not needed_paths:
        return {}
    found: Dict[str, bytes] = {}
    member_count = 0
    with _open_bounded_tar(archive, label, budgets.decompressed_bytes) as tar:
        for member in tar:
            member_count += 1
            if member_count > MAX_ARCHIVE_MEMBERS:
                raise RuntimeError("archive exceeds member count limit")
            if member.isdir() or "/" not in member.name:
                continue
            rel_in_repo = member.name.split("/", 1)[1]
            if rel_in_repo not in needed_paths:
                continue
            if rel_in_repo in found:
                raise RuntimeError(f"duplicate doc member in archive: {rel_in_repo!r}")
            _validate_archive_member_type(member, rel_in_repo, "docs")
            if member.size > MAX_DOC_BYTES:
                raise RuntimeError(f"doc exceeds size limit: {rel_in_repo!r}")
            extracted = tar.extractfile(member)
            if extracted is not None:
                budgets.doc_count.consume(1, rel_in_repo)
                budgets.retained_files.consume(1, rel_in_repo)
                found[rel_in_repo] = _read_bounded(
                    extracted,
                    MAX_DOC_BYTES,
                    rel_in_repo,
                    budgets=(budgets.doc_bytes, budgets.retained_bytes),
                )
    return found


def _write_skill_files(skill_root: Path, files: Dict[str, bytes]) -> None:
    _ensure_unlinked_dir(skill_root)
    created_dirs: Set[Path] = {skill_root}
    for safe_rel, content in files.items():
        target = skill_root / safe_rel
        parent = target.parent
        if parent not in created_dirs:
            _ensure_unlinked_dir(skill_root, Path(safe_rel).parent)
            created_dirs.add(parent)
        with target.open("xb") as handle:
            handle.write(content)
        if os.name != "nt" and _should_be_executable(safe_rel, content):
            mode = target.stat().st_mode
            os.chmod(target, mode | ((mode & 0o444) >> 2))


def _classify_relative_link(
    name: str,
    link: str,
    install_dir: str,
    source_dir: str,
) -> Tuple[Optional[Tuple[str, str]], Optional[str]]:
    if "\\" in link or "\x00" in link or ":" in link:
        raise RuntimeError(f"unsafe link path in {name}: {link!r}")
    installed = posixpath.normpath(posixpath.join(install_dir, link))
    if installed == ".." or installed.startswith("../"):
        raise RuntimeError(f"link escapes the skills directory in {name}: {link}")
    if _validate_portable_relpath(installed) != installed:
        raise RuntimeError(f"unsafe link target in {name}: {link!r}")
    if not installed.startswith("docs/"):
        return None, f"{link}\0{installed}"
    target = posixpath.normpath(posixpath.join(source_dir, link))
    if _validate_portable_relpath(target) != target:
        raise RuntimeError(f"unsafe doc target in {name}: {link!r}")
    return (target, installed), None


def _scan_skill_doc_links(
    name: str,
    entry: Dict[str, Any],
    files: Dict[str, bytes],
) -> Tuple[List[Tuple[str, str]], List[str]]:
    """Return (repo_target, installed_rel) doc links and non-doc relative links."""
    skill_path = entry["skillPath"]
    doc_links: List[Tuple[str, str]] = []
    other_links: List[str] = []
    for relative, content in files.items():
        if not relative.endswith(".md"):
            continue
        source_dir = posixpath.join(
            posixpath.dirname(skill_path), posixpath.dirname(relative)
        )
        install_dir = posixpath.join("skills", name, posixpath.dirname(relative))
        text = content.decode("utf-8", errors="replace")
        for link in LINK_TARGET.findall(text):
            if not link.startswith("../"):
                continue
            doc_item, other_item = _classify_relative_link(
                name, link, install_dir, source_dir
            )
            if doc_item is not None:
                doc_links.append(doc_item)
            elif other_item is not None:
                other_links.append(other_item)
    return doc_links, other_links


def _stage_github_archives(
    skills: Dict[str, Dict[str, Any]],
    names: List[str],
    fetch_archive: ArchiveFetcher,
    budgets: _InstallBudgets,
) -> Tuple[Dict[str, Dict[str, bytes]], Dict[Tuple[str, str, str], bytes], List[str]]:
    groups: Dict[Tuple[str, str], List[Tuple[str, Dict[str, Any]]]] = {}
    for name in names:
        entry = skills[name]
        key = (entry["source"], entry["commit"])
        groups.setdefault(key, []).append((name, entry))

    staged_files: Dict[str, Dict[str, bytes]] = {}
    archive_docs: Dict[Tuple[str, str, str], bytes] = {}
    fallback: List[str] = []

    def process_group(
        item: Tuple[Tuple[str, str], List[Tuple[str, Dict[str, Any]]]]
    ) -> Tuple[Dict[str, Dict[str, bytes]], Dict[Tuple[str, str, str], bytes], List[str]]:
        (source, commit), group_targets = item
        label = f"{source}@{commit}"
        try:
            if fetch_archive is _download_archive:
                archive = _download_archive(source, commit, budget=budgets.archive_bytes)
            else:
                archive = fetch_archive(source, commit)
                budgets.archive_bytes.consume(len(archive), label)
        except ArchiveUnavailableError:
            return {}, {}, [name for name, _ in group_targets]
        extracted = _extract_archive_skills(archive, group_targets, budgets, label)
        needed_docs: Set[str] = set()
        for name, entry in group_targets:
            doc_links, _ = _scan_skill_doc_links(name, entry, extracted[name])
            for target_path, _ in doc_links:
                needed_docs.add(target_path)
        group_docs = {
            (source, commit, rel): content
            for rel, content in _extract_archive_docs(
                archive, needed_docs, budgets, label
            ).items()
        }
        return extracted, group_docs, []

    if len(groups) == 1:
        results = [process_group(next(iter(groups.items())))]
    elif groups:
        workers = min(ARCHIVE_WORKERS, len(groups))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            results = list(pool.map(process_group, groups.items()))
    else:
        results = []

    for extracted, group_docs, names_needing_fallback in results:
        staged_files.update(extracted)
        archive_docs.update(group_docs)
        fallback.extend(names_needing_fallback)
    return staged_files, archive_docs, fallback


def _read_staged_file(
    entry: os.DirEntry[str],
    safe_rel: str,
    skill_name: str,
    total_bytes: int,
    file_count: int,
    budgets: _InstallBudgets,
) -> bytes:
    if not entry.is_file(follow_symlinks=False):
        raise RuntimeError(f"unsupported staged file in {skill_name}: {safe_rel!r}")
    if file_count >= MAX_SKILL_FILES:
        raise RuntimeError(f"skill {skill_name} exceeds file count limit")
    max_file_bytes = min(MAX_MEMBER_BYTES, MAX_ARCHIVE_DECOMPRESSED_BYTES - total_bytes)
    if max_file_bytes < 0:
        raise RuntimeError(f"staged skill exceeds size limit: {skill_name}")
    budgets.retained_files.consume(1, skill_name)
    content = _read_file_bounded(
        Path(entry.path), max_file_bytes, budgets=(budgets.retained_bytes,)
    )
    if content is None:
        raise RuntimeError(f"staged skill exceeds size limit or is invalid: {skill_name}")
    return content


def _collect_and_verify_staged_dir(
    skill_dir: Path,
    skill_name: str,
    expected_hash: str,
    budgets: _InstallBudgets,
) -> Dict[str, bytes]:
    if _is_link_or_junction(skill_dir) or not skill_dir.is_dir():
        raise RuntimeError(f"invalid staged skill directory for {skill_name}")
    collected: Dict[str, bytes] = {}
    registry = _PathRegistry(budgets.path_metadata_bytes)
    total_bytes = 0
    visited = 0
    stack = [(skill_dir, 0)]
    while stack:
        current, depth = stack.pop()
        with os.scandir(current) as entries:
            for entry in entries:
                visited += 1
                if visited > MAX_ARCHIVE_MEMBERS:
                    raise RuntimeError(f"staged skill exceeds member count limit: {skill_name}")
                budgets.scanned_entries.consume(1, skill_name)
                entry_path = Path(entry.path)
                rel = entry_path.relative_to(skill_dir).as_posix()
                safe_rel = _validate_portable_relpath(rel)
                if safe_rel is None:
                    raise RuntimeError(f"unsafe staged path in {skill_name}: {rel!r}")
                if _is_excluded_path(safe_rel):
                    continue
                if _is_link_or_junction(entry_path):
                    raise RuntimeError(
                        f"staged link not allowed in {skill_name}: {safe_rel!r}"
                    )
                if entry.is_dir(follow_symlinks=False):
                    if entry.name not in EXCLUDE_DIRS:
                        if depth + 1 >= MAX_PATH_DEPTH:
                            raise RuntimeError(
                                f"staged path depth exceeded in {skill_name}: {safe_rel!r}"
                            )
                        stack.append((entry_path, depth + 1))
                    continue
                content = _read_staged_file(
                    entry, safe_rel, skill_name, total_bytes, len(collected), budgets
                )
                total_bytes += len(content)
                registry.add(safe_rel, skill_name)
                collected[safe_rel] = content
    _verify_skill_files_hash(skill_name, collected, expected_hash)
    return collected


def _download(
    source: str,
    commit: str,
    path: str,
    budgets: Tuple[_ByteBudget, ...] = (),
) -> bytes:
    owner, repo, quoted_commit = _quote_github_parts(source, commit)
    safe_path = _validate_portable_relpath(path)
    if safe_path is None:
        raise RuntimeError(f"unsafe doc download path: {path!r}")
    quoted_path = "/".join(
        urllib.parse.quote(part, safe="") for part in safe_path.split("/")
    )
    failures: List[str] = []
    for host in DOCS_HOSTS:
        url = host.format(
            owner=owner, repo=repo, commit=quoted_commit, path=quoted_path
        )
        try:
            with _open_safe_url(url, ALLOWED_DOCS_HOSTS, REQUIRE_HTTPS) as response:
                return _read_bounded(response, MAX_DOC_BYTES, url, budgets=budgets)
        except urllib.error.HTTPError as error:
            error.close()
            failures.append(f"{url}: HTTP {error.code}")
        except OSError as error:
            failures.append(f"{url}: {error}")
    raise RuntimeError(f"cannot download {path}\n" + "\n".join(failures))


def _write_doc_file(agents_dir: Path, installed: str, content: bytes) -> None:
    if not installed.startswith("docs/") or _validate_portable_relpath(installed) != installed:
        raise RuntimeError(f"unsafe doc destination: {installed!r}")
    docs_root = _ensure_unlinked_dir(agents_dir, Path("docs"))
    target_parent = _ensure_unlinked_dir(agents_dir, Path(installed).parent)
    target = target_parent / Path(installed).name
    if _is_link_or_junction(target) or target.is_dir():
        raise RuntimeError(f"refusing invalid doc target: {target}")
    if not target_parent.resolve().is_relative_to(docs_root.resolve()):
        raise RuntimeError(f"doc destination escapes docs root: {installed!r}")
    fd, tmp_name = tempfile.mkstemp(prefix=".doc-", dir=target_parent)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(content)
        os.replace(tmp_path, target)
    except Exception:
        _remove_path(tmp_path)
        raise


def _warn_missing_other_links(
    name: str,
    other_links: List[str],
    staged_files: Dict[str, Dict[str, bytes]],
    agents_dir: Path,
) -> None:
    for packed in other_links:
        link, installed = packed.split("\0", 1)
        if _verify_unlinked_ancestors(agents_dir, installed) is not None:
            continue
        if installed.startswith("skills/"):
            parts = installed[len("skills/") :].split("/", 1)
            if len(parts) == 2 and parts[1] in staged_files.get(parts[0], {}):
                continue
        print(f"link target is not installed: {name} -> {link}", file=sys.stderr)


def _collect_docs_plan(
    skills: Dict[str, Dict[str, Any]],
    staged_files: Dict[str, Dict[str, bytes]],
    names: List[str],
    agents_dir: Path,
    registry: _DocOwnershipRegistry,
) -> Tuple[List[Tuple[str, str, str, str]], Dict[str, Set[str]]]:
    targets: List[Tuple[str, str, str, str]] = []
    docs_by_skill: Dict[str, Set[str]] = {name: set() for name in names}
    for name in names:
        entry = skills[name]
        doc_links, other_links = _scan_skill_doc_links(name, entry, staged_files[name])
        _warn_missing_other_links(name, other_links, staged_files, agents_dir)
        if not doc_links:
            continue
        source = entry.get("source") or ""
        commit = entry.get("commit") or ""
        if not _is_valid_github_source(source) or not COMMIT_SHA.fullmatch(commit):
            raise RuntimeError(f"cannot resolve docs for non-GitHub skill {name}")
        for target_path, installed in doc_links:
            docs_by_skill[name].add(installed)
            owner = (source, commit, target_path)
            if registry.register(installed, owner):
                targets.append((source, commit, target_path, installed))
    return targets, docs_by_skill


def _fetch_single_doc(
    item: Tuple[str, str, str, str],
    fetch: Fetcher,
    budgets: _InstallBudgets,
) -> Tuple[str, bytes]:
    source, commit, path, installed = item
    budgets.doc_count.consume(1, installed)
    budgets.retained_files.consume(1, installed)
    if fetch is _download:
        content = _download(
            source, commit, path, budgets=(budgets.doc_bytes, budgets.retained_bytes)
        )
    else:
        content = fetch(source, commit, path)
        if len(content) > MAX_DOC_BYTES:
            raise RuntimeError(f"doc exceeds size limit: {installed!r}")
        budgets.doc_bytes.consume(len(content), installed)
        budgets.retained_bytes.consume(len(content), installed)
    return installed, content


def _fetch_missing_docs(
    to_fetch: List[Tuple[str, str, str, str]],
    fetch: Fetcher,
    budgets: _InstallBudgets,
) -> Dict[str, bytes]:
    if not to_fetch:
        return {}
    if len(to_fetch) == 1:
        installed, content = _fetch_single_doc(to_fetch[0], fetch, budgets)
        return {installed: content}
    workers = min(ARCHIVE_WORKERS, len(to_fetch))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        pairs = list(pool.map(lambda item: _fetch_single_doc(item, fetch, budgets), to_fetch))
    return dict(pairs)


def _verify_staged_docs(
    doc_contents: Dict[str, bytes], docs_lock: Dict[str, str]
) -> None:
    for installed, content in doc_contents.items():
        if len(content) > MAX_DOC_BYTES:
            raise RuntimeError(f"doc exceeds size limit: {installed!r}")
        expected_hash = docs_lock[installed]
        actual_hash = hashlib.sha256(content).hexdigest()
        if actual_hash != expected_hash:
            raise RuntimeError(
                f"doc hash mismatch for {installed!r}: expected {expected_hash}, got {actual_hash}"
            )


def _stage_docs(
    skills: Dict[str, Dict[str, Any]],
    staged_files: Dict[str, Dict[str, bytes]],
    archive_docs: Dict[Tuple[str, str, str], bytes],
    names: List[str],
    agents_dir: Path,
    fetch: Fetcher,
    docs_lock: Dict[str, str],
    unchanged_doc_owners: List[Tuple[str, str, str, str]],
    budgets: _InstallBudgets,
) -> Dict[str, Dict[str, str]]:
    registry = _DocOwnershipRegistry(budgets.path_metadata_bytes)
    for source, commit, target_path, installed in unchanged_doc_owners:
        registry.register(installed, (source, commit, target_path))
    targets, docs_by_skill = _collect_docs_plan(
        skills, staged_files, names, agents_dir, registry
    )
    to_fetch: List[Tuple[str, str, str, str]] = []
    doc_contents: Dict[str, bytes] = {}
    for source, commit, target_path, installed in targets:
        if installed not in docs_lock:
            raise RuntimeError(
                f"linked doc missing from {DOCS_LOCK_FILENAME}: {installed!r}"
            )
        cached = archive_docs.get((source, commit, target_path))
        if cached is not None:
            doc_contents[installed] = cached
        else:
            to_fetch.append((source, commit, target_path, installed))

    doc_contents.update(_fetch_missing_docs(to_fetch, fetch, budgets))
    _verify_staged_docs(doc_contents, docs_lock)
    for installed, content in doc_contents.items():
        _write_doc_file(agents_dir, installed, content)

    return {
        name: {rel: docs_lock[rel] for rel in sorted(rels)}
        for name, rels in docs_by_skill.items()
    }


def _is_abs_dir(entry: str, platform: str) -> bool:
    if not entry or entry.startswith(("\\\\", "//")):
        return False
    if platform == "win32":
        return bool(re.match(r"^[A-Za-z]:[\\/]", entry))
    return entry.startswith("/")


def _parent_dir_key(path_str: str, platform: str) -> str:
    norm = path_str.replace("\\", "/").rstrip("/")
    idx = norm.rfind("/")
    parent = norm[:idx] if idx > 0 else "/"
    return parent.lower() if platform == "win32" else parent


def _dir_key(directory: str, platform: str) -> str:
    norm = directory.replace("\\", "/").rstrip("/") or "/"
    return norm.lower() if platform == "win32" else norm


def _env_abs_win_dir(var_name: str, fallback: str) -> str:
    raw = os.environ.get(var_name, "").strip().strip('"')
    return raw if _is_abs_dir(raw, "win32") else fallback


def _is_safe_tool_dir(directory: str, platform: str) -> bool:
    if platform == "win32" or os.name == "nt":
        return True
    try:
        mode = os.stat(directory).st_mode
    except OSError:
        return True
    return not bool(mode & stat.S_IWOTH)


def _trusted_tool_dirs(root: PurePath, platform: str) -> List[str]:
    candidates: List[str] = []
    if platform == "win32":
        root_win = PureWindowsPath(str(root))
        local_appdata = _env_abs_win_dir(
            "LOCALAPPDATA", str(root_win / "AppData/Local")
        )
        prog_files = _env_abs_win_dir("ProgramFiles", r"C:\Program Files")
        prog_files_x86 = _env_abs_win_dir("ProgramFiles(x86)", r"C:\Program Files (x86)")
        sys_root = _env_abs_win_dir("SystemRoot", r"C:\Windows")
        candidates.extend(
            [
                str(PureWindowsPath(local_appdata) / "mise/shims"),
                str(root_win / "AppData/Local/mise/shims"),
                str(root_win / "scoop/shims"),
                str(PureWindowsPath(prog_files) / "nodejs"),
                str(PureWindowsPath(prog_files_x86) / "nodejs"),
                str(PureWindowsPath(prog_files) / "Git/cmd"),
                str(PureWindowsPath(prog_files) / "Git/bin"),
                str(PureWindowsPath(sys_root) / "System32"),
            ]
        )
    else:
        root_posix = PurePosixPath(str(root))
        candidates.extend(
            [
                str(root_posix / ".local/share/mise/shims"),
                str(root_posix / ".local/bin"),
            ]
        )
        if platform == "darwin":
            candidates.append("/opt/zerobrew/bin")
        else:
            candidates.append(str(root_posix / ".nvs/default/bin"))
        candidates.extend(["/usr/local/bin", "/usr/bin", "/bin"])

    trusted: List[str] = []
    seen: Set[str] = set()
    for directory in candidates:
        if not _is_abs_dir(directory, platform) or not _is_safe_tool_dir(directory, platform):
            continue
        key = _dir_key(directory, platform)
        if key not in seen:
            seen.add(key)
            trusted.append(directory)
    return trusted


def _list_dir_entries(directory: str) -> Optional[List[str]]:
    try:
        return os.listdir(directory)
    except OSError:
        return None


def _is_npx_candidate_file(candidate: str, platform: str) -> bool:
    path = Path(candidate)
    if not path.is_file():
        return False
    return True if platform == "win32" else os.access(path, os.X_OK)


def _find_npx_in_dirs(entries: List[str], platform: str) -> Optional[str]:
    pathext = (
        [ext for ext in os.environ.get("PATHEXT", ".COM;.EXE;.BAT;.CMD").split(";") if ext]
        if platform == "win32"
        else [""]
    )
    for directory in entries:
        names = _list_dir_entries(directory)
        if names is None:
            continue
        by_key = {name.lower() if platform == "win32" else name: name for name in names}
        for ext in pathext:
            target = f"npx{ext}".lower() if platform == "win32" else f"npx{ext}"
            matched = by_key.get(target)
            if matched is None:
                continue
            candidate = (
                str(PureWindowsPath(directory) / matched)
                if platform == "win32"
                else str(PurePosixPath(directory) / matched)
            )
            if _is_npx_candidate_file(candidate, platform):
                return candidate
    return None


def _find_npx(home: Optional[PurePath] = None) -> Optional[str]:
    platform = sys.platform
    trusted = _trusted_tool_dirs(home or Path.home(), platform)
    if not trusted:
        return None
    sep = ";" if platform == "win32" else ":"
    allowed_parents = {_dir_key(d, platform) for d in trusted}
    found = shutil.which("npx", path=sep.join(trusted))
    if found is not None and _parent_dir_key(found, platform) in allowed_parents:
        return found
    if platform == "win32" and found is not None:
        return _find_npx_in_dirs(trusted, platform)
    return None


def _sanitized_subprocess_env(
    home: PurePath, npx: str, platform: str, explicit_npx: bool
) -> Dict[str, str]:
    dirs = list(_trusted_tool_dirs(home, platform))
    if explicit_npx:
        parent = _parent_dir_key(npx, platform)
        raw_parent = (
            str(PureWindowsPath(npx).parent)
            if platform == "win32"
            else str(PurePosixPath(npx).parent)
        )
        existing_keys = {_dir_key(d, platform) for d in dirs}
        if _is_abs_dir(raw_parent, platform) and parent not in existing_keys:
            dirs.insert(0, raw_parent)
    sep = ";" if platform == "win32" else ":"
    env = os.environ.copy()
    env["PATH"] = sep.join(dirs)
    return env


ATTEMPTS = 3
RETRY_DELAY_SECONDS = 60


def _run_with_retry(
    runner: Runner, command: List[str], stage: Path, env: Dict[str, str]
) -> None:
    # The skills CLI clones a repo once per skill, so GitHub answers 429 on big installs.
    for attempt in range(ATTEMPTS):
        try:
            runner(command, cwd=stage, check=True, env=env)
            return
        except subprocess.CalledProcessError:
            if attempt == ATTEMPTS - 1:
                raise
            time.sleep(RETRY_DELAY_SECONDS)


def _sanitize_forwarded_entry(entry: Dict[str, Any]) -> Dict[str, Any]:
    cleaned = {k: entry[k] for k in FORWARDED_LOCK_FIELDS if k in entry}
    if entry.get("sourceType") != "github" and "sourceUrl" in entry:
        cleaned["sourceUrl"] = entry["sourceUrl"]
    return cleaned


def _stage_via_npx(
    home: Path,
    lock_data: Dict[str, Any],
    fallback_names: List[str],
    npx_path: Optional[str],
    runner: Runner,
    budgets: _InstallBudgets,
) -> Dict[str, Dict[str, bytes]]:
    npx = npx_path or _find_npx(home)
    if npx is None:
        raise SystemExit(
            "npx is required to install non-public agent skills; run chezmoi apply "
            "from a shell that has Node on PATH"
        )
    env = _sanitized_subprocess_env(
        home, npx, sys.platform, explicit_npx=npx_path is not None
    )
    filtered_lock = {
        "version": lock_data.get("version", 2),
        "skills": {
            name: _sanitize_forwarded_entry(lock_data["skills"][name])
            for name in fallback_names
        },
    }
    with tempfile.TemporaryDirectory(prefix="agent-skills-npx-") as directory:
        npx_stage = Path(directory)
        (npx_stage / "skills-lock.json").write_text(
            json.dumps(filtered_lock, indent=2), encoding="utf-8"
        )
        _run_with_retry(
            runner,
            [npx, "--yes", SKILLS_CLI_PACKAGE, "experimental_install", "--frozen-lockfile"],
            npx_stage,
            env,
        )
        npx_skills = npx_stage / ".agents/skills"
        missing = [
            name
            for name in fallback_names
            if _is_link_or_junction(npx_skills / name) or not (npx_skills / name).is_dir()
        ]
        if missing:
            missing_list = ", ".join(missing)
            raise RuntimeError(
                f"installer did not stage declared skills: {missing_list}"
            )
        return {
            name: _collect_and_verify_staged_dir(
                npx_skills / name, name, lock_data["skills"][name]["computedHash"], budgets
            )
            for name in fallback_names
        }


def _build_updated_state(
    names: List[str],
    skills: Dict[str, Dict[str, Any]],
    manual_set: Set[str],
    needed_set: Set[str],
    previous_state: Dict[str, Dict[str, Any]],
    manual_origins: Dict[str, Dict[str, Optional[str]]],
    docs_by_skill: Dict[str, Dict[str, str]],
) -> Dict[str, Dict[str, Any]]:
    updated: Dict[str, Dict[str, Any]] = {}
    for name in names:
        if name in needed_set:
            entry_state = _skill_fingerprint(skills[name], name in manual_set)
            entry_state["docs"] = docs_by_skill.get(name, {})
            if name in manual_origins:
                entry_state["manualOrigin"] = manual_origins[name]
            updated[name] = entry_state
        elif name in previous_state:
            updated[name] = previous_state[name]
    return updated


def _stage_needed_skills(
    home: Path,
    lock_data: Dict[str, Any],
    skills: Dict[str, Dict[str, Any]],
    needed: List[str],
    npx_path: Optional[str],
    runner: Runner,
    fetch_archive: ArchiveFetcher,
    budgets: _InstallBudgets,
) -> Tuple[Dict[str, Dict[str, bytes]], Dict[Tuple[str, str, str], bytes]]:
    github_names = [name for name in needed if _is_github_archivable(skills[name])]
    fallback_names = [name for name in needed if name not in github_names]
    staged_files, archive_docs, unavailable = _stage_github_archives(
        skills, github_names, fetch_archive, budgets
    )
    fallback_names.extend(unavailable)
    if fallback_names:
        staged_files.update(
            _stage_via_npx(home, lock_data, fallback_names, npx_path, runner, budgets)
        )
    return staged_files, archive_docs


def _materialize_staged_skills(
    staged_files: Dict[str, Dict[str, bytes]],
    needed: List[str],
    manual_set: Set[str],
    staged_skills: Path,
) -> Dict[str, Dict[str, Optional[str]]]:
    manual_origins: Dict[str, Dict[str, Optional[str]]] = {}
    for name in needed:
        files = dict(staged_files[name])
        if name in manual_set:
            manual_origins[name] = _encode_manual_origin(files)
            _apply_manual_hiding(files, name)
        _write_skill_files(staged_skills / name, files)
    return manual_origins


def install_skills(
    home: Path,
    npx_path: Optional[str] = None,
    runner: Runner = subprocess.run,
    fetch: Fetcher = _download,
    fetch_archive: ArchiveFetcher = _download_archive,
) -> None:
    agents_dir = home / ".agents"
    lock_data, skills, names = _load_lock(agents_dir / "skills-lock.json")
    manual_set = set(_load_manual_names(agents_dir / "manual-skills.json", names))
    docs_lock = _load_docs_lock(agents_dir / DOCS_LOCK_FILENAME)

    with _install_lock(agents_dir):
        state_path = agents_dir / STATE_FILENAME
        previous_state = _load_state(state_path)
        needed: List[str] = []
        unchanged_doc_owners: List[Tuple[str, str, str, str]] = []
        verify_budgets = _InstallBudgets()
        verified_doc_cache: Dict[str, str] = {}
        for name in names:
            owners = _check_installed_current(
                home,
                name,
                skills[name],
                name in manual_set,
                previous_state.get(name),
                docs_lock,
                verify_budgets,
                verified_doc_cache,
            )
            if owners is None:
                needed.append(name)
            else:
                unchanged_doc_owners.extend(owners)

        if not needed:
            pruned = {
                name: previous_state[name] for name in names if name in previous_state
            }
            if pruned != previous_state or not state_path.is_file():
                _save_state(state_path, pruned)
            return

        budgets = _InstallBudgets()
        with tempfile.TemporaryDirectory(
            prefix=".skills-stage-", dir=agents_dir
        ) as directory:
            staged_skills = Path(directory) / "skills"
            staged_skills.mkdir()

            staged_files, archive_docs = _stage_needed_skills(
                home,
                lock_data,
                skills,
                needed,
                npx_path,
                runner,
                fetch_archive,
                budgets,
            )
            manual_origins = _materialize_staged_skills(
                staged_files, needed, manual_set, staged_skills
            )
            docs_by_skill = _stage_docs(
                skills,
                staged_files,
                archive_docs,
                needed,
                agents_dir,
                fetch,
                docs_lock,
                unchanged_doc_owners,
                budgets,
            )

            destination = _ensure_unlinked_dir(agents_dir, Path("skills"))
            for name in needed:
                _replace_directory(staged_skills / name, destination / name)

            updated_state = _build_updated_state(
                names,
                skills,
                manual_set,
                set(needed),
                previous_state,
                manual_origins,
                docs_by_skill,
            )
            _save_state(state_path, updated_state)


if __name__ == "__main__":
    install_skills(Path.home())
