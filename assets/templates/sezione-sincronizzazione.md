## Sincronizzazione con il vault

<!-- Modello da copiare nel file di istruzioni del progetto (per esempio AGENTS.md o CLAUDE.md del progetto) e da completare: sostituisci le parti tra < >. -->

Questo progetto tiene la sua memoria in un vault separato: `<percorso completo del vault>`. Il codice del progetto non entra nel vault.

Quando un lavoro in questo progetto arriva a un punto fermo:

1. Leggi nel vault la nota del progetto, `<percorso della nota nel vault, per esempio notes/Progetto.md>`, e l'argomento aperto «<titolo dell'argomento in Memoria/Argomenti-Aperti.md>».
2. Scrivi un file JSON nuovo, con un nome mai usato prima, in `<percorso completo del vault>/{{INBOX}}/`, con l'aggiornamento dell'argomento aperto e il registro di lavoro (il formato è spiegato nella skill `{{SKILL}}` del vault, sezione «Salvare»). Da qui non hai la chiave di sessione del vault: salva senza chiave.
3. Lancia `python3 "<percorso completo del vault>/{{ENTRY}}" save --file "<percorso completo del vault>/{{INBOX}}/<nome>.json"`.
4. Se la nota del progetto va cambiata, usa `note read` e `note edit` (con lo stesso comando del punto 3), mai una riscrittura della nota.

Non copiare nel vault password, chiavi o altri segreti del progetto.
