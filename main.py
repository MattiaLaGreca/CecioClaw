"""CecioClaw main entry point with dependency injection and error handling."""

import sys
import subprocess
import importlib.metadata
import asyncio
import logging
import os

from core.common import LoggerManager
from core.common import CecioException
from core.common import Paths

from core.config import get_store

from core.dispatcher import ToolDispatcher

from core.engine import CecioEngine, CommandRouter

from core.memory import MemoryManager

# Setup
ROOT = Paths.root
LOG_DIR = Paths.logs
CONFIG_TEMPLATE_PATH = Paths.config_template
CONFIG_PATH = Paths.config
REQ_FILE = Paths.requirements

# Initialize logger
logger = LoggerManager.setup(LOG_DIR, level=20)  # INFO level

def check_dependencies() -> bool:
    """
    Check and install missing dependencies.
    
    Returns:
        True if all dependencies available, False otherwise
    """
    
    
    if not REQ_FILE.exists():
        logger.error("requirements.txt not found")
        return False
    
    try:
        with open(REQ_FILE, encoding="utf-8") as f:
            deps = [line.strip() for line in f if line.strip() and not line.startswith("#")]
        
        missing: list[str] = []
        
        for dep in deps:
            pkg_name = dep.split(">=")[0].split("<")[0].split("[")[0]
            try:
                importlib.metadata.version(pkg_name)
            except importlib.metadata.PackageNotFoundError:
                missing.append(dep)
        
        if missing:
            logger.info(f"Installing missing dependencies: {', '.join(missing)}")
            subprocess.check_call(
                [sys.executable, "-m", "pip", "install", "--quiet"] + missing
            )
            logger.info("Dependencies installed successfully\n")
        else:
            logger.info("All dependencies available\n")
        
        return True
        
    except Exception as e:
        logger.error(f"Dependency check failed: {e}")
        return False


async def main():
    """Main async entry point."""
    configManager = None
    try:
        # Tentativo di massimizzare il terminale tramite sequenze ANSI
        print("\033[9;1t", end="", flush=True)
        print("\n")
        logger.info("=" * 25)
        logger.info("CecioClaw System Starting")
        logger.info(f"Logs directory: {LoggerManager.get_run_dir()}")
        logger.info("=" * 25 + "\n")

        # Check dependencies
        if not check_dependencies():
            logger.error("Cannot proceed without dependencies")
            return
        
        # Load configuration
        logger.info(f"Loading config from {CONFIG_PATH}")
        configManager = get_store(CONFIG_PATH, CONFIG_TEMPLATE_PATH)
        configManager.validate()
        
        # Apply config-defined log level
        log_level_str = configManager.get_default("global.log_level", "INFO").upper()
        log_level = getattr(logging, log_level_str, logging.INFO)
        LoggerManager.set_level(log_level)
        
        logger.info("Config loaded\n")
        
        # Initialize components
        engine = CecioEngine()
        logger.info("Engine initialized\n")

        logger.info("Initializing dispatcher")
        dispatcher = ToolDispatcher()
        logger.info("Dispatcher initialized\n")

        # Load tools
        logger.info("Initializing tools...")
        await dispatcher.load_tools()
        logger.info("Tools initialized\n")
        
        logger.info("Initializing agent path and memory manager")
        memory_mgr = MemoryManager()
        logger.info("Memory manager initialized\n")
        
        # Register config reload callback
        loop = asyncio.get_running_loop()
        
        telegram_engines_registry = []

        async def reload_components():
            """Callback when config.yaml has already been reloaded by ConfigStore."""
            nonlocal engine
            try:
                logger.info("Refreshing CecioClaw config-bound state...")
                
                log_level_str = configManager.get_default("global.log_level", "INFO").upper()
                log_level = getattr(logging, log_level_str, logging.INFO)
                LoggerManager.set_level(log_level)
                
                old_agent = engine.current_agent
                agent_changed = await engine.async_refresh_config()
                if agent_changed:
                    logger.warning(f"Agent changed: {old_agent} -> {engine.current_agent}")

                for tg_eng in telegram_engines_registry:
                    try:
                        await tg_eng.async_refresh_config()
                    except Exception as e:
                        logger.error(f"Failed to refresh telegram engine {tg_eng.client_id}: {e}")


                logger.info("CecioClaw config refreshed successfully")
            except Exception as e:
                logger.error(f"Failed to refresh CecioClaw config: {e}")

        def on_reload(_config_data=None):
            loop.call_soon_threadsafe(asyncio.create_task, reload_components())
        
        configManager.on_config_reload(on_reload)
        
        # Start config file watching
        configManager.start_watching(poll_interval=2)
        logger.info("Config file watching enabled\n")
        
        startup_completed_agents = set()
        
        # Run startup tasks (e.g. summarize old sessions)
        await engine.startup_tasks(dispatcher, memory_mgr)
        startup_completed_agents.add(engine.current_agent)
        
        # Setup Telegram Bot if configured
        telegram_apps = []
        try:
            from telegram.ext import ApplicationBuilder, MessageHandler, CallbackQueryHandler, filters
            from telegram import Update, BotCommand, BotCommandScopeDefault, BotCommandScopeAllPrivateChats, BotCommandScopeAllGroupChats, InlineKeyboardButton, InlineKeyboardMarkup
            from telegram.ext import ContextTypes
            import re
            
            agents_cfg = configManager.get_dict("agents") or {}
            telegram_apps_dict = {}
            for agent_name, agent_cfg in agents_cfg.items():
                telegram_token = agent_cfg.get("telegram_token")
                if not telegram_token or telegram_token == "IL_TUO_TOKEN_TELEGRAM":
                    continue
                    
                telegram_app = ApplicationBuilder().token(telegram_token).build()
                telegram_apps.append(telegram_app)
                telegram_apps_dict[agent_name] = telegram_app
                
                tg_engines = {}
                
                # Pre-initialize engines for allowed users and chats
                allowed_users = agent_cfg.get("telegram_allowed_users", [])
                allowed_chats = agent_cfg.get("telegram_allowed_chats", [])
                
                # Combine lists to ensure we pre-initialize for everything
                all_allowed_entities = set([str(u) for u in allowed_users] + [str(c) for c in allowed_chats])
                
                if all_allowed_entities:
                    logger.info(f"Pre-initializing {len(all_allowed_entities)} Telegram engine(s) for agent: {agent_name}...")
                
                for u_str in all_allowed_entities:
                    logger.debug(f"Pre-initializing engine instance for Telegram entity {u_str} on {agent_name}")
                    tg_eng = CecioEngine(config=configManager, client_id=f"tg_{u_str}", agent_name=agent_name)
                    if agent_name not in startup_completed_agents:
                        await tg_eng.startup_tasks(dispatcher, memory_mgr)
                        startup_completed_agents.add(agent_name)
                    tg_engines[u_str] = tg_eng
                    telegram_engines_registry.append(tg_eng)
                
                # Bind variables locally for the closure
                def create_handlers(bound_agent_name, bound_engines):
                    async def tg_message_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
                        message = update.effective_message
                        if not message or not message.text:
                            return
                        
                        bot_username = context.bot.username
                        is_group = message.chat.type in ["group", "supergroup"]
                        text = message.text
                        
                        if is_group:
                            is_reply_to_bot = (
                                message.reply_to_message and 
                                message.reply_to_message.from_user and 
                                message.reply_to_message.from_user.id == context.bot.id
                            )
                            is_mention = bot_username and f"@{bot_username}" in text
                            is_command = text.startswith("/")
                            
                            if not (is_reply_to_bot or is_mention or is_command):
                                return
                                
                            if is_mention and bot_username:
                                text = text.replace(f"@{bot_username}", "").strip()
                        
                        user_id = str(update.effective_user.id)
                        username = update.effective_user.username
                        chat_id = str(message.chat.id)
                        
                        current_config = configManager.get_dict(f"agents.{bound_agent_name}")
                        allowed_users = current_config.get("telegram_allowed_users", [])
                        allowed_chats = current_config.get("telegram_allowed_chats", [])
                        
                        allowed_users_str = [str(u) for u in allowed_users]
                        allowed_chats_str = [str(c) for c in allowed_chats]
                        
                        is_user_allowed = user_id in allowed_users_str or username in allowed_users
                        is_chat_allowed = chat_id in allowed_chats_str
                        
                        if not is_user_allowed and not is_chat_allowed:
                            logger.warning(f"Unauthorized Telegram access from {user_id} ({username}) in chat {chat_id}")
                            await message.reply_text("⛔ Non sei autorizzato a usare questo agente.")
                            return
                        
                        primary_id = chat_id if is_chat_allowed else user_id
                        engine_key = primary_id if primary_id in bound_engines else username if username in bound_engines else None
                        
                        if not engine_key:
                            engine_key = primary_id
                            logger.info(f"\n[Telegram] Creating new dynamic engine instance for user/chat {primary_id} on {bound_agent_name}")
                            tg_eng = CecioEngine(config=configManager, client_id=f"tg_{primary_id}", agent_name=bound_agent_name)
                            if bound_agent_name not in startup_completed_agents:
                                await tg_eng.startup_tasks(dispatcher, memory_mgr)
                                startup_completed_agents.add(bound_agent_name)
                            bound_engines[primary_id] = tg_eng
                            telegram_engines_registry.append(tg_eng)
                            
                        tg_eng = bound_engines[engine_key]
                        
                        async def tg_reply(response_text: str):
                            try:
                                # Strip terminal color codes for Telegram
                                import re
                                clean_text = re.sub(r'\x1b\[[0-9;]*m', '', response_text)
                                
                                async def safe_send(text_chunk):
                                    try:
                                        from telegram.constants import ParseMode
                                        import html
                                        
                                        # Escape first so that user-provided < > don't break the HTML
                                        html_text = html.escape(text_chunk)
                                        # Convert Markdown blocks to HTML tags supported by Telegram
                                        # Code blocks (already escaped, so just matching backticks)
                                        html_text = re.sub(r'```(.*?)```', r'<pre>\1</pre>', html_text, flags=re.DOTALL)
                                        # Inline code
                                        html_text = re.sub(r'`([^`]+)`', r'<code>\1</code>', html_text)
                                        # Bold
                                        html_text = re.sub(r'\*\*(.+?)\*\*', r'<b>\1</b>', html_text)
                                        # Headers to Bold
                                        html_text = re.sub(r'^#+\s+(.+)$', r'<b>\1</b>', html_text, flags=re.MULTILINE)
                                        # Italic
                                        html_text = re.sub(r'(?<!\*)\*(?!\*)(.+?)(?<!\*)\*(?!\*)', r'<i>\1</i>', html_text)
                                        # Links
                                        html_text = re.sub(r'\[([^\]]+)\]\(([^)]+)\)', r'<a href="\2">\1</a>', html_text)
                                        # Blockquote for Telegram (including thinking blocks)
                                        html_text = re.sub(r'(?:^&gt;\s*.*(?:\n|$))+', lambda m: f"<blockquote>{re.sub(r'^&gt;\s*', '', m.group(0), flags=re.MULTILINE).strip()}</blockquote>\n", html_text, flags=re.MULTILINE)
                                        
                                        await message.reply_text(html_text, parse_mode=ParseMode.HTML)
                                    except Exception as e:
                                        logger.debug(f"Failed to send with HTML, retrying without: {e}")
                                        await message.reply_text(text_chunk)

                                if len(clean_text) > 4000:
                                    chunks = [clean_text[i:i+4000] for i in range(0, len(clean_text), 4000)]
                                    for chunk in chunks:
                                        await safe_send(chunk)
                                else:
                                    await safe_send(clean_text)
                            except Exception as e:
                                logger.error(f"Failed to send Telegram reply: {e}")
                        
                        cmd_word = text.strip().split()[0].split("@")[0].lower()
                        if cmd_word == "/restart":
                            from telegram.constants import ParseMode
                            keyboard = InlineKeyboardMarkup([
                                [
                                    InlineKeyboardButton("✅ Sì, riavvia", callback_data=f"restart_confirm_{chat_id}"),
                                    InlineKeyboardButton("❌ Annulla", callback_data="restart_cancel")
                                ]
                            ])
                            await message.reply_text("❓ <b>Sei sicuro di voler riavviare CecioClaw?</b>", reply_markup=keyboard, parse_mode=ParseMode.HTML)
                            return
                        
                        try:
                            await tg_eng.process_input(text, dispatcher, memory_mgr, reply_callback=tg_reply)
                        except Exception as e:
                            logger.error(f"Telegram process error: {e}")
                            await message.reply_text(f"❌ Error: {e}")

                    async def button_callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
                        query = update.callback_query
                        if not query or not query.data:
                            return
                        await query.answer()
                        if query.data.startswith("restart_confirm_"):
                            target_chat_id = query.data.split("restart_confirm_")[1]
                            from telegram.constants import ParseMode
                            try:
                                await query.edit_message_text("🔄 <b>Riavvio CecioClaw in corso...</b>", parse_mode=ParseMode.HTML)
                            except Exception as e:
                                logger.error(f"Error editing message: {e}")
                            import json
                            notify_file = Paths.logs / "restart_notify.json"
                            try:
                                notify_file.write_text(json.dumps({
                                    "chat_id": target_chat_id,
                                    "agent_name": bound_agent_name
                                }))
                                logger.info(f"Saved restart notify target: chat={target_chat_id}, agent={bound_agent_name}")
                            except Exception as e:
                                logger.error(f"Failed to write restart notify file: {e}")
                            if CommandRouter.restart_callback:
                                asyncio.create_task(CommandRouter.restart_callback())
                        elif query.data == "restart_cancel":
                            from telegram.constants import ParseMode
                            try:
                                await query.edit_message_text("🚫 <b>Riavvio annullato.</b>", parse_mode=ParseMode.HTML)
                            except Exception as e:
                                logger.error(f"Error editing message: {e}")
                    
                    return tg_message_handler, button_callback_handler
                
                msg_handler, btn_handler = create_handlers(agent_name, tg_engines)
                base_filter = filters.UpdateType.MESSAGE | filters.UpdateType.EDITED_MESSAGE
                telegram_app.add_handler(MessageHandler(filters.TEXT & (~filters.COMMAND) & base_filter, msg_handler))
                telegram_app.add_handler(MessageHandler(filters.COMMAND & base_filter, msg_handler))
                telegram_app.add_handler(CallbackQueryHandler(btn_handler))
                
                await telegram_app.initialize()
                
                # Register system commands and tools as Telegram bot commands
                commands = []
                
                # 1. System Commands
                for sys_cmd in engine._router.get_system_commands():
                    if sys_cmd.name in ("agent", "exit"):
                        continue
                    safe_desc = re.sub(r'\s+', ' ', sys_cmd.description).strip()[:256]
                    safe_name = re.sub(r'[^a-z0-9_]', '_', sys_cmd.name.lower())[:32]
                    if safe_name:
                        commands.append(BotCommand(command=safe_name, description=safe_desc))
                
                # 2. Agent Tools
                schemas = dispatcher.get_tools_schema(agent_name)
                for schema in schemas:
                    func = schema.get("function", {})
                    name = func.get("name", "")
                    
                    # Sanitize description: take first non-empty line/sentence for clean UI autocomplete
                    raw_desc = func.get("description", "")
                    first_line = raw_desc.strip().split('\n')[0].strip() if raw_desc else ""
                    safe_desc = re.sub(r'\s+', ' ', first_line).strip()
                    if not safe_desc:
                        safe_desc = f"Esegue il tool {name}"
                    safe_desc = safe_desc[:256]
                    
                    # Telegram command rules: 1-32 chars, lowercase alphanumeric and underscores
                    safe_name = re.sub(r'[^a-z0-9_]', '_', name.lower())[:32]
                    
                    if safe_name:
                        commands.append(BotCommand(command=safe_name, description=safe_desc))
                
                if commands:
                    try:
                        await telegram_app.bot.set_my_commands(commands, scope=BotCommandScopeDefault())
                        await telegram_app.bot.set_my_commands(commands, scope=BotCommandScopeAllPrivateChats())
                        await telegram_app.bot.set_my_commands(commands, scope=BotCommandScopeAllGroupChats())
                    except Exception as e:
                        logger.error(f"Failed to set commands for {agent_name}: {e}")
                        
                await telegram_app.start()
                await telegram_app.updater.start_polling()
                logger.info(f"Telegram Bot started for agent: {agent_name} with {len(commands)} commands")

            # Check for post-restart notification after all Telegram bots are initialized & running
            notify_file = Paths.logs / "restart_notify.json"
            if notify_file.exists():
                try:
                    import json
                    data = json.loads(notify_file.read_text())
                    target_chat_id = data.get("chat_id")
                    target_agent = data.get("agent_name")
                    if target_chat_id and target_agent:
                        target_app = telegram_apps_dict.get(target_agent)
                        if target_app:
                            notify_file.unlink()
                            from telegram.constants import ParseMode
                            await target_app.bot.send_message(
                                chat_id=target_chat_id,
                                text="✅ <b>CecioClaw è stato riavviato ed è nuovamente online!</b>",
                                parse_mode=ParseMode.HTML
                            )
                            logger.info(f"Sent restart notification to chat {target_chat_id} via agent {target_agent}")
                except Exception as e:
                    logger.error(f"Failed to send restart notification: {e}")
                
        except ImportError:
            logger.error("python-telegram-bot is not installed. Telegram integration disabled.")
        except Exception as e:
            logger.error(f"Failed to start Telegram bots: {e}")

        print()
        logger.info("✅ System ready")

        print("\n" + "=" * 25)  
        print("  CecioClaw Ready")
        print("=" * 25)
        print(f"  Agent: {engine.current_agent}")
        print(f"  (Config file watching: ON)")
        print("=" * 25 + "\n")

        async def do_restart():
            logger.info("Restarting application...")
            print("🔄 Restarting CecioClaw...")
            try:
                for app in telegram_apps:
                    await app.updater.stop()
                    await app.stop()
                    await app.shutdown()
            except Exception as e:
                pass
            if configManager:
                try:
                    configManager.stop_watching()
                except Exception as e:
                    pass
            await asyncio.sleep(0.5)
            os.execv(sys.executable, ['python'] + sys.argv)

        CommandRouter.restart_callback = do_restart

        # Main loop
        while True:
            raw_input = await loop.run_in_executor(None, input, "\n> ")
            raw_input = raw_input.strip()
            
            if not raw_input:
                continue
            
            if raw_input.lower() in ("/exit", "/quit"):
                logger.info("Shutting down")
                print("👋 Goodbye!")
                try:
                    for app in telegram_apps:
                        await app.updater.stop()
                        await app.stop()
                        await app.shutdown()
                except Exception as e:
                    pass
                break
                
            if raw_input.lower() == "/restart":
                await do_restart()
            
            await engine.process_input(raw_input, dispatcher, memory_mgr)
  
    
    except KeyboardInterrupt:
        logger.info("Interrupted by user")
        print("\n👋 Goodbye!")
        return 0
    except CecioException as e:
        logger.error(f"System error: {e}")
        print(f"❌ {e}")
        return 1
    except Exception as e:
        logger.error(f"Unexpected fatal error: {e}")
        print(f"❌ Unexpected fatal error: {e}")
        return 1
    finally:
        # Cleanup: close engine instances and stop config watching
        if engine:
            try:
                await engine.close()
            except Exception as e:
                logger.error(f"Closing CLI engine: {e}")
        for tg_e in telegram_engines_registry:
            try:
                await tg_e.close()
            except Exception as e:
                logger.error(f"Closing Telegram engine: {e}")
        if configManager:
            try:
                configManager.stop_watching()
            except Exception as e:
                logger.error(f"Stopping config watch: {e}")
    
    return 0


if __name__ == "__main__":
    exit_code = asyncio.run(main())
    sys.exit(exit_code)

