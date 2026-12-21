# Note di rilascio

## 1.0.2 (2026-12-22)

- **Una cartella per ogni progetto:** quando parli di un tuo progetto (una tesi, un sito, un viaggio…), l'agente tiene le note che lo riguardano in una cartella dentro `conoscenze/`, con un nome breve in italiano (per esempio `conoscenze/tesi/`). Non serve che tu la chieda o le dia un nome.
- **Regole di un progetto:** se dici che una regola vale solo per un progetto, l'agente la scrive in `conoscenze/<progetto>/Regole.md` (il dettaglio in `Regole-Dettaglio.md`, nella stessa cartella) e in `Memoria/Regole.md` lascia solo una riga di rimando. All'apertura della sessione una riga ricorda all'agente di leggere quel file prima di lavorare al progetto. Prima l'agente scriveva queste regole tra quelle generali.
- **Argomenti che non sono progetti:** per una nota sola non nasce una cartella. Quando sullo stesso argomento ci sono almeno tre note, l'agente ti propone di raccoglierle in una cartella. Se dai una regola su un argomento, la cartella nasce con la regola e l'agente ti chiede se spostarci anche le note rimaste fuori, pure quando si tratta di una sola. Senza il tuo sì non sposta niente.
- **Spostare le note:** il nuovo comando `note move` sposta una o più note senza cambiarne il testo e aggiorna i collegamenti che le indicano tramite il percorso: in `conoscenze/Indice.md`, nelle altre note e nella riga di rimando delle regole. Non sovrascrive mai una nota che esiste già. Le schede di sessione, l'archivio e i registri di lavoro restano come sono. I collegamenti nelle proprietà di una nota e quelli relativi come `[[./nota]]` non vengono aggiornati.
- **Lunghezza delle note:** le note hanno un limite di 6.500 caratteri. La prima volta che scrive una nota, l'agente ti avvisa di questo limite: puoi tenerlo, sceglierne un altro (per esempio 3.500 o 9.000, ma va bene qualsiasi numero) o toglierlo. Puoi cambiarlo quando vuoi (`python3 cervello.py settings note_limit <numero>`; con `0` non c'è nessun limite). I file di `Memoria/` hanno i loro limiti e non contano. Quando una nota supera il limite, l'agente finisce quello che sta facendo e ti chiede, una sola volta, se vuoi che la divida. Se dici di no, non te lo chiede più per quella nota. Se dici di sì, la divide per argomento: il testo viene copiato così com'è nelle note nuove, senza tagli né riassunti. Il file delle regole di un progetto non si divide: se diventa troppo lungo, l'agente accorcia le regole e sposta le motivazioni nel file di dettaglio.
- **Aggiornamento dalla 1.0.1:** le note che hai già restano dove sono; nessuna nota viene spostata senza che tu lo chieda.
- **Come è stata provata questa versione:** in sessioni reali con Claude Code (Opus e Sonnet), in vault di prova con note inventate. Con Codex e Antigravity queste novità non sono ancora state provate.

## 1.0.1 (2026-12-20)

- **Claude Code, permessi:** nell'app desktop il permesso «Always allow» vale solo per il comando esatto, e ogni salvataggio di Cervello ha un comando diverso: per questo Claude Code chiedeva il permesso a ogni salvataggio. Ora, durante l'installazione, l'agente ti chiede: «Vuoi che in questo vault i comandi di Cervello partano da soli?». Se dici di sì, aggiunge a `.claude/settings.local.json` del vault solo due regole: `Bash(python3 cervello.py *)` per i comandi di Cervello e `Edit(/.cervello/local/inbox/**)` per i file di richiesta che l'agente scrive in `.cervello/local/inbox/`; per tutto il resto non cambia niente. Nelle modalità in cui Claude Code non chiede niente (automatica e «salta i permessi») la domanda non arriva. Se hai già Cervello e vuoi le regole, chiedilo all'agente oppure lancia `python3 cervello.py install --claude-allow` dalla cartella del vault.
- **Registri di lavoro:** il titolo preso dalla prima riga del riepilogo, e il nome del file, si accorciano tra una parola e l'altra.

## 1.0.0 (2026-12-20) — prima versione pubblica

Cervello dà una memoria agli agenti di intelligenza artificiale che lavorano in una cartella di note Markdown, il vault. La memoria sta nella tua cartella, in normali file Markdown. Come si installa e come si usa: [README](https://github.com/Lykodex/cervello/blob/main/README.md).

### Cosa c'è

- **Apertura della sessione:** l'agente riceve identità, regole, l'ultima scheda e gli argomenti aperti in due blocchi separati, calibrati sul limite di spazio del client. Se qualcosa non ci sta, il sistema lo accorcia, lo dice e indica il file da aprire: niente viene tagliato senza avviso.
- **Contesto dei messaggi:** le parti delle note che riguardano il messaggio arrivano da sole, con il percorso del file; le note private, d'archivio e quelle nelle cartelle sensibili restano fuori.
- **Salvataggio in un passo:** scheda di sessione, argomenti aperti, lezioni candidate e registro di lavoro con le fonti, con un solo comando; il testo passa da un file, mai dalla riga di comando, e due sessioni che salvano insieme non si cancellano il lavoro a vicenda. Se l'agente dimentica di salvare, il sistema glielo ricorda una volta.
- **Regole:** ogni correzione diventa una regola breve con il suo dettaglio a parte; quando un'informazione cambia, la riga vecchia resta con un segno e un collegamento a quella nuova.
- **Modifiche sicure alle note:** l'agente cambia le note con comandi che verificano che nessuno le abbia modificate nel frattempo; prima di ogni modifica viene fatto un backup.
- **Archivio:** le voci vecchie passano così come sono nell'archivio del mese, le decisioni si raccolgono in `Memoria/Decisioni.md`; il lavoro ancora aperto non si sposta.
- **Ricerca** in italiano e in inglese, senza badare a maiuscole, accenti e forme delle parole.
- **Installazione** in due modi, con l'agente (un solo messaggio da incollare) o a mano, sempre preceduta da un piano che non modifica nulla; collega insieme Claude Code, Codex e Antigravity, così la memoria c'è in qualunque dei tre apri il vault; **aggiornamento** con piano, ripresa e ritorno alla versione precedente; **rimozione** che lascia intatte note e memoria.
- **Rapporto di salute** (`python3 cervello.py health`): dice cosa funziona, cosa no e cosa non può ancora sapere, e non cambia nulla.
- **Backup su GitHub:** una guida ti aiuta a tenere una copia del vault in un repository GitHub privato. Se lo chiedi all'agente, ti aiuta anche la skill `cervello`. Cervello non scrive nel tuo `.gitignore`: ti suggerisce le righe da aggiungere.

### Client

- **Claude Code:** supportato.
- **Antigravity:** supportato. La memoria arriva insieme al primo messaggio; dopo una compattazione l'apertura viene riproposta per intero al primo messaggio successivo.
- **Codex:** supportato sia nel Terminale sia nell'app desktop. Gli hook vanno autorizzati dall'utente (nell'app in Impostazioni → Hooks, nel Terminale con `/hooks`); dal Terminale servono anche alcune righe in `.codex/config.toml`: il messaggio di chiusura dell'installazione te le mostra, e l'installazione le aggiunge se glielo chiedi.

Sistema operativo: macOS. Su Windows Cervello non è ancora stato provato.

### Come è stata provata

- In sessioni reali su macOS con Claude Code 2.1, con Antigravity (app e riga di comando) e con Codex (app desktop e Terminale), dicembre 2026, prima in cartelle di prova con note inventate, poi nel vault di prova dell'autore del progetto: apertura, contesto dei messaggi, promemoria di fine turno, salvataggio, compattazione, rapporto di salute.
- Non è stato possibile trovare in tempo un tester esterno di madrelingua italiana, quindi l'installazione non è stata provata su un account macOS pulito.

### Limiti noti

- **Un computer solo.** Il vault si può sincronizzare, ma il funzionamento è garantito solo su un computer: sul secondo l'installazione va ripetuta, e i file di memoria scritti da due computer nello stesso momento producono copie in conflitto (il sistema le segnala, non le risolve).
- **Il blocco di istruzioni arriva anche ai sottoagenti**, che non ricevono il contesto della memoria; il blocco non contiene dati personali.
- **Il filtro dei segreti è disattivato di default** e, se lo attivi, lavora solo quando il sistema scrive nel vault, non sul testo che arriva al modello. Riconosce solo i formati che conosce.
- **I limiti delle regole di riservatezza.** Le regole guidano l'agente e i filtri di Cervello lavorano solo sui comandi di Cervello, ma il sistema operativo non impone queste regole; ciò che finisce nel contesto di una sessione arriva anche al fornitore del modello.
- **Claude Code:** in una sottocartella del vault gli hook non partono.
- **Antigravity:** prima del primo messaggio l'agente non sa ancora niente; in una conversazione ripresa l'apertura resta quella di allora.
- **Codex:** esegue solo gli hook autorizzati (nell'app in Impostazioni → Hooks, nel Terminale con `/hooks`) e non avvisa quando ne salta uno, anche dopo che un hook è cambiato; il rapporto di salute dice quanti sono autorizzati. Un sottoagente parte con la conversazione dell'agente principale, memoria compresa.
- **Python registrato:** se il Python usato all'installazione sparisce, gli hook non partono finché non ripeti l'installazione; il rapporto di salute lo dice.
- **File di controllo:** l'impronta SHA-256 accanto al pacchetto rivela un pacchetto danneggiato durante il download, non uno cambiato di proposito insieme al suo file di controllo.
- **Contributi esterni:** sono benvenuti. Puoi aprire una issue o mandare una pull request. Le pull request non vengono unite direttamente: le modifiche accettate entrano nella versione successiva e vengono citate nelle note di rilascio.

### In una prossima versione

Queste parti sono previste ma non sono in questa versione:

- il riepilogo dell'uso (token per giorno, progetto e modello, quanto contesto aggiunge il sistema, durata degli hook);
- `cervello-sogno`: rivede insieme a te il lavoro svolto nelle sessioni precedenti e ti propone, voce per voce, cosa aggiornare nella memoria; non cambia niente senza il tuo sì;
- `cervello-controllo`: confronta le informazioni in memoria con le fonti disponibili e segnala anche le righe ormai superate per cui manca un collegamento alle informazioni più recenti; parte solo se glielo chiedi;
- `importa-dati`: porta in Cervello il tuo profilo da un'altra app di chat, solo su tua richiesta;
- per le note sulle persone, il controllo dei dati che non vanno scritti e un comando che cancella una nota insieme ai suoi backup e alla sua voce nell'indice;
- la rigenerazione delle viste in `viste/`, mettendo da parte quelle cambiate a mano;
- il filtro dei segreti anche sul testo che arriva al modello.
