"""Concurrency control and queue management per agent for CecioClaw."""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from typing import Dict, Optional

logger = logging.getLogger("cecioclaw.engine.concurrency")


class AgentConcurrencyQueue:
    """Manages FIFO serialization of concurrent turns per agent_name.
    
    Ensures that concurrent turns targeting the same agent are cleanly serialized
    to protect engine state, session files, and working directory integrity,
    while allowing distinct agents to execute in parallel.
    """

    _locks: Dict[str, asyncio.Lock] = {}
    _master_lock: Optional[asyncio.Lock] = None

    @classmethod
    def _normalize_agent_name(cls, agent_name: str) -> str:
        norm = str(agent_name or "default").strip()
        if norm.startswith("sub_"):
            parts = norm.split("_")
            if len(parts) >= 3:
                norm = "_".join(parts[1:-1])
            elif len(parts) == 2:
                norm = parts[1]
        return norm

    @classmethod
    def _get_master_lock(cls) -> asyncio.Lock:
        if cls._master_lock is None:
            cls._master_lock = asyncio.Lock()
        return cls._master_lock

    @classmethod
    def get_lock(cls, agent_name: str) -> asyncio.Lock:
        """Return the asyncio.Lock for the specified agent."""
        norm = cls._normalize_agent_name(agent_name)
        if norm not in cls._locks:
            cls._locks[norm] = asyncio.Lock()
        return cls._locks[norm]

    @classmethod
    @asynccontextmanager
    async def acquire(cls, agent_name: str):
        """Async context manager acquiring the execution lock for an agent."""
        norm = cls._normalize_agent_name(agent_name)
        master = cls._get_master_lock()
        async with master:
            if norm not in cls._locks:
                cls._locks[norm] = asyncio.Lock()
            agent_lock = cls._locks[norm]

        logger.debug("Waiting for concurrency lock for agent '%s'", norm)
        async with agent_lock:
            logger.debug("Acquired concurrency lock for agent '%s'", norm)
            try:
                yield
            finally:
                logger.debug("Released concurrency lock for agent '%s'", norm)

    @classmethod
    def reset(cls) -> None:
        """Reset lock registry (primarily for test tearDown)."""
        cls._locks.clear()
        cls._master_lock = None
