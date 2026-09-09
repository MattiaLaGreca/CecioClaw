"""Base channel interface for CecioClaw communication channels."""

from abc import ABC, abstractmethod


class BaseChannel(ABC):
    """Abstract base class for all CecioClaw communication channels."""

    @property
    @abstractmethod
    def name(self) -> str:
        """Unique identifier of the channel (e.g., 'cli', 'telegram')."""
        pass

    @property
    @abstractmethod
    def is_running(self) -> bool:
        """Return True if the channel is currently active and running."""
        pass

    @abstractmethod
    async def start(self) -> None:
        """Start the channel asynchronously."""
        pass

    @abstractmethod
    async def stop(self) -> None:
        """Stop the channel gracefully and release all resources."""
        pass

    @abstractmethod
    async def on_config_reload(self) -> None:
        """Callback invoked when configuration is reloaded at runtime."""
        pass
