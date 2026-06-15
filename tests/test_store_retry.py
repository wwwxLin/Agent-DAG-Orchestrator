from __future__ import annotations

import sys
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from agent_dag_orchestrator import (
    AgentContext,
    InMemoryRunStore,
    PlanItem,
    TraceEvent,
    register_agent,
    retry_agent,
)


class StoreAndRetryTests(unittest.TestCase):
    def test_events_get_unique_sequence_numbers_under_concurrency(self) -> None:
        store = InMemoryRunStore()
        store.create_run("run", "task", [PlanItem("a", "A")])

        def append(index: int) -> None:
            store.append_event("run", TraceEvent(type="tick", title=str(index)))

        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(append, range(80)))

        events = store.get_events("run")
        seqs = [event["seq"] for event in events]
        self.assertEqual(len(events), 80)
        self.assertEqual(seqs, list(range(80)))

    def test_status_and_output_update_atomically(self) -> None:
        store = InMemoryRunStore()
        store.create_run("run", "task", [PlanItem("a", "A")])

        def write(value: int) -> None:
            store.set_output("run", "a", "value-%s" % value)

        threads = [threading.Thread(target=write, args=(index,)) for index in range(20)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        snapshot = store.snapshot("run")
        self.assertEqual(snapshot["statuses"]["a"], "done")
        self.assertTrue(snapshot["outputs"]["a"].startswith("value-"))

    def test_retry_receives_edited_prior_and_feedback(self) -> None:
        @register_agent("writer", "Writer", "Write")
        def writer(ctx: AgentContext) -> str:
            return "%s | %s | %s" % (ctx.subtask, ctx.edited_prior, ctx.user_feedback)

        store = InMemoryRunStore()
        store.create_run("run", "task", [PlanItem("writer", "Write final")])
        store.set_output("run", "writer", "old")

        output = retry_agent(
            run_id="run",
            agent_id="writer",
            edited_prior="edited",
            user_feedback="make it sharper",
            agents=[writer],
            store=store,
        )

        self.assertIn("edited", output)
        self.assertIn("make it sharper", output)
        self.assertEqual(store.snapshot("run")["statuses"]["writer"], "done")

    def test_retry_receives_original_reference_materials(self) -> None:
        @register_agent("writer", "Writer", "Write")
        def writer(ctx: AgentContext) -> str:
            return " | ".join(ctx.reference_materials)

        store = InMemoryRunStore()
        store.create_run(
            "run",
            "task",
            [PlanItem("writer", "Write final")],
            reference_materials=["品牌资料：语气要克制"],
        )

        output = retry_agent(
            run_id="run",
            agent_id="writer",
            edited_prior="old",
            user_feedback="retry",
            agents=[writer],
            store=store,
        )

        self.assertIn("语气要克制", output)

    def test_retry_receives_agent_specific_reference_materials(self) -> None:
        @register_agent("writer", "Writer", "Write")
        def writer(ctx: AgentContext) -> str:
            return " | ".join(ctx.agent_reference_materials)

        store = InMemoryRunStore()
        store.create_run(
            "run",
            "task",
            [PlanItem("writer", "Write final")],
            reference_materials=["全局资料"],
            agent_reference_materials={"writer": ["写作 Agent 私有资料"]},
        )

        output = retry_agent(
            run_id="run",
            agent_id="writer",
            edited_prior="old",
            user_feedback="retry",
            agents=[writer],
            store=store,
        )

        self.assertIn("写作 Agent 私有资料", output)


if __name__ == "__main__":
    unittest.main()
