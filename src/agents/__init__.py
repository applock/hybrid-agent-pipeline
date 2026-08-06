"""
Agent package — imports all migrated agents to trigger @register_agent decorators.

When `import src.agents` is called (e.g., at server startup), all agents
registered here become available in AgentRegistry for graph_loader.py to resolve.
"""

# Import all migrated agents to trigger their @register_agent decorators
from src.agents.ingestion.input_router import InputRouterAgent
from src.agents.planning.requirements_approval import RequirementsApprovalAgent
from src.agents.planning.planning_approval import PlanningApprovalAgent
from src.agents.execution.checkstyle_checker import CheckstyleCheckerAgent
from src.agents.audit.overseer import OverseerAgent
from src.agents.audit.coverage_checker import CoverageCheckerAgent
from src.agents.audit.final_gate import FinalGateAgent
from src.agents.audit.code_reviewer import CodeReviewerAgent
from src.agents.execution.review_implementer import ReviewImplementerAgent
from src.agents.ingestion.jira_parser import JiraParserAgent
from src.agents.ingestion.plain_text_input import PlainTextInputAgent
from src.agents.execution.test_agent import TestRunnerAgent
from src.agents.planning.feasibility_scanner import FeasibilityScannerAgent
from src.agents.planning.task_planner import TaskPlannerAgent
from src.agents.execution.code_worker import CodeWorkerAgent
from src.agents.execution.file_handler import FileHandlerAgent

__all__ = [
    "InputRouterAgent",
    "RequirementsApprovalAgent",
    "PlanningApprovalAgent",
    "CheckstyleCheckerAgent",
    "OverseerAgent",
    "CoverageCheckerAgent",
    "FinalGateAgent",
    "CodeReviewerAgent",
    "ReviewImplementerAgent",
    "JiraParserAgent",
    "PlainTextInputAgent",
    "TestRunnerAgent",
    "FeasibilityScannerAgent",
    "TaskPlannerAgent",
    "CodeWorkerAgent",
    "FileHandlerAgent",
]
