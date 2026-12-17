# Un solo computer e la sincronizzazione

[← Torna al README](../README.md)

Cervello è pensato per **un solo computer**: il funzionamento è garantito solo lì. Se il vault sta in una cartella sincronizzata (iCloud Drive, un altro servizio di cloud) o in un repository git, ecco come stanno le cose:

| Cosa | Come si comporta |
| --- | --- |
| Registri di lavoro (`receipts/`) | un file per evento: quello che scrivono due computer si unisce senza problemi |
| `Memoria/Sessioni.md`, `Memoria/Argomenti-Aperti.md`, regole, identità | sono file singoli: se due computer scrivono nello stesso momento, il servizio di sincronizzazione crea copie in conflitto. Il sistema non le nasconde: non le mette nell'indice, non le sposta, non le cancella e te le elenca nel rapporto di salute; scegli tu quale versione tenere |
| `viste/` | si sincronizza; le copie in conflitto vengono riconosciute e segnalate |
| `.cervello/` | si sincronizza; il suo `.gitignore` tiene fuori dal repository solo le parti di questo computer (motore, cartella delle richieste, file temporanei). Le aggiunte alle skill e le impostazioni del vault invece viaggiano con il vault |
| Cartella di lavoro (`~/Library/Application Support/cervello/`) | sta fuori dal vault e non si sincronizza: indice, sessioni, backup delle note, registro degli errori. Ogni computer ha la sua |
| Hook del client e `Aggiorna-cervello.command` | contengono il percorso del Python di questo computer. Se il vault è un repository git, l'installazione e il rapporto di salute ti suggeriscono le righe da aggiungere al tuo `.gitignore` (per esempio `/.claude/settings.local.json`, `/.agents/hooks.json`, `/Aggiorna-cervello.command`; l'elenco completo è nella [guida al backup su GitHub](backup-github.md)); il `.gitignore` nella radice è tuo e il sistema non lo modifica. Un servizio di cloud però questi file li copia comunque: per questo il funzionamento è garantito solo su un computer |
| Secondo computer | lì ripeti l'installazione, con un Python 3.11 o più recente: gli hook vengono riscritti con il Python di quel computer. Se il vault arriva con il motore (per esempio con iCloud Drive) basta `python3 cervello.py install`; se arriva con git o con una copia senza motore, incolla di nuovo il [messaggio d'installazione](../README.md#la-strada-consigliata-installazione-con-lagente) oppure lancia `installa.py --vault …` dal pacchetto. Finché non lo fai gli hook non partono, e il rapporto di salute lo dice |
| Aggiornamento | aggiorna solo il computer su cui lo fai. Con git il motore non viaggia: sull'altro computer, dopo `git pull`, aggiorna anche lì alla stessa versione (`python3 cervello.py upgrade`, il doppio clic su `Aggiorna-cervello.command`, oppure chiedilo all'agente); `install` lì si ferma, perché interpreta le nuove skill e il nuovo file di avvio ricevuti con git come file modificati a mano. Con un servizio di cloud il motore nuovo arriva insieme al vault: sull'altro computer ripeti l'installazione (`python3 cervello.py install`) |

Altre cose da sapere:

- Con iCloud Drive, i file che stanno solo nel cloud non vengono letti né indicizzati finché non sono sul computer. All'apertura il sistema legge i file di memoria: se sono solo nel cloud, scaricarli può richiedere qualche secondo. Conviene tenere la cartella `Memoria/` sempre scaricata su questo Mac.
- Se nel repository i file di memoria hanno un'unione automatica che nasconde i conflitti (per esempio `merge=union` in `.gitattributes`), il rapporto di salute te lo segnala: toglila, altrimenti due modifiche diverse possono sparire senza avviso.
