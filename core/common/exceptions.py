"""Custom exceptions for CecioClaw system."""


class CecioException(Exception):
    """Base exception for all CecioClaw errors."""
    pass


class ConfigKeyError(KeyError, CecioException):
    """Percorso non trovato nel config né nel template."""
    pass


class ConfigTypeMismatch(TypeError, CecioException):
    """Il percorso esiste ma non è del tipo richiesto."""
    pass



class EngineError(CecioException):
    """Core engine processing error."""
    pass


class ToolExecutionError(CecioException):
    """Tool execution or dispatch error."""
    pass


class ValidationError(CecioException):
    """Raised when config validation fails with specific error details."""

    def __init__(self, message: str, field: str = None, severity: str = "error"):
        self.field = field
        self.severity = severity  # "error" or "warning"
        super().__init__(message)



class MemoryError(CecioException):
    """Memory management or persistence error."""
    pass


class SessionError(CecioException):
    """Session management error."""
    pass

class LMStudioError(CecioException):
    """LM Studio API communication error."""
    pass


class SecurityAccessDeniedError(CecioException):
    """Violazione dei confini di sicurezza o accesso a percorsi riservati/vietati."""
    pass
