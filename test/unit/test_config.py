"""Unit and integration tests for Configuration & ConfigStore subsystem.

Consolidated domain test module covering:
- Schema validation, semantic docs re-injection, and invalid snapshot recovery.
- ConfigStore multi-key caching, reload clearing, and deepcopy immutability.
- Multi-threaded concurrent reads and reload synchronization.
- Async and sync reload callback dispatching.
- Environment variable expansion (${VAR:-default}) and .env loading.
- Inline scheduler documentation block verification.
- TelegramChannel debug chat ID resolution with real ConfigStore.
"""

import asyncio
import copy
import os
import re
import shutil
import tempfile
import threading
import time
from pathlib import Path
from unittest.mock import patch

import pytest
import yaml

from core.channels.telegram.telegram_channel import TelegramChannel
from core.common.exceptions import ConfigKeyError
from core.common.paths import Paths
from core.config import expand_env_vars, load_dotenv_if_present
from core.config.config_backup import (
    get_latest_backup,
    restore_latest_backup,
    save_backup,
    save_invalid_snapshot,
)
from core.config.read_config import ConfigStore
from core.config.validate_config import inject_semantic_docs, validate_config

CONFIG_PATH = Paths.config
TEMPLATE_PATH = Paths.config_template


@pytest.fixture
def valid_config_file(tmp_path):
    """Generates a valid, minimal config.yaml file in tmp_path for unit testing."""
    cfg = tmp_path / "valid_config.yaml"
    data = {
        "global": {
            "default_agent": "TestBot",
            "default_model": "TestProvider/test-model",
        },
        "providers": {
            "TestProvider": {
                "base_url": "http://127.0.0.1:1234/v1",
                "models": {
                    "test-model": {
                        "id": "test-model-v1",
                    },
                    "test.model.with.dots": {
                        "id": "test-model-dots-v1",
                    },
                },
            },
        },
        "agents": {
            "TestBot": {
                "model": "TestProvider/test-model",
            },
        },
    }
    cfg.write_text(yaml.dump(data), encoding="utf-8")
    return cfg


# ─── 1. Test Config Valido ──────────────────────────────────────────


def test_current_config_is_valid(valid_config_file):
    """Un config valido conforme a CecioClaw deve superare la validazione senza errori."""
    errors = validate_config(valid_config_file, TEMPLATE_PATH)
    assert errors == [], f"Errori inattesi nella validazione del config: {errors}"


def test_config_store_validate_and_backup(valid_config_file):
    """ConfigStore.validate() deve restituire True su un config valido e creare un backup."""
    store = ConfigStore(valid_config_file, TEMPLATE_PATH)
    assert store.validate() is True

    latest = get_latest_backup(valid_config_file)
    assert latest is not None
    assert latest.exists()
    assert latest.name.startswith("config_")


# ─── 2. Test Fallback Opzionali ──────────────────────────────────────


def test_optional_fallback_agent_fields(valid_config_file):
    """Campi omessi negli agenti devono ereditare i valori di default dal template."""
    store = ConfigStore(valid_config_file, TEMPLATE_PATH)

    streaming = store.get("agents.TestBot.streaming")
    assert streaming is True, f"Atteso True dal template, ottenuto {streaming}"

    new_session = store.get("agents.TestBot.new_session_on_startup")
    assert new_session is False, f"Atteso False dal template, ottenuto {new_session}"


def test_optional_fallback_model_fields(valid_config_file):
    """Campi omessi nei modelli (anche con punti nel nome) ereditano dal template."""
    store = ConfigStore(valid_config_file, TEMPLATE_PATH)

    temp = store.get("providers.TestProvider.models.test-model.temperature")
    assert temp == 0.7, f"Atteso 0.7 dal template, ottenuto {temp}"

    max_tok = store.get("providers.TestProvider.models.test-model.max_tokens")
    assert max_tok == 4096, f"Atteso 4096 dal template, ottenuto {max_tok}"

    gen_temp = store.get("providers.TestProvider.models.test.model.with.dots.temperature")
    assert gen_temp == 0.7, f"Atteso 0.7 dal template per modello con punto, ottenuto {gen_temp}"


def test_optional_fallback_tool_flags(valid_config_file):
    """Flag dei tool omessi ereditano i default del template."""
    store = ConfigStore(valid_config_file, TEMPLATE_PATH)

    gate_before = store.get("agents.TestBot.tools.search_file.gate_before_use")
    assert gate_before is False

    keep_to_ctx = store.get("agents.TestBot.tools.search_file.keep_to_context")
    assert keep_to_ctx is True


def test_non_existent_key_raises(valid_config_file):
    """Una chiave inesistente in entrambi i file deve sollevare ConfigKeyError."""
    store = ConfigStore(valid_config_file, TEMPLATE_PATH)
    with pytest.raises(ConfigKeyError):
        store.get("global.campo_inventato_inesistente")


# ─── 3. Test Rilevamento Errori Obbligatori e Relazionali ────────────


def test_missing_default_agent(tmp_path):
    """Mancanza di global.default_agent genera errore in italiano."""
    cfg = {
        "global": {"default_model": "Prov/Mod"},
        "providers": {"Prov": {"base_url": "http://localhost", "models": {"Mod": {"id": "m1"}}}},
        "agents": {"BradiBot": {}}
    }
    cfg_file = tmp_path / "config.yaml"
    cfg_file.write_text(yaml.dump(cfg), encoding="utf-8")

    errors = validate_config(cfg_file)
    assert any("default_agent" in e and "obbligatorio" in e for e in errors)


def test_default_agent_not_in_agents(tmp_path):
    """default_agent fa riferimento a un agente inesistente in 'agents'."""
    cfg = {
        "global": {"default_agent": "InesistenteBot", "default_model": "Prov/Mod"},
        "providers": {"Prov": {"base_url": "http://localhost", "models": {"Mod": {"id": "m1"}}}},
        "agents": {"BradiBot": {}}
    }
    cfg_file = tmp_path / "config.yaml"
    cfg_file.write_text(yaml.dump(cfg), encoding="utf-8")

    errors = validate_config(cfg_file)
    assert any("InesistenteBot" in e and "agents" in e for e in errors)


def test_invalid_default_model_format(tmp_path):
    """default_model senza slash genera errore di formato."""
    cfg = {
        "global": {"default_agent": "BradiBot", "default_model": "SoloModelloSenzaProvider"},
        "providers": {"Prov": {"base_url": "http://localhost", "models": {"Mod": {"id": "m1"}}}},
        "agents": {"BradiBot": {}}
    }
    cfg_file = tmp_path / "config.yaml"
    cfg_file.write_text(yaml.dump(cfg), encoding="utf-8")

    errors = validate_config(cfg_file)
    assert any("formato 'provider/modello'" in e for e in errors)


def test_default_model_provider_not_found(tmp_path):
    """default_model fa riferimento a un provider inesistente."""
    cfg = {
        "global": {"default_agent": "BradiBot", "default_model": "ProviderInesistente/Mod"},
        "providers": {"Prov": {"base_url": "http://localhost", "models": {"Mod": {"id": "m1"}}}},
        "agents": {"BradiBot": {}}
    }
    cfg_file = tmp_path / "config.yaml"
    cfg_file.write_text(yaml.dump(cfg), encoding="utf-8")

    errors = validate_config(cfg_file)
    assert any("ProviderInesistente" in e and "providers" in e for e in errors)


def test_provider_missing_base_url_and_models(tmp_path):
    """Provider privo di base_url o privo di models genera errori."""
    cfg = {
        "global": {"default_agent": "BradiBot", "default_model": "Prov/Mod"},
        "providers": {"Prov": {"models": {}}},
        "agents": {"BradiBot": {}}
    }
    cfg_file = tmp_path / "config.yaml"
    cfg_file.write_text(yaml.dump(cfg), encoding="utf-8")

    errors = validate_config(cfg_file)
    assert any("base_url" in e for e in errors)
    assert any("alcun modello" in e or "models" in e for e in errors)


def test_model_missing_id(tmp_path):
    """Modello privo di 'id' genera errore puntuale."""
    cfg = {
        "global": {"default_agent": "BradiBot", "default_model": "Prov/Mod"},
        "providers": {"Prov": {"base_url": "http://localhost", "models": {"Mod": {}}}},
        "agents": {"BradiBot": {}}
    }
    cfg_file = tmp_path / "config.yaml"
    cfg_file.write_text(yaml.dump(cfg), encoding="utf-8")

    errors = validate_config(cfg_file)
    assert any("'Mod'" in e and "'id'" in e for e in errors)


def test_agent_model_or_fallback_not_found(tmp_path):
    """Modello o fallback_model dell'agente con provider o modello inesistente."""
    cfg = {
        "global": {"default_agent": "BradiBot", "default_model": "Prov/Mod"},
        "providers": {"Prov": {"base_url": "http://localhost", "models": {"Mod": {"id": "m1"}}}},
        "agents": {
            "BradiBot": {
                "model": "FakeProvider/FakeModel",
                "fallback_model": "Prov/ModelloNonEsistente"
            }
        }
    }
    cfg_file = tmp_path / "config.yaml"
    cfg_file.write_text(yaml.dump(cfg), encoding="utf-8")

    errors = validate_config(cfg_file)
    assert any("FakeProvider" in e for e in errors)
    assert any("ModelloNonEsistente" in e for e in errors)


# ─── 4. Test Snapshot Invalido & Recovery ────────────────────────────


def test_invalid_snapshot_and_restore(tmp_path, valid_config_file):
    """Un config errato deve generare snapshot .yaml e .log e ripristinare il backup."""
    cfg_file = tmp_path / "config.yaml"
    tpl_file = tmp_path / "config_template.yaml"
    shutil.copy2(valid_config_file, cfg_file)
    shutil.copy2(TEMPLATE_PATH, tpl_file)

    # 1. Crea un primo backup valido
    store = ConfigStore(cfg_file, tpl_file)
    assert store.validate() is True
    valid_backup = get_latest_backup(cfg_file)
    assert valid_backup is not None

    # 2. Rendi il file config invalido introducendo un errore relazionale grave
    bad_cfg = yaml.safe_load(cfg_file.read_text(encoding="utf-8"))
    bad_cfg["global"]["default_agent"] = "GhostAgent"
    cfg_file.write_text(yaml.dump(bad_cfg), encoding="utf-8")

    # 3. Esegui la validazione: deve rilevare l'errore, salvare lo snapshot e ripristinare
    recovered = store.validate()
    assert recovered is True

    # Verifica presenza file in .backups/config/invalid/
    invalid_dir = tmp_path / ".backups" / "config" / "invalid"
    assert invalid_dir.exists()

    invalid_yamls = list(invalid_dir.glob("config_invalid_*.yaml"))
    invalid_logs = list(invalid_dir.glob("config_invalid_*.log"))
    assert len(invalid_yamls) >= 1
    assert len(invalid_logs) >= 1

    # Il log deve contenere l'errore specifico
    log_content = invalid_logs[0].read_text(encoding="utf-8")
    assert "GhostAgent" in log_content

    # Il file config.yaml deve essere stato ripristinato al contenuto valido
    restored_data = yaml.safe_load(cfg_file.read_text(encoding="utf-8"))
    assert restored_data["global"]["default_agent"] == "TestBot"


# ─── 5. Test Re-iniezione Commenti Semantici ─────────────────────────


def test_semantic_docs_re_injection(tmp_path, valid_config_file):
    """I blocchi # <DOC:...> devono essere iniettati automaticamente sopra ogni sezione."""
    cfg_file = tmp_path / "config.yaml"
    tpl_file = tmp_path / "config_template.yaml"
    shutil.copy2(valid_config_file, cfg_file)
    shutil.copy2(TEMPLATE_PATH, tpl_file)

    raw_content = cfg_file.read_text(encoding="utf-8")
    stripped = re.sub(r"# <DOC:\w+>.*?# </DOC:\w+>\n?", "", raw_content, flags=re.DOTALL)
    assert "# <DOC:global>" not in stripped
    assert "# <DOC:providers>" not in stripped
    assert "# <DOC:agents>" not in stripped
    cfg_file.write_text(stripped, encoding="utf-8")

    success = inject_semantic_docs(cfg_file, tpl_file)
    assert success is True

    updated = cfg_file.read_text(encoding="utf-8")
    assert "# <DOC:header>" in updated
    assert "# <DOC:global>" in updated
    assert "# <DOC:providers>" in updated
    assert "# <DOC:agents>" in updated

    parsed = yaml.safe_load(updated)
    assert parsed["global"]["default_agent"] == "TestBot"
    assert "TestProvider" in parsed["providers"]
    assert "TestBot" in parsed["agents"]


# ─── 6. Multi-Key Caching & Immutability Tests ───────────────────────────────


def test_config_store_multi_key_cache(valid_config_file):
    """Verify ConfigStore caches multiple keys independently in self._cache."""
    store = ConfigStore(valid_config_file, Paths.config_template)
    assert isinstance(store._cache, dict)

    val1 = store.get("global.default_agent")
    val2 = store.get("global.log_level")

    assert "global.default_agent" in store._cache
    assert "global.log_level" in store._cache
    assert store._cache["global.default_agent"] == val1
    assert store._cache["global.log_level"] == val2


def test_config_store_cache_cleared_on_reload(valid_config_file):
    """Verify reload() clears the multi-key dictionary cache."""
    store = ConfigStore(valid_config_file, Paths.config_template)
    store.get("global.default_agent")
    store.get("global.log_level")
    assert len(store._cache) >= 2

    store.reload()
    assert len(store._cache) == 0


def test_get_dict_returns_deepcopy(valid_config_file):
    """Verify get_dict returns a deepcopy so mutating the result does not affect store."""
    store = ConfigStore(valid_config_file, Paths.config_template)
    d1 = store.get_dict("global.telemetry")
    d1["mutated_key"] = "hacked"

    d2 = store.get_dict("global.telemetry")
    assert "mutated_key" not in d2
    assert "mutated_key" not in store._raw.get("global", {}).get("telemetry", {})


def test_get_list_returns_deepcopy(valid_config_file):
    """Verify get_list returns a deepcopy so mutating the list does not affect store."""
    store = ConfigStore(valid_config_file, Paths.config_template)
    l1 = store.get_list("agents.TestBot.shared_dirs")
    l1.append("mutated_dir")

    l2 = store.get_list("agents.TestBot.shared_dirs")
    assert "mutated_dir" not in l2
    assert "mutated_dir" not in store._raw.get("agents", {}).get("TestBot", {}).get("shared_dirs", [])


def test_config_store_deepcopy_immutability(valid_config_file):
    """Verify that mutating dictionaries/lists returned by get(), get_dict(), and get_list() NEVER mutates store cache."""
    store = ConfigStore(valid_config_file, Paths.config_template)

    # 1. get() returning dict must be immune to external mutation
    global_cfg = store.get("global")
    assert isinstance(global_cfg, dict)
    global_cfg["MALICIOUS_KEY"] = "ATTACK"

    global_cfg_2 = store.get("global")
    assert "MALICIOUS_KEY" not in global_cfg_2
    assert "MALICIOUS_KEY" not in store._raw["global"]

    # 2. get_dict() must return independent deepcopies
    tel_1 = store.get_dict("global.telemetry")
    tel_1["HACKED"] = True
    tel_2 = store.get_dict("global.telemetry")
    assert "HACKED" not in tel_2

    # 3. get_list() must return independent deepcopies
    list_1 = store.get_list("agents.TestBot.shared_dirs")
    list_1.append("UNWANTED_DIR")
    list_2 = store.get_list("agents.TestBot.shared_dirs")
    assert "UNWANTED_DIR" not in list_2


# ─── 7. Concurrency & Callback Tests ─────────────────────────────────────────


@pytest.mark.asyncio
async def test_config_store_on_reload_async_dispatch(valid_config_file):
    """Verify async and sync reload callbacks are dispatched safely to active event loop."""
    store = ConfigStore(valid_config_file, Paths.config_template)

    sync_called = []
    async_called = []

    def sync_callback(cfg):
        sync_called.append(cfg)

    async def async_callback(cfg):
        async_called.append(cfg)

    store.on_reload(sync_callback)
    store.on_reload(async_callback)

    store._dispatch_callbacks()
    await asyncio.sleep(0.05)

    assert len(sync_called) == 1
    assert isinstance(sync_called[0], dict)
    assert len(async_called) == 1
    assert isinstance(async_called[0], dict)


def test_config_store_concurrent_reads_during_reload_and_immutability(tmp_path):
    """Verify ConfigStore handles high-frequency concurrent get() calls during reload() without race conditions."""
    cfg_file = tmp_path / "config.yaml"
    tmpl_file = tmp_path / "config_template.yaml"

    initial_cfg = {
        "global": {"default_model": "test-model-v1", "max_tokens": 4096},
        "agents": {
            "BotA": {"tools": {"leggi_file": {}, "scrivi_file": {}}, "role": "worker"}
        }
    }
    cfg_file.write_text(yaml.dump(initial_cfg), encoding="utf-8")
    tmpl_file.write_text(yaml.dump(initial_cfg), encoding="utf-8")

    store = ConfigStore(cfg_file, tmpl_file)

    dict_val = store.get_dict("agents.BotA.tools")
    dict_val["malicious_mutation"] = True
    assert "malicious_mutation" not in store.get_dict("agents.BotA.tools")
    assert "malicious_mutation" not in store.get("agents.BotA.tools")

    callback_fired = []
    store.on_change(lambda d: callback_fired.append("on_change"))
    store.add_on_change(lambda d: callback_fired.append("add_on_change"))

    stop_event = threading.Event()
    errors = []

    def reader_worker():
        while not stop_event.is_set():
            try:
                m = store.get("global.default_model")
                assert "test-model" in m
                d = store.get_dict("agents.BotA.tools")
                assert "leggi_file" in d
                h = store.has("agents.BotA.role")
                assert h is True
                st = store.structure("global", max_depth=2)
                assert isinstance(st, dict)
            except Exception as e:
                errors.append(e)

    def reloader_worker():
        for i in range(15):
            new_data = copy.deepcopy(initial_cfg)
            new_data["global"]["default_model"] = f"test-model-v{i}"
            cfg_file.write_text(yaml.dump(new_data), encoding="utf-8")
            store.reload(notify=True)
            time.sleep(0.01)

    threads = [threading.Thread(target=reader_worker) for _ in range(8)]
    reloader = threading.Thread(target=reloader_worker)

    for t in threads:
        t.start()
    reloader.start()
    reloader.join()
    stop_event.set()
    for t in threads:
        t.join()

    assert not errors, f"Concurrent reader errors encountered: {errors}"
    assert len(callback_fired) >= 2


def test_config_store_multithreaded_caching_concurrency(valid_config_file):
    """Verify concurrent reads and reloads across 20 threads do not cause race conditions or corrupt the multi-key cache."""
    store = ConfigStore(valid_config_file, Paths.config_template)
    errors = []

    def reader_worker(thread_id: int):
        try:
            for _ in range(25):
                d_agent = store.get("global.default_agent")
                log_lvl = store.get_str("global.log_level")
                g_dict = store.get_dict("global")
                f_list = store.get_list("agents.TestBot.shared_dirs")
                assert isinstance(d_agent, str)
                assert isinstance(log_lvl, str)
                assert isinstance(g_dict, dict)
                assert isinstance(f_list, list)
                if thread_id % 5 == 0:
                    store.reload()
        except Exception as e:
            errors.append(e)

    threads = [threading.Thread(target=reader_worker, args=(i,)) for i in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert len(errors) == 0, f"Thread errors encountered: {errors}"


@pytest.mark.asyncio
async def test_config_store_async_and_sync_callback_dispatching(valid_config_file):
    """Verify that ConfigStore dispatches to sync, async coroutine, and coroutine-returning callbacks reliably."""
    store = ConfigStore(valid_config_file, Paths.config_template)

    sync_called = False
    async_called = False
    coro_func_called = False
    failing_called = False

    def sync_cb(data):
        nonlocal sync_called
        sync_called = True

    async def async_cb(data):
        nonlocal async_called
        async_called = True

    def returns_coro_cb(data):
        nonlocal coro_func_called
        async def _inner():
            nonlocal coro_func_called
            coro_func_called = True
        return _inner()

    def failing_cb(data):
        nonlocal failing_called
        failing_called = True
        raise RuntimeError("Intentionally failing callback to test resilience")

    store.on_reload(sync_cb)
    store.on_reload(async_cb)
    store.on_reload(returns_coro_cb)
    store.on_reload(failing_cb)

    store.reload(notify=True)
    await asyncio.sleep(0.05)

    assert sync_called is True
    assert async_called is True
    assert coro_func_called is True
    assert failing_called is True


# ─── 8. Environment Variable Expansion & Docs Tests ──────────────────────────


def test_expand_env_vars_with_existing_and_default():
    """Verify environment variable substitution for ${VAR} and ${VAR:-default}."""
    with patch.dict(os.environ, {"CECIO_TEST_HOST": "10.0.0.1", "CECIO_TEST_PORT": "8080"}):
        data = {
            "host": "${CECIO_TEST_HOST}",
            "port": "${CECIO_TEST_PORT:-9000}",
            "fallback_url": "${CECIO_MISSING_URL:-http://localhost:1234}",
            "empty_missing": "${CECIO_NO_DEF}",
            "nested_list": ["${CECIO_TEST_HOST}", "${CECIO_MISSING_ITEM:-default_item}"],
            "nested_dict": {
                "inner_val": "prefix_${CECIO_TEST_PORT}_suffix",
            },
            "int_val": 42,
            "bool_val": True,
        }
        expanded = expand_env_vars(data)

        assert expanded["host"] == "10.0.0.1"
        assert expanded["port"] == "8080"
        assert expanded["fallback_url"] == "http://localhost:1234"
        assert expanded["empty_missing"] == ""
        assert expanded["nested_list"] == ["10.0.0.1", "default_item"]
        assert expanded["nested_dict"]["inner_val"] == "prefix_8080_suffix"
        assert expanded["int_val"] == 42
        assert expanded["bool_val"] is True


def test_load_dotenv_if_present(tmp_path: Path):
    """Verify key-value extraction from .env into os.environ."""
    env_file = tmp_path / ".env"
    env_file.write_text(
        "# Commented line\n"
        "CECIO_NEW_SECRET=super_secret_123\n"
        "CECIO_QUOTED_VAR=\"quoted_val\"\n"
        "CECIO_SINGLE_QUOTED='single_quoted'\n"
        "EMPTY_VAL=\n",
        encoding="utf-8",
    )

    for k in ("CECIO_NEW_SECRET", "CECIO_QUOTED_VAR", "CECIO_SINGLE_QUOTED"):
        os.environ.pop(k, None)

    loaded = load_dotenv_if_present(env_file)
    assert loaded is True
    assert os.environ.get("CECIO_NEW_SECRET") == "super_secret_123"
    assert os.environ.get("CECIO_QUOTED_VAR") == "quoted_val"
    assert os.environ.get("CECIO_SINGLE_QUOTED") == "single_quoted"

    for k in ("CECIO_NEW_SECRET", "CECIO_QUOTED_VAR", "CECIO_SINGLE_QUOTED"):
        os.environ.pop(k, None)


def test_config_store_loads_and_expands_env_vars(tmp_path: Path):
    """Verify that ConfigStore expands ${VAR:-default} upon loading config.yaml."""
    config_file = tmp_path / "config.yaml"
    template_file = tmp_path / "config_template.yaml"

    config_file.write_text(
        "global:\n"
        "  default_agent: '${TEST_DEFAULT_AGENT:-BradiBot}'\n"
        "  default_model: 'LMStudio/${TEST_DEFAULT_MODEL:-Qwen3.6-35b-general}'\n",
        encoding="utf-8",
    )
    template_file.write_text("global:\n  default_agent: 'BradiBot'\n", encoding="utf-8")

    with patch.dict(os.environ, {"TEST_DEFAULT_AGENT": "TalpaBot"}):
        store = ConfigStore(config_file, template_file)
        assert store.get("global.default_agent") == "TalpaBot"
        assert store.get("global.default_model") == "LMStudio/Qwen3.6-35b-general"


def test_config_template_and_config_yaml_contain_doc_scheduler(tmp_path, valid_config_file):
    """Verify that config_template.yaml and injected config contain the DOC:scheduler documentation block."""
    template_content = Paths.config_template.read_text(encoding="utf-8")

    assert "# <DOC:scheduler>" in template_content
    assert "# </DOC:scheduler>" in template_content
    assert "routines.yaml" in template_content
    assert "heartbeat.yaml" in template_content
    assert "timers.json" in template_content

    cfg_file = tmp_path / "config_with_docs.yaml"
    shutil.copy2(valid_config_file, cfg_file)
    inject_semantic_docs(cfg_file, Paths.config_template)
    config_content = cfg_file.read_text(encoding="utf-8")

    assert "# <DOC:scheduler>" in config_content
    assert "# </DOC:scheduler>" in config_content
    assert "routines.yaml" in config_content
    assert "heartbeat.yaml" in config_content
    assert "timers.json" in config_content


def test_debug_chat_id_real_config_store_no_fatal_exception(valid_config_file):
    """Verify get_debug_chat_id with real ConfigStore never raises ConfigKeyError even if keys are absent."""
    real_store = ConfigStore(valid_config_file, Paths.config_template)
    tg = TelegramChannel(config_store=real_store)
    chat_id = tg.get_debug_chat_id()
    assert chat_id is None or isinstance(chat_id, str)
