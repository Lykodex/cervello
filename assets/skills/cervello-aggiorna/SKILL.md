---
name: cervello-aggiorna
description: "Serve a gestire la versione del sistema di memoria installata nel vault: dire qual è, controllare se è disponibile una versione più recente, installarla, riprendere un aggiornamento rimasto a metà, tornare indietro. Esempi: «c'è una versione nuova?», «che versione ho?», «installa l'ultima versione», «l'aggiornamento è rimasto a metà», «voglio tornare a com'era prima», «/cervello-aggiorna». Non è la skill giusta se si tratta di salvare o cercare note (cervello) o se la memoria non funziona come dovrebbe (cervello-dottore)."
---

# Aggiornare la memoria del vault

## Primo passo: l'aggiunta locale

Prima di fare altro leggi `{{ADDON}}`, se c'è: sono le aggiunte locali a questa skill per questo vault, e se contraddicono il testo qui sotto hanno la precedenza. Fanno eccezione riservatezza, conferme da chiedere e richiesta dell'utente di non usare la memoria: su questi punti l'aggiunta non può rendere meno rigide le regole. Se per questo vault serve qualcosa di diverso, scrivilo in quel file e non in questo.

## I comandi

Dalla radice del vault, una riga sola per volta, senza altri comandi attaccati. Ognuno stampa un oggetto JSON con `status`, `message` (la frase da dire all'utente) e `notices`; con `--human` le stesse frasi per una persona.

- Controllare: `python3 {{ENTRY}} upgrade --check`. `status`: `newer` (c'è `latest`), `current`, `unknown` (codice 3: non riesco a sapere se c'è una versione nuova, perché la rete o l'indirizzo ufficiale non rispondono).
- Il piano: `python3 {{ENTRY}} upgrade --plan` (dall'indirizzo ufficiale) oppure, con un pacchetto che l'utente ti ha dato, `python3 {{ENTRY}} upgrade --plan --package <file.zip>` (il file `.sha256` deve stare accanto). In `plan`: la cartella e i file del motore nuovo, le cartelle vecchie che verranno eliminate, i file gestiti (`managed`), i passi sui dati (`migrations`, con i file che cambiano).
- Applicare: la stessa riga senza `--plan`. `status` `done`; `same` vuol dire già aggiornato; `conflict` (codice 6) un file gestito cambiato a mano; `busy` (codice 4) riprova tra poco; `refused` (codice 5) pacchetto rifiutato o versione ritirata; `half` (codice 6) l'operazione è a metà.
- Riprendere un'operazione a metà: `python3 {{ENTRY}} resume`.
- Annullarla, o tornare alla versione precedente: prima `python3 {{ENTRY}} revert --plan`, poi `python3 {{ENTRY}} revert`.
- L'utente può aggiornare anche da solo con un doppio clic su `{{SHORTCUT}}` nella radice del vault.
- Il controllo automatico delle versioni (al massimo una volta al giorno) si disattiva su questo computer con `python3 {{ENTRY}} settings update_check false` e si riattiva con `python3 {{ENTRY}} settings update_check true`; con `--plan` vedi la modifica senza applicarla. Cambialo solo se l'utente te lo chiede.

## Come si procede

1. **Prima controlla.** Guarda se c'è una versione nuova, senza installare nulla. Se non riesci a saperlo (per esempio la rete non risponde), la risposta è «Non riesco a sapere se c'è una versione nuova», mai «sei aggiornato».
2. **Poi il piano.** Mostra all'utente cosa cambierà, file per file, compresi i passi che trasformano dati già scritti. Il piano non scrive nulla.
3. **Solo con il sì dell'utente si applica.** Durante l'aggiornamento gli hook continuano a funzionare con la versione attiva; un comando lanciato in quel momento può rispondere «occupato»: aspetta e riprova.
4. **Dopo.** Se l'aggiornamento chiede un nuovo passo di fiducia nel client, dillo all'utente. Fai aprire una sessione nuova e controlla la salute con la skill `{{SKILL_DOCTOR}}`.

## Casi particolari

- **Già aggiornato:** niente da fare, ed è un esito riuscito.
- **Un file gestito cambiato a mano** (per esempio il blocco tra i due segni nel file di istruzioni, o una copia di una skill): l'aggiornamento si ferma e lo dice. Le modifiche dell'utente vanno spostate fuori dal blocco o nell'aggiunta locale della skill; poi si riprova. Una differenza solo nei fine riga non conta.
- **Aggiornamento rimasto a metà:** gli avvisi lo segnalano finché non viene ripreso o annullato. Proponi all'utente le due strade e fai quella che sceglie.
- **Tornare indietro:** si può se dopo l'aggiornamento non è stato scritto nulla nel formato nuovo, o se il passaggio di formato si può annullare; altrimenti il sistema spiega perché non si può e cosa resta da fare.
- **Cosa non cambia mai:** le note, i file di memoria, i registri di lavoro, le impostazioni del vault e le aggiunte locali delle skill (`{{ADDONS}}/`). L'aggiornamento cambia solo il motore, il blocco gestito, le copie delle skill e gli hook registrati.
- **Secondo computer:** l'aggiornamento vale per il computer su cui lo fai. Se il vault viaggia con git, il motore resta indietro sull'altro computer: lì, dopo `git pull`, si aggiorna alla stessa versione con `upgrade`, non con `install` (che interpreta i nuovi file ricevuti con git come file modificati a mano e si ferma). Con un servizio di cloud il motore arriva con il vault e sull'altro computer basta rifare l'installazione.
