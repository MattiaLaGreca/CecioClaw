"""Custom exceptions for CecioClaw system."""


class CecioException(Exception):
    """Base exception for all CecioClaw errors."""
    pass


class ConfigError(CecioException):
    """Configuration file or validation error."""
    pass


class EngineError(CecioException):
    """Core engine processing error."""
    pass


class ToolExecutionError(CecioException):
    """Tool execution or dispatch error."""
    pass


class MemoryError(CecioException):
    """Memory management or persistence error."""
    pass


class SessionError(CecioException):
    """Session management error."""
    pass


class ValidationError(CecioException):
    """Input or data validation error."""
    pass


class LMStudioError(CecioException):
    """LM Studio API communication error."""
    pass
