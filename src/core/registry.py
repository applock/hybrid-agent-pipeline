"""
Agent and Tool registries.

Maps string identifiers (used in graph.yaml) to concrete implementations.
Supports dynamic registration via decorators:

    @register_agent("code_worker")
    class CodeWorkerAgent(AbstractAgent):
        ...

Registries fail loudly via RegistryError if graph.yaml references an
identifier with no registered implementation.
"""
from __future__ import annotations

import logging
from typing import Any, Callable, Dict, Optional, Type

from src.core.exceptions import RegistryError

logger = logging.getLogger(__name__)


class AgentRegistry:
    """Registry mapping agent names to their class implementations."""

    _agents: Dict[str, Type[Any]] = {}

    @classmethod
    def register(cls, name: str) -> Callable:
        """Decorator to register an agent class by name."""

        def decorator(agent_cls: Type[Any]) -> Type[Any]:
            if name in cls._agents:
                logger.warning(
                    f"Agent '{name}' already registered — overwriting "
                    f"({cls._agents[name].__name__} → {agent_cls.__name__})"
                )
            cls._agents[name] = agent_cls
            logger.debug(f"Registered agent: {name} → {agent_cls.__name__}")
            return agent_cls

        return decorator

    @classmethod
    def get(cls, name: str) -> Type[Any]:
        """Get an agent class by name. Raises RegistryError if not found."""
        if name not in cls._agents:
            available = sorted(cls._agents.keys())
            raise RegistryError(
                identifier=name,
                registry_type="agent",
            )
        return cls._agents[name]

    @classmethod
    def get_instance(cls, name: str, **kwargs) -> Any:
        """Get an instantiated agent by name."""
        agent_cls = cls.get(name)
        return agent_cls(**kwargs)

    @classmethod
    def has(cls, name: str) -> bool:
        """Check if an agent is registered."""
        return name in cls._agents

    @classmethod
    def list_all(cls) -> list[str]:
        """List all registered agent names."""
        return sorted(cls._agents.keys())

    @classmethod
    def clear(cls) -> None:
        """Clear all registrations (for testing)."""
        cls._agents.clear()


class ToolRegistry:
    """Registry mapping tool names to their class implementations."""

    _tools: Dict[str, Type[Any]] = {}

    @classmethod
    def register(cls, name: str) -> Callable:
        """Decorator to register a tool class by name."""

        def decorator(tool_cls: Type[Any]) -> Type[Any]:
            if name in cls._tools:
                logger.warning(
                    f"Tool '{name}' already registered — overwriting "
                    f"({cls._tools[name].__name__} → {tool_cls.__name__})"
                )
            cls._tools[name] = tool_cls
            logger.debug(f"Registered tool: {name} → {tool_cls.__name__}")
            return tool_cls

        return decorator

    @classmethod
    def get(cls, name: str) -> Type[Any]:
        """Get a tool class by name. Raises RegistryError if not found."""
        if name not in cls._tools:
            raise RegistryError(
                identifier=name,
                registry_type="tool",
            )
        return cls._tools[name]

    @classmethod
    def get_instance(cls, name: str, **kwargs) -> Any:
        """Get an instantiated tool by name."""
        tool_cls = cls.get(name)
        return tool_cls(**kwargs)

    @classmethod
    def has(cls, name: str) -> bool:
        """Check if a tool is registered."""
        return name in cls._tools

    @classmethod
    def list_all(cls) -> list[str]:
        """List all registered tool names."""
        return sorted(cls._tools.keys())

    @classmethod
    def clear(cls) -> None:
        """Clear all registrations (for testing)."""
        cls._tools.clear()


# ── Convenience decorators ────────────────────────────────────────────────────


def register_agent(name: str) -> Callable:
    """Decorator shortcut for AgentRegistry.register(name)."""
    return AgentRegistry.register(name)


def register_tool(name: str) -> Callable:
    """Decorator shortcut for ToolRegistry.register(name)."""
    return ToolRegistry.register(name)