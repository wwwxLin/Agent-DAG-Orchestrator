"""Structured agent output artifacts.

Artifacts let the runtime carry more than plain text while keeping the public
API friendly for simple string-returning agent functions.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, Mapping, Union


@dataclass
class Artifact:
    """Base serializable artifact returned by an agent."""

    kind: str
    content: Any
    mime_type: str = "text/plain"
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_text(self) -> str:
        if isinstance(self.content, str):
            return self.content
        return json.dumps(self.content, ensure_ascii=False, indent=2)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class TextArtifact(Artifact):
    def __init__(
        self,
        content: str,
        mime_type: str = "text/plain",
        metadata: Dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            kind="text",
            content=content,
            mime_type=mime_type,
            metadata=metadata or {},
        )


@dataclass
class JsonArtifact(Artifact):
    def __init__(self, content: Any, metadata: Dict[str, Any] | None = None) -> None:
        super().__init__(
            kind="json",
            content=content,
            mime_type="application/json",
            metadata=metadata or {},
        )


@dataclass
class FileArtifact(Artifact):
    def __init__(
        self,
        path: str,
        mime_type: str = "application/octet-stream",
        metadata: Dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            kind="file",
            content={"path": path},
            mime_type=mime_type,
            metadata=metadata or {},
        )


@dataclass
class MetricArtifact(Artifact):
    def __init__(
        self,
        name: str,
        value: float | int,
        unit: str = "",
        metadata: Dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            kind="metric",
            content={"name": name, "value": value, "unit": unit},
            mime_type="application/json",
            metadata=metadata or {},
        )


@dataclass
class ErrorArtifact(Artifact):
    def __init__(self, message: str, metadata: Dict[str, Any] | None = None) -> None:
        super().__init__(
            kind="error",
            content={"message": message},
            mime_type="application/json",
            metadata=metadata or {},
        )


ArtifactLike = Union[Artifact, str, Mapping[str, Any], list, int, float, bool, None]


def normalize_artifact(value: ArtifactLike) -> Artifact:
    """Convert an agent return value into an Artifact."""

    if isinstance(value, Artifact):
        return value
    if isinstance(value, str):
        return TextArtifact(value)
    if isinstance(value, Mapping):
        if {"kind", "content"}.issubset(value.keys()):
            return Artifact(
                kind=str(value["kind"]),
                content=value["content"],
                mime_type=str(value.get("mime_type", "application/json")),
                metadata=dict(value.get("metadata", {})),
            )
        return JsonArtifact(dict(value))
    if isinstance(value, (list, int, float, bool)) or value is None:
        return JsonArtifact(value)
    return TextArtifact(str(value))


def artifact_from_dict(value: Mapping[str, Any]) -> Artifact:
    """Rehydrate a serialized artifact."""

    return Artifact(
        kind=str(value.get("kind", "text")),
        content=value.get("content", ""),
        mime_type=str(value.get("mime_type", "text/plain")),
        metadata=dict(value.get("metadata", {})),
    )
