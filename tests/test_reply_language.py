from pathlib import Path
import unittest

from tests.script_loading import load_script

ROOT_SCRIPT = Path(__file__).absolute().parents[1] / "home/dot_agents/hooks/reply-language.py"


class ReplyLanguageHookTest(unittest.TestCase):
    def setUp(self) -> None:
        self.hook = load_script(ROOT_SCRIPT)

    def test_english_prompt_with_chinese_paseo_message_title_stays_english(self) -> None:
        prompt = (
            "Audit the chezmoi bootstrap and script order. Report BLOCK or PASS.\n\n"
            '<paseo-message kind="agent-message" message-id="m1" '
            'source-agent-id="a1" source-agent-title="现在的这个配色有点问题呀" length="68"/>'
        )
        reply = "BLOCK: setup.sh only installs Starship and does not bootstrap chezmoi on a fresh host."

        self.assertIsNone(self.hook.decide(([prompt], ""), reply))

    def test_paseo_agent_notification_does_not_override_user_language(self) -> None:
        user_turns = [
            "Audit this branch and reply in English only, keeping it under ten lines.",
            (
                "Agent abc (中文审查任务) finished. Server: srv_1 "
                "<agent-response>已核对完毕，没有发现问题。</agent-response> "
                '<paseo-message kind="agent-notification" message-id="m2" source-agent-id="a2"/>'
            ),
        ]
        reply = "PASS: all checked files match the specification and every test passes without changes."

        self.assertIsNone(self.hook.decide((user_turns, ""), reply))

    def test_paseo_permission_request_does_not_override_user_language(self) -> None:
        user_turns = [
            "帮我检查一下配置文件里有没有过时内容",
            (
                "Agent abc (Worker) needs permission. Server: srv_1 "
                "<permission-request>{\"command\": \"pytest\"}</permission-request> "
                '<paseo-message kind="permission-request" message-id="m3" source-agent-id="a3"/>'
            ),
        ]
        reply = "I inspected the configuration files and everything looks clean with no stale settings."

        self.assertEqual(self.hook.decide((user_turns, ""), reply), self.hook.REASON)

    def test_chinese_prompt_requires_chinese_reply(self) -> None:
        self.assertEqual(
            self.hook.decide(
                (["请帮我检查这段配置有没有问题"], ""),
                "I checked the config file and found no syntax errors or missing keys anywhere.",
            ),
            self.hook.REASON,
        )
        self.assertIsNone(
            self.hook.decide((["请帮我检查这段配置有没有问题"], ""), "这个守护进程目前运行正常。"),
        )

    def test_stop_allows_wording_and_punctuation_in_replies(self) -> None:
        for prompt, reply in (
            ("帮我检查配置", "根因是配置路径不对。"),
            ("帮我检查配置", "有一个问题\u2014\u2014配置路径不对。"),
            ("Check this draft", "Keep it short \u2014 one thought per line."),
            ("帮我检查配置", "找到根因了\u2015配置路径不对。"),
        ):
            with self.subTest(reply=reply):
                self.assertIsNone(self.hook.decide(([prompt], ""), reply))

    def test_write_dash_check_filters_prose_extensions_and_code(self) -> None:
        self.assertIsNotNone(self.hook.check_write_texts("docs/note.md", ["Short — pause."]))
        self.assertIsNotNone(self.hook.check_write_texts("README.MD", ["这里有问题——需要改。"]))
        self.assertIsNotNone(self.hook.check_write_texts("notes.txt", ["Bar \u2015 here."]))
        self.assertIsNone(self.hook.check_write_texts("src/app.py", ["msg = 'a — b'"]))
        self.assertIsNone(self.hook.check_write_texts("docs/note.md", ["Use `—` or `——` only in code; 2020–2026."]))
        self.assertIsNone(self.hook.check_write_texts("docs/note.md", ["```md\nfoo — bar\n```\nClean."]))

    def test_write_adapters_for_claude_agy_codex_and_pi(self) -> None:
        claude_write = self.hook.ADAPTERS["write-claude"](
            {"tool_name": "Write", "tool_input": {"file_path": "/tmp/a.md", "content": "Hello — world"}}
        )
        self.assertEqual(claude_write["hookSpecificOutput"]["permissionDecision"], "deny")
        claude_edit = self.hook.ADAPTERS["write-claude"](
            {"tool_name": "Edit", "tool_input": {"file_path": "/tmp/a.md", "new_string": "中文——句子"}}
        )
        self.assertEqual(claude_edit["hookSpecificOutput"]["hookEventName"], "PreToolUse")
        claude_multi = self.hook.ADAPTERS["write-claude"](
            {"tool_name": "MultiEdit", "tool_input": {"file_path": "/tmp/a.rst", "edits": [{"new_string": "ok"}, {"new_string": "bad — line"}]}}
        )
        self.assertEqual(claude_multi["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertIsNone(
            self.hook.ADAPTERS["write-claude"](
                {"tool_name": "Write", "tool_input": {"file_path": "/tmp/a.py", "content": "x = '—'"}}
            )
        )

        agy_write = self.hook.ADAPTERS["write-agy"](
            {"toolCall": {"name": "write_file", "args": {"Path": "/tmp/a.md", "Content": "Bad — doc"}}}
        )
        self.assertEqual(agy_write["decision"], "deny")
        agy_edit = self.hook.ADAPTERS["write-agy"](
            {"toolCall": {"name": "edit_file", "args": {"Path": "/tmp/a.mdx", "Edits": [{"Target": "x", "Replacement": "坏——句"}]}}}
        )
        self.assertEqual(agy_edit["decision"], "deny")
        agy_single = self.hook.ADAPTERS["write-agy"](
            {"toolCall": {"name": "edit_file", "args": {"Path": "/tmp/a.md", "Replacement": "Single — edit"}}}
        )
        self.assertEqual(agy_single["decision"], "deny")

        patch_bad = (
            "*** Begin Patch\n"
            "*** Update File: notes.md\n"
            "@@ section\n"
            " unchanged — ignored\n"
            "-removed — ignored\n"
            "+added —— checked\n"
            "*** End Patch\n"
        )
        codex_bad = self.hook.ADAPTERS["write-codex"](
            {"tool_name": "apply_patch", "tool_input": {"command": patch_bad}}
        )
        self.assertEqual(codex_bad["hookSpecificOutput"]["permissionDecision"], "deny")
        patch_move = (
            "*** Begin Patch\n"
            "*** Update File: old.bin\n"
            "*** Move to: new.md\n"
            "+moved — line\n"
            "*** End Patch\n"
        )
        self.assertIsNotNone(
            self.hook.ADAPTERS["write-codex"](
                {"tool_name": "apply_patch", "tool_input": {"command": patch_move}}
            )
        )
        patch_ok = (
            "*** Begin Patch\n"
            "*** Update File: notes.md\n"
            "@@ section\n"
            " old context — ignored\n"
            "-deleted — ignored\n"
            "+clean replacement\n"
            "*** Add File: script.py\n"
            "+x = '—'\n"
            "*** End Patch\n"
        )
        self.assertIsNone(
            self.hook.ADAPTERS["write-codex"](
                {"tool_name": "apply_patch", "tool_input": {"command": patch_ok}}
            )
        )

        self.assertTrue(
            self.hook.ADAPTERS["write-check"]({"path": "README.md", "texts": ["One — two"]})["rewrite"]
        )
        self.assertFalse(
            self.hook.ADAPTERS["write-check"]({"path": "README.py", "texts": ["One — two"]})["rewrite"]
        )


if __name__ == "__main__":
    unittest.main()
