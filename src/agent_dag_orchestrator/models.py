"""Core data models used by the orchestrator."""

from __future__ import annotations

import time
from dataclasses import asdict, dataclass, field
from typing import TYPE_CHECKING, Any, Callable, Dict, List, Optional

if TYPE_CHECKING:
    from .artifacts import Artifact
    from .skills import SkillActivation

AgentStatus = str


@dataclass
class AgentContext:
    """Runtime context passed to an agent runner."""

    user_input: str
    subtask: str
    dependency_outputs: Dict[str, str]
    run_id: str
    dependency_artifacts: Dict[str, "Artifact"] = field(default_factory=dict)
    active_skills: Dict[str, "SkillActivation"] = field(default_factory=dict)
    reference_materials: List[str] = field(default_factory=list)
    edited_prior: Optional[str] = None
    user_feedback: Optional[str] = None
    global_reference_materials: List[str] = field(default_factory=list)
    agent_reference_materials: List[str] = field(default_factory=list)


AgentRunner = Callable[[AgentContext], Any]


@dataclass
class AgentConfig:
    """Defines a runnable agent that can be scheduled by the DAG engine."""

    id: str
    name: str
    role: str
    icon: str
    runner: AgentRunner

    def public_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "role": self.role,
            "icon": self.icon,
        }


@dataclass
class PlanItem:
    """One node in a model-generated execution plan."""

    agent_id: str
    subtask: str
    depends_on: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class TraceEvent:
    """Event emitted during planning, DAG execution, and retry."""

    type: str
    title: str
    payload: Dict[str, Any] = field(default_factory=dict)
    ts: float = field(default_factory=time.time)
    seq: Optional[int] = None
    schema_version: str = "1"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class RunState:
    """Thread-safe store payload for one run."""

    run_id: str
    user_input: str
    agent_ids: List[str]
    assignments: Dict[str, str]
    depends_on: Dict[str, List[str]]
    outputs: Dict[str, str]
    artifacts: Dict[str, Dict[str, Any]]
    statuses: Dict[str, AgentStatus]
    errors: Dict[str, str]
    events: List[Dict[str, Any]]
    plan: List[Dict[str, Any]]
    reference_materials: List[str] = field(default_factory=list)
    agent_reference_materials: Dict[str, List[str]] = field(default_factory=dict)
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)


@dataclass
class RunResult:
    """Final result returned by the DAG scheduler."""

    run_id: str
    completed: List[str]
    failed: List[str]
    stalled: List[str]
    outputs: Dict[str, str]
    artifacts: Dict[str, Dict[str, Any]] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.failed and not self.stalled
