"""Web search tool implementation."""

from typing import List, Dict, Any
from logging import getLogger
# pyrefly: ignore [missing-import]
from ddgs import DDGS

logger = getLogger("cecioclaw.tools.web_search")


class WebSearchTool:
    """Web search tool for querying information from DuckDuckGo."""
    
    expects_dict = True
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
        logger.debug("WebSearchTool initialized")
    
    async def execute(self, args: Any, agent: str) -> str:
        """
        Execute web search.
        
        Args:
            args: Dictionary containing the query, or list of strings from CLI
            agent: Agent executing the tool
            
        Returns:
            Search results
        """
        if isinstance(args, list):
            query = " ".join(str(x) for x in args).strip()
        elif isinstance(args, dict):
            query = args.get("query", "").strip()
        else:
            query = str(args).strip()
            
        if not query:
             return "⚠️ Please provide a query to search for."

        logger.info(f"Web search executed by {agent} for query: '{query}'")
        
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
