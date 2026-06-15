"""DAG scheduler for concurrent agent execution."""

from __future__ import annotations

import asyncio
import inspect
import time
import uuid
from concurrent.futures import Future
from typing import Callable, Dict, Optional, Sequence, Tuple

from .artifacts import normalize_artifact
from .context import ContextBuilder
from .executors import ExecutorBackend, LocalThreadExecutor
from .graph import GraphNode, GraphSpec, RunGraph, merge_replanned_graph
from .models import AgentConfig, PlanItem, RunResult, TraceEvent
from .policy import ExecutionPolicy
from .references import normalize_agent_reference_materials, normalize_reference_materials
from .replan import ReplanRequest, Replanner
from .skills import KeywordSkillSelector, SkillSelector, SkillSpec
from .store import RunStore

EventCallback = Optional[Callable[[TraceEvent], None]]


def execute_dag(
    plan: Sequence[PlanItem],
    agents: Sequence[AgentConfig],
    store: RunStore,
    on_event: EventCallback = None,
    max_workers: Optional[int] = None,
    poll_interval: float = 0.05,
    run_id: Optional[str] = None,
    user_input: str = "",
    executor_backend: Optional[ExecutorBackend] = None,
    context_builder: Optional[ContextBuilder] = None,
    policy: Optional[ExecutionPolicy] = None,
    replanner: Optional[Replanner] = None,
    skills: Optional[Sequence[SkillSpec]] = None,
    skill_selector: Optional[SkillSelector] = None,
    max_skills_per_node: int = 3,
    reference_materials: Optional[Sequence[str]] = None,
    agent_reference_materials: Optional[Dict[str, Sequence[str] | str]] = None,
) -> RunResult:
    """Execute a plan with an online Kahn-style scheduler.

    The public function remains compatible with the v0.1 API, but internally it
    now separates static graph specification, runtime graph state, event log,
    context construction, execution backend, and policy constraints.
    """

    run_id = run_id or uuid.uuid4().hex[:8]
    policy = policy or ExecutionPolicy()
    context_builder = context_builder or ContextBuilder(
        token_budget_chars=policy.token_budget_chars
    )
    agent_map = {agent.id: agent for agent in agents}
    sanitized_plan = [item for item in plan if item.agent_id in agent_map]
    graph_spec = GraphSpec.from_plan(sanitized_plan)
    validation = graph_spec.validate(policy=policy)
    refs = (
        normalize_reference_materials(reference_materials)
        if reference_materials is not None
        else None
    )
    agent_refs = (
        normalize_agent_reference_materials(agent_reference_materials)
        if agent_reference_materials is not None
        else None
    )

    if store.snapshot(run_id) is None:
        store.create_run(
            run_id,
            user_input,
            graph_spec.to_plan(),
            reference_materials=refs,
            agent_reference_materials=agent_refs,
        )
        _emit(store, run_id, on_event, "run_created", "Run created", {"run_id": run_id})
    else:
        store.set_plan(run_id, graph_spec.to_plan())

    _emit(
        store,
        run_id,
        on_event,
        "plan_created",
        "Execution plan created",
        {
            "run_id": run_id,
            "plan": [item.to_dict() for item in graph_spec.to_plan()],
            "graph": graph_spec.to_dict(),
            "validation": validation.to_dict(),
        },
    )

    if policy.reject_invalid_plan and not validation.ok:
        stalled = [node.agent_id for node in graph_spec.nodes]
        _emit(
            store,
            run_id,
            on_event,
            "run_stalled",
            "Run stalled by invalid plan",
            {"run_id": run_id, "stalled": stalled, "validation": validation.to_dict()},
        )
        return RunResult(
            run_id=run_id,
            completed=[],
            failed=[],
            stalled=stalled,
            outputs={},
            artifacts={},
        )

    if not graph_spec.nodes:
        _emit(store, run_id, on_event, "run_done", "Run done", {"run_id": run_id})
        return RunResult(run_id=run_id, completed=[], failed=[], stalled=[], outputs={}, artifacts={})

    run_graph = RunGraph(spec=graph_spec)
    futures: Dict[Future, str] = {}
    replans_used = 0
    available_skills = list(skills or [])
    selector = skill_selector or KeywordSkillSelector()
    owns_executor = executor_backend is None
    executor = executor_backend or LocalThreadExecutor(
        max_workers=policy.effective_max_workers(max_workers, len(graph_spec.nodes))
    )

    def run_single_agent(node: GraphNode) -> Tuple[str, bool]:
        agent = agent_map[node.agent_id]
        active_skills = _select_skills(
            user_input=user_input,
            node=node,
            agent=agent,
            skills=available_skills,
            selector=selector,
            max_skills=max_skills_per_node,
        )
        context = context_builder.build(
            run_id=run_id,
            user_input=user_input,
            node=node,
            store=store,
            active_skills={skill.id: skill for skill in active_skills},
            reference_materials=refs,
            agent_reference_materials=agent_refs,
        )
        if active_skills:
            _emit(
                store,
                run_id,
                on_event,
                "skills_activated",
                "%s skills activated" % agent.name,
                {
                    "agent_id": agent.id,
                    "skills": [skill.public_dict() for skill in active_skills],
                },
            )
        _emit(
            store,
            run_id,
            on_event,
            "node_entered",
            "%s started" % agent.name,
            {"agent_id": agent.id, "subtask": node.subtask},
        )
        try:
            result = _resolve_runner_result(agent.runner(context))
            artifact = normalize_artifact(result)
            store.set_artifact(run_id, agent.id, artifact)
            _emit(
                store,
                run_id,
                on_event,
                "node_exited",
                "%s completed" % agent.name,
                {
                    "agent_id": agent.id,
                    "output": artifact.to_text(),
                    "artifact": artifact.to_dict(),
                },
            )
            return agent.id, True
        except Exception as exc:
            message = str(exc)
            store.set_error(run_id, agent.id, message)
            _emit(
                store,
                run_id,
                on_event,
                "node_error",
                "%s failed" % agent.name,
                {"agent_id": agent.id, "message": message},
            )
            return agent.id, False

    try:
        while True:
            for node in run_graph.ready_nodes():
                run_graph.mark_running(node.agent_id)
                store.set_status(run_id, node.agent_id, "running")
                _emit(
                    store,
                    run_id,
                    on_event,
                    "node_queued",
                    "%s queued" % agent_map[node.agent_id].name,
                    {"agent_id": node.agent_id, "depends_on": list(node.depends_on)},
                )
                futures[executor.submit(run_single_agent, node)] = node.agent_id

            done_futures = [future for future in list(futures.keys()) if future.done()]
            for future in done_futures:
                aid = futures.pop(future)
                ok = False
                try:
                    _, ok = future.result()
                finally:
                    if ok:
                        run_graph.mark_done(aid)
                    else:
                        run_graph.mark_failed(aid)

            if run_graph.is_terminal():
                outputs = _outputs_for_graph(store, run_id, run_graph.spec)
                artifacts = _artifacts_for_graph(store, run_id, run_graph.spec)
                _emit(
                    store,
                    run_id,
                    on_event,
                    "run_done",
                    "Run done",
                    {
                        "run_id": run_id,
                        "completed": sorted(run_graph.completed),
                        "failed": sorted(run_graph.failed),
                    },
                )
                return RunResult(
                    run_id=run_id,
                    completed=sorted(run_graph.completed),
                    failed=sorted(run_graph.failed),
                    stalled=[],
                    outputs=outputs,
                    artifacts=artifacts,
                )

            if not futures and not run_graph.running:
                if run_graph.has_ready_nodes():
                    continue
                stalled = run_graph.unfinished_nodes()
                if _attempt_replan(
                    run_id=run_id,
                    user_input=user_input,
                    run_graph=run_graph,
                    store=store,
                    on_event=on_event,
                    policy=policy,
                    replanner=replanner,
                    replans_used=replans_used,
                    reason="stalled",
                ):
                    replans_used += 1
                    continue
                _emit(
                    store,
                    run_id,
                    on_event,
                    "run_stalled",
                    "Run stalled",
                    {"run_id": run_id, "stalled": stalled},
                )
                return RunResult(
                    run_id=run_id,
                    completed=sorted(run_graph.completed),
                    failed=sorted(run_graph.failed),
                    stalled=stalled,
                    outputs=_outputs_for_graph(store, run_id, run_graph.spec),
                    artifacts=_artifacts_for_graph(store, run_id, run_graph.spec),
                )

            time.sleep(poll_interval)
    finally:
        if owns_executor:
            executor.shutdown(wait=True)


def _attempt_replan(
    run_id: str,
    user_input: str,
    run_graph: RunGraph,
    store: RunStore,
    on_event: EventCallback,
    policy: ExecutionPolicy,
    replanner: Optional[Replanner],
    replans_used: int,
    reason: str,
) -> bool:
    if replanner is None or not policy.allow_replan or replans_used >= policy.max_replans:
        return False

    stalled = run_graph.unfinished_nodes()
    _emit(
        store,
        run_id,
        on_event,
        "replan_requested",
        "Replan requested",
        {
            "run_id": run_id,
            "reason": reason,
            "attempt": replans_used + 1,
            "stalled": stalled,
        },
    )
    try:
        replanned = list(
            replanner(
                ReplanRequest(
                    run_id=run_id,
                    user_input=user_input,
                    graph=run_graph.spec,
                    snapshot=store.snapshot(run_id) or {},
                    completed=sorted(run_graph.completed),
                    failed=sorted(run_graph.failed),
                    stalled=stalled,
                    attempt=replans_used + 1,
                    reason=reason,
                )
            )
        )
    except Exception as exc:
        _emit(
            store,
            run_id,
            on_event,
            "replan_failed",
            "Replan failed",
            {"run_id": run_id, "message": str(exc)},
        )
        return False

    if not replanned:
        _emit(
            store,
            run_id,
            on_event,
            "replan_failed",
            "Replan returned no plan",
            {"run_id": run_id},
        )
        return False

    merged = merge_replanned_graph(
        previous=run_graph.spec,
        replanned=replanned,
        completed=run_graph.completed,
    )
    validation = merged.validate(policy=policy)
    store.set_plan(run_id, merged.to_plan())
    for node in merged.nodes:
        if node.agent_id not in run_graph.completed:
            store.set_status(run_id, node.agent_id, "pending")
    run_graph.replace_spec(merged)
    run_graph.failed.difference_update(run_graph.completed)
    _emit(
        store,
        run_id,
        on_event,
        "replan_applied",
        "Replan applied",
        {
            "run_id": run_id,
            "plan": [item.to_dict() for item in merged.to_plan()],
            "validation": validation.to_dict(),
        },
    )
    return True


def _emit(
    store: RunStore,
    run_id: str,
    on_event: EventCallback,
    event_type: str,
    title: str,
    payload: Dict,
) -> TraceEvent:
    event = store.append_event(run_id, TraceEvent(type=event_type, title=title, payload=payload))
    if on_event is not None:
        on_event(event)
    return event


def _outputs_for_graph(store: RunStore, run_id: str, graph: GraphSpec) -> Dict[str, str]:
    return {node.agent_id: store.get_output(run_id, node.agent_id) for node in graph.nodes}


def _artifacts_for_graph(store: RunStore, run_id: str, graph: GraphSpec) -> Dict[str, Dict]:
    artifacts: Dict[str, Dict] = {}
    for node in graph.nodes:
        artifact = store.get_artifact(run_id, node.agent_id)
        if artifact is not None:
            artifacts[node.agent_id] = artifact
    return artifacts


def _select_skills(
    user_input: str,
    node: GraphNode,
    agent: AgentConfig,
    skills: Sequence[SkillSpec],
    selector: SkillSelector,
    max_skills: int,
):
    if not skills or max_skills <= 0:
        return []
    try:
        return selector.select(
            user_input=user_input,
            subtask=node.subtask,
            agent=agent,
            skills=skills,
            max_skills=max_skills,
        )
    except Exception:
        return []


def _resolve_runner_result(result):
    if inspect.isawaitable(result):
        return asyncio.run(result)
    return result
