"""Backup manager per config.yaml.

Salva backup con timestamp di config.yaml, gestisce snapshot invalidi
con report di diagnostica e permette il ripristino dell'ultimo backup valido.
"""

from __future__ import annotations

import shutil
import logging
from datetime import datetime
from pathlib import Path
from typing import Optional, Tuple

logger = logging.getLogger("cecioclaw.config.backup")

# Numero massimo di backup da mantenere
MAX_BACKUPS = 20


def _get_backup_dir(config_path: str | Path) -> Path:
    """Restituisce la directory dei backup, creandola se non esiste.
    
    I backup vengono salvati in .backups/config/ nella stessa directory
    del file di configurazione.
    """
    config_dir = Path(config_path).resolve().parent
    backup_dir = config_dir / ".backups" / "config"
    backup_dir.mkdir(parents=True, exist_ok=True)
    return backup_dir


def _get_invalid_backup_dir(config_path: str | Path) -> Path:
    """Restituisce la directory per gli snapshot invalidi (.backups/config/invalid/)."""
    config_dir = Path(config_path).resolve().parent
    invalid_dir = config_dir / ".backups" / "config" / "invalid"
    invalid_dir.mkdir(parents=True, exist_ok=True)
    return invalid_dir


def _list_backups(config_path: str | Path) -> list[Path]:
    """Lista i file di backup validi ordinati per nome (più recente ultimo)."""
    backup_dir = _get_backup_dir(config_path)
    if not backup_dir.exists():
        return []
    return sorted(backup_dir.glob("config_*.yaml"))


def _prune_old_backups(config_path: str | Path) -> None:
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


def _prune_old_invalid_snapshots(config_path: str | Path) -> None:
    """Elimina gli snapshot invalidi più vecchi se si supera MAX_BACKUPS."""
    invalid_dir = _get_invalid_backup_dir(config_path)
    if not invalid_dir.exists():
        return

    yaml_files = sorted(invalid_dir.glob("config_invalid_*.yaml"))
    excess = len(yaml_files) - MAX_BACKUPS
    if excess <= 0:
        return

    to_delete = yaml_files[:excess]
    for old_yaml in to_delete:
        try:
            old_yaml.unlink(missing_ok=True)
            log_file = old_yaml.with_suffix(".log")
            if log_file.exists():
                log_file.unlink(missing_ok=True)
            logger.info("Snapshot invalido eliminato (quota raggiunta): %s", old_yaml)
        except Exception as e:
            logger.error("Errore durante l'eliminazione dello snapshot invalido %s: %s", old_yaml, e)


def save_backup(config_path: str | Path) -> Path:
    """Salva un backup valido di config.yaml con timestamp.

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


def save_invalid_snapshot(
    config_path: str | Path,
    errors: list[str],
) -> Tuple[Path, Path]:
    """Salva uno snapshot di config.yaml non valido e il relativo log di errori.

    Posizione: .backups/config/invalid/
    File generati:
      - config_invalid_YYYYMMDD_HHMMSS.yaml
      - config_invalid_YYYYMMDD_HHMMSS.log

    Restituisce (path_yaml_invalido, path_log_errori).
    """
    config_path = Path(config_path)
    invalid_dir = _get_invalid_backup_dir(config_path)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")

    yaml_dest = invalid_dir / f"config_invalid_{timestamp}.yaml"
    log_dest = invalid_dir / f"config_invalid_{timestamp}.log"

    # Salva copia del file di configurazione invalido
    if config_path.exists():
        try:
            shutil.copy2(config_path, yaml_dest)
        except Exception as e:
            logger.error("Errore nel copiare config invalido: %s", e)
            yaml_dest.write_text(f"# Errore lettura config originale: {e}\n", encoding="utf-8")
    else:
        yaml_dest.write_text("# File di configurazione inesistente al momento del controllo\n", encoding="utf-8")

    # Scrive il log dettagliato degli errori
    log_content = [
        "=" * 80,
        "CecioClaw — Report Configurazione Invalida",
        "=" * 80,
        f"Data/Ora:     {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        f"File config:  {config_path.resolve()}",
        f"Copia errata: {yaml_dest.resolve()}",
        f"Errori rilevati ({len(errors)}):",
        "-" * 80,
    ]
    for idx, err in enumerate(errors, 1):
        log_content.append(f"  {idx}. {err}")
    log_content.append("=" * 80 + "\n")

    log_dest.write_text("\n".join(log_content), encoding="utf-8")
    logger.warning("Snapshot invalido salvato: %s | Log: %s", yaml_dest, log_dest)

    # Pruna snapshot invalidi vecchi
    _prune_old_invalid_snapshots(config_path)

    return yaml_dest, log_dest


def get_latest_backup(config_path: str | Path) -> Optional[Path]:
    """Restituisce il path dell'ultimo backup valido, o None se non esiste."""
    backups = _list_backups(config_path)
    if backups:
        return backups[-1]  # più recente (ordinato per nome)
    return None


def restore_latest_backup(config_path: str | Path) -> bool:
    """Ripristina l'ultimo backup valido sovrascrivendo config.yaml.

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
