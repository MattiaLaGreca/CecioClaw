"""ChiediOracoloTool implementation for fast bot-to-bot cloud inference."""

import json
import logging
import os
import shlex
from typing import Dict, Any, Union, List, Optional
import httpx

from core.dispatcher.base_tool import BaseTool, ToolResult
from core.common import normalize_tool_arguments

logger = logging.getLogger("cecioclaw.tools.chiedi_oracolo")

ORACLE_SYSTEM_PROMPT = """Sei un oracolo logico e analitico per un assistente AI locale.
I tuoi compiti: sintesi concisa, estrazione dati, calcoli e validazione tecnica.

REGOLE RIGIDE:
1. NON salutare, NON usare preamboli né conclusioni di cortesia.
2. Rispondi con la massima densità informativa e la minima verbosità.
3. Se l'utente richiede JSON o dati strutturati, rispondi ESCLUSIVAMENTE con il blocco JSON valido, senza testo all'esterno.
4. Se i dati forniti sono insufficienti o la domanda è ambigua, restituisci solo: "INSUFFICIENT_DATA: <motivo in 1 riga>".
5. Non superare i 300 token a meno che non sia esplicitamente richiesto dal task."""


class ChiediOracoloTool(BaseTool):
    """Tool for invoking a high-speed cloud oracle for complex reasoning with rigid timeout."""

    name = "chiedi_oracolo"
    alias = "oracolo"
    aliases = ["oracolo", "oracle", "fast_oracle"]
    description = (
        "Interpella un oracolo cloud rapido (Google Gemini Flash Lite) per compiti analitici, "
        "estrazioni dati complesse, calcoli matematici o validazioni logiche con timeout rigido (12s)."
    )
    parameters = {
        "type": "object",
        "properties": {
            "domanda": {
                "type": "string",
                "description": "La domanda, richiesta analitica o testo con istruzioni da sottoporre all'oracolo."
            },
            "formato": {
                "type": "string",
                "enum": ["testo", "json", "codice"],
                "description": "Formato di output desiderato (default: 'testo').",
                "default": "testo"
            },
            "max_tokens": {
                "type": "integer",
                "description": "Numero massimo di token per la risposta dell'oracolo (default: 300, max: 2048).",
                "default": 300
            }
        },
        "required": ["domanda"]
    }

    def __init__(self, timeout_seconds: float = 12.0) -> None:
        super().__init__()
        self.timeout_seconds = timeout_seconds
        logger.debug("ChiediOracoloTool initialized (timeout=%.1fs)", timeout_seconds)

    def parse_cli_args(self, raw_args: Union[str, list, dict]) -> Dict[str, Any]:
        """Convert raw textual or tokenized CLI arguments into structured parameters."""
        if isinstance(raw_args, dict):
            return raw_args

        if isinstance(raw_args, list):
            text = " ".join(str(x) for x in raw_args).strip()
            return {"domanda": text}

        if isinstance(raw_args, str):
            text = raw_args.strip()
            # Se inizia con /oracolo o /chiedi_oracolo
            tokens = text.split(maxsplit=1)
            if tokens and tokens[0].lower().startswith(("/chiedi_oracolo", "/oracolo")):
                text = tokens[1] if len(tokens) > 1 else ""
            return {"domanda": text}

        return {}

    def _get_cloud_provider_config(self) -> Optional[Dict[str, Any]]:
        """Recupera la configurazione del provider cloud Google/Gemini dal ConfigStore."""
        try:
            from core.config import get_store
            store = get_store()
            providers = store.get("providers", {})
            # Cerca prioritariamente Google
            if "Google" in providers:
                cfg = dict(providers["Google"])
                cfg["name"] = "Google"
                return cfg
            # Altrimenti primo provider con api_key
            for name, p_cfg in providers.items():
                if isinstance(p_cfg, dict) and p_cfg.get("api_key"):
                    res = dict(p_cfg)
                    res["name"] = name
                    return res
        except Exception as e:
            logger.warning("Impossibile recuperare configurazione provider da ConfigStore: %s", e)
        return None

    async def execute(self, args: Dict[str, Any], agent_name: str = "default") -> ToolResult:
        """Esegue l'interrogazione rapida bot-to-bot verso il provider cloud."""
        norm_args = normalize_tool_arguments(args)
        domanda = str(norm_args.get("domanda") or norm_args.get("query") or norm_args.get("prompt") or "").strip()
        if not domanda:
            return ToolResult(
                success=False,
                output="❌ Specificare il parametro obbligatorio 'domanda' per l'oracolo.",
                error="MissingArgument"
            )

        formato = str(norm_args.get("formato", "testo")).strip().lower()
        max_tokens = int(norm_args.get("max_tokens", 300))
        max_tokens = max(10, min(max_tokens, 2048))

        user_content = domanda
        if formato == "json":
            user_content += "\n\n[FORMATO RICHIESTO: Rispondi ESCLUSIVAMENTE con un oggetto o array JSON valido, senza markdown né testo aggiuntivo]."
        elif formato == "codice":
            user_content += "\n\n[FORMATO RICHIESTO: Rispondi con il solo blocco di codice sorgente pulito]."

        p_cfg = self._get_cloud_provider_config()
        if not p_cfg:
            return ToolResult(
                success=False,
                output="❌ Nessun provider cloud configurato per l'oracolo (verificare 'providers.Google' in config.yaml).",
                error="ProviderNotFound"
            )

        base_url = str(p_cfg.get("base_url", "")).strip().rstrip("/")
        if not base_url.endswith("/chat/completions"):
            endpoint = f"{base_url}/chat/completions"
        else:
            endpoint = base_url

        api_key = str(p_cfg.get("api_key") or os.environ.get("GEMINI_API_KEY", "")).strip()

        # Risolvi identificatore modello
        models = p_cfg.get("models", {})
        model_id = "gemini-3.1-flash-lite-preview"
        if isinstance(models, dict):
            for m_key, m_info in models.items():
                if isinstance(m_info, dict) and m_info.get("id"):
                    model_id = m_info["id"]
                    break

        headers = {
            "Content-Type": "application/json",
        }
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"

        payload = {
            "model": model_id,
            "messages": [
                {"role": "system", "content": ORACLE_SYSTEM_PROMPT},
                {"role": "user", "content": user_content}
            ],
            "temperature": 0.2,
            "max_tokens": max_tokens,
            "stream": False
        }

        logger.info("[ChiediOracolo] Interrogazione oracolo model=%s (timeout=%.1fs)", model_id, self.timeout_seconds)

        try:
            async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                resp = await client.post(endpoint, json=payload, headers=headers)
                if resp.status_code != 200:
                    err_msg = f"HTTP {resp.status_code}: {resp.text[:300]}"
                    logger.warning("[ChiediOracolo] Errore risposta cloud: %s", err_msg)
                    return ToolResult(
                        success=False,
                        output=f"❌ Errore oracolo cloud ({resp.status_code}). Procedi con le tue risorse locali.",
                        error=err_msg
                    )

                data = resp.json()
                choices = data.get("choices", [])
                if not choices:
                    return ToolResult(
                        success=False,
                        output="❌ L'oracolo non ha restituito alcuna scelta valida.",
                        error="EmptyChoices"
                    )

                reply = choices[0].get("message", {}).get("content", "").strip()
                return ToolResult(
                    success=True,
                    output=reply,
                    data={"model": model_id, "tokens": data.get("usage", {})}
                )

        except httpx.TimeoutException as e:
            logger.warning("[ChiediOracolo] Timeout superato (%.1fs): %s", self.timeout_seconds, e)
            return ToolResult(
                success=False,
                output=f"❌ L'oracolo cloud non ha risposto entro il tempo limite (timeout {int(self.timeout_seconds)}s). Procedi con le tue risorse locali.",
                error="OracleTimeout"
            )
        except Exception as e:
            logger.error("[ChiediOracolo] Eccezione non gestita: %s", e)
            return ToolResult(
                success=False,
                output=f"❌ Errore durante l'interrogazione dell'oracolo: {e}. Procedi con le tue risorse locali.",
                error=str(e)
            )
