"""
Custom exception hierarchy for the pipeline.

Provides granular error types so callers can catch at the right level
instead of bare `Exception`. All pipeline exceptions inherit from PipelineError.
"""


class PipelineError(Exception):
    """Root exception for all pipeline errors."""

    def __init__(self, message: str = "", agent: str = "", pipeline_id: str = ""):
        self.agent = agent
        self.pipeline_id = pipeline_id
        super().__init__(message)


class AgentError(PipelineError):
    """Agent execution failure — LLM call failed, parse error, etc."""

    pass


class ToolError(PipelineError):
    """Tool execution failure — subprocess crash, timeout, file not found."""

    def __init__(self, message: str = "", tool: str = "", **kwargs):
        self.tool = tool
        super().__init__(message, **kwargs)


class StateValidationError(PipelineError):
    """State field missing or has invalid type."""

    def __init__(self, field: str, expected: str = "", got: str = "", **kwargs):
        self.field = field
        self.expected = expected
        self.got = got
        msg = f"State validation failed: field '{field}'"
        if expected:
            msg += f" expected {expected}"
        if got:
            msg += f", got {got}"
        super().__init__(msg, **kwargs)


class RegistryError(PipelineError):
    """Unresolved agent/tool identifier — graph.yaml references something not registered."""

    def __init__(self, identifier: str, registry_type: str = "agent", **kwargs):
        self.identifier = identifier
        self.registry_type = registry_type
        msg = f"{registry_type.capitalize()} '{identifier}' not found in registry. "
        msg += "Ensure it is registered via @register_agent/@register_tool decorator."
        super().__init__(msg, **kwargs)


class ConfigError(PipelineError):
    """Configuration loading or validation failure."""

    pass


class CacheError(PipelineError):
    """Cache read/write failure — non-fatal, should be logged but not crash the pipeline."""

    pass