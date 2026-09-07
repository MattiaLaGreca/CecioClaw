"""Backup manager per config.yaml.

Salva backup con timestamp di config.yaml e permette il ripristino
dell'ultimo backup valido.
"""

from __future__ import annotations

import shutil
import logging
from datetime import datetime
from pathlib import Path
from typing import Optional

logger = logging.getLogger("cecioclaw.config.backup")

# Numero massimo di backup da mantenere
MAX_BACKUPS = 20


def _get_backup_dir(config_path: str | Path) -> Path:
    """Restituisce la directory dei backup, creandola se non esiste.
    
    I backup vengono salvati in .backups/config/ nella stessa directory
    del file di configurazione, in modo che i percorsi siano sempre corretti.
    """
    config_dir = Path(config_path).resolve().parent
    backup_dir = config_dir / ".backups" / "config"
    backup_dir.mkdir(parents=True, exist_ok=True)
    return backup_dir


def _list_backups(config_path: str | Path) -> list[Path]:
    """Lista i file di backup ordinati per nome (più recente ultimo)."""
    backup_dir = _get_backup_dir(config_path)
    if not backup_dir.exists():
        return []
    return sorted(backup_dir.glob("config_*.yaml"))


def _prune_old_backups(config_path: str | Path):
    """Elimina i backup più vecchi se si supera MAX_BACKUPS."""
    backups = _list_backups(config_path)
    excess = len(backups) - MAX_BACKUPS
    if excess <= 0:
        return

    to_delete = backups[:excess]
    for old_backup in to_delete:
        try:
            old_backup.unlink()
            logger.info("Backup eliminato (quota massima raggiunta): %s", old_backup)
        except Exception as e:
            logger.error("Errore durante l'eliminazione del backup %s: %s", old_backup, e)


def save_backup(config_path: str | Path) -> Path:
    """Salva un backup di config.yaml con timestamp.

    Restituisce il path del file di backup creato.
    Pruna automaticamente i backup più vecchi se si supera MAX_BACKUPS.
    """
    config_path = Path(config_path)
    if not config_path.exists():
        logger.warning("Nessun backup creato: config non trovato %s", config_path)
        return Path()

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_file = _get_backup_dir(config_path) / f"config_{timestamp}.yaml"

    shutil.copy2(config_path, backup_file)
    logger.info("Backup creato: %s <- %s", backup_file, config_path)

    # Pruna i backup vecchi se si supera il limite
    _prune_old_backups(config_path)

    return backup_file


def get_latest_backup(config_path: str | Path) -> Optional[Path]:
    """Restituisce il path dell'ultimo backup, o None se non esiste."""
    backups = _list_backups(config_path)
    if backups:
        return backups[-1]  # più recente (ordinato per nome)
    return None


def restore_latest_backup(config_path: str | Path) -> bool:
    """Ripristina l'ultimo backup sovrascrivendo config.yaml.

    Restituisce True se il ripristino è andato a buon fine, False altrimenti.
    """
    config_path = Path(config_path)
    latest = get_latest_backup(config_path)

    if not latest or not latest.exists():
        logger.error("Nessun backup disponibile per il ripristino")
        return False

    try:
        shutil.copy2(latest, config_path)
        logger.info("Backup ripristinato: %s -> %s", latest, config_path)
        return True
    except Exception as e:
        logger.error("Errore durante il ripristino del backup: %s", e)
        return False


def generate_backup_from_template(template_path: str | Path, config_path: str | Path) -> bool:
    """Genera un backup dal template quando non esiste alcun backup.

    Utile per il primo avvio o in caso di perdita dei backup.
    """
    template_path = Path(template_path)
    config_path = Path(config_path)

    if not template_path.exists():
        logger.warning("Template non trovato per generazione backup: %s", template_path)
        return False

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_file = _get_backup_dir(config_path) / f"config_{timestamp}.yaml"

    shutil.copy2(template_path, backup_file)
    logger.info("Backup generato dal template: %s <- %s", backup_file, template_path)

    # Rispetta anche la quota massima
    _prune_old_backups(config_path)

    return True
