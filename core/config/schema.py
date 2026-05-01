"""Configuration schema definition and custom exceptions for CecioClaw."""

# ── Schema Unico di Verità ──
# Ogni campo definisce tipo, default, descrizione e se è obbligatorio.
# Questo elimina la necessità di sincronizzare manualmente template, docs e validazione.
CONFIG_SCHEMA = {
    "global": {
        "default_agent": {
            "type": str, 
            "default": "BradiBot", 
            "desc": "Agente predefinito da avviare al boot", 
            "required": True},
        "auto_install_deps": {
            "type": bool, 
            "default": True, 
            "desc": "Installa automaticamente le dipendenze mancanti all'avvio"},
        "gate_shell_commands": {
            "type": bool, 
            "default": True, 
            "desc": "Richiede approvazione utente prima di eseguire comandi shell tramite tool"},
        "log_level": {
            "type": str, 
            "default": "INFO", 
            "desc": "Livello di logging del sistema"},
        "provider": {
            "type": str, 
            "default": "lm_studio", 
            "desc": "Provider predefinito (fallback globale)"},
        "model": {
            "type": str, 
            "default": "lm_studio_default", 
            "desc": "Modello predefinito (fallback globale)"},
    },
    "providers": {
        "desc": "Definisce endpoint API, autenticazione e modelli disponibili.",
        "provider_fields": {
            "type": {
                "type": str,
                "required": True, 
                "desc": "Tipo API (es. openai_compatible)"},
            "base_url": {
                "type": str, 
                "required": True, 
                "desc": "URL base completamenti"},
            "api_key": {
                "type": str, 
                "default": "", 
                "desc": "Chiave API opzionale"},
        },
        "models_section": {
            "desc": "Definisce i modelli disponibili in questo provider.",
            "model_fields": {
                "provider": {
                    "type": str, 
                    "required": True, 
                    "desc": "Nome del provider genitore"},
                "id": {
                    "type": str, 
                    "required": True, 
                    "desc": "ID inviato all'API per selezionare il modello. Deve essere unico globalmente."},
                "temperature": {
                    "type": float, 
                    "default": 0.7, 
                    "desc": "Temperatura di generazione"},
                "max_tokens": {
                    "type": int, 
                    "default": 4096, 
                    "desc": "Token massimi per risposta"},
                "context_max_tokens": {
                    "type": int, 
                    "default": 100000, 
                    "desc": "Finestra di contesto in TOKEN (usato per memory management)"},
                "top_p": {
                    "type": float, 
                    "default": 1.0, 
                    "desc": "Nucleus sampling"},
                "top_k": {
                    "type": int, 
                    "default": 0, 
                    "desc": "Top-k sampling"},
                "min_p": {
                    "type": float, 
                    "default": 0.0, 
                    "desc": "Min-p sampling"},
                "presence_penalty": {
                    "type": float, 
                    "default": 0.0, 
                    "desc": "Penalità presenza"},
                "repetition_penalty": {
                    "type": float, 
                    "default": 1.0, 
                    "desc": "Penalità ripetizione"},
                "enable_thinking": {
                    "type": bool, 
                    "default": False, 
                    "desc": "Abilita modalità reasoning/thinking"},
            }
        }
    },
    "agents": {
        "desc": "Configurazione per ogni agente.",
        "agent_fields": {
            "config": {
                "working_directory": {
                    "type": str, 
                    "required": True, "desc": "Directory di lavoro dell'agente"},
                "shared_directories": {
                    "type": list, 
                    "default": [], 
                    "desc": "Directory condivise (normalizzato automaticamente in lista)"},
                "telegram_token": {
                    "type": str, 
                    "default": "", 
                    "desc": "Token bot Telegram"},
                "streaming": {
                    "type": bool, 
                    "default": False, 
                    "desc": "Abilita streaming risposte"},
                "summarize_on_load": {
                    "type": bool, 
                    "default": False, 
                    "desc": "Riassume sessione precedente all'avvio"},
                "gate_shell_commands": {
                    "type": bool, 
                    "default": None, 
                    "desc": "Override gate shell per questo agente (null = usa globale)"},
                "load_previous_sessions_on_startup": {
                    "type": bool, 
                    "default": False, 
                    "desc": "Override load previous sessions per questo agente (null = usa globale)"},
                "load_shared_context": {
                    "type": bool, 
                    "default": False, 
                    "desc": "Override load shared context per questo agente (null = usa globale)"},
            },
            "models": {
                "model": {
                    "type": str, 
                    "required": True, 
                    "default": "lm_studio_default", 
                    "desc": "Chiave modello da providers.models"},
                "fallback_model": {
                    "type": str, 
                    "default": None, 
                    "desc": "Modello fallback in caso di errore API"},
            },
            "tools": {
                "desc": "Lista di tool disponibili per l'agente",
                "tool_fields": {
                    "name": {"type": str, "required": True, "desc": "Nome del tool"},
                    "gate_after_use": {"type": bool, "default": False, "desc": "Blocca esecuzione finché l'utente non approva dopo l'uso del tool"},
                }
            }
        }
    }
}


class ConfigError(Exception):
    """Raised for configuration validation failures."""
    pass
