"""Custom exceptions for CecioClaw configuration system."""


class ConfigError(Exception):
    """Base exception for all configuration-related errors."""
    pass


class ValidationError(ConfigError):
    """Raised when config validation fails with specific error details."""

    def __init__(self, message: str, field: str = None, severity: str = "error"):
        self.field = field
        self.severity = severity  # "error" or "warning"
        super().__init__(message)


class TemplateError(ConfigError):
    """Raised when template parsing fails."""
    pass


class DefaultsLookupError(ConfigError):
    """Raised when a default value cannot be resolved."""
    pass