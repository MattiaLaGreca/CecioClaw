"""
Validazione di config.yaml dopo il transfer dal template.
Controlla se ci sono placeholder (<...>) o valori null non consentiti.

Un valore null nel config e' valido solo se il corrispondente nel template
ha un default non-placeholder (anche se e' empty string, 0, false, etc.).
Se il template ha un placeholder o null, allora null nel config e' un errore.
"""

import sys
import os
from ruamel.yaml import YAML

try:
    from .template_transfer import is_placeholder
    from .config_backup import save_backup, restore_latest_backup, generate_backup_from_template
except ImportError:
    # Fallback for direct execution
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..'))
    from core.config.template_transfer import is_placeholder
    from core.config.config_backup import save_backup, restore_latest_backup, generate_backup_from_template


def validate_config(config_path, template_path):
    """
    Valida il config.yaml dopo il transfer.
    Controlla se ci sono placeholder (<...>) o valori null non consentiti.
    Restituisce una lista di errori trovati.
    """
    yaml = YAML()
    errors = []

    with open(template_path, 'r', encoding='utf-8') as f:
        template_data = yaml.load(f)

    try:
        with open(config_path, 'r', encoding='utf-8') as f:
            config_data = yaml.load(f)
    except FileNotFoundError:
        return [f'Errore: file non trovato: {config_path}']

    def find_template_child(config_key, template_dict):
        """
        Cerca il template_node per una chiave del config.
        Prima cerca la chiave esatta, poi cerca un placeholder corrispondente.
        """
        # 1. Cerca chiave esatta
        if config_key in template_dict:
            return template_dict[config_key]
        
        # 2. Cerca placeholder nel template
        for tpl_key, tpl_val in template_dict.items():
            if is_placeholder(tpl_key):
                # Un placeholder corrisponde a qualsiasi chiave non-placeholder
                return tpl_val
        
        return None

    def check_node(config_node, template_node, path=''):
        """
        Ricorsivamente controlla placeholder e null non consentiti.
        
        Logica generica:
        - Se config_node e' None:
          - template_node e' non-None E non-placeholder -> OK (default applicabile)
          - template_node e' None o placeholder -> ERRORE (manca un valore obbligatorio)
        - Se config_node e' placeholder -> ERRORE
        - Se config_node e' dict: controlla chiavi e ricorsione per valore
        - Se config_node e' list: ricorsione per indice
        """
        if config_node is None:
            if template_node is not None and not is_placeholder(template_node):
                # Se il nodo e' mancante (None) ma il template ha una struttura,
                # navighiamo all'interno per assicurarci che non contenga placeholder obbligatori.
                if isinstance(template_node, dict):
                    for k, v in template_node.items():
                        new_path = f'{path}.{k}' if path else str(k)
                        check_node(None, v, new_path)
                elif isinstance(template_node, list) and len(template_node) > 0:
                    check_node(None, template_node[0], f'{path}[0]')
                return
            errors.append(f'Valore null non consentito a: {path or "root"}')
            return

        if is_placeholder(config_node):
            errors.append(f'Placeholder trovato a: {path or "root"} -> {config_node}')

        if isinstance(config_node, dict):
            # Controlla che le chiavi non siano None o placeholder
            for key in config_node:
                if key is None:
                    errors.append(f'Chiave null non consentita a: {path or "root"}')
                    continue
                if is_placeholder(key):
                    errors.append(f'Placeholder nella chiave a: {path or "root"} -> {key}')
            
            # Se il template e' un dict, ricorsione per chiave usando find_template_child
            if isinstance(template_node, dict):
                # Costruisce l'insieme delle chiavi valide nel template
                valid_keys = set()
                for k in template_node:
                    valid_keys.add(k)
                    if is_placeholder(k):
                        # I placeholder non sono chiavi valide, ma non generano errore qui
                        valid_keys.discard(k)
                
                # Controlla chiavi extra non presenti nel template
                for key in config_node:
                    if key not in valid_keys and not is_placeholder(key):
                        # Verifica anche se corrisponde a un placeholder nel template
                        found_placeholder = False
                        for tpl_key in template_node:
                            if is_placeholder(tpl_key):
                                found_placeholder = True
                                break
                        if not found_placeholder:
                            errors.append(f'Chiave non riconosciuta a: {path or "root"}.{key}')
                
                for key in config_node:
                    template_child = find_template_child(key, template_node)
                    new_path = f'{path}.{key}' if path else str(key)
                    check_node(config_node[key], template_child, new_path)
            else:
                # Il config ha un dict ma il template non e' un dict
                errors.append(f'Struttura non corrispondente a: {path or "root"} (dict in config ma non in template)')
        
        elif isinstance(config_node, list):
            if isinstance(template_node, list):
                # Se il template ha una lista con un solo elemento (specialmente None/placeholder),
                # il config puo' avere una lista di lunghezza arbitraria usando quell'elemento come template
                if len(template_node) == 1:
                    template_item = template_node[0]
                    for i, item in enumerate(config_node):
                        check_node(item, template_item, f'{path}[{i}]')
                else:
                    for i, item in enumerate(config_node):
                        template_child = template_node[i] if i < len(template_node) else None
                        check_node(item, template_child, f'{path}[{i}]')
            else:
                errors.append(f'Struttura non corrispondente a: {path or "root"} (list in config ma non in template)')

    check_node(config_data, template_data)
    return errors


def run_validation(config_path, config_template_path):
    """Esegue la validazione e stampa i risultati.
    
    Su validazione riuscita: salva backup con timestamp.
    Su validazione fallita: tenta di ripristinare l'ultimo backup.
    """
    errors = validate_config(config_path, config_template_path)
    if errors:
        print('\n' + '\u26a0\ufe0f' + ' Validazione config fallita:')
        for err in errors:
            print(f'  - {err}')
        
        # Tenta il ripristino dell'ultimo backup
        print('\nTentativo di ripristino dell\'ultimo backup...')
        restored = restore_latest_backup(config_path)
        if restored:
            print('✅ Backup ripristinato con successo. Riavvia l\'applicazione.')
        else:
            # Se non c'è backup, genera dal template
            print('Nessun backup disponibile. Generazione dal template...')
            gen_ok = generate_backup_from_template(config_template_path, config_path)
            if gen_ok:
                print('✅ Config generato dal template. Riavvia l\'applicazione.')
            else:
                print('❌ Impossibile ripristinare il config. Controlla il file manualmente.')
        return False
    else:
        print('\n' + '\u2705' + ' Validazione config passata.')
        # Salva backup con timestamp
        backup_file = save_backup(config_path)
        if backup_file:
            print(f'✅ Backup creato: {backup_file}')
        return True