from __future__ import annotations

import sys
import time
import unittest
import base64
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

try:
    from fastapi.testclient import TestClient

    from demo_app.app import app, _planner_provider

    API_IMPORT_ERROR = None
except Exception as exc:  # pragma: no cover - depends on optional demo deps
    TestClient = None
    app = None
    API_IMPORT_ERROR = exc


@unittest.skipIf(API_IMPORT_ERROR is not None, "FastAPI demo dependencies are not installed")
class ApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client = TestClient(app)

    def test_health_and_agents(self) -> None:
        self.assertEqual(self.client.get("/health").json(), {"status": "ok"})
        agents = self.client.get("/api/agents").json()["agents"]
        self.assertTrue(any(agent["id"] == "writer" for agent in agents))

    def test_dashscope_planner_uses_alibaba_compatible_defaults(self) -> None:
        provider = _planner_provider("dashscope", api_key="sk-test")
        self.assertEqual(provider.base_url, "https://dashscope.aliyuncs.com/compatible-mode/v1")
        self.assertEqual(provider.model, "qwen-plus")

    def test_create_run_completes_with_mock_planner(self) -> None:
        response = self.client.post(
            "/api/runs",
            json={
                "user_input": "分析短视频市场竞争格局",
                "agent_ids": ["researcher", "analyst", "writer"],
                "planner": "mock",
            },
        )
        self.assertEqual(response.status_code, 200)
        run_id = response.json()["run_id"]

        snapshot = self._wait_for_terminal_snapshot(run_id)
        self.assertIn("plan_created", [event["type"] for event in snapshot["events"]])
        self.assertIn("run_done", [event["type"] for event in snapshot["events"]])
        self.assertEqual(snapshot["statuses"]["writer"], "done")

    def test_planner_api_key_is_not_stored_in_run_snapshot(self) -> None:
        response = self.client.post(
            "/api/runs",
            json={
                "user_input": "写一份产品分析",
                "agent_ids": ["researcher", "writer"],
                "planner": "mock",
                "openai_api_key": "sk-test-secret",
                "openai_base_url": "https://example.test/v1",
                "openai_model": "demo-model",
            },
        )
        self.assertEqual(response.status_code, 200)
        run_id = response.json()["run_id"]

        snapshot = self._wait_for_terminal_snapshot(run_id)
        snapshot_text = str(snapshot)
        self.assertNotIn("sk-test-secret", snapshot_text)
        self.assertNotIn("https://example.test/v1", snapshot_text)
        self.assertNotIn("demo-model", snapshot_text)

    def test_create_run_with_custom_agent_pool(self) -> None:
        response = self.client.post(
            "/api/runs",
            json={
                "user_input": "设计一个发布计划",
                "planner": "mock",
                "max_agent_rounds": 5,
                "agent_ids": ["planner", "reviewer"],
                "agents": [
                    {
                        "id": "planner",
                        "name": "Launch Planner",
                        "role": "Create a launch plan with phases and owners",
                        "icon": "P",
                    },
                    {
                        "id": "reviewer",
                        "name": "Risk Reviewer",
                        "role": "Review risks and quality gates",
                        "icon": "R",
                    },
                ],
            },
        )
        self.assertEqual(response.status_code, 200)
        run_id = response.json()["run_id"]

        snapshot = self._wait_for_terminal_snapshot(run_id)
        self.assertEqual(set(snapshot["agent_ids"]), {"planner", "reviewer"})
        self.assertEqual(snapshot["statuses"]["planner"], "done")
        self.assertEqual(snapshot["statuses"]["reviewer"], "done")

    def test_parse_material_upload_endpoint(self) -> None:
        response = self.client.post(
            "/api/materials/parse",
            json={
                "filename": "agent-notes.md",
                "content_base64": base64.b64encode("专属资料内容".encode("utf-8")).decode("ascii"),
            },
        )

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["filename"], "agent-notes.md")
        self.assertIn("专属资料内容", payload["text"])

    def test_draft_agents_then_run_with_edited_auto_agents_and_materials(self) -> None:
        draft_response = self.client.post(
            "/api/agents/draft",
            json={
                "user_input": "分析增长问题",
                "planner": "mock",
                "max_dynamic_agents": 4,
                "reference_materials": ["内部资料：重点分析付费转化漏斗"],
            },
        )
        self.assertEqual(draft_response.status_code, 200)
        agents = draft_response.json()["agents"]
        self.assertGreaterEqual(len(agents), 3)
        agents[0]["name"] = "Edited Growth Researcher"
        agents[0]["role"] = "Use the supplied funnel notes before doing any analysis."

        response = self.client.post(
            "/api/runs",
            json={
                "user_input": "分析增长问题",
                "planner": "mock",
                "agent_mode": "auto",
                "agent_ids": [agent["id"] for agent in agents],
                "agents": agents,
                "reference_materials": ["内部资料：重点分析付费转化漏斗"],
                "agent_reference_materials": {agents[0]["id"]: ["只给第一个 Agent 的文件资料"]},
            },
        )
        self.assertEqual(response.status_code, 200)
        run_id = response.json()["run_id"]

        snapshot = self._wait_for_terminal_snapshot(run_id)
        self.assertEqual(snapshot["reference_materials"], [])
        self.assertEqual(snapshot["agent_reference_materials"], {})
        self.assertEqual(snapshot["reference_material_count"], 1)
        self.assertEqual(snapshot["agent_reference_material_counts"], {agents[0]["id"]: 1})
        snapshot_text = str(snapshot)
        self.assertNotIn("付费转化漏斗", snapshot_text)
        self.assertNotIn("只给第一个 Agent 的文件资料", snapshot_text)
        self.assertIn(agents[0]["id"], snapshot["agent_ids"])
        first_output = snapshot["outputs"][agents[0]["id"]]
        self.assertIn("付费转化漏斗", first_output)
        self.assertIn("只给第一个 Agent 的文件资料", first_output)

    def test_create_run_with_auto_agent_design(self) -> None:
        response = self.client.post(
            "/api/runs",
            json={
                "user_input": "分析短视频市场竞争格局",
                "planner": "mock",
                "agent_mode": "auto",
                "max_dynamic_agents": 4,
            },
        )
        self.assertEqual(response.status_code, 200)
        run_id = response.json()["run_id"]

        snapshot = self._wait_for_terminal_snapshot(run_id)
        event_types = [event["type"] for event in snapshot["events"]]
        self.assertIn("agents_designed", event_types)
        self.assertIn("plan_created", event_types)
        self.assertIn("market_researcher", snapshot["agent_ids"])
        self.assertIn("final_writer", snapshot["agent_ids"])
        self.assertEqual(snapshot["statuses"]["final_writer"], "done")

    def test_sse_replays_events(self) -> None:
        response = self.client.post(
            "/api/runs",
            json={
                "user_input": "写一份产品分析",
                "agent_ids": ["researcher", "writer"],
                "planner": "mock",
            },
        )
        run_id = response.json()["run_id"]
        self._wait_for_terminal_snapshot(run_id)

        with self.client.stream("GET", "/api/runs/%s/events" % run_id) as stream:
            body = stream.read().decode("utf-8")

        self.assertIn("event: plan_created", body)
        self.assertIn("event: node_entered", body)
        self.assertIn("event: node_exited", body)
        self.assertIn("event: run_done", body)

    def _wait_for_terminal_snapshot(self, run_id: str):
        for _ in range(80):
            snapshot = self.client.get("/api/runs/%s" % run_id).json()
            event_types = [event["type"] for event in snapshot["events"]]
            if "run_done" in event_types or "run_stalled" in event_types:
                return snapshot
            time.sleep(0.05)
        self.fail("Run did not finish in time")


if __name__ == "__main__":
    unittest.main()
