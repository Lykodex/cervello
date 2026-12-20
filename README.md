# Cervello

> Sei un agente e ti hanno chiesto di installare Cervello? Prima di tutto leggi [INSTALLA.md](https://raw.githubusercontent.com/Lykodex/cervello/main/INSTALLA.md): lì ci sono i passi da seguire.

![Lyko, un lupo disegnato a matita, sfoglia le schede in un cassetto alla luce di una lampada. A sinistra il titolo «Cervello» e la frase «Una memoria per il tuo agente, dentro le tue note.»](immagini/copertina.jpg)

Cervello dà una memoria agli agenti di intelligenza artificiale che lavorano tra le tue note Markdown. La memoria è fatta di normali file di testo nella tua cartella: li leggi e li correggi come preferisci, e Cervello in sé non manda le tue note da nessuna parte (cosa arriva al modello lo spiega la sezione [Riservatezza](#riservatezza-cosa-fa-e-cosa-non-fa)).

![Due nuove sessioni a confronto, con la stessa domanda: «Ciao, da dove riprendiamo?». Senza Cervello l'agente riparte da quello che trova sul disco. Con Cervello riassume l'ultima sessione, dice qual è il prossimo passo ed elenca gli argomenti aperti con le scadenze.](immagini/confronto.png)

## Inizia in tre passi

1. Scegli la cartella delle note: una nuova oppure una che contiene già le tue note (per esempio un vault di Obsidian).
2. Aprila nel client che usi (Claude Code, Antigravity o Codex).
3. Incolla questo messaggio:

```text
Voglio usare Cervello in questa cartella. Controlla se c'è già.
Se c'è, limitati ad aggiornarlo senza toccare le mie note. Altrimenti installalo qui.
In entrambi i casi leggi e segui le istruzioni su
https://raw.githubusercontent.com/Lykodex/cervello/main/INSTALLA.md.
Quando hai finito, verifichiamo insieme che la memoria funzioni.
```

L'agente ti mostra prima cosa farà, senza cambiare niente, poi installa Cervello e alla fine controlla con te che la memoria funzioni. Serve un Mac; se manca Python 3.11 o più recente, l'agente ti aiuta a installarlo. Più sotto, in [Installazione](#installazione), trovi i requisiti, la descrizione passo per passo di ciò che fa l'agente e le istruzioni per l'installazione manuale.

## Che cos'è

Cervello si installa in una cartella di note Markdown, che qui chiamiamo **vault**, e lavora con il client che usi (Claude Code, Antigravity, Codex).

- **All'apertura di una sessione** l'agente sa già chi sei, quali regole deve seguire, dove eravate rimasti e quali argomenti sono ancora aperti, prima che tu scriva qualcosa (in Antigravity insieme al tuo primo messaggio).
- **Mentre parli**, le parti delle tue note che riguardano il messaggio gli arrivano da sole, con il percorso del file da cui vengono. Se nel vault non c'è niente sull'argomento, non arriva niente.
- **Quando lo correggi**, l'agente scrive la correzione come regola breve e ne annota il dettaglio a parte, così vale anche nelle sessioni successive.
- **A fine lavoro** l'agente salva con un solo comando la scheda della sessione, gli argomenti aperti e un registro di lavoro con le fonti. Se se ne dimentica, il sistema glielo ricorda una volta.
- **Quando i file di memoria crescono**, le voci vecchie passano così come sono nell'archivio del mese; le decisioni si raccolgono in un registro a parte.

![Una sessione in quattro momenti. All'apertura l'agente legge Core.md, Regole.md, Sessioni.md e Argomenti-Aperti.md; mentre parli legge le tue note; quando lo correggi aggiorna Regole.md e Regole-Dettaglio.md; a fine lavoro aggiorna Sessioni.md e Argomenti-Aperti.md e salva il registro di lavoro in receipts/. La sessione successiva riparte da lì.](immagini/come-funziona.png)

Dietro le quinte ci sono tre pezzi. Il client lancia da solo piccoli comandi di Cervello nei momenti giusti (all'apertura della sessione, a ogni messaggio, a fine turno): sono gli *hook*. Un blocco di istruzioni in `AGENTS.md` spiega all'agente come servirsi della memoria. E tre skill gli insegnano il resto: `cervello` per i comandi di ogni giorno, `cervello-dottore` per controllare che tutto funzioni, `cervello-aggiorna` per le nuove versioni.

Cervello è open source, con licenza Apache-2.0 (vedi [Licenza](#licenza)).

### Un esempio

In un vault di prova con contenuti inventati, l'agente compila il PDF del modulo d'ordine di una tipografia. I dati li prende dalle note sul lavoro e da una regola sui file di stampa fissata in una sessione precedente; prima dell'invio ti ricorda che il preventivo non è ancora stato approvato.

![A sinistra il modulo d'ordine della tipografia, compilato dall'agente. A destra la sua risposta: una tabella con il valore di ogni campo e l'avviso che il preventivo non è ancora stato approvato.](immagini/modulo.png)

### Cosa non è

- **Non è un servizio.** Niente server, niente account, niente chiave API. Non chiama nessun modello per conto suo e non gira in sottofondo: ogni cosa parte da un evento del client.
- **Non è un'app per prendere appunti.** Le note le scrivi con l'editor che preferisci; Obsidian va benissimo, ma non serve.
- **Non è una cassaforte.** Le regole di riservatezza orientano l'agente e filtrano ciò che Cervello legge e scrive, ma non sono una barriera del sistema operativo (vedi [Riservatezza](#riservatezza-cosa-fa-e-cosa-non-fa)).
- **Non sincronizza tra computer.** È pensato per un solo computer (vedi [Un solo computer](#un-solo-computer-e-la-sincronizzazione)).

<p align="center"><img src="immagini/grafo.png" width="420" alt="Il grafo del mio vault in Obsidian mostra alcuni gruppi di note collegate tra loro e, intorno, tante note isolate."></p>
<p align="center"><em>Il mio vault dopo alcuni mesi di lavoro, visto attraverso il grafo di Obsidian. Cervello nasce da qui.</em></p>

### Cosa trovi nel vault dopo l'installazione

| Dove | Cosa c'è |
| --- | --- |
| `Memoria/Core.md` | chi sei e come ti piace lavorare |
| `Memoria/Regole.md`, `Memoria/Regole-Dettaglio.md` | le regole in breve e, in un file separato, la versione dettagliata di ciascuna, con lo stesso titolo |
| `Memoria/Sessioni.md` | una scheda per sessione, con la più recente in cima |
| `Memoria/Argomenti-Aperti.md` | gli argomenti ancora aperti, ognuno con il passo successivo |
| `Memoria/Diario.md` | appunti sul vostro modo di lavorare insieme, giorno per giorno |
| `Memoria/Lezioni-Candidate.md` | le lezioni emerse dal lavoro, in attesa di diventare note di conoscenza |
| `Memoria/Decisioni.md`, `Memoria/Archivio/` | le decisioni raccolte e l'archivio mese per mese; nascono solo quando servono |
| `receipts/`, `viste/` | i registri di lavoro e le viste giornaliere, scritti dal sistema; nascono al primo salvataggio |
| `conoscenze/`, `conoscenze/Indice.md` | le note di conoscenza (quello che vale la pena ricordare a lungo) e il loro indice, una riga per nota; nascono con la prima nota di conoscenza |
| `notes/`, `notes/persone/` | le note generali e, nella sottocartella, una nota per ogni persona; nascono con la prima nota |
| `Modelli/Persona.md` | il modello per le note sulle persone |
| `AGENTS.md` | il blocco di istruzioni, racchiuso tra due segni; tutto il resto del file è tuo |
| `cervello.py` | il file di avvio: da qui passano tutti i comandi |
| `Aggiorna-cervello.command` | il file di aggiornamento (doppio clic) |
| `.cervello/` | il motore e la cartella locale, con le aggiunte alle skill e le impostazioni del vault |

L'installazione non sposta, non rinomina e non cancella le note che hai già.

## Client supportati

| Client | Stato | Da sapere |
| --- | --- | --- |
| Claude Code | supportato | [guida](guide/claude-code.md) |
| Antigravity | supportato | la memoria arriva insieme al tuo primo messaggio · [guida](guide/antigravity.md) |
| Codex | supportato | gli hook vanno autorizzati (nell'app in Impostazioni → Hooks, nel Terminale con `/hooks`); dal Terminale servono alcune righe in `.codex/config.toml` · [guida](guide/codex.md) |

Sistema operativo: macOS.

Lo stesso vault può essere collegato a più client insieme.

## Installazione

### Cosa serve

> - **Un Mac.** Su Windows Cervello non è ancora stato provato.
> - **Python 3.11 o più recente.** Per sapere quale versione hai installato, apri il Terminale (Applicazioni › Utility › Terminale) e scrivi `python3 --version`. Se invece il Mac propone di installare gli strumenti per sviluppatori, non ti servono: scarica Python dal sito ufficiale, [python.org](https://www.python.org/downloads/macos/). Se installi Cervello con l'agente e Python manca, l'agente scarica il programma di installazione da python.org e lo apre per te: completi tu l'installazione e inserisci la password del Mac.
> - **Un client supportato**, già installato e collegato al tuo account: il client e l'eventuale abbonamento non fanno parte di Cervello.
> - **Una cartella per il vault**, nuova oppure già piena di note.
> - Git, pip, un server o una chiave API non servono. Obsidian è facoltativo.

### La strada consigliata: installazione con l'agente

Per installare Cervello, segui i [tre passi](#inizia-in-tre-passi) descritti all'inizio: scegli la cartella, aprila nel client e incolla il messaggio. A questo punto l'agente segue [INSTALLA.md](INSTALLA.md). In breve: cerca una versione compatibile di Python, scarica il pacchetto dalla [pagina delle versioni][versioni] e ne verifica l'integrità, poi ti racconta cosa farà (è solo un'anteprima, non cambia niente) e installa, collegando Claude Code, Codex e Antigravity; se Cervello c'è già, lo aggiorna. Poi, un passo alla volta: se `Memoria/Core.md` è vuoto ti fa qualche domanda per conoscerti, e salva un'informazione di prova. Solo alla fine ti chiede di aprire una nuova sessione nella stessa cartella: lì gliela chiedi e, tornando alla prima, gli dici se l'ha ritrovata. Solo a quel punto l'installazione è conclusa. Le impostazioni dei permessi del client restano intatte: le conferme le dai tu. L'unica eccezione la decidi tu: con Claude Code l'agente ti chiede se vuoi che i comandi di Cervello partano da soli in questo vault. E se nel vault trova le tracce di un altro sistema di memoria, si ferma e ti chiede come vuoi procedere.

<details>
<summary><strong>Voglio farlo da me, senza agente</strong></summary>

Ti servono il Terminale e il percorso completo della cartella del vault (per scriverlo basta trascinare la cartella nella finestra del Terminale).

**macOS**

1. Dalla [pagina delle versioni][versioni] scarica, nella cartella Download, due file: il pacchetto `cervello-<versione>.zip` e il suo `cervello-<versione>.zip.sha256`. Attenzione a non prendere l'archivio del codice sorgente: non è il pacchetto di installazione.
2. Verifica il download. Il comando deve rispondere `cervello-<versione>.zip: OK`; se risponde altro, fermati e scarica di nuovo.
   ```sh
   cd ~/Downloads
   shasum -a 256 -c cervello-1.0.0.zip.sha256
   ```
3. Apri il pacchetto ed entra nella cartella che viene creata.
   ```sh
   unzip cervello-1.0.0.zip
   cd cervello-1.0.0
   ```
4. Controlla di avere Python 3.11 o una versione più recente.
   ```sh
   python3 --version
   ```
5. Prima l'anteprima: l'installatore elenca cosa farebbe, senza cambiare niente.
   ```sh
   python3 -I installa.py --vault "/percorso/completo/del/vault" --plan
   ```
6. Se il piano ti convince, ripeti il comando senza `--plan`.
   ```sh
   python3 -I installa.py --vault "/percorso/completo/del/vault"
   ```
7. Apri il client nella cartella del vault, conferma che ti fidi della cartella e inizia una nuova sessione (i passi per ogni client sono nelle [guide](#client-supportati) e in fondo a ciò che stampa l'installatore). Nella prima sessione l'agente ti chiede in due parole come vuoi essere chiamato, di cosa ti occupi e come ti piace lavorare, per riempire `Memoria/Core.md`; se non vuoi rispondere dillo, e non tornerà a chiedertelo.
8. Una volta aperta la nuova sessione, esegui il controllo di salute dalla cartella del vault: il rapporto non deve segnalare problemi e la riga del client deve indicare quando è arrivato l'ultimo evento.
   ```sh
   cd "/percorso/completo/del/vault"
   python3 cervello.py health
   ```

Qualche nota:

- Se `python3 --version` mostra una versione precedente alla 3.11, al suo posto usa il comando di un Python più recente (per esempio `python3.13`).
- L'installatore collega sempre tutti e tre i client (Claude Code, Codex e Antigravity), così la memoria c'è in qualunque dei tre apri il vault, anche più avanti. Se ne vuoi solo alcuni, indicali con `--client` (per esempio `--client claude-code`); i client già collegati restano collegati.
- Se l'installazione si interrompe con codice di uscita 3 (capita, per esempio, quando trova le tracce di un altro sistema di memoria), non ha scritto niente: leggi il messaggio e, se vuoi procedere comunque, ripeti il comando con `--proceed`.
- Se userai Codex dal Terminale: per impostazione predefinita i suoi comandi possono scrivere solo nel vault, mentre il sistema scrive anche nella sua cartella di lavoro su questo computer. Il messaggio di chiusura ti mostra le righe da aggiungere a `.codex/config.toml` del vault. Se invece aggiungi `--codex-writable`, le aggiunge l'installatore all'elenco `writable_roots`; se il vault non ha ancora un elenco, ci copia anche le cartelle del tuo elenco generale di Codex, perché quello del progetto lo sostituisce (il piano ti mostra in anticipo l'elenco completo). Se userai Codex, alla prima apertura autorizza i suoi hook: nell'app in Impostazioni → Hooks, nel Terminale con `/hooks` ([guida](guide/codex.md)).
- Il file di controllo serve a scoprire un pacchetto danneggiato durante il download. Non difende da chi cambiasse di proposito sia il pacchetto sia il suo file di controllo, perché i due si trovano nello stesso posto.
- Il motore viene copiato nel vault durante l'installazione, quindi dopo puoi cancellare la cartella del pacchetto scaricato.

</details>

### Comandi utili dopo l'installazione

Si lanciano dalla cartella del vault. Di solito non servono: basta chiedere all'agente («la memoria funziona?», «c'è una versione nuova?», «cerca nelle note…»).

| Cosa | Comando |
| --- | --- |
| Controllare che tutto funzioni | `python3 cervello.py health` |
| Vedere se c'è una versione nuova (non installa nulla) | `python3 cervello.py upgrade --check --human` |
| Vedere cosa cambierebbe aggiornando | `python3 cervello.py upgrade --plan --human` |
| Aggiornare | `python3 cervello.py upgrade --human`, oppure doppio clic su `Aggiorna-cervello.command` |
| Riprendere un aggiornamento rimasto a metà | `python3 cervello.py resume --human` |
| Tornare alla versione precedente | `python3 cervello.py revert --plan --human`, poi `python3 cervello.py revert --human` |
| Cercare nelle note (risposta in JSON, pensata per l'agente) | `python3 cervello.py find <parole>` |
| Spostare in archivio le voci vecchie | `python3 cervello.py archive --preview`, poi `python3 cervello.py archive` |
| Ricostruire l'indice di ricerca | `python3 cervello.py reindex` |
| Cambiare un'impostazione (per esempio disattivare il controllo quotidiano delle versioni) | `python3 cervello.py settings update_check false --plan --human`, poi senza `--plan` |
| Riparare o ripetere l'installazione su questo computer | `python3 cervello.py install` |
| Rimuovere il sistema | `python3 cervello.py uninstall --plan`, poi `python3 cervello.py uninstall` |

## Il primo salvataggio e i permessi

Per salvare, l'agente fa due cose: scrive un piccolo file JSON nella cartella delle richieste (`.cervello/local/inbox/`) e lancia sempre lo stesso comando, `python3 cervello.py save --file …`. Il sistema non tocca le impostazioni dei permessi del client: le conferme le dai tu, tranne le due regole di Claude Code qui sotto, che vengono aggiunte solo se dici di sì.

**Claude Code.** Senza una regola, Claude Code ti chiede il permesso ogni volta che Cervello salva o cerca qualcosa (ogni salvataggio ha un comando diverso, e nell'app desktop «Always allow» vale solo per quello esatto). Durante l'installazione l'agente ti chiede se vuoi che in questo vault i comandi di Cervello partano da soli: se dici di sì, aggiunge a `.claude/settings.local.json` solo due regole: `Bash(python3 cervello.py *)`, che fa passare tutti i comandi del sistema (salvataggio, note, ricerca, salute) e nessun altro comando Python, e `Edit(/.cervello/local/inbox/**)`, che lascia scrivere i file di richiesta solo nella loro cartella. Per tutto il resto non cambia niente. Se installi a mano, aggiungi `--claude-allow` al comando d'installazione. Le modalità dei permessi di Claude Code (predefinita, accetta le modifiche, automatica, salta i permessi) decidono quando Claude Code chiede conferma, per la scrittura del file di richiesta e per il comando di salvataggio: la tabella è nella [guida a Claude Code](guide/claude-code.md#i-permessi).

**Antigravity.** Al primo salvataggio ti chiede il permesso di eseguire il comando: consenti solo i comandi che iniziano con `python3 cervello.py`, non tutti i comandi. Se nelle tue impostazioni c'è una regola che blocca tutti i comandi, il salvataggio non parte finché non la cambi tu.

**Codex.** Al primo salvataggio potrebbe chiederti di approvare `python3 cervello.py save`.

## Riservatezza: cosa fa e cosa non fa

**Visibilità delle note.** Una nota può dire nelle proprietà chi la vede, con il campo `visibilita`:

| Valore | Arriva da sola all'agente e compare nella ricerca | L'agente la può aprire |
| --- | --- | --- |
| `pubblico` | sì | sì |
| `interno` (se il campo manca) | sì | sì |
| `archivio` | no | sì, se lo chiedi tu o se gli serve un dettaglio vecchio |
| `privato` | no, e la ricerca non lascia capire che esiste | solo se gli dai tu il percorso e glielo chiedi |

Nel dubbio la nota è privata: se il campo non si legge o ha un valore che il sistema non conosce, la nota conta come privata.

**Cartelle sensibili.** Le cartelle il cui nome contiene una di queste parole non vengono lette né cercate: `password`, `credenziali`, `segreto`, `riservato`, `privato`, `personale`, `privacy`, `identita`, `cassaforte`, `finanza`, `tasse`, `imposte`, `fattura`, `cliente`, `stipendio`, `busta paga`, e in inglese `private`, `secret`, `password`, `credential` (anche al plurale, senza badare a maiuscole e accenti). L'elenco è volutamente corto: parole troppo generiche come salute, contratto o banca non ci sono, e quelle note restano cercabili. Le cartelle escluse ti vengono mostrate alla fine dell'installazione e nel rapporto di salute. Puoi aggiungere o togliere parole nelle impostazioni del vault, il file `.cervello/local/settings.json`:

```json
{"format_version": 1, "settings": {"sensitive_folders_add": ["diario segreto"], "sensitive_folders_remove": ["cliente"]}}
```

**Filtro dei segreti.** È disattivato di default. Se lo attivi (`"secret_filter": true` nello stesso file), quando il sistema scrive nel vault con i suoi comandi sostituisce i segreti che riconosce (password, chiavi API, token di formati noti) con un segnaposto. Da sapere:

- vale solo per la scrittura; sul testo che arriva al modello non agisce (arriverà in una prossima versione);
- vale solo per le scritture fatte con i comandi del sistema, non per i file che l'agente scrivesse con i suoi strumenti;
- riconosce solo i formati che conosce: un segreto scritto in un altro modo passa;
- anche a filtro disattivato, una richiesta di scrittura che contiene un segreto riconosciuto e arriva dall'esterno del vault (da un comando lanciato in un'altra cartella) viene rifiutata.

**Il blocco di istruzioni arriva anche ai sottoagenti.** Il file di istruzioni del vault arriva anche ai sottoagenti (in Claude Code l'abbiamo verificato), che invece non ricevono il contesto della memoria. Il blocco non contiene dati personali, ma contiene l'istruzione di leggere i file di memoria se il contesto di apertura manca, con l'avvertenza che un sottoagente non deve farlo. Nelle nostre prove nessun sottoagente ha letto quei file, ma non possiamo garantirlo.

**Quali dati escono dal tuo computer.** Il contesto che Cervello sceglie per una sessione passa al client e, come tutto il resto della conversazione, al fornitore del modello che stai usando. A parte questo, Cervello si collega a internet solo per due motivi: chiedere se esiste una versione più recente e scaricarla. Lo fa unicamente verso l'indirizzo ufficiale (il repository su GitHub), quando glielo chiedi tu e, per conto suo, al massimo una volta al giorno, in sottofondo e senza rallentare l'apertura della sessione; se la rete non risponde, non dice niente. La richiesta non contiene nulla di tuo: né note, né nomi, né informazioni sul computer. Per disattivare il controllo quotidiano su questo computer, dalla cartella del vault lancia `python3 cervello.py settings update_check false --human` (per riattivarlo, `python3 cervello.py settings update_check true --human`): il comando ti mostra il valore di prima e quello nuovo, e con `--plan` ti fa vedere la modifica senza applicarla. Cervello non conserva il testo delle conversazioni, e nel suo registro degli errori non finiscono i messaggi.

**I limiti.** Le regole di riservatezza sono indicazioni date all'agente e filtri di Cervello, non una barriera del sistema operativo: se decide di aprire un file del vault, un agente può sempre farlo.

## Un solo computer e la sincronizzazione

Cervello è pensato per **un solo computer**: il funzionamento è garantito solo lì. Se il vault sta in una cartella sincronizzata (iCloud Drive, un altro servizio di cloud) o in un repository git, i file di memoria possono andare in conflitto e gli hook contengono il percorso del Python di questo computer. Cosa si sincronizza, cosa no e cosa fare su un secondo computer lo trovi nella [guida alla sincronizzazione](guide/sincronizzazione.md).

## Backup su GitHub

Puoi tenere una copia del vault in un repository GitHub, sempre **privato**: con `push` fai il backup, con `pull` o `clone` lo recuperi o lo porti su un secondo computer, dove basta installare Cervello una volta sola (il motore non viaggia nel repository): l'installazione riscrive i file con i percorsi di quel computer, mentre i percorsi che hai scritto tu, per esempio nelle istruzioni dei progetti, li aggiorni a mano. Alcuni file contengono percorsi di questo computer e vanno nel `.gitignore`: Cervello ti suggerisce le righe, ma il file lo modifichi tu. Attenzione: git manda su GitHub anche le note private e le cartelle sensibili, perché il filtro di Cervello vale solo per l'agente. Se preferisci, chiedi all'agente «fai un backup su GitHub»: prima di creare il repository e prima del primo invio ti chiede conferma. Tutti i passi, anche per una copia senza git, sono nella [guida al backup](guide/backup-github.md).

## Progetti fuori dal vault: tre strade

Il codice dei progetti non entra nel vault. Perché il lavoro fatto in un'altra cartella finisca in memoria ci sono tre strade: puoi far avviare il client nel progetto dall'agente del vault, aggiungere una sezione di sincronizzazione alle istruzioni del progetto oppure raccontare tu all'agente cosa hai fatto. La descrizione completa e la sezione da copiare sono nella [guida ai progetti fuori dal vault](guide/progetti-fuori-dal-vault.md).

## Aggiornare e tornare indietro

- **Controllare:** `python3 cervello.py upgrade --check --human` dice se c'è una versione nuova e non installa nulla. Se la rete non risponde ti dice che non lo sa, mai che sei aggiornato. Una volta al giorno il controllo parte anche da solo: se c'è una versione nuova, o se quella installata è stata ritirata, all'apertura di una sessione l'agente ne viene avvisato, e lo trovi anche nel rapporto di salute.
- **Aggiornare:** prima il piano (`upgrade --plan --human`, file per file, compresi i passi che trasformano dati già scritti), poi `upgrade --human`, oppure un doppio clic su `Aggiorna-cervello.command`. Puoi anche chiedere all'agente «aggiorna cervello», o incollargli di nuovo il [messaggio d'installazione](#inizia-in-tre-passi): se Cervello c'è già, lo aggiorna.
- **Cosa cambia:** solo il motore, il blocco di istruzioni, le copie delle skill e gli hook. Le note, i file di memoria, i registri di lavoro, le impostazioni del vault e le aggiunte alle skill restano come sono.
- **Durante l'aggiornamento** gli hook continuano a lavorare con la versione attiva; un comando lanciato in quel momento può rispondere che nel vault è in corso un'altra scrittura: riprova poco dopo.
- **Se si interrompe a metà**, il rapporto di salute e gli avvisi all'apertura lo dicono finché non lo riprendi (`resume --human`) o lo annulli (`revert --human`). Nel frattempo la memoria continua ad arrivare per intero.
- **Tornare alla versione precedente** (`revert --plan --human`, poi `revert --human`) si può se dopo l'aggiornamento non è stato scritto nulla nel formato nuovo, o se il cambio di formato si può annullare; altrimenti il sistema ti spiega perché non si può. Sul computer restano la versione attiva e quella precedente.
- **Un file gestito cambiato a mano** (il blocco in `AGENTS.md`, una copia di una skill) ferma l'aggiornamento: sposta le tue modifiche fuori dal blocco o nell'aggiunta locale della skill (`.cervello/local/aggiunte/`), poi riprova.
- Se dopo l'aggiornamento il client deve chiederti di nuovo la fiducia, il sistema te lo dice.

## Rimuovere

`python3 cervello.py uninstall --plan` mostra cosa verrebbe tolto; `python3 cervello.py uninstall` lo toglie. Vanno via i file del sistema (motore, file di avvio, file di aggiornamento, blocco di istruzioni, skill, hook) e la cartella di lavoro di questo computer; con `--keep-machine` la cartella di lavoro resta. Restano le tue note, i file di memoria, i registri di lavoro e la cartella locale `.cervello/local/` (aggiunte, impostazioni del vault, il segno che le note iniziali sono già state scritte: una nuova installazione non le riscrive). Il `.gitignore` nella radice non viene toccato.

## Se qualcosa non va

- Chiedi all'agente «la memoria funziona?»: la skill `cervello-dottore` lancia il rapporto di salute e te lo spiega punto per punto, con cosa fare.
- Oppure lancia tu `python3 cervello.py health` dalla cartella del vault. La riga più importante è in alto. Il rapporto si limita a leggere: non cancella e non corregge nulla. Quando non può verificare qualcosa lo dice, invece di dire che va tutto bene.
- **Il rapporto dice che non sa ancora se gli hook partono:** non è ancora arrivato nessun evento. Apri una sessione nuova nella cartella del vault (non in una sua sottocartella) e ricontrolla.
- **Il Python registrato non esiste più** (per esempio dopo un aggiornamento del sistema): gli hook non partono, ma la sessione si apre lo stesso. Ripeti l'installazione con un Python 3.11 o più recente: `python3.12 cervello.py install`.
- **Un'operazione è rimasta a metà:** viene prima di tutto; riprendila con `python3 cervello.py resume --human` o annullala con `python3 cervello.py revert --human`.

## Contributi

Se trovi un errore o hai un'idea, apri una issue: ci fa piacere leggerla. Puoi anche mandarci una pull request. Controlliamo regolarmente il repository. Le pull request però non vengono unite direttamente qui: se una modifica viene accettata, la portiamo nella versione successiva, la citiamo nelle note di rilascio e chiudiamo la pull request. Trovi i dettagli in [CONTRIBUTING.md](CONTRIBUTING.md). Ai contributi si applica la stessa licenza del progetto, Apache-2.0, e non serve firmare nessun accordo a parte (CLA).

## Licenza

Cervello è software open source, distribuito con la [licenza Apache-2.0](LICENSE): puoi usarlo, anche per lavoro, copiarlo, modificarlo e ridistribuirlo, alle condizioni scritte nel file [LICENSE](LICENSE). Il nome «Cervello», il nome Lykodex e le immagini di Lyko non fanno parte della licenza: il testo non ti dà il diritto di usarli per presentare un prodotto tuo. Il file [NOTICE](NOTICE) riporta il nome del progetto e il copyright. Questo riassunto non sostituisce il testo della licenza e non è una consulenza legale.

[versioni]: https://github.com/Lykodex/cervello/releases
