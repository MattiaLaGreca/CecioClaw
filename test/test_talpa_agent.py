"""Suite di test per Milestone M4.1 — Profilo Agente TalpaBot (🦡).

Verifica:
  1. Caricamento & validazione configurazione da ConfigStore (modello, fallback, sandbox, tool).
  2. Costruzione System Prompt via ContextBuilder con identity, agent, instructions, memory.
  3. Sandbox & SecurityGuard: isolamento cartelle, percorsi vietati (Contabilità, .git, .env, config.yaml).
  4. Tool Schema via ToolDispatcher: esposizione esclusiva dei 6 tool consentiti (nessun tool riservato).
  5. Switch agente a runtime via CLI (/agent TalpaBot) con riallineamento sessione e contesto.
"""

from pathlib import Path
import pytest

from core.common.path_resolver import Paths, SecurityGuard
from core.common.exceptions import SecurityAccessDeniedError
from core.config import ConfigStore, get_store, reset_store, validate_config
from core.dispatcher import ToolDispatcher
from core.memory import MemoryManager
from core.engine.engine_manager import CecioEngine


CONFIG_PATH = Paths.config
TEMPLATE_PATH = Paths.config_template


@pytest.fixture(autouse=True)
def ensure_fresh_config_store():
    """Garantisce che il singleton del ConfigStore e le cache siano aggiornati."""
    reset_store()
    yield
    reset_store()


# ─── 1. Test Caricamento e Validazione Configurazione ────────────────────────

def test_talpa_config_loaded_and_valid():
    """Verifica che il config attuale con TalpaBot sia valido al 100% e contenga i valori attesi."""
    errors = validate_config(CONFIG_PATH, TEMPLATE_PATH)
    assert errors == [], f"Errori di validazione in config.yaml: {errors}"

    store = ConfigStore(CONFIG_PATH, TEMPLATE_PATH)
    assert store.validate() is True

    # 1.1 Modello primario e fallback
    assert store.get("agents.TalpaBot.model") == "LMStudio/Qwen3.6-35b-general"
    assert store.get("agents.TalpaBot.fallback_model") == "Google/Gemini"

    # 1.2 Sandbox
    assert store.get("agents.TalpaBot.working_dir") == "agents/TalpaBot"
    assert store.get("agents.TalpaBot.shared_dirs") == ["main_workspace/ResearchResults"]

    # 1.3 Suite tool abilitati (escludendo eventuali chiavi placeholder del template)
    agent_tools = store.get_dict("agents.TalpaBot.tools")
    configured_tools = {k for k in agent_tools.keys() if not (k.startswith("<") and k.endswith(">"))}
    expected_tools = {
        "web_search",
        "fetch_web_page",
        "read_file",
        "write_file",
        "list_directory",
        "cerca_memoria",
    }
    assert configured_tools == expected_tools

    # 1.4 Fallback opzionali ereditati dal template
    assert store.get("agents.TalpaBot.streaming") is True
    assert store.get("agents.TalpaBot.new_session_on_startup") is False
    assert store.get("agents.TalpaBot.preserve_thinking_in_loop") is False


# ─── 2. Test Prompt e Identità (ContextBuilder) ─────────────────────────────

@pytest.mark.asyncio
async def test_talpa_context_builder_system_prompt():
    """Verifica che ContextBuilder assembli correttamente tutti i file di contesto di TalpaBot."""
    store = ConfigStore(CONFIG_PATH, TEMPLATE_PATH)
    engine = CecioEngine(config=store, client_id="cli", agent_name="TalpaBot")
    mem_mgr = MemoryManager(store)

    prompt = await engine._context_builder.build_system_prompt(mem_mgr)

    # 2.1 Verifica presenza identity.md
    assert "### identity.md" in prompt
    assert "TalpaBot" in prompt
    assert "🦡" in prompt

    # 2.2 Verifica presenza agent.md
    assert "### agent.md" in prompt
    assert "Deep Web Research" in prompt or "Competenze Primarie" in prompt
    assert "Zero Allucinazioni" in prompt

    # 2.3 Verifica presenza instructions.md
    assert "### instructions.md" in prompt
    assert "Deep Research & Reporting" in prompt
    assert "main_workspace/ResearchResults" in prompt

    # 2.4 Verifica presenza memory.md
    assert "### memory.md" in prompt
    assert "## Generale" in prompt
    assert "## Lezioni Apprese" in prompt
    assert "Verifica incrociata preventiva" in prompt


# ─── 3. Test Sandbox & SecurityGuard per TalpaBot ───────────────────────────

def test_talpa_sandbox_security_guard():
    """Verifica isolamento rigoroso della sandbox di TalpaBot e blocco accessi riservati."""
    # 3.1 Accessi consentiti all'interno della sandbox
    allowed_paths = [
        "agents/TalpaBot/memory.md",
        "agents/TalpaBot/notes.txt",
        "main_workspace/ResearchResults/report_2026.md",
        "main_workspace/ResearchResults/deep_dive/tech_report.md",
    ]
    for p in allowed_paths:
        assert Paths.is_safe(p, agent_name="TalpaBot") is True, f"Atteso lecito per TalpaBot: {p}"
        assert SecurityGuard.is_safe(p, agent_name="TalpaBot") is True

    # 3.2 Accesso vietato a cartelle private di altri agenti
    foreign_agent_paths = [
        "agents/BradiBot/memory.md",
        "agents/BradiBot/instructions.md",
        "agents/RiccBot/memory.md",
        "agents/RiccBot/agent.md",
    ]
    for p in foreign_agent_paths:
        assert Paths.is_safe(p, agent_name="TalpaBot") is False
        with pytest.raises(SecurityAccessDeniedError) as exc_info:
            Paths.assert_safe(p, agent_name="TalpaBot")
        assert "esterno alla sandbox consentita per l'agente 'TalpaBot'" in str(exc_info.value)

    # 3.3 Accesso vietato a cartelle non incluse nella sandbox (es. main_workspace/data di BradiBot)
    assert Paths.is_safe("main_workspace/data/notes.txt", agent_name="TalpaBot") is False
    with pytest.raises(SecurityAccessDeniedError):
        Paths.assert_safe("main_workspace/data/notes.txt", agent_name="TalpaBot")

    # 3.4 Accesso categoricamente bloccato a percorsi riservati e sensibili
    strictly_forbidden = [
        "main_workspace/Contabilità/spese.xlsx",
        "main_workspace/data/Contabilità/bilancio.csv",
        ".git/config",
        ".env",
        ".env.local",
        "config.yaml",
    ]
    for p in strictly_forbidden:
        assert Paths.is_safe(p, agent_name="TalpaBot") is False
        with pytest.raises(SecurityAccessDeniedError):
            Paths.assert_safe(p, agent_name="TalpaBot")


# ─── 4. Test Esposizione Tool Schema (ToolDispatcher) ───────────────────────

@pytest.mark.asyncio
async def test_talpa_tools_schema_exposure():
    """Verifica che get_tools_schema per TalpaBot restituisca tutti e soli i 6 tool abilitati."""
    dispatcher = ToolDispatcher()
    await dispatcher.load_tools()

    schemas = dispatcher.get_tools_schema("TalpaBot")
    exposed_names = {s["function"]["name"] for s in schemas}

    expected_names = {
        "web_search",
        "fetch_web_page",
        "read_file",
        "write_file",
        "list_directory",
        "cerca_memoria",
    }
    assert exposed_names == expected_names, f"Tool schema discordante. Trovati: {exposed_names}"

    # Verifica che tool riservati/di altri agenti o di sistema non siano esposti
    assert "finanza" not in exposed_names
    assert "summarize_session" not in exposed_names
    assert "insert_at" not in exposed_names
    assert "remove_at" not in exposed_names


# ─── 5. Test Switch Agente a Runtime via CLI (/agent TalpaBot) ──────────────

@pytest.mark.asyncio
async def test_talpa_cli_agent_switch():
    """Verifica che il comando /agent TalpaBot aggiorni sessione, context e configurazione dell'engine."""
    store = ConfigStore(CONFIG_PATH, TEMPLATE_PATH)
    engine = CecioEngine(config=store, client_id="cli")
    dispatcher = ToolDispatcher()
    await dispatcher.load_tools()
    mem_mgr = MemoryManager(store)

    assert engine.current_agent == "BradiBot"

    outputs = []
    async def reply_callback(text):
        outputs.append(text)

    routed = await engine._router.route("/agent TalpaBot", dispatcher, mem_mgr, reply_callback=reply_callback)
    assert routed is True

    # Verifica switch stato interno dell'engine
    assert engine.current_agent == "TalpaBot"
    assert engine.model_name == "Qwen3.6-35b-general"
    assert engine.fallback_model_key == "Google/Gemini"
    assert engine.agent_config.get("working_directory") == "agents/TalpaBot"
    assert (engine.agent_config.get("shared_dirs") or engine.agent_config.get("shared_directories")) == ["main_workspace/ResearchResults"]

    # Verifica messaggio di conferma output
    assert any("🎯 Focus on agent: TalpaBot" in out for out in outputs)
