from __future__ import annotations

import sys
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from agent_dag_orchestrator import (
    AgentContext,
    InMemoryRunStore,
    PlanItem,
    execute_dag,
    register_agent,
)


class SchedulerTests(unittest.TestCase):
    def test_parallel_nodes_start_together(self) -> None:
        barrier = threading.Barrier(2)
        starts = []

        @register_agent("a", "A", "A")
        def agent_a(ctx: AgentContext) -> str:
            starts.append(("a", time.time()))
            barrier.wait(timeout=2)
            return "a"

        @register_agent("b", "B", "B")
        def agent_b(ctx: AgentContext) -> str:
            starts.append(("b", time.time()))
            barrier.wait(timeout=2)
            return "b"

        store = InMemoryRunStore()
        result = execute_dag(
            [PlanItem("a", "A"), PlanItem("b", "B")],
            [agent_a, agent_b],
            store,
            poll_interval=0.01,
            user_input="task",
        )
        self.assertTrue(result.ok)
        self.assertEqual({item[0] for item in starts}, {"a", "b"})

    def test_dependency_output_is_passed_downstream(self) -> None:
        seen = {}

        @register_agent("up", "Up", "Up")
        def up(ctx: AgentContext) -> str:
            return "upstream output"

        @register_agent("down", "Down", "Down")
        def down(ctx: AgentContext) -> str:
            seen.update(ctx.dependency_outputs)
            return "downstream output"

        store = InMemoryRunStore()
        result = execute_dag(
            [PlanItem("up", "Up"), PlanItem("down", "Down", ["up"])],
            [up, down],
            store,
            poll_interval=0.01,
            user_input="task",
        )
        self.assertTrue(result.ok)
        self.assertEqual(seen["up"], "upstream output")

    def test_reference_materials_are_passed_to_agent_context(self) -> None:
        seen = {}

        @register_agent("a", "A", "A")
        def agent_a(ctx: AgentContext) -> str:
            seen["references"] = list(ctx.reference_materials)
            return "done"

        store = InMemoryRunStore()
        result = execute_dag(
            [PlanItem("a", "A")],
            [agent_a],
            store,
            poll_interval=0.01,
            user_input="task",
            reference_materials=["行业资料：只看 B2B 场景"],
        )

        self.assertTrue(result.ok)
        self.assertEqual(seen["references"], ["行业资料：只看 B2B 场景"])
        self.assertEqual(store.snapshot(result.run_id)["reference_materials"], ["行业资料：只看 B2B 场景"])

    def test_agent_reference_materials_are_scoped_to_matching_agent(self) -> None:
        seen = {}

        @register_agent("a", "A", "A")
        def agent_a(ctx: AgentContext) -> str:
            seen["a"] = {
                "all": list(ctx.reference_materials),
                "agent": list(ctx.agent_reference_materials),
            }
            return "a"

        @register_agent("b", "B", "B")
        def agent_b(ctx: AgentContext) -> str:
            seen["b"] = {
                "all": list(ctx.reference_materials),
                "agent": list(ctx.agent_reference_materials),
            }
            return "b"

        store = InMemoryRunStore()
        result = execute_dag(
            [PlanItem("a", "A"), PlanItem("b", "B")],
            [agent_a, agent_b],
            store,
            poll_interval=0.01,
            user_input="task",
            reference_materials=["全局资料"],
            agent_reference_materials={"a": ["A 私有资料"]},
        )

        self.assertTrue(result.ok)
        self.assertEqual(seen["a"]["agent"], ["A 私有资料"])
        self.assertEqual(seen["a"]["all"], ["全局资料", "A 私有资料"])
        self.assertEqual(seen["b"]["agent"], [])
        self.assertEqual(seen["b"]["all"], ["全局资料"])

    def test_agent_error_is_recorded(self) -> None:
        @register_agent("bad", "Bad", "Bad")
        def bad(ctx: AgentContext) -> str:
            raise RuntimeError("boom")

        store = InMemoryRunStore()
        result = execute_dag([PlanItem("bad", "Bad")], [bad], store, poll_interval=0.01)
        snapshot = store.snapshot(result.run_id)
        self.assertEqual(result.failed, ["bad"])
        self.assertEqual(snapshot["statuses"]["bad"], "error")
        self.assertEqual(snapshot["errors"]["bad"], "boom")

    def test_failed_dependency_keeps_downstream_node_stalled(self) -> None:
        @register_agent("bad", "Bad", "Bad")
        def bad(ctx: AgentContext) -> str:
            raise RuntimeError("boom")

        @register_agent("down", "Down", "Down")
        def down(ctx: AgentContext) -> str:
            return "should not run"

        store = InMemoryRunStore()
        result = execute_dag(
            [PlanItem("bad", "Bad"), PlanItem("down", "Down", ["bad"])],
            [bad, down],
            store,
            poll_interval=0.01,
        )
        snapshot = store.snapshot(result.run_id)

        self.assertEqual(result.failed, ["bad"])
        self.assertEqual(result.stalled, ["down"])
        self.assertEqual(snapshot["statuses"]["bad"], "error")
        self.assertEqual(snapshot["statuses"]["down"], "pending")

    def test_cycle_stalls_without_deadlock(self) -> None:
        @register_agent("a", "A", "A")
        def agent_a(ctx: AgentContext) -> str:
            return "a"

        @register_agent("b", "B", "B")
        def agent_b(ctx: AgentContext) -> str:
            return "b"

        store = InMemoryRunStore()
        events = []
        result = execute_dag(
            [PlanItem("a", "A", ["b"]), PlanItem("b", "B", ["a"])],
            [agent_a, agent_b],
            store,
            on_event=events.append,
            poll_interval=0.01,
        )
        self.assertEqual(set(result.stalled), {"a", "b"})
        self.assertEqual(events[-1].type, "run_stalled")


if __name__ == "__main__":
    unittest.main()
