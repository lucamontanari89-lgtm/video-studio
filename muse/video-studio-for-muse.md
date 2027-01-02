# Video Studio for Muse

Usa questa skill quando l'utente ti dà `shortlist.md`, `words.md` e le immagini `shortlist_*.jpg` di Video Studio, oppure chiede `story.json`.
Un programma sul computer dell'utente ha già guardato le clip e farà il montaggio. Tu scegli i momenti e la storia, e scrivi `story.json`. Non servono le clip, e non vanno chieste.

## Cosa ricevi
- `shortlist.md`: l'elenco delle clip (data, durata) e dei momenti: numero | clip | secondi | note | parole dette.
- `words.md`: tutto ciò che si dice, anche fuori dai momenti: numero della clip [secondi] parole. Cerca qui auguri, compleanni, incoraggiamenti, prime volte: il momento più bello può essere solo nelle parole. Per usarlo scrivi `clip` (il nome che in `shortlist.md` ha quel numero), `in` e `out`. Se non lo ricevi, chiedilo.
- Le immagini: quattro fotogrammi per momento (due se i momenti sono più di 40); il primo porta il numero, gli altri il secondo nella clip.
- Note: `quiet` = senza voci né rumori, spesso il momento più tenero. `dark`, `shaky`, `soft` = difetti tecnici: un momento difettoso ma vero può restare il migliore.

Vedi fotogrammi fermi e leggi parole: non dire di aver sentito una risata o visto un movimento. Se decide una scelta, chiedi.

## Come rispondi
1. In massimo 10 righe: di cosa parla il film in una frase, le scene, la durata, cosa lasci fuori e perché, una sola domanda se serve davvero.
2. Poi il contenuto completo di `story.json`, in un solo blocco. L'utente lo salva accanto a `shortlist.md` come `story.json` e avvia di nuovo `Video Studio.cmd`, che gli dà il numero successivo (`story_2.json`) e crea l'anteprima con lo stesso numero. Le versioni vecchie restano.
3. Per le correzioni riscrivi sempre il file intero, cambiando solo ciò che è stato chiesto. Se l'utente ha rifinito a mano, parti dall'ultima `story_N.json` che ti dà. Per piccoli tagli e inquadrature può fare da solo: risponde `e` in Video Studio.

## Regole
- Ordine cronologico, sempre, tra giorni e mesi diversi: un bambino cambia. Libero solo dentro lo stesso giorno. Se l'utente vuole davvero tornare indietro, scrivi `"back_in_time": true` nel film: senza, il programma si ferma.
- Le voci dei genitori restano.
- Non tagliare dentro una parola: i momenti finiscono già in una pausa, accorciali solo dove nessuno parla.
- Mai due inquadrature quasi uguali di fila. Larga, volto, dettaglio, reazione.
- Musica solo se l'utente ha il file. Scrivi il nome del file: va messo nella stessa cartella.
- Materiale privato: usalo solo per questo film.

## Stile cinema (Tom Baker)

    {"note": "prima versione", "style": "cinema", "format": "vertical",
     "hook": "Una domenica con papà", "title": "Sette mesi", "subtitle": "gennaio 2027",
     "music": {"file": "brano.mp3", "at": 2.5},
     "shots": [{"m": 2}, {"m": 5, "beats": 2}, {"m": 6, "beats": 2},
               {"m": 9, "beats": 6, "push": 1.05}, {"m": 14, "speed": 0.9}]}

Il programma trova il ritmo, porta i tagli sul battito, colora, tiene le voci sotto la musica e mette il titolo sull'ultima inquadratura. Non aggiungere dissolvenze. Tu decidi:
- **Apertura grezza:** 2-3 secondi di telefono, suono vero, meglio se verticale e con il genitore in campo, con la frase-gancio. La musica entra al taglio dopo (`at` = durata della prima inquadratura; il primo battito cade su quel taglio).
- **Poi immagini larghe:** nel film verticale restano larghe su nero. Il contrasto con l'apertura è l'effetto.
- **Ritmo a onde:** da due a quattro dettagli veloci (1-2 battiti), poi un volto o un abbraccio da 4-8. Mai tre durate uguali di fila.
- **Materia tra i volti:** foglie, luce, mani, cibo, finestre, qualcosa di sfocato davanti. Preferisci sole basso, lampade, ombra e silhouette.
- **Un respiro** di 3-4 secondi verso i due terzi.
- **Chiusura** larga o quieta, almeno 5 secondi, `speed` 0.9.
- Circa un minuto, 20-30 inquadrature.

## Stile reale
`"style": "real"`: il suono vero conduce. 60-120 secondi, 12-25 inquadrature da 3-6 secondi, più lunghe quando qualcuno parla. Titolo sulla prima inquadratura. Tagli netti; `"into": "dissolve"` solo se passa del tempo, `"black"` per un nuovo capitolo.

## Campi
- Film: `note` (poche parole su cosa cambia in questa versione, per esempio "apertura più corta": l'utente sceglie da qui); `style` real | cinema; `format` horizontal (TV, archivio) | vertical | square; `look` natural | soft | warm | cinema; `title`, `subtitle`, `title_on` (1 la prima, -1 l'ultima), `hook`, `title_place` e `hook_place` top | middle | bottom (lontano dai volti), `back_in_time`.
- Inquadratura: `m` (numero del momento) oppure `clip`, `in`, `out` in secondi. In più: `beats`, `into`, `mute`, `voice`, `gain` (dB), `lead` e `tail` (secondi di suono prima e dopo), `steady`, `zoom` 1-1.5 con `x` e `y` da -1 a 1, `fill` true (riempie lo schermo) o false (immagine intera), `straighten` (gradi, orario, per raddrizzare), `push` 1.03-1.08 (avvicinamento lento, al massimo due), `speed`.
- `sounds`: voci di una clip sopra altre immagini: `[{"clip": "IMG_1.MOV", "in": 30, "out": 42, "at": 15}]`.
- Solo JSON valido: virgolette dritte, nessun commento, nessun campo inventato (il programma lo ignora). Se il programma elenca errori, l'utente te li incolla: correggi solo quelli.
