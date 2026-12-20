"""Language data of setup: the Italian notices
of the managed instruction block and of the starter notes. Merged into the
Italian catalogue by ``messages_it``.

Fields: ``{path}`` an in-vault path.
"""

from __future__ import annotations

MESSAGES_IT: dict[str, str] = {
    "setup.block_modified": (
        "Il blocco gestito in {path} è stato cambiato a mano: non lo sovrascrivo. Sposta le tue modifiche "
        "fuori dai due segni del blocco, poi ripeti l'operazione."
    ),
    "setup.block_ambiguous": (
        "In {path} i segni del blocco gestito non sono in ordine (un segno manca o è ripetuto): non tocco il "
        "file. Sistema i segni a mano, poi ripeti l'operazione."
    ),
    "setup.block_unclosed_code": (
        "{path} finisce dentro un blocco di codice non chiuso: il blocco gestito aggiunto in fondo "
        "diventerebbe codice. Chiudi il blocco di codice (una riga ``` ), poi ripeti l'operazione."
    ),
    "setup.block_write_failed": "Non sono riuscito a scrivere {path}: il file è rimasto com'era.",
    "setup.starters_already": (
        "Le note iniziali erano già state scritte una volta in questo vault: non le riscrivo, nemmeno quelle "
        "che mancano."
    ),
    "setup.starter_kept": "{path} esiste già: lo lascio com'è.",
    # role renames said before the upgrade (engine.renames): {names} "old → new; ..."
    # (a second line follows when the folder of notes is among them: its links)
    "setup.renames_planned": (
        "Con questa versione cambiano alcuni nomi: {names}. Li rinomino io al primo avvio della nuova versione."
    ),
    "setup.renames_links_planned": (
        "Nell'indice delle conoscenze correggo anche i collegamenti; nelle altre note no: il rapporto di "
        "salute ti dice quali puntano ancora alla vecchia cartella."
    ),
    "setup.renames_conflict": (
        "Esistono già sia {old} sia {new}: non sposto niente e il sistema legge solo {new}. "
        "Unisci tu a mano ciò che ti serve."
    ),
    "setup.person_template_off": (
        "Il modello delle note di persona è disattivato nelle impostazioni: non lo scrivo e non tocco quello "
        "che c'è."
    ),
}
