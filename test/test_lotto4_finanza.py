"""
Test suite per Lotto 4: Tool Finanza & RiccBot Refactoring.

Copre:
1. Caricamento config autonoma (tools/finanza/config.yaml) e fallback zero-config.
2. Salvataggio atomico con retry e rotazione FIFO dei backup (.bak, .bak.1, ... .bak.N).
3. Lettura CSV con BOM UTF-8 e codifica ANSI/cp1252.
4. Azioni dedicate 'entrata', 'uscita', 'investimento' con validazione categorie e importi.
5. Flag 'expected' booleano e azione 'confirm'.
6. Azione 'annulla' / 'undo' (rollback dell'ultima transazione).
7. Saldo cassa sintetico presente nell'output di tutte le azioni di modifica.
8. Piena retrocompatibilità con 'add', 'balance', 'report', 'categories'.
"""

import json
from pathlib import Path
import pytest
from datetime import datetime

from tools.finanza.lib import (
    load_finanza_config,
    get_max_backups,
    get_data_paths,
    rotate_backups,
    write_transactions_csv,
    load_csv,
    format_currency_eur,
)
from tools.finanza.finance_tracker import FinanceTracker
from tools.finanza.tool import FinanzaTool, FinanceTrackerTool


# =============================================================================
# 1. Configurazione Autonoma & Incapsulata
# =============================================================================

def test_config_loading_and_fallback(tmp_path):
    """Verifica il caricamento di config.yaml e i fallback zero-config sicuri."""
    # 1. File config reale del tool
    cfg = load_finanza_config()
    assert "data_dir" in cfg
    assert cfg.get("max_backups") == 5

    # 2. Config inesistente -> dizionario vuoto e fallback max_backups = 5
    missing_cfg_path = tmp_path / "non_existent_config.yaml"
    assert load_finanza_config(missing_cfg_path) == {}
    assert get_max_backups(missing_cfg_path) == 5

    # 3. Custom config con max_backups custom
    custom_cfg_path = tmp_path / "custom_config.yaml"
    custom_cfg_path.write_text("data_dir: custom/dir\nmax_backups: 3\n", encoding="utf-8")
    custom_cfg = load_finanza_config(custom_cfg_path)
    assert custom_cfg["data_dir"] == "custom/dir"
    assert get_max_backups(custom_cfg_path) == 3

    # 4. get_data_paths con base_dir esplicito
    paths_explicit = get_data_paths(base_dir=tmp_path)
    assert paths_explicit["csv"] == tmp_path / "main_workspace" / "data" / "Contabilità" / "transactions.csv"

    # 5. get_data_paths senza base_dir (usa config.yaml)
    paths_default = get_data_paths(base_dir=None)
    assert paths_default["csv"].name == "transactions.csv"
    assert "Contabilità" in str(paths_default["csv"])


# =============================================================================
# 2. Salvataggio Atomico & Rotazione FIFO dei Backup
# =============================================================================

def test_fifo_backup_rotation_and_atomic_write(tmp_path):
    """Verifica la rotazione FIFO dei file .bak fino a max_backups e la scrittura atomica."""
    csv_file = tmp_path / "transactions.csv"
    header = "id,data,tipo,categoria,importo,descrizione"
    
    # Scrittura 1: file iniziale
    tx1 = [{'id': 1, 'data': '2026-10-01', 'tipo': 'income', 'categoria': 'ripetizioni', 'importo': 50.0, 'descrizione': 'v1'}]
    write_transactions_csv(csv_file, header, tx1, max_backups=3)
    assert csv_file.exists()
    assert not csv_file.with_name("transactions.csv.bak").exists()  # nessun backup prima della prima modifica

    # Scrittura 2: genera .bak (contenente v1)
    tx2 = tx1 + [{'id': 2, 'data': '2026-10-02', 'tipo': 'expense', 'categoria': 'cibo', 'importo': 20.0, 'descrizione': 'v2'}]
    write_transactions_csv(csv_file, header, tx2, max_backups=3)
    bak_file = csv_file.with_name("transactions.csv.bak")
    assert bak_file.exists()
    assert "v1" in bak_file.read_text(encoding="utf-8")
    assert "v2" not in bak_file.read_text(encoding="utf-8")

    # Scrittura 3: ruota .bak in .bak.1 e genera nuovo .bak (contenente v2)
    tx3 = tx2 + [{'id': 3, 'data': '2026-10-03', 'tipo': 'expense', 'categoria': 'uscite', 'importo': 15.0, 'descrizione': 'v3'}]
    write_transactions_csv(csv_file, header, tx3, max_backups=3)
    bak1_file = csv_file.with_name("transactions.csv.bak.1")
    assert bak1_file.exists()
    assert "v1" in bak1_file.read_text(encoding="utf-8")
    assert "v2" in bak_file.read_text(encoding="utf-8")

    # Scrittura 4: ruota .bak.1 in .bak.2, .bak in .bak.1, e crea nuovo .bak (contenente v3)
    tx4 = tx3 + [{'id': 4, 'data': '2026-10-04', 'tipo': 'income', 'categoria': 'lavoro', 'importo': 100.0, 'descrizione': 'v4'}]
    write_transactions_csv(csv_file, header, tx4, max_backups=3)
    bak2_file = csv_file.with_name("transactions.csv.bak.2")
    assert bak2_file.exists()
    assert "v1" in bak2_file.read_text(encoding="utf-8")
    assert "v2" in bak1_file.read_text(encoding="utf-8")
    assert "v3" in bak_file.read_text(encoding="utf-8")

    # Scrittura 5: max_backups=3, quindi .bak.3 NON deve essere creato (FIFO drop del più vecchio)
    tx5 = tx4 + [{'id': 5, 'data': '2026-10-05', 'tipo': 'expense', 'categoria': 'giochi', 'importo': 30.0, 'descrizione': 'v5'}]
    write_transactions_csv(csv_file, header, tx5, max_backups=3)
    bak3_file = csv_file.with_name("transactions.csv.bak.3")
    assert not bak3_file.exists()
    # Ora bak2 ha v2, bak1 ha v3, bak ha v4
    assert "v2" in bak2_file.read_text(encoding="utf-8")
    assert "v3" in bak1_file.read_text(encoding="utf-8")
    assert "v4" in bak_file.read_text(encoding="utf-8")


# =============================================================================
# 3. Lettura CSV con UTF-8 BOM e fallback ANSI/cp1252
# =============================================================================

def test_csv_reading_utf8_bom_and_cp1252(tmp_path):
    """Verifica che load_csv legga correttamente file con UTF-8 BOM e fallback a cp1252."""
    header = "id,data,tipo,categoria,importo,descrizione"

    # 1. UTF-8 BOM
    bom_file = tmp_path / "bom.csv"
    content_bom = "\ufeff" + f"{header}\n1,2026-10-24,income,ripetizioni,40.00,LezioneGreta\n"
    bom_file.write_text(content_bom, encoding="utf-8")
    res_bom = load_csv(bom_file)
    assert len(res_bom["transactions"]) == 1
    assert res_bom["transactions"][0]["categoria"] == "ripetizioni"
    assert res_bom["transactions"][0]["importo"] == 40.0

    # 2. Codifica ANSI / Windows-1252 (cp1252) con accenti italiani
    cp1252_file = tmp_path / "excel_ansi.csv"
    # Scrivi bytes codificati in cp1252 contenenti caratteri come 'è' e 'à'
    content_cp1252 = f"{header}\n2,2026-10-24,expense,cibo,12.50,Caffè e cornetto al bar\n"
    cp1252_file.write_bytes(content_cp1252.encode("cp1252"))

    res_ansi = load_csv(cp1252_file)
    assert len(res_ansi["transactions"]) == 1
    assert res_ansi["transactions"][0]["id"] == 2
    assert "Caffè" in res_ansi["transactions"][0]["descrizione"]


# =============================================================================
# 4. Azioni Dedicate: entrata, uscita, investimento e validazione
# =============================================================================

@pytest.fixture
def clean_tracker(tmp_path):
    """Fixture che inizializza un FinanceTracker isolato su tmp_path."""
    contab_dir = tmp_path / "main_workspace" / "data" / "Contabilità"
    contab_dir.mkdir(parents=True, exist_ok=True)
    
    # categories.json
    cats = {
        "categories": {
            "income": ["ripetizioni", "lavoro", "paghetta", "extra", "vecchiuzzo", "veronese"],
            "expense": ["cibo", "cene_fuori", "uscite", "acquisti", "giochi", "hardware", "imprevisti", "intrattenimento", "macchina", "regali", "varie", "viaggi"],
            "invested": ["bitpanda", "moneyfarm"]
        }
    }
    (contab_dir / "categories.json").write_text(json.dumps(cats), encoding="utf-8")

    # state.json con offset base 1000€
    state = {"offset": {"base": 1000.0}, "resoconti": {}}
    (contab_dir / "state.json").write_text(json.dumps(state), encoding="utf-8")

    # transactions.csv iniziale vuoto
    (contab_dir / "transactions.csv").write_text("id,data,tipo,categoria,importo,descrizione\n", encoding="utf-8")

    return FinanceTracker(base_dir=tmp_path)


@pytest.mark.asyncio
async def test_azioni_entrata_uscita_investimento(clean_tracker):
    """Verifica il comportamento e la validazione delle azioni entrata, uscita, investimento."""
    ft = clean_tracker

    # 1. entrata con successo (data di default oggi)
    res_e = await ft.cmd_entrata(amount=60, category="ripetizioni", description="Greta lezione 1")
    assert "✅ Entrata registrata con successo!" in res_e
    assert "ID: 1" in res_e
    assert "INCOME" in res_e
    assert "ripetizioni" in res_e
    assert "€60.00" in res_e
    assert "Greta lezione 1" in res_e
    assert "💰 Saldo cassa attuale: 1.060,00 €" in res_e

    # 2. entrata con categoria errata (categoria di spesa usata come entrata)
    res_err_e = await ft.cmd_entrata(amount=20, category="cibo")
    assert "Errore:" in res_err_e
    assert "non valida per income" in res_err_e

    # 3. uscita con successo e data esplicita
    res_u = await ft.cmd_uscita(amount=30, category="cibo", date="2026-10-24", description="Spesa supermercato")
    assert "✅ Uscita registrata con successo!" in res_u
    assert "ID: 2" in res_u
    assert "EXPENSE" in res_u
    assert "cibo" in res_u
    assert "€30.00" in res_u
    assert "💰 Saldo cassa attuale: 1.030,00 €" in res_u

    # 4. uscita con importo non valido
    res_err_u = await ft.cmd_uscita(amount=-15, category="cibo")
    assert "Errore:" in res_err_u
    assert "deve essere > 0" in res_err_u

    # 5. investimento con successo
    res_inv = await ft.cmd_investimento(amount=100, category="bitpanda", description="PAC mensile")
    assert "✅ Investimento registrato con successo!" in res_inv
    assert "ID: 3" in res_inv
    assert "INVESTED" in res_inv
    assert "bitpanda" in res_inv
    assert "€100.00" in res_inv
    assert "💰 Saldo cassa attuale: 930,00 €" in res_inv

    # 6. investimento con piattaforma non valida
    res_err_inv = await ft.cmd_investimento(amount=50, category="binance")
    assert "Errore:" in res_err_inv
    assert "non valida per invested" in res_err_inv


# =============================================================================
# 5. Flag expected booleano & azione confirm
# =============================================================================

@pytest.mark.asyncio
async def test_flag_expected_e_confirm(clean_tracker):
    """Verifica la registrazione con expected=True e la successiva conferma con confirm."""
    ft = clean_tracker

    # 1. Registra entrata prevista con expected=True
    res_exp = await ft.cmd_entrata(amount=80, category="ripetizioni", description="Lezione futura", expected=True)
    assert "✅ Entrata (PREVISTA) registrata con successo!" in res_exp
    assert "EXPECTED" in res_exp
    assert "ID: 1" in res_exp
    # Il saldo cassa effettivo NON deve essere ancora modificato dai movimenti expected
    assert "💰 Saldo cassa attuale: 1.000,00 €" in res_exp

    # Verifica nel CSV che tipo sia 'expected'
    _, txs = ft._load_transactions()
    assert len(txs) == 1
    assert txs[0]["tipo"] == "expected"
    assert txs[0]["importo"] == 80.0

    # 2. Conferma movimento previsto con confirm
    res_conf = await ft.cmd_confirm(id=1)
    assert "✅ Transazione convertita con successo!" in res_conf
    assert "Tipo precedente: \"expected\"" in res_conf
    assert "Tipo attuale: \"INCOME\"" in res_conf
    assert "💰 Saldo cassa attuale: 1.080,00 €" in res_conf

    # Verifica nel CSV che tipo sia diventato 'income'
    _, txs_updated = ft._load_transactions()
    assert txs_updated[0]["tipo"] == "income"

    # 3. Registra uscita prevista via add con expected=True (retrocompatibilità)
    res_add_exp = await ft.cmd_add(date="2026-10-25", type="expense", category="cene_fuori", amount=45, expected=True)
    assert "✅ Transazione aggiunta con successo!" in res_add_exp
    assert "EXPECTED" in res_add_exp


# =============================================================================
# 6. Azione annulla / undo (rollback dell'ultima transazione)
# =============================================================================

@pytest.mark.asyncio
async def test_annulla_and_undo(clean_tracker):
    """Verifica il rollback dell'ultima transazione inserita con annulla e con alias undo."""
    ft = clean_tracker

    # Nessuna transazione presente
    res_empty = await ft.cmd_annulla()
    assert "Nessuna transazione presente da annullare" in res_empty

    # Inserisci 2 transazioni
    await ft.cmd_entrata(amount=100, category="ripetizioni", description="Prima")
    await ft.cmd_uscita(amount=40, category="cibo", description="Seconda")

    _, txs = ft._load_transactions()
    assert len(txs) == 2
    assert ft._get_cash_balance(txs) == 1060.0

    # 1. Annulla l'ultima transazione (ID 2: spesa 40€)
    res_annulla = await ft.cmd_annulla()
    assert "✅ Ultima transazione annullata con successo!" in res_annulla
    assert "ID rimosso: 2" in res_annulla
    assert "cibo" in res_annulla
    assert "€40.00" in res_annulla
    assert "💰 Saldo cassa attuale: 1.100,00 €" in res_annulla

    _, txs_post = ft._load_transactions()
    assert len(txs_post) == 1
    assert txs_post[0]["id"] == 1

    # 2. Inserisci una nuova transazione e usa alias undo
    await ft.cmd_investimento(amount=200, category="moneyfarm", description="Terza")
    assert ft._get_cash_balance() == 900.0

    res_undo = await ft.cmd_undo()
    assert "✅ Ultima transazione annullata con successo!" in res_undo
    assert "moneyfarm" in res_undo
    assert "💰 Saldo cassa attuale: 1.100,00 €" in res_undo

    _, txs_final = ft._load_transactions()
    assert len(txs_final) == 1
    assert txs_final[0]["id"] == 1


# =============================================================================
# 7. Saldo Cassa Sintetico Integrato in tutte le azioni di modifica
# =============================================================================

@pytest.mark.asyncio
async def test_saldo_cassa_integrato_in_tutte_le_modifiche(clean_tracker):
    """Verifica che tutte le azioni di modifica contengano '💰 Saldo cassa attuale:'."""
    ft = clean_tracker

    # entrata
    out1 = await ft.cmd_entrata(amount=50, category="lavoro")
    assert "💰 Saldo cassa attuale:" in out1

    # uscita
    out2 = await ft.cmd_uscita(amount=20, category="uscite")
    assert "💰 Saldo cassa attuale:" in out2

    # investimento
    out3 = await ft.cmd_investimento(amount=30, category="bitpanda")
    assert "💰 Saldo cassa attuale:" in out3

    # add (retrocompatibilità)
    out4 = await ft.cmd_add(date="2026-10-24", type="income", category="extra", amount=10)
    assert "💰 Saldo cassa attuale:" in out4

    # confirm (crea prima un expected)
    await ft.cmd_entrata(amount=25, category="ripetizioni", expected=True)
    _, txs = ft._load_transactions()
    exp_id = txs[-1]["id"]
    out5 = await ft.cmd_confirm(id=exp_id)
    assert "💰 Saldo cassa attuale:" in out5

    # annulla / undo
    out6 = await ft.cmd_annulla()
    assert "💰 Saldo cassa attuale:" in out6


# =============================================================================
# 8. Schema FinanzaTool & Retrocompatibilità CLI e Dispatcher
# =============================================================================

@pytest.mark.asyncio
async def test_finanza_tool_schema_and_execution():
    """Verifica lo schema JSON dei parametri e l'esecuzione tramite FinanzaTool."""
    tool = FinanzaTool()

    # 1. Verifica enum action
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

    # 2. Verifica expected property
    assert "expected" in tool.parameters["properties"]
    assert tool.parameters["properties"]["expected"]["type"] == "boolean"

    # 3. CLI parsing per le nuove azioni
    parsed_e = tool.parse_cli_args("entrata 35 ripetizioni 2026-10-24 Greta")
    assert parsed_e == {"action": "entrata", "amount": 35.0, "category": "ripetizioni", "date": "2026-10-24", "description": "Greta"}

    parsed_u = tool.parse_cli_args("uscita 12 cibo Pranzo al bar")
    assert parsed_u == {"action": "uscita", "amount": 12.0, "category": "cibo", "description": "Pranzo al bar"}

    parsed_inv = tool.parse_cli_args("investimento 100 bitpanda")
    assert parsed_inv == {"action": "investimento", "amount": 100.0, "category": "bitpanda"}

    parsed_undo = tool.parse_cli_args("annulla")
    assert parsed_undo == {"action": "annulla"}

    # 4. Retrocompatibilità: esecuzione di balance e categories
    res_b = await tool.execute({"action": "balance"})
    assert res_b.success is True
    assert "BALANCE RAPIDO" in res_b.output

    res_c = await tool.execute({"action": "categories"})
    assert res_c.success is True
    assert "Categorie Disponibili" in res_c.output
