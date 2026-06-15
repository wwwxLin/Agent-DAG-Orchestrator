from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from agent_dag_orchestrator import (  # noqa: E402
    MockAgentDesignerProvider,
    design_agents,
    parse_agent_blueprints,
)


class AgentDesignerProviderStub:
    def __init__(self, raw: str, should_raise: bool = False) -> None:
        self.raw = raw
        self.should_raise = should_raise
        self.system_prompt = ""

    def generate_agents(self, user_input, system_prompt, temperature=0.35):
        self.system_prompt = system_prompt
        if self.should_raise:
            raise RuntimeError("designer failed")
        return self.raw


class AgentDesignerTests(unittest.TestCase):
    def test_parse_pure_json_blueprints(self) -> None:
        raw = json.dumps(
            [
                {
                    "id": "Market Researcher",
                    "name": "Market Researcher",
                    "role": "Research competitors",
                    "icon": "MR",
                    "skills": ["Research", "Source Review"],
                    "output_contract": "Competitor notes",
                },
                {
                    "id": "final_writer",
                    "name": "Final Writer",
                    "role": "Write final report",
                    "icon": "FW",
                },
            ]
        )
        blueprints = parse_agent_blueprints(raw, user_input="task")
        self.assertEqual([item.id for item in blueprints], ["market_researcher", "final_writer"])
        self.assertEqual(blueprints[0].skills, ["research", "source_review"])

    def test_text_wrapped_json_is_parsed(self) -> None:
        raw = 'Agents: [{"id":"analyst","name":"Analyst","role":"Analyze","icon":"A"}]'
        blueprints = parse_agent_blueprints(raw, user_input="task")
        self.assertTrue(any(item.id == "final_synthesizer" for item in blueprints))

    def test_invalid_json_falls_back_to_task_adaptive_blueprints(self) -> None:
        blueprints = parse_agent_blueprints("not json", user_input="分析短视频市场")
        self.assertTrue(any(item.id == "market_researcher" for item in blueprints))
        self.assertTrue(any("final" in item.id for item in blueprints))

    def test_provider_exception_falls_back(self) -> None:
        blueprints = design_agents(
            "实现一个 Python API",
            provider=AgentDesignerProviderStub("[]", should_raise=True),
        )
        self.assertTrue(any(item.id == "solution_architect" for item in blueprints))

    def test_mock_agent_designer_works_without_key(self) -> None:
        blueprints = design_agents("写一份市场分析", provider=MockAgentDesignerProvider())
        self.assertGreaterEqual(len(blueprints), 3)
        self.assertTrue(any("final" in item.id for item in blueprints))

    def test_reference_materials_are_included_in_design_prompt(self) -> None:
        raw = json.dumps(
            [
                {
                    "id": "conversion_analyst",
                    "name": "Conversion Analyst",
                    "role": "Analyze conversion data",
                    "icon": "CA",
                },
                {
                    "id": "final_writer",
                    "name": "Final Writer",
                    "role": "Write final report",
                    "icon": "FW",
                },
            ]
        )
        provider = AgentDesignerProviderStub(raw)

        design_agents(
            "分析增长问题",
            provider=provider,
            reference_materials=["内部资料：重点关注付费转化漏斗"],
        )

        self.assertIn("付费转化漏斗", provider.system_prompt)


if __name__ == "__main__":
    unittest.main()
