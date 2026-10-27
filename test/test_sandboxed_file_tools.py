"""Unit tests for M2.5 — Sandboxed File Tools (read_file, write_file, list_directory).

Verifies:
  1. BaseTool inheritance, name, parameters schema, and function calling exposure.
  2. Aliases registration ('ls', 'dir' for list_directory) in ToolLoader and ToolDispatcher.
  3. CLI arguments parsing for read_file, write_file, and list_directory.
  4. read_file: numbered line pagination (L<N>: ...), offset/limit, non-existent, directory checks.
  5. write_file: overwrite, append, surgical line replacement (replace_lines), parent dir creation.
  6. list_directory: flat listing, recursive tree traversal with max_depth, icon/size formatting.
  7. Strict SecurityGuard enforcement across all three tools:
     - Blocco Contabilità (main_workspace/Contabilità, main_workspace/data/Contabilità)
     - Blocco System & Secrets (config.yaml, .env*, .git, .backups)
     - Anti-Path Traversal (../)
     - Rifiuto Percorsi Fuori Root
     - Sandbox Agente (working_dir e shared_dirs isolation)
"""

import pytest
from pathlib import Path

from core.common import Paths
from core.dispatcher.base_tool import BaseTool
from core.dispatcher.dispatcher import ToolDispatcher
from core.dispatcher.tool_loader import load_all_tools
from core.system_tools.read_file.tool import ReadFileTool
from core.system_tools.write_file.tool import WriteFileTool
from core.system_tools.list_directory.tool import ListDirectoryTool


# ---------------------------------------------------------------------------
# 1. BaseTool Conformity & Metadata
# ---------------------------------------------------------------------------

def test_file_tools_metadata_and_inheritance():
    """Verifica la corretta sottoclasse BaseTool, nomi e schemi parametri OpenAI."""
    rf = ReadFileTool()
    wf = WriteFileTool()
    ld = ListDirectoryTool()

    for tool in (rf, wf, ld):
        assert isinstance(tool, BaseTool)
        assert len(tool.description) > 20
        assert not getattr(tool, "system_only", False)
        assert not getattr(tool, "exclude_from_schema", False)

    # ReadFileTool
    assert rf.name == "read_file"
    assert "path" in rf.parameters["properties"]
    assert "offset" in rf.parameters["properties"]
    assert "limit" in rf.parameters["properties"]
    assert "path" in rf.parameters["required"]

    # WriteFileTool
    assert wf.name == "write_file"
    assert "path" in wf.parameters["properties"]
    assert "content" in wf.parameters["properties"]
    assert "mode" in wf.parameters["properties"]
    assert set(wf.parameters["required"]) == {"path", "content"}

    # ListDirectoryTool
    assert ld.name == "list_directory"
    assert ld.alias == "ls"
    assert "path" in ld.parameters["properties"]
    assert "recursive" in ld.parameters["properties"]
    assert "max_depth" in ld.parameters["properties"]


# ---------------------------------------------------------------------------
# 2. Tool Loader, Aliases & Dispatcher Exposure
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_loader_registers_file_tools_and_aliases():
    """Verifica che il loader registri read_file, write_file, list_directory e gli alias 'ls' e 'dir'."""
    dispatcher = ToolDispatcher()
    await load_all_tools(dispatcher)

    # Tool registrati nel dispatcher
    assert dispatcher.get_tool_config("read_file") is not None
    assert dispatcher.get_tool_config("write_file") is not None
    assert dispatcher.get_tool_config("list_directory") is not None

    # Alias registrati
    assert dispatcher.command_aliases.get("ls") == "list_directory"
    assert dispatcher.command_aliases.get("dir") == "list_directory"

    # Esposizione schema per gli agenti abilitati in config.yaml (BradiBot e RiccBot)
    bradi_schemas = dispatcher.get_tools_schema("BradiBot")
    bradi_names = {s["function"]["name"] for s in bradi_schemas}
    assert "read_file" in bradi_names
    assert "write_file" in bradi_names
    assert "list_directory" in bradi_names

    ricc_schemas = dispatcher.get_tools_schema("RiccBot")
    ricc_names = {s["function"]["name"] for s in ricc_schemas}
    assert "read_file" in ricc_names
    assert "write_file" in ricc_names
    assert "list_directory" in ricc_names


# ---------------------------------------------------------------------------
# 3. Parsing Argomenti CLI
# ---------------------------------------------------------------------------

def test_parse_cli_args_all_tools():
    """Verifica il parsing flessibile di stringhe e flag da CLI o chat."""
    rf = ReadFileTool()
    wf = WriteFileTool()
    ld = ListDirectoryTool()

    # read_file
    r_res = rf.parse_cli_args("notes.md --offset 10 --limit 50")
    assert r_res == {"path": "notes.md", "offset": 10, "limit": 50}

    r_res_short = rf.parse_cli_args('"main_workspace/data/log.txt" -o 5 -l 25')
    assert r_res_short == {"path": "main_workspace/data/log.txt", "offset": 5, "limit": 25}

    # write_file
    w_res = wf.parse_cli_args('app.py "print(\'hello\')"')
    assert w_res["path"] == "app.py"
    assert w_res["content"] == "print('hello')"
    assert w_res["mode"] == "overwrite"

    w_res_append = wf.parse_cli_args('log.txt --append "Nuova riga"')
    assert w_res_append["mode"] == "append"
    assert w_res_append["content"] == "Nuova riga"

    w_res_replace = wf.parse_cli_args('todo.md --mode replace_lines --start-line 3 --end-line 6 "Nuovo task"')
    assert w_res_replace["mode"] == "replace_lines"
    assert w_res_replace["start_line"] == 3
    assert w_res_replace["end_line"] == 6
    assert w_res_replace["content"] == "Nuovo task"

    # list_directory
    l_res_default = ld.parse_cli_args("")
    assert l_res_default == {"path": ".", "recursive": False, "max_depth": 2}

    l_res_flags = ld.parse_cli_args("main_workspace/data -r -d 4")
    assert l_res_flags == {"path": "main_workspace/data", "recursive": True, "max_depth": 4}


# ---------------------------------------------------------------------------
# 4. ReadFileTool Functional Tests
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_read_file_execution(tmp_path):
    """Verifica lettura corretta, numerazione righe e paginazione."""
    rf = ReadFileTool()
    agent = "BradiBot"

    # Creiamo un file di test all'interno della sandbox di BradiBot
    test_dir = Paths.root / "agents" / agent
    test_dir.mkdir(parents=True, exist_ok=True)
    test_file = test_dir / "test_read_pagination.txt"

    lines = [f"Riga {i} di contenuto" for i in range(1, 21)]
    test_file.write_text("\n".join(lines), encoding="utf-8")

    try:
        # 1. Lettura completa prime 5 righe
        res = await rf.execute({"path": "test_read_pagination.txt", "offset": 1, "limit": 5}, agent_name=agent)
        assert "📄 File: 'test_read_pagination.txt' (righe 1-5 di 20):" in res
        assert "L1: Riga 1 di contenuto" in res
        assert "L5: Riga 5 di contenuto" in res
        assert "L6:" not in res
        assert "Altre 15 righe disponibili. Usa offset=6" in res

        # 2. Paginazione intermedia
        res_mid = await rf.execute({"path": "test_read_pagination.txt", "offset": 18, "limit": 5}, agent_name=agent)
        assert "(righe 18-20 di 20)" in res_mid
        assert "L18: Riga 18 di contenuto" in res_mid
        assert "L20: Riga 20 di contenuto" in res_mid
        assert "Altre" not in res_mid

        # 3. Offset oltre la fine
        res_beyond = await rf.execute({"path": "test_read_pagination.txt", "offset": 50, "limit": 5}, agent_name=agent)
        assert "⚠️ Offset 50 oltre la fine del file" in res_beyond

        # 4. File inesistente
        res_none = await rf.execute({"path": "non_esiste_affatto.txt"}, agent_name=agent)
        assert "❌ File non trovato" in res_none

        # 5. Tentativo di leggere una directory
        res_dir = await rf.execute({"path": "."}, agent_name=agent)
        assert "❌ Il percorso" in res_dir and "è una cartella" in res_dir

    finally:
        if test_file.exists():
            test_file.unlink()


# ---------------------------------------------------------------------------
# 5. WriteFileTool Functional Tests
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_write_file_execution():
    """Verifica modalità overwrite, append, replace_lines e creazione automatica cartelle."""
    wf = WriteFileTool()
    agent = "BradiBot"

    sub_dir = Paths.root / "agents" / agent / "sub_sandbox_test"
    target = sub_dir / "test_write.txt"

    try:
        # 1. Overwrite con creazione cartella annidata automatica
        res_ow = await wf.execute({
            "path": f"sub_sandbox_test/test_write.txt",
            "content": "Prima riga\nSeconda riga\nTerza riga",
            "mode": "overwrite"
        }, agent_name=agent)
        assert "✅ File 'sub_sandbox_test/test_write.txt' scritto con successo in modalità overwrite" in res_ow
        assert target.exists()
        assert target.read_text(encoding="utf-8") == "Prima riga\nSeconda riga\nTerza riga"

        # 2. Append
        res_app = await wf.execute({
            "path": f"sub_sandbox_test/test_write.txt",
            "content": "Quarta riga",
            "mode": "append"
        }, agent_name=agent)
        assert "✅ Contenuto accodato con successo" in res_app
        assert target.read_text(encoding="utf-8") == "Prima riga\nSeconda riga\nTerza riga\nQuarta riga"

        # 3. Replace lines (sostituzione righe 2 e 3)
        res_rep = await wf.execute({
            "path": f"sub_sandbox_test/test_write.txt",
            "content": "Nuova riga centrale",
            "mode": "replace_lines",
            "start_line": 2,
            "end_line": 3
        }, agent_name=agent)
        assert "✅ Righe 2-3 sostituite con successo" in res_rep
        lines_now = target.read_text(encoding="utf-8").splitlines()
        assert lines_now == ["Prima riga", "Nuova riga centrale", "Quarta riga"]

    finally:
        if target.exists():
            target.unlink()
        if sub_dir.exists():
            sub_dir.rmdir()


# ---------------------------------------------------------------------------
# 6. ListDirectoryTool Functional Tests
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_list_directory_execution():
    """Verifica listing piatto e ricorsivo ad albero con icone e conteggi."""
    ld = ListDirectoryTool()
    agent = "BradiBot"

    base_dir = Paths.root / "agents" / agent / "sub_list_test"
    sub1 = base_dir / "cartella_a"
    sub2 = base_dir / "cartella_b"
    sub1.mkdir(parents=True, exist_ok=True)
    sub2.mkdir(parents=True, exist_ok=True)

    f1 = base_dir / "file1.txt"
    f2 = sub1 / "nested_file.md"
    f1.write_text("Hello CecioClaw", encoding="utf-8")
    f2.write_text("Contenuto markdown", encoding="utf-8")

    try:
        # 1. Listing piatto (default)
        res_flat = await ld.execute({"path": "sub_list_test", "recursive": False}, agent_name=agent)
        assert "📂 Contenuto di 'sub_list_test'" in res_flat
        assert "📁 cartella_a/" in res_flat
        assert "📁 cartella_b/" in res_flat
        assert "📄 file1.txt" in res_flat
        assert "nested_file.md" not in res_flat

        # 2. Listing ricorsivo
        res_rec = await ld.execute({"path": "sub_list_test", "recursive": True, "max_depth": 2}, agent_name=agent)
        assert "📂 Albero cartelle per 'sub_list_test'" in res_rec
        assert "📁 cartella_a/" in res_rec
        assert "📄 nested_file.md" in res_rec
        assert "Totale:" in res_rec

        # 3. Path inesistente
        res_err = await ld.execute({"path": "cartella_fantasma"}, agent_name=agent)
        assert "❌ Cartella non trovata" in res_err

    finally:
        if f2.exists():
            f2.unlink()
        if f1.exists():
            f1.unlink()
        if sub1.exists():
            sub1.rmdir()
        if sub2.exists():
            sub2.rmdir()
        if base_dir.exists():
            base_dir.rmdir()


# ---------------------------------------------------------------------------
# 7. Invalicabilità Sicurezza & Blocchi Sandbox (Tutti i Tool)
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_security_blocks_contabilita():
    """Tentativi di accesso a Contabilità devono essere rigorosamente respinti in tutti i tool."""
    rf = ReadFileTool()
    wf = WriteFileTool()
    ld = ListDirectoryTool()
    agent = "BradiBot"

    targets = [
        "main_workspace/Contabilità",
        "main_workspace/Contabilità/transactions.csv",
        "main_workspace/data/Contabilità",
        "main_workspace/data/Contabilità/state.json",
        "main_workspace/data/../Contabilità/secret.txt"
    ]

    for target in targets:
        # read_file
        res_r = await rf.execute({"path": target}, agent_name=agent)
        assert "❌" in res_r and ("Accesso negato" in res_r or "riservato e protetto" in res_r)

        # write_file
        res_w = await wf.execute({"path": target, "content": "malicious"}, agent_name=agent)
        assert "❌" in res_w and ("Accesso negato" in res_w or "riservato e protetto" in res_w)

        # list_directory
        res_l = await ld.execute({"path": target}, agent_name=agent)
        assert "❌" in res_l and ("Accesso negato" in res_l or "riservato e protetto" in res_l)


@pytest.mark.asyncio
async def test_security_blocks_system_secrets_and_traversal():
    """File di configurazione, segreti, git e tentativi di path traversal devono essere bloccati."""
    rf = ReadFileTool()
    wf = WriteFileTool()
    ld = ListDirectoryTool()
    agent = "BradiBot"

    forbidden = [
        "config.yaml",
        ".env",
        ".env.local",
        ".git",
        ".git/config",
        ".backups",
        ".backups/test.yaml",
        "agents/BradiBot/../../config.yaml",
        "main_workspace/data/../../.env",
        "../../Windows/System32",
        "C:/Windows/System32/cmd.exe",
    ]

    for target in forbidden:
        res_r = await rf.execute({"path": target}, agent_name=agent)
        assert "❌" in res_r
        assert "Accesso negato" in res_r or "protetto da policy" in res_r or "esterno alla root" in res_r

        res_w = await wf.execute({"path": target, "content": "hacked"}, agent_name=agent)
        assert "❌" in res_w
        assert "Accesso negato" in res_w or "protetto da policy" in res_w or "esterno alla root" in res_w

        res_l = await ld.execute({"path": target}, agent_name=agent)
        assert "❌" in res_l
        assert "Accesso negato" in res_l or "protetto da policy" in res_l or "esterno alla root" in res_l


@pytest.mark.asyncio
async def test_security_blocks_cross_agent_isolation():
    """Un agente non può accedere alle cartelle private di un altro agente."""
    rf = ReadFileTool()
    wf = WriteFileTool()
    ld = ListDirectoryTool()

    # BradiBot tenta di accedere alla sandbox privata di RiccBot
    res_r = await rf.execute({"path": "agents/RiccBot/memory.md"}, agent_name="BradiBot")
    assert "❌" in res_r and "esterno alla sandbox consentita" in res_r

    res_w = await wf.execute({"path": "agents/RiccBot/hack.md", "content": "attack"}, agent_name="BradiBot")
    assert "❌" in res_w and "esterno alla sandbox consentita" in res_w

    res_l = await ld.execute({"path": "agents/RiccBot"}, agent_name="BradiBot")
    assert "❌" in res_l and "esterno alla sandbox consentita" in res_l
