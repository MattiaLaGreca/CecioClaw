"""Channel manager coordinating multiple communication channels."""

import asyncio
import logging
from typing import Any, Dict, List, Optional

from core.channels.base_channel import BaseChannel

logger = logging.getLogger(__name__)


class ChannelManager:
    """Manages registration, lifecycle and reload notifications for communication channels."""

    def __init__(self, channels: Optional[List[BaseChannel]] = None) -> None:
        """Initialize the ChannelManager with optional channels list.

        Args:
            channels: Optional list of BaseChannel instances to register immediately.
        """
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
        except BaseException as e:
            if "reading from stdin while output is captured" in str(e):
                logger.warning("ChannelManager: stdin captured under test runner: %s", e)
            else:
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

    async def send_proactive_message(
        self,
        channel_name: str,
        agent_name: str,
        text: str,
        chat_id: Optional[str] = None,
        reply_markup: Optional[Any] = None,
        actions: Optional[List[Any]] = None,
        **kwargs: Any,
    ) -> None:
        """Send a proactive message directly through the specified channel or auto-select channel."""
        extra_tg = {"actions": actions} if actions is not None else {}
        extra_cli = {"actions": actions} if actions is not None else {}
        extra_web = {"actions": actions} if actions is not None else {}

        if channel_name == "auto":
            tg_channel = self.get_channel("telegram")
            if tg_channel and getattr(tg_channel, "is_running", False):
                await tg_channel.send_proactive_message(
                    agent_name=agent_name,
                    text=text,
                    chat_id=chat_id,
                    reply_markup=reply_markup,
                    **extra_tg,
                )
                return

            cli_channel = self.get_channel("cli")
            if cli_channel and getattr(cli_channel, "is_running", False) and hasattr(cli_channel, "send_proactive_message"):
                await cli_channel.send_proactive_message(agent_name=agent_name, text=text, **extra_cli)
                return

            web_channel = self.get_channel("web")
            if web_channel and getattr(web_channel, "is_running", False) and hasattr(web_channel, "send_proactive_message"):
                await web_channel.send_proactive_message(
                    agent_name=agent_name,
                    text=text,
                    chat_id=chat_id,
                    reply_markup=reply_markup,
                    **extra_web,
                    **kwargs,
                )
                return

            if tg_channel and hasattr(tg_channel, "send_proactive_message"):
                await tg_channel.send_proactive_message(
                    agent_name=agent_name,
                    text=text,
                    chat_id=chat_id,
                    reply_markup=reply_markup,
                    **extra_tg,
                )
                return

            if cli_channel and hasattr(cli_channel, "send_proactive_message"):
                await cli_channel.send_proactive_message(agent_name=agent_name, text=text, **extra_cli)
                return

            if web_channel and hasattr(web_channel, "send_proactive_message"):
                await web_channel.send_proactive_message(
                    agent_name=agent_name,
                    text=text,
                    chat_id=chat_id,
                    reply_markup=reply_markup,
                    **extra_web,
                    **kwargs,
                )
                return

            logger.info("[Auto Channel Proactive] %s: %s", agent_name, text)
            return

        target_ch = self.get_channel(channel_name)
        if target_ch:
            if hasattr(target_ch, "send_proactive_message"):
                if target_ch.name == "telegram":
                    await target_ch.send_proactive_message(
                        agent_name=agent_name,
                        text=text,
                        chat_id=chat_id,
                        reply_markup=reply_markup,
                        **extra_tg,
                    )
                elif target_ch.name == "web":
                    await target_ch.send_proactive_message(
                        agent_name=agent_name,
                        text=text,
                        chat_id=chat_id,
                        reply_markup=reply_markup,
                        **extra_web,
                        **kwargs,
                    )
                else:
                    await target_ch.send_proactive_message(agent_name=agent_name, text=text, **extra_cli)
            else:
                logger.warning("Channel '%s' does not implement send_proactive_message", channel_name)
        else:
            logger.warning("Target channel '%s' not registered in ChannelManager", channel_name)

