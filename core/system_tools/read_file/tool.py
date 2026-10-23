"""Read File Tool for CecioClaw.

Sandboxed reading of text files within authorized agent working and shared directories,
featuring line numbering (L<N>: ...), offset/limit pagination, and SecurityGuard enforcement.
"""

from __future__ import annotations

import logging
import shlex
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from core.common import Paths
from core.common.async_io import safe_read_text
from core.common.exceptions import SecurityAccessDeniedError
from core.common.path_resolver import SecurityGuard, _get_agent_allowed_dirs
from core.dispatcher.base_tool import BaseTool, ToolResult

logger = logging.getLogger("cecioclaw.tools.read_file")

TOP_LEVEL_DIRS = {"agents", "core", "docs", "logs", "main_workspace", "sessions", "test", "tools"}


def _resolve_safe_path(path: Union[str, Path], agent_name: str) -> Path:
    """Risolve e valida il percorso garantendo la protezione sandbox tramite Paths.assert_safe."""
    raw_str = str(path or "").strip()
    if not raw_str or raw_str in (".", "./"):
        allowed = _get_agent_allowed_dirs(agent_name) if agent_name else []
        base = allowed[0] if allowed else Paths.root
        return Paths.assert_safe(base, agent_name=agent_name)

    # 1. Verifica sicurezza rispetto a ROOT
    is_safe, resolved, err_msg = SecurityGuard.check_safety(raw_str, agent_name=agent_name)
    if is_safe and resolved:
        return resolved

    # Se bloccato per pattern riservato o percorso esterno alla root, fallisce subito
    if err_msg and ("riservato e protetto" in err_msg or "esterno alla root" in err_msg):
        raise SecurityAccessDeniedError(err_msg)

    # Se il percorso punta esplicitamente a una cartella top-level (es. agents/AltroAgente) o è assoluto
    parts = Path(raw_str).parts
    if Path(raw_str).is_absolute() or (parts and parts[0].lower() in TOP_LEVEL_DIRS):
        raise SecurityAccessDeniedError(err_msg or f"Accesso negato per il percorso '{raw_str}'.")

    # 2. Se percorso relativo semplice, prova rispetto a working_dir dell'agente
    if agent_name:
        allowed = _get_agent_allowed_dirs(agent_name)
        if allowed:
            agent_base = allowed[0]
            return Paths.assert_safe(raw_str, base=agent_base, agent_name=agent_name)

    # Fallback su assert_safe
    return Paths.assert_safe(raw_str, agent_name=agent_name)


class ReadFileTool(BaseTool):
    """Tool per la lettura protetta e paginata di file di testo all'interno della sandbox."""

    name = "read_file"
    description = (
        "Legge il contenuto testuale di un file all'interno della sandbox consentita per l'agente. "
        "Supporta la paginazione delle righe (offset e limit) con numerazione progressiva (L<N>: ...)."
    )

    parameters: Dict[str, Any] = {
        "type": "object",
        "properties": {
            "path": {
                "type": "string",
                "description": "Percorso del file da leggere all'interno della sandbox (es. 'notes.md', 'main_workspace/data/report.txt')."
            },
            "offset": {
                "type": "integer",
                "description": "Numero della prima riga da leggere (1-based, default: 1).",
                "default": 1
            },
            "limit": {
                "type": "integer",
                "description": "Numero massimo di righe da leggere (default: 200, max: 1000).",
                "default": 200
            }
        },
        "required": ["path"]
    }

    def parse_cli_args(self, raw_args: Union[str, list, dict]) -> Dict[str, Any]:
        """Converte argomenti CLI o testuali nel dizionario compatibile con i parametri del tool.

        Supporta:
          /read_file notes.md
          /read_file "main_workspace/data/log.txt" --offset 50 --limit 100
          /read_file notes.md -o 1 -l 20
        """
        if isinstance(raw_args, dict):
            path = str(raw_args.get("path", "")).strip()
            offset = raw_args.get("offset", 1)
            limit = raw_args.get("limit", 200)
            try:
                offset = int(offset)
            except (ValueError, TypeError):
                offset = 1
            try:
                limit = int(limit)
            except (ValueError, TypeError):
                limit = 200
            return {"path": path, "offset": offset, "limit": limit}

        if isinstance(raw_args, list):
            tokens = [str(x) for x in raw_args]
        elif isinstance(raw_args, str):
            try:
                tokens = shlex.split(raw_args)
            except ValueError:
                tokens = raw_args.split()
        else:
            tokens = [str(raw_args)]

        offset = 1
        limit = 200
        positional: List[str] = []
        i = 0
        while i < len(tokens):
            tok = tokens[i]
            if tok in ("--offset", "-o") and i + 1 < len(tokens):
                try:
                    offset = int(tokens[i + 1])
                    i += 2
                    continue
                except ValueError:
                    pass
            elif tok.startswith("--offset="):
                try:
                    offset = int(tok.split("=", 1)[1])
                    i += 1
                    continue
                except ValueError:
                    pass
            elif tok in ("--limit", "-l", "-n") and i + 1 < len(tokens):
                try:
                    limit = int(tokens[i + 1])
                    i += 2
                    continue
                except ValueError:
                    pass
            elif tok.startswith("--limit="):
                try:
                    limit = int(tok.split("=", 1)[1])
                    i += 1
                    continue
                except ValueError:
                    pass
            positional.append(tok)
            i += 1

        path_str = " ".join(positional).strip()
        if (path_str.startswith('"') and path_str.endswith('"')) or (
            path_str.startswith("'") and path_str.endswith("'")
        ):
            path_str = path_str[1:-1].strip()

        return {"path": path_str, "offset": offset, "limit": limit}

    async def execute(self, args: Dict[str, Any], agent_name: str = "default") -> Union[ToolResult, str]:
        """Esegue la lettura controllata del file con verifica sandbox.

        Args:
            args: Argomenti strutturati contenenti 'path', e opzionali 'offset', 'limit'.
            agent_name: Nome dell'agente chiamante. Defaults to "default".

        Returns:
            ToolResult contenente il testo o messaggio di errore.
        """
        path = str(args.get("path", "")).strip()
        if not path:
            return ToolResult(success=False, output="❌ Specificare il percorso del file da leggere ('path').", error="Missing path")

        raw_offset = args.get("offset", 1)
        raw_limit = args.get("limit", 200)

        try:
            offset = max(1, int(raw_offset))
        except (ValueError, TypeError):
            offset = 1

        try:
            limit = max(1, min(1000, int(raw_limit)))
        except (ValueError, TypeError):
            limit = 200

        # Verifica di sicurezza Sandbox
        try:
            target_path = _resolve_safe_path(path, agent_name)
        except SecurityAccessDeniedError as e:
            return ToolResult(success=False, output=f"❌ {e}", error=str(e))

        if not target_path.exists():
            return ToolResult(success=False, output=f"❌ File non trovato: '{path}'.", error="File not found")

        if target_path.is_dir():
            err = f"Il percorso '{path}' è una cartella, non un file. Usa 'list_directory' per esplorarla."
            return ToolResult(success=False, output=f"❌ {err}", error=err)

        try:
            content = await safe_read_text(target_path, encoding="utf-8")
        except UnicodeDecodeError:
            err = f"Impossibile leggere '{path}' come testo (possibile file binario)."
            return ToolResult(success=False, output=f"❌ {err}", error=err)
        except Exception as e:
            err = f"Errore durante la lettura di '{path}': {e}"
            return ToolResult(success=False, output=f"❌ {err}", error=str(e))

        lines = content.splitlines()
        total_lines = len(lines)

        if total_lines == 0:
            return ToolResult(success=True, output=f"ℹ️ Il file '{path}' è vuoto (0 righe).")

        if offset > total_lines:
            return ToolResult(
                success=True,
                output=f"⚠️ Offset {offset} oltre la fine del file '{path}' (totale righe: {total_lines})."
            )

        start_idx = offset - 1
        end_idx = min(total_lines, start_idx + limit)

        formatted_lines = [f"L{idx + 1}: {lines[idx]}" for idx in range(start_idx, end_idx)]
        output = [
            f"📄 File: '{path}' (righe {offset}-{end_idx} di {total_lines}):\n",
            "\n".join(formatted_lines)
        ]

        if end_idx < total_lines:
            output.append(f"\n[... Altre {total_lines - end_idx} righe disponibili. Usa offset={end_idx + 1} per continuare ...]")

        return ToolResult(success=True, output="".join(output))
