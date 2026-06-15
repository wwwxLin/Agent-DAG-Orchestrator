"""Execution policies and graph constraints."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable, List, Optional, Set

from .graph import GraphSpec, PlanValidationIssue, PlanValidationResult


@dataclass
class ExecutionPolicy:
    """Constraints that shape planning and runtime execution."""

    max_nodes: Optional[int] = None
    max_concurrency: Optional[int] = None
    timeout_seconds_per_node: Optional[float] = None
    continue_on_error: bool = True
    allow_replan: bool = False
    max_replans: int = 1
    required_agents: Set[str] = field(default_factory=set)
    blocked_agents: Set[str] = field(default_factory=set)
    token_budget_chars: Optional[int] = 12000
    reject_invalid_plan: bool = False

    @classmethod
    def from_agent_filters(
        cls,
        required_agents: Iterable[str] = (),
        blocked_agents: Iterable[str] = (),
        **kwargs,
    ) -> "ExecutionPolicy":
        return cls(
            required_agents=set(required_agents),
            blocked_agents=set(blocked_agents),
            **kwargs,
        )

    def effective_max_workers(self, requested: Optional[int], graph_size: int) -> int:
        candidates = [value for value in [requested, self.max_concurrency, graph_size] if value]
        if not candidates:
            return 1
        return max(1, min(candidates))

    def validate_graph(self, graph: GraphSpec) -> PlanValidationResult:
        issues: List[PlanValidationIssue] = []
        ids = graph.node_ids

        if self.max_nodes is not None and len(ids) > self.max_nodes:
            issues.append(
                PlanValidationIssue(
                    code="max_nodes_exceeded",
                    message="Graph has %s nodes but policy allows at most %s."
                    % (len(ids), self.max_nodes),
                )
            )

        for agent_id in sorted(self.required_agents - ids):
            issues.append(
                PlanValidationIssue(
                    code="required_agent_missing",
                    message="Required agent %s is missing from the graph." % agent_id,
                    node_id=agent_id,
                )
            )

        for agent_id in sorted(self.blocked_agents & ids):
            issues.append(
                PlanValidationIssue(
                    code="blocked_agent_used",
                    message="Blocked agent %s appears in the graph." % agent_id,
                    node_id=agent_id,
                )
            )

        return PlanValidationResult(issues=issues)
