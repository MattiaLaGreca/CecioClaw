"""FetchWebPageTool implementation for direct single-page web fetching."""

import logging
import shlex
from typing import Dict, Any, Union, List

from core.dispatcher.base_tool import BaseTool, ToolResult
from tools.web_search.fetcher import get_web_fetcher

logger = logging.getLogger("cecioclaw.tools.fetch_web_page")


class FetchWebPageTool(BaseTool):
    """Tool for fetching and reading clean text content from a specific web page URL."""

    name = "fetch_web_page"
    alias = "read_web_page"
    aliases = ["read_web_page", "web_fetch"]
    description = (
        "Scarica ed estrae il contenuto testuale pulito di una pagina web specificata tramite URL (HTTP/HTTPS), "
        "con protezione anti-SSRF, eliminazione di markup superfluo e limite controllato sui caratteri."
    )
    parameters = {
        "type": "object",
        "properties": {
            "url": {
                "type": "string",
                "description": "L'URL HTTP/HTTPS della pagina web da scaricare e leggere."
            },
            "max_chars": {
                "type": "integer",
                "description": "Numero massimo di caratteri di testo da estrarre (default: 4000, max: 12000).",
                "default": 4000
            }
        },
        "required": ["url"]
    }

    def __init__(self):
        super().__init__()
        self.fetcher = get_web_fetcher()
        logger.debug("FetchWebPageTool initialized")

    def parse_cli_args(self, raw_args: Union[str, list, dict]) -> Dict[str, Any]:
        """Convert raw textual or tokenized CLI arguments into structured parameters.
        
        Usage:
          /fetch_web_page <url> [--max-chars <N>]
        """
        if isinstance(raw_args, dict):
            return raw_args

        tokens: List[str] = []
        if isinstance(raw_args, list):
            for item in raw_args:
                tokens.extend(shlex.split(str(item)) if isinstance(item, str) else [str(item)])
        elif isinstance(raw_args, str):
            try:
                tokens = shlex.split(raw_args.strip())
            except ValueError:
                tokens = raw_args.strip().split()
        else:
            tokens = str(raw_args).strip().split()

        url = ""
        max_chars = 4000
        has_custom_max = False

        i = 0
        while i < len(tokens):
            tok = tokens[i]
            if tok in ("--max-chars", "-c", "--max_chars") and i + 1 < len(tokens):
                try:
                    max_chars = int(tokens[i + 1])
                    has_custom_max = True
                except ValueError:
                    pass
                i += 2
            elif tok.startswith("--max-chars=") or tok.startswith("--max_chars="):
                try:
                    max_chars = int(tok.split("=", 1)[1])
                    has_custom_max = True
                except ValueError:
                    pass
                i += 1
            else:
                if not url:
                    url = tok
                i += 1

        result: Dict[str, Any] = {"url": url}
        if has_custom_max:
            result["max_chars"] = max_chars
        return result

    async def execute(self, args: Dict[str, Any], agent_name: str = "default") -> Union[ToolResult, str]:
        """Execute web page fetching.

        Args:
            args: Dictionary containing 'url' and optional 'max_chars'.
            agent_name: Name of the agent executing the tool. Defaults to "default".

        Returns:
            ToolResult with extracted text content from the target web page or error message.
        """
        if not isinstance(args, dict):
            args = self.parse_cli_args(args)

        url = str(args.get("url", "")).strip()
        if not url:
            return ToolResult(
                success=False,
                output="⚠️ Specificare un URL valido da visitare ed estrarre (es. 'https://example.com').",
                error="Missing or invalid URL"
            )

        try:
            max_chars = int(args.get("max_chars", 4000))
        except (ValueError, TypeError):
            max_chars = 4000
        max_chars = max(100, min(12000, max_chars))

        logger.info(f"FetchWebPage executed by {agent_name} for URL: {url} (max_chars={max_chars})")

        content = await self.fetcher.fetch_page(url, max_chars=max_chars)
        
        # If content starts with ⚠️, it's an error message returned by fetcher
        if content.startswith("⚠️"):
            return ToolResult(success=False, output=content, error=content)

        header = f"=== Contenuto Estratto da: {url} ===\n\n"
        return ToolResult(success=True, output=f"{header}{content}")
