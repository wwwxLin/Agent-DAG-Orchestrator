from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from demo_app.agents import (  # noqa: E402
    AgentLLMSettings,
    _coerce_react_payload,
    _compress_react_memory,
)


class ReactAgentTests(unittest.TestCase):
    def test_react_rounds_are_clamped(self) -> None:
        low = AgentLLMSettings.from_request("mock", max_react_rounds=0)
        high = AgentLLMSettings.from_request("mock", max_react_rounds=99)
        self.assertEqual(low.max_react_rounds, 1)
        self.assertEqual(high.max_react_rounds, 10)

    def test_react_payload_accepts_json_wrapped_in_text(self) -> None:
        raw = 'Result: {"thought":"check","action":"draft","observation":"use upstream","answer":""}'
        payload = _coerce_react_payload(raw)
        self.assertEqual(payload["action"], "draft")
        self.assertEqual(payload["observation"], "use upstream")

    def test_force_final_turns_plain_text_into_answer(self) -> None:
        payload = _coerce_react_payload("最终报告内容", force_final=True)
        self.assertEqual(payload["action"], "final")
        self.assertEqual(payload["answer"], "最终报告内容")

    def test_memory_compression_keeps_round_summary(self) -> None:
        memory = _compress_react_memory(
            "已有记忆",
            {"action": "reason", "observation": "发现关键约束", "answer": ""},
            2,
        )
        self.assertIn("已有记忆", memory)
        self.assertIn("第 2 轮", memory)
        self.assertIn("发现关键约束", memory)


if __name__ == "__main__":
    unittest.main()
