"""Command routing for CecioEngine."""

import logging
from pathlib import Path
from typing import Any

logger = logging.getLogger("cecioclaw.engine.commands")


class CommandRouter:
    """Routes global commands (/agent, /new-session, /status) and direct tool calls."""

    def __init__(self, engine):
        """
        Args:
            engine: Reference to the CecioEngine instance (for accessing current_agent, etc.)
        """
        self._engine = engine

    async def route(self, raw_text: str, dispatcher, memory_mgr) -> bool:
        """Attempt to handle the input as a command. Returns True if handled.
        
        Args:
            raw_text: Raw user input
            dispatcher: ToolDispatcher instance
            memory_mgr: MemoryManager instance
            
        Returns:
            True if a command was matched and handled, False otherwise
        """
        if not raw_text.startswith("/"):
            return False

        parts = raw_text.split(None, 1)
        cmd = parts[0][1:]  # Remove leading /
        args = parts[1].strip() if len(parts) > 1 else ""

        handler_method = getattr(self, f"_cmd_{cmd}", None)
        if handler_method:
            await handler_method(args, dispatcher, memory_mgr)
            return True

        # Not a known command — let caller handle it
        return False

    async def _cmd_agent(self, args: str, dispatcher, memory_mgr) -> None:
        """Handle /agent <name>."""
        if not args:
            print("❌ Usage: /agent <agent_name>")
            return
        self._engine.current_agent = args.strip()
        logger.info(f"Agent focus set to: {self._engine.current_agent}")
        print(f"🎯 Focus on agent: {self._engine.current_agent}")

    async def _cmd_new_session(self, args: str, dispatcher, memory_mgr) -> None:
        """Handle /new-session."""
        await self._auto_roll(dispatcher, memory_mgr)

    async def _cmd_status(self, args: str, dispatcher, memory_mgr) -> None:
        """Handle /status."""
        stats = self._engine._get_context_size_info()
        print(f"📊 Agent: {self._engine.current_agent} | Session: {self._engine.session_id}")
        limit_chars = self._engine.config.get_int("context_max_chars", default=65536)
        print(
            f"   Context: {stats['chars']}/{limit_chars} chars, "
            f"~{stats['tokens']} tokens, {stats['messages']} messages"
        )

    async def _cmd_help(self, args: str, dispatcher, memory_mgr) -> None:
        """Handle /help — show available commands."""
        print("Available commands:")
        print("  /agent <name>     Switch active agent")
        print("  /new-session      Start a new session (summarizes current)")
        print("  /status           Show context statistics")
        print("  /help             Show this help message")

    async def _auto_roll(self, dispatcher, memory_mgr) -> None:
        """Roll the current session and start a new one."""
        try:
            logger.info(f"Rolling session {self._engine.session_id}")

            summary_result = await dispatcher.execute_tool(
                {"name": "_summarize_session", "arguments": {}},
                self._engine.current_agent,
            )

            memory_mgr.append_to_memory(
                self._engine.current_agent,
                f"## Session {self._engine.session_id}\n{summary_result}",
                section="Sessioni Chiuse (non promosse)",
            )

            # Reset context
            self._engine.context_window = []
            import time
            self._engine.session_id = str(int(time.time()))

            logger.info(f"New session started: {self._engine.session_id}")
            print(f"✅ Session rolled. New ID: {self._engine.session_id}")

        except Exception as e:
            logger.error(f"Session rollover failed: {e}")
            raise  # Let the engine handle re-raising
