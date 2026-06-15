"""Demo agents used by the web application."""

from __future__ import annotations

import os
import json
import textwrap
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Mapping

import httpx

from agent_dag_orchestrator import AgentConfig, AgentContext, SkillSpec, register_agent

DASHSCOPE_BASE_URL = "https://dashscope.aliyuncs.com/compatible-mode/v1"
DASHSCOPE_MODEL = "qwen-plus"


@dataclass(frozen=True)
class AgentLLMSettings:
    enabled: bool
    api_key: str = ""
    base_url: str = "https://api.openai.com/v1"
    model: str = "gpt-4o-mini"
    timeout: float = 90.0
    max_react_rounds: int = 5

    @classmethod
    def from_request(
        cls,
        planner: str,
        api_key: str = "",
        base_url: str = "",
        model: str = "",
        max_react_rounds: int = 5,
    ) -> "AgentLLMSettings":
        normalized = (planner or "mock").lower()
        rounds = _clamp_react_rounds(max_react_rounds)
        if normalized == "mock":
            return cls(enabled=False, max_react_rounds=rounds)
        if normalized in {"dashscope", "aliyun", "alibaba", "qwen"}:
            resolved_key = (
                api_key.strip()
                or os.getenv("DASHSCOPE_API_KEY", "")
                or os.getenv("OPENAI_API_KEY", "")
            )
            return cls(
                enabled=bool(resolved_key),
                api_key=resolved_key,
                base_url=(base_url.strip() or DASHSCOPE_BASE_URL).rstrip("/"),
                model=model.strip() or DASHSCOPE_MODEL,
                max_react_rounds=rounds,
            )
        resolved_key = api_key.strip() or os.getenv("OPENAI_API_KEY", "")
        return cls(
            enabled=bool(resolved_key),
            api_key=resolved_key,
            base_url=(base_url.strip() or os.getenv("OPENAI_BASE_URL") or "https://api.openai.com/v1").rstrip("/"),
            model=model.strip() or os.getenv("OPENAI_MODEL") or "gpt-4o-mini",
            max_react_rounds=rounds,
        )


def _format_dependency_outputs(ctx: AgentContext) -> str:
    if not ctx.dependency_outputs:
        return "No upstream outputs were required for this step."
    parts = []
    for dep, output in ctx.dependency_outputs.items():
        parts.append("- %s: %s" % (dep, output.strip().replace("\n", " ")[:260]))
    return "\n".join(parts)


def _format_active_skills(ctx: AgentContext) -> str:
    if not ctx.active_skills:
        return "No specialized skills were activated for this step."
    parts = []
    for skill in ctx.active_skills.values():
        parts.append("- %s: %s" % (skill.name, skill.instructions.strip().replace("\n", " ")[:220]))
    return "\n".join(parts)


def _format_reference_materials(ctx: AgentContext) -> str:
    if not ctx.global_reference_materials and not ctx.agent_reference_materials:
        return "No supplemental materials were provided."
    parts = []
    for index, item in enumerate(ctx.global_reference_materials, start=1):
        parts.append("- Global reference %d: %s" % (index, item.strip().replace("\n", " ")[:360]))
    for index, item in enumerate(ctx.agent_reference_materials, start=1):
        parts.append("- Agent reference %d: %s" % (index, item.strip().replace("\n", " ")[:360]))
    return "\n".join(parts)


def _format_dependency_outputs_for_llm(ctx: AgentContext) -> str:
    if not ctx.dependency_outputs:
        return "无上游输出。"
    parts = []
    for dep, output in ctx.dependency_outputs.items():
        parts.append("【%s 的输出】\n%s" % (dep, output.strip()))
    return "\n\n".join(parts)


def _format_reference_materials_for_llm(ctx: AgentContext) -> str:
    if not ctx.global_reference_materials and not ctx.agent_reference_materials:
        return "无补充资料。"
    parts = []
    for index, item in enumerate(ctx.global_reference_materials, start=1):
        parts.append("【全局补充资料 %d】\n%s" % (index, item.strip()))
    for index, item in enumerate(ctx.agent_reference_materials, start=1):
        parts.append("【当前 Agent 专属资料 %d】\n%s" % (index, item.strip()))
    return "\n\n".join(parts)


def _format_active_skills_for_llm(ctx: AgentContext) -> str:
    if not ctx.active_skills:
        return "无额外技能。"
    parts = []
    for skill in ctx.active_skills.values():
        parts.append(
            "- %s: %s\n  Instructions: %s"
            % (skill.name, skill.description, skill.instructions)
        )
    return "\n".join(parts)


def _demo_output(label: str, ctx: AgentContext, focus: str) -> str:
    # A small delay makes parallel scheduling visible in the browser.
    time.sleep(0.35)
    revision = ""
    if ctx.edited_prior or ctx.user_feedback:
        revision = "\n\nRevision context:\n- Edited prior: %s\n- User feedback: %s" % (
            (ctx.edited_prior or "").strip() or "None",
            (ctx.user_feedback or "").strip() or "None",
        )

    return textwrap.dedent(
        """
        {label}

        Subtask:
        {subtask}

        Upstream context:
        {deps}

        Supplemental materials:
        {references}

        Active skills:
        {skills}

        Result:
        {focus}
        """
    ).strip().format(
        label=label,
        subtask=ctx.subtask,
        deps=_format_dependency_outputs(ctx),
        references=_format_reference_materials(ctx),
        skills=_format_active_skills(ctx),
        focus=focus,
    ) + revision


def _generic_mock_runner(agent: AgentConfig):
    def runner(ctx: AgentContext) -> str:
        return _demo_output(
            "%s output" % agent.name,
            ctx,
            "Completed the task from this agent's role: %s" % agent.role,
        )

    return runner


def _llm_agent_output(agent: AgentConfig, ctx: AgentContext, settings: AgentLLMSettings) -> str:
    rounds: List[Dict[str, str]] = []
    memory = _initial_react_memory(ctx)
    final_answer = ""
    max_rounds = _clamp_react_rounds(settings.max_react_rounds)

    for round_index in range(1, max_rounds + 1):
        payload = _run_react_round(
            agent=agent,
            ctx=ctx,
            settings=settings,
            memory=memory,
            round_index=round_index,
            max_rounds=max_rounds,
        )
        memory = _extract_react_memory(
            settings=settings,
            previous_memory=memory,
            round_payload=payload,
            round_index=round_index,
        )
        payload["memory"] = memory
        rounds.append(payload)

        answer = payload.get("answer", "").strip()
        if answer:
            final_answer = answer
        if payload.get("action", "").strip().lower() == "final" and final_answer:
            break

    return _format_react_output(final_answer or memory, memory, rounds)


def _run_react_round(
    agent: AgentConfig,
    ctx: AgentContext,
    settings: AgentLLMSettings,
    memory: str,
    round_index: int,
    max_rounds: int,
) -> Dict[str, str]:
    system_prompt = textwrap.dedent(
        """
        你是一个多 Agent DAG 工作流中的 ReAct 执行 Agent。
        你的身份是：{name}
        你的职责是：{role}

        你需要按 Thought -> Action -> Observation -> Answer 的方式推进任务。
        Thought 只写简短推理摘要，不要展开冗长内心独白。

        输出要求：
        1. 使用中文。
        2. 每轮只返回 JSON 对象，不要 markdown，不要代码块。
        3. action 只能是 inspect_context、reason、draft、final 之一。
        4. answer 可以为空；当 action=final 时必须给出完整可用的最终答案。
        5. 不要输出空泛模板，不要说“需要进一步调研”来逃避任务。
        6. 如果事实不确定，明确标注为“推断/假设”，但仍然给出可执行分析。
        """
    ).strip().format(name=agent.name, role=agent.role)

    revision_context = _format_revision_context(ctx)
    force_final = "是" if round_index >= max_rounds else "否"
    user_prompt = textwrap.dedent(
        """
        用户原始任务：
        {user_input}

        当前 Agent 子任务：
        {subtask}

        上游依赖输出：
        {dependency_outputs}

        用户补充资料：
        {reference_materials}

        已激活技能：
        {active_skills}
        {revision_context}

        上一轮抽取后的记忆：
        {memory}

        当前轮次：{round_index}/{max_rounds}
        本轮是否必须 final：{force_final}

        返回 JSON schema:
        {{
          "thought": "本轮简短推理摘要",
          "action": "inspect_context | reason | draft | final",
          "observation": "本轮观察到的关键事实、约束或中间结论",
          "answer": "如果已经可以完成任务，给出答案；否则为空字符串"
        }}
        """
    ).strip().format(
        user_input=ctx.user_input,
        subtask=ctx.subtask,
        dependency_outputs=_format_dependency_outputs_for_llm(ctx),
        reference_materials=_format_reference_materials_for_llm(ctx),
        active_skills=_format_active_skills_for_llm(ctx),
        revision_context=revision_context,
        memory=memory,
        round_index=round_index,
        max_rounds=max_rounds,
        force_final=force_final,
    )
    raw = _chat_completion(
        settings,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        temperature=0.35,
    )
    return _coerce_react_payload(raw, force_final=round_index >= max_rounds)


def _extract_react_memory(
    settings: AgentLLMSettings,
    previous_memory: str,
    round_payload: Mapping[str, str],
    round_index: int,
) -> str:
    system_prompt = textwrap.dedent(
        """
        你是 ReAct Agent 的记忆抽取器。
        你的任务是把上一轮记忆和本轮执行结果压缩成下一轮可用的工作记忆。

        要求：
        1. 使用中文。
        2. 只保留事实、约束、关键判断、已做决定、未解决问题和下一步线索。
        3. 删除重复、寒暄、格式噪声和过长原文。
        4. 不要引入新事实。
        5. 输出 900 字以内的纯文本。
        """
    ).strip()
    user_prompt = textwrap.dedent(
        """
        上一轮记忆：
        {previous_memory}

        本轮 ReAct：
        thought: {thought}
        action: {action}
        observation: {observation}
        answer: {answer}

        请输出下一轮工作记忆。
        """
    ).strip().format(
        previous_memory=previous_memory,
        thought=round_payload.get("thought", ""),
        action=round_payload.get("action", ""),
        observation=round_payload.get("observation", ""),
        answer=round_payload.get("answer", ""),
    )
    try:
        extracted = _chat_completion(
            settings,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            temperature=0.1,
        )
        return _limit_text(extracted.strip(), 1800)
    except Exception:
        return _compress_react_memory(previous_memory, round_payload, round_index)


def _chat_completion(settings: AgentLLMSettings, messages: List[Dict[str, str]], temperature: float) -> str:
    payload = {
        "model": settings.model,
        "temperature": temperature,
        "messages": messages,
    }
    headers = {
        "Authorization": "Bearer %s" % settings.api_key,
        "Content-Type": "application/json",
    }
    with httpx.Client(timeout=settings.timeout) as client:
        response = client.post(
            "%s/chat/completions" % settings.base_url,
            headers=headers,
            json=payload,
        )
        response.raise_for_status()
        data = response.json()
    return data["choices"][0]["message"]["content"].strip()


def _initial_react_memory(ctx: AgentContext) -> str:
    revision_context = _format_revision_context(ctx)
    return _limit_text(
        textwrap.dedent(
            """
            用户任务：{user_input}
            当前子任务：{subtask}
            用户补充资料：{reference_materials}
            上游输出：{dependency_outputs}
            已激活技能：{active_skills}
            {revision_context}
            """
        ).strip().format(
            user_input=ctx.user_input,
            subtask=ctx.subtask,
            reference_materials=_format_reference_materials_for_llm(ctx),
            dependency_outputs=_format_dependency_outputs_for_llm(ctx),
            active_skills=_format_active_skills_for_llm(ctx),
            revision_context=revision_context,
        ),
        2200,
    )


def _format_revision_context(ctx: AgentContext) -> str:
    if not ctx.edited_prior and not ctx.user_feedback:
        return ""
    return textwrap.dedent(
        """

        用户修改后的上一版输出：
        {edited_prior}

        用户反馈：
        {feedback}
        """
    ).format(
        edited_prior=(ctx.edited_prior or "无").strip(),
        feedback=(ctx.user_feedback or "无").strip(),
    )


def _coerce_react_payload(raw: str, force_final: bool = False) -> Dict[str, str]:
    data = _parse_json_object(raw)
    if not isinstance(data, dict):
        text = raw.strip()
        return {
            "thought": _limit_text(text, 600),
            "action": "final" if force_final else "reason",
            "observation": _limit_text(text, 900),
            "answer": text if force_final else "",
        }
    action = str(data.get("action", "")).strip().lower()
    if action not in {"inspect_context", "reason", "draft", "final"}:
        action = "final" if force_final else "reason"
    answer = str(data.get("answer", "")).strip()
    return {
        "thought": _limit_text(str(data.get("thought", "")).strip(), 900),
        "action": action,
        "observation": _limit_text(str(data.get("observation", "")).strip(), 1200),
        "answer": answer,
    }


def _parse_json_object(raw: str) -> Any:
    raw = raw.strip()
    if not raw:
        return None
    if raw.startswith("{") and raw.endswith("}"):
        try:
            return json.loads(raw)
        except Exception:
            return None
    start = raw.find("{")
    end = raw.rfind("}")
    if start >= 0 and end > start:
        try:
            return json.loads(raw[start : end + 1])
        except Exception:
            return None
    return None


def _compress_react_memory(previous_memory: str, round_payload: Mapping[str, str], round_index: int) -> str:
    chunks = [
        previous_memory.strip(),
        "第 %s 轮: action=%s; observation=%s; answer=%s"
        % (
            round_index,
            round_payload.get("action", ""),
            round_payload.get("observation", ""),
            round_payload.get("answer", ""),
        ),
    ]
    return _limit_text("\n".join(chunk for chunk in chunks if chunk), 1800)


def _format_react_output(final_answer: str, memory: str, rounds: List[Mapping[str, str]]) -> str:
    trace_lines = []
    for index, item in enumerate(rounds, start=1):
        trace_lines.append(
            "Round {index}: action={action}; observation={observation}".format(
                index=index,
                action=item.get("action", ""),
                observation=_limit_text(item.get("observation", ""), 260),
            )
        )
    return textwrap.dedent(
        """
        {final_answer}

        ReAct memory:
        {memory}

        ReAct trace:
        {trace}
        """
    ).strip().format(
        final_answer=final_answer.strip(),
        memory=memory.strip(),
        trace="\n".join(trace_lines),
    )


def _limit_text(value: str, limit: int) -> str:
    value = str(value or "").strip()
    if len(value) <= limit:
        return value
    return value[:limit].rstrip() + "..."


def _clamp_react_rounds(value: int) -> int:
    try:
        number = int(value)
    except Exception:
        number = 5
    return max(1, min(number, 10))


def make_agent_from_dict(data: Mapping[str, object]) -> AgentConfig:
    agent_id = _safe_agent_id(str(data.get("id", "")).strip())
    if not agent_id:
        raise ValueError("Custom agent id is required.")
    name = str(data.get("name", "")).strip() or agent_id
    role = str(data.get("role", "")).strip() or "General purpose task execution"
    output_contract = str(data.get("output_contract", "")).strip()
    if output_contract and "Output contract:" not in role:
        role = "%s\nOutput contract: %s" % (role, output_contract)
    icon = (str(data.get("icon", "")).strip() or agent_id[:1] or "A")[:2].upper()
    agent = AgentConfig(
        id=agent_id,
        name=name,
        role=role,
        icon=icon,
        runner=lambda ctx: "",
    )
    agent.runner = _generic_mock_runner(agent)
    return agent


def _safe_agent_id(value: str) -> str:
    cleaned = []
    for char in value.lower().strip():
        if char.isalnum() or char == "_":
            cleaned.append(char)
        elif char in {"-", " "}:
            cleaned.append("_")
    return "".join(cleaned).strip("_")


def _wrap_agent_with_llm(agent: AgentConfig, settings: AgentLLMSettings) -> AgentConfig:
    def runner(ctx: AgentContext) -> str:
        if settings.enabled:
            try:
                return _llm_agent_output(agent, ctx, settings)
            except Exception as exc:
                fallback = agent.runner(ctx)
                return (
                    "%s\n\n[LLM execution failed, fell back to mock output: %s]"
                    % (fallback, str(exc))
                )
        return agent.runner(ctx)

    return AgentConfig(
        id=agent.id,
        name=agent.name,
        role=agent.role,
        icon=agent.icon,
        runner=runner,
    )


@register_agent(
    id="researcher",
    name="Researcher / 研究员",
    role="Information research, competitor analysis, market context",
    icon="R",
)
def researcher(ctx: AgentContext) -> str:
    return _demo_output(
        "Research notes",
        ctx,
        "Collected the background, major actors, likely constraints, and open questions for the task.",
    )


@register_agent(
    id="analyst",
    name="Analyst / 数据分析师",
    role="Data analysis, trend interpretation, structured reasoning",
    icon="A",
)
def analyst(ctx: AgentContext) -> str:
    return _demo_output(
        "Analysis summary",
        ctx,
        "Converted upstream findings into patterns, tradeoffs, and prioritized conclusions.",
    )


@register_agent(
    id="designer",
    name="Designer / 设计师",
    role="Information design, visual structure, presentation planning",
    icon="D",
)
def designer(ctx: AgentContext) -> str:
    return _demo_output(
        "Design outline",
        ctx,
        "Proposed a clear visual structure, comparison layout, and hierarchy for the final answer.",
    )


@register_agent(
    id="strategist",
    name="Strategist / 战略顾问",
    role="Strategy synthesis, recommendations, decision framing",
    icon="S",
)
def strategist(ctx: AgentContext) -> str:
    return _demo_output(
        "Strategy memo",
        ctx,
        "Mapped the situation into options, risks, and recommended next moves.",
    )


@register_agent(
    id="writer",
    name="Writer / 写作师",
    role="Content writing, report synthesis, final response",
    icon="W",
)
def writer(ctx: AgentContext) -> str:
    return _demo_output(
        "Final draft",
        ctx,
        "Integrated the upstream outputs into a concise final response with a readable structure.",
    )


DEMO_AGENTS: List[AgentConfig] = [researcher, analyst, designer, strategist, writer]


def make_demo_agents(
    planner: str = "mock",
    api_key: str = "",
    base_url: str = "",
    model: str = "",
    max_agent_rounds: int = 5,
    custom_agents: List[Mapping[str, object]] | None = None,
) -> List[AgentConfig]:
    settings = AgentLLMSettings.from_request(
        planner=planner,
        api_key=api_key,
        base_url=base_url,
        model=model,
        max_react_rounds=max_agent_rounds,
    )
    source_agents = (
        [make_agent_from_dict(agent) for agent in custom_agents]
        if custom_agents is not None
        else DEMO_AGENTS
    )
    deduped = []
    seen = set()
    for agent in source_agents:
        if agent.id in seen:
            continue
        seen.add(agent.id)
        deduped.append(agent)
    return [_wrap_agent_with_llm(agent, settings) for agent in deduped]

DEMO_SKILLS: List[SkillSpec] = [
    SkillSpec(
        id="topic_research",
        name="Topic Research",
        description="Content topic research, source clues, audience questions, and angle discovery.",
        keywords=["topic", "research", "source", "audience", "选题", "调研", "素材"],
        instructions="Clarify the target audience, collect useful source clues, surface open questions, and separate facts from assumptions.",
    ),
    SkillSpec(
        id="content_structure",
        name="Content Structure",
        description="Outline, narrative flow, information hierarchy, and content framing.",
        keywords=["outline", "structure", "design", "report", "大纲", "结构", "框架"],
        instructions="Turn raw material into a clear outline with a strong opening, coherent sections, and a concrete takeaway.",
    ),
    SkillSpec(
        id="brand_voice",
        name="Brand Voice",
        description="Tone, clarity, style consistency, editing, and brand-safe wording.",
        keywords=["write", "writer", "voice", "brand", "tone", "撰写", "写作", "审校", "语气"],
        instructions="Keep the wording concise, credible, and consistent; remove vague claims and make the voice fit the intended channel.",
    ),
    SkillSpec(
        id="platform_adaptation",
        name="Platform Adaptation",
        description="Rewrite one idea for different publishing channels and formats.",
        keywords=["platform", "publish", "wechat", "linkedin", "twitter", "x", "小红书", "公众号", "发布"],
        instructions="Adapt the same message into channel-specific titles, hooks, lengths, hashtags, and calls to action.",
    ),
]
