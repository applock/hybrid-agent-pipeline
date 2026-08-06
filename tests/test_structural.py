"""
Phase 4: Structural regression tests.

Verifies the graph wiring, AgentRegistry, and import resolution
work correctly after the Phase 3.1/3.5 cutover.

Run with: .venv/bin/python -m pytest tests/test_structural.py -v
"""
import importlib


def _ensure_agents_registered():
    """Force re-registration of all agents (handles case where another test cleared the registry)."""
    from src.core.registry import AgentRegistry
    # If registry was cleared by another test, re-import to trigger decorators
    if not AgentRegistry.has("input_router"):
        import src.agents
        importlib.reload(src.agents)


def test_agent_registry_has_expected_agents():
    """All migrated agents (17 registrations including checkstyle variants) are registered."""
    _ensure_agents_registered()
    from src.core.registry import AgentRegistry

    registered = AgentRegistry.list_all()
    expected = {
        "input_router",
        "requirements_approval",
        "planning_approval",
        "checkstyle_after_code",
        "checkstyle_after_tests",
        "checkstyle_after_review",
        "overseer",
        "coverage_checker",
        "final_gate",
        "code_reviewer",
        "review_implementer",
        "jira_parser",
        "plain_text_input",
        "test_agent",
        "feasibility_scanner",
        "task_planner",
        "code_worker",
        "file_handler",
    }
    assert expected == set(registered), f"Missing: {expected - set(registered)}, Extra: {set(registered) - expected}"


def test_graph_builds_successfully():
    """graph.yaml compiles into a LangGraph StateGraph with all expected nodes."""
    import asyncio
    from src.core.graph_loader import build_graph
    import src.agents  # noqa: F401

    g = asyncio.run(build_graph())
    nodes = set(g.get_graph().nodes.keys()) - {"__start__", "__end__"}

    expected_nodes = {
        "input_router", "jira_parser", "plain_text_input",
        "requirements_approval", "feasibility_scanner", "task_planner",
        "planning_approval", "start_workers", "code_worker",
        "file_handler",
        "checkstyle_after_code", "test_agent", "checkstyle_after_tests",
        "overseer", "coverage_checker", "code_reviewer",
        "review_implementer", "checkstyle_after_review", "final_gate",
    }
    assert expected_nodes == nodes, f"Missing: {expected_nodes - nodes}, Extra: {nodes - expected_nodes}"


def test_registry_agents_resolve_via_execute():
    """Each registered agent can be instantiated and has an execute() method."""
    _ensure_agents_registered()
    from src.core.registry import AgentRegistry

    for name in AgentRegistry.list_all():
        instance = AgentRegistry.get_instance(name)
        assert hasattr(instance, "execute"), f"{name} missing execute()"
        assert callable(instance.execute), f"{name}.execute is not callable"


def test_fallback_agents_have_run_function():
    """All agents resolve via src.agents dotpath and expose a run() function."""
    import importlib

    agent_modules = [
        "src.agents.ingestion.jira_parser",
        "src.agents.ingestion.plain_text_input",
        "src.agents.planning.feasibility_scanner",
        "src.agents.planning.task_planner",
        "src.agents.execution.code_worker",
        "src.agents.execution.file_handler",
        "src.agents.audit.code_reviewer",
        "src.agents.execution.review_implementer",
        "src.agents.execution.test_agent",
    ]
    for dotpath in agent_modules:
        module = importlib.import_module(dotpath)
        assert hasattr(module, "run"), f"{dotpath} missing run()"
        assert callable(module.run), f"{dotpath}.run is not callable"


def test_routing_functions_accessible():
    """All routing/decide functions referenced in graph.yaml are importable."""
    import importlib

    routers = [
        ("src.agents.ingestion.input_router", "decide"),
        ("src.agents.planning.requirements_approval", "decide"),
        ("src.agents.planning.planning_approval", "decide"),
        ("src.agents.planning.task_planner", "route_task_planner_context"),
        ("src.agents.planning.task_planner", "route_to_workers"),
        ("src.agents.planning.task_planner", "route_to_test_agents"),
        ("src.agents.execution.file_handler", "decide"),
        ("src.agents.execution.checkstyle_checker", "decide_after_tests"),
        ("src.agents.execution.checkstyle_checker", "decide_after_review"),
        ("src.agents.audit.overseer", "decide"),
        ("src.agents.audit.coverage_checker", "decide"),
        ("src.agents.audit.final_gate", "decide"),
    ]
    for module_path, attr_name in routers:
        module = importlib.import_module(module_path)
        assert hasattr(module, attr_name), f"{module_path}.{attr_name} not found"
        assert callable(getattr(module, attr_name)), f"{module_path}.{attr_name} not callable"
