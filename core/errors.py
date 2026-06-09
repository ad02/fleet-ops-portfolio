class ToolkitError(Exception):
    """Base exception for all the toolkit operations."""
    pass


class SkillNotFoundError(ToolkitError):
    """Raised when a skill is not found in the registry."""

    def __init__(self, name: str, available: list[str] | None = None):
        self.name = name
        self.available = available or []
        msg = f"Skill '{name}' not found."
        if self.available:
            msg += f" Available: {', '.join(self.available[:10])}"
        super().__init__(msg)


class ConfigError(ToolkitError):
    """Raised for configuration problems (missing env vars, bad config files)."""
    pass


class LLMError(ToolkitError):
    """Raised when Claude API calls fail after retries."""
    pass


class APIError(ToolkitError):
    """Raised when an external API call fails (Cloudflare, WP Engine, Monday, etc.)."""

    def __init__(self, service: str, status_code: int | None = None, message: str = ""):
        self.service = service
        self.status_code = status_code
        msg = f"{service} API error"
        if status_code:
            msg += f" ({status_code})"
        if message:
            msg += f": {message}"
        super().__init__(msg)


class AgentError(ToolkitError):
    """Raised when an agent encounters an unrecoverable problem."""
    pass


class PipelineError(ToolkitError):
    """Raised when a pipeline step fails and cannot continue."""
    pass
