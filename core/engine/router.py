"""Command router module alias for CecioEngine.

Re-exports CommandRouter and SystemCommand for routing system commands
(/agent, /new_session, /status, /model, /timer, /pianifica, etc.) and direct tool invocations.
"""

from .commands import CommandRouter, SystemCommand

__all__ = ["CommandRouter", "SystemCommand"]
