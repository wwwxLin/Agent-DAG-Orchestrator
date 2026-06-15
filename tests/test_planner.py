from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from agent_dag_orchestrator import AgentContext, MockPlannerProvider, orchestrate, parse_plan, register_agent


@register_agent("researcher", "Researcher", "Research", icon="R")
def researcher(ctx: AgentContext) -> str:
    return "research"


@register_agent("analyst", "Analyst", "Analyze", icon="A")
def analyst(ctx: AgentContext) -> str:
    return "analysis"


@register_agent("writer", "Writer", "Write", icon="W")
def writer(ctx: AgentContext) -> str:
    return "write"


AGENTS = [researcher, analyst, writer]


class PlannerProviderStub:
    def __init__(self, raw: str, should_raise: bool = False) -> None:
        self.raw = raw
        self.should_raise = should_raise
        self.system_prompt = ""

    def generate_plan(self, user_input, agents, system_prompt, temperature=0.3):
        self.system_prompt = system_prompt
        if self.should_raise:
            raise RuntimeError("provider failed")
        return self.raw


class PlannerTests(unittest.TestCase):
    def test_parse_pure_json_plan(self) -> None:
        raw = json.dumps(
            [
                {"agent_id": "researcher", "subtask": "research", "depends_on": []},
                {"agent_id": "writer", "subtask": "write", "depends_on": ["researcher"]},
            ]
        )
        plan = parse_plan(raw, AGENTS, "task")
        self.assertEqual([item.agent_id for item in plan], ["researcher", "writer"])
        self.assertEqual(plan[1].depends_on, ["researcher"])

    def test_parse_json_wrapped_in_text(self) -> None:
        raw = 'Here is the plan: [{"agent_id":"analyst","subtask":"analyze","depends_on":[]}]'
        plan = parse_plan(raw, AGENTS, "task")
        self.assertEqual(len(plan), 1)
        self.assertEqual(plan[0].agent_id, "analyst")

    def test_invalid_json_falls_back_to_parallel_plan(self) -> None:
        plan = parse_plan("not json", AGENTS, "task")
        self.assertEqual({item.agent_id for item in plan}, {"researcher", "analyst", "writer"})
        self.assertTrue(all(item.depends_on == [] for item in plan))

    def test_unknown_agent_is_filtered(self) -> None:
        raw = json.dumps(
            [
                {"agent_id": "ghost", "subtask": "bad", "depends_on": []},
                {"agent_id": "writer", "subtask": "write", "depends_on": ["ghost", "writer"]},
            ]
        )
        plan = parse_plan(raw, AGENTS, "task")
        self.assertEqual(len(plan), 1)
        self.assertEqual(plan[0].agent_id, "writer")
        self.assertEqual(plan[0].depends_on, ["writer"])

    def test_empty_plan_falls_back(self) -> None:
        plan = parse_plan("[]", AGENTS, "task")
        self.assertEqual(len(plan), len(AGENTS))

    def test_provider_exception_falls_back(self) -> None:
        plan = orchestrate("task", AGENTS, PlannerProviderStub("[]", should_raise=True))
        self.assertEqual(len(plan), len(AGENTS))

    def test_mock_planner_creates_mixed_dag(self) -> None:
        plan = orchestrate("分析市场", AGENTS, MockPlannerProvider())
        by_id = {item.agent_id: item for item in plan}
        self.assertEqual(by_id["analyst"].depends_on, ["researcher"])
        self.assertIn("analyst", by_id["writer"].depends_on)

    def test_reference_materials_are_included_in_planner_prompt(self) -> None:
        raw = json.dumps([{"agent_id": "researcher", "subtask": "research", "depends_on": []}])
        provider = PlannerProviderStub(raw)

        orchestrate("分析市场", AGENTS, provider, reference_materials=["内部口径：重点看转化率"])

        self.assertIn("内部口径", provider.system_prompt)


if __name__ == "__main__":
    unittest.main()
