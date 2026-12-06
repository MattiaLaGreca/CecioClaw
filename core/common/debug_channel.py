"""DebugChannel — Livello 2 del sistema di logging di CecioClaw.

Canale universale di notifica e stato essenziale (semafori):
  🟡 Avvio turno
  🟢 Conclusione turno (con telemetria essenziale: durata, TTFT, tok/s, token)
  ⚠️ Alert critici (fallimento provider, crash gestito, storage offline)
  🛡️ Gate di autorizzazione (richiesta consenso utente, timeout)

Supporta 3 target configurabili:
  - "terminal" (o "cli"): stampa colorata/formattata su stderr/stdout
  - "telegram": inoltro tramite bot Telegram a una chat di debug dedicata
  - "file": append su file di log dedicato (es. logs/debug_channel.log)
"""

from __future__ import annotations

import asyncio
import logging
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Coroutine, Optional

from .paths import Paths


logger = logging.getLogger("cecioclaw.debug_channel")


class DebugChannel:
    """Gestore universale del canale di debug/servizio (Livello 2)."""

    def __init__(
        self,
        enabled: bool = True,
        target: str = "terminal",
        chat_id: Optional[str] = None,
        file_path: Optional[Path | str] = None,
    ) -> None:
        self.enabled = enabled
        self.target = (target or "terminal").lower().strip()
        self.chat_id = str(chat_id).strip() if chat_id else ""
        self.file_path = Path(file_path) if file_path else (Paths.logs / "debug_channel.log")
        self._telegram_sender: Optional[Callable[[str, Optional[str]], Coroutine[Any, Any, bool]]] = None
        self._file_lock = threading.Lock()

    def configure(
        self,
        enabled: Optional[bool] = None,
        target: Optional[str] = None,
        chat_id: Optional[str] = None,
        file_path: Optional[Path | str] = None,
    ) -> None:
        """Aggiorna la configurazione dinamica del canale."""
        if enabled is not None:
            self.enabled = bool(enabled)
        if target is not None:
            self.target = str(target).lower().strip()
        if chat_id is not None:
            self.chat_id = str(chat_id).strip()
        if file_path is not None:
            self.file_path = Path(file_path)

    def register_telegram_sender(
        self, sender: Callable[[str, Optional[str]], Coroutine[Any, Any, bool]]
    ) -> None:
        """Registra la funzione di invio asincrono Telegram (fornita dal canale Telegram)."""
        self._telegram_sender = sender

    # ── Formattazione Eventi Semaforo ──────────────────────────────────────────

    def format_turn_start(self, agent: str, query: Optional[str] = "") -> str:
        snippet = f': "{query[:60]}..."' if query and len(query) > 60 else (f': "{query}"' if query else "")
        return f"🟡 [{agent}] Inizio elaborazione{snippet}"

    def format_turn_complete(
        self,
        agent: str,
        duration_sec: Optional[float] = None,
        tokens: Optional[int] = None,
        tok_per_sec: Optional[float] = None,
        ttft_sec: Optional[float] = None,
    ) -> str:
        dur_str = f"{duration_sec:.2f}s" if duration_sec is not None else "0.00s"
        telemetry_parts = [dur_str]
        if ttft_sec is not None and ttft_sec > 0:
            telemetry_parts.append(f"TTFT {ttft_sec:.2f}s")
        if tok_per_sec is not None and tok_per_sec > 0:
            telemetry_parts.append(f"{tok_per_sec:.1f} tok/s")
        if tokens is not None and tokens > 0:
            telemetry_parts.append(f"{tokens} tok")
        details = " | ".join(telemetry_parts)
        return f"🟢 [{agent}] Turno completato ({details})"

    def format_alert(self, message: str, error: Optional[Exception] = None) -> str:
        try:
            err_msg = f" — {type(error).__name__}: {error}" if error else ""
        except Exception:
            err_msg = " — [Error formatting exception]"
        return f"⚠️ [ALERT] {message}{err_msg}"

    def format_gate(self, agent: str, path: str, timeout_seconds: int = 120) -> str:
        return f"🛡️ [{agent}] Richiesta approvazione percorso '{path}' (timeout {timeout_seconds}s)"

    # ── Dispatcher I/O Asincrono e Sincrono ────────────────────────────────────

    async def send(self, text: str) -> bool:
        """Invia un messaggio sul target configurato. Non solleva mai eccezioni."""
        if not self.enabled:
            return False

        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        formatted = f"[{ts}] {text}"

        try:
            if self.target == "telegram":
                if self._telegram_sender:
                    return await self._telegram_sender(formatted, self.chat_id)
                else:
                    # Fallback a terminale se Telegram non è ancora registrato
                    return self._write_terminal(formatted)

            elif self.target == "file":
                return self._write_file(formatted)

            else:  # "terminal" o fallback
                return self._write_terminal(formatted)

        except Exception as e:
            logger.debug("Failed sending debug notification: %s", e)
            return False

    def emit(self, text: str) -> None:
        """Versione sincrona o fire-and-forget di send."""
        if not self.enabled:
            return

        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        formatted = f"[{ts}] {text}"

        try:
            loop = None
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                pass

            if self.target == "telegram" and loop and loop.is_running() and self._telegram_sender:
                loop.create_task(self.send(text))
            elif self.target == "file":
                self._write_file(formatted)
            else:
                self._write_terminal(formatted)
        except Exception as e:
            logger.debug("Failed emitting debug notification: %s", e)

    # ── Metodi di Notifica di Alto Livello ──────────────────────────────────────

    async def turn_start(self, agent: str, query: Optional[str] = "") -> None:
        await self.send(self.format_turn_start(agent, query))

    async def turn_complete(
        self,
        agent: str,
        duration_sec: Optional[float] = None,
        tokens: Optional[int] = None,
        tok_per_sec: Optional[float] = None,
        ttft_sec: Optional[float] = None,
    ) -> None:
        await self.send(
            self.format_turn_complete(
                agent, duration_sec, tokens=tokens, tok_per_sec=tok_per_sec, ttft_sec=ttft_sec
            )
        )

    async def alert(self, message: str, error: Optional[Exception] = None) -> None:
        await self.send(self.format_alert(message, error))

    async def gate_triggered(self, agent: str, path: str, timeout_seconds: int = 120) -> None:
        await self.send(self.format_gate(agent, path, timeout_seconds))

    # ── Metodi Ausiliari Interni ───────────────────────────────────────────────

    def _write_terminal(self, text: str) -> bool:
        # Usa stderr per non inquinare l'output stdout della CLI interattiva (Livello 3)
        try:
            sys.stderr.write(text + "\n")
            sys.stderr.flush()
            return True
        except Exception as e:
            logger.debug("Failed writing to terminal: %s", e)
            return False

    def _write_file(self, text: str) -> bool:
        try:
            with self._file_lock:
                self.file_path.parent.mkdir(parents=True, exist_ok=True)
                with open(self.file_path, "a", encoding="utf-8", errors="replace") as f:
                    f.write(text + "\n")
            return True
        except Exception as e:
            logger.debug("Failed writing to debug file %s: %s", self.file_path, e)
            return False


# Singleton globale del canale di debug
_default_debug_channel = DebugChannel()


def get_debug_channel() -> DebugChannel:
    """Restituisce il singleton globale del canale di debug."""
    return _default_debug_channel


def reset_debug_channel() -> None:
    """Ripristina il singleton globale del canale di debug ai valori predefiniti."""
    global _default_debug_channel
    _default_debug_channel = DebugChannel()
    try:
        from .logger import LoggerManager
        LoggerManager._debug_channel = None
    except ImportError:
        pass
