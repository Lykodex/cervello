"""Language data of the event engine:
the Italian lines of the reminders and the hook warnings. Merged into the
Italian catalogue by ``messages_it``; kept apart so that the context author
and the event-engine author do not write the same file at the same time.

Fields: ``{count}`` a number of files, sessions or errors; ``{days}`` days;
``{path}`` an in-vault path; ``{size}``/``{cap}`` characters.
"""

from __future__ import annotations

MESSAGES_IT: dict[str, str] = {
    # opening warnings
    "events.save_debt": (
        "Negli ultimi {days} giorni, sessioni concluse con modifiche al vault e senza un registro di lavoro "
        "scritto dopo l'ultima modifica: {count}. Potrebbe non esserci traccia di quel lavoro."
    ),
    "events.recent_errors": (
        "Errori registrati dagli hook dall'ultima apertura: {count} (senza il testo dei messaggi). "
        "I dettagli sono nel rapporto di salute."
    ),
    "events.index_behind": (
        "L'indice delle note non ha finito di aggiornarsi: finché non finisce, le ricerche usano "
        "l'indice precedente."
    ),
    # turn end
    "events.save_reminder": (
        "Hai modificato il vault in questa sessione ({count} file) e da allora non hai scritto alcun "
        "registro di lavoro. Salva adesso con il comando save (scheda, argomenti, registro di lavoro); se l'utente "
        "ha detto di non salvare, chiudi il turno senza farlo."
    ),
    "events.save_reminder_soft": (
        "Promemoria: in questa sessione ci sono modifiche al vault senza registro di lavoro; salva con il "
        "comando save quando il lavoro arriva a un punto fermo."
    ),
    "events.interim_save": (
        "La sessione è lunga e le modifiche al vault non hanno ancora un registro di lavoro: fai un "
        "salvataggio intermedio con il comando save."
    ),
    "events.lesson_unlinked": (
        "Il registro di lavoro {path} indica una lezione, però in questa sessione non hai modificato nessuna "
        "nota in conoscenze/ e non hai aperto una lezione candidata: se la lezione conta, registrala."
    ),
    "events.lesson_missing": (
        "Il registro di lavoro {path} non ha né una lezione né il motivo per cui non c'è: aggiungi uno dei due "
        "al prossimo salvataggio."
    ),
    # Antigravity: the reminder's new turn hides the answer given before it
    "events.stop_repeat_answer": (
        "Fatto questo, riscrivi in breve all'utente la risposta che gli avevi appena dato: "
        "per via di questo promemoria, sullo schermo non la vede più."
    ),
    "events.turn_end_line_saved": "File modificati: {count}; registro di lavoro scritto.",
    "events.turn_end_line_unsaved": "File modificati: {count}; registro di lavoro non ancora scritto.",
    # memory file written over or near its cap (hygiene warning)
    "events.memory_near_cap": "{path} è vicino al suo limite ({size} di {cap} caratteri).",
    "events.memory_over_cap": "{path} supera il suo limite ({size} di {cap} caratteri): accorcialo.",
    "events.memory_over_cap_archive": (
        "{path} supera il suo limite ({size} di {cap} caratteri): lancia il comando archive per spostare "
        "le voci vecchie in archivio."
    ),
}
