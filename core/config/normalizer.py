"""Type normalization for CecioClaw configuration."""

import logging

logger = logging.getLogger(__name__)


def normalize(data: dict) -> None:
    """Ensure types are consistent across the config data (mutates in place).

    Currently handles: shared_directories can be str or list, normalizes to list.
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

        config_section = agent_cfg.get("config", {})

        if not isinstance(config_section, dict):
            logger.debug(
                "Normalizzazione saltata per agent '%s': config non dict.",
                agent_name,
            )
            continue

        dirs = config_section.get("shared_directories")

        if isinstance(dirs, str):
            logger.debug(
                "Normalizzazione agents.%s.config.shared_directories: str -> list. Valore originale: %r",
                agent_name,
                dirs,
            )
            config_section["shared_directories"] = [dirs]

        elif dirs is None:
            logger.debug(
                "Normalizzazione agents.%s.config.shared_directories: None/mancante -> []",
                agent_name,
            )
            config_section["shared_directories"] = []

        elif not isinstance(dirs, list):
            logger.warning(
                "Normalizzazione agents.%s.config.shared_directories: tipo non valido %s -> []. Valore originale: %r",
                agent_name,
                type(dirs).__name__,
                dirs,
            )
            config_section["shared_directories"] = []

    logger.debug("Normalizzazione config completata.")
