"""Web search tool implementation with enhanced content fetching."""

import logging
import shlex
from typing import Dict, Any, Union, List
# pyrefly: ignore [missing-import]
from ddgs import DDGS

from core.dispatcher.base_tool import BaseTool, ToolResult
from .fetcher import get_web_fetcher

logger = logging.getLogger("cecioclaw.tools.web_search")


class WebSearchTool(BaseTool):
    """Web search tool for querying information from DuckDuckGo with optional page fetching."""

    name = "web_search"
    alias = "search"
    aliases = ["search", "duckduckgo", "cerca_web"]
    description = (
        "Cerca informazioni sul web tramite DuckDuckGo. "
        "Supporta il recupero di snippet sintetici o l'estrazione completa del contenuto testuale delle pagine."
    )
    parameters = {
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": "La query di ricerca su DuckDuckGo."
            },
            "fetch_content": {
                "type": "boolean",
                "description": "Se True, scarica ed estrae il testo principale delle prime pagine trovate (default: False)."
            },
            "max_results": {
                "type": "integer",
                "description": "Numero massimo di risultati da recuperare (da 1 a 10, default: 5)."
            }
        },
        "required": ["query"]
    }

    def __init__(self):
        super().__init__()
        self.fetcher = get_web_fetcher()
        logger.debug("WebSearchTool initialized")

    def parse_cli_args(self, raw_args: Union[str, list, dict]) -> Dict[str, Any]:
        """Convert raw textual or tokenized CLI arguments into structured dictionary.
        
        Supports CLI flags:
          --fetch / -f : Abilita fetch_content
          --max-results <N> / -n <N> : Imposta max_results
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

        fetch_content = False
        max_results = 5
        has_custom_max = False
        query_parts = []

        i = 0
        while i < len(tokens):
            tok = tokens[i]
            if tok in ("--fetch", "-f"):
                fetch_content = True
                i += 1
            elif tok in ("--max-results", "-n", "--max_results") and i + 1 < len(tokens):
                try:
                    max_results = int(tokens[i + 1])
                    has_custom_max = True
                except ValueError:
                    pass
                i += 2
            elif tok.startswith("--max-results="):
                try:
                    max_results = int(tok.split("=", 1)[1])
                    has_custom_max = True
                except ValueError:
                    pass
                i += 1
            else:
                query_parts.append(tok)
                i += 1

        query = " ".join(query_parts).strip()
        result: Dict[str, Any] = {"query": query}
        if fetch_content:
            result["fetch_content"] = True
        if has_custom_max:
            result["max_results"] = max_results
        return result

    async def execute(self, args: Dict[str, Any], agent_name: str = "default") -> Union[ToolResult, str]:
        """Execute web search and optionally fetch web page content.

        Args:
            args: Dictionary containing query, fetch_content, and max_results.
            agent_name: Name of the agent executing the tool. Defaults to "default".

        Returns:
            ToolResult containing formatted search results or error.
        """
        if not isinstance(args, dict):
            args = self.parse_cli_args(args)

        query = str(args.get("query", "")).strip()
        if not query:
            return ToolResult(success=False, output="⚠️ Inserisci una query di ricerca da eseguire.", error="Missing query")

        fetch_content = bool(args.get("fetch_content", False))
        try:
            max_results = int(args.get("max_results", 5))
        except (ValueError, TypeError):
            max_results = 5
        max_results = max(1, min(10, max_results))

        logger.info(
            f"Web search executed by {agent_name} for query: '{query}' "
            f"(fetch_content={fetch_content}, max_results={max_results})"
        )

        try:
            results = []
            with DDGS() as ddgs:
                for r in ddgs.text(query, max_results=max_results):
                    results.append(r)

            if not results:
                return ToolResult(success=True, output=f"Nessun risultato trovato per '{query}'.", data={"results": []})

            if not fetch_content:
                formatted = f"Risultati di ricerca per '{query}':\n\n"
                for i, res in enumerate(results, 1):
                    title = res.get("title", "Senza titolo")
                    href = res.get("href", "")
                    body = res.get("body", "")
                    formatted += f"{i}. {title}\n   Link: {href}\n   Snippet: {body}\n\n"
                return ToolResult(success=True, output=formatted.strip())

            # If fetch_content is True, fetch page text for top results (up to 3 to avoid context saturation)
            num_to_fetch = min(len(results), 3)
            formatted = f"Risultati di ricerca con estrazione contenuti per '{query}':\n\n"

            for i, res in enumerate(results[:num_to_fetch], 1):
                title = res.get("title", "Senza titolo")
                href = res.get("href", "")
                body = res.get("body", "")
                formatted += f"### {i}. {title}\n- **Link**: {href}\n- **Snippet**: {body}\n\n"

                if href:
                    content = await self.fetcher.fetch_page(href, max_chars=3000)
                    formatted += f"**Contenuto Estratto:**\n```\n{content}\n```\n\n"
                else:
                    formatted += "*Nessun link disponibile per l'estrazione.*\n\n"

            # If there are additional results beyond top 3, append their snippets
            if len(results) > num_to_fetch:
                formatted += "---\n**Altri risultati (solo snippet):**\n\n"
                for i, res in enumerate(results[num_to_fetch:], num_to_fetch + 1):
                    title = res.get("title", "Senza titolo")
                    href = res.get("href", "")
                    body = res.get("body", "")
                    formatted += f"{i}. {title}\n   Link: {href}\n   Snippet: {body}\n\n"

            return ToolResult(success=True, output=formatted.strip())

        except Exception as e:
            logger.error(f"Web search error: {e}", exc_info=True)
            return ToolResult(success=False, output=f"⚠️ Ricerca web fallita: {e}", error=str(e))
