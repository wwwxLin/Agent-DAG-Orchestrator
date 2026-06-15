"""Skill packages for task-specific agent expertise."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Protocol, Sequence

from .models import AgentConfig


InstructionLoader = Callable[[], str]

_STOPWORDS = {
    "a",
    "an",
    "and",
    "for",
    "in",
    "of",
    "or",
    "the",
    "to",
    "with",
    "agent",
    "content",
    "draft",
    "task",
    "write",
    "writing",
}


@dataclass
class SkillSpec:
    """Reusable expertise package that can be activated for a run node.

    Selection only needs the lightweight metadata fields. Full instructions are
    loaded only when the skill is selected, which keeps the context small while
    still letting a project register many skills.
    """

    id: str
    name: str
    description: str
    instructions: str = ""
    keywords: List[str] = field(default_factory=list)
    resources: Dict[str, str] = field(default_factory=dict)
    metadata: Dict[str, Any] = field(default_factory=dict)
    always_on: bool = False
    instruction_loader: Optional[InstructionLoader] = field(
        default=None,
        repr=False,
        compare=False,
    )

    def public_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "keywords": list(self.keywords),
            "always_on": self.always_on,
            "metadata": dict(self.metadata),
        }

    def activate(self, score: float = 0.0, reason: str = "") -> "SkillActivation":
        instructions = self.instructions
        if self.instruction_loader is not None:
            instructions = self.instruction_loader()
        return SkillActivation(
            id=self.id,
            name=self.name,
            description=self.description,
            instructions=instructions,
            resources=dict(self.resources),
            metadata=dict(self.metadata),
            score=score,
            reason=reason,
        )


@dataclass
class SkillActivation:
    """Loaded skill content made available to an agent."""

    id: str
    name: str
    description: str
    instructions: str
    resources: Dict[str, str] = field(default_factory=dict)
    metadata: Dict[str, Any] = field(default_factory=dict)
    score: float = 0.0
    reason: str = ""

    def public_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "score": self.score,
            "reason": self.reason,
            "metadata": dict(self.metadata),
        }


class SkillSelector(Protocol):
    def select(
        self,
        user_input: str,
        subtask: str,
        agent: AgentConfig,
        skills: Sequence[SkillSpec],
        max_skills: int = 3,
    ) -> List[SkillActivation]:
        ...


class KeywordSkillSelector:
    """Small metadata-only selector for progressive skill activation."""

    def select(
        self,
        user_input: str,
        subtask: str,
        agent: AgentConfig,
        skills: Sequence[SkillSpec],
        max_skills: int = 3,
    ) -> List[SkillActivation]:
        query = " ".join([user_input, subtask, agent.name, agent.role])
        query_tokens = _tokens(query)
        ranked: List[tuple[float, str, SkillSpec]] = []

        for skill in skills:
            score = 1.0 if skill.always_on else 0.0
            metadata_text = " ".join(
                [skill.id, skill.name, skill.description, " ".join(skill.keywords)]
            )
            skill_tokens = _tokens(metadata_text)
            overlap = query_tokens & skill_tokens
            score += float(len(overlap))

            lowered_query = query.lower()
            matched_keywords = [
                keyword
                for keyword in skill.keywords
                if keyword and keyword.lower() in lowered_query
            ]
            score += float(len(matched_keywords)) * 2.0

            if score > 0:
                reason = "always_on" if skill.always_on else "metadata_match"
                if matched_keywords:
                    reason = "keyword:%s" % ",".join(matched_keywords[:3])
                ranked.append((score, reason, skill))

        ranked.sort(key=lambda item: (-item[0], item[2].id))
        return [
            skill.activate(score=score, reason=reason)
            for score, reason, skill in ranked[: max(0, max_skills)]
        ]


class SkillRegistry:
    """Registry for reusable skill packages."""

    def __init__(self, skills: Iterable[SkillSpec] = ()) -> None:
        self._skills: Dict[str, SkillSpec] = {}
        for skill in skills:
            self.add(skill)

    def add(self, skill: SkillSpec) -> SkillSpec:
        if skill.id in self._skills:
            raise ValueError("Skill id already registered: %s" % skill.id)
        self._skills[skill.id] = skill
        return skill

    def register(
        self,
        id: str,
        name: str,
        description: str,
        instructions: str = "",
        keywords: Optional[List[str]] = None,
        resources: Optional[Mapping[str, str]] = None,
        metadata: Optional[Mapping[str, Any]] = None,
        always_on: bool = False,
        instruction_loader: Optional[InstructionLoader] = None,
    ) -> SkillSpec:
        return self.add(
            SkillSpec(
                id=id,
                name=name,
                description=description,
                instructions=instructions,
                keywords=list(keywords or []),
                resources=dict(resources or {}),
                metadata=dict(metadata or {}),
                always_on=always_on,
                instruction_loader=instruction_loader,
            )
        )

    def get(self, skill_id: str) -> Optional[SkillSpec]:
        return self._skills.get(skill_id)

    def list(self) -> List[SkillSpec]:
        return list(self._skills.values())

    def public_list(self) -> List[Dict[str, Any]]:
        return [skill.public_dict() for skill in self.list()]


def _tokens(text: str) -> set[str]:
    return {
        token.lower()
        for token in re.findall(r"[\w-]+", text)
        if token and token.lower() not in _STOPWORDS
    }
