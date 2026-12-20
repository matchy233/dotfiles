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

    def test_chinese_prompt_requires_chinese_reply_and_blocks_banned_words(self) -> None:
        self.assertEqual(
            self.hook.decide(
                (["请帮我检查这段配置有没有问题"], ""),
                "I checked the config file and found no syntax errors or missing keys anywhere.",
            ),
            self.hook.REASON,
        )
        self.assertIn(
            "收口",
            self.hook.decide((["请帮我检查这段配置有没有问题"], ""), "这里需要把所有入口收口到一个函数里。"),
        )
        self.assertIn(
            "杠杆",
            self.hook.decide((["请帮我检查这段配置有没有问题"], ""), "这个改动是一个高杠杆优化。"),
        )
        self.assertIsNone(
            self.hook.decide((["请帮我检查这段配置有没有问题"], ""), "这个守护进程目前运行正常。"),
        )
        self.assertIsNone(
            self.hook.decide((["请帮我检查这段配置有没有问题"], ""), "这里不要在正文写 `收口`，直接说明合并到哪里。"),
        )


if __name__ == "__main__":
    unittest.main()
