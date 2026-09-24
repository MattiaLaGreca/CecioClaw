"""Interactive Command Line Interface (CLI) channel for CecioClaw."""

import asyncio
import inspect
import logging
from typing import Any, Callable, Optional

from core.channels.base_channel import BaseChannel
from core.engine import CecioEngine, CommandRouter

logger = logging.getLogger(__name__)


class CLIChannel(BaseChannel):
    """Encapsulates the CLI interactive loop, local control commands, and engine execution."""

    def __init__(
        self,
        config_store: Optional[Any] = None,
        dispatcher: Optional[Any] = None,
        memory_mgr: Optional[Any] = None,
        engine: Optional[CecioEngine] = None,
        input_func: Optional[Callable[..., Any]] = None,
        on_exit_callback: Optional[Callable[..., Any]] = None,
        print_banner: bool = True,
    ) -> None:
        """Initialize the CLIChannel.

        Args:
            config_store: Optional configuration store.
            dispatcher: Optional ToolDispatcher for tool invocation.
            memory_mgr: Optional MemoryManager for turn history.
            engine: Optional pre-configured CecioEngine instance.
            input_func: Optional custom input callable (e.g. for testing or piping).
            on_exit_callback: Optional callback invoked on /exit.
            print_banner: Whether to print startup banner upon start.
        """
        self._config_store = config_store
        self._dispatcher = dispatcher
        self._memory_mgr = memory_mgr
        self._engine = engine
        self._input_func = input_func
        self._on_exit_callback = on_exit_callback
        self._print_banner = print_banner

        self._is_running = False
        self._read_task: Optional[asyncio.Task] = None
        self._turn_task: Optional[asyncio.Task] = None

    @property
    def name(self) -> str:
        """Channel identifier."""
        return "cli"

    @property
    def is_running(self) -> bool:
        """True if the CLI channel loop is active."""
        return self._is_running

    @property
    def engine(self) -> Optional[CecioEngine]:
        """Access the underlying CecioEngine instance."""
        return self._engine

    async def _read_line(self, loop: asyncio.AbstractEventLoop) -> Optional[str]:
        """Read a single line of input asynchronously."""
        try:
            if self._input_func is not None:
                if inspect.iscoroutinefunction(self._input_func):
                    return await self._input_func("\n> ")
                if callable(self._input_func):
                    res = self._input_func("\n> ")
                    if inspect.isawaitable(res):
                        return await res
                    return res
                # If input_func is an iterator or generator
                return next(self._input_func)
            return await loop.run_in_executor(None, input, "\n> ")
        except (EOFError, StopIteration):
            return None

    async def start(self) -> None:
        """Start the interactive CLI channel loop."""
        if self._engine is None:
            self._engine = CecioEngine(config=self._config_store)

        # Run startup tasks non-blocking in background
        if self._dispatcher is not None and self._memory_mgr is not None:
            asyncio.create_task(self._engine.startup_tasks(self._dispatcher, self._memory_mgr))

        if self._print_banner:
            print("\n" + "=" * 25)
            print("  CecioClaw Ready")
            print("=" * 25)
            print(f"  Agent: {self._engine.current_agent}")
            print("  (Config file watching: ON)")
            print("=" * 25 + "\n")

        self._is_running = True
        loop = asyncio.get_running_loop()

        while self._is_running:
            try:
                self._read_task = asyncio.create_task(self._read_line(loop))
                raw_input = await self._read_task
            except KeyboardInterrupt:
                logger.info("CLI received KeyboardInterrupt at prompt, exiting")
                print("\n👋 Goodbye!")
                break
            except asyncio.CancelledError:
                logger.debug("CLIChannel input reading task cancelled")
                break
            finally:
                self._read_task = None

            if raw_input is None:
                # End of input stream
                break

            cmd = raw_input.strip()
            if not cmd:
                continue

            if cmd.lower() in ("/exit", "/quit"):
                logger.info("CLI requested shutdown")
                print("👋 Goodbye!")
                self._is_running = False
                if self._on_exit_callback:
                    try:
                        res = self._on_exit_callback()
                        if inspect.isawaitable(res):
                            await res
                    except Exception as e:
                        logger.error("Error in on_exit_callback: %s", e)
                break

            if cmd.lower() == "/restart":
                if CommandRouter.restart_callback:
                    try:
                        res = CommandRouter.restart_callback()
                        if inspect.isawaitable(res):
                            await res
                    except Exception as e:
                        logger.error("Error executing restart callback: %s", e)
                continue

            if cmd.lower() in ("/stop", "/abort", "/annulla"):
                was_aborted = await self._engine.abort_current_turn()
                if was_aborted:
                    print("\n🛑 Elaborazione interrotta.")
                else:
                    print("ℹ️ Nessuna operazione in corso da interrompere.")
                continue

            self._turn_task = asyncio.create_task(
                self._engine.process_input(cmd, self._dispatcher, self._memory_mgr)
            )
            try:
                await self._turn_task
            except (KeyboardInterrupt, asyncio.CancelledError):
                logger.info("Turn interrupted in CLI by user")
                await self._engine.abort_current_turn()
                try:
                    if self._turn_task and not self._turn_task.done():
                        await self._turn_task
                except (asyncio.CancelledError, Exception, KeyboardInterrupt):
                    pass
                print("\n🛑 Elaborazione interrotta.")
            except Exception as e:
                logger.error("CLI process error: %s", e)
                print(f"❌ Error: {e}")
            finally:
                self._turn_task = None

        self._is_running = False

    async def stop(self) -> None:
        """Stop the CLI channel cleanly, cancelling any pending input task."""
        if not self._is_running and self._read_task is None and self._turn_task is None:
            # Still make sure engine is closed if it was opened
            if self._engine:
                try:
                    await self._engine.close()
                except Exception as e:
                    logger.debug("Error closing CLI engine: %s", e)
            return

        self._is_running = False

        if self._turn_task and not self._turn_task.done():
            if self._engine:
                await self._engine.abort_current_turn()
            try:
                await self._turn_task
            except (asyncio.CancelledError, Exception, KeyboardInterrupt):
                pass
            self._turn_task = None

        if self._read_task and not self._read_task.done():
            self._read_task.cancel()
            try:
                await self._read_task
            except (asyncio.CancelledError, Exception):
                pass
            finally:
                self._read_task = None

        if self._engine:
            try:
                await self._engine.close()
            except Exception as e:
                logger.error("Error closing CLI engine: %s", e)

    async def on_config_reload(self) -> None:
        """Handle dynamic configuration reload on the CLI engine."""
        if self._engine:
            try:
                old_agent = self._engine.current_agent
                changed = await self._engine.async_refresh_config()
                if changed:
                    logger.warning("Agent changed: %s -> %s", old_agent, self._engine.current_agent)
            except Exception as e:
                logger.error("Failed to refresh CLI engine config: %s", e)

    async def send_proactive_message(self, agent_name: str, text: str) -> None:
        """Display a proactive reminder notification on the CLI."""
        import re
        clean_text = re.sub(r'<[^>]+>', '', text)
        print(f"\n{clean_text}\n> ", end="", flush=True)

