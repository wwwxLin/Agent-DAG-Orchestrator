"""Agent registration helpers."""

from __future__ import annotations

from typing import Callable, Dict, Iterable, Optional

from .models import AgentConfig, AgentRunner


class AgentRegistry:
    """Small registry for function-style agent plugins."""

    def __init__(self) -> None:
        self._agents: Dict[str, AgentConfig] = {}

    def register(
        self,
        id: str,
        name: str,
        role: str,
        icon: str = "A",
        runner: Optional[AgentRunner] = None,
    ):
        def decorator(fn: AgentRunner) -> AgentConfig:
            agent = AgentConfig(id=id, name=name, role=role, icon=icon, runner=fn)
            self.add(agent)
            return agent

        if runner is not None:
            return decorator(runner)
        return decorator

    def add(self, agent: AgentConfig) -> AgentConfig:
        if agent.id in self._agents:
            raise ValueError("Agent id already registered: %s" % agent.id)
        self._agents[agent.id] = agent
        return agent

    def get(self, agent_id: str) -> Optional[AgentConfig]:
        return self._agents.get(agent_id)

    def list(self) -> Iterable[AgentConfig]:
        return list(self._agents.values())


def register_agent(
    id: str,
    name: str,
    role: str,
    icon: str = "A",
    runner: Optional[AgentRunner] = None,
):
    """Create an AgentConfig from a plain function.

    Can be used directly:

        agent = register_agent("writer", "Writer", "Writes reports", runner=fn)

    Or as a decorator:

        @register_agent("writer", "Writer", "Writes reports")
        def writer(ctx): ...
    """

    def decorator(fn: AgentRunner) -> AgentConfig:
        return AgentConfig(id=id, name=name, role=role, icon=icon, runner=fn)

    if runner is not None:
        return decorator(runner)
    return decorator
