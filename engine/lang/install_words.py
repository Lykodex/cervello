"""Language data of installation, removal and the health report core: Italian messages, the client
names shown to the user, and the words that recognise another memory
system's traces in a vault. Messages are merged into the Italian
catalogue by ``messages_it``.

Fields: ``{path}`` a path; ``{entry}`` the entry file's name; ``{minimum}``
the oldest Python allowed; ``{client}`` a client's name.
"""

from __future__ import annotations

# Client id -> the name the user knows.
CLIENT_NAMES: dict[str, str] = {"claude-code": "Claude Code", "antigravity": "Antigravity", "codex": "Codex"}

# Units in which a client measures its output limit, as the user reads them
# (no internal ids in user text).
UNIT_NAMES: dict[str, str] = {
    "utf16_units": "unità UTF-16", "utf8_bytes": "byte UTF-8", "chars": "caratteri", "tokens": "token",
}

# --- another memory system's traces ----------------------
# Folder names (folded, a leading dot ignored) at the vault root that hold
# another system's memory; ours is the memory folder of the role table.
MEMORY_FOLDER_WORDS = ("memory", "memories", "memoria", "memorie")
# File names (folded, without ``.md``) at the vault root that carry the
# identity role.
IDENTITY_FILE_STEMS = ("core", "identity", "identita", "profile", "profilo", "memory", "memories",
                       "memoria", "memorie", "about-me", "chi-sono", "whoami")
# Words that open a marked block in an instruction file (an HTML comment).
BLOCK_START_WORDS = ("start", "begin", "inizio")

# The ready-made install message without a repository (naming.release_page_url() is None).
RELEASE_PAGE_MISSING = "indirizzo della pagina delle versioni"
AND = " e "  # the last two items of a short list

# Words of the installer's step list (human output): the
# plan in the infinitive, the result in the past participle.
ACTIONS_PLAN_IT: dict[str, str] = {
    "create": "creare",
    "write": "aggiornare",
    "unchanged": "invariato",
    "remove": "rimuovere",
    "keep": "lasciare com'è",
    "conflict": "non toccare (in conflitto)",
    "copy": "copiare",
}
ACTIONS_DONE_IT: dict[str, str] = {
    "create": "creato",
    "write": "aggiornato",
    "unchanged": "invariato",
    "remove": "rimosso",
    "keep": "lasciato com'è",
    "conflict": "non toccato (in conflitto)",
    "copy": "copiato",
}

_IGNORE_SUGGESTION = (
    "Il vault è in un repository git. Alcuni file contengono percorsi di questo computer: ti consiglio di "
    "aggiungere queste righe al file .gitignore nella radice del vault (io non lo modifico):\n{lines}\n"
    "Se git segue già uno di questi file, la riga da sola non basta: toglilo dal repository con "
    "git rm --cached <file> (sul disco resta)."
)

MESSAGES_IT: dict[str, str] = {
    # --- file di avvio, stage one (no engine: plain text) ----------------------
    "entry.python_too_old": (
        "Questo Python ({found}) è troppo vecchio: serve Python {minimum} o più recente. Se il sistema è già "
        "installato, il comando passa da solo al Python registrato; altrimenti installa Python {minimum} o più "
        "recente (sul Mac con il programma di installazione di python.org) e ripeti l'installazione."
    ),
    "entry.interpreter_missing": (
        "Il Python registrato all'installazione non esiste più: {path}. Ripeti l'installazione con Python "
        "{minimum} o più recente, dalla cartella del vault: <python> {entry} install (per esempio "
        "python3.12 {entry} install). Finché non lo fai gli hook non partono, ma la sessione si apre lo stesso."
    ),
    "entry.stand_in": (
        "Il Python registrato non esiste più ({path}): per questo comando uso questo Python ({found}). Poi ripeti "
        "l'installazione: python3 {entry} install."
    ),
    "entry.engine_missing": (
        "Il motore installato in questo vault manca o non si carica. Ripeti l'installazione dalla cartella "
        "del pacchetto: python3 -I installa.py --vault \"{vault}\". Oppure incolla di nuovo nella chat con l'agente "
        "il messaggio d'installazione del README. Le note e le impostazioni del vault restano come sono."
    ),
    "entry.engine_absent": (
        "In questo vault manca il motore. Succede quando il vault arriva da un altro computer (con "
        "git clone o con una copia dei file), perché il motore non viaggia con il vault. Installalo su questo computer "
        "dalla cartella del pacchetto: python3 -I installa.py --vault \"{vault}\". Oppure incolla di nuovo "
        "nella chat con l'agente il messaggio d'installazione del README. Le note e le impostazioni del vault restano come sono."
    ),
    # --- installer --------------------------------------------------------------
    "setup.python_too_old": (
        "Questo Python ({found}) è troppo vecchio e su questo computer non ho trovato Python {minimum} o più "
        "recente. Installalo dal sito ufficiale (sul Mac: programma di installazione di python.org), poi "
        "ripeti l'installazione con quel Python."
    ),
    "setup.python_restart": "Questo Python ({found}) è troppo vecchio: continuo con {path} (Python {version}).",
    "setup.no_vault": "La cartella del vault non esiste: {path}. Indica il percorso completo di una cartella.",
    "setup.no_package": (
        "Il pacchetto è incompleto (manca {path}): scaricalo di nuovo e controlla l'impronta prima di estrarlo."
    ),
    "setup.use_upgrade": (
        "In questo vault è già installata la versione {installed}; il pacchetto è la {version}. Non installo "
        "sopra quella esistente: usa l'aggiornamento (comando upgrade di {entry})."
    ),
    "setup.upgrade_from_mismatch": (
        "La versione attiva è {installed}, non {expected}: mi fermo al passo di installazione dell'aggiornamento."
    ),
    "setup.pending_operation": (
        "C'è un'operazione rimasta a metà ({operation}): prima completala con python3 {entry} resume oppure "
        "torna indietro con python3 {entry} revert, poi ripeti."
    ),
    "setup.busy": "Nel vault è in corso un'altra scrittura: non ho cambiato nulla. Riprova tra poco.",
    "setup.file_unreadable": (
        "Non riesco a leggere {path} (non è testo UTF-8 o contiene caratteri nulli): non ho scritto nulla. "
        "Correggi o sposta il file, poi ripeti."
    ),
    "setup.other_hooks": (
        "{path} ha già altri hook sugli stessi eventi ({events}): potrebbe esserci un altro sistema di memoria."
    ),
    "setup.other_block": (
        "{path} contiene un altro blocco gestito («{line}»): potrebbe esserci un altro sistema di memoria."
    ),
    "setup.other_memory": "{path} sembra la memoria di un altro sistema (identità o cartella di memoria).",
    "setup.memory_ambiguous": (
        "Ho trovato più cartelle di memoria di questo prodotto ({paths}) e non scelgo io. Il sistema usa sempre "
        "{memory} nella radice del vault: sposta o rinomina le altre, poi ripeti."
    ),
    "setup.stop_ask": (
        "Non ho scritto nulla. Se vuoi installare lo stesso, ripeti il comando con --proceed: nessuna nota "
        "viene spostata, rinominata o cancellata."
    ),
    # for the agent only (machine output)
    "setup.stop_ask_agent": (
        "Non andare avanti da solo: riferisci all'utente cosa è stato trovato e chiedigli se installare lo "
        "stesso. Solo se dice di sì, ripeti lo stesso comando con --proceed."
    ),
    "setup.entry_foreign": (
        "{path} esiste già e non è il file di avvio di questo prodotto: non lo sovrascrivo. Spostalo o "
        "rinominalo, poi ripeti."
    ),
    "setup.managed_modified": (
        "{path} è un file gestito ed è stato cambiato a mano: non lo sovrascrivo. Sposta le tue modifiche "
        "altrove (per le skill: nell'aggiunta locale), oppure ripeti con --force (resta un backup)."
    ),
    "setup.engine_modified": (
        "Il motore installato ({path}) è diverso da quello del pacchetto con lo stesso numero di versione: "
        "non lo sovrascrivo. Se vuoi sostituirlo, ripeti con --force."
    ),
    "setup.skill_user_kept": (
        "Esiste già una tua skill chiamata {skill} ({path}): non la tocco e non installo la mia con lo "
        "stesso nome."
    ),
    "setup.hooks_unreadable": (
        "{path} non è un oggetto JSON o i suoi hook non hanno la forma prevista: non lo tocco. Correggilo, poi "
        "ripeti l'installazione."
    ),
    "setup.vault_moved": (
        "Il vault è stato spostato o aperto su un altro computer: preparo una nuova cartella di lavoro. I dati "
        "di lavoro di prima (indice, sessioni, backup) restano dove sono; per riprenderli ripeti con "
        "--inherit-workspace."
    ),
    "setup.vault_moved_elsewhere": (
        "Il vault era installato su un altro computer o in un altro percorso: qui preparo una nuova cartella "
        "di lavoro."
    ),
    "setup.ignore_suggestion": _IGNORE_SUGGESTION,
    "setup.ignore_suggestion_optional": (
        _IGNORE_SUGGESTION + "\nSe vuoi, aggiungi anche queste righe facoltative: escludono i file che cambiano di "
        "continuo e non servono per il backup (la disposizione delle finestre di Obsidian, i file .DS_Store del "
        "Mac):\n{optional}"
    ),
    "setup.own_ignore_comment": (
        "Parti di questo computer e file temporanei del sistema: restano fuori dal repository. "
        "Le tue aggiunte e le impostazioni del vault invece ci vanno."
    ),
    "setup.ignore_section_left": (
        "In {path} c'è ancora una sezione «{start}» … «{end}» lasciata da una versione precedente, ma è stata "
        "cambiata a mano o non risulta mia: non la tocco. Se non ti serve, toglila tu."
    ),
    "setup.registry_entry_ignored": (
        "Nel registro dei file gestiti c'è una voce per {path}, un file che non appartiene al sistema: la ignoro e non "
        "tocco quel file. Se il registro è stato modificato a mano o in un'unione, controllalo."
    ),
    "setup.workspace_inherited": "Ho ripreso i dati di lavoro di prima ({count} file).",
    "setup.sensitive_folders": (
        "Queste cartelle non vengono lette né cercate perché il loro nome è nell'elenco delle cartelle "
        "sensibili: {folders}."
    ),
    "setup.write_failed": "Non sono riuscito a scrivere {path}: mi fermo; quello che ho già scritto resta.",
    "setup.plan_title": "Piano di installazione per {vault} (non scrivo nulla):",
    "setup.done_title": "Installazione completata in {vault}.",
    "setup.unchanged_title": "Il sistema era già installato in {vault}: non c'è nulla da cambiare.",
    "setup.stopped_title": "Installazione interrotta: {vault} non è cambiato.",
    "setup.error_title": "Installazione non riuscita in {vault}.",
    "setup.step": "- {action}: {path}",
    "setup.closing_client": "Client collegato: {client} (hook in {path}).",
    "setup.closing_python": "Python registrato: {path} (versione {version}).",
    # every client is set up (owner's decision, 2026-12-20): one set of steps for all of
    # them, for a manual installation only, at the end; the health check once, after them
    "setup.closing_steps": (
        "Se hai installato a mano (senza agente), ti restano questi passi:\n"
        "1. Apri la cartella del vault nel client che usi e, se te lo chiede, conferma che ti fidi della cartella.\n"
        "2. Apri una nuova sessione nella stessa cartella."
    ),
    # Codex's writable folders (0.12.5): the lines are shown, written only when the user said yes
    "setup.closing_codex_writable": (
        "Cartella di lavoro per Codex: {folder} è tra le cartelle in cui i comandi di Codex possono scrivere. "
        "Vale solo se ti fidi del progetto e se Codex lavora nella modalità predefinita (workspace-write)."
    ),
    # not asked during the installation (owner's decision, 2026-12-20): one line for whoever
    # uses Codex from the terminal, then the lines
    "setup.closing_codex_writable_missing": (
        "Se userai Codex dal Terminale, aggiungi queste righe: senza, i suoi comandi non possono scrivere in "
        "{folder}, quindi non si possono scrivere le note, salvare o cercare."
    ),
    "setup.closing_codex_writable_rerun": (
        "Oppure fallo fare all'installatore: ripetilo con --codex-writable e aggiungerà esattamente queste righe."
    ),
    "setup.plan_codex_writable": (
        "Cartella di lavoro per Codex: come hai chiesto, aggiungo {folder} all'elenco delle cartelle in cui i "
        "comandi di Codex possono scrivere. Ecco cosa scrivo:"
    ),
    "setup.codex_writable_added": (
        "Ho aggiunto la cartella di lavoro di questo computer all'elenco delle cartelle in cui i comandi di "
        "Codex possono scrivere ({path})."
    ),
    "setup.codex_writable_merged": (
        "In {path} c'era già un elenco writable_roots: ho aggiunto la cartella senza togliere le altre."
    ),
    "setup.codex_writable_copied": (
        "Nello stesso elenco ho copiato anche le cartelle che avevi indicato in {user}: l'elenco del progetto "
        "sostituisce quello generale, così anche qui Codex può scrivere in quelle cartelle."
    ),
    "setup.codex_writable_unchangeable": (
        "Non tocco {path}: non riesco a leggerlo, oppure writable_roots è scritto in una forma che non so "
        "modificare senza rischi. Aggiungi tu la cartella, come spiegato qui sotto."
    ),
    "setup.codex_writable_removed": (
        "In {path} tolgo dall'elenco writable_roots di Codex le cartelle che l'installazione aveva aggiunto: "
        "{roots}. Il resto del file non cambia."
    ),
    "setup.codex_writable_removed_copied": (
        "Oltre alla cartella di lavoro di questo computer, rimuovo le cartelle che l'installazione "
        "aveva copiato dalle tue impostazioni generali di Codex: così il file torna com'era prima. Le tue "
        "impostazioni generali restano come sono."
    ),
    "setup.codex_writable_left": (
        "Non tocco {path}: non riesco a leggerlo, oppure l'elenco writable_roots è scritto in una forma che non "
        "so modificare senza rischi. Se vuoi, togli tu da quell'elenco le cartelle che l'installazione aveva "
        "aggiunto: {roots}."
    ),
    # a vault set up for some clients gets the others (an upgrade, or the installation run again)
    "setup.clients_added": "Collego il vault anche a {clients}, così la memoria funziona anche lì.",
    "setup.client_left_out": (
        "Non collego {client}: in {path} ci sono gli hook di un altro sistema di memoria. Se vuoi collegarlo "
        "lo stesso, lancia python3 {entry} install --client {id} --proceed."
    ),
    "setup.codex_hooks_changed": (
        "Cambiano gli hook di Codex per questo vault. Devi quindi autorizzarli di nuovo (nell'app in "
        "Impostazioni → Hooks, nel terminale con /hooks) e poi aprire una nuova sessione: finché non lo fai, "
        "Codex non li esegue."
    ),
    "setup.closing_health": "Alla fine, in una nuova sessione, controlla che tutto funzioni con: python3 {entry} health",
    # Claude Code: the allow rule only with the user's yes (--claude-allow; owner's decision, 2026-12-20)
    "setup.closing_permission": (
        "Permessi in Claude Code: Claude Code ti chiede il permesso ogni volta che {product} salva o cerca "
        "qualcosa. Se vuoi che in questo vault i comandi di {product} partano da soli, usa l'opzione "
        "--claude-allow dell'installazione: aggiunge a {path} solo due regole, «{bash_rule}» per i comandi di "
        "{product} e «{inbox_rule}» per i file di richiesta che l'agente scrive in {inbox}. Per tutto il resto "
        "non cambia niente."
    ),
    "setup.closing_permission_allowed": (
        "Permessi in Claude Code: in questo vault i comandi di {product} partono da soli (in {path} ci sono le "
        "regole «{bash_rule}» e «{inbox_rule}»). Per tutto il resto Claude Code chiede come prima."
    ),
    "setup.closing_permission_planned": (
        "Permessi in Claude Code: come hai chiesto, aggiungo a {path} due regole, «{bash_rule}» per i comandi di "
        "{product} e «{inbox_rule}» per i file di richiesta in {inbox}: così in questo vault i comandi di "
        "{product} partono da soli. Per tutto il resto Claude Code chiede come prima."
    ),
    # one of the two rules is there already (the command rule of the 1.0.0 terminal advice)
    "setup.closing_permission_partial": (
        "Permessi in Claude Code: in {path} manca la regola «{rule}», quindi Claude Code ti chiede ancora il "
        "permesso quando {product} salva. Se vuoi che non lo chieda più, usa l'opzione --claude-allow "
        "dell'installazione: aggiunge solo questa regola, e per tutto il resto non cambia niente."
    ),
    "setup.closing_permission_partial_commands": (
        "Permessi in Claude Code: in {path} manca la regola «{rule}», quindi Claude Code ti chiede ancora il "
        "permesso ogni volta che {product} salva o cerca qualcosa. Se vuoi che non lo chieda più, usa l'opzione "
        "--claude-allow dell'installazione: aggiunge solo questa regola, e per tutto il resto non cambia niente."
    ),
    "setup.closing_permission_planned_one": (
        "Permessi in Claude Code: come hai chiesto, aggiungo a {path} la regola «{rule}»; insieme a quella che "
        "c'è già, in questo vault i comandi di {product} partono da soli. Per tutto il resto Claude Code chiede "
        "come prima."
    ),
    "setup.claude_allow_unsettable": (
        "Non tocco {path}: l'elenco dei permessi è scritto in una forma che non so modificare senza rischi. "
        "Se vuoi, aggiungi tu all'elenco permissions.allow: {rules}."
    ),
    "setup.closing_permission_antigravity": (
        "Permessi in Antigravity: al primo salvataggio ti chiede il permesso di eseguire il comando; consenti "
        "solo i comandi che iniziano con «python3 {entry}», non tutti i comandi. Se nelle tue impostazioni "
        "c'è una regola che blocca tutti i comandi, il salvataggio non parte finché non la cambi tu. Il "
        "sistema non tocca le impostazioni dei permessi."
    ),
    "setup.closing_permission_codex": (
        "Permessi in Codex: al primo salvataggio potrebbe chiederti di approvare il comando "
        "«python3 {entry} save». Il sistema non tocca le impostazioni dei permessi."
    ),
    # --- removal ----------------------------------------------------------------
    "setup.remove_plan_title": "Piano di rimozione per {vault} (non scrivo nulla):",
    "setup.removed_title": "Sistema rimosso da {vault}.",
    "setup.remove_nothing": "In {vault} non c'è nulla del sistema da rimuovere.",
    "setup.remove_stopped_title": "Rimozione interrotta: {vault} non è cambiato.",
    "setup.remove_kept": (
        "Restano: le tue note, i file di memoria, i registri di lavoro e la cartella locale {local} (aggiunte, "
        "impostazioni del vault, segno che le note iniziali sono già state scritte)."
    ),
    "setup.machine_removed": "Ho svuotato la cartella di lavoro di questo computer ({path}).",
    "setup.machine_kept": "La cartella di lavoro di questo computer resta: {path}.",
    # --- health report (core) ----------------------------------------------------
    "health.usage": "Uso: python3 {entry} health [--json]",
    "health.status_ok": "Stato: tutto in ordine.",
    "health.status_warning": "Stato: funziona, ma con avvisi.",
    "health.status_unknown": "Stato: alcune cose non si possono ancora verificare.",
    "health.status_problem": "Stato: ci sono problemi da risolvere.",
    "health.pending": (
        "È rimasta a metà un'operazione ({operation}, passo: {step}). Prima di tutto il resto completala con "
        "python3 {entry} resume oppure torna indietro con python3 {entry} revert."
    ),
    "health.pending_install": (
        "Un'installazione è rimasta a metà: ripetila (python3 {entry} install, oppure dalla cartella del "
        "pacchetto) e verrà completata."
    ),
    "health.pending_unreadable": (
        "È rimasta a metà un'operazione, ma non riesco a leggerne il registro: completala o torna indietro."
    ),
    "health.not_installed": "Il sistema non risulta installato in questo vault (manca la versione attiva).",
    "health.engine_missing": "Manca il motore della versione attiva {version}: ripeti l'installazione.",
    "health.version": "Versione installata: {version}.",
    "health.withdrawn": (
        "La versione installata {version} è stata ritirata: aggiorna alla versione stabile più recente."
    ),
    "health.newer": (
        "C'è una versione nuova: {latest} (installata: {installed}). Per aggiornare fai doppio clic su "
        "{shortcut} oppure chiedilo all'agente."
    ),
    "health.interpreter_unregistered": (
        "Su questo computer non c'è un Python registrato: ripeti l'installazione (python3 {entry} install)."
    ),
    "health.interpreter_missing": (
        "Il Python registrato non esiste più: {path}. Gli hook non partono. Ripeti l'installazione con Python "
        "{minimum} o più recente: <python> {entry} install."
    ),
    "health.interpreter": "Python registrato: {path} ({version}).",
    "health.hooks_missing": (
        "{client}: gli hook del sistema non sono registrati ({path}). Ripeti l'installazione: python3 {entry} install."
    ),
    "health.hooks_unreadable": "{path} non sembra un file di hook valido: controllalo, poi ripeti l'installazione.",
    "health.hooks_interpreter_missing": (
        "Gli hook chiamano un Python che non esiste più ({path}), quindi non partono. Ripeti l'installazione: "
        "<python> {entry} install."
    ),
    "health.hooks_other_vault": (
        "Gli hook puntano al file di avvio in un altro percorso (il vault è stato spostato o copiato?): ripeti "
        "l'installazione qui: python3 {entry} install."
    ),
    "health.hooks_incomplete": (
        "Sono registrati {count} hook su {expected}: ripeti l'installazione (python3 {entry} install)."
    ),
    "health.hooks": "{client}: {count} hook registrati.",
    # Codex keeps the approvals in the user's settings (read only; 0.12.5)
    "health.hooks_approved": "{client}: {count} hook registrati, {approved} autorizzati.",
    "health.hooks_unapproved": (
        "{client}: {count} hook registrati, {approved} autorizzati. Codex esegue solo gli hook autorizzati e "
        "non avvisa quando ne salta uno: autorizzali nell'app in Impostazioni → Hooks oppure nel terminale con "
        "/hooks, poi apri una nuova sessione."
    ),
    # Codex set up but never used in this vault (every client is set up since 1.0.0): information
    "health.hooks_unapproved_unused": (
        "{client}: {count} hook registrati, {approved} autorizzati. Se userai Codex in questo vault, "
        "autorizzali alla prima apertura (nell'app in Impostazioni → Hooks, nel Terminale con /hooks)."
    ),
    "health.hooks_approval_unknown": "{client}: {count} hook registrati; non so dire quanti sono autorizzati.",
    "health.codex_writable": "Codex: i comandi possono scrivere nella cartella di lavoro di questo computer ({folder}).",
    "health.codex_writable_missing": (
        "Codex: i comandi non possono scrivere nella cartella di lavoro di questo computer. Se dal terminale "
        "non riesci a scrivere le note, salvare o cercare, aggiungila così.\n{advice}"
    ),
    # what goes where in the vault's .codex/config.toml (health, setup's plan and closing)
    "health.codex_writable_how_new": "Righe da aggiungere in fondo a {path}:\n{lines}",
    "health.codex_writable_how_table": (
        "In {path} c'è già la sezione [sandbox_workspace_write]: aggiungi questa riga nella stessa "
        "sezione:\n{lines}"
    ),
    "health.codex_writable_how_list": (
        "In {path} c'è già un elenco writable_roots: aggiungi la cartella senza togliere le "
        "altre. Ecco come deve diventare l'elenco:\n{lines}"
    ),
    "health.codex_writable_how_unknown": (
        "In {path}, nella sezione [sandbox_workspace_write], la cartella {folder} va aggiunta all'elenco "
        "writable_roots; se l'elenco non c'è, la riga da aggiungere è questa:\n{lines}"
    ),
    "health.codex_writable_copied": (
        "Nell'elenco ci sono anche le cartelle che hai indicato in {user}: in questo vault l'elenco del "
        "progetto prende il posto di quello generale, quindi se non fossero nell'elenco i comandi di Codex non "
        "potrebbero più scrivere in quelle cartelle."
    ),
    "health.events_unknown": (
        "{client}: finora non è arrivato nessun evento, quindi non so ancora se gli hook partono. Apri una "
        "sessione e ricontrolla."
    ),
    "health.events_unused": "{client}: nessun evento finora. È normale, se in questo vault usi un altro client.",
    "health.events_last": "{client}: ultimo evento ricevuto il {when}.",
    "health.events_added_unknown": (
        "{client}: non so quando è stato collegato a questo vault, quindi non posso dire se gli hook partono. "
        "Ripeti l'installazione: python3 {entry} install."
    ),
    "health.memory_missing": "{path} manca.",
    "health.memory_unreadable": "Non riesco a leggere {path}, quindi non posso misurarlo.",
    "health.memory_over": "{path}: {size} caratteri su {cap} ({percent}%), oltre il limite: accorcialo.",
    "health.memory_near": "{path}: {size} caratteri su {cap} ({percent}%), vicino al limite.",
    "health.memory": "{path}: {size} caratteri su {cap} ({percent}%).",
    # Sessioni.md with open cards: the whole file, then what counts for the cap
    "health.memory_open": (
        "{path}: {total} caratteri, di cui {size} contano per il limite di {cap} "
        "(le schede delle sessioni ancora aperte entrano nel conto solo quando si chiudono)."
    ),
    "health.memory_open_near": (
        "{path}: {total} caratteri, di cui {size} contano per il limite di {cap}: ci sei vicino "
        "(le schede delle sessioni ancora aperte entrano nel conto solo quando si chiudono)."
    ),
    "health.memory_open_over": (
        "{path}: {total} caratteri, di cui {size} contano per il limite di {cap}, che hai già superato: "
        "lancia il comando archive (le schede delle sessioni ancora aperte entrano nel conto solo quando si chiudono)."
    ),
    "health.opening_unknown": "{client}: non riesco a calcolare il contesto di apertura.",
    "health.opening": (
        "{client}: contesto di apertura {first} + {second} {unit} (limite {limit} per ciascuna delle due uscite)."
    ),
    "health.opening_one": (
        "{client}: contesto di apertura {first} + {second} {unit} in un'unica uscita (limite {limit} in tutto)."
    ),
}
