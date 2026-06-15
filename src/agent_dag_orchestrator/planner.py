"""LLM planning and defensive plan parsing."""

from __future__ import annotations

import json
import os
import re
from typing import Any, Dict, Iterable, List, Optional, Protocol, Sequence

import httpx

from .models import AgentConfig, PlanItem
from .references import render_reference_materials


class PlannerProvider(Protocol):
    def generate_plan(
        self,
        user_input: str,
        agents: Sequence[AgentConfig],
        system_prompt: str,
        temperature: float = 0.3,
    ) -> str:
        ...


def build_system_prompt(
    agents: Sequence[AgentConfig],
    reference_materials: Optional[Sequence[str]] = None,
) -> str:
    agent_list = "\n".join(
        "- %s: %s (%s)" % (agent.id, agent.name, agent.role) for agent in agents
    )
    rendered_refs = render_reference_materials(reference_materials)
    reference_section = (
        "\n\nSupplemental reference materials supplied by the user. Treat them as "
        "task context and domain constraints. Do not invent facts beyond them:\n\n%s\n\n"
        % rendered_refs
        if rendered_refs
        else ""
    )
    return (
        "You are a multi-agent orchestrator. Split the user's task into a JSON "
        "array execution plan. Available agents:\n\n"
        "%s\n\n"
        "%s"
        "Rules:\n"
        "1. Return only a JSON array. Do not wrap it in markdown.\n"
        "2. Each item must have agent_id, subtask, and depends_on.\n"
        "3. depends_on lists agent ids that must finish first.\n"
        "4. Assign each agent at most once.\n"
        "5. Choose serial, parallel, or mixed DAGs based on the task.\n"
        "6. Use only the available agent ids."
    ) % (agent_list, reference_section)


def fallback_plan(user_input: str, agents: Sequence[AgentConfig]) -> List[PlanItem]:
    return [
        PlanItem(
            agent_id=agent.id,
            subtask="Please complete this task from the perspective of %s: %s"
            % (agent.role, user_input),
            depends_on=[],
        )
        for agent in agents
    ]


def _extract_json_array(raw: str) -> Optional[str]:
    raw = raw.strip()
    if not raw:
        return None
    if raw.startswith("[") and raw.endswith("]"):
        return raw
    match = re.search(r"\[.*\]", raw, re.DOTALL)
    if match:
        return match.group(0)
    return None


def parse_plan(
    raw: str,
    agents: Sequence[AgentConfig],
    user_input: str = "",
) -> List[PlanItem]:
    """Parse and sanitize LLM output into PlanItem objects.

    Invalid JSON, empty plans, unknown agent ids, or duplicate agent assignments
    fall back to an all-parallel plan. Unknown dependencies are removed, while
    self-dependencies are kept so the scheduler can surface them as stalled DAGs.
    """

    valid_ids = [agent.id for agent in agents]
    valid_set = set(valid_ids)
    json_text = _extract_json_array(raw)
    if json_text is None:
        return fallback_plan(user_input, agents)

    try:
        data = json.loads(json_text)
    except Exception:
        return fallback_plan(user_input, agents)

    if not isinstance(data, list):
        return fallback_plan(user_input, agents)

    seen = set()
    plan: List[PlanItem] = []
    for item in data:
        if not isinstance(item, dict):
            continue
        agent_id = str(item.get("agent_id", "")).strip()
        if agent_id not in valid_set or agent_id in seen:
            continue
        subtask = str(item.get("subtask", "")).strip()
        if not subtask:
            subtask = "Complete the user task: %s" % user_input
        raw_deps = item.get("depends_on", [])
        if not isinstance(raw_deps, list):
            raw_deps = []
        deps: List[str] = []
        for dep in raw_deps:
            dep_id = str(dep).strip()
            if dep_id in valid_set and dep_id not in deps:
                deps.append(dep_id)
        seen.add(agent_id)
        plan.append(PlanItem(agent_id=agent_id, subtask=subtask, depends_on=deps))

    if not plan:
        return fallback_plan(user_input, agents)
    return plan


def orchestrate(
    user_input: str,
    agents: Sequence[AgentConfig],
    llm_provider: Optional[PlannerProvider] = None,
    temperature: float = 0.3,
    reference_materials: Optional[Sequence[str]] = None,
) -> List[PlanItem]:
    provider = llm_provider or MockPlannerProvider()
    system_prompt = build_system_prompt(agents, reference_materials=reference_materials)
    try:
        raw = provider.generate_plan(
            user_input=user_input,
            agents=agents,
            system_prompt=system_prompt,
            temperature=temperature,
        )
    except Exception:
        return fallback_plan(user_input, agents)
    return parse_plan(raw, agents=agents, user_input=user_input)


class MockPlannerProvider:
    """Deterministic provider that makes the demo work without API keys."""

    def generate_plan(
        self,
        user_input: str,
        agents: Sequence[AgentConfig],
        system_prompt: str,
        temperature: float = 0.3,
    ) -> str:
        agent_ids = [agent.id for agent in agents]
        roles = {agent.id: agent.role for agent in agents}
        plan: List[Dict[str, Any]] = []

        def add(agent_id: str, subtask: str, deps: Iterable[str]) -> None:
            if agent_id in agent_ids:
                plan.append(
                    {
                        "agent_id": agent_id,
                        "subtask": subtask,
                        "depends_on": [dep for dep in deps if dep in agent_ids],
                    }
                )

        add("researcher", "Research facts, market context, and useful source clues for: %s" % user_input, [])
        add("designer", "Design a clear comparison or structure for presenting: %s" % user_input, [])
        add("analyst", "Analyze the research findings and turn them into structured insights.", ["researcher"])
        add("strategist", "Create strategic recommendations based on the research context.", ["researcher"])

        if "writer" in agent_ids:
            deps = [
                dep
                for dep in ["analyst", "designer", "strategist", "researcher"]
                if dep in agent_ids and dep != "writer"
            ]
            add("writer", "Write the final integrated response for: %s" % user_input, deps)

        planned = {item["agent_id"] for item in plan}
        if not planned:
            return json.dumps(_generic_mock_plan(user_input, agents), ensure_ascii=False)

        final_ids = [
            agent.id
            for agent in agents
            if agent.id not in planned and _agent_category(agent) == "final"
        ]
        for agent in agents:
            if agent.id not in planned:
                plan.append(
                    {
                        "agent_id": agent.id,
                        "subtask": "Complete this task from the perspective of %s: %s"
                        % (roles[agent.id], user_input),
                        "depends_on": [
                            item["agent_id"]
                            for item in plan
                            if agent.id in final_ids and item["agent_id"] != agent.id
                        ],
                    }
                )

        return json.dumps(plan, ensure_ascii=False)


class OpenAICompatibleProvider:
    """Planner provider for OpenAI-compatible chat completions APIs."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        model: Optional[str] = None,
        timeout: float = 60.0,
    ) -> None:
        self.api_key = api_key or os.getenv("OPENAI_API_KEY", "")
        self.base_url = (base_url or os.getenv("OPENAI_BASE_URL") or "https://api.openai.com/v1").rstrip("/")
        self.model = model or os.getenv("OPENAI_MODEL") or "gpt-4o-mini"
        self.timeout = timeout

    def generate_plan(
        self,
        user_input: str,
        agents: Sequence[AgentConfig],
        system_prompt: str,
        temperature: float = 0.3,
    ) -> str:
        if not self.api_key:
            raise RuntimeError("OPENAI_API_KEY is required for OpenAICompatibleProvider")

        payload = {
            "model": self.model,
            "temperature": temperature,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_input},
            ],
        }
        headers = {
            "Authorization": "Bearer %s" % self.api_key,
            "Content-Type": "application/json",
        }
        with httpx.Client(timeout=self.timeout) as client:
            response = client.post(
                "%s/chat/completions" % self.base_url,
                headers=headers,
                json=payload,
            )
            response.raise_for_status()
            data = response.json()
        return data["choices"][0]["message"]["content"]


def _generic_mock_plan(user_input: str, agents: Sequence[AgentConfig]) -> List[Dict[str, Any]]:
    categories = {agent.id: _agent_category(agent) for agent in agents}
    first_wave = [
        agent.id
        for agent in agents
        if categories[agent.id] in {"research", "design", "general"}
    ]
    analysis_wave = {
        agent.id
        for agent in agents
        if categories[agent.id] in {"analysis", "strategy", "review"}
    }
    final_wave = {
        agent.id
        for agent in agents
        if categories[agent.id] == "final"
    }
    if not final_wave and agents:
        final_wave = {agents[-1].id}

    plan: List[Dict[str, Any]] = []
    for agent in agents:
        category = categories[agent.id]
        deps: List[str] = []
        if agent.id in analysis_wave:
            deps = [aid for aid in first_wave if aid != agent.id]
        elif agent.id in final_wave:
            deps = [other.id for other in agents if other.id != agent.id]
        elif category == "implementation":
            deps = [
                other.id
                for other in agents
                if other.id != agent.id and categories[other.id] in {"research", "design"}
            ]
        plan.append(
            {
                "agent_id": agent.id,
                "subtask": "Complete this task from the perspective of %s: %s"
                % (agent.role, user_input),
                "depends_on": deps,
            }
        )
    return plan


def _agent_category(agent: AgentConfig) -> str:
    text = "%s %s %s" % (agent.id, agent.name, agent.role)
    text = text.lower()
    if _contains_any(text, ["final", "synth", "writer", "summary", "report", "汇总", "写作", "总结", "报告"]):
        return "final"
    if _contains_any(text, ["review", "critic", "quality", "risk", "审查", "评审", "风险", "质量"]):
        return "review"
    if _contains_any(text, ["strategy", "advisor", "recommend", "position", "策略", "战略", "建议", "定位"]):
        return "strategy"
    if _contains_any(text, ["analyst", "analysis", "analyze", "data", "reason", "分析", "数据", "推理"]):
        return "analysis"
    if _contains_any(text, ["implement", "engineer", "developer", "code", "实现", "工程", "开发", "代码"]):
        return "implementation"
    if _contains_any(text, ["design", "architect", "structure", "plan", "设计", "架构", "规划", "结构"]):
        return "design"
    if _contains_any(text, ["research", "market", "context", "source", "调研", "研究", "市场", "背景", "素材"]):
        return "research"
    return "general"


def _contains_any(text: str, words: Iterable[str]) -> bool:
    return any(word in text for word in words)
