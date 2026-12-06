"""CecioClaw channels package providing decoupled I/O communication abstractions."""

from .base_channel import BaseChannel
from .channel_manager import ChannelManager
from .cli.cli_channel import CLIChannel
from .event_router import EventRouter
from .telegram import TelegramChannel
from .web.web_channel import WebChannel

__all__ = [
    "BaseChannel",
    "ChannelManager",
    "CLIChannel",
    "EventRouter",
    "TelegramChannel",
    "WebChannel",
]
