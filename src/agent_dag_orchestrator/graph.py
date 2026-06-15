"""Execution graph and runtime graph state."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Deque, Dict, Iterable, List, Optional, Sequence, Set

from .models import PlanItem


@dataclass
class GraphNode:
    """Static node in an execution graph."""

    agent_id: str
    subtask: str
    depends_on: List[str] = field(default_factory=list)

    @classmethod
    def from_plan_item(cls, item: PlanItem) -> "GraphNode":
        return cls(
            agent_id=item.agent_id,
            subtask=item.subtask,
            depends_on=list(item.depends_on),
        )

    def to_plan_item(self) -> PlanItem:
        return PlanItem(
            agent_id=self.agent_id,
            subtask=self.subtask,
            depends_on=list(self.depends_on),
        )

    def to_dict(self) -> Dict:
        return {
            "agent_id": self.agent_id,
            "subtask": self.subtask,
            "depends_on": list(self.depends_on),
        }


@dataclass
class PlanValidationIssue:
    """Structured diagnostic for a graph or policy problem."""

    code: str
    message: str
    node_id: Optional[str] = None
    severity: str = "error"

    def to_dict(self) -> Dict:
        return {
            "code": self.code,
            "message": self.message,
            "node_id": self.node_id,
            "severity": self.severity,
        }


@dataclass
class PlanValidationResult:
    issues: List[PlanValidationIssue] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not any(issue.severity == "error" for issue in self.issues)

    def to_dict(self) -> Dict:
        return {"ok": self.ok, "issues": [issue.to_dict() for issue in self.issues]}


@dataclass
class GraphSpec:
    """Static DAG specification produced by a planner."""

    nodes: List[GraphNode]
    metadata: Dict = field(default_factory=dict)

    @classmethod
    def from_plan(cls, plan: Sequence[PlanItem], metadata: Optional[Dict] = None) -> "GraphSpec":
        return cls(
            nodes=[GraphNode.from_plan_item(item) for item in plan],
            metadata=metadata or {},
        )

    def to_plan(self) -> List[PlanItem]:
        return [node.to_plan_item() for node in self.nodes]

    def to_dict(self) -> Dict:
        return {
            "nodes": [node.to_dict() for node in self.nodes],
            "metadata": dict(self.metadata),
        }

    @property
    def node_ids(self) -> Set[str]:
        return {node.agent_id for node in self.nodes}

    def get(self, node_id: str) -> Optional[GraphNode]:
        for node in self.nodes:
            if node.agent_id == node_id:
                return node
        return None

    def validate(self, policy=None) -> PlanValidationResult:
        issues: List[PlanValidationIssue] = []
        ids: Set[str] = set()

        for node in self.nodes:
            if node.agent_id in ids:
                issues.append(
                    PlanValidationIssue(
                        code="duplicate_node",
                        message="Agent %s appears more than once in the graph." % node.agent_id,
                        node_id=node.agent_id,
                    )
                )
            ids.add(node.agent_id)

        for node in self.nodes:
            for dep in node.depends_on:
                if dep == node.agent_id:
                    issues.append(
                        PlanValidationIssue(
                            code="self_dependency",
                            message="Agent %s depends on itself." % node.agent_id,
                            node_id=node.agent_id,
                        )
                    )
                elif dep not in ids:
                    issues.append(
                        PlanValidationIssue(
                            code="unknown_dependency",
                            message="Agent %s depends on unknown agent %s." % (node.agent_id, dep),
                            node_id=node.agent_id,
                        )
                    )

        cycle_nodes = _cycle_nodes(self.nodes)
        for node_id in sorted(cycle_nodes):
            issues.append(
                PlanValidationIssue(
                    code="cycle",
                    message="Agent %s is part of a dependency cycle." % node_id,
                    node_id=node_id,
                )
            )

        if policy is not None:
            issues.extend(policy.validate_graph(self).issues)

        return PlanValidationResult(issues=issues)


@dataclass
class RunGraph:
    """Mutable runtime view derived from a GraphSpec.

    This is an online variant of Kahn topological scheduling: instead of
    recomputing ready nodes by scanning the whole graph every loop, it keeps a
    queue of nodes whose unresolved dependency count has dropped to zero.
    """

    spec: GraphSpec
    completed: Set[str] = field(default_factory=set)
    running: Set[str] = field(default_factory=set)
    failed: Set[str] = field(default_factory=set)
    _nodes_by_id: Dict[str, GraphNode] = field(default_factory=dict, init=False)
    _successors: Dict[str, List[str]] = field(default_factory=dict, init=False)
    _remaining_deps: Dict[str, Set[str]] = field(default_factory=dict, init=False)
    _ready: Deque[str] = field(default_factory=deque, init=False)
    _ready_enqueued: Set[str] = field(default_factory=set, init=False)

    def __post_init__(self) -> None:
        self._rebuild_kahn_state()

    def ready_nodes(self) -> List[GraphNode]:
        ready: List[GraphNode] = []
        while self._ready:
            node_id = self._ready.popleft()
            self._ready_enqueued.discard(node_id)
            if self._is_schedulable(node_id):
                ready.append(self._nodes_by_id[node_id])
        return ready

    def has_ready_nodes(self) -> bool:
        return any(self._is_schedulable(node_id) for node_id in self._ready)

    def unfinished_nodes(self) -> List[str]:
        return [
            node.agent_id
            for node in self.spec.nodes
            if node.agent_id not in self.completed and node.agent_id not in self.failed
        ]

    def is_terminal(self) -> bool:
        return all(
            node.agent_id in self.completed or node.agent_id in self.failed
            for node in self.spec.nodes
        )

    def mark_running(self, node_id: str) -> None:
        if node_id in self._nodes_by_id and node_id not in self.completed and node_id not in self.failed:
            self.running.add(node_id)

    def mark_done(self, node_id: str) -> None:
        self.running.discard(node_id)
        if node_id in self.completed or node_id not in self._nodes_by_id:
            return
        self.completed.add(node_id)
        for successor_id in self._successors.get(node_id, []):
            self._remaining_deps.setdefault(successor_id, set()).discard(node_id)
            self._enqueue_if_ready(successor_id)

    def mark_failed(self, node_id: str) -> None:
        self.running.discard(node_id)
        if node_id in self._nodes_by_id:
            self.failed.add(node_id)

    def replace_spec(self, spec: GraphSpec) -> None:
        self.spec = spec
        current_ids = spec.node_ids
        self.completed.intersection_update(current_ids)
        self.running.intersection_update(current_ids)
        self.failed.intersection_update(current_ids)
        self._rebuild_kahn_state()

    def remaining_dependency_counts(self) -> Dict[str, int]:
        """Return the current unresolved dependency count per node."""

        return {
            node_id: len(deps)
            for node_id, deps in self._remaining_deps.items()
            if node_id not in self.completed and node_id not in self.failed
        }

    def _rebuild_kahn_state(self) -> None:
        self._nodes_by_id = {}
        self._successors = {}
        self._remaining_deps = {}
        self._ready = deque()
        self._ready_enqueued = set()

        for node in self.spec.nodes:
            if node.agent_id not in self._nodes_by_id:
                self._nodes_by_id[node.agent_id] = node
            self._successors.setdefault(node.agent_id, [])

        for node in self.spec.nodes:
            unresolved = set(node.depends_on) - self.completed
            self._remaining_deps[node.agent_id] = unresolved
            for dep_id in node.depends_on:
                if dep_id in self._nodes_by_id:
                    self._successors.setdefault(dep_id, []).append(node.agent_id)

        for node in self.spec.nodes:
            self._enqueue_if_ready(node.agent_id)

    def _is_schedulable(self, node_id: str) -> bool:
        return (
            node_id in self._nodes_by_id
            and node_id not in self.completed
            and node_id not in self.running
            and node_id not in self.failed
            and not self._remaining_deps.get(node_id, set())
        )

    def _enqueue_if_ready(self, node_id: str) -> None:
        if self._is_schedulable(node_id) and node_id not in self._ready_enqueued:
            self._ready.append(node_id)
            self._ready_enqueued.add(node_id)


def validate_plan(plan: Sequence[PlanItem], policy=None) -> PlanValidationResult:
    return GraphSpec.from_plan(plan).validate(policy=policy)


def merge_replanned_graph(
    previous: GraphSpec,
    replanned: Sequence[PlanItem],
    completed: Iterable[str],
) -> GraphSpec:
    """Keep completed nodes immutable and replace the remaining plan."""

    completed_set = set(completed)
    nodes: List[GraphNode] = []
    seen: Set[str] = set()

    for node in previous.nodes:
        if node.agent_id in completed_set:
            nodes.append(node)
            seen.add(node.agent_id)

    for item in replanned:
        if item.agent_id in seen:
            continue
        nodes.append(GraphNode.from_plan_item(item))
        seen.add(item.agent_id)

    return GraphSpec(nodes=nodes, metadata=dict(previous.metadata))


def _cycle_nodes(nodes: Sequence[GraphNode]) -> Set[str]:
    by_id = {node.agent_id: node for node in nodes}
    visiting: Set[str] = set()
    visited: Set[str] = set()
    cycles: Set[str] = set()

    def visit(node_id: str, path: List[str]) -> None:
        if node_id in visiting:
            if node_id in path:
                cycles.update(path[path.index(node_id) :])
            return
        if node_id in visited:
            return
        visiting.add(node_id)
        node = by_id.get(node_id)
        if node is not None:
            for dep in node.depends_on:
                if dep in by_id:
                    visit(dep, path + [dep])
        visiting.discard(node_id)
        visited.add(node_id)

    for node in nodes:
        visit(node.agent_id, [node.agent_id])
    return cycles
