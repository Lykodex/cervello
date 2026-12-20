# Cervello con Antigravity

**Stato: supportato.** Provato su macOS con l'app Antigravity e con il suo strumento da riga di comando (dicembre 2026).

[← Torna al README](../README.md)

## Cosa installa

- Gli hook in `.agents/hooks.json`. È un file di questo computer: contiene il percorso del Python registrato.
- Le skill `cervello`, `cervello-dottore` e `cervello-aggiorna` in `.agents/skills/`.
- Il blocco di istruzioni in `AGENTS.md`.

L'installazione collega sempre anche Claude Code e Codex, così la memoria c'è anche se un giorno apri il vault con uno di loro. Se vuoi solo Antigravity, installa con `--client antigravity`.

## La fiducia nella cartella

Apri la cartella del vault in Antigravity e, se te lo chiede, conferma che ti fidi della cartella. Poi apri una nuova conversazione nella stessa cartella.

## Come vedere se funziona

- In Antigravity la memoria arriva **insieme al tuo primo messaggio**, non prima: una conversazione nuova parte solo quando scrivi. Per una prova veloce chiedi all'agente che cosa sa di te.
- Dalla cartella del vault, `python3 cervello.py health`: la riga di Antigravity deve dire «ultimo evento ricevuto il …». Ogni client collegato ha la sua riga. Se un altro client ha già lavorato nel vault, quello che non hai mai usato dice solo «nessun evento finora», ed è normale; se nessun client ha ancora lavorato, il rapporto dice che non sa ancora se gli hook partono.

## Durante la conversazione

- Le note che riguardano il messaggio arrivano una volta sola per ogni tuo messaggio, alla prima chiamata al modello.
- In Antigravity tutto ciò che il sistema aggiunge resta nella cronologia della conversazione. Per questo il sistema aggiunge solo ciò che è nuovo: se ripeti una domanda, le stesse note non arrivano una seconda volta. Qui questo controllo non si può disattivare.
- La riga «Chiave di sessione: …» arriva all'apertura e nei messaggi a cui il sistema aggiunge qualcosa.
- Il promemoria di salvataggio arriva solo quando la conversazione è davvero ferma.

## I permessi

Al primo salvataggio Antigravity ti chiede il permesso di eseguire il comando: consenti solo i comandi che iniziano con `python3 cervello.py`, non tutti i comandi. Se nelle tue impostazioni c'è una regola che blocca tutti i comandi, il salvataggio (e ogni altro comando del sistema) non parte finché non la cambi tu. Il sistema non tocca le impostazioni dei permessi.

## Compattazione

Antigravity non rilancia l'apertura dopo una compattazione (`/compact`), e dopo la compattazione il modello sa solo quello che ha messo nel suo riassunto. Per questo il sistema legge il registro della conversazione e, **al primo messaggio dopo la compattazione**, ripropone l'apertura per intero, una volta sola; ai messaggi successivi no. A una seconda compattazione la ripropone di nuovo, una volta. Se il registro della conversazione non si legge, non succede niente e non ci sono errori: in quel caso il blocco di istruzioni dice all'agente di leggere da solo i file di memoria.

## Limiti noti

- **Prima del primo messaggio** l'agente non sa ancora niente: la memoria arriva con quel messaggio.
- **Conversazioni riprese.** Tornando a una conversazione vecchia l'apertura non arriva di nuovo: resta quella di allora. Se nel frattempo hai cambiato `Memoria/Core.md` o le regole, l'agente vede la versione vecchia finché non apri una conversazione nuova.
- **Sottoagenti.** Un sottoagente non riceve niente dal sistema e non deve scrivere nel vault. Riceve però il file di istruzioni, quindi anche il blocco di istruzioni.
- **Registro della conversazione.** Il formato del registro che il sistema legge dopo la compattazione non è documentato e potrebbe cambiare con una versione di Antigravity: in quel caso l'apertura non tornerebbe da sola dopo la compattazione (senza errori).
- **Limite di spazio.** Ogni blocco aggiunto può arrivare a circa 48 KiB; le uscite del sistema sono molto più piccole.
