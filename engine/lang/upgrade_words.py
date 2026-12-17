"""Italian messages of the updater and the package. One catalogue with the
others (``engine.lang.messages_it`` merges it)."""

from __future__ import annotations

MESSAGES_IT: dict[str, str] = {
    # the opening and the other indicators while an operation is half done
    "events.upgrade_half": (
        "Un'operazione sulla versione ({operation}) è rimasta a metà: intanto il sistema funziona con la versione "
        "attiva. Completala con il comando resume oppure annullala con revert."
    ),
    # the opening: a newer version, said once
    "events.release_newer": (
        "C'è una versione nuova: {latest} (installata: {installed}). Per aggiornare: doppio clic su "
        "{shortcut} oppure python3 {entry} upgrade --human; prima conviene guardare il piano "
        "(upgrade --plan --human)."
    ),
    # commands
    "upgrade.usage": (
        "Uso: upgrade --check | upgrade [--plan] [--package <file.zip> [--checksum <file>]] | resume | revert [--plan]"
    ),
    "upgrade.plan": "Ecco il piano (non ho ancora cambiato nulla).",
    "upgrade.plan_versions": "- passare dalla versione {from} alla {to}",
    "upgrade.plan_back": "- tornare dalla versione {from} alla {to}",
    "upgrade.plan_engine": "- creare la cartella del motore {folder} ({count} file)",
    "upgrade.plan_remove": "- rimuovere la cartella della vecchia versione: {folder}",
    "upgrade.plan_managed": "- {action}: {path}",
    "upgrade.plan_migration": "- trasformare i dati già scritti: {count} file",
    "upgrade.plan_undo_migration": "- riportare i dati al formato di prima: {count} file",
    "upgrade.plan_resume": "- riprendere l'operazione rimasta a metà, dal punto in cui si è fermata",
    "upgrade.plan_rollback": "- annullare l'operazione rimasta a metà (era al passo: {step})",
    "upgrade.newer": "C'è una versione nuova: {latest} (installata: {installed}). Non ho installato nulla.",
    "upgrade.current": "Hai già l'ultima versione stabile ({installed}).",
    "upgrade.unknown": (
        "Non riesco a sapere se c'è una versione nuova: la rete o l'indirizzo ufficiale non rispondono. "
        "Questo non vuol dire che sei aggiornato."
    ),
    "upgrade.installed_withdrawn": (
        "La versione installata ({version}) è stata ritirata: aggiorna appena c'è una versione stabile più nuova."
    ),
    "upgrade.download_failed": (
        "Non sono riuscito a scaricare il pacchetto della versione {version}: non ho cambiato nulla."
    ),
    "upgrade.not_installed": "Nel vault non risulta installata nessuna versione: prima va fatta l'installazione.",
    "upgrade.half_first": (
        "Un'operazione precedente ({operation}, passo {step}) è rimasta a metà: prima completala con resume "
        "oppure annullala con revert."
    ),
    "upgrade.half_other": (
        "È rimasta a metà un'operazione ({operation}): non so come completarla da qui. "
        "Lancia il controllo di salute (health)."
    ),
    "upgrade.half_install": (
        "Un'installazione è rimasta a metà: completala lanciando di nuovo l'installazione "
        "(python3 {entry} install), poi riprova."
    ),
    "events.install_half": (
        "Un'installazione è rimasta a metà: intanto il sistema funziona con la versione attiva. "
        "Per completarla va lanciata di nuovo l'installazione (python3 {entry} install)."
    ),
    "upgrade.shortcut_half": (
        "L'aggiornamento è rimasto a metà, ma intanto tutto continua a funzionare con la versione di prima. "
        "Fai di nuovo doppio clic su {shortcut} per riprenderlo. Se invece vuoi annullarlo, apri il "
        "Terminale nella cartella del vault e scrivi: python3 {entry} revert"
    ),
    "upgrade.log_unreadable": (
        "Non riesco a leggere il registro dell'operazione rimasta a metà: non provo a indovinare. "
        "Lancia il controllo di salute (health) e, se serve, reinstalla la versione attiva."
    ),
    "upgrade.log_failed": "Non riesco a scrivere il registro dell'operazione: mi fermo qui.",
    "upgrade.nothing_half": "Nessuna operazione a metà: non c'è niente da riprendere.",
    "upgrade.nothing_to_revert": (
        "Non c'è un aggiornamento da annullare su questo computer: la versione attiva resta com'è."
    ),
    "upgrade.previous_missing": (
        "La cartella della versione precedente ({version}) non c'è più o non è integra: non posso tornare indietro."
    ),
    "upgrade.same_version": "La versione {version} è già quella attiva: non c'è niente da fare.",
    "upgrade.older_package": (
        "Il pacchetto è della versione {version}, più vecchia di quella attiva ({active}): "
        "per tornare indietro usa revert."
    ),
    "upgrade.withdrawn": "La versione {version} è stata ritirata: non la installo.",
    "upgrade.migration_missing": (
        "Il pacchetto cambia il formato di dati già scritti ({formats}) senza il passo che li trasforma: non lo installo."
    ),
    "upgrade.package_gone": (
        "Il pacchetto dell'aggiornamento a metà non c'è più o è cambiato: rimettilo dov'era e lancia resume, "
        "oppure annulla con revert."
    ),
    # the package (refused whole)
    "upgrade.package_too_large": "Il pacchetto {path} è troppo grande: lo rifiuto del tutto.",
    "upgrade.package_unreadable": "Non riesco a leggere il pacchetto {path}: lo rifiuto del tutto.",
    "upgrade.checksum_missing": (
        "Manca il file di controllo {path}, oppure non è valido: senza non apro il pacchetto."
    ),
    "upgrade.checksum_mismatch": (
        "Il pacchetto {path} non corrisponde al suo file di controllo: è danneggiato, lo rifiuto. "
        "Questo controllo rileva i danni, non le modifiche fatte apposta."
    ),
    "upgrade.package_unsafe": (
        "Il pacchetto {path} contiene una voce non sicura ({entry}): un percorso fuori dalla cartella, un "
        "collegamento o un file speciale. Lo rifiuto del tutto."
    ),
    "upgrade.package_layout": "Il pacchetto {path} non ha la struttura prevista: lo rifiuto del tutto.",
    "upgrade.manifest_invalid": "L'elenco del contenuto del pacchetto {path} non è valido: lo rifiuto del tutto.",
    "upgrade.manifest_mismatch": (
        "Il contenuto del pacchetto {path} non corrisponde al suo elenco: lo rifiuto del tutto."
    ),
    "upgrade.python_too_old": (
        "Questa versione richiede Python {needed} o più recente; quello in uso è {running}. Non l'ho installata."
    ),
    # applying
    "upgrade.managed_changed": (
        "Un file gestito dal sistema è stato modificato a mano: mi fermo e non scrivo nulla. "
        "Nei dettagli trovi quale file è; decidi tu se spostare la modifica altrove, poi riprova."
    ),
    "upgrade.setup_failed": (
        "Il passo di installazione della versione non è riuscito: l'operazione è a metà. "
        "Lancia resume per riprovare oppure revert per annullare."
    ),
    "upgrade.busy": "Nel vault è in corso un'altra scrittura: riprova tra poco. Non ho cambiato nulla.",
    "upgrade.busy_half": (
        "Nel vault è in corso un'altra scrittura: l'operazione è a metà. Riprova tra poco con resume."
    ),
    "upgrade.folder_failed": (
        "Non sono riuscito a scrivere la cartella della nuova versione: l'operazione è a metà. "
        "Lancia resume per riprovare oppure revert per annullare."
    ),
    "upgrade.migration_failed": (
        "Il passo che trasforma i dati non è riuscito ({path}): l'operazione è a metà. "
        "Lancia resume per riprovare oppure revert per annullare."
    ),
    "upgrade.migration_conflict": (
        "Il file {path} è cambiato durante l'operazione: mi fermo senza sovrascriverlo. "
        "Controllalo, poi lancia resume oppure revert."
    ),
    "upgrade.trust_step": (
        "Questa versione richiede una nuova conferma di fiducia nel client: apri il client nel vault e conferma."
    ),
    "upgrade.shortcut_changed": (
        "Il file di aggiornamento {path} (quello da aprire con un doppio clic) è stato modificato a mano: "
        "non lo sovrascrivo."
    ),
    "upgrade.old_folder_kept": (
        "Non sono riuscito a eliminare la cartella della vecchia versione {version}: ci penserà il prossimo "
        "aggiornamento."
    ),
    "upgrade.done": "Aggiornamento completato: da {from} a {to}. Apri una sessione nuova.",
    "upgrade.rolled_back": "Aggiornamento a {from} annullato: la versione {to} resta attiva, come prima.",
    "upgrade.reverted": "Sei tornato alla versione {to} (da {from}). Apri una sessione nuova.",
    "upgrade.cannot_revert": (
        "Non posso tornare indietro: dopo l'aggiornamento sono stati scritti dati nel nuovo formato e il passo "
        "{step} non si può annullare senza perderli."
    ),
    "upgrade.revert_options": (
        "Puoi restare alla versione {version} (consigliato), oppure ripristinare il vault da un backup "
        "fatto prima dell'aggiornamento e poi tornare indietro."
    ),
    # the comment line inside the update shortcut file
    "upgrade.shortcut_comment": "{product}: file gestito, viene riscritto a ogni aggiornamento.",
    "setup.shortcut_foreign": (
        "Nella radice del vault c'è già un file {path} che non è stato scritto dal sistema: non lo sovrascrivo. "
        "Spostalo o rinominalo, poi riprova."
    ),
    # fallbacks for a status without its own message
    "upgrade.same": "Non c'è niente da fare.",
    "upgrade.nothing": "Non c'è niente da fare.",
    "upgrade.half": "L'operazione è a metà: lancia resume oppure revert.",
    "upgrade.refused": "Operazione rifiutata.",
    "upgrade.error": "L'operazione non è riuscita.",
    "upgrade.conflict": "Mi fermo: c'è un conflitto.",
    # going back to a version before 0.12.5: the Codex line the user said yes to stays, unowned
    "upgrade.codex_writable_left": (
        "In {path} resta l'elenco writable_roots che l'installazione aveva aggiunto per Codex con il tuo "
        "consenso: serve anche alla versione {version}, ma quella versione non lo riconosce come parte "
        "dell'installazione, quindi se disinstalli non lo toglie. In quel caso togli tu da quell'elenco queste cartelle: {roots}."
    ),
    # a setup step's advice or warning, already in Italian (its own version's text)
    "upgrade.setup_note": "{text}",
    # role renames (engine.renames): {names} "old → new; old → new", {path}/{old}/{new} in-vault paths
    "renames.done": (
        "Da questa versione alcuni file e cartelle hanno un nome nuovo e li ho rinominati: {names}. "
        "D'ora in poi usa i nomi nuovi."
    ),
    "renames.record_unreadable": (
        "Non riesco a leggere {path}: finché non lo sistemi non rinomino nessun file di memoria."
    ),
    "renames.index_unreadable": "Non riesco a leggere {path}: i suoi collegamenti restano come sono.",
    "renames.back_kept": (
        "{old} esiste di nuovo, quindi {new} resta con il nome nuovo: unisci tu a mano quello che ti serve."
    ),
    "renames.index_kept": "{path} è cambiato dopo l'aggiornamento: i suoi collegamenti restano come sono.",
    "upgrade.plan_renames_back": "- rimettere i nomi di prima: {names}",
    "upgrade.plan_cards_back": "- riscrivere nel formato di prima il titolo e le decisioni di {count} schede di sessione",
    "upgrade.plan_cards_back_one": "- riscrivere nel formato di prima il titolo e le decisioni di una scheda di sessione",
    "upgrade.revert_old_ignore": (
        "La versione {version} scrive di nuovo la sua sezione nel file .gitignore nella radice del vault "
        "(dalla 0.9.1 non succede più): se il vault è in un repository git, controlla quel file."
    ),
}


# Italian names of the operations and steps the transaction log carries: the log keeps the English ids, the
# user reads these. The health report and the other messages use them too.
OPERATION_LABELS: dict[str, str] = {
    "install": "installazione",
    "upgrade": "aggiornamento",
    "revert": "ritorno alla versione precedente",
    "unknown": "operazione sconosciuta",
}
STEP_LABELS: dict[str, str] = {
    "start": "inizio",
    "prepared": "preparazione",
    "files": "copia del motore",
    "setup": "aggiornamento dei file gestiti",
    "commit": "trasformazione dei dati e attivazione",
    "cleanup": "pulizia finale",
    "rollback": "annullamento",
    "unknown": "passo sconosciuto",
}


def operation_label(operation: object) -> str:
    return OPERATION_LABELS.get(operation if isinstance(operation, str) else "", OPERATION_LABELS["unknown"])


def step_label(step: object) -> str:
    return STEP_LABELS.get(step if isinstance(step, str) else "", STEP_LABELS["unknown"])
