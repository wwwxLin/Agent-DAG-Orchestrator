"""FastAPI SSE demo for the dynamic DAG orchestrator."""

from __future__ import annotations

import json
import os
import queue
import threading
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from agent_dag_orchestrator import (
    MockAgentDesignerProvider,
    InMemoryRunStore,
    OpenAICompatibleAgentDesignerProvider,
    MockPlannerProvider,
    OpenAICompatibleProvider,
    TraceEvent,
    design_agents,
    execute_dag,
    orchestrate,
    retry_agent,
)
from agent_dag_orchestrator.references import normalize_reference_materials

from .agents import DEMO_AGENTS, DEMO_SKILLS, make_demo_agents
from .materials import MaterialParseError, parse_material_upload

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"

app = FastAPI(title="agent-dag-orchestrator demo", version="0.1.0")
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

STORE = InMemoryRunStore()
RUN_QUEUES: Dict[str, List[queue.Queue]] = {}
RUN_QUEUES_LOCK = threading.RLock()
RUN_AGENTS: Dict[str, List] = {}
RUN_AGENTS_LOCK = threading.RLock()
DASHSCOPE_BASE_URL = "https://dashscope.aliyuncs.com/compatible-mode/v1"
DASHSCOPE_MODEL = "qwen-plus"


class CreateRunRequest(BaseModel):
    user_input: str = Field(..., min_length=1)
    agent_ids: Optional[List[str]] = None
    agents: Optional[List[Dict[str, Any]]] = None
    agent_mode: str = "manual"
    max_dynamic_agents: int = Field(default=6, ge=3, le=10)
    max_agent_rounds: int = Field(default=5, ge=1, le=10)
    reference_materials: List[str] = Field(default_factory=list)
    agent_reference_materials: Dict[str, List[str]] = Field(default_factory=dict)
    planner: str = "mock"
    openai_api_key: str = ""
    openai_base_url: str = ""
    openai_model: str = ""


class DesignAgentsRequest(BaseModel):
    user_input: str = Field(..., min_length=1)
    max_dynamic_agents: int = Field(default=6, ge=3, le=10)
    reference_materials: List[str] = Field(default_factory=list)
    planner: str = "mock"
    openai_api_key: str = ""
    openai_base_url: str = ""
    openai_model: str = ""


class RetryRequest(BaseModel):
    edited_prior: str = ""
    user_feedback: str = ""


class ParseMaterialRequest(BaseModel):
    filename: str
    content_base64: str


@app.get("/")
def index() -> FileResponse:
    return FileResponse(str(STATIC_DIR / "index.html"))


@app.get("/health")
def health() -> Dict[str, str]:
    return {"status": "ok"}


@app.get("/api/agents")
def list_agents() -> Dict[str, List[Dict[str, str]]]:
    return {"agents": [agent.public_dict() for agent in DEMO_AGENTS]}


@app.post("/api/agents/draft")
def draft_agents(body: DesignAgentsRequest) -> Dict[str, List[Dict[str, Any]]]:
    references = normalize_reference_materials(body.reference_materials)
    blueprints = design_agents(
        body.user_input,
        provider=_agent_designer_provider(
            body.planner,
            api_key=body.openai_api_key,
            base_url=body.openai_base_url,
            model=body.openai_model,
        ),
        max_agents=body.max_dynamic_agents,
        reference_materials=references,
    )
    return {
        "agents": [blueprint.to_dict() for blueprint in blueprints],
        "blueprints": [blueprint.to_dict() for blueprint in blueprints],
    }


@app.post("/api/materials/parse")
def parse_material(body: ParseMaterialRequest) -> Dict[str, str]:
    try:
        return parse_material_upload(body.filename, body.content_base64)
    except MaterialParseError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/runs")
def create_run(body: CreateRunRequest) -> Dict[str, str]:
    agent_mode = _agent_mode(body.agent_mode)
    selected_agents = []
    references = normalize_reference_materials(body.reference_materials)
    agent_references = _clean_agent_references(body.agent_reference_materials)
    if agent_mode == "manual" or body.agents is not None:
        run_agents = make_demo_agents(
            planner=body.planner,
            api_key=body.openai_api_key,
            base_url=body.openai_base_url,
            model=body.openai_model,
            max_agent_rounds=body.max_agent_rounds,
            custom_agents=body.agents,
        )
        selected_agents = _select_agents(body.agent_ids, run_agents)
        if not selected_agents:
            raise HTTPException(status_code=400, detail="At least one valid agent is required.")

    run_id = uuid.uuid4().hex[:8]
    with RUN_AGENTS_LOCK:
        RUN_AGENTS[run_id] = selected_agents
    STORE.create_run(
        run_id,
        body.user_input,
        [],
        reference_materials=references,
        agent_reference_materials=agent_references,
    )
    _record_and_broadcast(
        run_id,
        TraceEvent(
            type="run_created",
            title="Run created",
            payload={
                "run_id": run_id,
                "planner": body.planner,
                "agent_mode": agent_mode,
                "agent_ids": [agent.id for agent in selected_agents],
                "reference_material_count": len(references),
                "agent_reference_material_count": sum(len(items) for items in agent_references.values()),
            },
        ),
    )

    worker = threading.Thread(
        target=_run_worker,
        args=(
            run_id,
            body.user_input,
            selected_agents,
            body.planner,
            body.openai_api_key,
            body.openai_base_url,
            body.openai_model,
            agent_mode,
            body.max_dynamic_agents,
            body.max_agent_rounds,
            references,
            agent_references,
        ),
        daemon=True,
    )
    worker.start()
    return {"run_id": run_id}


@app.get("/api/runs/{run_id}")
def get_run(run_id: str) -> Dict:
    snapshot = STORE.snapshot(run_id)
    if snapshot is None:
        raise HTTPException(status_code=404, detail="Unknown run_id")
    return _public_run_snapshot(snapshot)


@app.get("/api/runs/{run_id}/events")
def run_events(
    run_id: str,
    after: int = -1,
    last_event_id: Optional[str] = Header(default=None, alias="Last-Event-ID"),
) -> StreamingResponse:
    if STORE.snapshot(run_id) is None:
        raise HTTPException(status_code=404, detail="Unknown run_id")

    after_seq = _parse_last_event_id(last_event_id, after)
    q: queue.Queue = queue.Queue()

    def event_stream():
        current_after = after_seq
        _subscribe(run_id, q)
        try:
            replay = STORE.get_events(run_id, after_seq)
            for event in replay:
                current_after = max(current_after, int(event.get("seq", current_after)))
                yield _format_sse(event)
            if replay and replay[-1].get("type") in {"run_done", "run_stalled"}:
                return

            while True:
                try:
                    event = q.get(timeout=15)
                except queue.Empty:
                    yield ": ping\n\n"
                    continue
                if int(event.get("seq", -1)) <= current_after:
                    continue
                current_after = int(event.get("seq", current_after))
                yield _format_sse(event)
                if event.get("type") in {"run_done", "run_stalled"}:
                    break
        finally:
            _unsubscribe(run_id, q)

    return StreamingResponse(event_stream(), media_type="text/event-stream")


@app.post("/api/runs/{run_id}/agents/{agent_id}/retry")
def retry_agent_endpoint(run_id: str, agent_id: str, body: RetryRequest) -> Dict[str, str]:
    if STORE.snapshot(run_id) is None:
        raise HTTPException(status_code=404, detail="Unknown run_id")
    with RUN_AGENTS_LOCK:
        run_agents = RUN_AGENTS.get(run_id, DEMO_AGENTS)
    if agent_id not in {agent.id for agent in run_agents}:
        raise HTTPException(status_code=404, detail="Unknown agent_id")

    worker = threading.Thread(
        target=_retry_worker,
        args=(run_id, agent_id, body.edited_prior, body.user_feedback),
        daemon=True,
    )
    worker.start()
    return {"run_id": run_id, "agent_id": agent_id, "status": "retry_started"}


def _run_worker(
    run_id: str,
    user_input: str,
    agents,
    planner: str,
    openai_api_key: str = "",
    openai_base_url: str = "",
    openai_model: str = "",
    agent_mode: str = "manual",
    max_dynamic_agents: int = 6,
    max_agent_rounds: int = 5,
    reference_materials: Optional[List[str]] = None,
    agent_reference_materials: Optional[Dict[str, List[str]]] = None,
) -> None:
    references = normalize_reference_materials(reference_materials)
    agent_references = _clean_agent_references(agent_reference_materials)
    if agent_mode == "auto" and not agents:
        agents = _design_run_agents(
            run_id=run_id,
            user_input=user_input,
            planner=planner,
            openai_api_key=openai_api_key,
            openai_base_url=openai_base_url,
            openai_model=openai_model,
            max_dynamic_agents=max_dynamic_agents,
            max_agent_rounds=max_agent_rounds,
            reference_materials=references,
        )

    provider = _planner_provider(
        planner,
        api_key=openai_api_key,
        base_url=openai_base_url,
        model=openai_model,
    )
    plan = orchestrate(user_input, agents, provider, reference_materials=references)
    execute_dag(
        plan=plan,
        agents=agents,
        store=STORE,
        on_event=lambda event: _broadcast(run_id, event),
        run_id=run_id,
        user_input=user_input,
        skills=DEMO_SKILLS,
        reference_materials=references,
        agent_reference_materials=agent_references,
    )


def _design_run_agents(
    run_id: str,
    user_input: str,
    planner: str,
    openai_api_key: str = "",
    openai_base_url: str = "",
    openai_model: str = "",
    max_dynamic_agents: int = 6,
    max_agent_rounds: int = 5,
    reference_materials: Optional[List[str]] = None,
):
    provider = _agent_designer_provider(
        planner,
        api_key=openai_api_key,
        base_url=openai_base_url,
        model=openai_model,
    )
    references = normalize_reference_materials(reference_materials)
    blueprints = design_agents(
        user_input,
        provider=provider,
        max_agents=max_dynamic_agents,
        reference_materials=references,
    )
    agents = make_demo_agents(
        planner=planner,
        api_key=openai_api_key,
        base_url=openai_base_url,
        model=openai_model,
        max_agent_rounds=max_agent_rounds,
        custom_agents=[blueprint.to_dict() for blueprint in blueprints],
    )
    with RUN_AGENTS_LOCK:
        RUN_AGENTS[run_id] = agents
    _record_and_broadcast(
        run_id,
        TraceEvent(
            type="agents_designed",
            title="Agents designed",
            payload={
                "agent_mode": "auto",
                "agents": [blueprint.to_dict() for blueprint in blueprints],
                "blueprints": [blueprint.to_dict() for blueprint in blueprints],
                "reference_material_count": len(references),
            },
        ),
    )
    return agents


def _retry_worker(run_id: str, agent_id: str, edited_prior: str, user_feedback: str) -> None:
    with RUN_AGENTS_LOCK:
        agents = RUN_AGENTS.get(run_id, DEMO_AGENTS)
    retry_agent(
        run_id=run_id,
        agent_id=agent_id,
        edited_prior=edited_prior,
        user_feedback=user_feedback,
        agents=agents,
        store=STORE,
        on_event=lambda event: _broadcast(run_id, event),
        skills=DEMO_SKILLS,
    )


def _planner_provider(
    planner: str,
    api_key: str = "",
    base_url: str = "",
    model: str = "",
):
    normalized = planner.lower()
    if normalized in {"dashscope", "aliyun", "alibaba", "qwen"}:
        return OpenAICompatibleProvider(
            api_key=_clean_optional(api_key)
            or os.getenv("DASHSCOPE_API_KEY")
            or os.getenv("OPENAI_API_KEY"),
            base_url=_clean_optional(base_url) or DASHSCOPE_BASE_URL,
            model=_clean_optional(model) or DASHSCOPE_MODEL,
        )
    if normalized in {"openai", "llm"}:
        return OpenAICompatibleProvider(
            api_key=_clean_optional(api_key),
            base_url=_clean_optional(base_url),
            model=_clean_optional(model),
        )
    return MockPlannerProvider()


def _agent_designer_provider(
    planner: str,
    api_key: str = "",
    base_url: str = "",
    model: str = "",
):
    normalized = planner.lower()
    if normalized in {"dashscope", "aliyun", "alibaba", "qwen"}:
        return OpenAICompatibleAgentDesignerProvider(
            api_key=_clean_optional(api_key)
            or os.getenv("DASHSCOPE_API_KEY")
            or os.getenv("OPENAI_API_KEY"),
            base_url=_clean_optional(base_url) or DASHSCOPE_BASE_URL,
            model=_clean_optional(model) or DASHSCOPE_MODEL,
        )
    if normalized in {"openai", "llm"}:
        return OpenAICompatibleAgentDesignerProvider(
            api_key=_clean_optional(api_key),
            base_url=_clean_optional(base_url),
            model=_clean_optional(model),
        )
    return MockAgentDesignerProvider()


def _clean_optional(value: str) -> Optional[str]:
    value = (value or "").strip()
    return value or None


def _public_run_snapshot(snapshot: Dict[str, Any]) -> Dict[str, Any]:
    public_snapshot = dict(snapshot)
    reference_materials = list(snapshot.get("reference_materials", []))
    agent_reference_materials = dict(snapshot.get("agent_reference_materials", {}))
    public_snapshot["reference_material_count"] = len(reference_materials)
    public_snapshot["agent_reference_material_counts"] = {
        agent_id: len(list(materials or []))
        for agent_id, materials in agent_reference_materials.items()
    }
    public_snapshot["reference_materials"] = []
    public_snapshot["agent_reference_materials"] = {}
    return public_snapshot


def _clean_agent_references(value: Optional[Dict[str, List[str]]]) -> Dict[str, List[str]]:
    if not value:
        return {}
    cleaned: Dict[str, List[str]] = {}
    for agent_id, materials in value.items():
        key = str(agent_id or "").strip()
        if not key:
            continue
        refs = normalize_reference_materials(materials)
        if refs:
            cleaned[key] = refs
    return cleaned


def _select_agents(agent_ids: Optional[List[str]], agents=None):
    agents = list(agents or DEMO_AGENTS)
    if not agent_ids:
        return agents
    requested = set(agent_ids)
    return [agent for agent in agents if agent.id in requested]


def _agent_mode(value: str) -> str:
    normalized = (value or "manual").strip().lower()
    if normalized in {"auto", "automatic", "dynamic", "llm"}:
        return "auto"
    return "manual"


def _record_and_broadcast(run_id: str, event: TraceEvent) -> None:
    event = STORE.append_event(run_id, event)
    _broadcast(run_id, event)


def _broadcast(run_id: str, event: TraceEvent) -> None:
    event_dict = event.to_dict()
    with RUN_QUEUES_LOCK:
        for q in list(RUN_QUEUES.get(run_id, [])):
            q.put(event_dict)


def _subscribe(run_id: str, q: queue.Queue) -> None:
    with RUN_QUEUES_LOCK:
        RUN_QUEUES.setdefault(run_id, []).append(q)


def _unsubscribe(run_id: str, q: queue.Queue) -> None:
    with RUN_QUEUES_LOCK:
        queues = RUN_QUEUES.get(run_id, [])
        if q in queues:
            queues.remove(q)
        if not queues and run_id in RUN_QUEUES:
            RUN_QUEUES.pop(run_id, None)


def _format_sse(event: Dict) -> str:
    return "id: {id}\nevent: {event}\ndata: {data}\n\n".format(
        id=event.get("seq", ""),
        event=event.get("type", "message"),
        data=json.dumps(event, ensure_ascii=False),
    )


def _parse_last_event_id(last_event_id: Optional[str], default: int) -> int:
    if not last_event_id:
        return default
    try:
        return int(last_event_id)
    except ValueError:
        return default


def _load_dotenv() -> None:
    env_path = Path.cwd() / ".env"
    if not env_path.exists():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip())


_load_dotenv()


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "demo_app.app:app",
        host=os.getenv("HOST", "127.0.0.1"),
        port=int(os.getenv("PORT", "8000")),
        reload=True,
    )
