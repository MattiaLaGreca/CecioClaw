"""Validazione deterministica e hardcoded di config.yaml.

Controlla esplicitamente i campi obbligatori di sistema e la loro coerenza
relazionale (default_agent, default_model, providers, agents), fornendo
messaggi diagnostici precisi in italiano.

Include inoltre la gestione dell'iniezione e aggiornamento dei blocchi
di documentazione semantica delimitati dai tag # <DOC:...> # </DOC:...>.
"""

from __future__ import annotations

import os
import re
import sys
import yaml
from pathlib import Path
from typing import List, Optional

try:
    from .config_backup import (
        save_backup,
        save_invalid_snapshot,
        restore_latest_backup,
        generate_backup_from_template,
    )
except ImportError:
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
    from core.config.config_backup import (
        save_backup,
        save_invalid_snapshot,
        restore_latest_backup,
        generate_backup_from_template,
    )


# ── Validazione deterministica ───────────────────────────────────────────────

def validate_config(config_path: str | Path, template_path: Optional[str | Path] = None) -> List[str]:
    """Valida config.yaml in modo deterministico e hardcoded.

    Controlla:
      1. Presenza e correttezza dei campi obbligatori di sistema.
      2. Coerenza relazionale tra agenti, modelli e provider.

    Restituisce una lista di stringhe con i messaggi di errore riscontrati.
    Una lista vuota indica che la configurazione è valida.
    """
    config_file = Path(config_path)
    if not config_file.exists():
        return [f"File di configurazione non trovato: {config_file}"]

    try:
        with open(config_file, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f)
    except yaml.YAMLError as exc:
        return [f"Errore di sintassi YAML in '{config_file}': {exc}"]
    except Exception as exc:
        return [f"Impossibile leggere '{config_file}': {exc}"]

    if not isinstance(data, dict):
        return [f"Il file '{config_file}' non contiene una struttura YAML valida (dizionario atteso alla radice)."]

    errors: List[str] = []

    # 1. Sezione 'global'
    global_cfg = data.get("global")
    if not isinstance(global_cfg, dict):
        errors.append("Sezione obbligatoria 'global' mancante o non valida.")
        default_agent = None
        default_model = None
    else:
        # global.default_agent
        default_agent = global_cfg.get("default_agent")
        if not default_agent or not isinstance(default_agent, str) or not default_agent.strip():
            errors.append("Il campo 'global.default_agent' è obbligatorio e non può essere vuoto.")
            default_agent = None
        else:
            default_agent = default_agent.strip()

        # global.default_model
        default_model = global_cfg.get("default_model")
        if not default_model or not isinstance(default_model, str) or not default_model.strip():
            errors.append("Il campo 'global.default_model' è obbligatorio e non può essere vuoto.")
            default_model = None
        else:
            default_model = default_model.strip()
            dm_parts = default_model.split("/")
            if len(dm_parts) != 2 or not dm_parts[0].strip() or not dm_parts[1].strip():
                errors.append(
                    f"Il campo 'global.default_model' deve essere nel formato 'provider/modello' (trovato: '{default_model}')."
                )

        # global.gate_timeout_seconds (opzionale)
        if "gate_timeout_seconds" in global_cfg:
            gts = global_cfg.get("gate_timeout_seconds")
            if isinstance(gts, bool) or not isinstance(gts, (int, float)) or gts <= 0:
                errors.append(f"Il campo 'global.gate_timeout_seconds' deve essere un numero positivo (trovato: {gts}).")

        # global.compaction (opzionale)
        if "compaction" in global_cfg:
            comp_cfg = global_cfg.get("compaction")
            if not isinstance(comp_cfg, dict):
                errors.append("Il campo 'global.compaction' deve essere un dizionario.")
            else:
                tr_val = None
                tgt_val = None
                if "trigger_ratio" in comp_cfg:
                    tr = comp_cfg.get("trigger_ratio")
                    if isinstance(tr, bool) or not isinstance(tr, (int, float)) or not (0.0 < tr <= 1.0):
                        errors.append(f"Il campo 'global.compaction.trigger_ratio' deve essere compreso tra 0 e 1 (trovato: {tr}).")
                    else:
                        tr_val = float(tr)
                if "target_ratio" in comp_cfg:
                    tgt = comp_cfg.get("target_ratio")
                    if isinstance(tgt, bool) or not isinstance(tgt, (int, float)) or not (0.0 < tgt <= 1.0):
                        errors.append(f"Il campo 'global.compaction.target_ratio' deve essere compreso tra 0 e 1 (trovato: {tgt}).")
                    else:
                        tgt_val = float(tgt)
                effective_tr = tr_val if tr_val is not None else 0.85
                effective_tgt = tgt_val if tgt_val is not None else 0.60
                if (tr_val is not None or tgt_val is not None) and effective_tgt >= effective_tr:
                    errors.append(
                        f"Il campo 'global.compaction.target_ratio' ({effective_tgt}) deve essere inferiore a 'trigger_ratio' ({effective_tr})."
                    )
                if "cut_thinking" in comp_cfg:
                    ct = comp_cfg.get("cut_thinking")
                    if not isinstance(ct, bool):
                        errors.append(f"Il campo 'global.compaction.cut_thinking' deve essere un booleano (trovato: {ct}).")
                if "max_tool_output_chars" in comp_cfg:
                    mtc = comp_cfg.get("max_tool_output_chars")
                    if isinstance(mtc, bool) or not isinstance(mtc, int) or mtc < 0:
                        errors.append(f"Il campo 'global.compaction.max_tool_output_chars' deve essere un intero >= 0 (trovato: {mtc}).")

    # 2. Sezione 'providers'
    providers_cfg = data.get("providers")
    if not isinstance(providers_cfg, dict) or len(providers_cfg) == 0:
        errors.append("Sezione obbligatoria 'providers' mancante o vuota (almeno 1 provider richiesto).")
        providers_dict = {}
    else:
        providers_dict = providers_cfg
        for p_name, p_data in providers_dict.items():
            if not isinstance(p_data, dict):
                errors.append(f"La configurazione del provider '{p_name}' deve essere un dizionario.")
                continue

            # base_url obbligatorio
            base_url = p_data.get("base_url")
            if not base_url or not isinstance(base_url, str) or not base_url.strip():
                errors.append(f"Il provider '{p_name}' richiede il campo obbligatorio 'base_url' (stringa non vuota).")

            # models obbligatorio con almeno 1 modello
            models = p_data.get("models")
            if not isinstance(models, dict) or len(models) == 0:
                errors.append(f"Il provider '{p_name}' non definisce alcun modello in 'models' (almeno 1 modello richiesto).")
            else:
                for m_name, m_data in models.items():
                    if not isinstance(m_data, dict):
                        errors.append(f"La configurazione del modello '{m_name}' nel provider '{p_name}' deve essere un dizionario.")
                        continue
                    m_id = m_data.get("id")
                    if not m_id or not isinstance(m_id, str) or not str(m_id).strip():
                        errors.append(
                            f"Il modello '{m_name}' del provider '{p_name}' richiede il campo obbligatorio 'id' (stringa non vuota)."
                        )

    # 3. Sezione 'agents'
    agents_cfg = data.get("agents")
    if not isinstance(agents_cfg, dict) or len(agents_cfg) == 0:
        errors.append("Sezione obbligatoria 'agents' mancante o vuota (almeno 1 agente richiesto).")
        agents_dict = {}
    else:
        agents_dict = agents_cfg
        for agent_name, agent_data in agents_dict.items():
            if not isinstance(agent_data, dict):
                continue

            # system_access (opzionale, bool)
            if "system_access" in agent_data:
                sa = agent_data.get("system_access")
                if not isinstance(sa, bool):
                    errors.append(
                        f"Il campo 'system_access' dell'agente '{agent_name}' deve essere un booleano (trovato: {sa})."
                    )

            # allowed_dirs (opzionale, list of str)
            if "allowed_dirs" in agent_data:
                ad = agent_data.get("allowed_dirs")
                if not isinstance(ad, list):
                    errors.append(
                        f"Il campo 'allowed_dirs' dell'agente '{agent_name}' deve essere una lista di percorsi."
                    )
                else:
                    for item in ad:
                        if not isinstance(item, str):
                            errors.append(
                                f"Ogni elemento in 'allowed_dirs' dell'agente '{agent_name}' deve essere una stringa (trovato: {type(item).__name__})."
                            )

    # 3b. Sezione 'subagents' (opzionale)
    if "subagents" in data:
        sub_cfg = data.get("subagents")
        if not isinstance(sub_cfg, dict):
            errors.append("La sezione 'subagents' deve essere un dizionario.")
        else:
            if "default_timeout" in sub_cfg:
                try:
                    to_val = float(sub_cfg["default_timeout"])
                    if to_val <= 0:
                        errors.append("Il campo 'subagents.default_timeout' deve essere un numero positivo.")
                except (ValueError, TypeError):
                    errors.append("Il campo 'subagents.default_timeout' deve essere un valore numerico.")
            if "max_depth" in sub_cfg:
                try:
                    md_val = int(sub_cfg["max_depth"])
                    if md_val < 1:
                        errors.append("Il campo 'subagents.max_depth' deve essere un intero >= 1.")
                except (ValueError, TypeError):
                    errors.append("Il campo 'subagents.max_depth' deve essere un intero.")

    # 3c. Sezione 'debug_channel' (opzionale)
    if "debug_channel" in data:
        dc_cfg = data.get("debug_channel")
        if not isinstance(dc_cfg, dict):
            errors.append("La sezione 'debug_channel' deve essere un dizionario.")
        else:
            if "enabled" in dc_cfg and not isinstance(dc_cfg.get("enabled"), bool):
                errors.append("Il campo 'debug_channel.enabled' deve essere un booleano.")
            if "target" in dc_cfg:
                target_raw = dc_cfg.get("target")
                if not isinstance(target_raw, str) or target_raw.lower().strip() not in ("terminal", "cli", "telegram", "file"):
                    errors.append(f"Il campo 'debug_channel.target' deve essere uno tra 'terminal', 'cli', 'telegram', 'file' (trovato: {target_raw!r}).")
            if "chat_id" in dc_cfg and dc_cfg["chat_id"] is not None:
                cid = dc_cfg.get("chat_id")
                if isinstance(cid, bool) or not isinstance(cid, (str, int)):
                    errors.append(f"Il campo 'debug_channel.chat_id' deve essere una stringa o un intero (trovato: {cid!r}).")
            if "file_path" in dc_cfg:
                fp = dc_cfg.get("file_path")
                if fp is None or isinstance(fp, bool) or not isinstance(fp, str) or not fp.strip():
                    errors.append(f"Il campo 'debug_channel.file_path' deve essere una stringa non vuota (trovato: {fp!r}).")

    # 3d. Sezione 'memory' (opzionale)
    if "memory" in data:
        mem_cfg = data.get("memory")
        if not isinstance(mem_cfg, dict):
            errors.append("La sezione 'memory' deve essere un dizionario.")
        else:
            if "rolling_buffer_size" in mem_cfg:
                rbs = mem_cfg.get("rolling_buffer_size")
                if isinstance(rbs, bool) or not isinstance(rbs, int) or rbs < 0:
                    errors.append(f"Il campo 'memory.rolling_buffer_size' deve essere un intero >= 0 (trovato: {rbs}).")

    # 4. Coerenza relazionale
    # A. default_agent deve esistere in agents
    if default_agent and agents_dict:
        if default_agent not in agents_dict:
            errors.append(
                f"L'agente predefinito '{default_agent}' specificato in 'global.default_agent' non esiste nella sezione 'agents'."
            )

    # B. default_model deve esistere in providers
    if default_model and providers_dict:
        dm_parts = default_model.split("/")
        if len(dm_parts) == 2 and dm_parts[0].strip() and dm_parts[1].strip():
            def_prov, def_mod = dm_parts[0].strip(), dm_parts[1].strip()
            if def_prov not in providers_dict:
                errors.append(
                    f"Il modello predefinito '{default_model}' fa riferimento al provider '{def_prov}' che non esiste in 'providers'."
                )
            else:
                prov_models = providers_dict[def_prov].get("models") if isinstance(providers_dict[def_prov], dict) else None
                if isinstance(prov_models, dict) and def_mod not in prov_models:
                    errors.append(
                        f"Il modello predefinito '{default_model}' fa riferimento al modello '{def_mod}' che non esiste nei modelli del provider '{def_prov}'."
                    )

    # C. Ciascun agente: verifica model e fallback_model
    if agents_dict and providers_dict:
        for agent_name, agent_data in agents_dict.items():
            if not isinstance(agent_data, dict):
                continue

            # model dell'agente (se specificato)
            ag_model = agent_data.get("model")
            if ag_model and isinstance(ag_model, str) and ag_model.strip():
                if not (ag_model.strip().startswith("<") and ag_model.strip().endswith(">")):
                    ag_parts = ag_model.strip().split("/")
                    if len(ag_parts) != 2 or not ag_parts[0].strip() or not ag_parts[1].strip():
                        errors.append(
                            f"L'agente '{agent_name}' specifica un modello non valido '{ag_model}' (formato atteso: 'provider/modello')."
                        )
                    else:
                        p_name, m_name = ag_parts[0].strip(), ag_parts[1].strip()
                        if p_name not in providers_dict:
                            errors.append(
                                f"L'agente '{agent_name}' utilizza il modello '{ag_model}', ma il provider '{p_name}' non esiste in 'providers'."
                            )
                        else:
                            prov_models = providers_dict[p_name].get("models") if isinstance(providers_dict[p_name], dict) else None
                            if isinstance(prov_models, dict) and m_name not in prov_models:
                                errors.append(
                                    f"L'agente '{agent_name}' utilizza il modello '{ag_model}', ma il modello '{m_name}' non esiste nel provider '{p_name}'."
                                )

            # fallback_model dell'agente (se specificato)
            ag_fb = agent_data.get("fallback_model")
            if ag_fb and isinstance(ag_fb, str) and ag_fb.strip():
                if not (ag_fb.strip().startswith("<") and ag_fb.strip().endswith(">")):
                    fb_parts = ag_fb.strip().split("/")
                    if len(fb_parts) != 2 or not fb_parts[0].strip() or not fb_parts[1].strip():
                        errors.append(
                            f"L'agente '{agent_name}' specifica un fallback_model non valido '{ag_fb}' (formato atteso: 'provider/modello')."
                        )
                    else:
                        p_name, m_name = fb_parts[0].strip(), fb_parts[1].strip()
                        if p_name not in providers_dict:
                            errors.append(
                                f"L'agente '{agent_name}' definisce fallback_model='{ag_fb}', ma il provider '{p_name}' non esiste in 'providers'."
                            )
                        else:
                            prov_models = providers_dict[p_name].get("models") if isinstance(providers_dict[p_name], dict) else None
                            if isinstance(prov_models, dict) and m_name not in prov_models:
                                errors.append(
                                    f"L'agente '{agent_name}' definisce fallback_model='{ag_fb}', ma il modello '{m_name}' non esiste nel provider '{p_name}'."
                                )

    return errors


# ── Iniezione commenti semantici taggati ─────────────────────────────────────

def inject_semantic_docs(config_path: str | Path, template_path: str | Path) -> bool:
    """Estrae i blocchi # <DOC:sezione> dal template e li inietta/aggiorna in config.yaml.

    Preserva integralmente tutti i valori, le strutture e la formattazione
    impostata dall'utente in config.yaml.
    """
    config_file = Path(config_path)
    template_file = Path(template_path)

    if not config_file.exists() or not template_file.exists():
        return False

    template_text = template_file.read_text(encoding="utf-8")
    config_text = config_file.read_text(encoding="utf-8")

    # Estrae tutti i blocchi taggati: # <DOC:tag> ... # </DOC:tag>
    doc_pattern = re.compile(r"(# <DOC:(\w+)>.*?# </DOC:\2>)", re.DOTALL)
    blocks = doc_pattern.findall(template_text)

    if not blocks:
        return False

    updated_config = config_text

    for full_block, tag in blocks:
        existing_block_pattern = re.compile(rf"# <DOC:{tag}>.*?# </DOC:{tag}>\n?", re.DOTALL)

        if existing_block_pattern.search(updated_config):
            # Se il blocco esiste già, aggiornalo con quello del template
            updated_config = existing_block_pattern.sub(full_block + "\n", updated_config, count=1)
        else:
            # Se non esiste ancora nel config utente:
            if tag == "header":
                # In cima al file
                updated_config = full_block + "\n\n" + updated_config.lstrip()
            else:
                # Inserisci sopra la chiave di sezione (es. 'global:', 'providers:', 'agents:')
                section_pattern = re.compile(rf"^({tag}:)", re.MULTILINE)
                if section_pattern.search(updated_config):
                    updated_config = section_pattern.sub(full_block + "\n\\1", updated_config, count=1)
                else:
                    # Se non corrisponde a una chiave di primo livello (es. DOC:scheduler), appendi alla fine
                    updated_config = updated_config.rstrip() + "\n\n" + full_block + "\n"

    # Normalizza eventuali sequenze di più di due newlines consecutive
    updated_config = re.sub(r"\n{3,}", "\n\n", updated_config)

    if updated_config != config_text:
        config_file.write_text(updated_config, encoding="utf-8")

    return True


# ── Esecuzione validazione con diagnostica e backup ─────────────────────────

def run_validation(config_path: str | Path, config_template_path: str | Path) -> bool:
    """Esegue la validazione e applica le politiche di backup/recovery.

    Su successo:
      - Sincronizza i blocchi di documentazione semantica.
      - Salva un backup valido con timestamp in .backups/config/.
    Su errore:
      - Salva uno snapshot invalido e il relativo file di log in .backups/config/invalid/.
      - Stampa a video una diagnostica chiara e sintetica.
      - Ripristina l'ultimo backup valido disponibile.
    """
    errors = validate_config(config_path, config_template_path)

    if errors:
        # Salva snapshot invalido e report dettagliato
        invalid_yaml, invalid_log = save_invalid_snapshot(config_path, errors)

        print("\n" + "⚠️  ERRORE DI VALIDAZIONE CONFIGURAZIONE")
        print("─" * 60)
        print(f"Motivo principale: {errors[0]}")
        if len(errors) > 1:
            print(f"(Altri {len(errors) - 1} errori rilevati)")
        print(f"Report dettagliato salvato in: {invalid_log.resolve()}")
        print(f"Copia del file errato in:      {invalid_yaml.resolve()}")
        print("─" * 60)

        # Ripristino dell'ultimo backup valido
        print("Tentativo di ripristino dell'ultimo backup valido...")
        restored = restore_latest_backup(config_path)
        if restored:
            print("✅ Ultimo backup valido ripristinato con successo. Riavvia l'applicazione.\n")
        else:
            print("Nessun backup disponibile. Generazione di una configurazione dal template...")
            gen_ok = generate_backup_from_template(config_template_path, config_path)
            if gen_ok:
                print("✅ Configurazione rigenerata dal template. Riavvia l'applicazione.\n")
            else:
                print("❌ Impossibile ripristinare il file di configurazione. Verificare manualmente.\n")
        return False

    # Validazione superata
    inject_semantic_docs(config_path, config_template_path)
    backup_file = save_backup(config_path)
    if backup_file:
        print(f"✅ Configurazione valida. Backup registrato: {backup_file.name}")
    return True