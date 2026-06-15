from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from agent_dag_orchestrator import (  # noqa: E402
    AgentContext,
    InMemoryRunStore,
    KeywordSkillSelector,
    PlanItem,
    SkillRegistry,
    SkillSpec,
    execute_dag,
    register_agent,
)


class SkillTests(unittest.TestCase):
    def test_keyword_selector_loads_only_selected_skill(self) -> None:
        loaded = []

        seo_skill = SkillSpec(
            id="seo",
            name="SEO Writing",
            description="Keyword intent and search-friendly content structure.",
            keywords=["seo", "keyword"],
            instruction_loader=lambda: loaded.append("seo") or "Use keyword intent.",
        )
        pdf_skill = SkillSpec(
            id="pdf",
            name="PDF Processing",
            description="Extract and normalize PDF document content.",
            keywords=["pdf"],
            instruction_loader=lambda: loaded.append("pdf") or "Parse PDF pages.",
        )

        @register_agent("writer", "Writer", "Write content")
        def writer(ctx: AgentContext) -> str:
            return "done"

        selected = KeywordSkillSelector().select(
            user_input="Write an SEO article with keyword clusters.",
            subtask="Draft content",
            agent=writer,
            skills=[seo_skill, pdf_skill],
            max_skills=2,
        )

        self.assertEqual([skill.id for skill in selected], ["seo"])
        self.assertEqual(selected[0].instructions, "Use keyword intent.")
        self.assertEqual(loaded, ["seo"])

    def test_execute_dag_injects_active_skills_and_emits_event(self) -> None:
        seen = {}

        @register_agent("writer", "Writer", "Write brand content")
        def writer(ctx: AgentContext) -> str:
            seen["skill_ids"] = sorted(ctx.active_skills)
            return ctx.active_skills["brand_voice"].instructions

        store = InMemoryRunStore()
        events = []
        result = execute_dag(
            [PlanItem("writer", "Write a brand voice post")],
            [writer],
            store,
            on_event=events.append,
            user_input="Write a brand post for LinkedIn",
            skills=[
                SkillSpec(
                    id="brand_voice",
                    name="Brand Voice",
                    description="Brand tone and editing guidance.",
                    keywords=["brand", "voice"],
                    instructions="Use a crisp, credible brand voice.",
                )
            ],
        )

        self.assertTrue(result.ok)
        self.assertEqual(seen["skill_ids"], ["brand_voice"])
        self.assertEqual(result.outputs["writer"], "Use a crisp, credible brand voice.")
        self.assertIn("skills_activated", [event.type for event in events])

    def test_skill_registry_rejects_duplicate_ids(self) -> None:
        registry = SkillRegistry()
        registry.register("brand", "Brand", "Brand guidance")
        with self.assertRaises(ValueError):
            registry.register("brand", "Brand again", "Duplicate")


if __name__ == "__main__":
    unittest.main()
