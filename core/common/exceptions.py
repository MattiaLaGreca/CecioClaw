"""Custom exceptions for CecioClaw system."""


class CecioException(Exception):
    """Base exception for all CecioClaw errors."""
    pass


class ConfigError(CecioException):
    """Base exception for all configuration-related errors."""
    pass


class EngineError(CecioException):
    """Core engine processing error."""
    pass


class ToolExecutionError(CecioException):
    """Tool execution or dispatch error."""
    pass

class DefaultsLookupError(CecioException):
    """Raised when a default value cannot be resolved."""
    pass

class ValidationError(CecioException):
    """Raised when config validation fails with specific error details."""

    def __init__(self, message: str, field: str = None, severity: str = "error"):
        self.field = field
        self.severity = severity  # "error" or "warning"
        super().__init__(message)

class TemplateError(CecioException):
    """Raised when template parsing fails."""
    pass


class MemoryError(CecioException):
    """Memory management or persistence error."""
    pass


class SessionError(CecioException):
    """Session management error."""
    pass

class LMStudioError(CecioException):
    """LM Studio API communication error."""
    pass
