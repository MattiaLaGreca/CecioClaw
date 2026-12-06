"""Unit tests for File System Tools subsystem (read_file, write_file, list_directory).

Consolidated domain test module covering:
- BaseTool conformity, parameter schema, and CLI argument parsing.
- read_file: numbered line pagination, guardrail (>10 MB), reading own instructions,
  and privilege escalation.
- write_file: overwrite, append, replace_lines, atomic writes, immutable prompt file blocking,
  and privilege escalation.
- list_directory: flat and recursive listing, zero business path hardcoding, and privilege escalation.
- Strict SecurityGuard boundaries: system secrets, traversal, cross-agent isolation.
"""

import inspect
import shutil
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from core.common import Paths
from core.security import SecurityGuard
from core.dispatcher.base_tool import BaseTool, ToolResult
from core.dispatcher.dispatcher import ToolDispatcher
from core.dispatcher.tool_loader import load_all_tools
from core.security.security_guard import SecurityEscalationRequired
from core.system_tools.esplora_cartella.tool import EsploraCartellaTool as ListDirectoryTool
from core.system_tools.leggi_file.tool import LeggiFileTool as ReadFileTool
from core.system_tools.scrivi_file.tool import ScriviFileTool as WriteFileTool


# ─── 1. BaseTool Conformity & Metadata ───────────────────────────────────────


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

    # LeggiFileTool
    assert rf.name == "leggi_file"
    assert "path" in rf.parameters["properties"]
    assert "offset" in rf.parameters["properties"]
    assert "limit" in rf.parameters["properties"]
    assert "path" in rf.parameters["required"]

    # ScriviFileTool
    assert wf.name == "scrivi_file"
    assert "path" in wf.parameters["properties"]
    assert "content" in wf.parameters["properties"]
    assert "mode" in wf.parameters["properties"]
    assert set(wf.parameters["required"]) == {"path", "content"}

    # EsploraCartellaTool
    assert ld.name == "esplora_cartella"
    assert ld.alias == "ls"
    assert "path" in ld.parameters["properties"]
    assert "recursive" in ld.parameters["properties"]
    assert "max_depth" in ld.parameters["properties"]


@pytest.mark.asyncio
async def test_loader_registers_file_tools_and_aliases():
    """Verifica che il loader registri leggi_file, scrivi_file, esplora_cartella e gli alias 'ls' e 'dir'."""
    dispatcher = ToolDispatcher()
    await load_all_tools(dispatcher)

    assert dispatcher.get_tool_config("leggi_file") is not None
    assert dispatcher.get_tool_config("scrivi_file") is not None
    assert dispatcher.get_tool_config("esplora_cartella") is not None

    assert dispatcher.command_aliases.get("ls") == "esplora_cartella"
    assert dispatcher.command_aliases.get("dir") == "esplora_cartella"

    with patch.object(dispatcher._config, "get_dict", return_value={"leggi_file": {}, "scrivi_file": {}, "esplora_cartella": {}}):
        agent_schemas = dispatcher.get_tools_schema("TestAgent")
        agent_names = {s["function"]["name"] for s in agent_schemas}
        assert "leggi_file" in agent_names
        assert "scrivi_file" in agent_names
        assert "esplora_cartella" in agent_names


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


# ─── 2. ReadFileTool Execution & Guardrails ──────────────────────────────────


@pytest.mark.asyncio
async def test_read_file_execution(tmp_path):
    """Verifica lettura corretta, numerazione righe e paginazione."""
    rf = ReadFileTool()
    agent = "TestAgent"

    test_dir = Paths.root / "agents" / agent
    test_dir.mkdir(parents=True, exist_ok=True)
    test_file = test_dir / "test_read_pagination.txt"

    lines = [f"Riga {i} di contenuto" for i in range(1, 21)]
    test_file.write_text("\n".join(lines), encoding="utf-8")

    try:
        res = await rf.execute({"path": "test_read_pagination.txt", "offset": 1, "limit": 5}, agent_name=agent)
        assert "📄 File: 'test_read_pagination.txt' (righe 1-5 di 20):" in res
        assert "L1: Riga 1 di contenuto" in res
        assert "L5: Riga 5 di contenuto" in res
        assert "L6:" not in res
        assert "Altre 15 righe disponibili. Usa offset=6" in res

        res_mid = await rf.execute({"path": "test_read_pagination.txt", "offset": 18, "limit": 5}, agent_name=agent)
        assert "(righe 18-20 di 20)" in res_mid
        assert "L18: Riga 18 di contenuto" in res_mid
        assert "L20: Riga 20 di contenuto" in res_mid
        assert "Altre" not in res_mid

        res_beyond = await rf.execute({"path": "test_read_pagination.txt", "offset": 50, "limit": 5}, agent_name=agent)
        assert "⚠️ Offset 50 oltre la fine del file" in res_beyond

        res_none = await rf.execute({"path": "non_esiste_affatto.txt"}, agent_name=agent)
        assert "❌ File non trovato" in res_none

        res_dir = await rf.execute({"path": "."}, agent_name=agent)
        assert "❌ Il percorso" in res_dir and "è una cartella" in res_dir
    finally:
        shutil.rmtree(test_dir, ignore_errors=True)


@pytest.mark.asyncio
async def test_read_file_guardrail_over_10mb(tmp_path):
    """Verify ReadFileTool rejects files larger than 10 MB without loading into memory."""
    rf = ReadFileTool()
    agent_dir = Paths.root / "agents" / "TestAgent"
    agent_dir.mkdir(parents=True, exist_ok=True)
    huge_file = agent_dir / "test_huge_file.txt"
    huge_file.write_text("Small content for disk, but stat mocked to >10MB", encoding="utf-8")

    try:
        real_stat = huge_file.stat()
        mock_stat = MagicMock(wraps=real_stat)
        mock_stat.st_size = 11 * 1024 * 1024  # 11 MB (> 10 MB limit)
        mock_stat.st_mode = real_stat.st_mode

        with patch.object(Path, "stat", return_value=mock_stat):
            res = await rf.execute({"path": "test_huge_file.txt"}, agent_name="TestAgent")
            assert isinstance(res, ToolResult)
            assert res.success is False
            assert res.error == "FileTooLarge"
            assert "File troppo grande (>10 MB)" in res.output
    finally:
        shutil.rmtree(agent_dir, ignore_errors=True)


@pytest.mark.asyncio
async def test_read_file_can_read_own_instructions():
    """Verify ReadFileTool permits reading own agent instructions.md within sandbox."""
    rf = ReadFileTool()
    agent_dir = Paths.root / "agents" / "TestAgent"
    agent_dir.mkdir(parents=True, exist_ok=True)
    inst_file = agent_dir / "instructions.md"
    inst_file.write_text("L1: Instructions line 1\nL2: Line 2", encoding="utf-8")
    try:
        res = await rf.execute({"path": "instructions.md", "limit": 5}, agent_name="TestAgent")
        assert isinstance(res, ToolResult)
        assert res.success is True
        assert "📄 File: 'instructions.md'" in res.output
        assert "L1:" in res.output
    finally:
        shutil.rmtree(agent_dir, ignore_errors=True)


@pytest.mark.asyncio
async def test_read_file_escalation_flow():
    """Verify ReadFileTool signals escalation for cross-agent reads and raises SecurityEscalationRequired when requested."""
    rf = ReadFileTool()
    agent_b_dir = Paths.root / "agents" / "AgentB"
    agent_b_dir.mkdir(parents=True, exist_ok=True)
    mem_file = agent_b_dir / "memory.md"
    mem_file.write_text("Contenuto memoria AgentB", encoding="utf-8")

    try:
        # 1. Normal call without escalation flag -> returns escalation_required in data
        res = await rf.execute({"path": "agents/AgentB/memory.md"}, agent_name="AgentA")
        assert isinstance(res, ToolResult)
        assert res.success is False
        assert res.data is not None
        assert res.data.get("escalation_required") is True
        assert res.data.get("operation") == "read"

        # 2. Call with require_escalation=True -> raises SecurityEscalationRequired
        with pytest.raises(SecurityEscalationRequired) as exc_info:
            await rf.execute({"path": "agents/AgentB/memory.md", "require_escalation": True}, agent_name="AgentA")
        assert exc_info.value.operation == "read"
        assert "agents" in str(exc_info.value.path)

        # 3. Call with allow_escalation=True -> succeeds
        res_esc = await rf.execute({"path": "agents/AgentB/memory.md", "allow_escalation": True}, agent_name="AgentA")
        assert isinstance(res_esc, ToolResult)
        assert res_esc.success is True
    finally:
        shutil.rmtree(agent_b_dir, ignore_errors=True)


# ─── 3. WriteFileTool Execution & Escalation ─────────────────────────────────


@pytest.mark.asyncio
async def test_write_file_execution():
    """Verifica modalità overwrite, append, replace_lines e creazione automatica cartelle."""
    wf = WriteFileTool()
    agent = "TestAgent"

    sub_dir = Paths.root / "agents" / agent / "sub_sandbox_test"
    target = sub_dir / "test_write.txt"

    try:
        # 1. Overwrite con creazione cartella annidata automatica
        res_ow = await wf.execute({
            "path": "sub_sandbox_test/test_write.txt",
            "content": "Prima riga\nSeconda riga\nTerza riga",
            "mode": "overwrite"
        }, agent_name=agent)
        assert "✅ File 'sub_sandbox_test/test_write.txt' scritto con successo in modalità overwrite" in res_ow
        assert target.exists()
        assert target.read_text(encoding="utf-8") == "Prima riga\nSeconda riga\nTerza riga"

        # 2. Append
        res_app = await wf.execute({
            "path": "sub_sandbox_test/test_write.txt",
            "content": "Quarta riga",
            "mode": "append"
        }, agent_name=agent)
        assert "✅ Contenuto accodato con successo" in res_app
        assert target.read_text(encoding="utf-8") == "Prima riga\nSeconda riga\nTerza riga\nQuarta riga"

        # 3. Replace lines (sostituzione righe 2 e 3)
        res_rep = await wf.execute({
            "path": "sub_sandbox_test/test_write.txt",
            "content": "Nuova riga centrale",
            "mode": "replace_lines",
            "start_line": 2,
            "end_line": 3
        }, agent_name=agent)
        assert "✅ Righe 2-3 sostituite con successo" in res_rep
        lines_now = target.read_text(encoding="utf-8").splitlines()
        assert lines_now == ["Prima riga", "Nuova riga centrale", "Quarta riga"]
    finally:
        shutil.rmtree(Paths.root / "agents" / agent, ignore_errors=True)


@pytest.mark.asyncio
async def test_write_file_immutable_system_files():
    """Verify WriteFileTool rejects all modifications to system prompt files."""
    wf = WriteFileTool()

    targets = [
        "instructions.md",
        "agent.md",
        "identity.md",
        "subagent_directive.md",
    ]
    for target in targets:
        res = await wf.execute(
            {"path": target, "content": "Tampering with system prompts"},
            agent_name="TestAgent",
        )
        assert isinstance(res, ToolResult)
        assert res.success is False
        assert res.error == "SystemPromptImmutable"
        assert "i file di identità e prompt di sistema sono immutabili" in res.output


@pytest.mark.asyncio
async def test_write_file_blocks_immutable_prompt_files():
    """Verify that WriteFileTool rejects attempts to overwrite system prompt and identity files."""
    tool = WriteFileTool()

    immutable_files = [
        "instructions.md",
        "agent.md",
        "identity.md",
        "subagent_directive.md",
        "agents/AgentA/instructions.md",
        "agents/AgentB/agent.md",
        "agents/AgentC/identity.md",
    ]

    for target in immutable_files:
        result = await tool.execute(
            {"path": target, "content": "Tentativo di alterazione prompt"},
            agent_name="TestAgent",
        )
        assert result.success is False
        assert result.error == "SystemPromptImmutable"
        assert "Accesso negato: i file di identità e prompt di sistema sono immutabili" in result.output


@pytest.mark.asyncio
async def test_write_file_escalation_flow(tmp_path):
    """Verify WriteFileTool handles privilege escalation correctly."""
    wf = WriteFileTool()
    target_rel = "agents/AgentB/test_escalation_note.txt"
    target_abs = Paths.root / target_rel
    agent_b_dir = Paths.root / "agents" / "AgentB"
    agent_b_dir.mkdir(parents=True, exist_ok=True)

    try:
        # 1. Cross-agent write without escalation -> escalation_required
        res = await wf.execute({"path": target_rel, "content": "Note content"}, agent_name="AgentA")
        assert res.success is False
        assert res.data is not None
        assert res.data.get("escalation_required") is True
        assert res.data.get("operation") == "write"

        # 2. With require_escalation=True -> raises SecurityEscalationRequired
        with pytest.raises(SecurityEscalationRequired) as exc_info:
            await wf.execute({"path": target_rel, "content": "Note", "require_escalation": True}, agent_name="AgentA")
        assert exc_info.value.operation == "write"

        # 3. With allow_escalation=True -> succeeds
        res_esc = await wf.execute({"path": target_rel, "content": "Note", "allow_escalation": True}, agent_name="AgentA")
        assert res_esc.success is True
        assert target_abs.exists()
    finally:
        shutil.rmtree(agent_b_dir, ignore_errors=True)


@pytest.mark.asyncio
async def test_write_file_raises_escalation_when_outside_sandbox(tmp_path):
    """Verify that write_file raises SecurityEscalationRequired when target is outside agent sandbox."""
    tool = WriteFileTool()
    target = Paths.root / "agents" / "AgentB" / "external_note.md"

    with pytest.raises(SecurityEscalationRequired) as exc_info:
        await tool.execute({"path": str(target), "content": "test", "require_escalation": True}, agent_name="AgentA")

    assert exc_info.value.operation == "write"
    assert exc_info.value.path == target.resolve()


@pytest.mark.asyncio
async def test_write_file_allows_when_escalation_granted(tmp_path):
    """Verify that write_file succeeds when allow_escalation=True is provided."""
    tool = WriteFileTool()
    test_file = tmp_path / "escalated_test.md"

    with patch("core.security.security_guard.SecurityGuard.check_safety", return_value=(True, test_file, None)):
        res = await tool.execute(
            {"path": str(test_file), "content": "contenuto approvato", "allow_escalation": True},
            agent_name="TestAgent"
        )
        assert isinstance(res, ToolResult)
        assert res.success is True
        assert test_file.read_text(encoding="utf-8") == "contenuto approvato"

    assert exc_info.value.operation == "write"
    assert exc_info.value.path == target.resolve()


@pytest.mark.asyncio
async def test_write_file_allows_when_escalation_granted(tmp_path):
    """Verify that write_file succeeds when allow_escalation=True is provided."""
    tool = WriteFileTool()
    test_file = tmp_path / "escalated_test.md"

    with patch("core.security.security_guard.SecurityGuard.check_safety", return_value=(True, test_file, None)):
        res = await tool.execute(
            {"path": str(test_file), "content": "contenuto approvato", "allow_escalation": True},
            agent_name="BradiBot"
        )
        assert isinstance(res, ToolResult)
        assert res.success is True
        assert test_file.read_text(encoding="utf-8") == "contenuto approvato"


@pytest.mark.asyncio
async def test_write_file_and_read_file_tool_results(tmp_path):
    """Verify write_file performs atomic write and returns ToolResult, and read_file returns ToolResult."""
    target_file = tmp_path / "test_standardization.txt"
    w_tool = WriteFileTool()

    with patch("core.security.security_guard.SecurityGuard.check_safety", return_value=(True, target_file, None)):
        write_res = await w_tool.execute({
            "path": str(target_file),
            "content": "Hello standardization!"
        }, agent_name="test_agent")

        assert isinstance(write_res, ToolResult)
        assert write_res.success is True
        assert target_file.read_text(encoding="utf-8") == "Hello standardization!"
        assert "successo" in write_res.output

    r_tool = ReadFileTool()
    with patch("core.security.security_guard.SecurityGuard.check_safety", return_value=(True, target_file, None)):
        read_res = await r_tool.execute({
            "path": str(target_file)
        }, agent_name="test_agent")

        assert isinstance(read_res, ToolResult)
        assert read_res.success is True
        assert "Hello standardization!" in read_res.output


# ─── 4. ListDirectoryTool Functional & Escalation Tests ───────────────────────


@pytest.mark.asyncio
async def test_list_directory_execution():
    """Verifica listing piatto e ricorsivo ad albero con icone e conteggi."""
    ld = ListDirectoryTool()
    agent = "TestAgent"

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
        shutil.rmtree(Paths.root / "agents" / agent, ignore_errors=True)


@pytest.mark.asyncio
async def test_list_directory_zero_hardcoding_and_escalation():
    """Verify ListDirectoryTool does not hardcode business paths and uses SecurityGuard for filtering."""
    ld = ListDirectoryTool()

    source = inspect.getsource(ld.__class__)
    assert "contabilità" not in source.lower()
    from core.filesystem import is_forbidden_or_hidden as _is_forbidden_or_hidden
    fn_source = inspect.getsource(_is_forbidden_or_hidden)
    assert "contabilità" not in fn_source.lower()

    # Cross-agent listing without escalation -> escalation_required
    target_dir = Paths.root / "agents" / "TargetAgent"
    target_dir.mkdir(parents=True, exist_ok=True)
    try:
        res_cross = await ld.execute({"path": "agents/TargetAgent"}, agent_name="AgentA")
        assert res_cross.success is False
        assert res_cross.data is not None
        assert res_cross.data.get("escalation_required") is True

        # Cross-agent listing with require_escalation=True -> raises SecurityEscalationRequired
        with pytest.raises(SecurityEscalationRequired) as exc_info:
            await ld.execute({"path": "agents/TargetAgent", "require_escalation": True}, agent_name="AgentA")
        assert exc_info.value.operation == "list"

        # Cross-agent listing with allow_escalation=True -> succeeds
        res_esc = await ld.execute({"path": "agents/TargetAgent", "allow_escalation": True}, agent_name="AgentA")
        assert res_esc.success is True
    finally:
        shutil.rmtree(target_dir, ignore_errors=True)


@pytest.mark.asyncio
async def test_list_directory_tool_result(tmp_path):
    """Verify list_directory returns ToolResult."""
    test_sub = tmp_path / "sub"
    test_sub.mkdir()
    (test_sub / "file1.txt").write_text("1")

    tool = ListDirectoryTool()
    with patch("core.security.security_guard.SecurityGuard.check_safety", return_value=(True, test_sub, None)):
        res = await tool.execute({"path": str(test_sub)}, agent_name="test_agent")
        assert isinstance(res, ToolResult)
        assert res.success is True
        assert "file1.txt" in res.output


# ─── 5. Security & Isolation Invariant Tests ─────────────────────────────────


@pytest.mark.asyncio
async def test_security_blocks_system_secrets_and_traversal():
    """Segreti, git e tentativi di path traversal devono essere bloccati."""
    rf = ReadFileTool()
    wf = WriteFileTool()
    ld = ListDirectoryTool()
    agent = "TestAgent"

    forbidden = [
        ".env",
        ".env.local",
        ".git",
        ".git/config",
        ".backups",
        ".backups/test.yaml",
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

    res_r = await rf.execute({"path": "agents/AgentB/memory.md"}, agent_name="AgentA")
    assert "❌" in res_r and "esterno alla sandbox consentita" in res_r

    res_w = await wf.execute({"path": "agents/AgentB/hack.md", "content": "attack"}, agent_name="AgentA")
    assert "❌" in res_w and "esterno alla sandbox consentita" in res_w

    res_l = await ld.execute({"path": "agents/AgentB"}, agent_name="AgentA")
    assert "❌" in res_l and "esterno alla sandbox consentita" in res_l
