"""Custom exceptions for CecioClaw system."""

from __future__ import annotations

from pathlib import Path
from typing import Union


class CecioException(Exception):
    """Base exception for all CecioClaw errors."""
    pass


# ── Gerarchia Fondamentale: Fatal vs Recoverable vs Gate ─────────────────────────

class FatalEngineError(CecioException):
    """Errore irreversibile o fatale a livello di sistema/engine.

    Richiede interruzione del turno, alert sul canale di debug e arresto controllato.
    """
    pass


class RecoverableToolError(CecioException):
    """Errore recuperabile generato durante l'esecuzione o dispatch di un tool.

    Non abbatte il processo né il turno dell'agente: il messaggio di errore viene
    restituito nel contesto ReAct all'LLM affinché possa correggere l'input
    o adottare una strategia alternativa.
    """
    pass


class SecurityGateRequired(CecioException):
    """Segnala che un'azione o un accesso a file richiede un gate di approvazione utente.

    Blocca l'esecuzione del tool in attesa di conferma umana o scatto del timeout.
    """

    def __init__(self, message: str, path: str = "", timeout_seconds: int = 120):
        self.path = path
        self.timeout_seconds = timeout_seconds
        super().__init__(message)


class SecurityEscalationRequired(SecurityGateRequired):
    """Sollevata quando un'operazione su file richiede privilegi speciali o esce dalla sandbox.

    Eredita da SecurityGateRequired con timeout configurabile (default 120s da config.yaml).
    """

    def __init__(
        self,
        path: Union[str, Path],
        operation: str = "write",
        reason: str = "",
        timeout_seconds: int = 120,
    ):
        self.path = Path(path)
        self.operation = operation
        if timeout_seconds == 120:
            try:
                from core.config import get_store

                store = get_store()
                cfg_timeout = store.get_default("global.gate_timeout_seconds", default=120)
                if isinstance(cfg_timeout, (int, float)) and cfg_timeout > 0:
                    timeout_seconds = int(cfg_timeout)
            except Exception:
                pass
        self.timeout_seconds = timeout_seconds
        self.reason = reason or f"Richiesta di autorizzazione Gate per operazione '{operation}' su '{path}'"
        super().__init__(message=self.reason, path=str(path), timeout_seconds=timeout_seconds)
        self.path = Path(path)


# ── Eccezioni Specifiche di Configurazione e Validazione ─────────────────────────

class ConfigKeyError(KeyError, FatalEngineError):
    """Percorso non trovato nel config né nel template."""
    pass


class ConfigTypeMismatch(TypeError, FatalEngineError):
    """Il percorso esiste ma non è del tipo richiesto."""
    pass


class ValidationError(FatalEngineError):
    """Raised when configuration or domain input validation fails."""

    def __init__(self, message: str, field: str = None, severity: str = "error"):
        self.field = field
        self.severity = severity  # "error" or "warning"
        super().__init__(message)


# ── Eccezioni di Engine, Sessione e Inferenza ───────────────────────────────────

class EngineError(FatalEngineError):
    """Core engine processing error."""
    pass


class SessionError(FatalEngineError):
    """Session management or state error."""
    pass


class InferenceError(FatalEngineError):
    """Errore di comunicazione o inferenza con il provider LLM (offline, timeout, HTTP 5xx, ecc.)."""
    pass


class MemoryStoreError(FatalEngineError):
    """Memory management or persistence error.

    Sostituisce la vecchia MemoryError per evitare lo shadowing di builtins.MemoryError.
    """
    pass


class SecurityAccessDeniedError(FatalEngineError):
    """Violazione dei confini di sicurezza o accesso non autorizzato a percorsi protetti."""
    pass


# ── Eccezioni Recuperabili di Tool ──────────────────────────────────────────────

class ToolExecutionError(RecoverableToolError):
    """Tool execution or dispatch error."""
    pass


# ── Alias di Retrocompatibilità con Deprecazione ─────────────────────────────────

# Alias per il vecchio nome di InferenceError (non legarsi a un singolo fornitore)
LMStudioError = InferenceError

# Alias per il vecchio nome di MemoryStoreError (deprecato: evitare lo shadow di builtins.MemoryError)
MemoryError = MemoryStoreError
