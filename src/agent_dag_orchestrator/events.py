"""Append-only event log primitives."""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Dict, List

from .models import TraceEvent

EVENT_SCHEMA_VERSION = "1"


@dataclass
class EventLog:
    """A small append-only event log that can replay by sequence number."""

    events: List[Dict] = field(default_factory=list)

    def append(self, event: TraceEvent) -> TraceEvent:
        event.schema_version = event.schema_version or EVENT_SCHEMA_VERSION
        event.seq = len(self.events)
        self.events.append(event.to_dict())
        return copy.deepcopy(event)

    def replay(self, after_seq: int = -1) -> List[Dict]:
        return [copy.deepcopy(event) for event in self.events if event.get("seq", -1) > after_seq]

    def to_list(self) -> List[Dict]:
        return copy.deepcopy(self.events)

    @classmethod
    def from_events(cls, events: List[Dict]) -> "EventLog":
        return cls(events=copy.deepcopy(events))
