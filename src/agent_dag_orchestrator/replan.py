"""Replanning contracts."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Dict, List, Sequence

from .graph import GraphSpec
from .models import PlanItem


@dataclass
class ReplanRequest:
    run_id: str
    user_input: str
    graph: GraphSpec
    snapshot: Dict
    completed: List[str]
    failed: List[str]
    stalled: List[str]
    attempt: int
    reason: str


Replanner = Callable[[ReplanRequest], Sequence[PlanItem]]
