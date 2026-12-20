"""Pure validation checks for repository docs, manifests, config invariants, and test hygiene."""

from __future__ import annotations

import ast
from collections.abc import Iterable
from pathlib import Path
import re

FENCED_CODE = re.compile(r"^([`~]{3,}).*?\n.*?^\1[ \t]*$", re.MULTILINE | re.DOTALL)
INLINE_CODE = re.compile(r"`([^`\n]+)`")
MARKDOWN_LINK = re.compile(r"(?<!!)\[[^\]]+\]\(([^)\s]+)\)")
HEADING = re.compile(r"^#{1,6}\s+(.+?)\s*#*\s*$", re.MULTILINE)
REPO_PATH_PREFIXES = (
    "home/",
    "docs/",
    "scripts/",
    "tests/",
    ".githooks/",
    ".github/",
    "userscripts/",
    "setup.ps1",
)
PLACEHOLDER_CHARS = ("*", "<", ">", "{", "}", "...")
_HOME_USER = r"[\w.-]*\w[\w.-]*"
PERSONAL_HOME_PATH = re.compile(
    rf"(?:"
    rf"(?<![\w.~])(?<!:/)/(?:Users|home)/({_HOME_USER})"
    rf"|(?<![\w./~])-[A-Za-z]+/(?:Users|home)/({_HOME_USER})"
    rf"|(?<![\w])[A-Za-z]:\\{{1,2}}Users\\{{1,2}}({_HOME_USER})"
    rf"|(?<![\w./~])[-/][A-Za-z]+[A-Za-z]:\\{{1,2}}Users\\{{1,2}}({_HOME_USER})"
    rf")"
)
AGENTS_SKILL_REF = re.compile(r"~/.agents/skills/([A-Za-z0-9._-]+)/SKILL\.md")
UB_TOOL_LINE = re.compile(r"^.*~/.agents/tools/unclebob/[^\n]*$", re.MULTILINE)
PYTHON_VERSION = re.compile(r"^\d+\.\d+(?:\.\d+)?(?:(?:a|b|rc)\d+)?$")
ALLOWED_PACKAGE_KEYS = frozenset(
    {
        "name",
        "winget",
        "winget_installer_type",
        "winget_override",
        "winget_source",
        "scoop",
        "apt",
        "brew",
        "installer",
        "login",
    }
)


def strip_fenced_code(markdown: str) -> str:
    return FENCED_CODE.sub("", markdown)


def _heading_slug(title: str) -> str:
    plain = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", title)
    plain = plain.replace("`", "")
    cleaned = re.sub(r"[^\w\s-]", "", plain.lower()).strip()
    return cleaned.replace(" ", "-")


def gfm_heading_slugs(markdown: str) -> set[str]:
    counts: dict[str, int] = {}
    slugs: set[str] = set()
    for match in HEADING.finditer(strip_fenced_code(markdown)):
        base = _heading_slug(match.group(1))
        if not base:
            continue
        seen = counts.get(base, 0)
        counts[base] = seen + 1
        slugs.add(base if seen == 0 else f"{base}-{seen}")
    return slugs


def _is_repo_path_token(token: str) -> bool:
    if not token.startswith(REPO_PATH_PREFIXES):
        return False
    if any(ch in token for ch in PLACEHOLDER_CHARS):
        return False
    if " -" in token or token.endswith("/"):
        return False
    return True


def _check_backtick_paths(root: Path, doc: Path, stripped: str) -> list[str]:
    errors: list[str] = []
    rel_doc = doc.relative_to(root).as_posix()
    for match in INLINE_CODE.finditer(stripped):
        token = match.group(1).strip().rstrip(".,;:")
        if not _is_repo_path_token(token):
            continue
        if not (root / token).exists():
            errors.append(f"{rel_doc}: missing repo path `{token}`")
    return errors


def _resolve_link_target(root_resolved: Path, doc: Path, file_part: str) -> Path | None:
    if not file_part:
        target = doc
    elif file_part.startswith("/") or Path(file_part).is_absolute():
        return None
    else:
        target = doc.parent / file_part
    resolved = target.resolve()
    if not resolved.is_relative_to(root_resolved):
        return None
    return resolved


def _check_markdown_links(root: Path, doc: Path, stripped: str) -> list[str]:
    errors: list[str] = []
    rel_doc = doc.relative_to(root).as_posix()
    root_resolved = root.resolve()
    no_code = INLINE_CODE.sub("", stripped)
    for match in MARKDOWN_LINK.finditer(no_code):
        href = match.group(1)
        if href.startswith(("http://", "https://", "mailto:")):
            continue
        file_part, _, anchor = href.partition("#")
        target = _resolve_link_target(root_resolved, doc, file_part)
        if target is None:
            errors.append(f"{rel_doc}: link escapes repository root `{href}`")
            continue
        if not target.exists():
            errors.append(f"{rel_doc}: broken link `{href}`")
            continue
        if anchor and target.is_file():
            slugs = gfm_heading_slugs(target.read_text(encoding="utf-8"))
            if anchor not in slugs:
                errors.append(f"{rel_doc}: broken anchor `{href}`")
    return errors


def check_doc_references(root: Path, doc_paths: Iterable[Path]) -> list[str]:
    errors: list[str] = []
    for doc in doc_paths:
        stripped = strip_fenced_code(doc.read_text(encoding="utf-8"))
        errors.extend(_check_backtick_paths(root, doc, stripped))
        errors.extend(_check_markdown_links(root, doc, stripped))
    return errors


def _validate_lock_skills(lock_data: dict) -> tuple[set[str], list[str]]:
    errors: list[str] = []
    skills = lock_data.get("skills")
    if not isinstance(skills, dict):
        return set(), ["skills-lock.json: missing `skills` mapping"]
    names: set[str] = set()
    for name, entry in skills.items():
        if not isinstance(name, str) or Path(name).name != name or name in {"", ".", ".."}:
            errors.append(f"skills-lock.json: invalid skill name {name!r}")
            continue
        names.add(name)
        if not isinstance(entry, dict) or not entry.get("source") or not entry.get("computedHash"):
            errors.append(f"skills-lock.json: skill `{name}` missing source or computedHash")
    return names, errors


def _validate_manual_skills(
    manual_names: list[str], lock_skills: set[str]
) -> tuple[set[str], list[str]]:
    seen: set[str] = set()
    errors: list[str] = []
    for name in manual_names:
        if name in seen:
            errors.append(f"manual-skills.json: duplicate entry `{name}`")
            continue
        seen.add(name)
        if name not in lock_skills:
            errors.append(f"manual-skills.json: `{name}` is not in skills-lock.json")
    return seen, errors


def _check_agents_skill_refs(
    agents_md: str, available_skills: set[str], manual_skills: set[str]
) -> list[str]:
    errors: list[str] = []
    matches = list(AGENTS_SKILL_REF.finditer(agents_md))
    for idx, match in enumerate(matches):
        name = match.group(1)
        line_end = agents_md.find("\n", match.end())
        limit = len(agents_md) if line_end == -1 else line_end
        if idx + 1 < len(matches):
            limit = min(limit, matches[idx + 1].start())
        trailing = agents_md[match.end() : limit]
        if name not in available_skills:
            errors.append(f"AGENTS.md: referenced skill `{name}` not in lockfile or custom skills")
        if "(manual-only" in trailing and name not in manual_skills:
            errors.append(f"AGENTS.md: `{name}` marked manual-only but absent from manual-skills.json")
    return errors


def _check_agents_ub_tools(agents_md: str, ub_tools: set[str]) -> list[str]:
    errors: list[str] = []
    for line_match in UB_TOOL_LINE.finditer(agents_md):
        for tool in INLINE_CODE.findall(line_match.group(0)):
            if not any(sep in tool for sep in ("/", "\\", " ")) and tool not in ub_tools:
                errors.append(f"AGENTS.md: ub-mode tool `{tool}` missing from ub-tools.yaml")
    return errors


def _check_agents_references(
    agents_md: str, available_skills: set[str], manual_skills: set[str], ub_tools: set[str]
) -> list[str]:
    return _check_agents_skill_refs(agents_md, available_skills, manual_skills) + _check_agents_ub_tools(
        agents_md, ub_tools
    )


def check_skill_manifest(
    lock_data: dict,
    manual_names: list[str],
    custom_skills: set[str],
    agents_md: str,
    ub_tools: set[str],
) -> list[str]:
    lock_skills, errors = _validate_lock_skills(lock_data)
    manual_skills, manual_errors = _validate_manual_skills(manual_names, lock_skills)
    errors.extend(manual_errors)
    errors.extend(_check_agents_references(agents_md, lock_skills | custom_skills, manual_skills, ub_tools))
    return errors


def check_personal_home_paths(entries: Iterable[tuple[str, str]]) -> list[str]:
    return [
        f"{label}: personal home path `{match.group(0)}`"
        for label, text in entries
        for match in PERSONAL_HOME_PATH.finditer(text)
    ]


def check_packages_invariants(packages_data: dict) -> list[str]:
    errors: list[str] = []
    python_version = str((packages_data.get("python") or {}).get("version", ""))
    if not PYTHON_VERSION.fullmatch(python_version):
        errors.append(f"packages.yaml: invalid python.version `{python_version}`")
    tiers = packages_data.get("packages") or {}
    for tier, items in tiers.items():
        for entry in items:
            unknown = sorted(set(entry) - ALLOWED_PACKAGE_KEYS)
            if unknown:
                errors.append(f"packages.yaml:{tier}/{entry.get('name')}: unknown keys {unknown}")
            if entry.get("name") == "Winc" and ({"scoop", "brew"} & set(entry)):
                errors.append("packages.yaml: Winc must not use scoop or brew")
    return errors


def _is_path_constructor(func: ast.expr) -> bool:
    if isinstance(func, ast.Name):
        return func.id == "Path"
    return isinstance(func, ast.Attribute) and func.attr == "Path"


def _is_file_path_resolve(node: ast.Call) -> bool:
    if not (isinstance(node.func, ast.Attribute) and node.func.attr == "resolve"):
        return False
    target = node.func.value
    if not (isinstance(target, ast.Call) and len(target.args) == 1 and _is_path_constructor(target.func)):
        return False
    arg = target.args[0]
    return isinstance(arg, ast.Name) and arg.id == "__file__"


WINDOWS_DRIVE_PREFIX = re.compile(r"(?:^|;)[A-Za-z]:[\\/]")


def _has_posix_path_colon(text: str) -> bool:
    return ":" in WINDOWS_DRIVE_PREFIX.sub("", text)


def _is_colon_delimited_path_expr(expr: ast.expr) -> bool:
    if isinstance(expr, ast.Constant) and isinstance(expr.value, str):
        return _has_posix_path_colon(expr.value)
    if isinstance(expr, ast.JoinedStr):
        sample = "".join(
            part.value if isinstance(part, ast.Constant) and isinstance(part.value, str) else "_VAR_"
            for part in expr.values
        )
        return _has_posix_path_colon(sample)
    return False


def _is_os_target(expr: ast.expr) -> bool:
    if isinstance(expr, ast.Name):
        return expr.id == "os"
    return isinstance(expr, ast.Attribute) and expr.attr == "os"


def _is_pathsep_patch(expr: ast.expr) -> bool:
    if not isinstance(expr, ast.Call):
        return False
    func = expr.func
    if isinstance(func, ast.Attribute) and func.attr == "object" and len(expr.args) >= 2:
        return (
            _is_os_target(expr.args[0])
            and isinstance(expr.args[1], ast.Constant)
            and expr.args[1].value == "pathsep"
        )
    if (
        (isinstance(func, ast.Attribute) and func.attr == "patch")
        or (isinstance(func, ast.Name) and func.id == "patch")
    ) and expr.args:
        target = expr.args[0]
        return (
            isinstance(target, ast.Constant)
            and isinstance(target.value, str)
            and (target.value == "os.pathsep" or target.value.endswith(".os.pathsep"))
        )
    return False


def _colon_path_lines_on_node(node: ast.AST) -> list[int]:
    if isinstance(node, ast.Dict):
        return [
            node.lineno
            for key, value in zip(node.keys, node.values)
            if isinstance(key, ast.Constant)
            and key.value == "PATH"
            and value is not None
            and _is_colon_delimited_path_expr(value)
        ]
    if isinstance(node, ast.Assign) and _is_colon_delimited_path_expr(node.value):
        if any(
            isinstance(target, ast.Subscript)
            and isinstance(target.slice, ast.Constant)
            and target.slice.value == "PATH"
            for target in node.targets
        ):
            return [node.lineno]
    if isinstance(node, ast.keyword) and node.arg == "PATH" and _is_colon_delimited_path_expr(node.value):
        return [getattr(node, "lineno", node.value.lineno)]
    return []


def _scan_unmocked_pathsep(node: ast.AST, mocked: bool) -> tuple[bool, list[int]]:
    if isinstance(node, (ast.With, ast.AsyncWith)):
        if any(_is_pathsep_patch(item.context_expr) for item in node.items):
            mocked = True
    uses_pathsep = (not mocked) and isinstance(node, ast.Attribute) and node.attr == "pathsep"
    colon_lines = [] if mocked else _colon_path_lines_on_node(node)
    for child in ast.iter_child_nodes(node):
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        child_uses, child_lines = _scan_unmocked_pathsep(child, mocked)
        uses_pathsep = uses_pathsep or child_uses
        colon_lines.extend(child_lines)
    return uses_pathsep, colon_lines


def _check_hygiene_node(label: str, node: ast.AST) -> list[str]:
    if isinstance(node, ast.Call) and _is_file_path_resolve(node):
        return [f"{label}:{node.lineno}: use Path(__file__).absolute() instead of .resolve()"]
    if isinstance(node, ast.ImportFrom) and node.module == "script_loading":
        return [f"{label}:{node.lineno}: use `from tests.script_loading import ...`"]
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        decorated_mock = any(_is_pathsep_patch(dec) for dec in node.decorator_list)
        uses_pathsep, colon_lines = _scan_unmocked_pathsep(node, decorated_mock)
        if uses_pathsep:
            return [
                f"{label}:{lineno}: use os.pathsep.join(...) instead of literal ':' in PATH when using os.pathsep"
                for lineno in colon_lines
            ]
    return []


def check_test_hygiene(entries: Iterable[tuple[str, str]]) -> list[str]:
    errors: list[str] = []
    for label, source in entries:
        tree = ast.parse(source, filename=label)
        for node in ast.walk(tree):
            errors.extend(_check_hygiene_node(label, node))
    return errors
