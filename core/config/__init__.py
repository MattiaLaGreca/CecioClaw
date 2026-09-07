"""Configuration module for CecioClaw."""
from .template_transfer import smart_merge, is_placeholder
from .validate_config import validate_config, run_validation
from .read_config import ConfigStore, get_store, reset_store
from .config_backup import save_backup, restore_latest_backup, get_latest_backup, generate_backup_from_template

__all__ = [
    "ConfigStore",
    "get_store",
    "reset_store",
    "smart_merge",
    "is_placeholder",
    "validate_config",
    "run_validation",
    "save_backup",
    "restore_latest_backup",
    "get_latest_backup",
    "generate_backup_from_template",
]
