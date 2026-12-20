# Progetti fuori dal vault: tre strade

[← Torna al README](../README.md)

Il codice dei progetti e le loro dipendenze non entrano nel vault. Perché il lavoro fatto in un'altra cartella finisca in memoria, scegli una di queste tre strade; nessuna tocca le impostazioni generali del client.

1. **Tramite l'agente del vault.** Parli solo con l'agente nel vault: lui avvia il client nella cartella del progetto, gli affida il lavoro, ne legge il resoconto e aggiorna il vault. Provato con Claude Code e con Antigravity; quel comando ha bisogno del tuo permesso come gli altri.
2. **Una sezione di sincronizzazione nel progetto.** Copi nel file di istruzioni del progetto (per esempio il suo `AGENTS.md` o `CLAUDE.md`) la sezione qui sotto e completi le parti tra `< >`. Quando il lavoro arriva a un punto fermo, l'agente del progetto aggiorna la nota del progetto e il suo argomento aperto nel vault.
3. **Lo racconti tu.** Dici all'agente del vault cosa è successo nel progetto, e lui lo salva.

Quanto del lavoro fatto fuori dal vault finisce davvero in memoria, il sistema non lo misura: tienilo d'occhio tu.

<details>
<summary>La sezione di sincronizzazione da copiare</summary>

```markdown
## Sincronizzazione con il vault

Questo progetto tiene la sua memoria in un vault separato: `<percorso completo del vault>`. Il codice del progetto non entra nel vault.

Quando un lavoro in questo progetto arriva a un punto fermo:

1. Leggi nel vault la nota del progetto, `<percorso della nota nel vault, per esempio notes/Progetto.md>`, e l'argomento aperto «<titolo dell'argomento in Memoria/Argomenti-Aperti.md>».
2. Scrivi un file JSON nuovo, con un nome mai usato prima, in `<percorso completo del vault>/.cervello/local/inbox/`, con l'aggiornamento dell'argomento aperto e il registro di lavoro (il formato è spiegato nella skill `cervello` del vault, sezione «Salvare»). Da qui non hai la chiave di sessione del vault: salva senza chiave.
3. Lancia `python3 "<percorso completo del vault>/cervello.py" save --file "<percorso completo del vault>/.cervello/local/inbox/<nome>.json"`.
4. Se la nota del progetto va cambiata, usa `note read` e `note edit` (con lo stesso comando del punto 3), mai una riscrittura della nota.

Non copiare nel vault password, chiavi o altri segreti del progetto.
```

</details>
