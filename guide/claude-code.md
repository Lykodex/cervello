# Cervello con Claude Code

**Stato: supportato.** Provato su macOS con Claude Code 2.1 (dicembre 2026).

[← Torna al README](../README.md)

## Cosa installa

Nel vault arrivano quattro cose:

- **Gli hook**, in `.claude/settings.local.json`. È un file specifico di questo computer, perché contiene il percorso del Python registrato; gli altri hook che hai già messo lì restano dove sono.
- **Tre skill** in `.claude/skills/`: `cervello` (i comandi di ogni giorno), `cervello-dottore` (il controllo di salute) e `cervello-aggiorna` (le nuove versioni). Se hai una skill tua con lo stesso nome, non viene toccata e l'installatore te lo segnala.
- **Il blocco di istruzioni**, in `AGENTS.md`.
- **Il collegamento con `CLAUDE.md`**, il file di istruzioni che Claude Code legge. Cosa succede dipende da `CLAUDE.md`:
  - se non c'è, viene creato con una sola riga, che importa `AGENTS.md`;
  - se c'è e importa già `AGENTS.md`, resta com'è;
  - se c'è ma non importa `AGENTS.md`, il blocco di istruzioni viene aggiunto anche lì.

L'installazione collega sempre anche Codex e Antigravity, così la memoria c'è anche se un giorno apri il vault con uno di loro. Se vuoi solo Claude Code, installa con `--client claude-code`.

## La fiducia nella cartella

Apri Claude Code **nella cartella del vault**, non in una sua sottocartella, e conferma che ti fidi della cartella. Poi apri una nuova sessione nella stessa cartella: gli hook partono da quella sessione in poi.

## Come vedere se funziona

- All'apertura l'agente riceve due blocchi, «Memoria: identità e regole» e «Memoria: dove eravamo rimasti». Per una prova veloce chiedigli che cosa sa di te.
- Da Claude Code, il comando `/hooks` elenca gli hook registrati.
- Dalla cartella del vault, `python3 cervello.py health`: deve dire «Claude Code: 9 hook registrati» e, dopo la prima sessione, «ultimo evento ricevuto il …». Prima di una sessione nuova è normale che dica di non sapere ancora se gli hook partono.

## Durante la sessione

- Ogni tuo messaggio porta all'agente la riga «Chiave di sessione: …», che gli serve per salvare nella scheda giusta, e le parti di note che riguardano il messaggio, con il percorso del file. Quello che ha già ricevuto non gli viene ripetuto.
- Se nella sessione l'agente ha cambiato il vault e non ha salvato, a fine turno il sistema lo ferma una volta e gli ricorda di salvare.
- Per chiedere a che punto eravate, basta scriverlo («dove eravamo rimasti?»): arrivano la scheda e gli argomenti aperti.

## I permessi

Quando Cervello salva, Claude Code può chiedere due conferme:

1. **La scrittura del file di richiesta** in `.cervello/local/inbox/`. Nella modalità predefinita c'è solo l'opzione per la sessione in corso, quindi la domanda torna al primo salvataggio di ogni sessione.
2. **Il comando** `python3 cervello.py save --file …`. Ogni salvataggio ha un nome di file diverso, e nell'app desktop «Always allow» autorizza solo il comando esatto: senza una regola, Claude Code ti chiede il permesso a ogni salvataggio e a ogni ricerca.

Per questo, durante l'installazione l'agente ti chiede se vuoi che in questo vault i comandi di Cervello partano da soli. Se rispondi di sì, l'installazione (con l'opzione `--claude-allow`) aggiunge a `.claude/settings.local.json` del vault due regole: `Bash(python3 cervello.py *)`, che fa passare tutti i comandi del sistema e nessun altro comando Python, e `Edit(/.cervello/local/inbox/**)`, che lascia scrivere i file di richiesta solo in `.cervello/local/inbox/`. Per tutto il resto, note comprese, Claude Code chiede come prima. Le altre regole del file restano come sono; un aggiornamento mantiene le due regole, la rimozione toglie solo quelle. Senza il tuo sì il sistema non tocca le impostazioni dei permessi. Puoi cambiare idea quando vuoi: per aggiungerle chiedilo all'agente oppure lancia `python3 cervello.py install --claude-allow`; per toglierle cancella quelle due righe da `.claude/settings.local.json` (la rimozione di Cervello le toglie comunque).

Nelle modalità automatica e «salta i permessi» Claude Code non chiede niente, quindi l'agente non ti fa la domanda. La scrittura del file di richiesta dipende dalla modalità dei permessi di Claude Code:

| Modalità di Claude Code | Scrittura del file di richiesta | Comando di salvataggio | Come lo sappiamo |
| --- | --- | --- | --- |
| Predefinita (`default`) | chiede alla prima scrittura di ogni sessione, se non c'è la regola; con la regola non chiede | chiede ogni volta, se non c'è la regola; con la regola non chiede | provato |
| Accetta le modifiche (`acceptEdits`) | non chiede | chiede, se non c'è la regola | dalla definizione della modalità; non provato |
| Automatica (`auto`) | non chiede | non chiede | provato (in modalità non interattiva) |
| Salta i permessi (`bypassPermissions`) | non chiede | non chiede | dalla definizione della modalità |

## Compattazione

Dopo una compattazione, sia con `/compact` sia automatica, Claude Code rilancia gli hook di apertura: i due blocchi arrivano di nuovo per intero, e il secondo contiene anche la scheda di questa sessione, così l'agente sa a che punto era arrivato.

## Limiti noti

- **Sottocartelle.** Claude Code cerca le impostazioni del progetto solo nella cartella in cui lo apri: in una sottocartella del vault gli hook non partono e la memoria non arriva.
- **Sottoagenti.** Un sottoagente non riceve né l'apertura né il contesto dei messaggi, e non deve scrivere nel vault: restituisce un resoconto e la scrittura la fa l'agente principale. Riceve però il file di istruzioni, quindi anche il blocco di istruzioni.
- **Sessioni riprese.** Riprendendo una vecchia sessione l'apertura arriva di nuovo: nella conversazione possono esserci quella di allora e quella nuova.
- **Limite di spazio.** Claude Code accetta al massimo circa 10.000 caratteri (contati in UTF-16) per ogni uscita di un hook. Se identità e regole sono troppo lunghe il sistema accorcia l'uscita, lo dice in un avviso e indica il file da aprire; il rapporto di salute mostra quanto di ogni file entra all'apertura.
- **Il salvataggio dipende dall'agente.** Il sistema ricorda di salvare, ma è l'agente a farlo. Nelle nostre prove con Sonnet ha salvato in 10 casi su 10 (8 da solo, 2 dopo il promemoria), ma non è una garanzia.
- **Python registrato.** Gli hook chiamano il Python registrato all'installazione con il suo percorso completo. Se quel Python sparisce (per esempio con un aggiornamento del sistema), gli hook non partono e Claude Code mostra un suo errore; la sessione si apre lo stesso. Ripeti l'installazione: `python3.12 cervello.py install` (o un altro Python 3.11 o più recente).
