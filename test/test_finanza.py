"""Unit and integration tests for Financial Tracking & RiccBot Tool subsystem.

Consolidated domain test module covering:
- FinanzaTool / FinanceTrackerTool alias and initialization.
- ToolDispatcher alias resolution ('finanza' and 'finance_tracker').
- CommandRouter and EngineExecutor execution via canonical name and aliases.
- FinanceTracker configuration loading and fallback defaults.
- FIFO backup rotation and atomic writing of transactions.csv.
- CSV parsing with UTF-8 BOM, UTF-8, and ANSI/CP1252 fallbacks.
- Actions: entrata, uscita, investimento with category and amount validation.
- Expected transaction flag (expected=True) and confirmation (/confirm).
- Undo / rollback (/annulla, /undo).
- Real-time cash balance summary in all mutation responses.
- Corrupted categories.json and state.json recovery / backup restoration.
- ToolResult error catching and sys.path immutability on import.
"""

import json
from pathlib import Path
import sys
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from core.common import Paths
from core.dispatcher.base_tool import ToolResult
from core.dispatcher.dispatcher import ToolDispatcher
from core.dispatcher.tool_loader import load_all_tools
from core.engine.commands import CommandRouter
from core.engine.executor import EngineExecutor
from tools.finanza.finance_tracker import FinanceTracker
from tools.finanza.lib import (
    get_data_paths,
    get_max_backups,
    load_csv,
    load_finanza_config,
    write_transactions_csv,
)
from tools.finanza.tool import FinanceTrackerTool, FinanzaTool


# ─── 1. Tool Initialization & Alias Resolution Tests ─────────────────────────


@pytest.mark.asyncio
async def test_finanza_tool_initialization_and_alias():
    """Verify FinanzaTool attributes and FinanceTrackerTool backwards compatibility."""
    tool = FinanzaTool()
    assert tool.name == "finanza"
    assert "finanze e investimenti" in tool.description.lower()
    assert FinanceTrackerTool is FinanzaTool

    # Verify structured execution of help
    help_out = await tool.execute({"action": "help"}, "TestAgent")
    assert "Riccio Contabile" in help_out
    assert "/balance" in help_out

    # Verify positional CLI fallback execution of help
    help_cli = await tool.execute([], "TestAgent")
    assert "Riccio Contabile" in help_cli


@pytest.mark.asyncio
async def test_finanza_alias_resolution_in_dispatcher():
    """Verify that ToolDispatcher resolves both 'finanza' and 'finance_tracker' to the same tool config."""
    dispatcher = ToolDispatcher()
    await load_all_tools(dispatcher)

    # 1. Canonical lookup
    finanza_cfg = dispatcher.get_tool_config("finanza")
    assert finanza_cfg is not None
    assert finanza_cfg.name == "finanza"
    assert isinstance(finanza_cfg.tool_instance, FinanzaTool)

    # 2. Alias lookup
    legacy_cfg = dispatcher.get_tool_config("finance_tracker")
    assert legacy_cfg is not None
    assert legacy_cfg is finanza_cfg
    assert legacy_cfg.name == "finanza"

    # 3. Command aliases table inspection
    assert dispatcher.command_aliases.get("finance_tracker") == "finanza"


@pytest.mark.asyncio
async def test_finanza_command_router_alias_execution():
    """Verify CLI direct command execution works for both /finanza and /finance_tracker."""
    mock_engine = MagicMock()
    mock_engine.current_agent = "RiccBot"
    mock_engine.config.get_dict.return_value = {"finanza": {}}
    mock_engine._append_session = AsyncMock()
    mock_engine._print = MagicMock()
    mock_engine._print_markdown = MagicMock()

    dispatcher = ToolDispatcher()
    await load_all_tools(dispatcher)

    router = CommandRouter(mock_engine)

    finanza_cfg = dispatcher.get_tool_config("finanza")
    assert finanza_cfg is not None

    received_calls = []

    async def mock_exec(args, agent_name):
        received_calls.append((args, agent_name))
        return "Saldo simulato: 1500€"

    with patch.object(finanza_cfg.tool_instance, "execute", side_effect=mock_exec):
        # Canonical command
        handled_canonical = await router._execute_direct_tool("finanza", "balance", dispatcher)
        assert handled_canonical is True
        assert len(received_calls) == 1
        assert received_calls[-1][0] == {"action": "balance"}

        # Alias command
        handled_alias = await router._execute_direct_tool("finance_tracker", "balance", dispatcher)
        assert handled_alias is True
        assert len(received_calls) == 2
        assert received_calls[-1][0] == {"action": "balance"}


@pytest.mark.asyncio
async def test_finanza_executor_alias_permission_bidirectional():
    """Verify EngineExecutor allows execution when agent config has finanza but tool call specifies finance_tracker, and vice versa."""
    dispatcher = ToolDispatcher()
    await load_all_tools(dispatcher)

    mock_engine = MagicMock()
    mock_engine.model_config = {}
    mock_engine.provider_config = {"base_url": "http://localhost:1234/v1/chat/completions", "name": "mock"}
    mock_engine.agent_config = {"streaming": False}
    mock_engine.context_window = []
    mock_engine.context_max_tokens = 4096
    mock_engine.current_agent = "RiccBot"
    mock_engine.config.get_dict.return_value = {
        "finanza": {"keep_to_context": True}
    }
    mock_engine.config.get_default.return_value = 25
    mock_engine._append_session = AsyncMock()
    mock_engine._print = MagicMock()
    mock_engine._print_markdown = MagicMock()
    mock_engine._get_context_size_info.return_value = {"tokens": 100}
    mock_engine._check_context_saturation = AsyncMock(return_value=False)

    mock_builder = MagicMock()
    mock_builder.build_system_prompt = AsyncMock(return_value="System Prompt")
    mock_engine._context_builder = mock_builder

    tool_calls = [
        {
            "id": "call_alias_1",
            "name": "finance_tracker",
            "arguments": {"action": "balance"}
        }
    ]

    mock_llm = MagicMock()
    mock_llm.call_lmstudio = AsyncMock(side_effect=[
        ("Eseguo balance via alias...", tool_calls),
        ("Ecco il saldo!", [])
    ])
    mock_engine._llm_client = mock_llm

    executor = EngineExecutor(mock_engine)

    finanza_cfg = dispatcher.get_tool_config("finanza")
    assert finanza_cfg is not None

    with patch.object(finanza_cfg.tool_instance, "execute", AsyncMock(return_value="Saldo OK")):
        await executor.process_input("Mostrami il saldo", dispatcher, MagicMock())
        assert any(
            msg.get("role") == "tool" and "Saldo OK" in str(msg.get("content"))
            for msg in mock_engine.context_window
        )


# ─── 2. Configuration & Backup Rotation Tests ────────────────────────────────


def test_config_loading_and_fallback(tmp_path):
    """Verifica il caricamento di config.yaml e i fallback zero-config sicuri."""
    cfg = load_finanza_config()
    assert "data_dir" in cfg
    assert cfg.get("max_backups") == 5

    missing_cfg_path = tmp_path / "non_existent_config.yaml"
    assert load_finanza_config(missing_cfg_path) == {}
    assert get_max_backups(missing_cfg_path) == 5

    custom_cfg_path = tmp_path / "custom_config.yaml"
    custom_cfg_path.write_text("data_dir: custom/dir\nmax_backups: 3\n", encoding="utf-8")
    custom_cfg = load_finanza_config(custom_cfg_path)
    assert custom_cfg["data_dir"] == "custom/dir"
    assert get_max_backups(custom_cfg_path) == 3

    paths_explicit = get_data_paths(base_dir=tmp_path)
    assert paths_explicit["csv"] == tmp_path / "Contabilità" / "transactions.csv"

    paths_default = get_data_paths(base_dir=None)
    assert paths_default["csv"].name == "transactions.csv"
    assert "Contabilità" in str(paths_default["csv"])


def test_fifo_backup_rotation_and_atomic_write(tmp_path):
    """Verifica la rotazione FIFO dei file .bak fino a max_backups e la scrittura atomica."""
    csv_file = tmp_path / "transactions.csv"
    header = "id,data,tipo,categoria,importo,descrizione"

    tx1 = [{'id': 1, 'data': '2026-10-01', 'tipo': 'income', 'categoria': 'ripetizioni', 'importo': 50.0, 'descrizione': 'v1'}]
    write_transactions_csv(csv_file, header, tx1, max_backups=3)
    assert csv_file.exists()
    assert not csv_file.with_name("transactions.csv.bak").exists()

    tx2 = tx1 + [{'id': 2, 'data': '2026-10-02', 'tipo': 'expense', 'categoria': 'cibo', 'importo': 20.0, 'descrizione': 'v2'}]
    write_transactions_csv(csv_file, header, tx2, max_backups=3)
    bak_file = csv_file.with_name("transactions.csv.bak")
    assert bak_file.exists()
    assert "v1" in bak_file.read_text(encoding="utf-8")
    assert "v2" not in bak_file.read_text(encoding="utf-8")

    tx3 = tx2 + [{'id': 3, 'data': '2026-10-03', 'tipo': 'expense', 'categoria': 'uscite', 'importo': 15.0, 'descrizione': 'v3'}]
    write_transactions_csv(csv_file, header, tx3, max_backups=3)
    bak1_file = csv_file.with_name("transactions.csv.bak.1")
    assert bak1_file.exists()
    assert "v1" in bak1_file.read_text(encoding="utf-8")
    assert "v2" in bak_file.read_text(encoding="utf-8")

    tx4 = tx3 + [{'id': 4, 'data': '2026-10-04', 'tipo': 'income', 'categoria': 'lavoro', 'importo': 100.0, 'descrizione': 'v4'}]
    write_transactions_csv(csv_file, header, tx4, max_backups=3)
    bak2_file = csv_file.with_name("transactions.csv.bak.2")
    assert bak2_file.exists()
    assert "v1" in bak2_file.read_text(encoding="utf-8")
    assert "v2" in bak1_file.read_text(encoding="utf-8")
    assert "v3" in bak_file.read_text(encoding="utf-8")

    tx5 = tx4 + [{'id': 5, 'data': '2026-10-05', 'tipo': 'expense', 'categoria': 'giochi', 'importo': 30.0, 'descrizione': 'v5'}]
    write_transactions_csv(csv_file, header, tx5, max_backups=3)
    bak3_file = csv_file.with_name("transactions.csv.bak.3")
    assert not bak3_file.exists()
    assert "v2" in bak2_file.read_text(encoding="utf-8")
    assert "v3" in bak1_file.read_text(encoding="utf-8")
    assert "v4" in bak_file.read_text(encoding="utf-8")


def test_csv_reading_utf8_bom_and_cp1252(tmp_path):
    """Verifica che load_csv legga correttamente file con UTF-8 BOM e fallback a cp1252."""
    header = "id,data,tipo,categoria,importo,descrizione"

    bom_file = tmp_path / "bom.csv"
    content_bom = "\ufeff" + f"{header}\n1,2026-10-24,income,ripetizioni,40.00,LezioneGreta\n"
    bom_file.write_text(content_bom, encoding="utf-8")
    res_bom = load_csv(bom_file)
    assert len(res_bom["transactions"]) == 1
    assert res_bom["transactions"][0]["categoria"] == "ripetizioni"
    assert res_bom["transactions"][0]["importo"] == 40.0

    cp1252_file = tmp_path / "excel_ansi.csv"
    content_cp1252 = f"{header}\n2,2026-10-24,expense,cibo,12.50,Caffè e cornetto al bar\n"
    cp1252_file.write_bytes(content_cp1252.encode("cp1252"))

    res_ansi = load_csv(cp1252_file)
    assert len(res_ansi["transactions"]) == 1
    assert res_ansi["transactions"][0]["id"] == 2
    assert "Caffè" in res_ansi["transactions"][0]["descrizione"]


# ─── 3. Functional Tracking Operations ───────────────────────────────────────


@pytest.fixture
def clean_tracker(tmp_path):
    """Fixture che inizializza un FinanceTracker isolato su tmp_path."""
    contab_dir = tmp_path / "Contabilità"
    contab_dir.mkdir(parents=True, exist_ok=True)

    cats = {
        "categories": {
            "income": ["ripetizioni", "lavoro", "paghetta", "extra", "vecchiuzzo", "veronese"],
            "expense": ["cibo", "cene_fuori", "uscite", "acquisti", "giochi", "hardware", "imprevisti", "intrattenimento", "macchina", "regali", "varie", "viaggi"],
            "invested": ["bitpanda", "moneyfarm"]
        }
    }
    (contab_dir / "categories.json").write_text(json.dumps(cats), encoding="utf-8")

    state = {"offset": {"base": 1000.0}, "resoconti": {}}
    (contab_dir / "state.json").write_text(json.dumps(state), encoding="utf-8")

    (contab_dir / "transactions.csv").write_text("id,data,tipo,categoria,importo,descrizione\n", encoding="utf-8")

    return FinanceTracker(base_dir=tmp_path)


@pytest.mark.asyncio
async def test_azioni_entrata_uscita_investimento(clean_tracker):
    """Verifica il comportamento e la validazione delle azioni entrata, uscita, investimento."""
    ft = clean_tracker

    res_e = await ft.cmd_entrata(amount=60, category="ripetizioni", description="Greta lezione 1")
    assert "✅ Entrata registrata con successo!" in res_e
    assert "ID: 1" in res_e
    assert "INCOME" in res_e
    assert "ripetizioni" in res_e
    assert "€60.00" in res_e
    assert "Greta lezione 1" in res_e
    assert "💰 Saldo cassa attuale: 1.060,00 €" in res_e

    res_err_e = await ft.cmd_entrata(amount=20, category="cibo")
    assert "Errore:" in res_err_e
    assert "non valida per income" in res_err_e

    res_u = await ft.cmd_uscita(amount=30, category="cibo", date="2026-10-24", description="Spesa supermercato")
    assert "✅ Uscita registrata con successo!" in res_u
    assert "ID: 2" in res_u
    assert "EXPENSE" in res_u
    assert "cibo" in res_u
    assert "€30.00" in res_u
    assert "💰 Saldo cassa attuale: 1.030,00 €" in res_u

    res_err_u = await ft.cmd_uscita(amount=-15, category="cibo")
    assert "Errore:" in res_err_u
    assert "deve essere > 0" in res_err_u

    res_inv = await ft.cmd_investimento(amount=100, category="bitpanda", description="PAC mensile")
    assert "✅ Investimento registrato con successo!" in res_inv
    assert "ID: 3" in res_inv
    assert "INVESTED" in res_inv
    assert "bitpanda" in res_inv
    assert "€100.00" in res_inv
    assert "💰 Saldo cassa attuale: 930,00 €" in res_inv

    res_err_inv = await ft.cmd_investimento(amount=50, category="binance")
    assert "Errore:" in res_err_inv
    assert "non valida per invested" in res_err_inv


@pytest.mark.asyncio
async def test_flag_expected_e_confirm(clean_tracker):
    """Verifica la registrazione con expected=True e la successiva conferma con confirm."""
    ft = clean_tracker

    res_exp = await ft.cmd_entrata(amount=80, category="ripetizioni", description="Lezione futura", expected=True)
    assert "✅ Entrata (PREVISTA) registrata con successo!" in res_exp
    assert "EXPECTED" in res_exp
    assert "ID: 1" in res_exp
    assert "💰 Saldo cassa attuale: 1.000,00 €" in res_exp

    _, txs = ft._load_transactions()
    assert len(txs) == 1
    assert txs[0]["tipo"] == "expected"
    assert txs[0]["importo"] == 80.0

    res_conf = await ft.cmd_confirm(id=1)
    assert "✅ Transazione convertita con successo!" in res_conf
    assert 'Tipo precedente: "expected"' in res_conf
    assert 'Tipo attuale: "INCOME"' in res_conf
    assert "💰 Saldo cassa attuale: 1.080,00 €" in res_conf

    _, txs_updated = ft._load_transactions()
    assert txs_updated[0]["tipo"] == "income"

    res_add_exp = await ft.cmd_add(date="2026-10-25", type="expense", category="cene_fuori", amount=45, expected=True)
    assert "✅ Transazione aggiunta con successo!" in res_add_exp
    assert "EXPECTED" in res_add_exp


@pytest.mark.asyncio
async def test_annulla_and_undo(clean_tracker):
    """Verifica il rollback dell'ultima transazione inserita con annulla e con alias undo."""
    ft = clean_tracker

    res_empty = await ft.cmd_annulla()
    assert "Nessuna transazione presente da annullare" in res_empty

    await ft.cmd_entrata(amount=100, category="ripetizioni", description="Prima")
    await ft.cmd_uscita(amount=40, category="cibo", description="Seconda")

    _, txs = ft._load_transactions()
    assert len(txs) == 2
    assert ft._get_cash_balance(txs) == 1060.0

    res_annulla = await ft.cmd_annulla()
    assert "✅ Ultima transazione annullata con successo!" in res_annulla
    assert "ID rimosso: 2" in res_annulla
    assert "cibo" in res_annulla
    assert "€40.00" in res_annulla
    assert "💰 Saldo cassa attuale: 1.100,00 €" in res_annulla

    _, txs_post = ft._load_transactions()
    assert len(txs_post) == 1
    assert txs_post[0]["id"] == 1

    await ft.cmd_investimento(amount=200, category="moneyfarm", description="Terza")
    assert ft._get_cash_balance() == 900.0

    res_undo = await ft.cmd_undo()
    assert "✅ Ultima transazione annullata con successo!" in res_undo
    assert "moneyfarm" in res_undo
    assert "💰 Saldo cassa attuale: 1.100,00 €" in res_undo

    _, txs_final = ft._load_transactions()
    assert len(txs_final) == 1
    assert txs_final[0]["id"] == 1


@pytest.mark.asyncio
async def test_saldo_cassa_integrato_in_tutte_le_modifiche(clean_tracker):
    """Verifica che tutte le azioni di modifica contengano '💰 Saldo cassa attuale:'."""
    ft = clean_tracker

    out1 = await ft.cmd_entrata(amount=50, category="lavoro")
    assert "💰 Saldo cassa attuale:" in out1

    out2 = await ft.cmd_uscita(amount=20, category="uscite")
    assert "💰 Saldo cassa attuale:" in out2

    out3 = await ft.cmd_investimento(amount=30, category="bitpanda")
    assert "💰 Saldo cassa attuale:" in out3

    out4 = await ft.cmd_add(date="2026-10-24", type="income", category="extra", amount=10)
    assert "💰 Saldo cassa attuale:" in out4

    await ft.cmd_entrata(amount=25, category="ripetizioni", expected=True)
    _, txs = ft._load_transactions()
    exp_id = txs[-1]["id"]
    out5 = await ft.cmd_confirm(id=exp_id)
    assert "💰 Saldo cassa attuale:" in out5

    out6 = await ft.cmd_annulla()
    assert "💰 Saldo cassa attuale:" in out6


@pytest.mark.asyncio
async def test_finanza_tool_schema_and_execution():
    """Verifica lo schema JSON dei parametri e l'esecuzione tramite FinanzaTool."""
    tool = FinanzaTool()

    actions = tool.parameters["properties"]["action"]["enum"]
    assert "entrata" in actions
    assert "uscita" in actions
    assert "investimento" in actions
    assert "annulla" in actions
    assert "undo" in actions
    assert "add" in actions
    assert "balance" in actions
    assert "report" in actions
    assert "categories" in actions

    assert "expected" in tool.parameters["properties"]
    assert tool.parameters["properties"]["expected"]["type"] == "boolean"

    parsed_e = tool.parse_cli_args("entrata 35 ripetizioni 2026-10-24 Greta")
    assert parsed_e == {"action": "entrata", "amount": 35.0, "category": "ripetizioni", "date": "2026-10-24", "description": "Greta"}

    parsed_u = tool.parse_cli_args("uscita 12 cibo Pranzo al bar")
    assert parsed_u == {"action": "uscita", "amount": 12.0, "category": "cibo", "description": "Pranzo al bar"}

    parsed_inv = tool.parse_cli_args("investimento 100 bitpanda")
    assert parsed_inv == {"action": "investimento", "amount": 100.0, "category": "bitpanda"}

    parsed_undo = tool.parse_cli_args("annulla")
    assert parsed_undo == {"action": "annulla"}

    res_b = await tool.execute({"action": "balance"})
    assert res_b.success is True
    assert "BALANCE RAPIDO" in res_b.output

    res_c = await tool.execute({"action": "categories"})
    assert res_c.success is True
    assert "Categorie Disponibili" in res_c.output


@pytest.mark.asyncio
async def test_confirm_and_edit_skip_vals(clean_tracker):
    """Verifica che cmd_confirm e cmd_edit gestiscano correttamente valori segnaposto come '{}', '-', '', None."""
    ft = clean_tracker

    # Crea transazione expected
    await ft.cmd_entrata(amount=50, category="ripetizioni", description="Lezione test", expected=True)

    # Modifica parziale con skip_vals
    res_edit = await ft.cmd_edit(id=1, date="-", category="{}", amount=None, description="Lezione aggiornata", type="{}")
    assert "✅ Transazione modificata con successo!" in res_edit
    assert "Lezione aggiornata" in res_edit

    # Conferma con skip_vals
    res_conf = await ft.cmd_confirm(id=1, date="{}", amount="-", description="")
    assert "✅ Transazione convertita con successo!" in res_conf
    assert 'Tipo attuale: "INCOME"' in res_conf

    # Verifica anche via FinanzaTool
    tool = FinanzaTool()
    tool.tracker = ft
    res_tool = await tool.execute({"action": "edit", "id": 1, "date": "{}", "category": "-", "amount": 60})
    assert res_tool.success is True
    assert "€60.00" in res_tool.output

    # Verifica anche chiamate posizionali (stile CLI / main.py)
    await ft.cmd_entrata(amount=40, category="ripetizioni", description="Lezione 2", expected=True)
    res_pos_edit = await ft.cmd_edit([2, "-", "ripetizioni", 45, "Lezione 2 modificata"])
    assert "✅ Transazione modificata con successo!" in res_pos_edit
    assert "€45.00" in res_pos_edit

    res_pos_conf = await ft.cmd_confirm([2])
    assert "✅ Transazione convertita con successo!" in res_pos_conf


# ─── 4. Corruption Recovery & Tool Result Exception Handling ─────────────────


def test_finance_tracker_corrupted_categories_raises_without_bak(tmp_path):
    """Verify FinanceTracker raises RuntimeError and saves diagnostic copy if categories.json is corrupt and no .bak exists."""
    cat_path = tmp_path / "Contabilità" / "categories.json"
    cat_path.parent.mkdir(parents=True, exist_ok=True)
    cat_path.write_text("CORRUPTED { INVALID JSON ]]", encoding="utf-8")

    with pytest.raises(RuntimeError) as exc_info:
        FinanceTracker(base_dir=tmp_path)

    assert "File contabile corrotto" in str(exc_info.value)
    assert "Non sovrascrivere!" in str(exc_info.value)

    diag_files = list(cat_path.parent.glob("categories.json.corrupted.*"))
    assert len(diag_files) == 1
    assert diag_files[0].read_text(encoding="utf-8") == "CORRUPTED { INVALID JSON ]]"


def test_finance_tracker_corrupted_categories_restores_from_bak(tmp_path):
    """Verify FinanceTracker automatically restores from categories.json.bak when primary is corrupt."""
    cat_dir = tmp_path / "Contabilità"
    cat_dir.mkdir(parents=True, exist_ok=True)
    cat_path = cat_dir / "categories.json"
    bak_path = cat_dir / "categories.json.bak"

    cat_path.write_text("BROKEN JSON {{{{", encoding="utf-8")
    valid_data = {"categories": {"income": ["Stipendio"], "expense": ["Spesa"], "invested": []}}
    bak_path.write_text(json.dumps(valid_data), encoding="utf-8")

    ft = FinanceTracker(base_dir=tmp_path)
    assert ft.categories == valid_data


def test_finance_tracker_corrupted_state_raises_without_bak(tmp_path):
    """Verify FinanceTracker raises RuntimeError if state.json is corrupt and no .bak exists."""
    contab_dir = tmp_path / "Contabilità"
    contab_dir.mkdir(parents=True, exist_ok=True)
    state_path = contab_dir / "state.json"
    state_path.write_text("MALFORMED STATE DATA :::", encoding="utf-8")

    ft = FinanceTracker(base_dir=tmp_path)
    with pytest.raises(RuntimeError) as exc_info:
        ft._load_state()

    assert "File contabile corrotto" in str(exc_info.value)


@pytest.mark.asyncio
async def test_finanza_tool_catches_exception_and_returns_tool_result():
    """Verify FinanzaTool.execute catches internal tracker exceptions and returns ToolResult(success=False)."""
    tool = FinanzaTool()

    with patch.object(tool.tracker, "cmd_add", side_effect=ValueError("Invalid transaction")):
        res = await tool.execute({
            "action": "add",
            "date": "2026-09-25",
            "type": "expense",
            "category": "cibo",
            "amount": 10.5
        })

        assert isinstance(res, ToolResult)
        assert res.success is False
        assert "Errore contabile" in res.output
        assert "Invalid transaction" in res.error


def test_finanza_import_does_not_mutate_sys_path():
    """Verify importing tools.finanza.tool does not insert finanza directory into sys.path."""
    finanza_dir = str(Paths.root / "tools" / "finanza")
    sys.path = [p for p in sys.path if Path(p) != Path(finanza_dir)]

    from tools.finanza.tool import FinanceTracker, FinanzaTool
    assert FinanzaTool is not None
    assert FinanceTracker is not None

    assert finanza_dir not in sys.path
    assert not any(Path(p) == Path(finanza_dir) for p in sys.path)
