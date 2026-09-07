"""Suite di test per M1.1 — Config & Template Hardening.

Verifica:
  1. Config Valido: validazione del config attuale e creazione backup.
  2. Fallback Opzionali: recupero trasparente dei default del template a runtime.
  3. Validazione Deterministica: controllo puntuale campi obbligatori e coerenza relazionale con errori in italiano.
  4. Snapshot Invalido & Recovery: generazione .yaml e .log in .backups/config/invalid/ e ripristino.
  5. Re-iniezione Commenti Semantici: iniezione e aggiornamento dei blocchi # <DOC:...>.
"""

import shutil
import tempfile
import yaml
from pathlib import Path
import pytest

from core.common.path_resolver import Paths
from core.common.exceptions import ConfigKeyError
from core.config.validate_config import validate_config, inject_semantic_docs
from core.config.config_backup import (
    save_backup,
    save_invalid_snapshot,
    restore_latest_backup,
    get_latest_backup,
)
from core.config.read_config import ConfigStore


CONFIG_PATH = Paths.config
TEMPLATE_PATH = Paths.config_template


# ─── 1. Test Config Valido ──────────────────────────────────────────

def test_current_config_is_valid():
    """Il config.yaml corrente di CecioClaw deve superare la validazione senza errori."""
    errors = validate_config(CONFIG_PATH, TEMPLATE_PATH)
    assert errors == [], f"Errori inattesi nella validazione del config corrente: {errors}"


def test_config_store_validate_and_backup():
    """ConfigStore.validate() deve restituire True sul config reale e creare un backup."""
    store = ConfigStore(CONFIG_PATH, TEMPLATE_PATH)
    assert store.validate() is True

    latest = get_latest_backup(CONFIG_PATH)
    assert latest is not None
    assert latest.exists()
    assert latest.name.startswith("config_")


# ─── 2. Test Fallback Opzionali ──────────────────────────────────────

def test_optional_fallback_agent_fields():
    """Campi omessi negli agenti devono ereditare i valori di default dal template."""
    store = ConfigStore(CONFIG_PATH, TEMPLATE_PATH)

    # In ResearchBot nel config.yaml non è specificato streaming né new_session_on_startup
    streaming = store.get("agents.ResearchBot.streaming")
    assert streaming is True, f"Atteso True dal template, ottenuto {streaming}"

    new_session = store.get("agents.ResearchBot.new_session_on_startup")
    assert new_session is False, f"Atteso False dal template, ottenuto {new_session}"


def test_optional_fallback_model_fields():
    """Campi omessi nei modelli (anche con punti nel nome) ereditano dal template."""
    store = ConfigStore(CONFIG_PATH, TEMPLATE_PATH)

    # Google/Gemini non specifica temperature né max_tokens in config.yaml
    temp = store.get("providers.Google.models.Gemini.temperature")
    assert temp == 0.7, f"Atteso 0.7 dal template, ottenuto {temp}"

    max_tok = store.get("providers.Google.models.Gemini.max_tokens")
    assert max_tok == 4096, f"Atteso 4096 dal template, ottenuto {max_tok}"

    # LMStudio.models.Qwen3.6-35b-general contiene punti nel nome del modello
    gen_temp = store.get("providers.LMStudio.models.Qwen3.6-35b-general.temperature")
    assert gen_temp == 0.7, f"Atteso 0.7 dal template per modello con punto, ottenuto {gen_temp}"


def test_optional_fallback_tool_flags():
    """Flag dei tool omessi ereditano i default del template."""
    store = ConfigStore(CONFIG_PATH, TEMPLATE_PATH)

    # BradiBot -> search_file non ha flag espliciti in config.yaml
    gate_before = store.get("agents.BradiBot.tools.search_file.gate_before_use")
    assert gate_before is False

    keep_to_ctx = store.get("agents.BradiBot.tools.search_file.keep_to_context")
    assert keep_to_ctx is True


def test_non_existent_key_raises():
    """Una chiave inesistente in entrambi i file deve sollevare ConfigKeyError."""
    store = ConfigStore(CONFIG_PATH, TEMPLATE_PATH)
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

def test_invalid_snapshot_and_restore(tmp_path):
    """Un config errato deve generare snapshot .yaml e .log e ripristinare il backup."""
    # Prepara cartella con config valido e template
    cfg_file = tmp_path / "config.yaml"
    tpl_file = tmp_path / "config_template.yaml"
    shutil.copy2(CONFIG_PATH, cfg_file)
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
    assert restored_data["global"]["default_agent"] == "BradiBot"


# ─── 5. Test Re-iniezione Commenti Semantici ─────────────────────────

def test_semantic_docs_re_injection(tmp_path):
    """I blocchi # <DOC:...> devono essere iniettati automaticamente sopra ogni sezione."""
    cfg_file = tmp_path / "config.yaml"
    tpl_file = tmp_path / "config_template.yaml"
    shutil.copy2(CONFIG_PATH, cfg_file)
    shutil.copy2(TEMPLATE_PATH, tpl_file)

    # Rimuovi tutti i commenti DOC dal file config
    raw_content = cfg_file.read_text(encoding="utf-8")
    import re
    stripped = re.sub(r"# <DOC:\w+>.*?# </DOC:\w+>\n?", "", raw_content, flags=re.DOTALL)
    assert "# <DOC:global>" not in stripped
    assert "# <DOC:providers>" not in stripped
    assert "# <DOC:agents>" not in stripped
    cfg_file.write_text(stripped, encoding="utf-8")

    # Esegui l'iniezione semantica
    success = inject_semantic_docs(cfg_file, tpl_file)
    assert success is True

    # Verifica ricomparsa dei blocchi
    updated = cfg_file.read_text(encoding="utf-8")
    assert "# <DOC:header>" in updated
    assert "# <DOC:global>" in updated
    assert "# <DOC:providers>" in updated
    assert "# <DOC:agents>" in updated

    # Verifica che i dati utente non siano stati alterati
    parsed = yaml.safe_load(updated)
    assert parsed["global"]["default_agent"] == "BradiBot"
    assert "LMStudio" in parsed["providers"]
    assert "BradiBot" in parsed["agents"]
