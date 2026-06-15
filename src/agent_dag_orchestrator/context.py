"""Context construction for downstream agent prompts."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Dict, Mapping, Optional, Sequence

from .artifacts import Artifact, artifact_from_dict
from .graph import GraphNode
from .models import AgentContext
from .references import (
    combine_reference_materials,
    normalize_agent_reference_materials,
    normalize_reference_materials,
)
from .store import RunStore

if TYPE_CHECKING:
    from .skills import SkillActivation


@dataclass
class ContextBuilder:
    """Build AgentContext from graph dependencies and stored artifacts."""

    token_budget_chars: int | None = 12000
    include_metadata: bool = True

    def build(
        self,
        run_id: str,
        user_input: str,
        node: GraphNode,
        store: RunStore,
        active_skills: Optional[Mapping[str, "SkillActivation"]] = None,
        reference_materials: Optional[Sequence[str]] = None,
        agent_reference_materials: Optional[Mapping[str, Sequence[str] | str]] = None,
    ) -> AgentContext:
        dependency_outputs: Dict[str, str] = {}
        dependency_artifacts: Dict[str, Artifact] = {}

        remaining = self.token_budget_chars
        for dep in node.depends_on:
            artifact_dict = store.get_artifact(run_id, dep)
            if artifact_dict:
                artifact = artifact_from_dict(artifact_dict)
                text = artifact.to_text()
                dependency_artifacts[dep] = artifact
            else:
                text = store.get_output(run_id, dep)

            if remaining is not None and len(text) > remaining:
                text = text[: max(0, remaining)] + "\n...[truncated]"
            dependency_outputs[dep] = text
            if remaining is not None:
                remaining -= len(text)
                if remaining <= 0:
                    remaining = 0

        global_refs = (
            normalize_reference_materials(reference_materials)
            if reference_materials is not None
            else _reference_materials_from_store(store, run_id)
        )
        agent_refs_by_id = (
            normalize_agent_reference_materials(agent_reference_materials)
            if agent_reference_materials is not None
            else _agent_reference_materials_from_store(store, run_id)
        )
        agent_refs = agent_refs_by_id.get(node.agent_id, [])
        refs = combine_reference_materials(global_refs, agent_refs)

        return AgentContext(
            user_input=user_input,
            subtask=node.subtask,
            dependency_outputs=dependency_outputs,
            dependency_artifacts=dependency_artifacts,
            active_skills=dict(active_skills or {}),
            reference_materials=refs,
            global_reference_materials=global_refs,
            agent_reference_materials=agent_refs,
            run_id=run_id,
        )

    def render_dependency_prompt(self, dependency_outputs: Mapping[str, str]) -> str:
        if not dependency_outputs:
            return ""
        return "\n\n".join(
            "Upstream %s output:\n%s" % (dep, output)
            for dep, output in dependency_outputs.items()
        )


def _reference_materials_from_store(store: RunStore, run_id: str) -> list[str]:
    snapshot = store.snapshot(run_id)
    if not snapshot:
        return []
    return normalize_reference_materials(snapshot.get("reference_materials", []))


def _agent_reference_materials_from_store(store: RunStore, run_id: str) -> dict[str, list[str]]:
    snapshot = store.snapshot(run_id)
    if not snapshot:
        return {}
    return normalize_agent_reference_materials(snapshot.get("agent_reference_materials", {}))
