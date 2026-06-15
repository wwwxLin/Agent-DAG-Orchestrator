"""Task-adaptive Agent blueprint generation."""

from __future__ import annotations

import json
import os
import re
from dataclasses import asdict, dataclass, field
from typing import Dict, List, Optional, Protocol, Sequence

import httpx

from .references import render_reference_materials


@dataclass(frozen=True)
class AgentBlueprint:
    """A safe, data-only description of an Agent the runtime may instantiate."""

    id: str
    name: str
    role: str
    icon: str = "A"
    skills: List[str] = field(default_factory=list)
    output_contract: str = ""

    def to_dict(self) -> Dict:
        return asdict(self)


class AgentDesignerProvider(Protocol):
    def generate_agents(
        self,
        user_input: str,
        system_prompt: str,
        temperature: float = 0.35,
    ) -> str:
        ...


def build_agent_design_prompt(
    max_agents: int = 6,
    reference_materials: Optional[Sequence[str]] = None,
) -> str:
    rendered_refs = render_reference_materials(reference_materials)
    reference_section = (
        "\n\nSupplemental reference materials supplied by the user. Use them to "
        "choose domain-specific roles, but do not copy secrets or generate code:\n\n%s\n\n"
        % rendered_refs
        if rendered_refs
        else ""
    )
    return (
        "You are an Agent organization designer for a dynamic DAG multi-agent "
        "orchestrator. Given the user's task, create a small task-specific team.\n\n"
        "%s"
        "Return only a JSON array. Do not wrap it in markdown. Each item must use "
        "this schema:\n"
        "{"
        '"id":"safe_snake_case_id",'
        '"name":"short bilingual or clear role name",'
        '"role":"what this agent is responsible for",'
        '"icon":"1-2 uppercase letters",'
        '"skills":["short_skill_id"],'
        '"output_contract":"what this agent must produce"'
        "}\n\n"
        "Rules:\n"
        "1. Create between 3 and %d agents.\n"
        "2. Include one final synthesis/writer/reviewer agent that integrates upstream outputs.\n"
        "3. Prefer specialized roles that fit the task instead of generic titles.\n"
        "4. Do not generate code, tools, URLs, secrets, or executable instructions.\n"
        "5. Agent ids must be lowercase snake_case and unique.\n"
        "6. Keep roles concise but specific enough for a later planner to build a DAG."
    ) % (reference_section, max_agents)


def design_agents(
    user_input: str,
    provider: Optional[AgentDesignerProvider] = None,
    max_agents: int = 6,
    temperature: float = 0.35,
    reference_materials: Optional[Sequence[str]] = None,
) -> List[AgentBlueprint]:
    """Generate and defensively parse task-specific Agent blueprints."""

    safe_max = max(3, min(int(max_agents or 6), 10))
    selected_provider = provider or MockAgentDesignerProvider()
    try:
        raw = selected_provider.generate_agents(
            user_input=user_input,
            system_prompt=build_agent_design_prompt(
                safe_max,
                reference_materials=reference_materials,
            ),
            temperature=temperature,
        )
    except Exception:
        return fallback_agent_blueprints(user_input, safe_max)
    return parse_agent_blueprints(raw, user_input=user_input, max_agents=safe_max)


def parse_agent_blueprints(
    raw: str,
    user_input: str = "",
    max_agents: int = 6,
) -> List[AgentBlueprint]:
    json_text = _extract_json_array(raw)
    if json_text is None:
        return fallback_agent_blueprints(user_input, max_agents)

    try:
        data = json.loads(json_text)
    except Exception:
        return fallback_agent_blueprints(user_input, max_agents)

    if not isinstance(data, list):
        return fallback_agent_blueprints(user_input, max_agents)

    blueprints: List[AgentBlueprint] = []
    seen = set()
    for item in data:
        if not isinstance(item, dict):
            continue
        agent_id = normalize_agent_id(str(item.get("id", "")))
        if not agent_id or agent_id in seen:
            continue
        name = _clean_text(str(item.get("name", "") or agent_id), 80)
        role = _clean_text(str(item.get("role", "")), 420)
        if not role:
            role = "Complete a specialized part of the user task."
        icon = _clean_icon(str(item.get("icon", "")), agent_id)
        raw_skills = item.get("skills", [])
        skills = [
            normalize_agent_id(str(skill))
            for skill in raw_skills
            if isinstance(raw_skills, list) and normalize_agent_id(str(skill))
        ][:6]
        output_contract = _clean_text(str(item.get("output_contract", "")), 260)
        blueprints.append(
            AgentBlueprint(
                id=agent_id,
                name=name,
                role=role,
                icon=icon,
                skills=skills,
                output_contract=output_contract,
            )
        )
        seen.add(agent_id)
        if len(blueprints) >= max_agents:
            break

    if len(blueprints) < 2:
        return fallback_agent_blueprints(user_input, max_agents)
    return _ensure_final_agent(blueprints, max_agents)


def fallback_agent_blueprints(user_input: str = "", max_agents: int = 6) -> List[AgentBlueprint]:
    text = user_input.lower()
    if any(word in text for word in ["代码", "开发", "python", "api", "前端", "后端", "架构", "code"]):
        candidates = [
            AgentBlueprint("solution_architect", "Solution Architect / 方案架构师", "Break the task into technical modules, interfaces, risks, and implementation order.", "SA", ["architecture"], "Technical architecture and implementation map."),
            AgentBlueprint("implementation_agent", "Implementation Agent / 实现工程师", "Produce concrete implementation details and executable development steps.", "I", ["implementation"], "Implementation plan or code-oriented output."),
            AgentBlueprint("quality_reviewer", "Quality Reviewer / 质量审查员", "Review correctness, edge cases, tests, and maintainability.", "Q", ["review"], "Risk list, test points, and improvement suggestions."),
            AgentBlueprint("final_synthesizer", "Final Synthesizer / 最终汇总员", "Integrate upstream technical outputs into one coherent final answer.", "FS", ["synthesis"], "Final integrated technical response."),
        ]
    elif any(word in text for word in ["市场", "竞品", "商业", "增长", "用户", "品牌", "短视频", "market", "competitor"]):
        candidates = [
            AgentBlueprint("market_researcher", "Market Researcher / 市场研究员", "Collect market context, audience segments, competitors, and source clues.", "MR", ["research"], "Market context and competitor notes."),
            AgentBlueprint("data_analyst", "Data Analyst / 数据分析师", "Extract patterns, compare alternatives, and quantify tradeoffs where possible.", "DA", ["analysis"], "Structured analysis and key findings."),
            AgentBlueprint("strategy_advisor", "Strategy Advisor / 策略顾问", "Translate findings into options, risks, positioning, and recommendations.", "ST", ["strategy"], "Strategic recommendations and risk flags."),
            AgentBlueprint("final_writer", "Final Writer / 最终写作员", "Write the final report by integrating all upstream outputs.", "FW", ["writing"], "Complete final report."),
        ]
    else:
        candidates = [
            AgentBlueprint("context_researcher", "Context Researcher / 背景研究员", "Clarify task background, constraints, unknowns, and useful facts.", "CR", ["research"], "Context notes and assumptions."),
            AgentBlueprint("reasoning_analyst", "Reasoning Analyst / 推理分析师", "Analyze options, dependencies, tradeoffs, and decision criteria.", "RA", ["analysis"], "Structured reasoning and conclusions."),
            AgentBlueprint("critic_reviewer", "Critic Reviewer / 批判审查员", "Challenge weak claims, identify missing pieces, and improve reliability.", "C", ["critique"], "Review notes and quality gates."),
            AgentBlueprint("final_synthesizer", "Final Synthesizer / 最终汇总员", "Integrate all upstream outputs into a polished final answer.", "FS", ["synthesis"], "Final integrated response."),
        ]
    return candidates[: max(3, min(max_agents, len(candidates)))]


class MockAgentDesignerProvider:
    """Deterministic Agent designer that works without API keys."""

    def generate_agents(
        self,
        user_input: str,
        system_prompt: str,
        temperature: float = 0.35,
    ) -> str:
        return json.dumps(
            [blueprint.to_dict() for blueprint in fallback_agent_blueprints(user_input, 6)],
            ensure_ascii=False,
        )


class OpenAICompatibleAgentDesignerProvider:
    """Agent designer for OpenAI-compatible chat completions APIs."""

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

    def generate_agents(
        self,
        user_input: str,
        system_prompt: str,
        temperature: float = 0.35,
    ) -> str:
        if not self.api_key:
            raise RuntimeError("API key is required for OpenAICompatibleAgentDesignerProvider")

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


def normalize_agent_id(value: str) -> str:
    value = value.lower().strip()
    value = re.sub(r"[^a-z0-9_\-\s]", "", value)
    value = re.sub(r"[\-\s]+", "_", value)
    value = re.sub(r"_+", "_", value)
    return value.strip("_")


def _extract_json_array(raw: str) -> Optional[str]:
    raw = raw.strip()
    if not raw:
        return None
    if raw.startswith("[") and raw.endswith("]"):
        return raw
    match = re.search(r"\[.*\]", raw, re.DOTALL)
    return match.group(0) if match else None


def _clean_text(value: str, limit: int) -> str:
    value = re.sub(r"\s+", " ", value).strip()
    return value[:limit]


def _clean_icon(value: str, agent_id: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9]", "", value).upper()
    if not cleaned:
        cleaned = agent_id[:2].upper() or "A"
    return cleaned[:2]


def _ensure_final_agent(blueprints: List[AgentBlueprint], max_agents: int) -> List[AgentBlueprint]:
    final_markers = [
        "final",
        "synth",
        "writer",
        "summary",
        "report",
        "汇总",
        "写作",
        "总结",
        "报告",
    ]
    has_final = any(
        any(marker in "%s %s %s" % (bp.id.lower(), bp.name.lower(), bp.role.lower()) for marker in final_markers)
        for bp in blueprints
    )
    if has_final:
        return blueprints
    if len(blueprints) >= max_agents:
        blueprints = blueprints[: max_agents - 1]
    return blueprints + [
        AgentBlueprint(
            id="final_synthesizer",
            name="Final Synthesizer / 最终汇总员",
            role="Integrate all upstream outputs into a complete final answer.",
            icon="FS",
            skills=["synthesis"],
            output_contract="Final integrated response.",
        )
    ]
