"""Configuration module for CecioClaw."""

from .template_transfer import sync_config, smart_merge, is_placeholder
from .validate_config import validate_config, run_validation
from .adapter import ConfigStoreAdapter

__all__ = [
    "ConfigStoreAdapter",
    "sync_config",
    "smart_merge",
    "is_placeholder",
    "validate_config",
    "run_validation",
]
