"""Thread-safe run state storage."""

from __future__ import annotations

import copy
import threading
import time
from typing import Any, Dict, List, Optional, Protocol, Sequence

from .artifacts import ArtifactLike, normalize_artifact
from .events import EventLog
from .models import PlanItem, RunState, TraceEvent
from .references import normalize_agent_reference_materials, normalize_reference_materials


class RunStore(Protocol):
    def create_run(
        self,
        run_id: str,
        user_input: str,
        plan: Sequence[PlanItem],
        reference_materials: Sequence[str] | str | None = None,
        agent_reference_materials: Dict[str, Sequence[str] | str] | None = None,
    ) -> RunState:
        ...

    def set_plan(self, run_id: str, plan: Sequence[PlanItem]) -> None:
        ...

    def get_run(self, run_id: str) -> Optional[RunState]:
        ...

    def snapshot(self, run_id: str) -> Optional[Dict[str, Any]]:
        ...

    def append_event(self, run_id: str, event: TraceEvent) -> TraceEvent:
        ...

    def get_events(self, run_id: str, after_seq: int = -1) -> List[Dict[str, Any]]:
        ...

    def set_status(self, run_id: str, agent_id: str, status: str) -> None:
        ...

    def set_output(self, run_id: str, agent_id: str, output: ArtifactLike) -> None:
        ...

    def set_artifact(self, run_id: str, agent_id: str, artifact: ArtifactLike) -> None:
        ...

    def set_error(self, run_id: str, agent_id: str, message: str) -> None:
        ...

    def get_output(self, run_id: str, agent_id: str) -> str:
        ...

    def get_artifact(self, run_id: str, agent_id: str) -> Optional[Dict[str, Any]]:
        ...


class InMemoryRunStore:
    """Single-process store protected by one reentrant lock."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._store: Dict[str, RunState] = {}

    def create_run(
        self,
        run_id: str,
        user_input: str,
        plan: Sequence[PlanItem],
        reference_materials: Sequence[str] | str | None = None,
        agent_reference_materials: Dict[str, Sequence[str] | str] | None = None,
    ) -> RunState:
        with self._lock:
            state = self._build_state(
                run_id,
                user_input,
                plan,
                reference_materials,
                agent_reference_materials,
            )
            self._store[run_id] = state
            return copy.deepcopy(state)

    def set_plan(self, run_id: str, plan: Sequence[PlanItem]) -> None:
        with self._lock:
            state = self._store.get(run_id)
            if state is None:
                raise KeyError("Unknown run_id: %s" % run_id)
            state.agent_ids = [item.agent_id for item in plan]
            state.assignments = {item.agent_id: item.subtask for item in plan}
            state.depends_on = {item.agent_id: list(item.depends_on) for item in plan}
            old_statuses = dict(state.statuses)
            old_outputs = dict(state.outputs)
            old_artifacts = copy.deepcopy(state.artifacts)
            old_errors = dict(state.errors)
            state.statuses = {}
            state.outputs = {}
            state.artifacts = {}
            state.errors = {}
            for item in plan:
                previous_status = old_statuses.get(item.agent_id, "pending")
                state.statuses[item.agent_id] = (
                    previous_status if previous_status in {"done", "error"} else "pending"
                )
                if item.agent_id in old_outputs:
                    state.outputs[item.agent_id] = old_outputs[item.agent_id]
                if item.agent_id in old_artifacts:
                    state.artifacts[item.agent_id] = old_artifacts[item.agent_id]
                if item.agent_id in old_errors:
                    state.errors[item.agent_id] = old_errors[item.agent_id]
            state.plan = [item.to_dict() for item in plan]
            state.updated_at = time.time()

    def get_run(self, run_id: str) -> Optional[RunState]:
        with self._lock:
            state = self._store.get(run_id)
            return copy.deepcopy(state) if state is not None else None

    def snapshot(self, run_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            state = self._store.get(run_id)
            if state is None:
                return None
            return {
                "run_id": state.run_id,
                "user_input": state.user_input,
                "agent_ids": list(state.agent_ids),
                "assignments": copy.deepcopy(state.assignments),
                "depends_on": copy.deepcopy(state.depends_on),
                "outputs": copy.deepcopy(state.outputs),
                "artifacts": copy.deepcopy(state.artifacts),
                "statuses": copy.deepcopy(state.statuses),
                "errors": copy.deepcopy(state.errors),
                "events": copy.deepcopy(state.events),
                "plan": copy.deepcopy(state.plan),
                "reference_materials": copy.deepcopy(state.reference_materials),
                "agent_reference_materials": copy.deepcopy(state.agent_reference_materials),
                "created_at": state.created_at,
                "updated_at": state.updated_at,
            }

    def append_event(self, run_id: str, event: TraceEvent) -> TraceEvent:
        with self._lock:
            state = self._store.get(run_id)
            if state is None:
                raise KeyError("Unknown run_id: %s" % run_id)
            event_log = EventLog.from_events(state.events)
            event = event_log.append(event)
            state.events = event_log.to_list()
            state.updated_at = time.time()
            return copy.deepcopy(event)

    def get_events(self, run_id: str, after_seq: int = -1) -> List[Dict[str, Any]]:
        with self._lock:
            state = self._store.get(run_id)
            if state is None:
                raise KeyError("Unknown run_id: %s" % run_id)
            return EventLog.from_events(state.events).replay(after_seq)

    def set_status(self, run_id: str, agent_id: str, status: str) -> None:
        with self._lock:
            state = self._require(run_id)
            state.statuses[agent_id] = status
            state.updated_at = time.time()

    def set_output(self, run_id: str, agent_id: str, output: ArtifactLike) -> None:
        self.set_artifact(run_id, agent_id, output)

    def set_artifact(self, run_id: str, agent_id: str, artifact: ArtifactLike) -> None:
        with self._lock:
            state = self._require(run_id)
            normalized = normalize_artifact(artifact)
            state.outputs[agent_id] = normalized.to_text()
            state.artifacts[agent_id] = normalized.to_dict()
            state.statuses[agent_id] = "done"
            state.errors.pop(agent_id, None)
            state.updated_at = time.time()

    def set_error(self, run_id: str, agent_id: str, message: str) -> None:
        with self._lock:
            state = self._require(run_id)
            state.errors[agent_id] = message
            state.statuses[agent_id] = "error"
            state.updated_at = time.time()

    def get_output(self, run_id: str, agent_id: str) -> str:
        with self._lock:
            state = self._store.get(run_id)
            if state is None:
                return ""
            return state.outputs.get(agent_id, "")

    def get_artifact(self, run_id: str, agent_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            state = self._store.get(run_id)
            if state is None:
                return None
            artifact = state.artifacts.get(agent_id)
            return copy.deepcopy(artifact) if artifact is not None else None

    def _require(self, run_id: str) -> RunState:
        state = self._store.get(run_id)
        if state is None:
            raise KeyError("Unknown run_id: %s" % run_id)
        return state

    def _build_state(
        self,
        run_id: str,
        user_input: str,
        plan: Sequence[PlanItem],
        reference_materials: Sequence[str] | str | None = None,
        agent_reference_materials: Dict[str, Sequence[str] | str] | None = None,
    ) -> RunState:
        return RunState(
            run_id=run_id,
            user_input=user_input,
            agent_ids=[item.agent_id for item in plan],
            assignments={item.agent_id: item.subtask for item in plan},
            depends_on={item.agent_id: list(item.depends_on) for item in plan},
            outputs={},
            artifacts={},
            statuses={item.agent_id: "pending" for item in plan},
            errors={},
            events=[],
            plan=[item.to_dict() for item in plan],
            reference_materials=normalize_reference_materials(reference_materials),
            agent_reference_materials=normalize_agent_reference_materials(agent_reference_materials),
        )
