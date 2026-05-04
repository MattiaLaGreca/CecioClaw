- spostato user.md da /shared a /agents/shared
- creato cartella /shared con sottocartelle per argomento condivisa tra agenti
- sto tentando di implementare il sistema di tool con registrazione automatica e disponibilità per-agente e dispatch comandi user-callable
- creato file goals.md (ancora da scrivere con obiettivi lungo/breve termine | ambizioni\desideri | ...) in /agents/shared da aggiungere al contesto
- aggiungere al contesto /agents/shared architettura essenziale di CecioClaw?
- migliorare logging e session logging
- creato cartella docs da rendere disponibile alla sola lettura (scrittura sotto controllo) con cartelle per argomento + CecioClaw_concept (da spostare in /agents/shared?)
- rimpiazzare caricamento di user.md con caricamento di /agents/shared?
- implementazione comandi lettura-scrittura file all'interno di CecioClaw nelle cartelle autorizzate
- aggiunta descrizione tools per generazione contesto
- documentazione di tutti i moduli funzionali di CecioClaw
- aggiungere timestamp
- aggiungere wakeup repetitive actions
- aggiungere routine repetitive actions
- 
# Implementate e da documentare/testare
- config.py genera config.yaml in automatico, lo ripristina, lo verifica da template unica fonte di verità




# Core-Architecture
core
| 
|-- common
|    |-- exceptions.py
|    |-- logger.py
|
|-- config
|    |-- backup.py
|    |-- config_manager.py
|    |-- config_template.yaml
|    |-- normalizer.py
|    |-- template_generator.py
|    |-- template_parser.py
|    |-- validator.py
|
|-- engine
|    |-- commands.py
|    |-- engine_manager.py
|    |-- session_writer.py
|
|-- handler
|    |-- dispatcher.py
|
|-- memory
|    |-- memory_manager.py