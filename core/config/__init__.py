"""Configuration module for CecioClaw."""
from .template_transfer import smart_merge, is_placeholder
from .validate_config import validate_config, run_validation, inject_semantic_docs
from .read_config import ConfigStore, get_store, reset_store, expand_env_vars, load_dotenv_if_present
from .config_backup import (
    save_backup,
    save_invalid_snapshot,
    restore_latest_backup,
    get_latest_backup,
    generate_backup_from_template,
)

__all__ = [
    "ConfigStore",
    "get_store",
    "reset_store",
    "expand_env_vars",
    "load_dotenv_if_present",
    "smart_merge",
    "is_placeholder",
    "validate_config",
    "run_validation",
    "inject_semantic_docs",
    "save_backup",
    "save_invalid_snapshot",
    "restore_latest_backup",
    "get_latest_backup",
    "generate_backup_from_template",
]
