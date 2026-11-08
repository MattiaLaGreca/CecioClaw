"""Write File Tool for CecioClaw.

Sandboxed creation and modification of files within authorized agent directories,
featuring overwrite, append, surgical line replacement (replace_lines), automatic
parent directory creation, and SecurityGuard enforcement.
"""

from __future__ import annotations

import logging
import shlex
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from core.common import Paths
from core.common.async_io import atomic_write_text, safe_read_text
from core.common.exceptions import SecurityAccessDeniedError
from core.dispatcher.base_tool import BaseTool, ToolResult
from core.security import SecurityGuard, SecurityService, SecurityEscalationRequired

logger = logging.getLogger("cecioclaw.tools.write_file")


class WriteFileTool(BaseTool):
    """Tool per la scrittura, accodamento e modifica mirata di file all'interno della sandbox."""

    name = "write_file"
    description = (
        "Crea o modifica un file all'interno della sandbox consentita per l'agente. "
        "Supporta sovrascrittura ('overwrite'), accodamento ('append') o sostituzione chirurgica "
        "di intervalli di righe ('replace_lines'). Crea automaticamente le cartelle genitrici."
    )

    parameters: Dict[str, Any] = {
        "type": "object",
        "properties": {
            "path": {
                "type": "string",
                "description": "Percorso del file da creare o modificare all'interno della sandbox (es. 'notes.md', 'main_workspace/data/report.txt')."
            },
            "content": {
                "type": "string",
                "description": "Contenuto testuale da scrivere nel file."
            },
            "mode": {
                "type": "string",
                "enum": ["overwrite", "append", "replace_lines"],
                "description": "Modalità di scrittura: 'overwrite' (default, sovrascrive interamente), 'append' (accoda in coda), 'replace_lines' (sostituisce righe specifiche).",
                "default": "overwrite"
            },
            "start_line": {
                "type": "integer",
                "description": "Riga iniziale (1-based inclusiva) per la modalità 'replace_lines' (default: 1).",
                "default": 1
            },
            "end_line": {
                "type": "integer",
                "description": "Riga finale (1-based inclusiva) per la modalità 'replace_lines'. Se omessa, coincide con start_line."
            }
        },
        "required": ["path", "content"]
    }

    def parse_cli_args(self, raw_args: Union[str, list, dict]) -> Dict[str, Any]:
        """Converte argomenti CLI o testuali nel dizionario compatibile con i parametri del tool.

        Supporta:
          /write_file notes.md "Nuovo promemoria"
          /write_file notes.md --append "Riga aggiuntiva"
          /write_file log.txt --mode append "Nuovo log"
          /write_file notes.md --mode replace_lines --start-line 2 --end-line 4 "Testo rimpiazzo"
        """
        if isinstance(raw_args, dict):
            return {
                "path": str(raw_args.get("path", "")).strip(),
                "content": str(raw_args.get("content", "")),
                "mode": str(raw_args.get("mode", "overwrite")).strip().lower(),
                "start_line": raw_args.get("start_line", 1),
                "end_line": raw_args.get("end_line")
            }

        if isinstance(raw_args, list):
            tokens = [str(x) for x in raw_args]
        elif isinstance(raw_args, str):
            try:
                tokens = shlex.split(raw_args)
            except ValueError:
                tokens = raw_args.split()
        else:
            tokens = [str(raw_args)]

        mode = "overwrite"
        start_line = 1
        end_line = None
        positional: List[str] = []
        i = 0

        while i < len(tokens):
            tok = tokens[i]
            if tok == "--append":
                mode = "append"
                i += 1
                continue
            elif tok == "--overwrite":
                mode = "overwrite"
                i += 1
                continue
            elif tok == "--replace-lines":
                mode = "replace_lines"
                i += 1
                continue
            elif tok in ("--mode", "-m") and i + 1 < len(tokens):
                mode = tokens[i + 1].strip().lower()
                i += 2
                continue
            elif tok.startswith("--mode="):
                mode = tok.split("=", 1)[1].strip().lower()
                i += 1
                continue
            elif tok == "--start-line" and i + 1 < len(tokens):
                try:
                    start_line = int(tokens[i + 1])
                except ValueError:
                    pass
                i += 2
                continue
            elif tok == "--end-line" and i + 1 < len(tokens):
                try:
                    end_line = int(tokens[i + 1])
                except ValueError:
                    pass
                i += 2
                continue
            positional.append(tok)
            i += 1

        path = positional[0] if positional else ""
        content = " ".join(positional[1:]) if len(positional) > 1 else ""

        # Rimuove apici esterni se presenti
        if (path.startswith('"') and path.endswith('"')) or (
            path.startswith("'") and path.endswith("'")
        ):
            path = path[1:-1].strip()

        result: Dict[str, Any] = {
            "path": path,
            "content": content,
            "mode": mode,
            "start_line": start_line
        }
        if end_line is not None:
            result["end_line"] = end_line
        return result

    async def execute(
        self,
        args: Dict[str, Any],
        agent_name: str = "default",
        execution_context: Optional[Any] = None,
    ) -> Union[ToolResult, str]:
        """Esegue la scrittura controllata del file con verifica sandbox e creazione cartelle.

        Args:
            args: Argomenti strutturati contenenti 'path', 'content', e opzionali 'mode', 'start_line', 'end_line', 'allow_escalation'.
            agent_name: Nome dell'agente chiamante. Defaults to "default".
            execution_context: Optional ToolExecutionContext carrying sandbox boundary.

        Returns:
            ToolResult con messaggio di conferma avvenuta scrittura o errore.
        """
        path = str(args.get("path", "")).strip()
        if not path:
            return ToolResult(success=False, output="❌ Specificare il percorso del file ('path').", error="Missing path")

        content = args.get("content")
        if content is None:
            return ToolResult(success=False, output="❌ Specificare il contenuto testuale da scrivere ('content').", error="Missing content")
        content_str = str(content)

        raw_mode = str(args.get("mode", "overwrite")).strip().lower()

        # Validazione di sicurezza Sandbox tramite SecurityService
        allow_escalation = bool(args.get("allow_escalation", False))
        ctx = execution_context or (args.get("_execution_context") if isinstance(args, dict) else None) or (args.get("execution_context") if isinstance(args, dict) else None)
        auth_res = SecurityService.resolve_and_authorize(
            path=path,
            agent_name=agent_name,
            operation="write",
            allow_escalation=allow_escalation,
            execution_context=ctx,
        )

        if not auth_res.is_authorized:
            if auth_res.error_type == "ImmutableSystemPrompt":
                return ToolResult(
                    success=False,
                    output=f"❌ {auth_res.error_message}",
                    error="SystemPromptImmutable",
                )
            if auth_res.escalation_eligible:
                if args.get("require_escalation"):
                    raise SecurityEscalationRequired(
                        path=auth_res.resolved_path or path,
                        operation="write",
                        reason=auth_res.error_message or "",
                    )
                return ToolResult(
                    success=False,
                    output=f"❌ {auth_res.error_message}",
                    error=auth_res.error_message,
                    data={
                        "escalation_required": True,
                        "path": str(auth_res.resolved_path),
                        "operation": "write",
                        "reason": auth_res.error_message,
                    },
                )
            return ToolResult(
                success=False,
                output=f"❌ {auth_res.error_message}",
                error=auth_res.error_message or "AccessDenied",
            )

        target_path = auth_res.resolved_path
        if target_path is None:
            return ToolResult(success=False, output=f"❌ Impossibile risolvere il percorso '{path}'.", error="InvalidPath")

        if target_path.exists() and target_path.is_dir():
            err = f"Il percorso '{path}' è una cartella esistente, non un file."
            return ToolResult(success=False, output=f"❌ {err}", error=err)

        # Creazione automatica directory genitrici
        try:
            target_path.parent.mkdir(parents=True, exist_ok=True)
        except Exception as e:
            err = f"Impossibile creare la cartella genitrice per '{path}': {e}"
            return ToolResult(success=False, output=f"❌ {err}", error=str(e))

        try:
            if raw_mode == "overwrite":
                await atomic_write_text(target_path, content_str, encoding="utf-8")
                line_count = len(content_str.splitlines()) if content_str else 0
                byte_count = len(content_str.encode("utf-8"))
                return ToolResult(
                    success=True,
                    output=f"✅ File '{path}' scritto con successo in modalità overwrite ({line_count} righe, {byte_count} byte)."
                )

            elif raw_mode == "append":
                if target_path.exists():
                    existing = await safe_read_text(target_path, encoding="utf-8")
                    sep = "\n" if existing and not existing.endswith("\n") else ""
                    new_text = existing + sep + content_str
                else:
                    new_text = content_str

                await atomic_write_text(target_path, new_text, encoding="utf-8")
                total_lines = len(new_text.splitlines()) if new_text else 0
                total_bytes = len(new_text.encode("utf-8"))
                return ToolResult(
                    success=True,
                    output=f"✅ Contenuto accodato con successo a '{path}' (totale {total_lines} righe, {total_bytes} byte)."
                )

            elif raw_mode == "replace_lines":
                raw_start = args.get("start_line", 1)
                try:
                    start_line = max(1, int(raw_start))
                except (ValueError, TypeError):
                    start_line = 1

                raw_end = args.get("end_line")
                try:
                    end_line = int(raw_end) if raw_end is not None else start_line
                except (ValueError, TypeError):
                    end_line = start_line

                if end_line < start_line:
                    end_line = start_line

                if not target_path.exists():
                    await atomic_write_text(target_path, content_str, encoding="utf-8")
                    total_lines = len(content_str.splitlines()) if content_str else 0
                    return ToolResult(
                        success=True,
                        output=f"✅ File '{path}' non esisteva, creato con successo (totale {total_lines} righe)."
                    )

                existing_text = await safe_read_text(target_path, encoding="utf-8")
                existing_lines = existing_text.splitlines()

                # Ricostruzione righe
                before = existing_lines[:start_line - 1]
                if len(before) < start_line - 1:
                    before.extend([""] * ((start_line - 1) - len(before)))

                replacement_lines = content_str.splitlines()
                after = existing_lines[end_line:] if end_line < len(existing_lines) else []

                merged_lines = before + replacement_lines + after
                merged_text = "\n".join(merged_lines)
                if merged_lines:
                    merged_text += "\n"

                await atomic_write_text(target_path, merged_text, encoding="utf-8")
                return ToolResult(
                    success=True,
                    output=f"✅ Righe {start_line}-{end_line} sostituite con successo in '{path}' (totale righe: {len(merged_lines)})."
                )

        except Exception as e:
            err = f"Errore durante la scrittura di '{path}': {e}"
            return ToolResult(success=False, output=f"❌ {err}", error=str(e))

        return ToolResult(success=True, output=f"✅ Operazione su '{path}' completata.")
