"""Configuration-specific exceptions for CecioClaw."""


class ConfigError(Exception):
    """Configuration file or validation error."""

    def __init__(self, message: str = "Configuration error", details: dict | None = None):
        self.details = details or {}
        super().__init__(message)


class ValidationError(ConfigError):
    """Raised when config fails schema validation."""

    def __init__(self, message: str, errors: list[str] | None = None):
        self.errors: list[str] = errors or [message]
        super().__init__(message, {'errors': self.errors})


class BackupError(ConfigError):
    """Raised when backup operations fail."""

    def __init__(self, message: str = "Backup operation failed"):
        super().__init__(message)


class ConfigLoadError(ConfigError):
    """Raised when config file cannot be loaded."""

    def __init__(self, message: str = "Failed to load configuration", path=None):
        self.path = path
        super().__init__(message, {'path': str(path) if path else None})
