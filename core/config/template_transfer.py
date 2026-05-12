import copy
from ruamel.yaml import YAML

def is_placeholder(val):
    """Riconosce se un valore o una chiave è un segnaposto tipo <...>"""
    return isinstance(val, str) and val.startswith('<') and val.endswith('>')

def strip_all_comments(node):
    """
    Rimuove profondamente tutti i commenti da un nodo clonato.
    Impedisce che i titoli delle sezioni vengano duplicati nei cloni intermedi.
    """
    if hasattr(node, 'ca'):
        node.ca.items.clear()
        if hasattr(node.ca, 'comment'):
            node.ca.comment = None
    if isinstance(node, dict):
        for v in node.values():
            strip_all_comments(v)
    elif isinstance(node, list):
        for i in node:
            strip_all_comments(i)
    return node

def has_significant_comments(node, key):
    """Verifica se a una chiave sono agganciati commenti strutturali."""
    if not hasattr(node, 'ca') or key not in node.ca.items:
        return False
    tokens = node.ca.items[key]
    if not tokens:
        return False
    # Ritorna True se ci sono token di commento validi associati a questa chiave
    return any(t is not None for t in tokens)

def smart_merge(template, user):
    """
    Fonde il file user nel template. Inserisce i dati, spinge i commenti
    strutturali verso il basso, ed elimina i default inutili.
    """
    # Se l'utente ha definito una chiave senza valori (es: 'search_file:')
    if user is None and isinstance(template, dict):
        user = {}

    if not isinstance(template, dict) or not isinstance(user, dict):
        return user if user is not None else template

    placeholder_key = next((k for k in template.keys() if is_placeholder(k)), None)
    target = copy.deepcopy(template)

    if placeholder_key:
        user_items = list(user.items())
        if not user_items:
            del target[placeholder_key]
        else:
            idx = list(target.keys()).index(placeholder_key)
            
            # Estraiamo il nodo del template PRIMA di inserire i dati dell'utente.
            # Questo evita il bug di cancellazione se l'utente usa il nome del placeholder.
            template_child = target.pop(placeholder_key)
            
            # Salviamo i commenti strutturali
            comments = None
            if hasattr(target, 'ca') and placeholder_key in target.ca.items:
                comments = target.ca.items.pop(placeholder_key)
            
            # MAGIA 1: Per tutti gli elementi tranne l'ultimo, inseriamo cloni SILENZIOSI.
            # Questo evita l'effetto eco dei commenti tra i vari modelli/provider.
            for i, (key, value) in enumerate(user_items[:-1]):
                new_node = copy.deepcopy(template_child)
                strip_all_comments(new_node)
                merged_node = smart_merge(new_node, value)
                target.insert(idx + i, key, merged_node)
                
            # MAGIA 2: Per l'ultimo elemento, riutilizziamo l'oggetto originale.
            # In questo modo i commenti strutturali "scivolano" in fondo e 
            # vengono stampati esattamente prima della sezione successiva.
            last_key, last_value = user_items[-1]
            merged_last = smart_merge(template_child, last_value)
            target.insert(idx + len(user_items) - 1, last_key, merged_last)
            
            # Riapplichiamo i commenti al primo elemento inserito
            if comments and hasattr(target, 'ca'):
                target.ca.items[user_items[0][0]] = comments
    else:
        for key, value in user.items():
            if key in target:
                target[key] = smart_merge(target[key], value)
            else:
                target[key] = value

    # POTATURA (PRUNING) DEI VALORI DI DEFAULT
    for key in list(target.keys()):
        if key not in template:
            continue
            
        default_val = template[key]
        current_val = target[key]

        if is_placeholder(default_val) or is_placeholder(current_val):
            continue
            
        if current_val == default_val:
            # MAGIA 3: IL SALVAGENTE. 
            # Se una chiave ha lo stesso valore del default, MA "regge" un commento 
            # strutturale (es. # ── Agents ──), NON la eliminiamo!
            # Altrimenti perderemmo la documentazione nel file finale.
            if has_significant_comments(target, key):
                continue
            del target[key]

    # PULIZIA DEI DIZIONARI VUOTI
    if len(target) == 0 and len(template) > 0:
        return None

    return target


def sync_config(input_file, template_file, output_file):
    yaml = YAML()
    yaml.preserve_quotes = True
    yaml.indent(mapping=2, sequence=4, offset=2)
    yaml.width = 4096

    with open(template_file, 'r', encoding='utf-8') as f:
        template_data = yaml.load(f)
    
    try:
        with open(input_file, 'r', encoding='utf-8') as f:
            user_data = yaml.load(f)
    except FileNotFoundError:
        user_data = {}

    final_data = smart_merge(template_data, user_data)

    with open(output_file, 'w', encoding='utf-8') as f:
        yaml.dump(final_data, f)

sync_config('config.yaml', 'core/config/config_template.yaml', 'config.yaml')