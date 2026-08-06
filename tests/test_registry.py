"""Tests for the Agent and Tool registries."""
import pytest
from src.core.registry import AgentRegistry, ToolRegistry, register_agent, register_tool
from src.core.exceptions import RegistryError


class TestAgentRegistry:
    def setup_method(self):
        self._saved_agents = dict(AgentRegistry._agents)
        AgentRegistry.clear()

    def teardown_method(self):
        AgentRegistry._agents.clear()
        AgentRegistry._agents.update(self._saved_agents)

    def test_register_and_get(self):
        @register_agent("test_agent")
        class TestAgent:
            name = "test_agent"

        assert AgentRegistry.has("test_agent")
        assert AgentRegistry.get("test_agent") is TestAgent

    def test_get_nonexistent_raises(self):
        with pytest.raises(RegistryError) as exc_info:
            AgentRegistry.get("nonexistent")
        assert "nonexistent" in str(exc_info.value)
        assert "agent" in str(exc_info.value).lower()

    def test_list_all(self):
        @register_agent("alpha")
        class A:
            pass

        @register_agent("beta")
        class B:
            pass

        assert AgentRegistry.list_all() == ["alpha", "beta"]

    def test_overwrite_warning(self):
        @register_agent("dup")
        class First:
            pass

        @register_agent("dup")
        class Second:
            pass

        assert AgentRegistry.get("dup") is Second


class TestToolRegistry:
    def setup_method(self):
        self._saved_tools = dict(ToolRegistry._tools)
        ToolRegistry.clear()

    def teardown_method(self):
        ToolRegistry._tools.clear()
        ToolRegistry._tools.update(self._saved_tools)

    def test_register_and_get(self):
        @register_tool("build_tools")
        class BuildTools:
            name = "build_tools"

        assert ToolRegistry.has("build_tools")
        assert ToolRegistry.get("build_tools") is BuildTools

    def test_get_nonexistent_raises(self):
        with pytest.raises(RegistryError):
            ToolRegistry.get("missing_tool")