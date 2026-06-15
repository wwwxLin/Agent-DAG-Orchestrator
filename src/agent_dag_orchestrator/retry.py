"""Retry helpers for user-guided agent revision."""

from __future__ import annotations

import json
from typing import Callable, Optional, Sequence

from .artifacts import normalize_artifact
from .context import ContextBuilder
from .graph import GraphNode
from .models import AgentConfig, AgentContext, TraceEvent
from .scheduler import _emit
from .skills import KeywordSkillSelector, SkillSelector, SkillSpec
from .store import RunStore


def retry_agent(
    run_id: str,
    agent_id: str,
    edited_prior: str,
    user_feedback: str,
    agents: Sequence[AgentConfig],
    store: RunStore,
    on_event: Optional[Callable[[TraceEvent], None]] = None,
    skills: Optional[Sequence[SkillSpec]] = None,
    skill_selector: Optional[SkillSelector] = None,
    max_skills: int = 3,
) -> str:
    """Re-run one agent with its edited previous output and user feedback."""

    state = store.get_run(run_id)
    if state is None:
        raise KeyError("Unknown run_id: %s" % run_id)

    agent_map = {agent.id: agent for agent in agents}
    if agent_id not in agent_map:
        raise KeyError("Unknown agent_id: %s" % agent_id)

    subtask = state.assignments.get(agent_id, "")
    depends_on = state.depends_on.get(agent_id, [])
    try:
        active_skills = (skill_selector or KeywordSkillSelector()).select(
            user_input=state.user_input,
            subtask=subtask,
            agent=agent_map[agent_id],
            skills=list(skills or []),
            max_skills=max_skills,
        )
    except Exception:
        active_skills = []
    context = ContextBuilder().build(
        run_id=run_id,
        user_input=state.user_input,
        node=GraphNode(agent_id=agent_id, subtask=subtask, depends_on=depends_on),
        store=store,
        active_skills={skill.id: skill for skill in active_skills},
        reference_materials=state.reference_materials,
        agent_reference_materials=state.agent_reference_materials,
    )
    context.edited_prior = edited_prior
    context.user_feedback = user_feedback
    agent = agent_map[agent_id]

    store.set_status(run_id, agent_id, "running")
    _emit(
        store,
        run_id,
        on_event,
        "retry_started",
        "%s retry started" % agent.name,
        {"agent_id": agent_id, "feedback": user_feedback},
    )
    try:
        result = agent.runner(context)
        artifact = normalize_artifact(result)
        store.set_artifact(run_id, agent_id, artifact)
        _emit(
            store,
            run_id,
            on_event,
            "retry_done",
            "%s retry completed" % agent.name,
            {
                "agent_id": agent_id,
                "output": artifact.to_text(),
                "artifact": artifact.to_dict(),
            },
        )
        return artifact.to_text()
    except Exception as exc:
        message = str(exc)
        store.set_error(run_id, agent_id, message)
        _emit(
            store,
            run_id,
            on_event,
            "node_error",
            "%s retry failed" % agent.name,
            {"agent_id": agent_id, "message": message},
        )
        raise
