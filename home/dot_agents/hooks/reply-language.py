"""Stop and PreToolUse hook shared by every agent for reply language, banned words, and em dashes.

Usage: reply-language.py claude|codex|agy               (Stop hook JSON on stdin)
       reply-language.py write-claude|write-codex|write-agy  (PreToolUse hook JSON on stdin)
       reply-language.py check                           ({"user": [oldest, ..., newest], "reply": "..."} on stdin)
       reply-language.py write-check                     ({"path": "...", "texts": ["..."]} on stdin)

The language is set by the user's own latest substantial message. Tool output,
agent and task messages, summaries and system text never count, and a short
English line ("continue") after Chinese keeps Chinese.

Exit code 2 makes Claude and Codex continue, so errors exit 0 and let the call through.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
import json
from pathlib import Path
import re
import sys

REASON = (
    "用户最近的消息是中文，用中文重写这条回复（技术名词可以保留英文）。"
    "如果用户要的成品本身就是英文（英文的 PR、邮件、文档等），成品保持英文，只把说明部分改成中文。"
)

BANNED_WORDS = ("收口", "夹具", "根因", "防线", "杠杆", "一句话", "旧壳", "新壳", "继承壳", "薄壳", "空壳")
BANNED_REASON = "回复里用了禁用词 {words}，换成具体说法后重写这条回复。"
EM_DASH = re.compile(r"[\u2014\u2015]")
EM_DASH_REASON = "回复里用了破折号或 em dash（\u2014 / \u2014\u2014），改成逗号、冒号、括号或拆成两句后重写这条回复。"
WRITE_DASH_REASON = "写入 {path} 的新文本里用了破折号或 em dash（\u2014 / \u2014\u2014），改成逗号、冒号、括号或拆成两句后再写入。"
PROSE_SUFFIXES = frozenset({".md", ".mdx", ".txt", ".rst"})
PATCH_HEADERS = ("*** Add File: ", "*** Update File: ")

MACHINE_BLOCK = re.compile(
    r"<(system-reminder|paseo-system|paseo-message|task-notification|chat-history-summary|"
    r"local-command-stdout|local-command-stderr|local-command-caveat|"
    r"command-name|command-message|assistant_citations)\b.*?</\1>"
    r"|<paseo-message\b[^>]*/>",
    re.S,
)
COMMAND_ARGS = re.compile(r"<command-args>(.*?)</command-args>", re.S)
AGENT_SENT = re.compile(r"^\[[^\]]*sent this message, not the user\.\]")
PASEO_MACHINE_EVENT = re.compile(
    r'<paseo-message\b[^>]*\bkind="(?:agent-notification|permission-request)"|<permission-request\b'
)
CODE = re.compile(r"```.*?(```|$)|`[^`\n]*`|https?://\S+|[\w.~-]*[/\\][\w./\\~-]+", re.S)
CJK = re.compile(r"[㐀-鿿豈-﫿]")
LATIN = re.compile(r"[A-Za-z]")

SHORT_LINE = 40
MIN_REPLY_LETTERS = 40
MIN_CJK_SHARE = 0.1


def human_text(text: str) -> str:
    """The part of a user-role message the user typed; empty when it came from a machine."""
    if AGENT_SENT.match(text.lstrip()) or PASEO_MACHINE_EVENT.search(text):
        return ""
    args = COMMAND_ARGS.findall(text)
    if args:
        return " ".join(args).strip()
    return MACHINE_BLOCK.sub("", text).strip()


def wants_chinese(user_messages: Iterable[str]) -> bool:
    """Newest first: the first message that has Chinese or is not a short line decides."""
    for text in user_messages:
        if CJK.search(text):
            return True
        if len(text) > SHORT_LINE:
            return False
    return False


def is_off_language(reply: str) -> bool:
    prose = CODE.sub(" ", reply)
    cjk = len(CJK.findall(prose))
    latin = len(LATIN.findall(prose))
    if latin < MIN_REPLY_LETTERS:
        return False
    return cjk / (cjk + latin) < MIN_CJK_SHARE


def must_rewrite(user_messages: Iterable[str], reply: str) -> bool:
    return is_off_language(reply) and wants_chinese(user_messages)


def texts(content) -> Iterator[str]:
    if isinstance(content, str):
        yield content
        return
    for part in content or []:
        if part.get("type") in ("text", "input_text", "output_text"):
            yield part.get("text", "")


def read_jsonl(path: str | None) -> list[dict]:
    if not path:
        return []
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    entries = []
    for line in lines:
        try:
            entries.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return entries


def claude_turns(entries: list[dict]) -> tuple[list[str], str]:
    users, reply = [], ""
    for entry in entries:
        message = entry.get("message") or {}
        if entry.get("type") == "assistant":
            text = "\n".join(texts(message.get("content")))
            if text.strip():
                reply = text
        elif entry.get("type") == "user" and not (
            entry.get("isMeta") or entry.get("isCompactSummary") or entry.get("toolUseResult") is not None
        ):
            users.append("\n".join(texts(message.get("content"))))
    return users, reply


def codex_turns(entries: list[dict]) -> tuple[list[str], str]:
    users = []
    for entry in entries:
        payload = entry.get("payload") or {}
        if entry.get("type") != "event_msg":
            continue
        item = payload.get("item") or {}
        if payload.get("type") == "item_completed" and item.get("type") == "UserMessage":
            users.append("\n".join(texts(item.get("content"))))
    return users, ""


USER_REQUEST = re.compile(r"<USER_REQUEST>(.*?)</USER_REQUEST>", re.S)


def agy_turns(entries: list[dict]) -> tuple[list[str], str]:
    users, reply = [], ""
    for entry in entries:
        content = entry.get("content") or ""
        if entry.get("type") == "USER_INPUT":
            users.append(" ".join(USER_REQUEST.findall(content)) or content)
        elif entry.get("type") == "PLANNER_RESPONSE" and content.strip():
            reply = content
    return users, reply


def decide(turns: tuple[list[str], str], reply: str | None) -> str | None:
    """Why the reply has to be rewritten, or None to let it through."""
    users, transcript_reply = turns
    reply = reply or transcript_reply
    spoken = [t for t in (human_text(u) for u in reversed(users)) if t]
    if must_rewrite(spoken, reply):
        return REASON
    prose = CODE.sub(" ", reply)
    reasons = []
    used = [word for word in BANNED_WORDS if word in prose]
    if used:
        reasons.append(BANNED_REASON.format(words="、".join(used)))
    if EM_DASH.search(prose):
        reasons.append(EM_DASH_REASON)
    return " ".join(reasons) if reasons else None


def claude(event: dict) -> dict | None:
    if event.get("stop_hook_active"):
        return None
    turns = claude_turns(read_jsonl(event.get("transcript_path")))
    if reason := decide(turns, event.get("last_assistant_message")):
        return {"decision": "block", "reason": reason}
    return None


def codex(event: dict) -> dict | None:
    if event.get("stop_hook_active"):
        return None
    turns = codex_turns(read_jsonl(event.get("transcript_path")))
    if reason := decide(turns, event.get("last_assistant_message")):
        return {"decision": "block", "reason": reason}
    return None


def agy(event: dict) -> dict | None:
    if event.get("continuationActive") or event.get("terminationReason", "NO_TOOL_CALL") != "NO_TOOL_CALL":
        return None
    turns = agy_turns(read_jsonl(event.get("transcriptPath")))
    if reason := decide(turns, None):
        return {"decision": "continue", "reason": reason}
    return None


def check(request: dict) -> dict:
    reason = decide((request.get("user", []), ""), request.get("reply"))
    return {"rewrite": reason is not None, "reason": reason or REASON}


def check_write_texts(path: str, snippets: Iterable[str]) -> str | None:
    if Path(path).suffix.lower() not in PROSE_SUFFIXES:
        return None
    for snippet in snippets:
        if snippet and EM_DASH.search(CODE.sub(" ", snippet)):
            return WRITE_DASH_REASON.format(path=path)
    return None


def extract_patch_additions(patch: str) -> dict[str, list[str]]:
    added: dict[str, list[str]] = {}
    current_path: str | None = None
    for line in patch.splitlines():
        if line.startswith(PATCH_HEADERS):
            current_path = line.split(": ", 1)[1].strip()
        elif line.startswith("*** Move to: ") and current_path is not None:
            current_path = line.split(": ", 1)[1].strip()
        elif line.startswith(("*** Delete File: ", "*** End Patch")):
            current_path = None
        elif current_path is not None and line.startswith("+"):
            added.setdefault(current_path, []).append(line[1:])
    return added


def deny_pre_tool_use(reason: str) -> dict:
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }
    }


def write_claude(event: dict) -> dict | None:
    tool_input = event.get("tool_input") or {}
    snippets = _claude_snippets(event.get("tool_name"), tool_input)
    if snippets is None:
        return None
    if reason := check_write_texts(tool_input.get("file_path") or "", snippets):
        return deny_pre_tool_use(reason)
    return None


def _claude_snippets(tool_name: str | None, tool_input: dict) -> list[str] | None:
    if tool_name == "Write":
        return [tool_input.get("content") or ""]
    if tool_name == "Edit":
        return [tool_input.get("new_string") or ""]
    if tool_name == "MultiEdit":
        return [e.get("new_string") or "" for e in tool_input.get("edits") or []]
    return None


def write_agy(event: dict) -> dict | None:
    tool_call = event.get("toolCall") or {}
    args = tool_call.get("args") or {}
    snippets = _agy_snippets(tool_call.get("name"), args)
    if snippets is None:
        return None
    if reason := check_write_texts(args.get("Path") or "", snippets):
        return {"decision": "deny", "reason": reason}
    return None


def _agy_snippets(name: str | None, args: dict) -> list[str] | None:
    if name == "write_file":
        return [args.get("Content") or ""]
    if name == "edit_file":
        edits = args.get("Edits") or []
        return [e.get("Replacement") or "" for e in edits] if edits else [args.get("Replacement") or ""]
    return None


def write_codex(event: dict) -> dict | None:
    if event.get("tool_name") != "apply_patch":
        return None
    patch = (event.get("tool_input") or {}).get("command") or ""
    for path, lines in extract_patch_additions(patch).items():
        if reason := check_write_texts(path, ["\n".join(lines)]):
            return deny_pre_tool_use(reason)
    return None


def write_check(request: dict) -> dict:
    reason = check_write_texts(request.get("path") or "", request.get("texts") or [])
    return {"rewrite": reason is not None, "reason": reason or ""}


ADAPTERS = {
    "claude": claude,
    "codex": codex,
    "agy": agy,
    "check": check,
    "write-claude": write_claude,
    "write-codex": write_codex,
    "write-agy": write_agy,
    "write-check": write_check,
}


def main(argv: list[str]) -> int:
    if len(argv) != 2 or argv[1] not in ADAPTERS:
        print(__doc__, file=sys.stderr)
        return 0 if argv[1:] in (["-h"], ["--help"]) else 1
    try:
        event = json.loads(sys.stdin.buffer.read().decode("utf-8") or "{}")
        output = ADAPTERS[argv[1]](event)
    except Exception:
        return 0
    if output is not None:
        sys.stdout.write(json.dumps(output))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
