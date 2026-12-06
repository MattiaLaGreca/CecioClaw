"""Suite di test per Milestone M4.2 — Subagent Delegation Engine (`delega`) & Lavagna Condivisa.

Verifica:
  1. Registrazione tool 'delega' (alias 'delega_task') in ToolDispatcher e conformità schema parametri.
  2. Delega a specialista (TalpaBot) con contesto isolato, client_id 'sub_TalpaBot_*' e sintesi finale.
  3. Delega a worker generico ('general_worker' / 'generico') con configurazione effimera e tool base.
  4. Iniezione direttive ('subagent_directive.md') e allegati 'file_contesto' nel prompt del subagente.
  5. Guardrail anti-ricorsione (max_depth = 1): esclusione dallo schema e blocco esecuzione su depth >= 1.
  6. Gestione timeout controllato (asyncio.TimeoutError) e cattura sicura delle eccezioni.
  7. Protezione direttive in sola lettura: blocco tentativi di scrittura su 'subagent_directive.md'.
"""

import asyncio
import json
from pathlib import Path
from unittest.mock import AsyncMock, patch, MagicMock
import pytest

from core.common import Paths
from core.common.exceptions import SecurityAccessDeniedError
from core.config import ConfigStore, get_store, reset_store
from core.dispatcher import ToolDispatcher
from core.dispatcher.tool_config import ToolConfig
from core.engine.concurrency import AgentConcurrencyQueue
from core.engine.context_builder import ContextBuilder
from core.engine.engine_manager import CecioEngine
from core.security import SecurityGuard, SecurityService
from core.subagents.runner import SubagentRunner, SubagentConfigStore
from core.system_tools.delega.tool import DelegaTool
from core.system_tools.leggi_file.tool import LeggiFileTool as ReadFileTool
from core.system_tools.scrivi_file.tool import ScriviFileTool as WriteFileTool


@pytest.fixture(autouse=True)
def fresh_store():
    reset_store()
    AgentConcurrencyQueue.reset()
    store = get_store()
    # Registra un agente specialista fittizio isolato per i test di delega specialistica
    store._raw.setdefault("agents", {})["SpecialistBot"] = {
        "description": "Specialist bot for test delegation",
        "working_dir": "main_workspace",
        "tools": {
            "leggi_file": {},
            "scrivi_file": {},
            "delega": {},
        },
    }
    yield
    reset_store()
    AgentConcurrencyQueue.reset()



# ─── 1. Test Registrazione Tool & Conformità Schema ─────────────────────────

@pytest.mark.asyncio
async def test_delega_tool_registration_and_schema():
    """Verifica che il tool 'delega' sia caricato in ToolDispatcher con alias e schema validi."""
    dispatcher = ToolDispatcher()
    await dispatcher.load_tools()

    # 1.1 Risoluzione nome canonico e alias
    config_canon = dispatcher.get_tool_config("delega")
    assert config_canon is not None
    assert config_canon.name == "delega"

    config_alias = dispatcher.get_tool_config("delega_task")
    assert config_alias is not None
    assert config_alias.name == "delega"

    # 1.2 Conformità parametri JSON Schema
    tool_inst = config_canon.tool_instance
    assert isinstance(tool_inst, DelegaTool)
    props = tool_inst.parameters.get("properties", {})
    assert "agente" in props
    assert "compito" in props
    assert "file_contesto" in props
    assert "dettagli" in props
    assert props["file_contesto"]["type"] == "array"
    assert tool_inst.parameters.get("required") == ["agente", "compito"]

    # 1.3 Presenza nello schema tool per un agente con delega abilitata
    with patch.object(dispatcher._config, "get_dict", side_effect=lambda k: {"delega": {}} if k == "agents.TestAgent.tools" else {}):
        schemas = dispatcher.get_tools_schema("TestAgent")
        exposed_names = {s["function"]["name"] for s in schemas}
        assert "delega" in exposed_names


def test_delega_parse_cli_args():
    """Verifica il parsing degli argomenti da riga di comando per il tool delega."""
    tool = DelegaTool()

    # Dict input
    d_input = {
        "agente": "SpecialistBot",
        "compito": "Analisi mercato AI",
        "file_contesto": ["main_workspace/data/test.txt"],
        "dettagli": "Formato tabella",
    }
    parsed = tool.parse_cli_args(d_input)
    assert parsed["agente"] == "SpecialistBot"
    assert parsed["compito"] == "Analisi mercato AI"
    assert parsed["file_contesto"] == ["main_workspace/data/test.txt"]
    assert parsed["dettagli"] == "Formato tabella"

    # String input con opzioni
    cli_str = 'SpecialistBot "Ricerca deep su Qwen" --context notes.md -d "Salva in ResearchResults"'
    parsed_cli = tool.parse_cli_args(cli_str)
    assert parsed_cli["agente"] == "SpecialistBot"
    assert "Ricerca deep su Qwen" in parsed_cli["compito"]
    assert parsed_cli["file_contesto"] == ["notes.md"]
    assert parsed_cli["dettagli"] == "Salva in ResearchResults"


# ─── 2. Test Delega a Specialista ───────────────────────────────────────────

@pytest.mark.asyncio
async def test_subagent_runner_specialist_agent():
    """Verifica delega a uno specialista con client_id 'sub_SpecialistBot_*', isolamento ed estrazione sintesi."""
    expected_synthesis = (
        "**Esito:** Completato\n"
        "**Sintesi Esecutiva:** Ricerca completata con successo.\n"
        "**Dati / Dettagli Chiave:** Trovati 5 benchmark rilevanti.\n"
        "**File Generati / Modificati:** main_workspace/ResearchResults/report.md"
    )

    runner = SubagentRunner(
        agente="SpecialistBot",
        compito="Effettua una ricerca comparativa sui modelli Qwen",
        dettagli="Salva sintesi",
    )

    with patch("core.subagents.runner.CecioEngine") as mock_engine_cls:
        mock_engine_instance = MagicMock()
        mock_engine_instance.close = AsyncMock()
        mock_engine_instance.context_window = [
            {"role": "assistant", "content": expected_synthesis}
        ]

        async def fake_process_input(prompt, dispatcher, memory_mgr, reply_callback=None):
            if reply_callback:
                await reply_callback(expected_synthesis)

        mock_engine_instance.process_input = AsyncMock(side_effect=fake_process_input)
        mock_engine_cls.return_value = mock_engine_instance

        res = await runner.run()

        # Verifica corretta istanziazione engine con client_id isolato
        mock_engine_cls.assert_called_once()
        _, kwargs = mock_engine_cls.call_args
        assert kwargs["agent_name"] == "SpecialistBot"
        assert kwargs["client_id"].startswith("sub_SpecialistBot_")

        # Verifica configurazione isolata (delega esclusa per subagente)
        sub_cfg = kwargs["config"]
        spec_tools = sub_cfg.get_dict("agents.SpecialistBot.tools")
        assert "delega" not in spec_tools
        assert "delega_task" not in spec_tools

        # Verifica sintesi finale restituita
        assert res == expected_synthesis
        mock_engine_instance.close.assert_called_once()


# ─── 3. Test Delega a Worker Generico (general_worker) ──────────────────────

@pytest.mark.asyncio
async def test_subagent_runner_general_worker():
    """Verifica risoluzione di 'generico'/'general_worker' e allocazione configurazione effimera."""
    runner = SubagentRunner(
        agente="generico",
        compito="Formatta il file di log e rimuovi righe vuote",
    )
    assert runner.resolve_target_agent("generico") == "general_worker"
    assert runner.resolve_target_agent("general_worker") == "general_worker"

    generic_synthesis = (
        "**Esito:** Completato\n"
        "**Sintesi Esecutiva:** Formattazione completata.\n"
        "**Dati / Dettagli Chiave:** Rimosse 12 righe vuote.\n"
        "**File Generati / Modificati:** main_workspace/data/log_clean.txt"
    )

    with patch("core.subagents.runner.CecioEngine") as mock_engine_cls:
        mock_engine_inst = MagicMock()
        mock_engine_inst.close = AsyncMock()
        mock_engine_inst.context_window = [{"role": "assistant", "content": generic_synthesis}]

        async def fake_process(prompt, dispatcher, memory_mgr, reply_callback=None):
            if reply_callback:
                await reply_callback(generic_synthesis)

        mock_engine_inst.process_input = AsyncMock(side_effect=fake_process)
        mock_engine_cls.return_value = mock_engine_inst

        res = await runner.run()

        mock_engine_cls.assert_called_once()
        _, kwargs = mock_engine_cls.call_args
        assert kwargs["agent_name"] == "general_worker"
        assert kwargs["client_id"].startswith("sub_general_worker_")

        # Verifica configurazione effimera e soli tool base sicuri
        sub_cfg = kwargs["config"]
        worker_tools = {
            k: v for k, v in sub_cfg.get_dict("agents.general_worker.tools").items()
            if not (k.startswith("<") and k.endswith(">"))
        }
        assert set(worker_tools.keys()) == {"leggi_file", "scrivi_file", "esplora_cartella"}
        assert "delega" not in worker_tools

        assert res == generic_synthesis
        mock_engine_inst.close.assert_called_once()


# ─── 4. Test Iniezione Direttive e file_contesto ────────────────────────────

def test_build_subagent_prompt_injection(tmp_path):
    """Verifica che subagent_directive.md e il contenuto dei file_contesto vengano inclusi nel prompt."""
    runner = SubagentRunner()

    # Crea un file temporaneo di contesto
    test_doc = tmp_path / "appunti_tecnici.txt"
    test_doc.write_text("CONTENUTO_SPECIALE_DI_PROVA_12345", encoding="utf-8")

    prompt = runner.build_subagent_prompt(
        compito="Sintetizza gli appunti allegati",
        file_contesto=[str(test_doc)],
        dettagli="Massima precisione numerica",
    )

    # 4.1 Verifica presenza direttive subagente
    assert "DIRETTIVE SUBAGENTE" in prompt
    assert "Zero Convenevoli" in prompt or "Sintesi Strutturata" in prompt

    # 4.2 Verifica compito e dettagli
    assert "### COMPITO DELEGATO" in prompt
    assert "Sintetizza gli appunti allegati" in prompt
    assert "### DETTAGLI ADDIZIONALI" in prompt
    assert "Massima precisione numerica" in prompt

    # 4.3 Verifica elenco file autorizzati (zero dump grezzo di contenuto - FIX-32)
    assert "### FILE DI CONTESTO AUTORIZZATI (consultabili on-demand via 'leggi_file')" in prompt
    assert "appunti_tecnici.txt" in prompt
    assert "CONTENUTO_SPECIALE_DI_PROVA_12345" not in prompt


# ─── 5. Test Anti-Ricorsione (max_depth = 1) ────────────────────────────────

@pytest.mark.asyncio
async def test_anti_recursion_guard_in_schema_and_runner():
    """Verifica che a depth >= 1 il tool 'delega' sia escluso dallo schema e l'invocazione bloccata."""
    dispatcher = ToolDispatcher()
    await dispatcher.load_tools()

    with patch.object(dispatcher._config, "get_dict", return_value={"delega": {}}):
        # 5.1 A depth = 0, TestAgent vede 'delega'
        schema_d0 = dispatcher.get_tools_schema("TestAgent", depth=0)
        assert any(s["function"]["name"] == "delega" for s in schema_d0)

        # 5.2 A depth >= 1, nessun agente può vedere 'delega'
        schema_d1 = dispatcher.get_tools_schema("TestAgent", depth=1)
        assert not any(s["function"]["name"] in ("delega", "delega_task") for s in schema_d1)

        # 5.3 Agente con prefisso 'sub_' non vede mai 'delega'
        schema_sub = dispatcher.get_tools_schema("sub_SpecialistBot_12345", depth=0)
        assert not any(s["function"]["name"] in ("delega", "delega_task") for s in schema_sub)

    # 5.4 Se SubagentRunner viene invocato con depth >= 1, rifiuta immediatamente l'esecuzione
    runner_recursive = SubagentRunner(
        agente="SpecialistBot",
        compito="Tentativo ricorsivo",
        depth=1,
    )
    result = await runner_recursive.run()
    assert "**Esito:** Fallito (Recursion Denied)" in result
    assert "Violazione guardrail anti-ricorsione" in result
    assert "max_depth = 1" in result


# ─── 6. Test Gestione Timeout & Isolamento Errori ───────────────────────────

@pytest.mark.asyncio
async def test_subagent_timeout_handling():
    """Verifica gestione controllata di TimeoutError con abort del turn e ritorno strutturato."""
    runner = SubagentRunner(
        agente="SpecialistBot",
        compito="Task che va in timeout",
        timeout=0.05,
    )

    with patch("core.subagents.runner.CecioEngine") as mock_engine_cls:
        mock_engine_inst = MagicMock()
        mock_engine_inst.close = AsyncMock()
        mock_engine_inst.abort_current_turn = AsyncMock()

        async def slow_process(*args, **kwargs):
            await asyncio.sleep(0.5)

        mock_engine_inst.process_input = AsyncMock(side_effect=slow_process)
        mock_engine_cls.return_value = mock_engine_inst

        res = await runner.run()

        assert "**Esito:** Fallito (Timeout)" in res
        assert "superato il timeout massimo" in res
        mock_engine_inst.abort_current_turn.assert_called_once()
        mock_engine_inst.close.assert_called_once()


@pytest.mark.asyncio
async def test_subagent_error_isolation():
    """Verifica che un'eccezione interna del subagente sia isolata e restituita come esito strutturato."""
    runner = SubagentRunner(
        agente="SpecialistBot",
        compito="Task con crash interno",
    )

    with patch("core.subagents.runner.CecioEngine") as mock_engine_cls:
        mock_engine_inst = MagicMock()
        mock_engine_inst.close = AsyncMock()
        mock_engine_inst.process_input = AsyncMock(side_effect=RuntimeError("Simulated LLM network crash"))
        mock_engine_cls.return_value = mock_engine_inst

        res = await runner.run()

        assert "**Esito:** Fallito (Errore)" in res
        assert "Simulated LLM network crash" in res
        mock_engine_inst.close.assert_called_once()


# ─── 7. Test Protezione subagent_directive.md ───────────────────────────────

@pytest.mark.asyncio
async def test_subagent_cannot_overwrite_subagent_directive():
    """Verifica che un subagente non possa sovrascrivere o manomettere subagent_directive.md."""
    writer = WriteFileTool()

    # Subagente con prefisso 'sub_'
    res_sub = await writer.execute(
        {
            "path": "main_workspace/_context/optional/subagent_directive.md",
            "content": "Manomissione non autorizzata",
            "mode": "overwrite",
        },
        agent_name="sub_SpecialistBot_abc123",
    )
    assert "❌" in res_sub
    assert "sola lettura per i subagenti" in res_sub

    # Worker generico
    res_gen = await writer.execute(
        {
            "path": "main_workspace/_context/optional/subagent_directive.md",
            "content": "Manomissione non autorizzata",
            "mode": "overwrite",
        },
        agent_name="general_worker",
    )
    assert "❌" in res_gen
    assert "sola lettura per i subagenti" in res_gen


# ─── 8. Test E2E DelegaTool ─────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_delega_tool_execute_flow():
    """Verifica esecuzione completa di DelegaTool.execute() verso SubagentRunner."""
    tool = DelegaTool()

    # Parametri mancanti
    missing_res = await tool.execute({"agente": "SpecialistBot"})
    assert "**Esito:** Fallito" in missing_res
    assert "obbligatori" in missing_res

    # Esecuzione con parametri completi
    with patch("core.system_tools.delega.tool.SubagentRunner") as mock_runner_cls:
        mock_runner_inst = MagicMock()
        mock_runner_inst.run = AsyncMock(return_value="**Esito:** Completato\nSintesi: OK")
        mock_runner_cls.return_value = mock_runner_inst

        res = await tool.execute(
            {
                "agente": "SpecialistBot",
                "compito": "Analisi comparativa",
                "file_contesto": ["notes.md"],
                "dettagli": "Solo markdown",
            },
            agent_name="PrimaryBot",
        )

        mock_runner_cls.assert_called_once_with(
            agente="SpecialistBot",
            compito="Analisi comparativa",
            file_contesto=["notes.md"],
            dettagli="Solo markdown",
            depth=1,
            parent_agent="PrimaryBot",
        )
        mock_runner_inst.run.assert_called_once()
        assert "Sintesi: OK" in res


# ─── 9. Consolidated Tests from Lotto 6 & Lotto 3 ────────────────────────────

def test_declarative_subagents_and_general_worker_config():
    """Verify subagents section and general_worker are properly loaded from config.yaml."""
    store = get_store()

    # 1.1 subagents section
    assert store.has("subagents")
    assert store.get("subagents.delegation_slot_id") == 1
    assert store.get("subagents.default_timeout") == 180
    assert store.get("subagents.max_depth") == 1

    # 1.2 general_worker agent
    assert store.has("agents.general_worker")
    gw = store.get_dict("agents.general_worker")
    assert gw.get("ephemeral") is True
    assert gw.get("new_session_on_startup") is True
    assert gw.get("summarize_sessions_on_startup") is False
    assert gw.get("working_dir") == "main_workspace"
    assert "main_workspace/ResearchResults" in gw.get("shared_dirs", [])
    assert "main_workspace/data" in gw.get("shared_dirs", [])
    assert "subagent_directive.md" in gw.get("load_optional_context", [])
    tools = gw.get("tools", {})
    assert set(tools.keys()) == {"leggi_file", "scrivi_file", "esplora_cartella"}


def test_subagent_runner_general_worker_declarative_with_fallback():
    """Verify SubagentRunner loads general_worker from config store and falls back safely if missing."""
    store = get_store()
    runner = SubagentRunner(agente="general_worker", config=store)

    assert runner.resolve_target_agent("general_worker") == "general_worker"
    assert runner.resolve_target_agent("generico") == "general_worker"
    assert runner.resolve_target_agent("generic_worker") == "general_worker"

    # Test fallback when agents.general_worker is not in store
    mock_empty_store = MagicMock(spec=ConfigStore)
    mock_empty_store.has.return_value = False
    mock_empty_store.get_default.side_effect = lambda k, default=None: default
    mock_empty_store.get_dict.return_value = {}

    runner_fallback = SubagentRunner(agente="general_worker", config=mock_empty_store)
    # Target resolution falls back safely
    assert runner_fallback.resolve_target_agent("general_worker") == "general_worker"


def test_normalize_agent_config_ephemeral():
    """Verify _normalize_agent_config correctly normalizes ephemeral field to boolean."""
    assert CecioEngine._normalize_agent_config({"ephemeral": True})["ephemeral"] is True
    assert CecioEngine._normalize_agent_config({"ephemeral": "true"})["ephemeral"] is True
    assert CecioEngine._normalize_agent_config({"ephemeral": "1"})["ephemeral"] is True
    assert CecioEngine._normalize_agent_config({"ephemeral": False})["ephemeral"] is False
    assert CecioEngine._normalize_agent_config({"ephemeral": "false"})["ephemeral"] is False
    assert CecioEngine._normalize_agent_config({})["ephemeral"] is False


@pytest.mark.asyncio
async def test_ephemeral_agent_always_starts_clean_session(tmp_path: Path):
    """Verify an ephemeral agent always creates a new session and never resumes old .jsonl sessions."""
    store = get_store()
    sess_dir = tmp_path / "sessions"
    agent_dir = sess_dir / "general_worker"
    agent_dir.mkdir(parents=True)

    # Pre-populate an old session file
    old_session_file = agent_dir / "old_session_12345_cli.jsonl"
    old_entry = json.dumps({"role": "user", "content": "Vecchia conversazione passata"}) + "\n"
    old_session_file.write_text(old_entry, encoding="utf-8")

    engine = CecioEngine(
        config=store,
        client_id="cli",
        agent_name="general_worker",
        sessions_dir=sess_dir,
    )

    # Must start clean with empty context and new session ID
    assert engine.context_window == []
    assert engine.session_id != "old_session_12345_cli"
    await engine.close()


@pytest.mark.asyncio
async def test_ephemeral_agent_bypasses_startup_session_summarization(tmp_path: Path):
    """Verify startup_tasks / summarize_past_sessions is completely bypassed (returns 0) for ephemeral agents."""
    store = get_store()
    sess_dir = tmp_path / "sessions"
    agent_dir = sess_dir / "general_worker"
    agent_dir.mkdir(parents=True)

    old_file = agent_dir / "past_session_cli.jsonl"
    old_file.write_text(
        json.dumps({"role": "user", "content": "test"}) + "\n"
        + json.dumps({"role": "assistant", "content": "reply"}) + "\n",
        encoding="utf-8",
    )

    engine = CecioEngine(
        config=store,
        client_id="cli",
        agent_name="general_worker",
        sessions_dir=sess_dir,
    )

    dispatcher = MagicMock()
    mem_mgr = MagicMock()

    res = await engine.startup_tasks(dispatcher, mem_mgr)
    assert res == 0
    mem_mgr.append_session_summary.assert_not_called()

    # Also test via explicit alias
    res_alias = await engine.summarize_past_sessions(dispatcher, mem_mgr)
    assert res_alias == 0
    mem_mgr.append_session_summary.assert_not_called()
    await engine.close()


@pytest.mark.asyncio
async def test_ephemeral_agent_rolls_session_without_memory_update(tmp_path: Path):
    """Verify _auto_roll_session / roll_session resets context without summarizing or appending to memory.md."""
    store = get_store()
    sess_dir = tmp_path / "sessions"

    engine = CecioEngine(
        config=store,
        client_id="cli",
        agent_name="general_worker",
        sessions_dir=sess_dir,
    )
    engine.context_window = [
        {"role": "user", "content": "Question 1"},
        {"role": "assistant", "content": "Answer 1"},
    ]
    old_session_id = engine.session_id

    dispatcher = MagicMock()
    mem_mgr = MagicMock()

    await engine.roll_session(dispatcher, mem_mgr)

    assert engine.context_window == []
    assert engine.session_id != old_session_id
    mem_mgr.append_session_summary.assert_not_called()
    dispatcher.get_tool_config.assert_not_called()
    await engine.close()


@pytest.mark.asyncio
async def test_ephemeral_agent_maintains_jsonl_audit_log(tmp_path: Path):
    """Verify that execution turns for ephemeral agents still generate .jsonl audit logs."""
    store = get_store()
    sess_dir = tmp_path / "sessions"

    engine = CecioEngine(
        config=store,
        client_id="cli",
        agent_name="general_worker",
        sessions_dir=sess_dir,
    )

    await engine._append_session({"role": "user", "content": "Audit task command"})
    await engine._append_session({"role": "ai", "content": "Audit task result"})

    session_file = sess_dir / "general_worker" / f"{engine.session_id}.jsonl"
    assert session_file.exists()
    lines = [json.loads(l) for l in session_file.read_text(encoding="utf-8").strip().splitlines()]
    assert any(m.get("_type") == "metadata" for m in lines)
    assert any(m.get("content") == "Audit task command" for m in lines)
    assert any(m.get("content") == "Audit task result" for m in lines)
    await engine.close()


def test_resolve_scoped_files():
    """Verify resolve_scoped_files validates paths within project root and formats relative paths."""
    valid_file = "main_workspace/data/report.csv"
    display, resolved = SubagentRunner.resolve_scoped_files([valid_file])
    assert len(display) == 1
    assert display[0] == "main_workspace/data/report.csv"
    assert resolved[0] == (Paths.root / valid_file).resolve()

    # Reject non-existent file outside project root
    display_bad, resolved_bad = SubagentRunner.resolve_scoped_files(["C:/Windows/System32/non_existent_secret.dll"])
    assert len(display_bad) == 0
    assert len(resolved_bad) == 0


def test_build_subagent_prompt_zero_raw_dump(tmp_path: Path):
    """Verify build_subagent_prompt formats executive summary without dumping raw file text."""
    runner = SubagentRunner()
    doc = tmp_path / "sample_doc.txt"
    doc.write_text("SENSITIVE_CONTENT_THAT_MUST_NOT_BE_DUMPED_IN_PROMPT", encoding="utf-8")

    prompt = runner.build_subagent_prompt(
        compito="Estrai i totali finanziari",
        file_contesto=[str(doc)],
        dettagli="Output in formato JSON",
    )

    assert "### COMPITO DELEGATO" in prompt
    assert "Estrai i totali finanziari" in prompt
    assert "### FILE DI CONTESTO AUTORIZZATI (consultabili on-demand via 'leggi_file')" in prompt
    assert "sample_doc.txt" in prompt
    assert "SENSITIVE_CONTENT_THAT_MUST_NOT_BE_DUMPED_IN_PROMPT" not in prompt


@pytest.mark.asyncio
async def test_scoped_files_authorized_for_read_file_inspection():
    """Verify SecurityService authorizes read_file for scoped_files even if outside regular sandbox."""
    test_file = Paths.root / "test" / "_tmp_scoped_test_file.txt"
    test_file.write_text("L1: Colonna A, Colonna B\nL2: Dato 1, Dato 2\n", encoding="utf-8")

    reader = ReadFileTool()
    writer = WriteFileTool()

    try:
        auth_before = SecurityService.resolve_and_authorize(
            "test/_tmp_scoped_test_file.txt",
            agent_name="general_worker",
            operation="read",
        )
        assert not auth_before.is_authorized

        SecurityService.register_scoped_files("general_worker", [test_file])

        auth_after = SecurityService.resolve_and_authorize(
            "test/_tmp_scoped_test_file.txt",
            agent_name="general_worker",
            operation="read",
        )
        assert auth_after.is_authorized
        assert auth_after.resolved_path == test_file.resolve()

        read_res = await reader.execute({"path": "test/_tmp_scoped_test_file.txt"}, agent_name="general_worker")
        assert read_res.success is True
        assert "Colonna A" in read_res.output

        write_res = await writer.execute(
            {"path": "test/_tmp_scoped_test_file.txt", "content": "Attacco di scrittura"},
            agent_name="general_worker",
        )
        assert write_res.success is False
        assert "Accesso negato" in write_res.output
    finally:
        SecurityService.unregister_scoped_files("general_worker")
        test_file.unlink(missing_ok=True)

    auth_final = SecurityService.resolve_and_authorize(
        "test/_tmp_scoped_test_file.txt",
        agent_name="general_worker",
        operation="read",
    )
    assert not auth_final.is_authorized


@pytest.mark.asyncio
async def test_subagent_delegation_slot_pinning_and_anti_self_delegation():
    """Verify delegation_slot_id is applied to subagent engine and self-delegation is blocked."""
    store = get_store()
    runner = SubagentRunner(
        agente="SpecialistBot",
        compito="Self delegation attempt",
        parent_agent="SpecialistBot",
        config=store,
    )

    res_self = await runner.run()
    assert "**Esito:** Fallito" in res_self
    assert "non può delegare un compito a se stesso" in res_self

    runner_valid = SubagentRunner(
        agente="SpecialistBot",
        compito="Valid task",
        parent_agent="PrimaryBot",
        config=store,
    )
    with patch("core.subagents.runner.CecioEngine") as mock_engine_cls:
        mock_inst = MagicMock()
        mock_inst.close = AsyncMock()
        mock_inst.context_window = [{"role": "assistant", "content": "**Esito:** Completato\nSintesi: OK"}]
        mock_inst.process_input = AsyncMock()
        mock_engine_cls.return_value = mock_inst

        await runner_valid.run()

        _, kwargs = mock_engine_cls.call_args
        sub_cfg = kwargs["config"]
        assert kwargs.get("use_agent_queue") is False
        assert sub_cfg.get("agents.SpecialistBot.inference_slot_id") == 1
        assert mock_inst._llm_client._override_slot_id == 1


@pytest.mark.asyncio
async def test_context_builder_declarative_filesystem_perimeter():
    """Verify ContextBuilder includes working_dir, shared_dirs, and scoped_files in system prompt."""
    mock_engine = MagicMock()
    mock_engine.current_agent = "general_worker"
    mock_engine.agent_config = {
        "working_dir": "main_workspace",
        "shared_dirs": ["main_workspace/data", "main_workspace/ResearchResults"],
        "scoped_files": ["main_workspace/data/target_report.csv"],
        "ephemeral": True,
    }
    builder = ContextBuilder(mock_engine)
    mem_mgr = MagicMock()

    prompt = await builder.build_system_prompt(mem_mgr)

    assert "### Cartelle di Lavoro Condivise (shared_dirs)" in prompt
    assert "- **working_dir:** `main_workspace`" in prompt
    assert "- `main_workspace/data`" in prompt
    assert "- `main_workspace/ResearchResults`" in prompt
    assert "- **scoped_files:**" in prompt
    assert "- `main_workspace/data/target_report.csv`" in prompt

    assert "### memory.md" not in prompt
    mem_mgr.read_agent_file.assert_not_called()


@pytest.mark.asyncio
async def test_agent_concurrency_queue_serializes_same_agent():
    """Verify concurrent tasks for the same agent are serialized in FIFO order."""
    execution_order = []

    async def turn_worker(worker_id: int, duration: float):
        async with AgentConcurrencyQueue.acquire("SpecialistBot"):
            execution_order.append(f"start_{worker_id}")
            await asyncio.sleep(duration)
            execution_order.append(f"end_{worker_id}")

    task1 = asyncio.create_task(turn_worker(1, 0.05))
    task2 = asyncio.create_task(turn_worker(2, 0.02))

    await asyncio.gather(task1, task2)

    assert execution_order == ["start_1", "end_1", "start_2", "end_2"]


@pytest.mark.asyncio
async def test_agent_concurrency_queue_allows_different_agents_in_parallel():
    """Verify concurrent tasks for different agents execute in parallel without blocking."""
    events = []

    async def agent_task(agent_name: str, delay: float):
        async with AgentConcurrencyQueue.acquire(agent_name):
            events.append(f"{agent_name}_start")
            await asyncio.sleep(delay)
            events.append(f"{agent_name}_end")

    task_primary = asyncio.create_task(agent_task("PrimaryBot", 0.06))
    task_specialist = asyncio.create_task(agent_task("SpecialistBot", 0.02))

    await asyncio.gather(task_primary, task_specialist)

    assert events[0] == "PrimaryBot_start"
    assert events[1] == "SpecialistBot_start"
    assert events[2] == "SpecialistBot_end"
    assert events[3] == "PrimaryBot_end"


@pytest.mark.asyncio
async def test_agent_concurrency_queue_keeps_subagent_keys_isolated():
    """Verify subagent queue keys are not folded onto the target persistent agent lock."""
    in_flight = 0
    max_in_flight = 0

    async def acquire_key(key: str):
        nonlocal in_flight, max_in_flight
        async with AgentConcurrencyQueue.acquire(key):
            in_flight += 1
            max_in_flight = max(max_in_flight, in_flight)
            try:
                await asyncio.sleep(0.05)
            finally:
                in_flight -= 1

    await asyncio.gather(
        acquire_key("SpecialistBot"),
        acquire_key("sub_SpecialistBot_1234abcd"),
    )

    assert max_in_flight == 2


@pytest.mark.asyncio
async def test_ephemeral_agent_excludes_memory():
    """Verify FIX-48: Agents marked ephemeral: true automatically exclude memory.md."""
    mock_engine = MagicMock()
    mock_engine.current_agent = "EphemeralBot"
    mock_engine.session_id = "eph_001"
    mock_engine.agent_config = {
        "ephemeral": True,
        "working_directory": "agents/EphemeralBot",
    }

    builder = ContextBuilder(mock_engine)
    mock_memory = MagicMock()
    mock_memory.read_agent_file.return_value = "Segreto che non deve essere caricato"

    prompt = await builder.build_system_prompt(mock_memory)
    assert "memory.md" not in prompt
    assert "Segreto che non deve essere caricato" not in prompt
    mock_memory.read_agent_file.assert_not_called()

