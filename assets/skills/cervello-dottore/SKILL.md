---
name: cervello-dottore
description: "Verifica lo stato di salute della memoria e spiega all'utente, voce per voce, come leggere il rapporto e cosa fare. Esempi: «la memoria funziona?», «perché non ricordi più niente?», «ti è sfuggito quello che ti avevo detto», «fai un controllo», «c'è qualcosa che non va?», «/cervello-dottore». Usala anche senza che l'utente lo chieda, quando il contesto di apertura contiene righe «Avviso: …» o rimanda al rapporto di salute. Non usarla per cercare o salvare note (cervello), né per aggiornare o tornare a una versione precedente (cervello-aggiorna)."
---

# Salute della memoria

## Primo passo: l'aggiunta locale

Prima di fare altro leggi `{{ADDON}}`, se c'è. È l'aggiunta locale di questa skill per questo vault, e se le istruzioni sono diverse da quelle qui sotto, segui quelle dell'aggiunta. Non può però rendere meno rigide le regole su riservatezza, conferme e richiesta dell'utente di non usare la memoria. Quello che vuoi cambiare per questo vault lo scrivi in quel file, non in questo.

## Da dove vengono le informazioni

- Il rapporto di salute: dalla radice del vault lancia `python3 {{ENTRY}} health --json` (una riga sola, senza altri comandi attaccati). Il comando restituisce un oggetto JSON: `status` (`ok`, `warning`, `unknown`, `problem`) e `items`, già in ordine di importanza; ogni voce ha `level`, `message` (la frase da dire all'utente) e `data`. Il codice di uscita è 3 quando c'è almeno un problema. Senza `--json` le stesse righe sono scritte per una persona.
- Se il comando risponde che il Python registrato non esiste più, il sistema va reinstallato su questo computer: `python3 {{ENTRY}} install` con un Python 3.11 o più recente (per esempio `python3.12 {{ENTRY}} install`).

- Gli avvisi del contesto di apertura: una riga «Avviso: …» per problema, al massimo cinque; se sono di più, una riga dice quanti altri ce ne sono.
- Il rapporto di salute del sistema, quando l'utente lo incolla o lo lancia. La riga più importante è la prima.
- Una regola che vale sempre: se un controllo non ha potuto verificare qualcosa, lo dice («non so ancora…», «non si possono ancora verificare», stato `unknown`) e non dice «a posto». Non trasformare un «non so» in un via libera. Vale anche per la riga «Il controllo «…» non è andato a buon fine»: quel punto resta sconosciuto, gli altri valgono.
- Il rapporto si limita a leggere: non aggiorna l'indice, non chiude sessioni, non scrive niente. Nel testo per l'utente le liste lunghe finiscono con «…»; nel JSON (`data`) ci sono tutti i nomi.

## Cosa significa e cosa fare

Racconta all'utente in poche righe cosa non va, in ordine di gravità, e proponi un passo per volta. Non cancellare nulla per «sistemare»: il rapporto non corregge niente, e nemmeno tu senza il sì dell'utente.

- **Aggiornamento o installazione a metà.** Viene prima di tutto. Il lavoro continua con la versione attiva; l'aggiornamento va ripreso o annullato con la skill `{{SKILL_UPGRADE}}`. Se insieme manca anche il Python registrato, prima si riprende o si annulla (`resume` e `revert` funzionano con un altro Python abbastanza recente e lo dicono), poi si reinstalla.
- **Hook: nessun evento registrato («non so ancora se gli hook partono»).** Gli hook non hanno ancora girato in questo vault, oppure non partono. Fai aprire all'utente una sessione nuova in questa cartella e ricontrolla. Se il rapporto dice che il Python registrato non esiste più, l'installazione va rifatta su questo computer.
- **Un client «senza eventi finora», mentre un altro li ha.** L'installazione collega sempre tutti e tre i client, quindi è normale che uno non sia mai stato usato in questo vault: solo un'informazione. Lo stesso vale per gli hook di Codex non autorizzati, finché Codex non viene usato qui: se l'utente comincia a usarlo, li autorizza alla prima apertura.
- **Errori recenti degli hook.** Sono registrati senza il testo dei messaggi: nel JSON ci sono solo momento, evento, azione e tipo di errore. Se si ripetono, segnalali.
- **Messaggi di provenienza incerta.** Messaggi che il sistema ha trattato come scritti dall'utente senza poterlo sapere (per esempio dettati a voce): solo un'informazione.
- **Lavori saltati perché il vault era occupato.** Un hook non ha aspettato il blocco del vault e ha lasciato quel lavoro alla volta dopo. Se capita spesso, qualcosa tiene il vault bloccato a lungo (per esempio un comando rimasto appeso).
- **Uscite accorciate o tagliate per stare nel limite del client.** Il contesto non ci stava: «ricostruite più corte» è normale amministrazione; «tagliate» vuol dire che una parte non è arrivata al modello. Proponi di accorciare i file di memoria più lunghi.
- **File di memoria vicini o sopra il limite.** `Memoria/Core.md` e `Memoria/Regole.md`: proponi all'utente di accorciarli (unire o stringere regole, togliere ripetizioni), mai di cancellare regole da solo. `{{SESSIONS}}` e `Memoria/Argomenti-Aperti.md`: `python3 {{ENTRY}} archive --preview`, poi `archive`.
- **Quanto di ogni file entra all'apertura.** Il calcolo è lo stesso dell'apertura vera, per ognuna delle due uscite. Se una parte non entra intera, la parte mancante si trova con `find` o aprendo il file.
- **`Memoria/Diario.md`, `Memoria/Decisioni.md`, lezioni candidate: dimensione.** Non hanno un limite e crescono: solo un'informazione. Se diventano molto lunghi, proponi all'utente di sfoltirli.
- **Regole senza dettaglio (o dettagli senza regola).** I due file usano lo stesso nome per la stessa regola: proponi di aggiungere la parte mancante o di correggere il nome, con `note read` e `note edit` sui due file.
- **Indice di ricerca: data dell'ultimo aggiornamento.** Se manca o non è arrivato in fondo, i controlli sulle note sono sconosciuti o incompleti: si rifà da solo alla prossima sessione, oppure con `python3 {{ENTRY}} reindex`.
- **Note illeggibili, note considerate private per un campo di visibilità che non si legge, proprietà scritte male, identificativi doppi.** Indica i file all'utente: deve sistemarli lui (codifica, proprietà della nota). Una nota considerata privata non compare in nessuna ricerca finché il campo non è chiaro; una nota con proprietà scritte male resta nella ricerca, senza quei campi.
- **Cartelle sensibili non lette.** Il nome della cartella contiene una parola dell'elenco sensibile, quindi il sistema non la legge. Se l'utente vuole che venga letta, si toglie la parola dall'elenco: `python3 {{ENTRY}} settings sensitive_folders_remove '["parola"]'`. Il valore sostituisce quello di prima, quindi metti nell'elenco anche le parole già tolte; mostra prima la modifica con `--plan` e applicala solo con il sì dell'utente.
- **File nel cloud non scaricati.** Non vengono letti finché non sono sul computer.
- **Copie in conflitto della sincronizzazione.** Non entrano nell'indice e non vengono toccate: l'utente sceglie quale versione tenere.
- **Registri di lavoro mancanti** (sessioni con modifiche e senza registro) **e lezioni candidate aperte.** Se il lavoro è recente proponi un salvataggio con `save`; le lezioni aperte si chiudono trasformandole in note di conoscenza e citandole nel registro successivo.
- **Sessioni rimaste aperte senza segni di vita.** Il client si è chiuso senza avvisare e da allora non si è aperta una sessione: verranno chiuse alla prossima apertura, che segnalerà anche il lavoro rimasto senza registro. Non serve fare altro.
- **Giorni dall'ultima modifica a una nota di conoscenza.** Solo un'informazione: se è passato molto tempo e nel frattempo si è lavorato parecchio, forse qualche conoscenza non è stata scritta.
- **File di salvataggio rimasti in `{{INBOX}}/`.** Sono salvataggi non andati a buon fine: aprili, e se il contenuto serve ancora rilancia `save --file` con quel file (non scrive nulla due volte); altrimenti l'utente può cancellarli.
- **Backup.** Numero ed età: solo un'informazione.
- **Controllo delle contraddizioni: giorni dall'ultimo, oppure «mai».** Solo un'informazione: quel controllo è costoso e parte solo quando l'utente lo chiede.
- **Nessuna copia del vault conosciuta** (niente controllo di versione, nessuna cartella sincronizzata riconosciuta). È una riga informativa, non cambia lo stato del rapporto: di' all'utente che il vault potrebbe non avere un'altra copia e che conviene farne una.
- **Unione automatica che nasconde i conflitti** (per esempio `merge=union`) sui file di memoria in un vault sotto controllo di versione: suggerisci di toglierla, altrimenti due modifiche diverse possono sparire senza avviso.
