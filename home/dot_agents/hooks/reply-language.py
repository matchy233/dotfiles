"""Stop hook shared by every agent: send back a reply in the wrong language, with a banned word, or with an em dash.

Usage: reply-language.py claude|codex|agy   (hook event JSON on stdin)
       reply-language.py check              ({"user": [oldest, ..., newest], "reply": "..."} on stdin)

The language is set by the user's own latest substantial message. Tool output,
agent and task messages, summaries and system text never count, and a short
English line ("continue") after Chinese keeps Chinese.

Exit code 2 makes Claude and Codex continue, so errors exit 0 and let the reply through.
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


ADAPTERS = {"claude": claude, "codex": codex, "agy": agy, "check": check}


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
