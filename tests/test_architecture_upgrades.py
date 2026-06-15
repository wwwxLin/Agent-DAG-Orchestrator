from __future__ import annotations

import asyncio
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from agent_dag_orchestrator import (
    AsyncExecutor,
    ContextBuilder,
    ExecutionPolicy,
    GraphSpec,
    InMemoryRunStore,
    JsonArtifact,
    PlanItem,
    RunGraph,
    TextArtifact,
    execute_dag,
    register_agent,
    validate_plan,
)
from agent_dag_orchestrator.models import AgentContext


class RecordingExecutor:
    def __init__(self) -> None:
        self.submissions = []
        self._pool = ThreadPoolExecutor(max_workers=2)

    def submit(self, fn, *args, **kwargs):
        self.submissions.append((fn, args, kwargs))
        return self._pool.submit(fn, *args, **kwargs)

    def shutdown(self, wait: bool = True) -> None:
        self._pool.shutdown(wait=wait)


class ArchitectureUpgradeTests(unittest.TestCase):
    def test_graph_validation_reports_cycles_and_policy_issues(self) -> None:
        plan = [PlanItem("a", "A", ["b"]), PlanItem("b", "B", ["a"])]
        policy = ExecutionPolicy(max_nodes=1, blocked_agents={"b"})
        result = validate_plan(plan, policy=policy)

        codes = {issue.code for issue in result.issues}
        self.assertFalse(result.ok)
        self.assertIn("cycle", codes)
        self.assertIn("max_nodes_exceeded", codes)
        self.assertIn("blocked_agent_used", codes)

    def test_run_graph_uses_online_kahn_ready_queue(self) -> None:
        run_graph = RunGraph(
            GraphSpec.from_plan(
                [
                    PlanItem("a", "A"),
                    PlanItem("b", "B", ["a"]),
                    PlanItem("c", "C", ["a", "b"]),
                ]
            )
        )

        self.assertEqual(run_graph.remaining_dependency_counts(), {"a": 0, "b": 1, "c": 2})
        self.assertEqual([node.agent_id for node in run_graph.ready_nodes()], ["a"])
        self.assertEqual(run_graph.ready_nodes(), [])

        run_graph.mark_running("a")
        run_graph.mark_done("a")
        self.assertEqual(run_graph.remaining_dependency_counts(), {"b": 0, "c": 1})
        self.assertEqual([node.agent_id for node in run_graph.ready_nodes()], ["b"])

        run_graph.mark_running("b")
        run_graph.mark_done("b")
        self.assertEqual(run_graph.remaining_dependency_counts(), {"c": 0})
        self.assertEqual([node.agent_id for node in run_graph.ready_nodes()], ["c"])

    def test_artifact_outputs_are_stored_alongside_text_outputs(self) -> None:
        @register_agent("jsoner", "Jsoner", "Return JSON")
        def jsoner(ctx: AgentContext) -> JsonArtifact:
            return JsonArtifact({"answer": 42})

        store = InMemoryRunStore()
        result = execute_dag([PlanItem("jsoner", "Return JSON")], [jsoner], store)

        self.assertTrue(result.ok)
        self.assertEqual(result.artifacts["jsoner"]["kind"], "json")
        self.assertIn('"answer": 42', result.outputs["jsoner"])

    def test_context_builder_passes_dependency_artifacts_and_truncates_text(self) -> None:
        store = InMemoryRunStore()
        store.create_run(
            "run",
            "task",
            [PlanItem("up", "Up"), PlanItem("down", "Down", ["up"])],
        )
        store.set_artifact("run", "up", TextArtifact("abcdef"))

        graph = GraphSpec.from_plan([PlanItem("down", "Down", ["up"])])
        ctx = ContextBuilder(token_budget_chars=3).build(
            run_id="run",
            user_input="task",
            node=graph.nodes[0],
            store=store,
        )

        self.assertEqual(ctx.dependency_artifacts["up"].kind, "text")
        self.assertEqual(ctx.dependency_outputs["up"], "abc\n...[truncated]")

    def test_custom_executor_backend_is_used(self) -> None:
        @register_agent("a", "A", "A")
        def agent_a(ctx: AgentContext) -> str:
            return "done"

        executor = RecordingExecutor()
        try:
            result = execute_dag(
                [PlanItem("a", "A")],
                [agent_a],
                InMemoryRunStore(),
                executor_backend=executor,
            )
        finally:
            executor.shutdown()

        self.assertTrue(result.ok)
        self.assertEqual(len(executor.submissions), 1)

    def test_async_agent_runner_is_resolved(self) -> None:
        @register_agent("asyncer", "Asyncer", "Async")
        async def asyncer(ctx: AgentContext) -> str:
            await asyncio.sleep(0)
            return "async result"

        executor = AsyncExecutor(max_workers=1)
        try:
            result = execute_dag(
                [PlanItem("asyncer", "Run async")],
                [asyncer],
                InMemoryRunStore(),
                executor_backend=executor,
            )
        finally:
            executor.shutdown()

        self.assertTrue(result.ok)
        self.assertEqual(result.outputs["asyncer"], "async result")

    def test_replanner_can_replace_stalled_graph(self) -> None:
        @register_agent("a", "A", "A")
        def agent_a(ctx: AgentContext) -> str:
            return "a"

        @register_agent("b", "B", "B")
        def agent_b(ctx: AgentContext) -> str:
            return "b after " + ctx.dependency_outputs["a"]

        def replanner(request):
            return [PlanItem("a", "A"), PlanItem("b", "B", ["a"])]

        events = []
        result = execute_dag(
            [PlanItem("a", "A", ["b"]), PlanItem("b", "B", ["a"])],
            [agent_a, agent_b],
            InMemoryRunStore(),
            on_event=events.append,
            policy=ExecutionPolicy(allow_replan=True, max_replans=1),
            replanner=replanner,
            poll_interval=0.01,
        )

        self.assertTrue(result.ok)
        self.assertEqual(result.outputs["b"], "b after a")
        self.assertIn("replan_applied", [event.type for event in events])


if __name__ == "__main__":
    unittest.main()
