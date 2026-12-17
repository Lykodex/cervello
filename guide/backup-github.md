# Backup del vault su GitHub

[← Torna al README](../README.md)

Con git e un repository privato su GitHub tieni una copia del vault fuori dal tuo computer. Il funzionamento è semplice: con `push` mandi su GitHub lo stato attuale (il backup), con `pull` o `clone` lo riprendi, per recuperare il vault o per usarlo su un secondo computer. Puoi usare Cervello anche senza fare il backup su GitHub.

## Sempre un repository privato

Nel vault ci sono le tue note, la tua memoria e quello che l'agente sa di te. Crea il repository come **privato**: un repository pubblico lo può leggere chiunque.

## Cosa finisce su GitHub

Git manda tutto quello che non è escluso dal `.gitignore`, e non conosce le regole di riservatezza di Cervello:

- **Anche le note private e le cartelle sensibili.** Le note con `visibilita: privato` e le cartelle che Cervello non legge (quelle con parole come `password` o `finanza` nel nome) finiscono nel repository come tutto il resto. Il filtro di Cervello vale per l'agente, non per git. Se non vuoi che vadano su GitHub, aggiungile al `.gitignore`, per esempio `/Finanza/` oppure `/notes/Diario segreto.md`.
- **La memoria e le impostazioni del vault sì:** `Memoria/`, le regole, i registri di lavoro, le aggiunte alle skill e le impostazioni del vault in `.cervello/local/` vanno nel repository. È quello che serve per un backup completo.
- **Il motore no.** La cartella `.cervello/` ha già il suo `.gitignore`, che tiene fuori il motore, la cartella delle richieste e i file temporanei. Su un altro computer il motore si installa di nuovo (vedi sotto).
- **La cartella di lavoro no:** indice, sessioni e backup delle note stanno fuori dal vault, su ogni computer. Si ricreano da soli.

## Le righe per il `.gitignore`

Alcuni file del vault contengono percorsi di questo computer (il Python registrato, la cartella di lavoro) e non devono viaggiare. Aggiungi queste righe al file `.gitignore` nella radice del vault (se non c'è, crealo). Vanno bene anche se usi un solo client:

```gitignore
# Cervello: file con percorsi di questo computer
/.claude/settings.local.json
/.agents/hooks.json
/.codex/hooks.json
/.codex/config.toml
/Aggiorna-cervello.command

# Facoltative: file che cambiano di continuo e non servono per il backup
/.obsidian/workspace*.json
.DS_Store
```

`.codex/config.toml` contiene l'elenco delle cartelle in cui Codex può scrivere, compresa la cartella di lavoro di questo computer. Se lì tieni anche altre impostazioni di Codex per questo vault, rimettile a mano sull'altro computer.

Cervello non scrive mai nel tuo `.gitignore`: lo modifichi tu, o l'agente quando glielo chiedi. Se il vault è un repository git e manca ancora qualche riga, te lo dice il rapporto di salute (`python3 cervello.py health`), con le righe da aggiungere. Se git segue già uno di quei file, la riga da sola non basta: vedi il passo 4 del paragrafo seguente.

## La prima volta

Ti servono un account GitHub e git. Per sapere se hai git, nel Terminale scrivi `git --version`; se il Mac ti propone di installare gli strumenti per sviluppatori, accetta: git è incluso in quegli strumenti.

Prima si decide cosa mandare, poi si registra: un file entrato nel primo commit parte con il primo `push`, anche se dopo lo aggiungi al `.gitignore`.

1. Entra nella cartella del vault.
   ```sh
   cd "/percorso/completo/del/vault"
   ```
2. Guarda se il vault è già un repository git.
   ```sh
   git status
   ```
   Se risponde che non lo è, crealo:
   ```sh
   git init -b main
   ```
   Se lo è già, sappi che con il primo `push` va su GitHub anche tutta la sua storia, compresi i file che nel frattempo hai cancellato o aggiunto al `.gitignore`. Toglierli dalla storia è un lavoro a parte, delicato, che questa guida non copre: se nella storia c'è qualcosa che non deve uscire dal tuo computer, fermati qui (il passo 4 spiega come controllare).
3. Aggiungi al `.gitignore` le righe del paragrafo precedente, più le note e le cartelle che vuoi tenere fuori.
4. Aggiungere un file al `.gitignore` non basta se git lo segue già: succede se il vault era già un repository. Per ogni file che ti interessa, `git ls-files "<percorso>"` mostra se git lo segue, e `git log --all -- "<percorso>"` mostra se è già in qualche commit, anche vecchio o cancellato.
   - **Una nota o una cartella privata già in un commit** (`git log` mostra qualcosa): al primo `push` finisce su GitHub, con tutta la sua storia, e `git rm --cached` non lo impedisce, perché il file resta nei commit già fatti. Fermati: togliere un file dalla storia è un lavoro a parte, difficile da fare bene, che questa guida non copre. Se l'hai rinominata o spostata, controlla anche il vecchio percorso.
   - **Una nota o una cartella privata che git segue ma che non è ancora in nessun commit** (`git ls-files` la mostra, `git log` no): toglila con `git rm -r --cached "<percorso>"` (sul disco resta); da lì in poi il `.gitignore` la tiene fuori.
   - **I file con i percorsi di questo computer** (quelli indicati nelle righe da aggiungere al `.gitignore`): se git li segue, toglili dal repository con il comando qui sotto (sul disco restano). Vale solo per i commit futuri: quelli passati restano come sono; qui va bene, perché contengono solo percorsi.
   ```sh
   git rm -r --cached "<percorso>"
   ```
5. Guarda cosa finirebbe nel backup. Il comando elenca tutti i file che git segue già e quelli nuovi che non sono nel `.gitignore`, cioè tutto quello che va nel backup, e non registra niente. Se compare qualcosa che non vuoi mandare, aggiungilo al `.gitignore` e ripeti il comando; se è un file che git segue già, torna al passo 4.
   ```sh
   git ls-files --cached --others --exclude-standard
   ```
6. Quando l'elenco va bene, registra il primo backup. Se git ti chiede nome ed email, imposta i due valori come ti suggerisce e ripeti l'ultimo comando.
   ```sh
   git add .
   git commit -m "Primo backup del vault"
   ```
   Se ti accorgi solo adesso di un file da tenere fuori e non hai ancora fatto il `push`, aggiungilo al `.gitignore` e correggi il commit:
   ```sh
   git rm -r --cached "<percorso>"
   git commit --amend --no-edit
   ```
   Così il file esce dall'ultimo commit; se era già in un commit più vecchio, resta nella storia e valgono le indicazioni del passo 4.
7. Su [github.com/new](https://github.com/new) crea un repository nuovo: scegli un nome, seleziona **Private** e lascialo vuoto (niente README, `.gitignore` o licenza). Se usi la riga di comando di GitHub (`gh`), puoi crearlo anche così, sempre privato: `gh repo create <nome> --private --source . --remote origin`.
8. Collega il vault al repository (salta il primo comando se hai usato `gh` al passo 7) e manda il primo backup. `HEAD` vuol dire il ramo su cui sei, qualunque nome abbia. Al primo `push` git può chiederti di accedere a GitHub.
   ```sh
   git remote add origin https://github.com/<utente>/<nome>.git
   git push -u origin HEAD
   ```

## Il backup di tutti i giorni

A fine giornata, o dopo una sessione importante, esegui questi comandi dalla cartella del vault:

```sh
git add .
git commit -m "Backup"
git push
```

`git add .` prende anche le note nuove: se ne scrivi una da tenere fuori, aggiungila al `.gitignore` prima del backup. Il backup non parte da solo: lo fai tu, o lo chiedi all'agente («fai un backup su GitHub»).

## Recuperare il vault o usarlo su un secondo computer

1. Scarica il repository in una cartella nuova.
   ```sh
   git clone https://github.com/<utente>/<nome>.git "/percorso/del/vault"
   ```
2. Installa Cervello in quella cartella, una volta sola: il motore non è nel repository, quindi `python3 cervello.py install` qui non funziona. Apri la cartella nel client e incolla di nuovo il [messaggio d'installazione](../README.md#la-strada-consigliata-installazione-con-lagente), oppure, dal pacchetto scaricato, lancia `python3 -I installa.py --vault "/percorso/del/vault"` (prima con `--plan`). Le note, la memoria e le impostazioni del vault restano come sono; gli hook vengono scritti con il Python di quel computer.
3. Da lì in poi, prima di iniziare a lavorare scarica le ultime modifiche con `git pull`, e alla fine fai il backup come sopra. Se sul primo computer hai aggiornato Cervello, dopo il `git pull` aggiornalo anche sull'altro, con il pacchetto della stessa versione: `python3 cervello.py upgrade --package "/percorso/del/pacchetto.zip"`. Non usare `install`: in questo caso si ferma. I dettagli sono in [Un solo computer e la sincronizzazione](sincronizzazione.md).

Sull'altro computer il nome utente o la posizione del vault possono essere diversi. I file di Cervello che contengono percorsi completi sono solo quelli indicati nelle righe da aggiungere al `.gitignore`: non viaggiano, e l'installazione li riscrive per quel computer (la cartella di lavoro e l'indice vengono creati da capo). Non si aggiornano invece i percorsi completi che hai scritto tu: per esempio il «percorso completo del vault» nella sezione di sincronizzazione delle istruzioni di un progetto (`AGENTS.md` o `CLAUDE.md`), o un percorso scritto in una nota. Quelli li correggi a mano. Il client ti chiede di nuovo se ti fidi della cartella, e con Codex vanno autorizzati di nuovo gli hook. Dato che `/.codex/config.toml` resta fuori dal backup, mancano anche le impostazioni di Codex che ci avevi aggiunto tu: le rimetti a mano (se usi `--codex-writable`, l'installatore riscrive la riga delle cartelle scrivibili).

Cervello è pensato per [un solo computer](../README.md#un-solo-computer-e-la-sincronizzazione). Con due computer vale una regola: **non lavorare nello stesso momento su tutti e due**. Finisci su uno, fai il backup, poi passa all'altro e comincia con `git pull`. Per ogni evento c'è un file di registro di lavoro, e questi file si uniscono senza problemi; `Memoria/Sessioni.md`, `Memoria/Argomenti-Aperti.md`, le regole e l'identità invece sono file singoli. Se sono cambiati su tutti e due i computer, `git pull` si ferma e ti mostra il conflitto: scegli tu cosa tenere. Non usare `merge=union` (in `.gitattributes`) per i file di memoria: unisce le due versioni senza avvisarti, e il rapporto di salute te lo segnala.

## Senza GitHub

**Copiare il vault su un altro computer o su un disco.** Copia tutto tranne il motore e i file con i percorsi di questo computer. Dal Terminale (la barra finale dopo il percorso del vault serve):

```sh
rsync -a \
  --exclude=/.cervello/engine/ --exclude=/.cervello/local/inbox/ --exclude='.cervello-*.tmp' \
  --exclude=/.claude/settings.local.json --exclude=/.agents/hooks.json \
  --exclude=/.codex/hooks.json --exclude=/.codex/config.toml \
  --exclude=/Aggiorna-cervello.command \
  --exclude='/.obsidian/workspace*.json' --exclude=.DS_Store \
  "/percorso/completo/del/vault/" "/percorso/della/copia/"
```

Sull'altro computer installa Cervello nella copia come al passo 2 del paragrafo precedente.

**Il metodo più semplice: una copia datata.** Se git non fa per te, ogni tanto copia la cartella del vault su un disco esterno o in un servizio di cloud, con la data nel nome (`Vault 2026-12-17`), oppure comprimila (nel Finder: clic destro › Comprimi) e rinomina il file ZIP con la data. Per recuperarla, riapri la copia e incolla di nuovo il [messaggio d'installazione](../README.md#la-strada-consigliata-installazione-con-lagente): se Cervello c'è già, l'agente lo aggiorna o lo ripara, senza toccare le note.

## Farlo fare all'agente

Apri il vault nel client e incolla questo messaggio:

```text
Fai un backup di questo vault su GitHub, in un repository privato. Segui la guida https://raw.githubusercontent.com/Lykodex/cervello/main/guide/backup-github.md. Prima del primo commit fammi vedere cosa ci finisce dentro; prima di creare il repository e prima del primo push chiedimi conferma.
```

### Istruzioni per l'agente

1. Il repository è sempre privato. Non crearlo e non fare il primo `push` senza un sì esplicito dell'utente: chiediglielo due volte, in due momenti diversi (prima del commit, se creare il repository; dopo il commit, se fare il primo `push`). Non unire creazione e `push` in una domanda sola. Non usare `gh repo create` con `--push`. Non riscrivere mai la storia di git (niente `git filter-branch`, `git filter-repo`, `git rebase`, `git push --force`).
2. Controlla se git è installato (`git --version`) e se il vault è già un repository (`git status`). Se non lo è, crealo con `git init -b main`. Se lo è già, usa quello e il suo ramo attuale; guarda se ha un remoto (`git remote -v`) e una storia (`git log --oneline -5`). Se ci sono già commit, prima di tutto di' all'utente che con il primo `push` va su GitHub anche tutta la storia, compresi i file cancellati o esclusi dopo, e che toglierli dalla storia è un lavoro a parte che tu non fai. Se teme che nella storia ci sia qualcosa che non deve uscire, fermati lì. Prima di andare avanti controlla anche tu (punto 5).
3. Proponi le righe del paragrafo «Le righe per il `.gitignore`» (`python3 cervello.py health` ti dice quali mancano). Mostrale all'utente e aggiungile dopo il suo sì: il `.gitignore` è suo.
4. Prima di qualsiasi commit, fagli vedere cosa andrebbe su GitHub: `git ls-files --cached --others --exclude-standard` elenca i file senza registrare niente. Riassumi l'elenco (quanti file, le cartelle principali) e nomina le note con `visibilita: privato` e le cartelle sensibili che ci sono dentro: git le manderebbe come tutto il resto. Chiedigli cosa vuole tenere fuori, aggiungilo al `.gitignore` dopo il suo sì e rifai l'elenco. Nella stessa domanda puoi chiedergli il nome del repository e se crearlo (prima conferma).
5. Aggiungere un file al `.gitignore` non basta se git lo segue già (succede se il vault era già un repository). Per ogni nota privata, cartella sensibile e file con percorsi di questo computer, guarda `git ls-files "<percorso>"` (lo segue?) e `git log --all -- "<percorso>"` (è già in un commit, anche vecchio o cancellato?).
   - **Nota o cartella privata già in un commit:** `git rm --cached` non basta, perché il file resta nei commit già fatti e al primo `push` finisce su GitHub con la sua storia. Fermati, dillo all'utente e non creare il repository né fare il `push`: togliere un file dalla storia è un'operazione delicata, da fare a parte: non occupartene tu (non riscrivi la storia). Se `git log` non mostra niente ma `git ls-files` sì (il file aspetta solo il primo commit), toglilo con `git rm -r --cached "<percorso>"`; se non lo mostra nessuno dei due, basta il `.gitignore`. Se l'utente ha rinominato o spostato una nota privata, controlla anche il vecchio percorso: con quello resta nella storia.
   - **File con i percorsi di questo computer** che git segue già: toglili con `git rm -r --cached "<percorso>"` (sul disco restano), altrimenti con `git pull` arrivano sull'altro computer. Vale per i commit nuovi: nella storia restano, e va bene, perché contengono solo percorsi.
6. Solo quando l'utente ha approvato l'elenco: `git add .` e `git commit`. Se dopo il commit vuole togliere ancora qualcosa e non hai ancora fatto il `push`: riga nel `.gitignore`, `git rm -r --cached "<percorso>"`, `git commit --amend --no-edit`. Se il file era già in un commit più vecchio, resta nella storia e vale il punto 5.
7. Crea il repository, privato, con `gh repo create <nome> --private --source . --remote origin` (se `gh` c'è ed è collegato) o da github.com.
8. Prima del primo `push` chiedi ancora conferma, ricordandogli in una riga cosa parte. Poi `git push -u origin HEAD`. Alla fine spiegagli come fare i backup successivi e come usare il vault su un altro computer.
