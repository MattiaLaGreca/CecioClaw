"""Type normalization for CecioClaw configuration.

Handles flat schema structure (no nested config section in agents).
Updates shared_working_dirs to be a list if needed.
"""

import logging

logger = logging.getLogger(__name__)


def normalize(data: dict) -> None:
    """Ensure types are consistent across the config data (mutates in place).
    
    Handles flat schema structure where agent fields are directly under agent,
    not nested in a 'config' section. Normalizes shared_working_dirs to list.
    """
    logger.debug("Avvio normalizzazione config.")

    agents = data.get("agents", {})

    if not isinstance(agents, dict):
        logger.debug("Normalizzazione saltata: 'agents' non è un dizionario.")
        return

    for agent_name, agent_cfg in agents.items():
        if not isinstance(agent_cfg, dict):
            logger.debug(
                "Normalizzazione saltata per agent '%s': configurazione non dict.",
                agent_name,
            )
            continue

        # Handle both flat schema (shared_working_dirs) and legacy nested config
        shared_dirs = None
        
        # Flat schema: shared_working_dirs directly under agent
        if "shared_working_dirs" in agent_cfg:
            dirs = agent_cfg["shared_working_dirs"]
            logger.debug(
                "Normalizzazione agents.%s.shared_working_dirs (flat). Valore originale: %r",
                agent_name,
                dirs,
            )
            
            if isinstance(dirs, str):
                agent_cfg["shared_working_dirs"] = [dirs]
            elif dirs is None:
                agent_cfg["shared_working_dirs"] = []
            elif not isinstance(dirs, list):
                logger.warning(
                    "Normalizzazione agents.%s.shared_working_dirs: tipo non valido %s -> []. Valore originale: %r",
                    agent_name,
                    type(dirs).__name__,
                    dirs,
                )
                agent_cfg["shared_working_dirs"] = []
        
        # Legacy nested config (keep for backward compat)
        elif "config" in agent_cfg and isinstance(agent_cfg.get("config"), dict):
            config_section = agent_cfg["config"]
            shared_dirs = config_section.get("shared_directories")

            if isinstance(shared_dirs, str):
                logger.debug(
                    "Normalizzazione agents.%s.config.shared_directories: str -> list. Valore originale: %r",
                    agent_name,
                    shared_dirs,
                )
                config_section["shared_directories"] = [shared_dirs]

            elif shared_dirs is None:
                logger.debug(
                    "Normalizzazione agents.%s.config.shared_directories: None/mancante -> []",
                    agent_name,
                )
                config_section["shared_directories"] = []

            elif not isinstance(shared_dirs, list):
                logger.warning(
                    "Normalizzazione agents.%s.config.shared_directories: tipo non valido %s -> []. Valore originale: %r",
                    agent_name,
                    type(shared_dirs).__name__,
                    shared_dirs,
                )
                config_section["shared_directories"] = []

    logger.debug("Normalizzazione config completata.")
