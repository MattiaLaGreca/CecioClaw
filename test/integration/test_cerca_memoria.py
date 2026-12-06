"""Unit tests for M2.4 — Tool cerca_memoria (Historical Recall / Memory Search).

Verifies:
  1. BaseTool inheritance, name, parameters schema and function calling exposure.
  2. Aliases registration ('recall', 'memory_search') in ToolLoader and ToolDispatcher.
  3. CLI arguments parsing (handling queries, quotes, --limit, -l, -n).
  4. Search and ranking logic across *.summary.md, *.jsonl, *.jsonl.summarized.
  5. Agent isolation and security boundary (prevent cross-agent context leakage).
"""

import json
import pytest
from pathlib import Path
from unittest.mock import patch

from core.common import Paths
from core.dispatcher.base_tool import BaseTool
from core.dispatcher.dispatcher import ToolDispatcher
from core.dispatcher.tool_loader import load_all_tools
from core.system_tools.cerca_memoria.tool import CercaMemoriaTool


# ---------------------------------------------------------------------------
# 1. BaseTool & Metadata
# ---------------------------------------------------------------------------

def test_cerca_memoria_tool_metadata():
    """Verifica la corretta sottoclasse BaseTool, nome e parametri OpenAI."""
    tool = CercaMemoriaTool()
    assert isinstance(tool, BaseTool)
    assert tool.name == "cerca_memoria"
    assert tool.alias == "recall"
    assert len(tool.description) > 20

    # Verifica che NON sia nascosto dal dispatcher
    assert not getattr(tool, "system_only", False)
    assert not getattr(tool, "exclude_from_schema", False)

    params = tool.parameters
    assert params["type"] == "object"
    assert "query" in params["properties"]
    assert params["properties"]["query"]["type"] == "string"
    assert "limit" in params["properties"]
    assert params["properties"]["limit"]["type"] == "integer"
    assert "query" in params["required"]


# ---------------------------------------------------------------------------
# 2. Tool Loader & Aliases
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_loader_registers_cerca_memoria_and_aliases():
    """Verifica che il loader registri il tool e gli alias 'recall' e 'memory_search'."""
    dispatcher = ToolDispatcher()
    await load_all_tools(dispatcher)

    # Tool canonico
    cfg = dispatcher.get_tool_config("cerca_memoria")
    assert cfg is not None
    assert cfg.name == "cerca_memoria"
    assert isinstance(cfg.tool_instance, CercaMemoriaTool)

    # Alias 'recall'
    alias_recall = dispatcher.get_tool_config("recall")
    assert alias_recall is not None
    assert alias_recall is cfg

    # Alias 'memory_search'
    alias_memsearch = dispatcher.get_tool_config("memory_search")
    assert alias_memsearch is not None
    assert alias_memsearch is cfg


@pytest.mark.asyncio
async def test_dispatcher_exposes_cerca_memoria_schema_for_enabled_agents():
    """Verifica che cerca_memoria sia presente nello schema function calling per gli agenti abilitati."""
    dispatcher = ToolDispatcher()
    await load_all_tools(dispatcher)

    with patch.object(dispatcher._config, "get_dict", return_value={"cerca_memoria": {}}):
        schemas = dispatcher.get_tools_schema("TestAgent")
        tool_names = [s["function"]["name"] for s in schemas]
        assert "cerca_memoria" in tool_names, "cerca_memoria deve essere esposto per TestAgent"

        cm_schema = next(s for s in schemas if s["function"]["name"] == "cerca_memoria")
        assert cm_schema["type"] == "function"
        assert cm_schema["function"]["parameters"]["type"] == "object"
        assert "query" in cm_schema["function"]["parameters"]["properties"]


# ---------------------------------------------------------------------------
# 3. CLI Argument Parsing
# ---------------------------------------------------------------------------

def test_parse_cli_args_formats():
    """Verifica che parse_cli_args gestisca correttamente vari input CLI."""
    tool = CercaMemoriaTool()

    # Query semplice senza flag
    res1 = tool.parse_cli_args("peluche zoo")
    assert res1 == {"query": "peluche zoo", "limit": 3}

    # Query con virgolette e flag --limit
    res2 = tool.parse_cli_args('"caffè espresso" --limit 5')
    assert res2 == {"query": "caffè espresso", "limit": 5}

    # Flag compatto -l
    res3 = tool.parse_cli_args("server backup raspberry -l 2")
    assert res3 == {"query": "server backup raspberry", "limit": 2}

    # Flag formato --limit=4
    res4 = tool.parse_cli_args("decisione architettura --limit=4")
    assert res4 == {"query": "decisione architettura", "limit": 4}

    # Input come lista di token
    res5 = tool.parse_cli_args(["progetto", "alpha", "-n", "1"])
    assert res5 == {"query": "progetto alpha", "limit": 1}

    # Input come dizionario strutturato
    res6 = tool.parse_cli_args({"query": "fattura notaio", "limit": "8"})
    assert res6 == {"query": "fattura notaio", "limit": 8}


# ---------------------------------------------------------------------------
# 4. Search & Ranking Execution
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_search_memory_in_summary_and_jsonl(tmp_path):
    """Verifica la ricerca su file .summary.md, .jsonl e .jsonl.summarized con ranking."""
    tool = CercaMemoriaTool()

    # Prepara cartella sessioni isolata per l'agente
    sessions_root = tmp_path / "sessions"
    agent_dir = sessions_root / "TestAgent"
    agent_dir.mkdir(parents=True)

    # 1. Crea un file di sintesi .summary.md
    summary_file = agent_dir / "2026-09-01_10-00-00.summary.md"
    summary_file.write_text(
        "# Sommario Sessione 2026-09-01\n\n"
        "Decisione chiave: abbiamo adottato SQLite come motore per la persistenza locale rapida.\n"
        "Configurato anche il retention policy delle sessioni a 30 giorni.",
        encoding="utf-8"
    )

    # 2. Crea un file di log .jsonl
    jsonl_file = agent_dir / "2026-09-02_14-30-00.jsonl"
    jsonl_file.write_text(
        json.dumps({"role": "user", "content": "Come configuriamo il server raspberry?"}) + "\n" +
        json.dumps({"role": "assistant", "content": "Abbiamo installato il demone di monitoraggio sul raspberry per il backup automatico."}) + "\n",
        encoding="utf-8"
    )

    # 3. Crea un file archiviato .jsonl.summarized
    summarized_file = agent_dir / "2026-09-03_18-00-00.jsonl.summarized"
    summarized_file.write_text(
        json.dumps({"role": "user", "content": "Ti piace il caffè espresso o americano?"}) + "\n" +
        json.dumps({"role": "assistant", "content": "Preferisco sempre il caffè espresso tostato scuro."}) + "\n",
        encoding="utf-8"
    )

    with patch.object(Paths, "sessions", sessions_root):
        # Ricerca termine presente in summary.md
        out_summary = await tool.execute({"query": "sqlite persistenza"}, agent_name="TestAgent")
        assert "2026-09-01_10-00-00" in out_summary
        assert "Riassunto Sessione" in out_summary
        assert "SQLite" in out_summary

        # Ricerca termine presente in log .jsonl
        out_jsonl = await tool.execute({"query": "raspberry backup"}, agent_name="TestAgent")
        assert "2026-09-02_14-30-00" in out_jsonl
        assert "Log Sessione" in out_jsonl
        assert "raspberry" in out_jsonl.lower()

        # Ricerca termine presente in file .jsonl.summarized
        out_summarized = await tool.execute({"query": "caffè espresso"}, agent_name="TestAgent")
        assert "2026-09-03_18-00-00" in out_summarized
        assert "caffè espresso" in out_summarized.lower()

        # Ricerca per termine inesistente
        out_empty = await tool.execute({"query": "parola_inesistente_xyz_123"}, agent_name="TestAgent")
        assert "Nessun riscontro trovato per 'parola_inesistente_xyz_123' nelle sessioni storiche di TestAgent." in out_empty

        # Query vuota
        out_no_query = await tool.execute({"query": ""}, agent_name="TestAgent")
        assert "❌ Specificare una query" in out_no_query


@pytest.mark.asyncio
async def test_search_ranking_prioritizes_summary_over_raw_log(tmp_path):
    """Verifica che i file di sommario .summary.md abbiano priorità di ranking a parità di tema."""
    tool = CercaMemoriaTool()
    sessions_root = tmp_path / "sessions"
    agent_dir = sessions_root / "TestAgent"
    agent_dir.mkdir(parents=True)

    # File log grezzo con menzione
    log_file = agent_dir / "sess_log.jsonl"
    log_file.write_text(
        json.dumps({"role": "assistant", "content": "Abbiamo parlato del progetto Talpa per ricerca profonda."}) + "\n",
        encoding="utf-8"
    )

    # File sommario con menzione analoga
    sum_file = agent_dir / "sess_sum.summary.md"
    sum_file.write_text(
        "Sintesi: avviato il progetto Talpa dedicato ad analisi approfondite.",
        encoding="utf-8"
    )

    with patch.object(Paths, "sessions", sessions_root):
        out = await tool.execute({"query": "progetto Talpa", "limit": 2}, agent_name="TestAgent")
        lines = [line for line in out.splitlines() if line.strip().startswith("1.")]
        assert len(lines) == 1
        # La prima voce posizionata al n.1 deve essere il riassunto
        assert "Riassunto Sessione" in lines[0] or "sess_sum" in out.splitlines()[0:5]


# ---------------------------------------------------------------------------
# 5. Agent Isolation & Security Boundary
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_agent_isolation(tmp_path):
    """Verifica che la ricerca per un agente non restituisca mai dati di altri agenti."""
    tool = CercaMemoriaTool()
    sessions_root = tmp_path / "sessions"

    # AgentOne session
    agent_one_dir = sessions_root / "AgentOne"
    agent_one_dir.mkdir(parents=True)
    (agent_one_dir / "sess_one.summary.md").write_text(
        "Codice segreto di AgentOne: CHIAVE-ONE-8899.",
        encoding="utf-8"
    )

    # AgentTwo session
    agent_two_dir = sessions_root / "AgentTwo"
    agent_two_dir.mkdir(parents=True)
    (agent_two_dir / "sess_two.summary.md").write_text(
        "Codice segreto di AgentTwo: CHIAVE-TWO-1122.",
        encoding="utf-8"
    )

    with patch.object(Paths, "sessions", sessions_root):
        # AgentOne cerca 'CHIAVE'
        res_one = await tool.execute({"query": "CHIAVE"}, agent_name="AgentOne")
        assert "CHIAVE-ONE-8899" in res_one
        assert "CHIAVE-TWO-1122" not in res_one

        # AgentTwo cerca 'CHIAVE'
        res_two = await tool.execute({"query": "CHIAVE"}, agent_name="AgentTwo")
        assert "CHIAVE-TWO-1122" in res_two
        assert "CHIAVE-ONE-8899" not in res_two

        # Tentativo di traversal
        res_traversal = await tool.execute({"query": "CHIAVE"}, agent_name="../AgentTwo")
        assert "❌ Accesso negato" in res_traversal or "Nessun riscontro" in res_traversal
