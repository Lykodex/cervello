"""Italian message catalogue: key -> template with ``{named}`` fields.

The only place for text shown to the user or the model. Keys are English and stable; templates
are written from behaviour,
not translated from another language.
"""

from __future__ import annotations

MESSAGES: dict[str, str] = {
    # settings (engine.settings notices)
    "settings.file_unreadable": (
        "Non riesco a leggere il file delle impostazioni {path}: "
        "finché non viene corretto uso i valori predefiniti."
    ),
    "settings.format_newer": (
        "Il file delle impostazioni {path} è stato scritto da una versione più recente: "
        "uso i valori predefiniti e lo lascio com'è."
    ),
    "settings.unknown_key": "Impostazione sconosciuta «{key}» in {path}: la ignoro.",
    "settings.not_adjustable": "L'impostazione «{key}» non si può cambiare.",
    "settings.wrong_file": "L'impostazione «{key}» non va in {path}: la ignoro.",
    "settings.invalid_value": (
        "Valore non valido per «{key}» in {path}: resta il valore predefinito ({default})."
    ),
    "settings.capped": "«{key}»: hai chiesto {requested}, ma il massimo è {applied}: uso {applied}.",
    "settings.changed": "«{key}»: prima {old}, ora {new}.",
    # the preview of a change (settings --plan): nothing written yet
    "settings.would_change": "«{key}»: adesso vale {old}, con la modifica diventerebbe {new}.",
    # fsio (write gate): {path} is the in-vault path
    "fsio.unreadable_encoding": (
        "{path} non è testo UTF-8 valido: non lo leggo e non lo modifico. "
        "Salvalo di nuovo in UTF-8 e riprova."
    ),
    "fsio.unreadable_nul": (
        "{path} contiene byte NUL: non lo leggo e non lo modifico. "
        "Controlla il file e togli i caratteri nulli."
    ),
    "fsio.unreadable_outside": (
        "{path} porta fuori dal vault attraverso un collegamento: non lo leggo. "
        "Sposta il file dentro il vault se vuoi usarlo."
    ),
    "fsio.link_in_path": (
        "Non scrivo {path}: nel percorso c'è un collegamento ({link}) e non scrivo attraverso i collegamenti. "
        "Usa il percorso reale dentro il vault."
    ),
    "fsio.unreadable_os": "Non riesco a leggere {path}: controlla che esista e di avere i permessi, poi riprova.",
    "fsio.text_nul": "Il testo per {path} contiene byte NUL: non scrivo nulla. Togli i caratteri nulli e riprova.",
    "fsio.text_invalid": (
        "Il testo per {path} non è valido (non è un testo, oppure contiene caratteri che non si "
        "possono salvare): non scrivo nulla. Correggilo e riprova."
    ),
    "fsio.invalid_path": "Percorso non valido: {path}. Usa un percorso dentro il vault.",
    "fsio.busy": "Nel vault è in corso un'altra scrittura: {path} non è cambiato. Riprova tra poco.",
    "fsio.conflict_changed": (
        "{path} è cambiato dopo l'ultima lettura: non l'ho toccato. Rileggilo e ripeti la modifica."
    ),
    "fsio.conflict_missing": (
        "{path} non esiste più: non l'ho scritto. Controlla se è stato spostato o cancellato."
    ),
    "fsio.already_exists": "{path} esiste già: non lo sovrascrivo. Scegli un altro nome, oppure modifica il file che c'è.",
    "fsio.backup_failed": (
        "Non riesco a fare il backup di {path}: il file è rimasto com'era. "
        "Controlla spazio e permessi della cartella di lavoro."
    ),
    "fsio.write_failed": (
        "Non riesco a scrivere {path}: il file è rimasto com'era. Controlla spazio e permessi, poi riprova."
    ),
    "fsio.lock_failed": (
        "Non riesco a bloccare il vault per la scrittura: {path} è rimasto com'era. "
        "Controlla spazio e permessi della cartella di lavoro, poi riprova. Se l'agente lavora in un ambiente "
        "protetto (una sandbox), forse non può scrivere nella cartella di lavoro di questo computer; con Codex, "
        "il comando health mostra cosa aggiungere alle sue impostazioni."
    ),
    "fsio.prune_failed": (
        "{path} è stato scritto, ma non sono riuscito a eliminare i vecchi backup. "
        "Controlla i permessi della cartella di lavoro."
    ),
    "fsio.metadata_not_copied": (
        "{path} è stato scritto, ma alcuni attributi (etichette, data di creazione) non sono stati copiati."
    ),
    "fsio.intent_diverged": (
        "Una scrittura su {path} si era interrotta: l'ho chiusa senza toccare il file, "
        "perché nel frattempo era cambiato. Controllalo."
    ),
    "fsio.intent_corrupt": "Il registro di scrittura {name} non si legge: l'ho messo da parte, le scritture continuano normalmente.",
    "fsio.intent_stuck": (
        "Non riesco a chiudere il registro di scrittura {name}: le scritture continuano. "
        "Controlla i permessi della cartella di lavoro."
    ),
    "fsio.remove_failed": (
        "Non riesco a cancellare {path}: è rimasto dov'era. Controlla i permessi, poi cancellalo a mano."
    ),
    # secretscan: placeholder written in place of a secret value
    "secretscan.mask": "[segreto nascosto: {kind}]",
    # commands: request file in the input folder; {path} as given
    "commands.input_missing": (
        "Il file di richiesta {path} non esiste: non ho scritto nulla. "
        "Scrivi la richiesta in un file nuovo nella cartella delle richieste e riprova."
    ),
    "commands.input_unreadable": (
        "Il file di richiesta {path} non è JSON UTF-8 valido: non ho scritto nulla e lo lascio dov'è. "
        "Correggilo (o scrivine uno nuovo) e riprova."
    ),
    "commands.input_not_object": (
        "Il file di richiesta {path} deve contenere un oggetto JSON: non ho scritto nulla. "
        "Correggilo e riprova."
    ),
    "commands.input_outside": (
        "Il file di richiesta {path} non è nella cartella delle richieste del vault: non lo leggo. "
        "Scrivilo direttamente nella cartella delle richieste e riprova."
    ),
    "commands.input_changed": (
        "La scrittura è riuscita, ma il file di richiesta {path} è cambiato nel frattempo: "
        "lo lascio dov'è, perché ora contiene un'altra richiesta."
    ),
    "commands.input_secret_removed": (
        "Il file di richiesta {path} è stato cancellato perché conteneva un valore segreto. "
        "Se il vault si sincronizza con un servizio cloud, il file potrebbe essere stato caricato prima che lo cancellassi."
    ),
    "commands.input_secret_not_removed": (
        "Il file di richiesta {path} contiene un valore segreto, ma non sono riuscito a cancellarlo: cancellalo a mano. "
        "Se il vault si sincronizza con un servizio cloud, il file potrebbe essere già stato caricato."
    ),
    "commands.input_discard_failed": (
        "La scrittura è riuscita, ma non sono riuscito a cancellare il file di richiesta {path}: cancellalo a mano."
    ),
    # notes (protected note commands): {path} is the in-vault path, {number} 1-based
    "notes.request_invalid": (
        "Richiesta non valida: il campo «{field}» manca o ha il tipo sbagliato. Correggi la richiesta e riprova."
    ),
    "notes.request_unknown_field": (
        "Richiesta non valida: il campo «{field}» non è previsto. Toglilo (o correggi il nome) e riprova."
    ),
    "notes.fingerprint_invalid": (
        "L'impronta per {path} non è valida: rileggi la nota e usa l'impronta che ti viene restituita."
    ),
    "notes.changes_empty": "Nessuna modifica nella richiesta per {path}: aggiungi almeno una modifica.",
    "notes.old_text_empty": (
        "Nella modifica n. {number} per {path} manca il testo da sostituire: indica il testo esatto."
    ),
    "notes.old_text_missing": (
        "Il testo vecchio della modifica n. {number} non si trova in {path}: non ho cambiato nulla. "
        "Rileggi la nota e copia il testo esatto."
    ),
    "notes.old_text_ambiguous": (
        "Il testo vecchio della modifica n. {number} compare più volte in {path}: non ho cambiato nulla. "
        "Aggiungi un po' del testo vicino, finché non compare una sola volta."
    ),
    "notes.changes_overlap": (
        "Le modifiche n. {first} e n. {second} per {path} toccano lo stesso testo: non ho cambiato nulla. "
        "Uniscile in una sola modifica."
    ),
    "notes.not_found": "{path} non esiste. Controlla il percorso (relativo al vault).",
    "notes.reserved_path": (
        "{path} sta in una cartella di sistema, che questi comandi non leggono e non scrivono. "
        "Usa una nota del vault."
    ),
    "notes.secret_refused": (
        "La richiesta per {path} arriva da fuori dal vault e contiene un valore segreto ({where}): "
        "non ho scritto nulla. Scrivi una richiesta nuova senza il valore e riprova."
    ),
    "notes.secret_masked": "In {path} ho nascosto un valore segreto ({where}) prima di scrivere.",
    "notes.repeat_key_invalid": "La chiave di ripetizione dev'essere un testo, e non può essere vuota: correggi la richiesta.",
    "notes.repeat_mismatch": (
        "La chiave di ripetizione è già stata usata per una richiesta diversa: {path} non è cambiato. "
        "Usa una chiave nuova per una richiesta nuova."
    ),
    "notes.repeat_not_saved": (
        "{path} è stato scritto, ma non sono riuscito a salvare la chiave di ripetizione: "
        "se ripeti la stessa richiesta, rileggi prima la nota. Controlla i permessi della cartella di lavoro."
    ),
    "notes.secret_filter_assumed": (
        "Non riesco a leggere l'impostazione del filtro dei segreti ({path}): lo considero attivo. "
        "Correggi il file delle impostazioni."
    ),
    "notes.repeated": "Questa richiesta per {path} era già stata eseguita: non la ripeto.",
    "notes.limit_intro": (
        "Le note hanno un limite di lunghezza: {limit} caratteri. Dillo all'utente in una frase, "
        "una volta sola: può tenerlo, sceglierne un altro (per esempio 3.500, 6.500 o 9.000, ma va bene "
        "qualsiasi numero) oppure toglierlo. Se vuole cambiarlo, lancia «settings note_limit <numero>» "
        "(0 vuol dire nessun limite)."
    ),
    "notes.over_limit": (
        "La nota {path} è lunga {size} caratteri e supera il limite di {limit}. Finisci prima il lavoro che stai "
        "facendo, poi chiedi all'utente, una volta sola, se vuole dividerla per argomento. Se dice di sì, "
        "dividi per argomento, non per lunghezza: copia il testo così com'è nelle note nuove, senza "
        "togliere né riassumere niente. Se dice di no, non chiederlo più: per questa nota l'avviso non torna."
    ),
    "notes.rules_over_limit": (
        "Il file {path} è lungo {size} caratteri e supera il limite di {limit}. Questo file di regole non si "
        "divide: accorcia le regole (tenendo condizioni ed eccezioni) e sposta i motivi lunghi nel file "
        "di dettaglio della stessa cartella."
    ),
    "notes.move_request_invalid": (
        "Richiesta di spostamento non valida (campo «{field}»). Formato atteso: "
        "{{\"moves\": [{{\"from\": \"conoscenze/A.md\", \"to\": \"conoscenze/tesi/A.md\"}}]}}."
    ),
    "notes.move_not_note": "{path} non è una nota (.md): sposto solo le note.",
    "notes.move_fixed": (
        "{path} si trova in una cartella da cui le note non si spostano (memoria, registri di lavoro, viste, modelli, "
        "cartelle di sistema) oppure è l'indice delle conoscenze. Non ho spostato niente."
    ),
    "notes.move_hidden": (
        "{path} sta in una cartella nascosta, temporanea o nel cestino: lì i collegamenti non si "
        "aggiornano. Scegli un'altra cartella."
    ),
    "notes.move_same": "Per {path} origine e destinazione coincidono: non c'è niente da spostare.",
    "notes.move_twice": "{path} compare due volte nella richiesta. Ogni nota si sposta una volta sola.",
    "notes.move_links_left": (
        "In {path} i collegamenti alle note spostate non sono stati aggiornati (la nota è cambiata nel "
        "frattempo o non è scrivibile). Rilancia la stessa richiesta per completare l'aggiornamento dei "
        "collegamenti."
    ),
    "notes.session_cards_protected": (
        "{path} contiene le schede di sessione: si scrive solo con il comando di salvataggio, "
        "con cui ogni sessione aggiorna la sua scheda. Non l'ho modificato."
    ),
    "notes.archive_protected": (
        "{path} è il registro delle decisioni o l'archivio: lo scrive solo il comando di archiviazione. "
        "Non l'ho modificato; per leggerlo usa note read."
    ),
    # session (session key given to a save); {prefix} is a card's short code
    "session.key_prefix_only": (
        "«{prefix}» è solo il codice breve nel titolo di una scheda, non una chiave di sessione: "
        "non ho scritto nulla. Copia la chiave completa dalla riga di contesto della sessione, "
        "oppure salva senza chiave."
    ),
    "session.key_malformed": (
        "La chiave di sessione non è valida: non ho scritto nulla. Copia la chiave completa dalla "
        "riga di contesto della sessione, oppure salva senza chiave."
    ),
    "session.key_unknown": (
        "La chiave di sessione non corrisponde a nessuna sessione registrata: ho salvato una nuova "
        "scheda senza sessione e non ho toccato le altre."
    ),
    # card (session cards, Memoria/Sessioni.md): {path} in-vault path, {field} request field
    "card.request_invalid": "Il campo «{field}» della scheda non è valido: correggi la richiesta.",
    "card.request_unknown_field": (
        "Campo sconosciuto «{field}» nella scheda: toglilo. Data e ora le scrive il sistema."
    ),
    "card.empty": "La scheda è vuota: scrivi almeno il prossimo passo o una delle altre sezioni.",
    "card.label_invalid": (
        "Il campo «{field}» deve stare su una riga, al massimo {max} caratteri"
        " (e nel nome di chi ha deciso niente parentesi)."
    ),
    "card.mark_in_text": (
        "Nel campo «{field}» una riga sembra un segno nascosto di scheda (<!-- scheda … -->): riscrivila."
    ),
    "card.end_missing": (
        "In {path} la scheda {owner} non ha il segno di fine (<!-- fine scheda … -->): non so dove "
        "finisce e non la modifico. Rimetti il segno sotto la scheda o sposta a mano la scheda in "
        "archivio; una scheda scritta a mano non la tocco."
    ),
    "card.heading_in_text": (
        "Nel campo «{field}» una riga sembra il titolo di una scheda (## e una data): riscrivila."
    ),
    "card.link_relative": (
        "Nel campo «{field}» c'è un collegamento relativo (./ o ../), che si rompe quando la scheda "
        "va in archivio: usa [[nome della nota]] o il percorso dalla radice del vault."
    ),
    "card.too_long": (
        "La scheda ha {length} caratteri, ma il limite è {cap}: non l'ho scritta. Metti i dettagli "
        "nel registro di lavoro o in una nota in conoscenze/ e lascia nella scheda un riassunto "
        "con il collegamento."
    ),
    "card.ambiguous": (
        "In {path} ci sono {count} schede con il codice {prefix}: non so quale aggiornare e non ho "
        "scritto nulla. Unisci o correggi a mano le schede doppie."
    ),
    "card.future": (
        "In {path} la scheda del {when} ha una data nel futuro: non la considero la più recente. "
        "Controlla l'orologio e il fuso orario del computer."
    ),
    "card.file_near_cap": "{path} è vicino al limite ({size} di {cap} caratteri): presto andrà riordinato.",
    "card.file_over_cap": (
        "{path} ha superato il limite ({size} di {cap} caratteri): lancia il comando archive per spostare "
        "in archivio le schede vecchie."
    ),
    # the same with open cards: the whole file and the part that counts
    "card.file_near_cap_open": (
        "{path} ha {total} caratteri, di cui {size} contano per il limite di {cap}: ci sei vicino, "
        "presto andrà riordinato (le schede delle sessioni ancora aperte entrano nel conto solo quando si chiudono)."
    ),
    "card.file_over_cap_open": (
        "{path} ha {total} caratteri, di cui {size} contano per il limite di {cap}, che hai già superato: "
        "lancia il comando archive per spostare in archivio le schede vecchie (quelle delle sessioni ancora aperte "
        "entrano nel conto solo quando si chiudono)."
    ),
    # save (one-step save and the separate save commands); {field} a request field
    "save.request_invalid": "Il campo «{field}» della richiesta di salvataggio non è valido: non ho scritto nulla.",
    "save.request_unknown_field": (
        "Campo sconosciuto «{field}» nella richiesta di salvataggio: toglilo. Il codice di sessione "
        "viene dalla chiave di sessione, non si scrive a mano. Non ho scritto nulla."
    ),
    "save.part_not_allowed": (
        "Il comando {command} non accetta la parte «{field}»: usa il comando save per salvare "
        "più parti insieme. Non ho scritto nulla."
    ),
    "save.empty": "La richiesta di salvataggio è vuota: non c'è niente da scrivere.",
    "save.step_repeated": "Il passo {step} era già stato fatto con questa stessa richiesta: non lo ripeto.",
    "save.partial": (
        "Salvataggio riuscito solo in parte (non è andato a buon fine: {failed}). Il file della richiesta resta: "
        "correggilo e rilancialo così com'è. I passi già riusciti e invariati non si ripetono; quelli "
        "modificati aggiornano ciò che avevano scritto (la stessa scheda, lo stesso argomento)."
    ),
    "save.failed": (
        "Salvataggio non riuscito ({failed}): il file della richiesta resta. Leggi il motivo di "
        "ogni passo, correggi il file e rilancialo."
    ),
    "save.lesson_missing": (
        "Il registro di lavoro {path} non ha né la lezione (lesson) né il motivo per cui non c'è "
        "(lesson_none_reason). Non scrivere un registro di lavoro nuovo: completa questo salvandolo "
        "di nuovo con event_id \"{event_id}\" e uno dei due campi."
    ),
    "save.session_key_in_text": (
        "La richiesta contiene una chiave di sessione completa in {fields}: non va mai scritta nel "
        "vault. Non ho scritto nulla e ho cancellato il file della richiesta. La chiave va solo nel "
        "campo session_key; nei testi basta il codice breve di 8 caratteri."
    ),
    "save.progress_not_saved": (
        "Non sono riuscito a registrare l'avanzamento del salvataggio: se rilanci lo stesso file, "
        "i passi già fatti potrebbero ripetersi (una scheda senza sessione potrebbe essere scritta due volte)."
    ),
    "commands.inbox_stale": (
        "Nella cartella delle richieste ci sono altri {count} file più vecchi di {days} giorni: "
        "forse salvataggi non riusciti. Rilanciali uno per uno (i passi già riusciti "
        "non si ripetono) oppure cancella quelli che non servono più."
    ),
    "commands.input_key_removed": (
        "Ho cancellato il file della richiesta {path} perché conteneva una chiave di sessione completa."
    ),
    "commands.input_key_not_hidden": (
        "Il file della richiesta {path} resta nel vault e contiene ancora la chiave di sessione "
        "completa: non sono riuscito a sostituirla con il codice breve. Cancellalo o rilancialo presto."
    ),
    "commands.save_usage": "Comando non valido. Uso: {usage}",
    # index (search index; health data): {path} is the in-vault path
    "index.cloud_skipped": (
        "{count} file non sono scaricati su questo computer (solo nel cloud): non li ho letti "
        "per non scaricarli tutti. Restano fuori dalla ricerca finché non li apri."
    ),
    "index.private_suspect": (
        "{path}: il campo visibilità non si legge o ha un valore sconosciuto, "
        "quindi considero la nota privata e la lascio fuori dalla ricerca."
    ),
    "index.duplicate_id": "Lo stesso identificativo «{id}» compare in più note ({paths}): le tengo tutte.",
    "index.conflict_copy": (
        "{path} sembra una copia in conflitto lasciata dalla sincronizzazione: la escludo dalla ricerca. "
        "Confrontala con l'originale e tieni una sola versione."
    ),
    "index.links_outside": "{count} collegamenti portano fuori dal vault: non li seguo.",
    "index.metadata_warning": (
        "{path}: una parte delle proprietà non si legge: ignoro quei campi, ma il testo resta nella ricerca."
    ),
    "index.status_conflict": (
        "{path}: la cartella dice archivio ma lo stato nella nota dice attiva: "
        "la tratto come archiviata. Correggi uno dei due."
    ),
    "index.sensitive_folder": "La cartella {path} ha un nome sensibile: non la leggo e non la cerco.",
    "index.folder_unreadable": "Non riesco a leggere la cartella {path}: resta fuori dalla ricerca.",
    "index.excluded_invalid": (
        "La cartella esclusa «{path}» non è dentro il vault: la ignoro. Correggi l'impostazione excluded_folders."
    ),
    "index.workspace_failed": (
        "Non riesco a scrivere l'indice nella cartella di lavoro: la ricerca usa l'indice di prima."
    ),
    # search: change marks in delivered sections ({old} the old line, {new} what replaced it)
    "search.mark_changed": "[Decisione cambiata il {date}, non più valida: «{old}». Ora vale: {new}]",
    "search.mark_obsolete": "[Non più valido dal {date}: «{old}». Situazione attuale: {new}]",
    "search.mark_updated": "[Aggiornato il {date}: {new}. Versione precedente: «{old}»]",
    "search.mark_conflict": "[Fonti in conflitto ({date}): «{old}» contro {new}]",
    "search.mark_no_date": "data non indicata",
    "search.no_reliable_match": "Nel vault non ho trovato niente di abbastanza pertinente per questo messaggio.",
    "search.not_found": "Nel vault non ho trovato niente su questo argomento.",
    "search.index_stale": (
        "Non sono riuscito ad aggiornare l'indice, quindi non posso escludere che nel vault ci sia qualcosa su "
        "questo argomento: le note più recenti potrebbero mancare. Probabilmente la cartella di lavoro di questo "
        "computer non è scrivibile (per esempio in una sandbox); con Codex, il comando health mostra cosa aggiungere alle sue "
        "impostazioni."
    ),
    "search.no_terms": "La ricerca contiene solo parole troppo comuni: aggiungi qualche parola più precisa.",
    # commands
    "commands.no_vault": "Il vault {path} non esiste o non è una cartella: controlla il percorso.",
    "commands.note_usage": (
        "Comando non valido. Uso: note read <percorso> · note edit --file <file> [--preview] · "
        "note new --file <file> [--preview] · note move --file <file> [--preview]"
    ),
    "commands.find_usage": (
        "Comando non valido. Uso: find <parole> [--also <altre parole>]... [--list] "
        "[--include-archived] [--limit <numero>]"
    ),
    "commands.reindex_usage": "Comando non valido. Uso: reindex [--full]",
    "commands.settings_usage": (
        "Comando non valido. Uso: settings <impostazione> <valore> [--plan] [--human], "
        "per esempio: settings update_check false"
    ),
    "commands.settings_unknown": "Non conosco l'impostazione «{key}»: non ho cambiato nulla.",
    "commands.settings_invalid": "«{value}» non è un valore valido per «{key}»: non ho cambiato nulla.",
    "commands.settings_failed": "Non riesco a scrivere {path}: non ho cambiato nulla.",
    "commands.settings_plan": "Anteprima: non ho ancora cambiato nulla.",
    "commands.index_busy": "Un altro aggiornamento dell'indice è in corso: ho cercato nell'indice attuale.",
    "commands.reindex_busy": "Un altro aggiornamento dell'indice è in corso: riprova tra poco.",
    "commands.reindex_partial": (
        "L'indice è aggiornato solo in parte (mancano ancora {remaining} file): il prossimo aggiornamento riprende da lì."
    ),
    # mdfile (note parsing warnings): {line} is 1-based, {field} a front matter field name
    "mdfile.front_unclosed": (
        "Le proprietà (riga {line}) non sono chiuse: le ignoro e tratto tutto come testo."
    ),
    "mdfile.front_unreadable": (
        "Non riesco a leggere le proprietà (riga {line}): le ignoro e tratto tutto come testo."
    ),
    "mdfile.field_unreadable": "Non riesco a leggere il campo «{field}» alla riga {line}: lo salto.",
    "mdfile.line_unreadable": "Non riesco a leggere la riga {line} delle proprietà: la salto.",
    "mdfile.field_duplicate": (
        "Il campo «{field}» alla riga {line} compare più volte con valori diversi: vale il primo."
    ),
    "mdfile.fence_unclosed": "Il blocco di codice aperto alla riga {line} non è chiuso: lo considero aperto fino alla fine della nota.",
    "mdfile.front_lookalike": (
        "La riga {line} sembra l'inizio delle proprietà («---») ma contiene un carattere invisibile: "
        "non la leggo come tale. Riscrivila senza caratteri nascosti."
    ),
    "mdfile.date_unreadable": "Non riesco a leggere la data nel titolo alla riga {line}: la voce resta senza data.",
    # secretscan (secret rule of the writers): {path} in-vault path, {where} field:line kind
    "secretscan.masked": "In {path} ho nascosto un valore segreto ({where}) prima di scrivere.",
    "secretscan.refused": (
        "La richiesta per {path} arriva da fuori dal vault e contiene un valore segreto ({where}): "
        "non ho scritto nulla. Scrivi una richiesta nuova senza il valore e riprova."
    ),
    "secretscan.filter_assumed": (
        "Non riesco a leggere l'impostazione del filtro dei segreti ({path}): lo considero attivo. "
        "Correggi il file delle impostazioni."
    ),
    "secretscan.session_key": (
        "Il testo per {path} contiene una chiave di sessione completa ({where}): non va mai scritta "
        "nel vault, nemmeno come testo. Non ho scritto nulla. Togli la chiave (basta il codice breve "
        "di 8 caratteri) e riprova."
    ),
    # topics (open topics file): {path} in-vault path, {topic} id or title as given
    "topics.request_invalid": (
        "Richiesta non valida: il campo «{field}» manca, è vuoto o ha il tipo sbagliato. "
        "Correggi la richiesta e riprova."
    ),
    "topics.request_unknown_field": (
        "Richiesta non valida: il campo «{field}» non è previsto. Toglilo (o correggi il nome) e riprova."
    ),
    "topics.op_invalid": "Operazione sconosciuta sugli argomenti: «{op}». Usa add, update, close, promote o drop.",
    "topics.one_line": "Il campo «{field}» deve stare su una riga sola: accorcialo e riprova.",
    "topics.date_invalid": "Il campo «{field}» deve essere una data nel formato AAAA-MM-GG: correggilo e riprova.",
    "topics.question_views": (
        "La domanda aperta ha bisogno di almeno due posizioni, ognuna con la sua data: completale e riprova."
    ),
    "topics.not_found": (
        "Non trovo l'argomento aperto «{topic}» in {path}: non ho cambiato nulla. "
        "Usa l'identificativo che vedi nel file o il titolo esatto."
    ),
    "topics.ambiguous": (
        "Più argomenti aperti in {path} si chiamano «{topic}»: non ho cambiato nulla. Usa l'identificativo."
    ),
    "topics.title_exists": (
        "In {path} c'è già un argomento aperto «{topic}» con un contenuto diverso: non l'ho toccato. "
        "Per cambiarlo usa update con il suo identificativo."
    ),
    "topics.already_closed": "L'argomento «{topic}» in {path} è già chiuso: non lo chiudo di nuovo.",
    "topics.fields_missing": (
        "All'argomento «{topic}» in {path} mancano dei campi obbligatori ({fields}): aggiungili con update."
    ),
    "topics.carried_not_found": (
        "Non trovo «{item}» tra i punti ripresi dalle schede archiviate in {path}: non ho cambiato nulla. "
        "Copia il testo esatto dal file."
    ),
    "topics.carried_ambiguous": (
        "In {path}, tra i punti ripresi dalle schede archiviate, «{item}» compare più volte: "
        "non ho cambiato nulla. Togli a mano i doppioni."
    ),
    "topics.carried_absent": (
        "«{item}» non c'è più tra i punti ripresi dalle schede archiviate in {path}: non c'è niente da togliere."
    ),
    "topics.near_cap": (
        "{path} ha {size} caratteri su {cap} e si avvicina al limite: presto bisognerà archiviare."
    ),
    "topics.over_cap": (
        "{path} ha {size} caratteri e supera il limite di {cap}: lancia il comando archive per spostare in "
        "archivio gli argomenti chiusi e i dettagli vecchi."
    ),
    # records (work receipts, day views, lesson candidates): {path} in-vault path
    "records.request_invalid": (
        "Richiesta non valida: il campo «{field}» manca, è vuoto o ha il tipo sbagliato. "
        "Correggi la richiesta e riprova."
    ),
    "records.request_unknown_field": (
        "Richiesta non valida: il campo «{field}» non è previsto. Toglilo (o correggi il nome) e riprova."
    ),
    "records.one_line": "Il campo «{field}» deve stare su una riga sola: accorcialo e riprova.",
    "records.source_missing": (
        "La fonte «{source}» non è un file del vault: non ho scritto il registro di lavoro. "
        "Indica solo file che esistono nel vault (percorso relativo al vault)."
    ),
    "records.source_invalid": (
        "La fonte «{source}» non è un percorso valido dentro il vault: non ho scritto il registro di lavoro."
    ),
    "records.link_invalid": (
        "Il collegamento «{link}» non è un indirizzo http o https valido: non ho scritto il registro di lavoro."
    ),
    "records.event_conflict": (
        "Esiste già un registro di lavoro con lo stesso identificativo di evento ({path}) ma con un contenuto "
        "diverso: non l'ho toccato. Per un lavoro nuovo usa un identificativo nuovo."
    ),
    "records.receipt_edited": (
        "Il registro di lavoro {path} è stato modificato a mano: non lo tocco e non ne scrivo un secondo "
        "con lo stesso identificativo di evento."
    ),
    "records.receipt_unreadable": (
        "Non riesco a leggere il registro di lavoro {path}: non lo tocco e non ne scrivo un altro al suo posto."
    ),
    "records.name_taken": "Il nome {path} è già usato da un altro file: non ho scritto il registro di lavoro.",
    "records.repeated": "Il registro di lavoro {path} esiste già con lo stesso contenuto: non lo scrivo di nuovo.",
    "records.lesson_filled": (
        "Ho completato il registro di lavoro {path} con la lezione (o il motivo per cui non c'è): "
        "stesso event_id, nessun registro nuovo."
    ),
    "records.view_edited": (
        "La vista {path} è stata modificata a mano: non la sovrascrivo. "
        "I registri di lavoro restano in receipts/."
    ),
    "records.view_failed": (
        "Il registro di lavoro è scritto, ma non sono riuscito ad aggiornare la vista {path}: si può rigenerare dopo."
    ),
    "records.lessons_failed": (
        "Il registro di lavoro è scritto, ma non sono riuscito ad aggiornare {path}: le lezioni candidate restano aperte."
    ),
    "records.lesson_closed": "Lezione candidata chiusa in {path}: «{lesson}».",
    "records.lesson_exists": "La lezione candidata c'è già in {path}: non la ripeto.",
    "records.limit_invalid": "Il numero di registri richiesto non è valido: usa un numero intero maggiore di zero.",
    # rules (Memoria/Regole.md, Memoria/Regole-Dettaglio.md): {path} in-vault path
    "rules.request_invalid": "La richiesta sulle regole non è valida: controlla il campo «{field}».",
    "rules.request_unknown_field": "La richiesta sulle regole contiene il campo sconosciuto «{field}»: toglilo.",
    "rules.op_invalid": (
        "Operazione sconosciuta sulle regole: «{op}». "
        "Usa add, update, shorten, merge, delete, set_pointer o remove_pointer."
    ),
    "rules.one_line": "Il campo «{field}» deve stare su una riga sola: accorcialo e riprova.",
    "rules.not_found": "Non c'è nessuna regola chiamata «{name}» nei due file delle regole: non ho scritto nulla.",
    "rules.ambiguous": (
        "In {path} ci sono due regole con il nome «{name}»: non scelgo io. "
        "Rinominane una a mano, poi riprova."
    ),
    "rules.name_exists": (
        "In {path} c'è già una regola «{name}» con un altro contenuto: non l'ho sovrascritta. "
        "Usa update per cambiarla, oppure scegli un altro nome."
    ),
    "rules.merge_sources": "Per unire servono almeno due regole diverse nel campo «names».",
    "rules.merge_drops": (
        "L'unione toglierebbe condizioni o eccezioni delle regole unite ({texts}): non ho scritto nulla. "
        "Tienile tutte nella regola unita."
    ),
    "rules.shorten_drops": (
        "Accorciare una regola non toglie condizioni né eccezioni: non ho scritto nulla. "
        "Se l'utente ne revoca una, usa update con remove_conditions o remove_exceptions."
    ),
    "rules.already_absent": "La regola «{name}» non c'è in nessuno dei due file: niente da togliere.",
    "rules.condition_absent": "La regola «{name}» non ha la condizione o eccezione «{text}»: niente da togliere.",
    "rules.side_missing": (
        "La regola «{name}» manca in {path} e nella richiesta mancano dati per scriverla: "
        "servono tutti i campi obbligatori di quel file."
    ),
    "rules.half_written": (
        "Ho scritto {written}, ma {path} no: la regola è a metà. "
        "Ripeti la stessa richiesta per completarla."
    ),
    "rules.completed": "La regola «{name}» mancava in {path}: l'ho aggiunta, ora i due file combaciano.",
    "rules.only_in_rules": "Regole senza la voce corrispondente in {path}: {names}.",
    "rules.only_in_detail": "Voci di dettaglio senza la regola corrispondente in {path}: {names}.",
    "rules.edit_add_other": (
        "Hai cambiato {edited}: la voce {names} c'è solo lì. Aggiungi in {other} la voce con lo stesso nome "
        "in grassetto, in questo stesso turno."
    ),
    "rules.edit_remove_other": (
        "Hai cambiato {edited}: la voce {names} non c'è più in {edited} ma è ancora in {other}. Se l'hai tolta, "
        "togli la voce anche da {other} in questo stesso turno; se no, rimettila in {edited}."
    ),
    "rules.duplicate_name": "In {path} il nome «{name}» compare due volte.",
    "rules.fields_missing": "In {path} alla regola «{name}» mancano questi campi obbligatori: {fields}.",
    "rules.pointer_duplicate": (
        "In {path} ci sono più rimandi per il progetto «{project}»: ne basta uno, togli gli altri."
    ),
    "rules.pointer_ambiguous": (
        "In {path} ci sono già più rimandi per il progetto «{project}»: non ne aggiungo e non scelgo io. "
        "Toglili con remove_pointer e rimettine uno."
    ),
    "rules.pointer_absent": "Nessun rimando per il progetto «{project}»: niente da togliere.",
    "rules.item_unclear": (
        "In {path} la regola «{name}» ha alla riga {line} un campo che non riesco ad attribuire "
        "(etichetta dentro il testo di un altro campo): non la modifico. Sistemala a mano: un campo per riga."
    ),
    "rules.near_cap": "{path} è vicino al limite: {size} di {cap} caratteri. Conviene accorciare le regole.",
    "rules.over_cap": (
        "{path} supera il limite: {size} di {cap} caratteri. All'apertura non entrerà tutto: "
        "accorcia o unisci delle regole."
    ),
    "rules.pinned_over": (
        "Le regole fissate in {path} occupano {size} caratteri, oltre il massimo di {limit}: "
        "togli «fissata» da qualcuna."
    ),
    # archive (Memoria/Archivio/, Memoria/Decisioni.md): {path} in-vault path
    "archive.only_open_content": (
        "{path} supera il limite ({size} di {cap} caratteri) solo con contenuto che non va in archivio "
        "(argomenti in corso o in attesa, schede delle sessioni aperte, la scheda o l'argomento chiuso più "
        "recente, voci con una data illeggibile): non ho spostato nulla. Proponi all'utente di accorciarlo "
        "a mano, per esempio riassumendo i corpi degli argomenti aperti; la storia non va riscritta di tua iniziativa."
    ),
    "archive.still_over_cap": (
        "Ho archiviato le voci vecchie, ma {path} resta sopra il limite ({size} di {cap} caratteri) con "
        "contenuto che non va in archivio: proponi all'utente di accorciarlo a mano."
    ),
    "archive.undated_kept": (
        "In {path} {count} voci hanno una data che non si legge: restano al loro posto. "
        "Correggi la data nel titolo se vuoi che possano andare in archivio."
    ),
    "archive.link_broken": (
        "Dopo l'archiviazione il collegamento {link} in {path} (riga {line}) non funziona più: "
        "usa [[nome della nota]] o il percorso dalla radice del vault."
    ),
    "archive.archive_unreadable": (
        "Non riesco a leggere il file d'archivio {path}: senza di esso non posso evitare i doppioni, "
        "quindi non ho spostato nulla. Correggi o sposta il file e riprova."
    ),
    "archive.duplicate_kept": (
        "In {path} la voce «{heading}» compariva più volte identica: una copia è andata in archivio, "
        "le altre {count} restano al loro posto. Se sono doppioni, cancellali a mano."
    ),
    "archive.carried_stopped": (
        "{path} è vicino al limite, quindi non ho copiato tutti i punti delle schede archiviate. "
        "Ne sono rimasti fuori {count} tra prossimi passi e domande aperte: li trovi nell'esito, alla voce "
        "«not_copied». Chiedi all'utente se servono ancora e, se sì, aprili come argomenti."
    ),
    "archive.carried_heading": (
        "Non ho copiato in {path} un punto della scheda «{card}» perché contiene un titolo (una riga che "
        "inizia con #) che altererebbe la struttura del file. Lo trovi nell'esito, alla voce «not_copied»: "
        "chiedi all'utente se serve ancora e, se sì, aprilo come argomento."
    ),
    "archive.carried_session_key": (
        "Una riga della scheda «{card}» contiene una chiave di sessione completa: non l'ho copiata in {path}."
    ),
    "archive.carried_kept": (
        "In {path} ci sono anche punti ripresi dalle schede archiviate ({count}): non vanno in archivio. "
        "Chiedi all'utente quali sono già stati risolti e toglili con drop, oppure trasformali in argomenti con promote."
    ),
    "save.archive_failed": (
        "Il salvataggio è completo, ma l'archiviazione non è riuscita (il motivo è nel passo archive): "
        "verrà ritentata al prossimo salvataggio, oppure lancia il comando archive."
    ),
}

# Context messages live with their patterns; one catalogue all the same.
from engine.lang.context_words import MESSAGES_IT as _CONTEXT_MESSAGES  # noqa: E402

MESSAGES.update(_CONTEXT_MESSAGES)

# Event-engine messages, same arrangement as the context's.
from engine.lang.event_words import MESSAGES_IT as _EVENT_MESSAGES  # noqa: E402

MESSAGES.update(_EVENT_MESSAGES)

# Setup messages, same arrangement.
from engine.lang.setup_words import MESSAGES_IT as _SETUP_MESSAGES  # noqa: E402

MESSAGES.update(_SETUP_MESSAGES)

# Installation, removal and health core messages, same arrangement.
from engine.lang.install_words import MESSAGES_IT as _INSTALL_MESSAGES  # noqa: E402

MESSAGES.update(_INSTALL_MESSAGES)

# Updater and package messages, same arrangement.
from engine.lang.upgrade_words import MESSAGES_IT as _UPGRADE_MESSAGES  # noqa: E402

MESSAGES.update(_UPGRADE_MESSAGES)

# Detailed health report messages, same arrangement.
from engine.lang.health_words import MESSAGES_IT as _HEALTH_MESSAGES  # noqa: E402

MESSAGES.update(_HEALTH_MESSAGES)
