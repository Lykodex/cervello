"""Language data of the detailed health report:
Italian messages, the names of the checks and of what an opening shows,
and the way days and lists are said. Messages are merged into the Italian
catalogue by ``messages_it``; the core report's messages are in
``install_words``.

Fields: ``{path}`` an in-vault path; ``{names}`` a list of names already
joined; ``{count}`` a number; ``{when}`` a local date and time; ``{ago}``
how long ago, already said (:func:`ago`); ``{entry}`` the entry file's
name; ``{days}`` a number of days.
"""

from __future__ import annotations

from typing import Sequence

# Check id (the part of an item key before ":") -> what the user calls it.
CHECK_NAMES: dict[str, str] = {
    "pending": "operazioni a metà",
    "version": "versione installata",
    "withdrawn": "versione ritirata",
    "newer": "versione nuova",
    "interpreter": "Python registrato",
    "hooks": "hook registrati",
    "events": "eventi degli hook",
    "errors": "errori degli hook",
    "turns": "messaggi di provenienza incerta",
    "skipped": "lavori saltati",
    "guard": "uscite accorciate",
    "memory": "file di memoria",
    "opening": "contesto di apertura",
    "shown": "contenuto dell'apertura",
    "index": "indice di ricerca",
    "rules": "Regole e Regole-Dettaglio",
    "receipts": "registri di lavoro",
    "sessions": "sessioni rimaste aperte",
    "lessons": "lezioni candidate",
    "knowledge": "note di conoscenza",
    "renames": "nomi dei file di memoria",
    "renames_links": "collegamenti alla vecchia cartella delle conoscenze",
    "inbox": "cartella delle richieste",
    "backups": "backup",
    "review": "controllo delle contraddizioni",
    "git": "controllo di versione",
    "copies": "altre copie del vault",
    "ignore": "file .gitignore",
}

# What an opening shows of a file, counted (context ``Shown.what``).
SHOWN_UNITS: dict[str, str] = {"items": "voci", "rules": "regole", "lines": "righe", "people": "schede"}
# the same units when exactly one is shown ("1 scheda su 3")
SHOWN_UNITS_ONE: dict[str, str] = {"items": "voce", "rules": "regola", "lines": "riga", "people": "scheda"}

# Dates and times in the report's lines, local time: «il 10/12/2026 alle 01:08».
TIME_FORMAT = "%d/%m/%Y alle %H:%M"

LIST_JOIN = ", "
# The line lists only the first names, then how many more: «… e altre 28»
# (the word agrees with what is listed); the machine output has them all.
MORE_F = "altre"  # note, regole, voci, cartelle, copie
MORE_M = "altri"  # file, identificativi, progetti, nomi

# What a rule file's items are called in a line («13 regole», «13 voci»).
RULE_ITEMS: dict[str, str] = {"rules": "regole", "rules_detail": "voci"}


def ago(days: int) -> str:
    """How long ago, in days: «oggi», «ieri», «12 giorni fa»."""
    if days <= 0:
        return "oggi"
    if days == 1:
        return "ieri"
    return f"{days} giorni fa"


def names(items: Sequence[str], most: int, more: str = MORE_F) -> str:
    """The first ``most`` names, and «e altre N» (``more``: «altre» or
    «altri») when there are more."""
    shown = LIST_JOIN.join(items[:most])
    return shown + (f" e {more} {len(items) - most}" if len(items) > most else "")


MESSAGES_IT: dict[str, str] = {
    "health.check_failed": "Il controllo «{check}» non è andato a buon fine, quindi su questo punto non so dirti nulla.",
    # --- hooks: errors, messages, skipped work, output guard ------------------------
    "health.errors_none": "Hook: nessun errore negli ultimi {days} giorni.",
    "health.errors": (
        "Errori degli hook negli ultimi {days} giorni: {count} (l'ultimo il {when}). Il registro conserva solo il "
        "tipo di errore e il momento, mai il testo dei messaggi. Se si ripetono, segnalali."
    ),
    "health.errors_no_events": (
        "Gli hook non hanno ancora girato, quindi non so ancora se ci saranno errori."
    ),
    "health.errors_unreadable": (
        "Non riesco a leggere il registro degli errori degli hook ({path}), quindi non so se ce ne sono stati."
    ),
    "health.turns": (
        "Messaggi trattati come scritti da te senza poterlo verificare (per esempio dettati a voce), negli "
        "ultimi {days} giorni: {count}."
    ),
    "health.turns_unknown": (
        "Non so ancora quanti messaggi sono stati trattati come scritti da te senza poterlo verificare: gli hook "
        "non hanno ancora salvato il loro stato."
    ),
    "health.state_unreadable": (
        "Non riesco a leggere lo stato degli hook ({path}): non so quanti messaggi sono stati trattati come "
        "scritti da te senza poterlo verificare."
    ),
    "health.skipped": (
        "Lavori degli hook saltati perché il vault era occupato, negli ultimi {days} giorni: {count}. Se capita "
        "spesso, qualcosa tiene il vault bloccato a lungo."
    ),
    "health.guard_none": (
        "Finora nessuna uscita per il modello è stata accorciata per rientrare nel limite del client."
    ),
    "health.guard_no_events": (
        "Gli hook non hanno ancora girato, quindi non so ancora se qualche uscita per il modello dovrà essere "
        "accorciata."
    ),
    "health.guard_rebuilt": (
        "Uscite per il modello ricostruite più corte per rientrare nel limite del client: {rebuilt}, nessuna "
        "tagliata (l'ultima il {when})."
    ),
    "health.guard_cut": (
        "Uscite per il modello tagliate per rientrare nel limite del client: {cut} (l'ultima il {when}). Una parte "
        "del contesto non è arrivata al modello: accorcia i file di memoria più lunghi."
    ),
    "health.guard_cut_rebuilt": (
        "Uscite per il modello tagliate per rientrare nel limite del client: {cut}; ricostruite più corte: {rebuilt} "
        "(l'ultima volta il {when}). Una parte del contesto non è arrivata al modello: accorcia i file di "
        "memoria più lunghi."
    ),
    "health.shared_counts": (
        "Errori degli hook, messaggi trattati come scritti da te e uscite accorciate sono contati insieme per "
        "tutti i client ({clients}), non per ciascuno."
    ),
    "health.guard_unreadable": "Non riesco a leggere il conteggio delle uscite accorciate ({path}).",
    # --- what the opening shows (same computation as the opening) ----------
    "health.shown": "{client}: cosa entra all'apertura. Prima uscita: {first}; seconda uscita: {second}.",
    "health.shown_one": "{client}: cosa entra all'apertura. Prima parte: {first}; seconda parte: {second}.",
    "health.shown_whole": "{path} per intero",
    "health.shown_part": "{shown} {unit} su {total} di {path}",
    "health.shown_nothing": "nessun file",
    "health.extra_size": "{path}: {size} caratteri (non ha un limite: cresce col tempo).",
    "health.extra_missing": "{path} non c'è ancora.",
    # --- search index ------------------------------------------------------------
    "health.index_missing": (
        "L'indice di ricerca non c'è ancora o va ricostruito, quindi non posso controllare le note. Si "
        "ricostruisce da solo alla prossima sessione, oppure: python3 {entry} reindex."
    ),
    "health.index": (
        "Indice di ricerca aggiornato il {when}; note indicizzate: {files}. Nessuna nota illeggibile, doppia, "
        "considerata privata per errore o in conflitto."
    ),
    "health.index_short": "Indice di ricerca aggiornato il {when}; note indicizzate: {files}.",
    "health.index_partial": (
        "L'ultimo aggiornamento dell'indice di ricerca ({when}) non è arrivato in fondo (note indicizzate: "
        "{files}): i controlli sulle note possono essere incompleti."
    ),
    "health.duplicate_ids": "Identificativi usati da più note: {names}.",
    "health.duplicate_id": "«{id}» ({paths})",
    "health.unreadable": (
        "Note che non riesco a leggere ({count}): {names}. Restano fuori dalla ricerca: controlla la codifica "
        "(UTF-8) e i permessi."
    ),
    "health.folders_unreadable": "Cartelle che non riesco a leggere ({count}): {names}.",
    "health.private": (
        "Note considerate private perché il campo di visibilità non si legge o ha un valore sconosciuto "
        "({count}): {names}. Non compaiono in nessuna ricerca finché non lo correggi."
    ),
    "health.metadata": (
        "Note con proprietà scritte male ({count}): {names}. Il testo resta nella ricerca, quei campi no."
    ),
    "health.cloud": (
        "File nel cloud non ancora scaricati su questo computer, quindi non letti ({count}): {names}."
    ),
    "health.conflicts": (
        "Copie in conflitto lasciate dalla sincronizzazione ({count}): {names}. Non entrano nell'indice e non "
        "le tocco: scegli tu quale versione tenere."
    ),
    "health.sensitive": (
        "Cartelle non lette perché il nome è nell'elenco delle cartelle sensibili ({count}): {names}."
    ),
    "health.status_conflicts": (
        "Note nell'archivio che nelle proprietà risultano ancora attive ({count}): {names}."
    ),
    "health.excluded_invalid": (
        "Cartelle escluse nelle impostazioni (excluded_folders) che non esistono nel vault: {names}."
    ),
    # --- rules ---------------------------------------------------------------------
    "health.rules_matched": "{rules} e {detail}: {count} regole, ognuna con il suo dettaglio.",
    "health.rules_matched_one": "{rules} e {detail}: {count} regola, con il suo dettaglio.",
    "health.rules_none": "{rules} non ha ancora regole e {detail} non ha voci senza regola.",
    "health.rules_unreadable": "Non riesco a leggere {rules} o {detail}, quindi non so se le regole sono abbinate.",
    # one line per file and kind (0.10.1): {count} items, {names} the first of them
    "health.rules_fields_missing": "In {path} ci sono {count} {what} a cui mancano campi obbligatori ({fields}): {names}.",
    "health.rules_duplicate_names": "In {path} questi nomi compaiono più di una volta ({count}): {names}.",
    "health.rules_unclear": (
        "In {path} ci sono {count} regole con un campo che non riesco ad attribuire (etichetta dentro il testo di "
        "un altro campo): {names}. Non le modifico: sistemale a mano, un campo per riga."
    ),
    "health.rules_unclear_item": "{name} (riga {line})",
    "health.rules_pointer_duplicates": (
        "In {path} ci sono più rimandi per {count} progetti: {names}. Ne basta uno per progetto: togli gli altri."
    ),
    # --- hooks that never ran: one line for events, errors, messages and guard (0.10.1)
    "health.hooks_idle": (
        "Gli hook non hanno ancora ricevuto nessun evento, quindi non so ancora se partono, se danno errori, "
        "quanti messaggi verranno trattati come scritti da te senza poterlo verificare e se qualche uscita per il "
        "modello andrà accorciata. Apri una sessione e ricontrolla."
    ),
    # --- work receipts, sessions, lessons, knowledge ----------------------------
    "health.receipts_none": "Nessuna sessione con modifiche negli ultimi {days} giorni.",
    "health.receipts": (
        "Ogni sessione con modifiche degli ultimi {days} giorni ha il suo registro di lavoro (sessioni: {edited})."
    ),
    "health.receipts_unsaved": (
        "Sessioni con modifiche negli ultimi {days} giorni: {edited}; nessuna ha il registro di lavoro."
    ),
    "health.sessions_unreadable": (
        "Non riesco a leggere i registri delle sessioni ({path}), quindi non so quali sessioni hanno il registro "
        "di lavoro."
    ),
    "health.sessions_damaged": (
        "Registri di sessione che non riesco a leggere: {count}. I conteggi sulle sessioni possono essere "
        "incompleti."
    ),
    "health.receipts_missing": (
        "Sessioni con modifiche negli ultimi {days} giorni: {edited}; con il registro di lavoro: {covered}; "
        "senza: {missing}."
    ),
    "health.stale_sessions": (
        "Sessioni rimaste aperte senza segni di vita da più di {hours} ore: {count} (di cui {owing} con modifiche "
        "senza registro di lavoro). Le chiudo alla prossima apertura."
    ),
    "health.lessons": "Lezioni candidate aperte: {count}.",
    "health.lessons_none": "Nessuna lezione candidata aperta.",
    "health.knowledge": "Ultima modifica a una nota di conoscenza: {ago} ({path}).",
    "health.knowledge_none": "In {path}/ non ci sono ancora note di conoscenza.",
    "health.renames_conflict": (
        "Esistono sia {old} sia {new}: il sistema legge solo {new}. Sposta a mano in {new} ciò che ti "
        "serve di {old}, poi cancellalo."
    ),
    "health.renames_links": (
        "Note che puntano ancora alla vecchia cartella {old}/ (ora si chiama {new}/): {count}. "
        "Correggi i loro collegamenti: {names}."
    ),
    "health.renames_links_none": "Nessuna nota punta più alla vecchia cartella {old}/.",
    # --- request folder, backups, contradiction scan ----------------------------
    "health.inbox_none": "Nella cartella delle richieste non sono rimasti file di salvataggio vecchi.",
    "health.inbox": (
        "File di salvataggio vecchi nella cartella delle richieste ({path}): {count}; il più vecchio è di {ago}. "
        "Forse contengono un salvataggio non riuscito: aprili prima di cancellarli."
    ),
    "health.inbox_unreadable": "Non riesco a leggere la cartella delle richieste ({path}).",
    "health.backups_none": "Su questo computer non ci sono ancora backup delle note.",
    "health.backups": "Backup delle note su questo computer: {count}; il più vecchio è di {ago}.",
    "health.backups_unreadable": "Non riesco a leggere la cartella dei backup ({path}).",
    "health.review_never": "Il controllo delle contraddizioni non è mai stato fatto.",
    "health.review": "Ultimo controllo delle contraddizioni: {ago}.",
    "health.review_future": (
        "La data dell'ultimo controllo delle contraddizioni ({path}) è nel futuro, quindi non so quando è stato "
        "fatto davvero."
    ),
    "health.review_unreadable": (
        "Non riesco a leggere quando è stato fatto l'ultimo controllo delle contraddizioni ({path})."
    ),
    # --- version control and other copies ----------------------------------------
    "health.git_merge": (
        "Il vault è sotto controllo di versione e {path} chiede un'unione automatica ({driver}) per {names}: "
        "se due computer cambiano lo stesso file, una delle due modifiche può sparire senza che git segnali "
        "il conflitto. Togli quella regola."
    ),
    "health.git_merge_ok": (
        "Il vault è sotto controllo di versione e nessuna regola di unione nasconde i conflitti sui file di "
        "memoria."
    ),
    "health.copies_git": "Il vault ha un'altra copia: è sotto controllo di versione (git).",
    "health.copies_cloud": "Il vault ha un'altra copia nella cartella sincronizzata ({service}).",
    "health.copies_both": (
        "Il vault ha altre copie: è sotto controllo di versione (git) e in una cartella sincronizzata ({service})."
    ),
    # --- the registered Python: one line, the hooks' line points to it --------
    "health.hooks_same_interpreter": (
        "{client}: per lo stesso motivo (il Python registrato non c'è più) gli hook non partono."
    ),
    "health.copies_unknown": (
        "Non so se il vault ha un'altra copia: non c'è controllo di versione e la cartella non è tra quelle "
        "sincronizzate che riconosco. Potrebbe non esserci nessuna copia: conviene farne una."
    ),
}
