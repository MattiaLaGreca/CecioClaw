"""Web search tool implementation."""

from typing import Dict, Any, Union
from logging import getLogger
# pyrefly: ignore [missing-import]
from ddgs import DDGS

from core.dispatcher.base_tool import BaseTool

logger = getLogger("cecioclaw.tools.web_search")


class WebSearchTool(BaseTool):
    """Web search tool for querying information from DuckDuckGo."""
    
    name = "web_search"
    description = "Web search tool for querying information from DuckDuckGo."
    parameters = {
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": "The search query."
            }
        },
        "required": ["query"]
    }
    
    def __init__(self):
        """Initialize web search tool."""
        super().__init__()
        logger.debug("WebSearchTool initialized")
    
    def parse_cli_args(self, raw_args: Union[str, list, dict]) -> Dict[str, Any]:
        """Convert raw textual or tokenized CLI arguments into {'query': ...} dict."""
        if isinstance(raw_args, dict):
            return raw_args
        if isinstance(raw_args, list):
            query = " ".join(str(x) for x in raw_args).strip()
        elif isinstance(raw_args, str):
            query = raw_args.strip()
        else:
            query = str(raw_args).strip()
        return {"query": query}
    
    async def execute(self, args: Dict[str, Any], agent_name: str) -> str:
        """Execute web search.
        
        Args:
            args: Dictionary containing the query
            agent_name: Agent executing the tool
            
        Returns:
            Search results formatted string
        """
        if not isinstance(args, dict):
            args = self.parse_cli_args(args)
            
        query = args.get("query", "").strip()
        if not query:
            return "⚠️ Please provide a query to search for."

        logger.info(f"Web search executed by {agent_name} for query: '{query}'")
        
        try:
            results = []
            with DDGS() as ddgs:
                for r in ddgs.text(query, max_results=5):
                    results.append(r)
            
            if not results:
                return f"No results found for '{query}'."
                
            formatted = f"Search results for '{query}':\n\n"
            for i, res in enumerate(results, 1):
                title = res.get('title', 'No title')
                href = res.get('href', '')
                body = res.get('body', '')
                formatted += f"{i}. {title}\n   Link: {href}\n   Snippet: {body}\n\n"
                
            return formatted.strip()
            
        except Exception as e:
            logger.error(f"Web search error: {e}")
            return f"⚠️ Web search failed: {e}"
