# Cervello con Codex

**Stato: supportato.** L'adattamento segue la documentazione ufficiale di Codex ed è stato provato in sessioni reali, sia dal Terminale sia nell'app desktop (dicembre 2026). Su Windows non è ancora stato provato.

[← Torna al README](../README.md)

## Cosa installa

- Gli hook in `.codex/hooks.json`. È un file di questo computer: contiene il percorso del Python registrato.
- Le skill `cervello`, `cervello-dottore` e `cervello-aggiorna` in `.agents/skills/` (la stessa cartella di Antigravity: se usi tutti e due, le skill sono le stesse).
- Il blocco di istruzioni in `AGENTS.md`, che Codex legge da solo.
- Solo se lo chiedi (`--codex-writable`): le righe che permettono a Codex di scrivere nella cartella di lavoro di questo computer, in `.codex/config.toml` (vedi sotto).

L'installazione collega sempre anche Claude Code e Antigravity, e Codex insieme a loro: non serve nessuna opzione. Se vuoi solo Codex, installa con `--client codex`.

## La fiducia e l'autorizzazione degli hook

1. Apri Codex nella cartella del vault e conferma che ti fidi del progetto: senza questa conferma Codex non carica le impostazioni né gli hook del vault.
2. Autorizza gli hook di questo vault: **nell'app in Impostazioni → Hooks**, **nel Terminale con `/hooks`**. Codex non esegue gli hook che non hai autorizzato e non te lo segnala: la sessione si apre come se la memoria non ci fosse. L'installazione non può autorizzarli al posto tuo.
3. Apri una nuova sessione nella stessa cartella.

Se un hook cambia (per esempio dopo un aggiornamento), Codex smette di eseguirlo finché non lo autorizzi di nuovo, anche in questo caso senza avvisarti. Quando un aggiornamento cambia gli hook di Codex, il piano e il risultato dell'aggiornamento te lo dicono: in quel caso ripeti il passo 2 e apri una nuova sessione.

## La cartella di lavoro di questo computer

Oltre che nel vault, il sistema scrive in una cartella di lavoro di questo computer (indice per la ricerca, blocco di scrittura, sessioni). Per impostazione predefinita i comandi di Codex possono scrivere solo nel vault: dal Terminale, senza questa modifica, non si possono scrivere le note, salvare o cercare (gli hook invece funzionano lo stesso).

L'installazione non te lo chiede: il messaggio di chiusura ti mostra le righe da aggiungere a `.codex/config.toml` del vault, e puoi aggiungerle tu oppure chiedere all'agente di farlo (ripete l'installazione con `--codex-writable`). Trovi il percorso esatto della cartella nel messaggio di chiusura dell'installazione e nel rapporto di `python3 cervello.py health`; su un Mac è simile a questo:

```toml
[sandbox_workspace_write]
writable_roots = ["/Users/<nome>/Library/Application Support/cervello/vaults/<codice del vault>"]
```

- Si aggiunge solo la cartella di questo vault. Queste righe valgono solo per questo progetto, se hai confermato che ti fidi e se Codex lavora nella modalità predefinita (`workspace-write`).
- Se nelle impostazioni generali di Codex (`~/.codex/config.toml`) hai già un tuo elenco `writable_roots`, l'elenco del progetto lo sostituisce: per questo l'installazione ci copia anche le tue cartelle. Il messaggio di chiusura te lo dice e ti mostra l'elenco intero.
- Se in `.codex/config.toml` del vault c'è già la sezione `[sandbox_workspace_write]` o un elenco `writable_roots`, non va aggiunta una seconda sezione: il messaggio di chiusura e `health` ti dicono dove aggiungere la cartella.
- Il file contiene un percorso di questo computer: se il vault è in git, l'installazione ti consiglia di aggiungerlo al `.gitignore`. Se sposti il vault, la cartella di lavoro cambia: ripeti l'installazione.
- Senza `--codex-writable` non viene toccato niente: le righe restano nel messaggio di chiusura e in `health`, e puoi aggiungerle tu quando vuoi.
- La rimozione (`uninstall`) toglie solo le cartelle che l'installazione aveva aggiunto (la cartella di lavoro e quelle copiate dalle tue impostazioni generali); il resto del file rimane invariato.

## Come vedere se funziona

- Chiedi all'agente che cosa sa di te: se l'apertura è arrivata, lo sa.
- Dalla cartella del vault, `python3 cervello.py health`. La riga degli hook di Codex dice quanti sono registrati e quanti autorizzati (per esempio «Codex: 7 hook registrati, 7 autorizzati»); l'altra riga di Codex deve dire «ultimo evento ricevuto il …». In Codex le due parti dell'apertura arrivano in un unico testo, e il rapporto le misura insieme.
- Se all'inizio della sessione l'agente non riceve la memoria, il blocco di istruzioni gli dice di avvisarti e di indicarti dove autorizzare gli hook.

## I permessi

Al primo salvataggio Codex potrebbe chiederti di approvare il comando `python3 cervello.py save`. Il sistema non tocca le impostazioni dei permessi.

## Limiti noti

- **Autorizzazione degli hook.** Gli hook non autorizzati, o cambiati dopo l'autorizzazione, non partono e Codex non lo segnala. `health` dice quanti sono autorizzati.
- **Sottoagenti.** Di solito un sottoagente di Codex parte con tutta la conversazione dell'agente principale, memoria compresa: la vede anche lui, ma il blocco di istruzioni gli dice di non scrivere nel vault.
- **Sessioni dell'app.** Dopo ogni risposta l'app desktop apre per conto suo una copia della sessione per suggerirti il messaggio successivo: il sistema la riconosce e resta in silenzio. Il riconoscimento si basa sul testo di quella richiesta; se Codex cambia quel testo, il riconoscimento va aggiornato.
- **Sessioni riprese.** Quando riprendi una sessione (`resume`), Codex rilancia l'apertura e la memoria arriva di nuovo; una copia della sessione (`fork`) invece conserva l'apertura della sessione originale e non la riceve una seconda volta.
- **Limite di spazio.** Codex esprime il limite in token (in pratica, il numero di byte diviso per quattro). L'installatore alza il limite per gli hook del sistema e il sistema controlla la lunghezza dei testi per non superarlo mai; se un testo fosse troppo lungo, Codex metterebbe la parte in eccesso in un file a parte.
- **Hook fuori dal vault.** Codex esegue anche gli hook delle impostazioni del tuo utente, ma l'installazione cerca le tracce di altri sistemi di memoria solo tra gli hook del vault.
