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
from pathlib import Path
from unittest.mock import AsyncMock, patch, MagicMock
import pytest

from core.common import Paths
from core.common.exceptions import SecurityAccessDeniedError
from core.config import ConfigStore, get_store, reset_store
from core.dispatcher import ToolDispatcher
from core.dispatcher.tool_config import ToolConfig
from core.subagents.runner import SubagentRunner, SubagentConfigStore
from core.system_tools.delega.tool import DelegaTool
from core.system_tools.write_file.tool import WriteFileTool


@pytest.fixture(autouse=True)
def fresh_store():
    reset_store()
    yield
    reset_store()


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

    # 1.3 Presenza nello schema tool di BradiBot
    schemas = dispatcher.get_tools_schema("BradiBot")
    exposed_names = {s["function"]["name"] for s in schemas}
    assert "delega" in exposed_names


def test_delega_parse_cli_args():
    """Verifica il parsing degli argomenti da riga di comando per il tool delega."""
    tool = DelegaTool()

    # Dict input
    d_input = {
        "agente": "TalpaBot",
        "compito": "Analisi mercato AI",
        "file_contesto": ["main_workspace/data/test.txt"],
        "dettagli": "Formato tabella",
    }
    parsed = tool.parse_cli_args(d_input)
    assert parsed["agente"] == "TalpaBot"
    assert parsed["compito"] == "Analisi mercato AI"
    assert parsed["file_contesto"] == ["main_workspace/data/test.txt"]
    assert parsed["dettagli"] == "Formato tabella"

    # String input con opzioni
    cli_str = 'TalpaBot "Ricerca deep su Qwen" --context notes.md -d "Salva in ResearchResults"'
    parsed_cli = tool.parse_cli_args(cli_str)
    assert parsed_cli["agente"] == "TalpaBot"
    assert "Ricerca deep su Qwen" in parsed_cli["compito"]
    assert parsed_cli["file_contesto"] == ["notes.md"]
    assert parsed_cli["dettagli"] == "Salva in ResearchResults"


# ─── 2. Test Delega a Specialista (TalpaBot) ────────────────────────────────

@pytest.mark.asyncio
async def test_subagent_runner_specialist_talpa():
    """Verifica delega a TalpaBot con client_id 'sub_TalpaBot_*', isolamento ed estrazione sintesi."""
    expected_synthesis = (
        "**Esito:** Completato\n"
        "**Sintesi Esecutiva:** Ricerca completata con successo.\n"
        "**Dati / Dettagli Chiave:** Trovati 5 benchmark rilevanti.\n"
        "**File Generati / Modificati:** main_workspace/ResearchResults/report.md"
    )

    runner = SubagentRunner(
        agente="TalpaBot",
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
        assert kwargs["agent_name"] == "TalpaBot"
        assert kwargs["client_id"].startswith("sub_TalpaBot_")

        # Verifica configurazione isolata (delega esclusa per TalpaBot subagente)
        sub_cfg = kwargs["config"]
        talpa_tools = sub_cfg.get_dict("agents.TalpaBot.tools")
        assert "delega" not in talpa_tools
        assert "delega_task" not in talpa_tools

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
        assert set(worker_tools.keys()) == {"read_file", "write_file", "list_directory"}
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
    assert "### FILE DI CONTESTO AUTORIZZATI (consultabili on-demand via 'read_file')" in prompt
    assert "appunti_tecnici.txt" in prompt
    assert "CONTENUTO_SPECIALE_DI_PROVA_12345" not in prompt


# ─── 5. Test Anti-Ricorsione (max_depth = 1) ────────────────────────────────

@pytest.mark.asyncio
async def test_anti_recursion_guard_in_schema_and_runner():
    """Verifica che a depth >= 1 il tool 'delega' sia escluso dallo schema e l'invocazione bloccata."""
    dispatcher = ToolDispatcher()
    await dispatcher.load_tools()

    # 5.1 A depth = 0, BradiBot vede 'delega'
    schema_d0 = dispatcher.get_tools_schema("BradiBot", depth=0)
    assert any(s["function"]["name"] == "delega" for s in schema_d0)

    # 5.2 A depth >= 1, nessun agente può vedere 'delega'
    schema_d1 = dispatcher.get_tools_schema("BradiBot", depth=1)
    assert not any(s["function"]["name"] in ("delega", "delega_task") for s in schema_d1)

    # 5.3 Agente con prefisso 'sub_' non vede mai 'delega'
    schema_sub = dispatcher.get_tools_schema("sub_TalpaBot_12345", depth=0)
    assert not any(s["function"]["name"] in ("delega", "delega_task") for s in schema_sub)

    # 5.4 Se SubagentRunner viene invocato con depth >= 1, rifiuta immediatamente l'esecuzione
    runner_recursive = SubagentRunner(
        agente="TalpaBot",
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
        agente="TalpaBot",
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
        agente="TalpaBot",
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
        agent_name="sub_TalpaBot_abc123",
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
    missing_res = await tool.execute({"agente": "TalpaBot"})
    assert "**Esito:** Fallito" in missing_res
    assert "obbligatori" in missing_res

    # Esecuzione con parametri completi
    with patch("core.system_tools.delega.tool.SubagentRunner") as mock_runner_cls:
        mock_runner_inst = MagicMock()
        mock_runner_inst.run = AsyncMock(return_value="**Esito:** Completato\nSintesi: OK")
        mock_runner_cls.return_value = mock_runner_inst

        res = await tool.execute(
            {
                "agente": "TalpaBot",
                "compito": "Analisi comparativa",
                "file_contesto": ["notes.md"],
                "dettagli": "Solo markdown",
            },
            agent_name="BradiBot",
        )

        mock_runner_cls.assert_called_once_with(
            agente="TalpaBot",
            compito="Analisi comparativa",
            file_contesto=["notes.md"],
            dettagli="Solo markdown",
            depth=1,
            parent_agent="BradiBot",
        )
        mock_runner_inst.run.assert_called_once()
        assert "Sintesi: OK" in res
