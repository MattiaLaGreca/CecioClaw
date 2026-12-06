"""Unit & Integration tests for Lotto 1 — Fondamenta, Logging a 3 Livelli, Eccezioni & Config."""

import builtins
import pytest
import asyncio
from pathlib import Path
from unittest.mock import AsyncMock

from core.common import (
    CecioException,
    FatalEngineError,
    RecoverableToolError,
    SecurityGateRequired,
    ConfigKeyError,
    ConfigTypeMismatch,
    ValidationError,
    EngineError,
    SessionError,
    InferenceError,
    MemoryStoreError,
    SecurityAccessDeniedError,
    SecurityEscalationRequired,
    ToolExecutionError,
    LMStudioError,
    MemoryError,
    LoggerManager,
    Paths,
    DebugChannel,
    get_debug_channel,
    reset_debug_channel,
)
from core.config import ConfigStore
from core.config.validate_config import validate_config


# ── 1. Gerarchia delle Eccezioni & Risoluzione Shadowing ─────────────────────────

def test_exception_hierarchy():
    """Verifica che la gerarchia rispetti FatalEngineError, RecoverableToolError e SecurityGateRequired."""
    assert issubclass(FatalEngineError, CecioException)
    assert issubclass(RecoverableToolError, CecioException)
    assert issubclass(SecurityGateRequired, CecioException)

    # Errori irreversibili / di sistema
    assert issubclass(InferenceError, FatalEngineError)
    assert issubclass(MemoryStoreError, FatalEngineError)
    assert issubclass(EngineError, FatalEngineError)
    assert issubclass(SessionError, FatalEngineError)
    assert issubclass(ValidationError, FatalEngineError)
    assert issubclass(ConfigKeyError, FatalEngineError)
    assert issubclass(ConfigTypeMismatch, FatalEngineError)
    assert issubclass(SecurityAccessDeniedError, FatalEngineError)
    assert issubclass(SecurityEscalationRequired, SecurityGateRequired)

    # Errori recuperabili da tool
    assert issubclass(ToolExecutionError, RecoverableToolError)


def test_memory_error_does_not_shadow_builtin():
    """Verifica che MemoryStoreError non faccia shadow di builtins.MemoryError."""
    # builtins.MemoryError è l'eccezione standard di Python per OOM
    assert builtins.MemoryError is not MemoryStoreError
    assert not issubclass(MemoryStoreError, builtins.MemoryError)
    
    # Istanziazione corretta e cattura separata
    try:
        raise MemoryStoreError("Storage persistence failed")
    except MemoryStoreError as e:
        assert str(e) == "Storage persistence failed"
        assert isinstance(e, FatalEngineError)

    try:
        raise builtins.MemoryError("Out of memory in Python")
    except builtins.MemoryError as be:
        assert not isinstance(be, CecioException)


def test_legacy_aliases_compatibility():
    """Verifica la compatibilità a ritroso per LMStudioError e MemoryError."""
    assert LMStudioError is InferenceError
    assert MemoryError is MemoryStoreError


def test_security_gate_required_attributes():
    """Verifica che SecurityGateRequired memorizzi path e timeout_seconds."""
    gate_err = SecurityGateRequired("Approvazione richiesta per file", path="data/secret.txt", timeout_seconds=120)
    assert gate_err.path == "data/secret.txt"
    assert gate_err.timeout_seconds == 120
    assert "Approvazione richiesta" in str(gate_err)


# ── 2. Canale di Servizio / Debug (Livello 2) ───────────────────────────────────

def test_debug_channel_formatting():
    """Verifica i formati semaforo (🟡, 🟢, ⚠️, 🛡️) del canale di debug."""
    dc = DebugChannel()
    
    start_msg = dc.format_turn_start("BradiBot", "Calcola il report mensile")
    assert "🟡 [BradiBot]" in start_msg
    assert "Calcola il report mensile" in start_msg

    done_msg = dc.format_turn_complete("BradiBot", duration_sec=1.45, tokens=320, tok_per_sec=28.5, ttft_sec=0.22)
    assert "🟢 [BradiBot]" in done_msg
    assert "1.45s" in done_msg
    assert "TTFT 0.22s" in done_msg
    assert "28.5 tok/s" in done_msg
    assert "320 tok" in done_msg

    alert_msg = dc.format_alert("Impossibile contattare provider LLM", error=InferenceError("Connection refused"))
    assert "⚠️ [ALERT]" in alert_msg
    assert "InferenceError" in alert_msg
    assert "Connection refused" in alert_msg

    gate_msg = dc.format_gate("BradiBot", "Contabilità/bilancio.xlsx", timeout_seconds=120)
    assert "🛡️ [BradiBot]" in gate_msg
    assert "Contabilità/bilancio.xlsx" in gate_msg
    assert "120s" in gate_msg


@pytest.mark.asyncio
async def test_debug_channel_file_target(tmp_path: Path):
    """Verifica che il target 'file' scriva correttamente le notifiche su disco."""
    log_file = tmp_path / "debug_channel.log"
    dc = DebugChannel(enabled=True, target="file", file_path=log_file)

    await dc.turn_start("TestAgent", "Esegui operazione")
    await dc.turn_complete("TestAgent", duration_sec=0.5, tokens=50)

    assert log_file.exists()
    content = log_file.read_text(encoding="utf-8")
    assert "🟡 [TestAgent]" in content
    assert "🟢 [TestAgent]" in content


@pytest.mark.asyncio
async def test_debug_channel_telegram_target_with_mock():
    """Verifica la delegazione al sender Telegram asincrono."""
    mock_sender = AsyncMock(return_value=True)
    dc = DebugChannel(enabled=True, target="telegram", chat_id="12345678")
    dc.register_telegram_sender(mock_sender)

    await dc.alert("Test alert via Telegram")
    assert mock_sender.called
    args, _ = mock_sender.call_args
    assert "⚠️ [ALERT] Test alert via Telegram" in args[0]
    assert args[1] == "12345678"


@pytest.mark.asyncio
async def test_debug_channel_resilience_on_failure():
    """Verifica che un'eccezione nel sender non faccia mai fallire il chiamante."""
    broken_sender = AsyncMock(side_effect=RuntimeError("Network explosion"))
    dc = DebugChannel(enabled=True, target="telegram", chat_id="999")
    dc.register_telegram_sender(broken_sender)

    # Non deve sollevare RuntimeError
    result = await dc.send("Messaggio che non deve crashare l'engine")
    assert result is False


def test_logger_manager_debug_channel_integration(tmp_path: Path):
    """Verifica l'integrazione di DebugChannel all'interno di LoggerManager."""
    LoggerManager.reset()
    dc = LoggerManager.get_debug_channel()
    assert isinstance(dc, DebugChannel)

    configured_dc = LoggerManager.configure_debug_channel(
        enabled=True,
        target="file",
        file_path=tmp_path / "test_dc.log",
    )
    assert configured_dc.target == "file"
    assert configured_dc.file_path == tmp_path / "test_dc.log"


# ── 3. Validazione Config & Schema Nuovi Parametri ──────────────────────────────

def test_current_config_and_template_valid():
    """Verifica che sia config.yaml che config.template.yaml siano validi."""
    errs_cfg = validate_config("config.yaml", "templates/config.template.yaml")
    assert errs_cfg == [], f"Errori in config.yaml: {errs_cfg}"


def test_config_store_loads_new_parameters():
    """Verifica che ConfigStore carichi correttamente i nuovi parametri di compattazione e gate."""
    store = ConfigStore("config.yaml", "templates/config.template.yaml")
    
    # Gate timeout
    assert store.get("global.gate_timeout_seconds") == 120
    
    # Compaction settings
    compaction = store.get("global.compaction")
    assert isinstance(compaction, dict)
    assert compaction["trigger_ratio"] == 0.85
    assert compaction["target_ratio"] == 0.60
    assert compaction["cut_thinking"] is True
    assert compaction["max_tool_output_chars"] == 100

    # Debug channel settings
    assert store.get("debug_channel.enabled") is True
    assert store.get("debug_channel.target") in ("terminal", "cli", "telegram", "file")


def test_config_validation_catches_invalid_values(tmp_path: Path):
    """Verifica che valori errati nei nuovi parametri vengano intercettati dalla validazione."""
    import yaml

    with open("config.yaml", "r", encoding="utf-8") as f:
        data = yaml.safe_load(f)

    # Invalida compaction.trigger_ratio (> 1.0)
    data["global"]["compaction"]["trigger_ratio"] = 1.85
    # Invalida debug_channel.target
    data["debug_channel"]["target"] = "sms_gateway"

    bad_config = tmp_path / "bad_config.yaml"
    with open(bad_config, "w", encoding="utf-8") as f:
        yaml.safe_dump(data, f)

    errors = validate_config(bad_config, "templates/config.template.yaml")
    assert any("trigger_ratio" in e for e in errors)
    assert any("debug_channel.target" in e for e in errors)


def test_reset_debug_channel(tmp_path: Path):
    """Verifica che reset_debug_channel() e LoggerManager.reset() ripristinino il singleton."""
    from core.common.debug_channel import reset_debug_channel

    # Modifica configurazione singleton
    configured = LoggerManager.configure_debug_channel(
        enabled=False,
        target="file",
        chat_id="custom_chat",
        file_path=tmp_path / "custom.log",
    )
    assert configured.enabled is False
    assert configured.target == "file"
    assert configured.chat_id == "custom_chat"
    assert configured.file_path == tmp_path / "custom.log"

    # Reset esplicito del debug channel
    reset_debug_channel()
    dc = get_debug_channel()
    assert dc.enabled is True
    assert dc.target == "terminal"
    assert dc.chat_id == ""
    assert dc.file_path == Paths.logs / "debug_channel.log"

    # LoggerManager.reset() invoca anche reset_debug_channel()
    LoggerManager.configure_debug_channel(enabled=False, target="file")
    LoggerManager.reset()
    dc_after_manager_reset = get_debug_channel()
    assert dc_after_manager_reset.enabled is True
    assert dc_after_manager_reset.target == "terminal"


def test_telegram_channel_resolves_debug_channel_chat_id():
    """Verifica che TelegramChannel.get_debug_chat_id() risolva debug_channel.chat_id."""
    from unittest.mock import MagicMock
    from core.channels.telegram.telegram_channel import TelegramChannel

    mock_store = MagicMock()
    mock_store.get_default.side_effect = lambda key, default=None: "987654321" if key == "debug_channel.chat_id" else None
    mock_store.get_dict.return_value = {}

    channel = TelegramChannel(config_store=mock_store)
    resolved_id = channel.get_debug_chat_id()
    assert resolved_id == "987654321"


def test_config_validation_edge_cases_and_type_guards(tmp_path: Path):
    """Verifica che validate_config intercetti booleani per numerici, compattazione incoerente e tipi debug non validi."""
    import yaml

    def get_base_config():
        with open("config.yaml", "r", encoding="utf-8") as f:
            return yaml.safe_load(f)

    counter = 0

    def run_val(data):
        nonlocal counter
        counter += 1
        cfg_file = tmp_path / f"test_edge_{counter}.yaml"
        with open(cfg_file, "w", encoding="utf-8") as f:
            yaml.safe_dump(data, f)
        return validate_config(cfg_file, "templates/config.template.yaml")

    # 1. gate_timeout_seconds: True deve essere rifiutato
    d1 = get_base_config()
    d1["global"]["gate_timeout_seconds"] = True
    errs1 = run_val(d1)
    assert any("gate_timeout_seconds" in e for e in errs1), f"Atteso errore gate_timeout_seconds, ottenuto: {errs1}"

    # 2. compaction: {trigger_ratio: True} deve essere rifiutato
    d2 = get_base_config()
    d2["global"]["compaction"]["trigger_ratio"] = True
    errs2 = run_val(d2)
    assert any("compaction.trigger_ratio" in e for e in errs2), f"Atteso errore trigger_ratio, ottenuto: {errs2}"

    # 3. compaction: {target_ratio: True} e {max_tool_output_chars: True}
    d3 = get_base_config()
    d3["global"]["compaction"]["target_ratio"] = True
    errs3 = run_val(d3)
    assert any("compaction.target_ratio" in e for e in errs3), f"Atteso errore target_ratio, ottenuto: {errs3}"

    d3b = get_base_config()
    d3b["global"]["compaction"]["max_tool_output_chars"] = True
    errs3b = run_val(d3b)
    assert any("compaction.max_tool_output_chars" in e for e in errs3b), f"Atteso errore max_tool_output_chars, ottenuto: {errs3b}"

    # 4. compaction: target_ratio >= trigger_ratio (es. trigger 0.5, target 0.9) deve essere rifiutato
    d4 = get_base_config()
    d4["global"]["compaction"]["trigger_ratio"] = 0.5
    d4["global"]["compaction"]["target_ratio"] = 0.9
    errs4 = run_val(d4)
    assert any("compaction.target_ratio" in e and "trigger_ratio" in e for e in errs4), f"Atteso errore relazionale target_ratio < trigger_ratio, ottenuto: {errs4}"

    # 5. debug_channel: {file_path: 123} e {chat_id: [1, 2]} devono essere rifiutati
    d5 = get_base_config()
    d5["debug_channel"]["file_path"] = 123
    errs5 = run_val(d5)
    assert any("debug_channel.file_path" in e for e in errs5), f"Atteso errore debug_channel.file_path, ottenuto: {errs5}"

    d6 = get_base_config()
    d6["debug_channel"]["chat_id"] = [1, 2]
    errs6 = run_val(d6)
    assert any("debug_channel.chat_id" in e for e in errs6), f"Atteso errore debug_channel.chat_id, ottenuto: {errs6}"

    # 6. debug_channel: {target: 123} non-string
    d7 = get_base_config()
    d7["debug_channel"]["target"] = 123
    errs7 = run_val(d7)
    assert any("debug_channel.target" in e for e in errs7), f"Atteso errore debug_channel.target, ottenuto: {errs7}"


# ── 4. Test di Hardening & Concorrenza (Iteration 2) ─────────────────────────

@pytest.mark.asyncio
async def test_debug_channel_send_failure_on_readonly_or_invalid_file(tmp_path: Path):
    """Verifica che DebugChannel.send() restituisca False quando la scrittura su file fallisce."""
    import os
    import stat

    # File read-only
    ro_file = tmp_path / "readonly_debug.log"
    ro_file.write_text("initial", encoding="utf-8")
    os.chmod(ro_file, stat.S_IREAD)

    try:
        dc_ro = DebugChannel(enabled=True, target="file", file_path=ro_file)
        success = await dc_ro.send("Test log message")
        assert success is False
    finally:
        os.chmod(ro_file, stat.S_IWRITE)

    # File path non valido (cartella usata come file)
    dir_path = tmp_path / "invalid_as_dir"
    dir_path.mkdir(parents=True, exist_ok=True)
    dc_dir = DebugChannel(enabled=True, target="file", file_path=dir_path)
    res_dir = await dc_dir.send("Test on directory path")
    assert res_dir is False


def test_debug_channel_multithreaded_concurrency(tmp_path: Path):
    """Verifica che scritture concorrenti multi-thread su target 'file' non perdano righe."""
    import threading

    log_file = tmp_path / "concurrent_debug.log"
    dc = DebugChannel(enabled=True, target="file", file_path=log_file)

    num_threads = 10
    messages_per_thread = 50
    total_expected = num_threads * messages_per_thread

    def worker_target(thread_id: int):
        for i in range(messages_per_thread):
            dc.emit(f"thread-{thread_id}-msg-{i}")

    threads = [threading.Thread(target=worker_target, args=(t,)) for t in range(num_threads)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert log_file.exists()
    lines = [line.strip() for line in log_file.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(lines) == total_expected


@pytest.mark.asyncio
async def test_debug_channel_none_guards():
    """Verifica che format_turn_start con query=None e format_turn_complete con duration_sec=None non sollevino TypeError."""
    dc = DebugChannel(enabled=True, target="terminal")

    # query=None in format_turn_start e turn_start
    msg_start = dc.format_turn_start("AgentZero", query=None)
    assert "🟡 [AgentZero] Inizio elaborazione" in msg_start
    await dc.turn_start("AgentZero", query=None)

    # duration_sec=None in format_turn_complete e turn_complete
    msg_complete = dc.format_turn_complete("AgentZero", duration_sec=None)
    assert "🟢 [AgentZero] Turno completato" in msg_complete
    assert "0.00s" in msg_complete
    await dc.turn_complete("AgentZero", duration_sec=None)


def test_reset_debug_channel_export_and_synchronization():
    """Verifica che reset_debug_channel sia esportato in core.common e che LoggerManager resti sincronizzato."""
    from core.common import reset_debug_channel as exported_reset_debug_channel
    import core.common

    assert "reset_debug_channel" in core.common.__all__
    assert callable(exported_reset_debug_channel)

    LoggerManager.reset()
    lm_dc1 = LoggerManager.get_debug_channel()
    exported_reset_debug_channel()
    lm_dc2 = LoggerManager.get_debug_channel()

    assert lm_dc2 is not lm_dc1
    assert lm_dc2 is get_debug_channel()


def test_config_validation_rejects_debug_channel_file_path_none(tmp_path: Path):
    """Verifica che validate_config rifiuti debug_channel.file_path impostato a None."""
    import yaml

    with open("config.yaml", "r", encoding="utf-8") as f:
        data = yaml.safe_load(f)

    data["debug_channel"]["file_path"] = None
    bad_cfg = tmp_path / "bad_fp_none.yaml"
    with open(bad_cfg, "w", encoding="utf-8") as f:
        yaml.safe_dump(data, f)

    errors = validate_config(bad_cfg, "templates/config.template.yaml")
    assert any("debug_channel.file_path" in e for e in errors), f"Atteso errore su file_path None, ottenuto: {errors}"


def test_config_validation_rejects_partial_compaction_ratios(tmp_path: Path):
    """Verifica che validate_config rifiuti configurazioni parziali di compattazione incoerenti."""
    import yaml

    def check_compaction(compaction_dict):
        with open("config.yaml", "r", encoding="utf-8") as f:
            data = yaml.safe_load(f)
        data["global"]["compaction"] = compaction_dict
        cfg_file = tmp_path / f"test_comp_{len(compaction_dict)}_{list(compaction_dict.keys())[0]}.yaml"
        with open(cfg_file, "w", encoding="utf-8") as f:
            yaml.safe_dump(data, f)
        return validate_config(cfg_file, "templates/config.template.yaml")

    # Solo trigger_ratio: 0.50 (template target default è 0.60 -> target >= trigger)
    errs_tr_only = check_compaction({"trigger_ratio": 0.50})
    assert any("compaction.target_ratio" in e and "trigger_ratio" in e for e in errs_tr_only), (
        f"Atteso errore relazionale su trigger_ratio 0.50, ottenuto: {errs_tr_only}"
    )

    # Solo target_ratio: 0.90 (template trigger default è 0.85 -> target >= trigger)
    errs_tgt_only = check_compaction({"target_ratio": 0.90})
    assert any("compaction.target_ratio" in e and "trigger_ratio" in e for e in errs_tgt_only), (
        f"Atteso errore relazionale su target_ratio 0.90, ottenuto: {errs_tgt_only}"
    )

    # Entrambi: trigger 0.50 e target 0.90
    errs_both = check_compaction({"trigger_ratio": 0.50, "target_ratio": 0.90})
    assert any("compaction.target_ratio" in e and "trigger_ratio" in e for e in errs_both), (
        f"Atteso errore relazionale su trigger 0.50 e target 0.90, ottenuto: {errs_both}"
    )

