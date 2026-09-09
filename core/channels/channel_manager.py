"""Channel manager coordinating multiple communication channels."""

import asyncio
import logging
from typing import Dict, List, Optional

from core.channels.base_channel import BaseChannel

logger = logging.getLogger(__name__)


class ChannelManager:
    """Manages registration, lifecycle and reload notifications for communication channels."""

    def __init__(self, channels: Optional[List[BaseChannel]] = None):
        self._channels: Dict[str, BaseChannel] = {}
        self._is_running = False
        if channels:
            for ch in channels:
                self.register_channel(ch)

    def register_channel(self, channel: BaseChannel) -> None:
        """Register a channel instance."""
        if not isinstance(channel, BaseChannel):
            raise TypeError(f"Channel must be an instance of BaseChannel, got {type(channel)}")
        self._channels[channel.name] = channel
        logger.debug("Registered channel: %s", channel.name)

    def get_channel(self, name: str) -> Optional[BaseChannel]:
        """Retrieve a registered channel by name."""
        return self._channels.get(name)

    @property
    def channels(self) -> List[BaseChannel]:
        """Return list of all registered channels."""
        return list(self._channels.values())

    @property
    def is_running(self) -> bool:
        """Return True if manager is running and at least one channel is active."""
        return self._is_running and any(ch.is_running for ch in self._channels.values())

    async def start_all(self) -> None:
        """
        Start all registered channels concurrently.
        If any channel raises an exception during start, gracefully stop running channels.
        """
        if not self._channels:
            logger.warning("ChannelManager: No channels registered to start")
            return

        self._is_running = True
        logger.info("Starting %d channel(s): %s", len(self._channels), list(self._channels.keys()))

        try:
            # Gather concurrent startup across all channels
            await asyncio.gather(*(channel.start() for channel in self._channels.values()))
        except Exception as e:
            logger.error("ChannelManager start_all failed: %s", e)
            await self.stop_all()
            raise

    async def stop_all(self) -> None:
        """
        Stop all registered channels in an orderly and synchronized manner.
        Releases all resources even if individual channels encounter errors.
        """
        self._is_running = False
        logger.info("Stopping all channels...")

        for name, channel in self._channels.items():
            if channel.is_running:
                try:
                    logger.debug("Stopping channel: %s", name)
                    await channel.stop()
                    logger.debug("Channel %s stopped", name)
                except Exception as e:
                    logger.error("Error stopping channel %s: %s", name, e)

        logger.info("All channels stopped")

    async def on_config_reload(self) -> None:
        """Forward configuration reload event to all registered channels."""
        logger.info("Propagating config reload to all channels...")
        for name, channel in self._channels.items():
            try:
                await channel.on_config_reload()
            except Exception as e:
                logger.error("Error propagating config reload to channel %s: %s", name, e)
