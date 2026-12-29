## Novità di Calamo PDF Studio 1.7.4

**Controllo completo da utente: grafica e funzioni.** Ogni schermata, finestra, menu e strumento provato con il mouse e la tastiera, a più dimensioni della finestra e con i due temi. Corretti:

- **Tabelle**: aggiungere o togliere una riga spostava il testo della tabella sotto ma non i suoi bordi. Ora si sposta solo il testo fino al primo disegno o immagine, e se non c'è spazio Calamo lo dice. Si aggiungono e si tolgono righe anche nelle tabelle con i totali in celle unite, come le fatture. Chiudere la finestra con celle modificate ma non applicate ora chiede prima di perderle.
- **Moduli**: passando da un campo all'altro con Tab il cursore spariva e quello che scrivevi andava perso.
- **Moduli, come si vedono**: nei campi compilati i nomi con lettere polacche, rumene, ceche (Ł, ș, ż) erano invisibili; negli elenchi non si vedeva la voce scelta; in alcuni programmi la spunta di una casella diventava un “3”; un campo appena disegnato ora resta scelto, pronto da rinominare. In PDF/A il testo dei campi usciva doppio e i loro caratteri non erano nel file.
- **Annulla**: annullando in fretta una pagina appena aggiunta non compare più un messaggio tecnico in inglese; un'operazione fallita lasciava un passo che non annullava niente. Dopo annulla e ripeti si aggiornano anche commenti, segnalibri, ricerca, confronto e dati sensibili trovati.
- **Schede**: tornando a un documento si riparte dalla pagina e dallo zoom di prima; l'avviso di un documento non resta più sopra un altro; *Adatta alla larghezza* (Ctrl+0) tiene la pagina che stai leggendo.
- **Finestre e tastiera**: Esc chiude sempre la finestra o il menu aperto, Invio conferma, Tab resta nella finestra e le scorciatoie non agiscono più sul documento sotto. Nuovo documento con Ctrl+N. La password di un PDF non si vede più mentre la scrivi.
- **File**: aggiungendo più PDF a *Unisci* o a *Elabora più file*, uno illeggibile non ferma gli altri; il totale delle pagine da unire tiene conto degli intervalli scritti; trascinando più PDF sulla finestra si aprono tutti; un PDF danneggiato viene segnalato quando si apre; un file che non è un certificato non viene più accettato come tale; un'immagine rinominata .pdf viene rifiutata subito invece di dare errori a ogni modifica; un collegamento a un indirizzo impossibile viene rifiutato.
- **Grafica**: menu di stampa e delle calligrafie tagliati dal bordo della finestra, barra degli strumenti troppo larga, pannelli e pulsanti troncati nella finestra piccola, riquadro delle opzioni che copriva la pagina, testi poco leggibili nei due temi, pulsanti senza nome, icone delle forme.
- **Oggetti**: anche una linea sola si sposta con il mouse; un clic su un testo o un disegno lo sceglie, così si può allineare; cambiando strumento o cliccando nel vuoto la scelta si toglie. Le numerazioni possono partire da 0. Cliccando un testo scritto di traverso Calamo spiega come modificarlo.
- **Converti in PDF** (senza Office installato): le tabelle con molte colonne non perdono più quelle di destra; da Word arrivano anche immagini, testo dei collegamenti e campi, e le celle unite non si ripetono; da Excel ore, percentuali e valute sono scritte come nel foglio; i file di testo e CSV di Blocco note ed Excel tengono gli accenti; le immagini trasparenti non diventano nere e quelle quadrate non vengono più stirate; si aprono le pagine salvate in un solo file (.mht) e gli indirizzi web con lettere accentate. Da Word restano i numeri degli elenchi (prima erano tutti puntini), intestazione, piè di pagina, note, interruzioni di pagina, colori e dimensioni; un documento fatto con LibreOffice non viene più rifiutato come danneggiato. Le righe e le colonne nascoste di Excel restano nascoste. Una pagina web con una tabella più alta di un foglio, tabelle una dentro l'altra o righe più larghe del foglio perdeva del testo, e una che comincia con un'interruzione di pagina bloccava la conversione. I collegamenti di pagine web e file di Word restano cliccabili; al posto di un'immagine che manca c'è la sua descrizione. I file Markdown hanno tabelle, elenchi, corsivi, codice e citazioni (prima si vedevano i segni); quelli di testo tengono le tabulazioni e le interruzioni di pagina, e le celle le loro righe. Un CSV con il punto e virgola resta diviso in colonne anche se è installato Office o LibreOffice (prima finiva tutto in una colonna), e di un file di Office protetto da password Calamo dice che ha una password (prima: “è danneggiato”).
- **Modificare il testo**: cambiando una parola di un PDF fatto con LibreOffice, Word o un browser la riga intera prendeva un altro carattere e perdeva il corsivo: ora resta quello del documento. I paragrafi giustificati, centrati o allineati a destra si modificano tutti interi e restano come sono, anche quando li sposti; dopo una modifica il paragrafo non si divide più in pezzi. Le voci di un elenco e le righe di un indirizzo restano ognuna sulla sua riga; mittente, destinatario e numero di una fattura si scelgono e si spostano uno per uno (prima a volte erano un blocco solo). Le sottolineature e i collegamenti seguono le parole: prima la linea restava dov'era e il collegamento spariva. Nelle tabelle i numeri allineati a destra ci restano, e si aggiunge una riga anche sotto un'intestazione di celle unite. *Segnalibri dai titoli* segue l'ordine della pagina.
- **PDF stampati da Chrome ed Edge** (versioni recenti): il testo cambiato o aggiunto, i numeri di pagina e la filigrana finivano minuscoli e capovolti in un angolo del foglio. Ora stanno al loro posto.
- **Spostare e ridimensionare il testo**: le scritte in arabo, ebraico, cinese, i simboli e i caratteri che Calamo non può riscrivere ora si spostano così come sono disegnati (prima diventavano illeggibili). Dove il testo non si può modificare, Calamo spiega perché.
- **Esporta come pagina web e PowerPoint**: la pagina web è uguale al PDF (margini, colonne, disegni, collegamenti; prima era solo testo attaccato al bordo), le pagine ritagliate non perdono il testo, i campi compilati non escono doppi, le scritte in verticale restano in verticale.
- **Esporta in Word**: ogni voce di un elenco e ogni riga di un indirizzo resta sulla sua riga, le pagine orizzontali restano orizzontali, arrivano anche i loghi disegnati. Restano anche l'allineamento e i margini, sottolineato, barrato, evidenziato, apici e pedici, le righe sotto i titoli; le tabelle hanno le colonne larghe come nel PDF, le celle unite e i colori, e due tabelle vicine non diventano una; una pagina a due colonne si legge una colonna dopo l'altra, e un'etichetta piccola viene prima del suo valore scritto più grande (prima a volte si scambiavano). Nell'intestazione di una fattura o di una lettera mittente, destinatario, numero e data non si mescolano più, le etichette restano sulla riga dei loro valori, i titoli nella seconda colonna non finiscono a metà pagina e i punti degli elenchi delle pagine stampate dal browser non spariscono. Fra due pagine piene non compare più una pagina vuota, una copertina non decide i margini delle pagine dopo, e in una cella nome, via e città restano su righe diverse (anche in Excel). Lo stesso ordine vale per *Esporta il testo*, dove ogni riga di una tabella sta su una riga.
- **Esporta in Word, documenti di più pagine**: le intestazioni e i piè di pagina ripetuti diventano quelli veri di Word, con il numero di pagina che conta da solo (prima finivano nel testo e potevano aggiungere pagine vuote); restano il rientro della prima riga, il testo giustificato, il colore delle linee delle tabelle, gli spazi grandi di una copertina e i puntini di un indice; una frase che passa da una colonna alla successiva resta una frase.
- **Esporta in Word, presentazioni**: un grafico resta intero con i suoi numeri intorno, le forme con l'ombra non diventano macchie nere, le figure affiancate restano affiancate e gli elenchi puntati sono allineati.
- **Giornali e volantini**: la grande lettera iniziale di un articolo torna nella sua parola, un titolo con gli spazi larghi non mescola più le colonne, e le parole che un browser spezza a fine riga (“co‐stato”) tornano intere in Word, nella lettura ad alta voce e quando modifichi il testo.
- **Moduli e schede in Word**: le caselle vuote da spuntare ci sono anche in Word, un disegno con la didascalia attaccata non sparisce, due elenchi affiancati si leggono uno dopo l'altro e un titolo in mezzo alla pagina resta in mezzo.
- **Riconosci i campi**: riconosce anche le caselle con gli angoli tondi e i cerchi, dà a una casella in una tabella il nome della sua riga e a una riga per la firma quello scritto sopra; non prende più per campi i puntini di un indice, le righe di una tabella, le forme e le linee che dividono la pagina.
- **Segnalibri dai titoli**: un titolo su due righe è un segnalibro solo, e titoli uguali stanno allo stesso livello.
- **Modificare e tradurre articoli ed elenchi**: un testo accanto alla grande lettera iniziale non le finisce più sopra; una voce di elenco cambiata resta allineata e non lascia il suo numero alla voce dopo; un titolo e la riga più piccola sotto restano due righe. Si può aggiungere una riga a una tabella anche se sotto ci sono parole sottolineate o evidenziate.
- **Apici**: m², gli esponenti e i numeri delle note restano in alto quando modifichi, traduci o cambi una cella (prima scendevano sulla riga).
- **Menu, orari, articoli e cedolini**: la nota in corsivo sotto un piatto si modifica da sola e in Word resta sotto il suo piatto; in una cella il nome piccolo e il suo valore restano su due righe, ognuno dalla sua parte; un grafico con i suoi numeri è un'immagine sola; traducendo una tabella con celle unite non sparisce più nessuna cella.
- **Punto e virgola**: nel testo riscritto con i caratteri di Windows si copia e si trova come punto e virgola (prima diventava un segno greco uguale alla vista).
- **Word: ciò che sta di fianco resta di fianco**. La colonna laterale di un curriculum, il grafico con la sua tabella, il mittente e il destinatario, le schede di un catalogo non finiscono più una sotto l'altra; i riquadri colorati o bordati ci sono, con il loro sfondo. Restano anche le immagini sfumate, le barre delle competenze, le caselle da spuntare dentro le tabelle e le righe da riempire dei moduli; le scritte bianche sulle foto si leggono.
- **Cataloghi e bollette**: il testo copiato o letto ad alta voce segue una scheda dopo l'altra; un nome al centro resta al centro quando lo riscrivi o lo traduci, e il titolo di una colonna di numeri resta allineato a destra; tra i segnalibri proposti non ci sono più righe di tabelle e indirizzi, tra i campi trovati non c'è più la base dei grafici.
- **Attestati, manuali, schede e compiti in classe in Word**: ci sono la cornice intorno alla pagina (anche doppia), le righe per firmare con sotto il nome di chi firma, le tabelle con una riga colorata e una no (prima erano tabelle staccate con bordi neri), le righe di codice una per una, le righe su cui scrivere alla giusta distanza, il riquadro del voto, la barra colorata a lato di un avviso e i disegni ripetuti come motivo. Un titolo con le lettere distanziate non perde più i pezzi («ATTES TATO») e le righe centrate andate a capo a mano restano tali.
- **Un disegno vicino a un avviso colorato** non è più preso per una tabella vuota, e tiene il suo sfondo.
- **Biglietti, etichette e annunci in Word**: il codice quadrato o il disegno dentro un riquadro con del testo non si perde più; le barre spesse restano spesse; un'immagine larga quanto il foglio non si rimpicciolisce; due testi vicini divisi da una linea restano due.
- **Elenchi, lettere e capitolati**: cambiando o traducendo una voce di elenco su più righe, il testo resta alla sua distanza dal pallino; i paragrafi con la prima riga rientrata restano interi e allineati a sinistra; le righe corte mandate a capo a mano restano separate; le tabelle con righe a strisce non prendono più una riga vuota in fondo.
- **Tabelle in Word con le loro linee**: solo sotto le righe, più spesse sopra i totali o nessuna, come nella pagina, e con lo sfondo in tutta la cella; nelle tabelle a strisce la prima riga bianca sotto l'intestazione non resta più fuori e "Totali" non si divide in due celle.
- **Moduli compilati a mano in Word**: "Il sottoscritto Rocco Rossi ______" resta sottolineato fino in fondo; le fasce di colore sfumato restano fasce.
- **Trova campi**: riconosce le righe vuote sotto i nomi delle colonne ("Cognome e nome", "Rapporto"); i campi non coprono più la linea della riga sopra.
- **Presentazioni e schemi in Word**: i riquadri con le frecce in mezzo restano una fila di riquadri, le schede affiancate restano alla stessa altezza; le caselle per il codice fiscale e quelle da spuntare in fila restano al loro posto.
- **Trova campi** riconosce anche le caselle con il nome scritto piccolo in alto ("Cognome", "Data di nascita").
- **Documenti di trasporto e fatture senza linee tra le righe**: ogni merce è una riga sua in Word, in Excel e nelle modifiche alla tabella.
- **Word**: il foglio colorato di un manifesto resta colorato, la barra accanto a un titolo o a una citazione resta; un'etichetta con il testo bianco su sfondo scuro in mezzo a una riga non diventa più invisibile.
- **Testi un po' inclinati e maiuscoletti**: cambiandoli o traducendoli restano inclinati e in maiuscoletto (prima il vecchio titolo in maiuscoletto poteva restare sotto il nuovo); la scritta sotto un cerchio resta centrata.
- **Curriculum, volantini e orari**: in Word le fasce di colore e le foto partono dal bordo del foglio; una tabella con una cella a strisce non esce più due volte; cambiando o traducendo le voci di un elenco i pallini disegnati le seguono.
- **Solo testo**: le tabelle con celle su più righe (un orario, un calendario) escono una riga per riga di tabella, con ogni valore nella sua colonna.
- **Bollette**: in Word i grafici a barre restano interi con i loro numeri, l'indirizzo del cliente resta insieme accanto al logo e le parole evidenziate non escono due volte; in Excel due righe accanto a un importo grande non si mescolano più.
- **Buste paga e menu**: in Excel i codici di una colonna restano tutti codici (0010 come 4000); in una cella alta il testo più lungo comincia dov'era quello di prima; due elenchi affiancati si leggono uno dopo l'altro in "Solo testo".
- **Schede tecniche e contratti**: in Word le curve dei grafici con la griglia e i disegni quotati restano interi, i riquadri della stessa riga sono alla stessa altezza e così le righe per le firme; le tabelle con la sola intestazione colorata escono complete anche in Excel; un nome in grassetto a cavallo di due righe non spezza più il paragrafo.
- **Circolari, lettere e articoli**: in Word i destinatari e la firma a destra restano al loro posto, e le righe sopra e sotto una piccola tabella sono lunghe quanto lei; la data a fine riga, se si allunga, cresce verso sinistra; in Excel anche sterline e dollari sono importi.
- **Comunicati e rendiconti**: in Word i riquadri con il bordo superiore colorato hanno la loro cornice, le voci rientrate di una tabella restano rientrate (anche quando le cambi) e i titoli con le lettere molto larghe restano così; in Excel sono parole intere.
- **Libri**: in Word e nelle traduzioni i versi restano uno per riga; in Excel la grande lettera iniziale sta con la sua parola; la pagina web resta in ordine anche se al computer manca il carattere del documento.
- **Lettere e circolari**: una data o un mittente contro il margine destro ci restano anche quando il testo si allunga; in Word un paragrafo di due righe lunghe non viene più allineato a destra per errore.
- **Referti e articoli scientifici**: le tabelle con i nomi dei gruppi in righe colorate vengono riconosciute per intero (in Word, Excel, testo e modifiche); in Word tabelle e figure di un articolo a due colonne stanno al loro posto nel testo, e il primo capoverso rientrato resta tale anche nelle colonne strette.
- **Modelli di pagamento e guide**: nei moduli fatti di più tabelle le caselle del codice fiscale sono una cella sola e ogni colonna sta dove è disegnata (Word, Excel e testo); i tasti e i codici disegnati dentro una frase restano attorno alle loro parole quando la cambi o la traduci.
- **Pagine a due colori**: un pieghevole diviso in due fondi colorati li mantiene entrambi in Word.
- **Contratti in due lingue e questionari**: in Word ogni articolo resta accanto alla sua traduzione, le righe di puntini su cui scrivere ci sono e i cerchietti da barrare restano al centro delle loro caselle.
- **Tabelle con titoli in verticale**: in Word restano in verticale.
- **Estratti conto**: riconosciute le tabelle con una riga di saldo su più colonne, importi allineati a destra e indirizzi riga per riga in Word.
- **Riquadri e dizionari**: il testo di un riquadro che si allunga va a capo dentro il riquadro; le voci di un dizionario restano intere, anche in Word.
- **Polizze e questionari in Word**: caselle numerate tutte uguali, righe puntinate e margini come nella pagina.
- **Interlinea ampia, note e link**: i paragrafi a interlinea 1,5 o con il numero di una nota restano interi; la traduzione non rimpicciolisce più le righe con parole sottolineate.
- **Titoli al centro e lettere spaziate**: un titolo in mezzo alla pagina o in un riquadro resta al centro quando lo si corregge o lo si traduce, e le scritte con le lettere distanziate restano tali anche in Word e PowerPoint; in Word gli elenchi con i numeri grandi non si allungano più.
- **Locandine e tesi**: nelle scritte con le lettere distanziate le parole restano intere («COMUNE DI», non «C OMU N E D I»); in Word i titoli grandi su più righe restano stretti come sulla pagina e la linea sopra le note a piè di pagina c'è sempre.
- **Buste paga, listini e cataloghi**: in Word e in Excel ogni importo resta sulla riga della sua voce anche quando la tabella ha solo le linee fra le colonne; le foto e i disegni degli articoli finiscono in Word dentro la loro cella; i codici spezzati dopo il trattino («UT-1001») tornano interi.
- **Verbali e fatture**: le firme affiancate restano ognuna sotto la propria carica, nel testo e in Word; il mittente scritto a destra conserva le sue righe quando lo si corregge o lo si traduce.
- **Importi dopo i puntini**: ogni riga resta una riga in Word, in Excel l'importo ha la sua cella, e quando si corregge una voce i puntini si accorciano da soli perché gli importi restino in colonna.
- **Segnalibri dai titoli**: non sono più proposti come titoli "Totale" col suo importo, il nome di una voce con la descrizione accanto e gli indirizzi web.
- **Dati sensibili**: la partita IVA o il codice fiscale di un'azienda non sono più segnalati come telefono.
- **Riconoscimento dei campi**: non diventano più campi i puntini prima di un importo, la riga sopra le note, le linee di un grafico, i bordi delle righe di una tabella e i disegni in una cornice; le righe di firma prendono il nome scritto sotto e le caselle solo la loro scelta. Trovati anche le date in tre parti (giorno, mese, anno), le caselle colorate con gli angoli tondi e le righe dentro un riquadro.
- **Confronto**: una parola sostituita è segnata una volta sola, al suo posto, e non anche in fondo alla pagina.
- **Moduli da compilare**: in Word le righe da riempire restano al loro posto e non vanno a capo, le caselle da spuntare mantengono la distanza e i riquadri affiancati restano affiancati; le caselle scritte a parte dal testo tornano tra le parole. Traducendo o modificando un'etichetta, la riga da riempire si accorcia invece di uscire dal margine, e il testo non copre la casella dopo.
- **Pagina web**: le parole seguite da più spazi non sono più allargate.
- **Word**: le firme sotto un testo in colonne restano una accanto all'altra, e ogni riga di una tabella mantiene lo spessore e il colore della sua linea.
- **Elenchi numerati tradotti o corretti**: nei PDF fatti da altri programmi (gestionali, siti) il numero di una voce
  non si sposta più in mezzo al testo quando si cambia la riga prima.
- **Word**: i grafici a torta restano con le loro scritte, le etichette con codice a barre stanno in una pagina, la
  riga sopra un totale non diventa più uno spazio da compilare. **Excel**: «+20,9%» è un numero.
- **PDF fatti con altri programmi**: un bordo sotto il titolo non diventa più una fascia di colore che lo copre, i numeri
  di un elenco stanno accanto alla loro voce, un grafico con la griglia non è più preso per una tabella.
- **Faccine e simboli matematici** scritti nel PDF si cercano e si copiano come sono (prima uscivano altri segni).
- **Caselle spuntate**: nei moduli compilati le caselle spuntate e le scelte fatte restano tali anche in Word, Excel e testo.
- **Lettere**: il destinatario a destra resta al suo posto e allineato a destra, anche in Word e nella traduzione.
- **Scala di grigi**: diventano grigi anche i campi dei moduli.
- **Giornali e verifiche**: le linee punteggiate restano punteggiate in Word, la grande iniziale resta con il suo articolo e il testo esce nell'ordine di lettura.
- **Quiz e schede tecniche**: le domande su due colonne escono nell'ordine giusto, etichette e valori restano sulla stessa riga, pedici come C₉ si conservano.
- **Segnalibri dai titoli**: trovati anche i titoli in grassetto attaccati al loro paragrafo.
- **Riconosci campi**: niente più campi sui puntini tra un piatto e il suo prezzo, nei grafici e nei turni già compilati.
- **Tabelle affiancate** (partite e classifica): nel testo una dopo l'altra, in Word al loro posto.
- **Indici con i puntini staccati**: in Word ogni voce resta una riga con il numero di pagina al margine, anche dopo una traduzione.
- **Moduli scritti a mano libera**: riconosciute anche le caselle «[ ]» e le date «..../..../....».
- **Inventari di più pagine**: la fascia colorata con i nomi delle colonne resta una fascia in Word.
- **Bollettini e codici a caselle**: riconosciute come campi anche le file di caselle dei moduli stampati da un browser.
- **Note ai commenti**: se si apre un altro documento mentre si scrive una nota, la nota non finisce più nel documento nuovo.
- **Canzoni, copioni e fatture elettroniche**: accordi, didascalie e riquadri affiancati restano al loro posto in Word.
- **Word: filigrane, strisce e firme**: una scritta di traverso come «BOZZA» esce larga quanto nella pagina, la riga al piede di una striscia colorata resta attaccata alla striscia e il nome di chi firma non va più a capo.
- **Orari e schede compilate**: in Excel e in Word i nomi sopra le colonne di un orario fanno parte della tabella e le ore restano come sono scritte (7.10 non diventa 7,1); in Word restano al loro posto le righe di puntini sotto i dati già scritti, i tratteggi delle tabelle e il lato più spesso di un avviso.
- **Tabelle con sole righe orizzontali**: riconosciute come tabelle in Excel, in Word e nella modifica (righe da aggiungere e togliere, anche con un timbro di traverso nella pagina); i segni colorati accanto ai nomi restano al loro posto.
- **Inviti e indirizzi in Word**: le righe centrate e gli indirizzi nei riquadri vanno a capo dove andavano a capo nella pagina.
- **Testi accanto a una figura**: quando si allungano, anche con la traduzione, non finiscono più sulla figura; il numero di una riga e il suo testo restano due celle.
- **Volantini, certificati e organigrammi in Word**: i bollini degli sconti restano nell'angolo della figura, i timbri di traverso hanno la loro cornice, le legende i loro colori, e la pagina comincia dallo stemma con gli spazi che ha nel PDF.
- **Etichette, locandine e notule**: in Word le etichette tengono il margine e il numero nell'angolo; nel solo testo ogni etichetta è intera e i programmi tengono i rientri; la traduzione non salta più righe di un elenco di nomi e gli indirizzi restano una riga ciascuno; in Excel «– € 874,00» è un numero.
- **Registri, schede e opuscoli**: le parole scritte su una riga di puntini restano sottolineate in Word, e i puntini le seguono quando il testo cambia; la riga verticale fra due colonne non si perde più; i numeri grandi dei passi restano separati dal testo accanto; fra due paragrafi vicini resta il loro spazio quando uno si allunga.
- **Pagine web, tabelle con righe punteggiate, pagelle e polizze**: lo sfondo di una pagina web non è più preso per una tabella; le tabelle con una riga di puntini sotto ogni riga sono riconosciute (anche in Excel), la riga del totale senza bordo ne fa parte e due tabelle uguali una sotto l'altra restano due; i riquadri tratteggiati restano tratteggiati in Word; nelle pagine con centinaia di puntini le modifiche sono più veloci.
- **Cataloghi, verifiche e lettere**: le figure disegnate dentro le schede di un catalogo restano in Word; il riquadro dei punti appoggiato a una tabella non ne diventa una riga; ogni casella da spuntare comincia la sua riga anche nella traduzione; la sottolineatura copre tutta la parola quando si allunga.
- **Poesie e note in Word**: i versi di una poesia restano uno per riga anche se arrivano quasi al margine, il loro numero sta accanto al verso giusto, e due note brevi sotto una tabella non diventano una sola.
- **Chi firma**: in Word le due righe per la firma con il nome subito sotto stanno una accanto all'altra; tra i campi riconosciuti ogni riga prende il nome di chi firma, e la lineetta tra due strofe non diventa un campo.
- **Rubriche, cartellini e verbali**: una pagina divisa in due da una riga verticale resta su due colonne in Word; in Excel il numero di telefono sta in una cella sola; le celle vuote e colorate di un cartellino presenze non diventano campi; una frase con uno spazio riempito a mano non si spezza più a fine riga.
- **Infografiche e verbali in Word**: le barre di un grafico restano tra il nome e il valore, le schede tengono il bordo colorato in alto, la riga per la firma sta sopra il nome anche accanto a una data, e tra due paragrafi resta lo spazio che c'era. Nella traduzione un'etichetta più lunga non finisce più sopra la sua barra.
- **Programmi di viaggio e ordini di servizio**: il numero del giorno in un quadrato colorato resta un quadrato in Word, e nella traduzione il titolo accanto non ci finisce più sopra; la prima voce di un elenco con parole in grassetto non si allontana più dal suo numero.
- **Bilanci e volantini**: un conto economico con le righe solo sopra i totali è una tabella sola, con i rientri di ogni voce; in Excel gli importi tra parentesi, come (371.480), sono numeri negativi. In Word restano i pulsanti colorati e le righe sottili tra le scritte affiancate; in Excel le strisce da strappare si leggono intere.
- **Verbali ed etichette**: le caselle già segnate con una X restano caselle spuntate in Word, e nella traduzione la voce accanto non si scrive più due volte; le righe sottili tra gli importi in un riquadro si vedono anche in Word. Nel testo esportato gli importi seguono l'ordine della riga; in Excel una frase con un IBAN sta in una cella sola.
- **Etichette dei pacchi e magazzino**: un codice a barre non confonde più la tabella che lo contiene, e il codice scritto sotto si legge con i suoi spazi; CAP e città, come gli orari di ogni giorno, restano sulla loro riga anche tradotti; una nota che attraversa più colonne resta in una cella sola in Word e in Excel.
- **Parcelle e schede**: nei totali di una parcella ogni importo resta accanto al suo nome, in Word e nella traduzione, anche quando una riga è molto lunga; di una scheda con due elenchi affiancati il testo esportato legge prima l'uno e poi l'altro; tre barre affiancate restano sulla stessa riga in Word.
- **Etichette, preventivi e verbali**: le tabelle di due colonne con una riga sotto ogni voce sono riconosciute anche in Excel, e la cornice con il titolo sopra la tabella resta in Word; i titoli affiancati tengono ciascuno la loro barra colorata, i titoli su due righe restano su due righe, e i paragrafi giustificati di due sole righe restano giustificati.
- **Liste di controllo, referti, inviti e listini**: due tabelle una sotto l'altra non finiscono più ripetute in Word; il nome di un gruppo di esami resta una riga sua; una data tra due linee le conserva, e due indirizzi affiancati si leggono uno dopo l'altro; i nomi delle colonne in caselle colorate fanno parte della tabella anche in Excel; chi firma a destra resta su righe separate.
- **Biglietti, organigrammi e modelli di pagamento**: in Word il fondo colorato di un biglietto con la matrice bianca accanto resta intero, e le caselle con gli angoli tondi tengono il loro bordo; cambiando o traducendo le parole prima di una casella, queste non ci finiscono sopra.
- **Giornali e bollettini**: un paragrafo di due righe con la prima rientrata, in una colonna stretta, non viene più allineato a destra, e gli appuntamenti di un elenco restano ciascuno sulla sua riga.
- **Scontrini e programmi**: uno scontrino in Word è largo quanto l'originale, le righe in fondo (ora, numero, cassa) restano separate quando si modifica o si traduce, e la linea sotto una voce sta alla sua distanza.
- **Carta intestata e firme**: la via sotto la professione o sotto il nome di un ufficio e il nome in corsivo sotto la carica di chi firma restano sulla loro riga in Word, nelle modifiche e nella traduzione.
- **Note affiancate**: due note una accanto all'altra, ognuna con la sua barra colorata, restano affiancate in Word e tengono tutte e due le barre.
- **Tabelle a righe alterne**: i nomi delle colonne e la prima riga, bianca, ora fanno parte della tabella (in Excel mancavano).
- **Barre di percentuale**: in Word non vengono più disegnate due volte.
- **Curriculum e guide**: le voci allineate a destra in una colonna stretta restano al loro posto in Word, contatti e prezzi restano uno per riga, e un titolo dopo un numero in un cerchio non gli finisce più addosso quando lo si cambia.
- **Atti e legende**: una frase che va a capo dopo "avv." o "dott." resta una sola, i segni spiegati sotto un orario restano uno per riga e un indirizzo di tre righe a destra resta contro il margine quando lo si cambia.
- **Fotografie ed elenchi**: due figure sfumate una accanto all'altra sono due anche in Word (una spariva, o andava a capo sopra un articolo a colonne); gli elenchi puntati nelle celle di una tabella tengono i loro punti, una voce per riga, in Word e in Excel.
- **Tabelle con le linee solo in testa e in fondo**: la riga del totale non finisce più nella cella dell'ultima voce. Il totale sotto una tabella con l'intestazione colorata, che mancava in Excel, ora c'è. In Word i numeri dentro i cerchi (1–5 di una valutazione) restano su una riga; le caselle di un modulo sottolineate una accanto all'altra stanno alla stessa altezza.
- **Programmi con gli orari**: modificando o traducendo una voce di più righe, il testo resta allineato accanto al suo orario.
- **Atti con le righe molto distanziate**: una frase che va a capo dopo "via" o "n." resta un paragrafo solo. Una voce di elenco da sola in cima a una colonna non finisce più sopra il suo punto quando si allunga.
- **Lettere e contratti**: in Word una linea larga quanto la pagina non si accorcia più sopra un piè di pagina breve, e i pulsanti piccoli restano pulsanti. Il nome di chi ha firmato, in grassetto, ha la sua riga. Tra i campi riconosciuti, una linea per firmare sotto una casella già spuntata prende il nome scritto sotto.
- **Ricette, organigrammi e menu**: "S: 1 compressa…" e "Melfi, 22/12/2026" restano righe a sé. Nel testo di un organigramma chi dirige viene prima degli uffici. In Word i puntini tra un piatto e il suo prezzo restano.
- **Avvisi di pagamento, visure e regolamenti**: in Word le strisce basse con un titolo e i pulsanti accanto al titolo restano come sono, le colonne sono larghe come nella pagina e i paragrafi di due righe restano giustificati. Nel testo il tagliando sotto una linea viene dopo tutto quello che sta sopra.
- **Registri, bollettini e note spese**: in Word il titolo al centro di una cella larga resta al centro. Nel testo un riquadro colorato di lato viene dopo il testo che gli sta accanto. Il nome di una ditta e il suo paese restano su due righe. Tra i campi riconosciuti ci sono anche le linee corte, come "Prov.", e ogni firma ha il nome scritto sotto.
- **Procure e calendari dei rifiuti**: in Word i paragrafi giustificati di due righe restano giustificati, e una striscia colorata dentro un riquadro resta larga com'è, non solo dietro le parole. Una frase che va a capo prima di un codice o di "n. CA48210KL" resta un paragrafo solo. Nel testo, i riquadri dei giorni vengono uno dopo l'altro e poi quello che sta sotto.
- **Menu, garanzie e piani di studi**: nei testi centrati ogni piatto resta sulla sua riga quando si traduce o si modifica, e in Word la riga più lunga resta in centro; le righe da riempire con il nome sopra prendono quel nome; una fascia colorata che tocca la tabella sotto resta larga come nel PDF; la nota in corsivo sotto un nome non si unisce al nome; una riga sola che si allunga va a capo al margine del suo testo.
- **Bandi e biglietti**: la voce di un elenco che continua nella riga sotto resta intera anche quando dopo viene subito la voce seguente; chi firma, su tre righe centrate, resta in centro quando il testo si allunga; in Word un biglietto con il tagliando riempie la sua cornice, e una scritta contro il margine destro finisce dove finisce nel PDF.
- **Ricevute e classifiche**: le linee sotto quello che è già compilato seguono le parole quando la riga si modifica o si traduce; in Word restano i segni colorati accanto alle righe di una tabella (promozione, retrocessione).
- **Bollette e listini**: in Word gli importi accanto a un grafico restano testo al loro posto (prima finivano nell'immagine del grafico); nel testo esportato due colonne divise da una linea si leggono una dopo l'altra, e il titolo sopra l'ultima tabella viene dopo le due colonne; nella traduzione le voci seguite dai puntini tengono la loro grandezza.
- **Attestati e schede**: in Word una cornice grossa con un filo sottile dentro resta così; il titolo del corso in grassetto non si unisce alla riga sotto; le linee sopra e sotto una citazione non vengono più proposte come campi, e ogni riga di una risposta prende il nome della domanda.
- **Estratti conto ed etichette**: una tabella a righe alterne in cui la prima riga occupa due linee resta una tabella sola, in Word e in Excel, e le sue caselle vuote non diventano campi; una linea spessa sopra l'intestazione non si perde in Word; nel testo esportato la quantità di un'etichetta non finisce accanto al nome di quella dopo.
- **Registri e guide**: le caselle quadrate e colorate di un registro presenze non diventano caselle da spuntare né quadratini in Excel; in Word un riquadro sotto il suo titolo colorato tiene la cornice, sottile com'è, e i puntini prima di un prezzo il loro colore.
- **Programmi e tabelloni**: nel testo esportato il numero del giorno viene prima di quello che si fa, i riquadri affiancati si leggono uno alla volta e ogni titolo sta con il suo elenco; due righe lunghe uguali al centro di un riquadro restano al centro quando si modificano.
- **Turni e volantini**: i quadratini colorati di una legenda tengono il loro colore in Word e non vengono proposti come caselle da spuntare; due bottoni affiancati restano due; le voci con una riga sotto non si allontanano più l'una dall'altra.
- **Verbali e avvisi**: un documento con le caselle molto vicine alle parole ora si salva sempre in Word; una pagina che comincia con una cornice resta alla sua altezza, con la lineetta corta tra i titoli; i nomi allineati a destra finiscono insieme anche dopo la traduzione.
- **Consensi, tornei e cronoprogrammi**: in Word le caselle da spuntare sono grandi come nella pagina e non si attaccano più alle parole; una voce in grassetto e la sua spiegazione restano su due righe; due riquadri vicini non si mescolano; le strisce colorate di una legenda tengono i loro colori; un tabellone si legge colonna per colonna anche nel solo testo.
- **Moduli a righe e colonne**: una riga già compilata resta una riga in Word, e ogni spazio da riempire prende il nome che ha accanto; un prezzo grande accanto a due righe piccole resta a metà; l'angolo vuoto di una tabella non diventa un campo; due colonne di brevi paragrafi si leggono una dopo l'altra.
- **Schede di lavoro e annunci**: in Word i nomi dei dati tengono il loro fondo colorato, i controlli affiancati restano ciascuno sulla sua riga di puntini e i paragrafi giustificati di una colonna non sporgono; la riga al piede di un annuncio non diventa un campo.
- **Orari e totali**: i giorni e le ore di uno sportello restano nella loro riga anche dopo una modifica, e la casella lasciata vuota in una riga di totali non diventa più un campo da compilare
- **Referti, verifiche e programmi**: la striscia colorata con il nome di un gruppo di righe («Emocromo») è una riga della tabella in Word e in Excel; la frase da completare sotto una domanda, e l'ora e il luogo in grigio sotto un appuntamento, restano a capo
- **Lettere e conteggi**: in Word il destinatario di una lettera resta a destra anche quando è scritto più in basso del mittente; due tabelle affiancate con un titolo ciascuna si leggono una dopo l'altra
- **Ricette, contratti e turni**: l'elenco degli ingredienti accanto alla preparazione resta testo in Word (prima diventava un'immagine tagliata); i punti «i.», «ii.» di un contratto restano a capo quando lo modifichi o lo traduci; il numero sotto il nome di ogni giorno resta sotto; due titoli affiancati si leggono ciascuno con il suo elenco
- **Iscrizioni, giornali e schede di sicurezza**: nei moduli a righe colorate si trova un campo per ogni cella vuota, anche accanto a una cella larga, e le caselle di un orario prendono il nome del giorno e dell'ora; negli articoli a colonne le righe sopra e sotto una frase in evidenza restano righe e l'ordine del testo non cambia; un «!» in un quadrato colorato non diventa più un punto di elenco
- **Classifiche e dichiarazioni**: una classifica con i primi posti colorati resta una tabella intera in Word ed Excel (prima le righe finivano mescolate nell'intestazione); una voce spuntata su due righe è una voce sola; un capoverso che va a capo su una parola sottolineata non si spezza più; nel testo semplice le celle su due righe restano nella loro riga anche accanto a una cella unita
- **Schede di valutazione, computi e percorsi**: il cerchio pieno che segna la risposta scelta non sparisce più in Word, Excel e nel testo, e i cerchi hanno il loro colore; una tabella con descrizioni lunghe si legge riga per riga nel testo semplice; l'ora scritta accanto a una tappa resta davanti al suo testo quando lo traduci; una traduzione più lunga non finisce sul numero grande accanto
- **Rapporti e deleghe**: i riquadri con i numeri sopra una tabella non finiscono più nella sua intestazione; uno spazio da riempire a inizio riga prende il nome dalla fine della riga prima; la firma su due righe, se si allunga, resta dentro il margine
- **Regolamenti e moduli di reso**: gli articoli numerati “1.1”, “1.2” restano paragrafi interi e rientrati in Word; nelle tabelle con le caselle da spuntare ogni casella prende il nome della sua riga e le colonne vuote diventano campi; la riga piccola sotto il nome di un articolo non si attacca più al nome
- **Registri a fasce e firme**: una tabella con fasce colorate di due righe resta una sola, senza perdere in Excel le righe bianche; le righe di puntini su cui firmare diventano campi
- **Lettere**: mittente e destinatario scritti fianco a fianco restano affiancati in Word, con via e città ognuna sulla sua riga; “P. IVA” non è più presa per la voce di un elenco e il numero di pagina a destra, se si allunga, cresce verso sinistra; in Excel le parole grandi e vicine, ognuna sopra il suo nome, stanno in colonne diverse
- **Programmi e contatti**: le ore scritte 9.30, 11.00, 16.30 restano ore in Excel; quello che si fa a ogni ora resta incolonnato anche quando la traduzione lo allunga; tre contatti affiancati si leggono uno dopo l'altro, con giorni, orari ed e-mail ognuno sulla sua riga
- **Elenchi di numeri**: elenchi telefonici affiancati hanno in Excel una colonna per i nomi e una per i numeri; il titolo su una striscia colorata resta al suo inizio quando viene tradotto
- **Codici da inquadrare e note**: i quadratini di un codice QR non diventano più punti elenco in Word e il testo gli resta accanto; la riga sopra le note a piè di pagina, sotto una tabella, non è più presa per una riga da compilare
- **Grafici a barre e date**: le barre di un grafico che poggiano su una riga più lunga non spariscono più in Word; una frase che va a capo su una data («il / 15 agosto») resta intera
- **Excel**: una pagina di soli paragrafi, con i titoli al centro, sta tutta nella prima colonna invece che in due scelte a caso
- **Grafici distesi e glossari**: le barre orizzontali alte non compaiono più due volte in Word e i loro valori stanno in una sola colonna in Excel; un glossario a due colonne si legge e si esporta una colonna dopo l'altra
- **Programmi, manuali e lettere**: la data su un riquadro colorato si legge prima di ciò che ha accanto; autori e trama, scritti in grandezza e colore diversi, restano su righe separate; una parola su fondo grigio dentro una tabella non divide più la cella; la riga per firmare prende il nome scritto sopra
- **Lettere ed etichette**: numero e data di una lettera, contro il margine destro, si spostano a sinistra quando si allungano invece di andare a capo; le righe spesse dentro una cornice (le etichette dei valori nutrizionali) restano in Word e i due valori di ogni riga stanno in due celle di Excel
- **Tabelle a righe di più colori**: una tabella con righe bianche, gialle e azzurre resta una sola in Word ed Excel, senza righe vuote o ripetute.
- **Moduli bancari**: i cerchietti piccoli da scegliere e le caselle separate dell'IBAN sono riconosciuti come campi; due caselle vuote affiancate restano sulla stessa riga in Word.
- **Poesie con testo a fronte**: i versi restano uno per riga e le due colonne affiancate, anche in Word e nella traduzione.
- **Moduli con le risposte sottolineate**: un paragrafo non resta più senza traduzione quando il titolo sopra diventa più largo del testo.
- **Articoli a due colonne**: il titolo di una tabella sotto le colonne non finisce più in mezzo all'articolo, in Word e nel testo.
- **Elenchi con una riga sotto ogni voce**: gli ingredienti di una ricetta restano uno per riga anche nella modifica e nella traduzione.
- **Tabelle divise in sezioni**: le righe con il nome della sezione non uniscono più le colonne delle altre, e il totale sotto la tabella arriva anche in Excel.
- **Verifiche vero o falso**: ogni domanda resta su una riga sua in Word e nella traduzione.
- **Elenchi di nomi e indirizzi in colonne**: nel testo semplice si legge una colonna alla volta, senza mescolare i nomi.
- **Titoli e biglietti**: un titolo appena più grande delle parole sotto non si unisce più a loro (prima, traducendo, una
  sua parola poteva finire nella riga dopo); il tagliando colorato di un biglietto si legge dopo il biglietto.
- **Excel: rendiconti a parti colorate**: una tabella con una linea sotto ogni riga e solo alcune righe colorate si esporta
  tutta (prima le prime righe potevano mancare). Lo stesso per il totale sotto l'ultima linea e per le righe bianche fra
  due parti colorate, quando stanno nelle colonne della tabella.
- **Questionari**: i cerchietti piccoli da scegliere nelle colonne di una tabella non spariscono più in Word ed Excel e
  diventano campi; le risposte su una riga restano insieme.
- **Ordine di lettura**: nel testo esportato un menu che continua su tre colonne, gli anni di un curriculum europeo, i
  numeri dei passi e un avviso a destra di una tabella stanno al loro posto.
- **Nomi delle parti di una tabella**: il giorno scritto sopra le sue ore in un programma resta in una cella sola, in Word e in Excel, anche quando uno spazio cade proprio dove si incontrano le colonne.
- **Totale sopra due riquadri**: nel testo esportato e nella lettura ad alta voce il totale di una tabella viene prima dei riquadri che ha sotto, non in mezzo. Tradotta, la voce lunga di un elenco resta sotto le altre.
- **Curriculum con una colonna colorata**: nel testo esportato la colonna laterale si legge tutta insieme, non mescolata al resto.
- **Prezzi nei riquadri**: nella traduzione il prezzo a destra di ogni riquadro resta grande com'era e fermo al suo margine.
- **Righe da compilare**: in Word non spariscono più quelle dopo una voce di elenco o dopo una seconda parola sulla stessa riga («Data ____  Firma ____»).
- **Menu su due colonne**: con una riga sotto il nome di ogni parte si legge e si esporta una colonna dopo l'altra; due titoli affiancati restano ognuno col suo testo.
- **Chi firma sotto la sua carica**: nel testo esportato i nomi di due persone che firmano una accanto all'altra non si scambiano più di posto.
- **Riquadri accanto a una tabella**: nel testo esportato quello che dicono ("Da pagare entro...") viene dopo le righe della tabella, e non in mezzo.
- **Moduli con più spazi da riempire su una riga** ("via ____ n. __ tel. ____"): in Word ogni spazio resta dopo la sua parola.
- **Verifiche e questionari**: i punti scritti in fondo alla riga di una domanda restano accanto alla domanda, nel testo esportato e in Word, e i cerchietti delle risposte una sotto l'altra sono riconosciuti come caselle da segnare.
- **Programmi con le date in due colonne**: nel testo esportato i giorni si leggono uno dopo l'altro.
- **Codici e numeri di telefono divisi dopo il trattino** ("88-" e "410" a capo): non prendono più uno spazio in mezzo nel testo esportato, in Excel e nelle modifiche. Una parola tradotta più lunga non esce più a sinistra dalla sua cella.
- **Excel**: una riga con un nome e due o più importi, lontana dalle tabelle della pagina (l'utile sotto un conto economico), non va più persa.
- **Presentazioni**: un riquadro colorato con gli angoli tondi si legge dopo il testo accanto, e non in mezzo alle sue righe. **Excel**: il totale scritto sotto una tabella c'è anche quando è un numero solo.
- **Excel**: in un foglio senza righe gli importi allineati a destra stanno sotto la loro intestazione, e non in una colonna senza nome.
- **Testo ed Excel**: 10³ e la nota 2028¹ non diventano più 103 e 20281. **Testo**: i valori di riferimento scritti su tre righe stanno dopo il loro esame, e non prima. **Word**: i titoli della seconda colonna di un contratto stanno a sinistra come i loro paragrafi.
- **Traduzione**: la frase sopra una tabella non finisce più nella sua prima cella. **Word ed Excel**: una cella larga non si divide allo spazio fra due parole. **Testo**: gli avvisi nel riquadro accanto a un articolo si leggono dopo l'articolo.
- **Word**: un importo largo quasi quanto la sua cella non va più a capo a metà (350,0 e 0 sotto).
- **Word**: di due tabelle una sotto l'altra, larghe quasi uguali, la prima non perde più la riga di destra.
- **Excel**: in un foglio scritto all'inglese 1,650 è milleseicentocinquanta, e non 1,65.
- **Word ed Excel**: le schede di un catalogo con una figura dentro non diventano una tabella; la riga di un IBAN non si unisce a quella sopra.
- **Excel**: le parole di uno scontrino, scritto con lettere tutte larghe uguali, non finiscono in celle diverse.
- **Grande lettera iniziale**: «C'», «L'» e simili restano uniti alla loro parola, e l'ultima riga sotto la lettera segue il paragrafo quando si traduce o si modifica.
- **Bilanci in Excel**: anche i piccoli importi tra parentesi, come «(58)», diventano numeri negativi.
- **Testo copiato**: un titolo sotto più colonne resta con il suo elenco.
- **Elenchi in Excel**: i punti fatti con un carattere di simboli non diventano quadratini.
- **Codici a barre in Word**: restano anche quelli con le barre di lunghezza diversa (EAN) e quelli fatti di linee.
- **Importi in Excel**: un importo molto vicino a un nome lungo ha la sua cella.
- **Biglietti e locandine scure in Word**: le scritte nere dentro un riquadro chiaro restano leggibili.
- **Nomi delle colonne in Excel**: restano nella tabella anche quando sopra c'è un titolo lungo e vicino.
- **Presentazioni in Word**: uno schema di caselle con le frecce resta intero, invece di scomporsi su più righe.
- **Copia del testo**: due elenchi affiancati si leggono uno dopo l'altro.
- **Riconoscimento dei campi**: la linea sopra i totali di una tabella non viene più presa per uno spazio da compilare.
- **Listini con le foto in Excel**: ci sono tutti i prodotti, anche quelli dell'ultima colonna.
- **Formule**: le frazioni di una cifra e le radici restano intere in Word, nella traduzione e nel testo copiato.
- **Piante e schemi in Word**: le stanze hanno la loro altezza e i nomi stanno al centro.
- **Copia del testo**: le colonne di un glossario si leggono una dopo l'altra.
- **Traduzione più veloce** nelle pagine con molti testi: circa la metà del tempo.
- **Importi con l'unità** ("0,3 g", "12 kg"): cambiandoli in una colonna allineata a destra restano allineati a destra.
- **Ricevute, preventivi e locandine in Word**: un timbro di traverso ("COPIA") e un titolo scritto in verticale stanno al loro posto invece che in mezzo al testo; un colore trasparente resta chiaro; i tagliandi tratteggiati hanno il loro riquadro; quantità e prezzo restano sulla riga dell'articolo anche se la descrizione è su più righe; i titoli con le lettere larghe restano larghi, anche in PowerPoint e nella pagina web.
- **PowerPoint e pagina web**: una filigrana trasparente non copre più le parole sotto; grassetto e corsivo restano anche con i caratteri variabili dei siti web.
- **Tesi, dépliant, questionari e schemi in Word**: le formule con una frazione e gli schemi con frecce o linee oblique arrivano interi, come immagine (prima si perdevano la linea di frazione e le frecce); i cerchietti da barrare in fila ci sono; le ante colorate di un pieghevole restano affiancate su una pagina; le note a piè di pagina sono una riga ciascuna; gli indici bassi di una formula non diventano apici.
- **Righe centrate e note** non sono più unite quando si modifica o si traduce il testo, e un paragrafo con interlinea ampia è un blocco solo.
- **Scansioni non ancora lette in Word**: una tabella senza testo riconosciuto non sparisce più, resta come immagine.
- **Parole in un carattere a passo fisso** (codice, tasti) riscritte dopo una modifica o una traduzione: le lettere non finiscono più una sull'altra, e lo spazio tra due caratteri diversi si copia.
- **Modificare un testo** con uno spazio da riempire in mezzo («H₂ ____ e…»), con pallini disegnati o con righe di codice non unisce più le righe e non copre lo spazio.
- **Pagina web e PowerPoint**: ogni parola è al suo posto anche dopo una in un riquadro o in una cella stretta.
- **Celle vicine di una tabella**: due celle quasi attaccate (“8.25” e “recupero”) non sono più lette come una sola: cambiando la prima l'altra resta al suo posto, e in *Solo testo* sono divise.
- **Testo giustificato con spazi molto larghi**: una riga con poche parole viene letta nell'ordine giusto, anche quando la modifichi, la copi o la esporti. Le tabelle di Word con alcune righe senza linee interne tengono le loro celle.
- **Scansioni in Word**: le righe stampate tornano paragrafi, con caratteri di una misura sola, il colore dei titoli, le intestazioni e i numeri di pagina; una pagina a due colonne si legge una colonna dopo l'altra (prima una riga di qua e una di là, anche in *Solo testo*); un testo in un riquadro resta nel suo riquadro.
- **Leggere le scansioni**: le tabelle con righe colorate tengono righe e colonne giuste, i titoli stampati a colori non sono più presi per scrittura a mano, e più di trecento parole di contratti, lavori e uffici (oneri, sottoscrizione, vigente…) non vengono più "corrette" in altre.
- **Esporta in Excel**: codici, telefoni e partite IVA tengono gli zeri iniziali, gli importi tengono decimali e simbolo dell'euro, un testo che comincia con “=” non diventa una formula. In una tabella senza righe gli importi allineati a destra restano in una colonna sola (prima 5,00 e 1.250.000,00 finivano in due colonne diverse).
- **Pagine da spostare, dividere, unire**: spostando o eliminando una pagina il documento perdeva gli allegati, la lingua, la numerazione delle pagine, e i campi del modulo non funzionavano più negli altri programmi. *Estrai* e *Dividi* tengono i segnalibri e i collegamenti tra le pagine; *Aggiungi PDF* e le pagine trascinate da un'altra scheda portano i loro segnalibri; *Ridimensiona* tiene collegamenti, campi da compilare e commenti (prima diventavano parte del disegno). Estraendo o esportando le pagine di un modulo, il documento aperto perdeva l'elenco dei suoi campi e delle sue firme: salvandolo dopo, il modulo non si compilava più.
- **Salvare**: un nuovo file non può più prendere il posto di un documento aperto in un'altra scheda. Il testo che stai scrivendo viene confermato prima di salvare, stampare o cambiare scheda. Segnalibri e commenti mostrano il contenuto giusto dopo aver riaperto il documento.
- **Pagine ruotate o ritagliate**: su queste pagine oscurare metteva il riquadro nero nel punto sbagliato (il testo veniva tolto, ma un disegno sotto restava visibile), le evidenziazioni uscivano deformate, togliere una riga di una tabella cancellava altro testo, disegni e foto spostati finivano altrove, *Ridimensiona*, *Più pagine per foglio* e *Libretto* perdevano la rotazione e PDF/A tagliava del testo. Ora ogni operazione dà lo stesso risultato che su una pagina normale.
- **Scansioni**: una scritta cancellata, riscritta o spostata non lascia più un alone in cui si leggeva ancora; le righe del quaderno e l'evidenziatore continuano sotto senza trattini né macchie. Leggendo una scansione Calamo non “corregge” più quello che è giusto: importi (1210,50 € diventava 12/10/50), date con i punti, elenchi di numeri, sigle (IBAN, ISBN, S.p.A.), numeri civici (12/B), apostrofi (mezz'ora, l'11 marzo, perche'), nomi di città e parole da ufficio come aliquota, quietanza o geometra.
- **Firma digitale**: il riquadro si legge dritto anche sulle pagine ruotate e scrive bene i nomi con lettere polacche, rumene o cirilliche. La filigrana sale da sinistra a destra, come di consueto.
- **Pagina**: ingrandendo, il punto che guardi resta fermo e si raggiungono tutti i bordi; frecce, Inizio e Fine spostano la pagina; si evidenzia anche trascinando dritto lungo una riga; Esc annulla un trascinamento.
- **Scritte sopra altro testo**: una scritta messa per sbaglio sopra un paragrafo si può prendere da sola, e spostarla, ridimensionarla o eliminarla non porta più via le lettere che ha sotto (e non sparisce più lei).
- **Spostare disegni**: le linee oblique non restano doppie, i disegni piccoli lì vicino non seguono più quello trascinato, un'evidenziazione resta sotto il testo, i riquadri con i bordi arrotondati o colorati restano come sono, le tabelle delle pagine ruotate portano con sé il testo, e i commenti non vengono più copiati al posto di essere spostati.
- **Elabora più file**: *Ripara* usa la password scritta nella finestra, e l'esito dice quali pagine di un file rovinato non si sono potute leggere. *Unisci* tiene gli allegati dei file (per esempio l'XML di una fattura). *Esporta immagini* non scrive sopra le immagini già nella cartella.
- **Aggiungi testo** e *Scrivi a mano*: una scritta lunga, o messa vicino al bordo, usciva dalla pagina e non si vedeva più. Ora va a capo come nel riquadro in cui la scrivi e resta dentro il foglio; lo stesso quando allunghi un numero di pagina o una data vicino al bordo. I pulsanti *centra* e *a destra* ora valgono anche per il testo nuovo.
- **Segnalibri e collegamenti**: cambiando un segnalibro, spostando una pagina o annullando, quelli che portano a un punto con un nome (come nei PDF fatti con LaTeX) o a un sito smettevano di funzionare, e gli altri tornavano all'inizio della pagina: ora restano com'erano, e quelli creati *Dai titoli* portano al titolo. Nei segnalibri rientrati il pulsante per eliminare non esce più dal bordo. Sulle pagine ruotate e ritagliate un collegamento finiva spostato.
- **Firma**: messa vicino al bordo resta tutta dentro il foglio. Un PDF con password, firmato digitalmente, resta protetto (prima la password spariva), e le sue firme non risultano più “non valide” quando sono buone. Nei disegni tecnici con unità di misura proprie la firma va dove la tracci.
- **Spostare immagini**: un'immagine presente su più pagine (un logo) si può spostare, ritagliare o eliminare da una sola pagina; una foto che sta sotto il testo resta sotto; quelle rotonde o inclinate restano come sono. Ritagliandola non resta più attaccato il testo che ha sotto, i colori e la nitidezza restano quelli, e un'immagine girata o stirata non cambia verso né forma.
- **Oscurare dati**: il riquadro nero toglie davvero anche quello che c'è scritto nei campi compilati, nei timbri e nelle note sotto (prima restava leggibile sopra), e la ricerca dei dati sensibili guarda anche il testo delle note. I segni di oscuramento messi da un altro programma non vengono più eseguiti da soli quando si modifica la pagina. La ricerca trova anche i codici fiscali scritti in minuscolo, con gli spazi o con le lettere al posto delle cifre (omocodia) e i telefoni scritti a coppie di cifre (335 12 34 567).
- **Rendi cercabile** e *Leggi la scrittura*: le pagine di solo testo digitale si saltano subito (prima ognuna costava qualche secondo, anche un quarto d'ora per un documento lungo, per poi dire che era già cercabile).
- **Copie di un PDF con password**: la copia leggera, le pagine estratte e i file della divisione restano protetti dalla stessa password (prima erano leggibili da chiunque, senza dirlo); per il PDF unito e il PDF/A, che non la tengono, Calamo avvisa.
- **PDF/A**: i commenti nascosti non compaiono più nella copia, e i collegamenti sono dichiarati stampabili come chiede la norma (prima la copia con dei collegamenti non era del tutto conforme). Le date delle *Proprietà* hanno l'ora del tuo fuso.
- **Salvare dove non si può**: se la cartella non c'è più (una chiavetta tolta) o il file è aperto in un altro programma, Calamo lo dice con parole chiare e con il nome; prima usciva un messaggio tecnico in inglese, e la conversione dava la colpa al file di partenza.
- **Due immagini uguali nella stessa pagina** (un logo ripetuto): spostando, ritagliando o eliminando la seconda si agiva sulla prima, e se erano ritagliate da una forma l'immagine spariva. Ora ognuna è un oggetto a sé. Un'immagine o un disegno che sporge dalla pagina si sposta e si ridimensiona senza perdere la parte fuori.
- **Copia tradotta**: un testo che tradotto diventa più lungo resta nel suo spazio (prima finiva sopra il paragrafo o la tabella sotto), rimpicciolito solo se serve e con le sue grandezze diverse. I paragrafi lunghi non vengono più tagliati dal servizio di riserva, e un avviso del servizio non finisce più nel documento. Se qualche testo resta nella lingua di prima, viene detto.
- **Cerca** trova anche una parola copiata da un altro PDF, con le lettere unite in un segno solo o gli spazi speciali.
- **Sostituisci tutto** cambia anche i campi compilati, le caselle di testo e le note, ognuno al suo posto (prima la parola nuova finiva scritta sulla pagina sopra il campo, che restava com'era).
- **Tabelle**: aggiungendo o togliendo una riga, le altre si spostano con i loro campi, immagini, note e link, e le parole in grassetto o corsivo restano così. Ogni riga tiene la sua altezza e il suo colore, e togliendone una non resta più la sua ombra sotto la tabella. Tra due parole di stile diverso lo spazio non si perde più.
- **Pagine ruotate e ritagliate**: i link delle parole modificate o spostate restano sulle parole.
- **Modificando il testo di una cella** il resto della cella resta in grassetto, sottolineato, colorato e con i suoi link. Una parola aggiunta prima di un link non prende il suo colore, e la sottolineatura di un link di più parole lo segue.
- **Caselle di testo**: vengono tradotte insieme alla pagina, e se il testo nuovo è più lungo la casella si allunga invece di tagliarlo.
- **Evidenziazioni, sottolineature, tratti a penna e poligoni** si spostano e si allargano con lo strumento Oggetti (prima tornavano al loro posto). Le note di altri programmi spostate restano identiche.
- **Evidenziazioni e barrature** seguono le loro parole quando il testo viene modificato, spostato o ingrandito, e spariscono se le parole vengono eliminate. Cambiando due punti di un paragrafo in una volta sola, quello che sta in mezzo tiene il suo stile.
- **Un riquadro o una tabella trascinati** portano con sé anche evidenziazioni, note, timbri e caselle di testo che hanno dentro.
- **Paragrafi centrati**: si modificano come un testo solo anche con le righe vicine e restano centrati (prima si dividevano in pezzi o si allargavano fino ai bordi); una parola aggiunta accanto a una in grassetto resta normale, e spostando un testo finito sopra un altro non si perdono più lettere.
- Un paragrafo **giustificato** di due righe resta giustificato quando lo modifichi.
- **Elenchi**: ingranditi o con una voce più lunga tengono i numeri in colonna e i rientri (prima alcune righe finivano spostate).
- **Testi affiancati** (come *Nome* e *Mario Rossi* sulla stessa riga): allungandone uno non si scrive più sopra sé stesso e gli altri restano fermi; se arriva sopra quello accanto, Calamo avvisa. Un testo vicinissimo a quello modificato non sparisce più, e un paragrafo già modificato resta uno solo anche dopo aver salvato e riaperto il file.
- **Word ed Excel**: le parole che escono dal bordo di una tabella non vengono più perse, restano nella loro cella.
- **Evidenziatore di Word**: nei PDF creati da Word il giallo segue le sue parole quando sposti, ingrandisci, modifichi o elimini il testo (prima restava dov'era).
- **Righe di una tabella** modificate direttamente sulla pagina: ogni testo resta nella sua cella, a destra o al centro com'era (prima andava a capo sopra la riga sotto o usciva dal bordo).
- **Tabelle con un bordo per ogni cella** (come quelle delle pagine web): sono riconosciute come una tabella sola, anche in Word ed Excel, e si possono aggiungere e togliere righe senza rovinarne l'aspetto; una parola evidenziata dentro una cella non viene più presa per un'altra colonna.
- **Tabelle di Word con le celle ritagliate**: aggiungere una riga la metteva in fondo invece che dove chiesto, e toglierne una faceva sparire anche le scritte di quelle sotto. Ora la riga va al suo posto e le altre restano intere.
- **Testo lungo in una cella stretta**: usciva sopra le celle vicine senza dirlo. Ora si rimpicciolisce finché ci sta, e se proprio non ci sta Calamo lo dice.
- **Correzioni con lettere che il carattere della pagina non ha**: la riga poteva uscire con le lettere distanziate e la sottolineatura spostata accanto alla parola. Ora no, e un paragrafo allineato a sinistra non viene più giustificato quando due sue righe finiscono per caso nello stesso punto.
- **Trattini nel testo scritto da Calamo**: con i caratteri di Windows, copiando dal PDF salvato i trattini di «e-mail», date e codici sparivano e la ricerca non li trovava. Ora si copiano e si trovano.
- **Confronta con un'altra versione**: nelle pagine a colonne segnava quasi tutto come cambiato, anche confrontando un file con se stesso, e vedeva differenze finte nelle parole con «fi» e «fl». Ora segna solo ciò che è cambiato davvero.
- **Copiare il testo**: con lo strumento *Naviga* (N) si sceglie il testo della pagina trascinando, anche su più pagine, e si copia con Ctrl+C o con il tasto destro; doppio clic sceglie una parola, Ctrl+A tutta la pagina. Funziona anche con quello che Calamo ha letto di una scansione.
- **Vai alla pagina**: Ctrl+G, oppure un clic su «Pagina 1 di 12» in basso, e si scrive il numero.
- **Segna lettere e numeri**: un clic sul vuoto non aggiunge più un riquadro minuscolo, e un «?» scritto a mano resta anche correggendo i caratteri in fila.
- **Da un indirizzo internet**: se è quello di un PDF, di un'immagine, di un testo o di un documento Office, si apre il documento (prima usciva una pagina di caratteri senza senso).
- **Senza connessione**: aggiornamenti e download del lettore dicono in italiano che manca Internet; un download interrotto a metà non passa più per buono.
- **Firma digitale**: un certificato scaduto viene detto prima di firmare; indirizzi email sbagliati e marca temporale irraggiungibile hanno un messaggio chiaro.
- **Trascinare i file**: sulla finestra Unisci, Dividi o Più file finiscono nel suo elenco; Word, immagini e testi si convertono con un clic; sotto una domanda o durante un lavoro non cambia più il documento aperto.
- **Salvare senza sorprese**: se un altro programma ha cambiato il file nel frattempo, Calamo lo dice prima di sovrascriverlo; un documento firmato avverte anche quando si salva chiudendo la scheda.
- **Tasto destro dove si scrive**: *Taglia, Copia, Incolla, Seleziona tutto* nei campi e nel testo della pagina che si sta modificando (prima nei campi non succedeva nulla, e nel testo si apriva il menu della pagina).
- **Ctrl + rotellina** sulle miniature e sui pannelli non ingrandisce più tutta la finestra.
- **Note su più righe**: scrivendo o correggendo un commento gli a capo restano (*Maiusc+Invio*); prima correggere una nota di più righe le incollava in una sola.
- **Firma disegnata**: un tocco lascia un punto, quello della “i”.
- **Menu a tendina dei moduli**: un menu non ancora scelto si vede vuoto (prima mostrava la prima voce come se fosse scelta, e quella non si poteva scegliere) e una scelta si può togliere.
- **Chiudere mentre si scrive**: chiudendo la scheda o la finestra (anche con Alt+F4) subito dopo aver scritto in un campo o in un testo, Calamo chiede se salvare; prima quell'ultima scritta poteva andare persa.
- **Interrompi**: i lavori lunghi (rendere cercabile, esportare anche in immagini e pagina web, tradurre, stampare, elaborare più file, sostituire tutto, riconoscere i campi, confrontare) si possono fermare con un pulsante o con Esc; prima la finestra restava bloccata fino alla fine.
- **Lettura ad alta voce**: legge anche le risposte scritte nei campi di un modulo e le caselle di testo; cambiando velocità o voce ripete il paragrafo invece di saltarne uno; dopo una pausa seguita da stop non resta muta.
- **Lettura ad alta voce ed esportazione del testo**: con tre colonne la lettura saltava da una all'altra a ogni riga, e una colonna di paragrafi corti si mescolava a quella accanto. Ora le colonne si leggono una dopo l'altra.
- **Intestazioni e piè di pagina lunghi**: uscivano tagliati dai bordi della pagina. Ora si stringono un poco e, se serve, vanno a capo.
- **Riconosci i campi** nei moduli di carta: i campi prendono il nome giusto anche quando le righe da riempire sono attaccate alla scritta o il riquadro è lontano, e le caselle da una lettera (codice fiscale) diventano un campo solo, invece di sedici caselle di spunta. Funziona anche sulle pagine ruotate, sui riquadri disegnati lato per lato e nelle tabelle da compilare (etichetta e cella vuota accanto). Si riconoscono anche la provincia tra parentesi e i riquadri alti per le note, che prendono più righe. Un campo con un massimo di lettere non ne accetta di più, e un campo svuotato resta vuoto (prima tornava il testo di prima).
- **Scelta singola** nei moduli: i pulsanti nascevano già scelti, tutti insieme, e negli altri lettori PDF si accendevano insieme; eliminando una pagina il gruppo si spezzava. Ora se ne sceglie uno alla volta ovunque, e cambiando nome al gruppo lo cambiano tutti.
- **Pagine e tabelle girate di lato**: *Modifica tabella* riconosce le righe come si leggono e scrive nello stesso verso; in Word, Excel, solo testo e lettura ad alta voce la pagina viene raddrizzata (prima righe e colonne si scambiavano). Un disegno accanto alla tabella non impedisce più di aggiungere una riga.
- **Numeri di pagina e filigrane**: una filigrana lunga diventa più piccola invece di uscire dalla pagina, e le intestazioni a caratteri grandi non sono più tagliate dal bordo. Nei PDF con un ritaglio più largo del foglio quello che scrivi va dove clicchi.
- **Salva in PDF/A**: con i caratteri più comuni (Arial, Times, Courier) la copia è identica all'originale. Prima un testo coperto da un riquadro tornava visibile, l'ordine del testo cambiava e i campi in Times diventavano Arial.
- **Duplicare o copiare una pagina di modulo**: i campi della copia sono indipendenti e funzionano in ogni lettore, con un nome chiaro («Nome 2»); i collegamenti alle altre pagine restano.
- **Note**: si possono svuotare, e *Oscura* toglie anche le parole copiate nel commento di un'evidenziazione coperta solo in parte.
- **Oscurare e Gomma**: cancellavano anche pezzi delle righe sopra e sotto quella scelta. Ora tolgono solo quello che è coperto, e il riquadro nero è alto quanto le lettere.
- **Dati sensibili**: IBAN, telefoni, carte, email e nomi spezzati su due righe non erano trovati, o solo in parte, e restavano leggibili dopo l'oscuramento. Ora sono presi interi, anche con «fi» scritto come un segno solo e con l'apostrofo tipografico.
- **Trova e sostituisci**: l'apostrofo e le virgolette della tastiera trovano anche quelli tipografici (l’anno, D’Angelo). «Sostituisci tutto» cambia tutte le parole che la ricerca trova, anche con le maiuscole, che restano maiuscole.
- **Paragrafi già modificati**: se dopo una modifica la prima riga finiva in fondo al file, il paragrafo si riapriva con le righe in ordine sbagliato. Ora l'ordine è quello che si vede.
- **Parole con le lettere distanziate** (T i t o l o): si leggono, cercano, sostituiscono ed esportano come parole intere.
- Un menu aperto non viene più coperto dagli avvisi in basso nelle finestre piccole.
- **File danneggiati**: un PDF tagliato a metà si apre con le pagine che si possono leggere, dice quali mancano, e si può modificare, salvare e unire (prima le modifiche fallivano).
- **Livelli nascosti**: riparando, unendo, dividendo o estraendo pagine, quello che era in un livello spento resta spento (prima diventava visibile).
- **Confronta due versioni**: una pagina aggiunta o tolta non fa più risultare diverse tutte quelle dopo, e si vedono anche i cambiamenti di disegni, immagini ed evidenziazioni (prima diceva “Nessuna differenza”).
- **Riservatezza**: convertendo o firmando un documento restavano copie nella cartella temporanea di Windows: ora Calamo le toglie quando si chiude.
- **PDF di altri programmi**: su alcuni (i caratteri scritti una volta per tutte le pagine) aggiungere numeri di pagina o una filigrana rendeva illeggibile il testo; in altri i commenti sparivano unendo i file; i disegni tecnici con unità di misura proprie perdevano il testo in PDF/A. Corretto.
- Messaggi: singolari e plurali giusti, errori in italiano al posto di quelli in inglese.

## Novità di Calamo PDF Studio 1.7.3

**La 1.7.2 su alcuni computer non si apriva: corretto.** La libreria che collega Calamo all'OCR di Windows porta con sé una copia vecchia di una libreria di sistema di Microsoft (il runtime C++, versione 14.29). Se l'OCR partiva prima del lettore della scrittura a mano, il lettore (che vuole la 14.40 o successiva) faceva chiudere di colpo l'app; all'avvio i due partono insieme, quindi dipendeva da chi arrivava prima. Ora Calamo carica per prima la versione più recente presente sul computer, e la usano entrambi. In più il lettore viene provato prima in un processo separato: se lì si chiudesse, l'app resta aperta, legge con l'OCR di Windows e nelle Impostazioni spiega il perché. L'uso della scheda grafica della 1.7.2 è sospeso finché non potrà essere provato senza rischi.

**Scrittura a mano letta un terzo più in fretta.** Sugli stessi 8 moduli compilati a mano, rispetto alla 1.7.2 sullo stesso computer: **−34% di tempo** (da 174 a 115 secondi), e un po' più precisa (celle lette giuste dal 43,8% al 45,1%).
- **Un lettore per ogni core** del processore (fino a 6), ciascuno con il suo filo di calcolo, invece di due lettori con due fili ciascuno: le righe di una pagina vengono lette davvero in parallelo (−23%).
- **Niente seconda lettura quando non serve**: se l'OCR di Windows ha già letto una riga a mano come italiano corretto, parola per parola, il lettore dedicato non la rilegge (15% di righe in meno). Su quelle righe il lettore al massimo confermava, a volte peggiorava.

**Controllo completo dell'app, funzione per funzione.** Ogni schermata provata da utente, con screenshot, e il codice rivisto. Corretti:
- **Chiudere la finestra** (Alt+F4, barra delle applicazioni) o **riavviare per aggiornare** chiedeva di salvare solo il documento aperto, non quelli nelle altre schede: le loro modifiche andavano perse. Ora chiede per ogni scheda.
- **Ctrl+S** salvava senza l'ultima modifica in corso (il testo che stavi scrivendo o il campo del modulo appena compilato). Lo stesso per esportare e stampare.
- **Aggiornamento della versione installata**: aspettava inutilmente due minuti e poteva chiudere Calamo se lo riaprivi nel frattempo.
- **Annulla** su una pagina toglieva i collegamenti di altre pagine che puntavano a quella (per esempio un indice cliccabile) e non ripristinava le scritture a mano della pagina né le zone segnate come "non è una scritta".
- **Salvare durante la lettura** delle pagine interrompeva la lettura; cancellare, inserire o spostare pagine mentre si leggeva faceva leggere le pagine sbagliate.
- **Le correzioni imparate** in una scheda venivano cancellate da quelle imparate in un'altra.
- **Sostituisci tutto** si fermava a metà su testo invisibile (lo strato OCR delle scansioni) o ruotato.
- **Le Impostazioni** non si aprivano dalla schermata iniziale, senza un documento: ora sì (lingua, lettore della scrittura a mano, aggiornamenti).
- **Affianca**: la pagina restava allo zoom di prima e veniva tagliata a destra. Ora si adatta.
- **Presentazione**: Backspace (pagina indietro) cancellava l'oggetto selezionato.
- La barra degli strumenti usciva dalla finestra con alcuni strumenti del menu Altro ("Segna una scritta"); il menu del tasto destro a volte si chiudeva da solo; importare un certificato con lo stesso nome di un altro lo sovrascriveva; unendo o riparando un file già aperto la scheda mostrava la versione vecchia; *Rendi cercabile* annunciava il successo anche dopo un errore; le immagini delle pagine web convertite da un indirizzo senza percorso andavano perse; un salvataggio fallito lasciava un file temporaneo accanto al PDF.
- Messaggi più chiari quando la calligrafia di una pagina si sta ancora imparando o è troppo poca per impararla.

**Rilascio più sicuro.** Prima di pubblicare una versione, i test automatici ora provano anche la versione installata (non solo quella portabile), controllano che la finestra parta davvero e che il lettore della scrittura a mano si avvii: la 1.7.2 non sarebbe uscita.

## Novità di Calamo PDF Studio 1.7.2

**La scheda grafica legge la scrittura a mano.** Sui computer con una scheda grafica DirectX 12 (anche quella integrata nel processore, presente su quasi tutti i portatili), Calamo può far leggere alla scheda grafica la parte più pesante del lavoro: l'immagine di ogni riga, che è circa tre quarti del tempo del lettore. Il processore intanto scrive il testo delle righe già viste, così le due cose vanno avanti insieme.
- **Si sceglie da solo**: al primo avvio, in sottofondo, Calamo scarica la versione del lettore per la scheda grafica (87 MB, solo se la scheda c'è), controlla che la scheda dia gli stessi numeri del processore e misura chi dei due è più veloce. La scheda viene usata solo se è chiaramente più rapida (almeno il 30%); altrimenti tutto resta com'era.
- **Sicuro**: se il driver della scheda grafica dà un errore durante la lettura, Calamo continua con il processore senza perdere nessuna riga.
- **Sui computer senza scheda grafica non cambia nulla**: misurato su Windows, il processore legge alla stessa velocità di prima (differenza sotto il 2%).

**Dove va il tempo, misurato su Windows.** Leggendo una pagina di modulo compilato a mano, il lettore della scrittura a mano è circa l'85% del tempo; l'OCR di Windows meno di un secondo e il resto di Calamo un secondo e mezzo. Rispetto alla 1.6.0, sugli stessi computer dei test automatici, il testo della pagina compare dal 44% al 68% più in fretta, secondo il processore.

## Novità di Calamo PDF Studio 1.7.1

**Misurato anche su Windows.** Una pagina di modulo compilato a mano, letta dalla 1.6.0 e da questa versione sullo stesso PC Windows (i test automatici di GitHub, processore AMD):
- **testo della pagina a schermo: −49% di tempo** (da 27,5 a 14,0 secondi);
- **con la calligrafia imparata: −39%** (da 27,5 a 16,9 secondi);
- le stesse righe lette.

**Il lettore più veloce per il tuo processore.** Il lettore veloce della 1.7.0 è circa il 40% più rapido sui processori Intel, ma su alcuni processori AMD recenti il lettore di prima è già più veloce. Ora Calamo misura i due lettori una volta sola, in un paio di secondi, in sottofondo all'avvio, e usa quello più rapido sul tuo computer: non può mai andare più piano della 1.6.

## Novità di Calamo PDF Studio 1.7.0

**Scrittura a mano letta più del doppio più in fretta.** Misurato sugli stessi 8 moduli compilati a mano usati per la precisione, confrontando questa versione con la 1.6.0 sullo stesso computer:
- **testo della pagina a schermo: −58% di tempo** (da 35,1 a 14,7 secondi a pagina, 2,4 volte più veloce);
- **anche con la calligrafia imparata** (per riscrivere a mano): −48% (da 35,1 a 18,3 secondi);
- **il lettore della scrittura a mano, riga per riga: −60%** (da 0,23 a 0,09 secondi);
- **precisione invariata**: celle del modulo lette giuste 44,0% (prima 43,8%); la riscrittura con la calligrafia si rilegge un po' meglio (errore 0,49, prima 0,50).

Come:
- **Lettore veloce**: lo stesso modello, con le operazioni di ogni livello unite in una sola e i pesi compressi in modo più fedele. Si scarica da solo una volta (22 MB); finché non c'è, Calamo usa quello di prima, comunque più veloce di prima (−41% a pagina).
- **Più lettori in parallelo**: le righe di una pagina vengono preparate tutte insieme e lette da due lettori contemporaneamente (quattro sui computer con 8 o più core).
- **Il testo compare subito**: le lettere della calligrafia si imparano dopo, mentre puoi già lavorare, e senza bloccare il documento. Esportare in Word, rendere cercabile un PDF o tradurlo non perdono più tempo a imparare la calligrafia.
- **Righe già lette** non vengono rilette; le scritture della pagina si separano 35 volte più in fretta; la stessa zona della pagina non viene più analizzata due volte.

**Correzione.** Unendo una scrittura piccola a una grande (stessa penna), Calamo poteva unirla alla scrittura sbagliata o fermarsi con un errore.

## Novità di Calamo PDF Studio 1.6.0

**Più veloce.**
- **Avvio circa 6 volte più rapido**: la versione installata non si scompatta più a ogni apertura (prima estraeva circa 200 MB nella cartella temporanea prima di partire). Misurato su Windows: da 3,6 a 0,6 secondi prima che l'app sia pronta. La versione portabile resta un unico file.
- **Scorrere e ingrandire le pagine** è più fluido: le immagini delle pagine arrivano alla finestra da un piccolo server interno, raggiungibile solo da questo computer, e il visualizzatore le carica da solo, più di una alla volta. Prima ogni pagina passava come un testo di qualche megabyte che bloccava la finestra finché non era arrivato tutto.
- **Rileggere una pagina già letta** è circa 3 volte più veloce: le righe già lette non vengono rilette dal lettore della scrittura a mano.
- **Cerca dati sensibili** su un documento di 500 pagine: da 15 a 7 secondi; quando non trova nulla è circa 13 volte più veloce.
- **PDF/A**: circa un quinto più veloce sui documenti lunghi.

**Più facile da usare.**
- **Menu del tasto destro** sulla pagina (modifica, aggiungi testo, evidenzia, firma, sposta, leggi la scrittura, stampa, ruota) e sulle miniature (ruota, duplica, aggiungi una pagina vuota, stampa, elimina). Se hai selezionato del testo, c'è anche *Copia*.
- **Il pannello a destra si nasconde** con il pulsante in alto a destra o con `F6`, per lasciare tutto lo spazio alla pagina; nelle finestre strette parte già chiuso. Calamo ricorda la tua scelta.
- **All'apertura compare il pannello adatto**: *Scrittura* per una scansione, *Moduli* per un modulo da compilare, *Pagine* per gli altri documenti. Quando scegli tu un pannello, resta quello.
- **Schermata iniziale più pulita**, senza i pannelli laterali vuoti.
- **La pagina si adatta alla finestra** quando la ridimensioni (finché non cambi lo zoom tu).
- Le linguette del pannello a destra non si sovrappongono più nelle finestre strette, i suggerimenti dei pulsanti non escono più dallo schermo e gli avvisi non si accumulano (al massimo tre, niente più "Aperto …" a ogni documento).

## Novità di Calamo PDF Studio 1.5.2

**Esportazione vera, anche dalle scansioni.** Word, Excel, PowerPoint, pagina web e testo non mettono più la pagina come un'unica immagine:
- le pagine scansionate vengono **lette in automatico** prima di esportare (con la barra di avanzamento);
- il **testo** diventa testo modificabile, le **tabelle** diventano tabelle vere (righe e colonne prese dalla griglia disegnata sul foglio, anche se storta o ondulata), le **immagini e la grafica** (timbri, loghi, segni) vengono ritagliate a parte con lo sfondo trasparente;
- in PowerPoint e nella pagina web lo sfondo resta la carta della scansione, ma senza le scritte, che stanno sopra come testo.

**Lettura più precisa, frase per frase.** Provata su 8 foto dello stesso modulo compilato con grafie diverse (le più difficili scritte apposta male):
- le righe vengono tagliate sui **bordi delle celle**: le parole di due colonne vicine non si mescolano più in una sola frase;
- **punteggiatura e date** sistemate (spazi prima e dopo virgole e punti, apostrofi, "I'" letto al posto di "l'", date come 18/02/2024);
- il lettore della scrittura a mano non inventa più **parole inglesi** o sequenze ripetute quando la grafia è illeggibile;
- celle lette correttamente: dal 34% al 44% in media (sui moduli scritti in modo leggibile dal 50–70% fino all'88%); parole trovate dal 45% al 50%, parole giuste fra quelle lette dal 41% al 52%.

**Ridimensiona ogni elemento.** Passando sopra un testo, una scritta, una tabella, un disegno, un'immagine o un campo compare una maniglia nell'angolo: trascinala per ingrandire o rimpicciolire (le proporzioni restano, Maiusc per cambiarle). Il testo cambia dimensione del carattere e resta modificabile.

**Elementi dentro le tabelle.** Su una scansione non ancora letta, ogni scritta di una cella e ogni segno (un cerchio, una firma, un timbro) si prende da solo; la tabella intera si prende dal bordo.

**Stampa con tre possibilità**: *Stampa…* (con la finestra delle impostazioni), *Stampa tutto subito* e *Stampa questa pagina subito* sulla stampante predefinita, senza finestre.

**Niente più blocchi e chiusure improvvise.**
- La libreria dei PDF non è fatta per lavorare da più parti contemporaneamente: lettura in sottofondo, miniature ed esportazioni ora fanno a turno. Era la causa dei crash casuali.
- Chiudere la finestra con un documento modificato poteva bloccare l'app.
- Le pagine molto grandi vengono disegnate a una risoluzione limitata (prima potevano esaurire la memoria); le pagine lontane da quella che guardi liberano la memoria.
- Se succede comunque un errore grave viene scritto in `errori.log` nella cartella dei dati di Calamo.

**Correzioni.** Un'immagine spostata o ridimensionata due volte poteva sparire.

## Novità di Calamo PDF Studio 1.5.1

**Audit completo: ogni funzione provata come un utente, con screenshot, e spinta al limite** (documenti da 500 e 3000 pagine, scansioni da 77 MB, moduli con 600 campi, input sbagliati di proposito).

**Molto più veloce sui documenti grandi** (500 pagine):
- **Cerca dati sensibili**: da oltre 6 minuti (l'app sembrava bloccata) a circa 7 secondi; l'elenco mostra i primi 300 risultati ma vengono oscurati tutti.
- **Salva**: da 15–60 secondi a meno di un secondo (l'unione degli oggetti doppi, lentissima sui file grandi, ora si fa solo sui documenti piccoli).
- **Modificare, ruotare o ritagliare una pagina** di un documento con segnalibri: da circa 2 secondi a 0,05 (l'annulla salva solo la pagina cambiata).
- **Esporta in testo**: da 12 a meno di un secondo. **PDF/A**: circa 4 volte più veloce, con la barra di avanzamento.
- Le **scansioni** arrivano a schermo in JPEG invece che in PNG: fino a 5 volte meno dati per pagina, scorrimento e zoom più fluidi.
- La **memoria dell'annulla** ha un limite: 12 operazioni su una scansione da 77 MB occupavano quasi 1 GB, ora al massimo 400 MB (le copie più vecchie vengono scartate).

**Correzioni.**
- Un rettangolo o una freccia disegnati sopra una tabella venivano presi per linee della tabella: *Modifica tabella* ed *Esporta in Excel* sbagliavano righe e colonne.
- Il testo scritto nei campi dei moduli compariva come testo modificabile con *Modifica* (modificarlo scriveva testo sotto il campo) e poteva diventare un segnalibro.
- Passando da un documento grande a uno piccolo comparivano errori "page … not in document".
- Dopo aver chiuso la ricerca o la finestra Strumenti, Ctrl+O e le altre scorciatoie non funzionavano più; ora le scorciatoie con Ctrl funzionano da qualsiasi campo.
- F5 non avviava la presentazione se il cursore era in un menu a tendina.
- La barra dei suggerimenti copriva l'inizio della pagina e la barra di ricerca si sovrapponeva ad essa.
- Trascinando una miniatura verso il bordo, l'elenco delle pagine ora scorre da solo (prima non si poteva portare una pagina oltre la parte visibile).
- Pagine da estrarre scritte male e protezione senza password ora vengono segnalate subito, prima di chiedere dove salvare.
- Messaggi più chiari ("1 pagina" invece di "1 pagine", OCR di Windows non disponibile) e niente più notifiche uguali ripetute.

**Test.** `tools/stress_test.py` misura i tempi di ogni operazione sui documenti grandi; i nuovi casi trovati dall'audit sono nei test automatici.

## Novità di Calamo PDF Studio 1.5.0

**Tutti gli strumenti dei grandi programmi per PDF, più facili da trovare.**
- **Strumenti** (Ctrl+K): una finestra con tutte le funzioni divise per argomento e una casella di ricerca ("comprimi", "firma", "word"…). Se una funzione lavora su un documento e non ne hai aperto nessuno, Calamo ti chiede prima quale.
- **Schermata iniziale** con le attività più comuni: modifica, unisci, dividi, comprimi, converti, PDF in Word, compila, firma.
- **Barra più semplice**: gli strumenti principali hanno il nome sempre visibile, gli altri sono nel menu **Altro**. Sotto la barra un **suggerimento** spiega come si usa lo strumento scelto.
- **Pannelli a destra riordinati**: Scrittura, Pagine, Moduli, Sicurezza, Documento, Commenti. Impostazioni e guida nei pulsanti ⚙ e ? in alto; guida rinnovata.

**Moduli.** Compila i campi direttamente sulla pagina (Compila, tasto C); crea campi di testo, caselle, scelte, menu a tendina e spazi per la firma trascinando un riquadro; **Riconosci i campi** trova da solo righe, puntini e caselle di un modulo pensato per la carta e li rende compilabili, con il nome preso dal testo accanto; **Appiattisci** campi e commenti.

**Firma digitale con certificato** (PAdES): con un file `.p12`/`.pfx` o con un certificato personale creato in Calamo, in un nuovo riquadro o in un campo firma già presente, con marca temporale facoltativa. **Verifica firme**: chi ha firmato, quando, e se il documento è cambiato dopo la firma. Salvare sopra un PDF firmato ora avvisa che le firme non sarebbero più valide.

**Pagine.** Ritaglia trascinando un riquadro, togliendo dei millimetri o solo i margini bianchi; cambia formato (A4, A3, A5, Lettera, Legale); più pagine per foglio e **opuscolo** da piegare; **segnalibri** nella barra a sinistra (anche creati dai titoli); **collegamenti** a siti web o ad altre pagine.

**Documento.** Proprietà (titolo, autore, oggetto, parole chiave, lingua); **verifica** PDF/A e accessibilità con il pulsante per sistemare ogni punto; copia **PDF/A** per l'archiviazione e gli uffici pubblici; numerazione **Bates**; **bianco e nero**; togli la **password** (copia o documento aperto).

**Esporta** anche in **PowerPoint** (testo modificabile sopra lo sfondo della pagina), **pagina web** e **testo**. **Stampa** con Ctrl+P. **Ripara** i PDF danneggiati. **Elabora più file insieme**: comprimi, numera, filigrana, ruota, proteggi o togli la password, PDF/A, appiattisci, bianco e nero, ripara.

**Correzioni.** Un PDF aperto con la password veniva salvato senza protezione: ora resta protetto con la stessa password e gli stessi permessi (anche dopo Annulla). Salvare un documento senza modifiche non riscrive più il file.

## Novità di Calamo PDF Studio 1.4.2

**Trascina qualsiasi elemento della pagina.** Con lo strumento *Modifica* (o *Oggetti*) si prende e si sposta ogni cosa, non solo le scritte:
- **disegni e tabelle** fatti di linee e riquadri: la tabella si prende dal bordo e si porta dietro tutto il suo testo, che resta modificabile;
- **immagini** e **campi dei moduli** compilabili;
- **note, forme, firme e timbri** anche senza cambiare strumento;
- sulle **scansioni**, la grafica dell'immagine (un timbro, un logo, un riquadro, una linea): Calamo la stacca dalla carta, ricostruisce la carta sotto (con la sua grana) e la riappoggia dove la lasci, con i suoi colori.
Funzionano anche le guide magnetiche, l'allineamento di più elementi (Maiusc+clic) e Ctrl+Z.

**Riscrittura a mano più leggibile sui moduli difficili.**
- Calamo ora **misura** quanto è leggibile ciò che riscrive: il lettore della scrittura a mano rilegge la frase composta e la confronta con quella chiesta. Fra alcune composizioni possibili sceglie quella che si legge meglio (anche per l'anteprima).
- **Impara solo dalle righe sicure**: una riga che il lettore e l'OCR leggono in modo diverso, o misurata male (due righe di una cella fitta lette come una), non insegna più lettere sbagliate.
- Le righe di una cella fitta che l'OCR leggeva come una sola vengono **separate** e lette una per una.
- Le linee della tabella che attraversano le lettere non finiscono più dentro le lettere imparate.
- **Corsivo legato**: i tagli tra le lettere sono scelti tutti insieme, tenendo conto della larghezza di ogni lettera (come la scrive quella persona, o come la segni tu con *Segna lettere*) e di dove passa meno inchiostro. Gli esempi di una lettera molto diversi dagli altri (o da quelli segnati da te) vengono scartati.
- La stessa persona non viene più divisa in tante "scritture" per poche righe scritte un po' diverse.
- Sui cinque moduli reali di prova l'errore di rilettura delle frasi riscritte scende in media da 0,50 a circa 0,35 (0 = letta perfettamente). I moduli scritti in fretta e molto fitti restano i più difficili: lì *Segna lettere* fa la differenza.

**Stampato o a mano: decidi tu nei casi dubbi.** Se alcune righe sembrano stampate dentro una scrittura a mano (o il contrario), il pannello *Scrittura* lo segnala con **Mostra**, **Separa** e **Vanno bene così**.

**Controlli su Windows reale.** I test automatici ora provano anche il trascinamento col mouse vero (anche delle pagine fra due documenti affiancati), la traduzione online, la stampa in PDF con Word dove c'è e le voci di sistema per la lettura ad alta voce.

## Calamo PDF Studio 1.4.1

**Un aspetto più sobrio e professionale.**
- Niente più pulsanti dorati con sfumature e aloni luminosi: il pulsante principale è a tinta unita (chiaro sul tema scuro, scuro sul tema chiaro), gli altri sono piatti con bordi sottili.
- Colori grafite neutri con un solo accento blu inchiostro, usato solo per selezione e focus.
- Logo e titoli a tinta unita, niente testo sfumato né sfondi con bagliori; menu e riquadri non più trasparenti e sfocati.
- Titoli delle sezioni in caratteri normali invece che in maiuscolo spaziato, angoli meno arrotondati, ombre più leggere.
- Schermata iniziale più essenziale, con le funzioni in un elenco invece che in schede.

**Correzioni dopo un controllo completo dell'app, schermata per schermata.**
- Con più documenti aperti in schede, la barra delle opzioni degli strumenti (Annota, Firma, Oggetti) e l'inizio della pagina finivano in parte sotto le schede: ora restano sempre visibili, su una sola riga.
- Con la finestra stretta (fino a 1000 px) i pulsanti di chiusura, "Esporta" e il pannello di destra non vengono più tagliati: "Leggi scrittura" ed "Esporta" diventano icone.
- Le schede del pannello di destra non si toccano più; corretto "1 pagine su 3 diverse" nel confronto; niente più bordo di selezione sui pulsanti dopo un clic.
- **Scrivere a mano più pulito**: le lettere imparate non contengono più pezzi delle lettere vicine (scrittura inclinata), il piccolo stampato dei moduli o macchioline della scansione; le parole lette male non vengono più riusate tali e quali, e le sillabe si riusano solo dove il taglio tra le lettere è sicuro. Su moduli reali le frasi nuove escono molto più leggibili.

## Calamo PDF Studio 1.4.0

**Tutti gli strumenti per lavorare sui PDF, oltre alla scrittura a mano.**

**Più documenti insieme**
- **Schede**: ogni PDF si apre in una sua scheda sopra la pagina (aprirne uno nuovo non chiude quello attuale). Ctrl+Tab passa alla successiva, Ctrl+W chiude; alla chiusura Calamo chiede di salvare ogni documento modificato.
- **Affianca**: il pulsante in alto nella colonna delle pagine mostra le pagine di un altro documento aperto; trascina le pagine da una colonna all'altra per copiarle tra i due PDF.

**Rendi cercabile (OCR)** (scheda *Documento*)
- Calamo legge tutte le pagine scansionate, anche la scrittura a mano, e aggiunge un testo invisibile al posto giusto: il PDF diventa cercabile e il testo si può copiare, anche in altri programmi.

**Converti**
- **In PDF**: Word, Excel, PowerPoint, immagini e foto (raddrizzate), pagine web (anche da indirizzo), testo. Con Microsoft Office o LibreOffice installato l'impaginazione è identica; senza, Calamo converte da solo testo, titoli e tabelle di Word ed Excel. Più file diventano un unico PDF.
- **Da PDF a immagini**: PNG o JPG, alla qualità che serve.

**Tabelle modificabili** (scheda *Pagina*)
- Cambia il testo delle celle con il carattere della tabella (va a capo o si stringe nella cella), **aggiungi** una riga sotto quella scelta o **togline** una: le righe sotto scorrono, il bordo della tabella si allunga o si accorcia e il testo sotto la tabella si sposta.

**Griglia, guide e allineamento** (strumento *Oggetti*)
- **Guide magnetiche**: mentre trascini, testi e oggetti si agganciano ai bordi e ai centri degli altri e al centro della pagina.
- **Griglia con righello** in centimetri (aggancio ogni 0,5 cm).
- **Maiusc+clic** per scegliere più elementi: allineali (sinistra, centro, destra, alto, centro, basso) o distribuiscili a distanze uguali; un elemento solo si allinea alla pagina.

**Traduci** (scheda *Documento*)
- Crea una copia tradotta in un'altra lingua in una nuova scheda: ogni testo viene riscritto nel suo riquadro con il suo carattere (più piccolo se la traduzione è più lunga) e la scrittura a mano letta da Calamo con la stessa calligrafia. Serve la connessione a internet (servizio di Google, oppure MyMemory se Google non risponde).

**Leggi e presenta**
- **Lettura ad alta voce** con le voci di Windows: legge la pagina nell'ordine giusto (anche a due colonne e la scrittura a mano letta), evidenzia la frase letta e prosegue con le pagine successive; velocità e voce regolabili.
- **Presentazione a schermo intero** (F5): una pagina alla volta, frecce o clic per andare avanti, Esc per uscire.

**Unisci e dividi PDF interi** (pulsante nella barra o nella schermata iniziale, anche senza documento aperto)
- **Unisci** più PDF in un nuovo file: li metti in ordine trascinandoli, per ognuno puoi prendere solo alcune pagine ("1-3, 5"), puoi aggiungere il documento aperto con le sue modifiche. Ogni file diventa un segnalibro, e i segnalibri dei file restano.
- **Dividi** un PDF in più file: ogni N pagine, per intervalli ("1-3, 4-6, 7-"), una pagina per file, un file per capitolo (segnalibri) o in file al massimo di N MB (per le email).

**Prendi e trascina gli elementi della pagina**
- Con **Modifica** (M) o **Oggetti** (O) premi su un testo e trascinalo: viene spostato con il suo carattere, la sua dimensione e il suo colore, e resta modificabile e cercabile. Un clic senza trascinare continua a modificarlo.
- Lo stesso vale per le **scritte delle scansioni** (a mano o stampate, lette da Calamo): si spostano solo le lettere; la carta, l'evidenziatore o la tabella sotto restano dove sono, e al loro posto la carta viene ricostruita.
- Firme, immagini (anche quelle già presenti nel PDF), note e forme si trascinano con **Oggetti**.

**Pagine**
- **Riordina** trascinando le miniature a sinistra.
- **Inserisci** altri PDF dopo la pagina corrente, **duplica** una pagina, **estrai** pagine in un nuovo PDF (es. "1-3, 5"), **elimina** più pagine insieme (scheda *Pagina*).

**Annota** (tasto A)
- **Evidenzia, sottolinea e barra** trascinando sul testo: il segno segue le righe, anche sulla scrittura a mano letta da Calamo e sulle scansioni.
- **Note** (clicca dove lasciarla), **rettangoli, ellissi e frecce**, in 7 colori.
- Nuova scheda **Commenti**: tutti i segni e le note del documento, con salto alla pagina, modifica del testo ed eliminazione.

**Firma e immagini** (tasto F)
- **Disegna la firma** con mouse o penna, oppure **prendila da una foto**: lo sfondo della carta viene tolto e resta solo l'inchiostro. Le firme restano salvate per i prossimi documenti; si mettono con un clic.
- **Inserisci immagini** con un clic sulla pagina.
- Strumento **Oggetti** (tasto O): sposta, ridimensiona (in proporzione), ritaglia, sostituisci ed elimina firme, immagini (anche quelle già presenti nel PDF), note e forme; doppio clic su una nota per riscriverla.

**Oscura** (tasto X)
- Trascina su un'area: testo e immagini sotto vengono **eliminati davvero** dal PDF, non solo coperti.
- Scheda *Documento*: **cerca e oscura in un colpo** codici fiscali, IBAN, email, telefoni, carte di credito e qualsiasi testo (es. un nome), anche nella scrittura a mano letta; volendo toglie anche autore e proprietà del file.

**Documento**
- **Intestazione, piè di pagina e numeri di pagina** con le variabili {n}, {N}, {data}, {file}; **filigrana** (es. BOZZA) con colore e trasparenza.
- **Confronta con un'altra versione**: le differenze vengono segnate sulla pagina e il testo aggiunto/tolto elencato pagina per pagina; per le scansioni il confronto è sull'immagine.
- **Copia leggera** (immagini ricompresse, tre livelli di qualità) e **copia protetta** con password di apertura e limiti a stampa, copia e modifiche.
- I PDF protetti da password ora si aprono: Calamo chiede la password.

**Correzioni**
- Il testo scritto o modificato *dopo un salvataggio* poteva risultare illeggibile quando lo si copiava o cercava (a vista era giusto): ora resta sempre corretto.
- Gli spazi del testo scritto da Calamo con i font di Windows (Arial, Times, Calibri…) venivano registrati come "spazi non separabili": copiando il testo o cercando più parole insieme non si trovava nulla. Ora sono spazi normali.
- La ricerca trova anche le parole scritte con legature tipografiche ("ﬃ", "ﬂ"), comuni nei PDF fatti da Word.
- Un evidenziatore giallo molto acceso veniva scambiato per inchiostro, e riscrivendo una scritta evidenziata il giallo spariva: ora resta.

## Calamo PDF Studio 1.3.2

**Si modificano solo le lettere, lo sfondo resta com'era.**
- Quando riscrivi una scritta, Calamo riconosce pixel per pixel quali sono le lettere e quali lo sfondo: carta, evidenziatore, bordi delle tabelle, righe del quaderno, sottolineature.
- Viene ricostruito solo il posto delle lettere: l'**evidenziatore continua** (anche dove finisce a metà parola), le **tabelle non si deformano** e le righe che attraversavano le lettere proseguono.
- Il nuovo testo resta **dentro la sua cella**: se è più lungo va a capo nella cella o viene stretto, senza superare il bordo.
- Le lettere imparate dalla pagina e la misura della riga non includono più pezzi di bordi o di sottolineature.
- Funziona anche quando il riquadro letto è più piccolo della scritta (lettere alte, code, pagine ruotate): vengono tolte le lettere intere, e il testo nuovo ha la grandezza della scritta vera, non del riquadro.
- Corretto un difetto della 1.3.1: il lettore scambiava le aste alte delle lettere (l, t) per bordi di tabella.

## Calamo PDF Studio 1.3.1

**Correggere cosa Calamo considera scrittura.**
- **"Non è una scritta"**: nel riquadro di una riga c'è il cestino. La riga sparisce e non viene più proposta, anche rileggendo la pagina (Ctrl+Z per ripristinarla).
- **Segna scritta** (tasto R): trascina un riquadro intorno a una scritta che Calamo non ha riconosciuto. Viene letta e aggiunta alla scrittura della persona che l'ha scritta; se non si riesce a leggerla, scrivi tu cosa c'è. Le scritte segnate restano anche rileggendo la pagina.

**Moduli e tabelle scritti a mano.**
- I bordi delle tabelle vengono riconosciuti anche se disegnati a mano o storti nella foto, e non vengono più letti come lettere ("I", ")").
- Ogni cella viene letta da sola: niente più testi di celle vicine uniti, né righe diverse della stessa cella mescolate.
- Il lettore della scrittura a mano riceve righe ripulite (sfondo della carta appiattito, senza pezzi delle righe sopra e sotto) e legge anche l'inchiostro che l'OCR di Windows non ha letto.
- Trattini e pezzi di bordo isolati non vengono più proposti come scritte.
- Il lettore si scarica anche da un mirror alternativo quando HuggingFace non è raggiungibile.

## Calamo PDF Studio 1.3.0

**Un lettore dedicato alla scrittura a mano.**
- Nelle Impostazioni puoi scaricare (una sola volta, circa 60 MB) un modello che legge le righe scritte a mano molto meglio dell'OCR di Windows; poi funziona offline. Nei test sbaglia il 3% dei caratteri contro il 44% dell'OCR di Windows.
- Un **dizionario italiano** corregge gli errori tipici di lettura ("Ottinoo" → "Ottimo", "effro" → "entro") senza stravolgere nomi e cognomi.
- Quando correggi una parola, la stessa correzione viene proposta nelle altre righe della **stessa persona**.
- Le scansioni **storte** vengono raddrizzate prima della lettura.
- La lettura delle pagine avviene **in background**: puoi continuare a lavorare e interromperla dalla barra in basso.
- **Ricerca tollerante**: cercando un nome trovi anche le righe a mano lette con qualche lettera sbagliata (evidenziate con il bordo tratteggiato).

**Scrivere a mano in modo più naturale.**
- **Paragrafi**: Maiusc+Invio va a capo; il testo lungo continua sulle righe sotto, con l'interlinea di quella persona, solo dove la pagina è libera.
- Le lettere vengono scelte e allineate perché il tratto di uscita di una si colleghi all'entrata della successiva.
- La scrittura cancellata viene coperta **ricostruendo la carta** (righe del quaderno, ombre, grana della scansione) invece che con un rettangolo di colore; vale anche per la gomma.
- **Unisci e dividi le scritture**: trascina una scrittura su un'altra se sono la stessa persona, o dividila in due se ne mescola due.

**Più veloce.** L'annulla salva solo la pagina modificata (molto più leggero sui documenti lunghi) e la lettura di una pagina è più rapida.

**Coerenza tra le scritture.**
- **Più persone sullo stesso foglio**: Calamo separa le righe scritte da persone diverse (colore dell'inchiostro, spessore del tratto, inclinazione, dimensione) e i caratteri stampati. Ogni riga viene riscritta solo con le lettere della *sua* scrittura: niente più calligrafie mescolate. Ogni persona ha un colore sulla pagina; nel riquadro della riga puoi spostarla in un'altra scrittura se serve.
- **Stampato o a mano, deciso per tutta la scrittura**: se una scrittura viene presa per stampata (o viceversa), la correggi una volta e vale per tutte le sue righe.
- **Stesse dimensioni e stessa linea**: le lettere sono misurate rispetto alla linea di base e all'altezza delle minuscole, e il testo nuovo si appoggia esattamente sulla riga che sostituisce, con la stessa altezza.
- **Parole e sillabe riusate**: se la frase nuova contiene parole o pezzi di parola già scritti da quella persona, viene usato il tratto originale, con i collegamenti naturali tra le lettere.

**Stampato identico alla scansione.**
- Lo stampato riscritto ora usa le lettere ritagliate dalla scansione stessa (stesso carattere, spaziatura, colore e sfocatura); per le lettere che mancano sceglie il font di sistema più simile, con lo stesso spessore. Resta cercabile come prima.

**Lettura più completa.**
- Una seconda lettura con contrasto migliorato recupera la scrittura chiara (matita, penne scariche, ombre delle foto fatte col telefono).
- L'inchiostro che resta illeggibile viene segnato in arancione: cliccalo e scrivi cosa c'è.

**Altro**
- Le scorciatoie da tastiera tornano a funzionare dopo aver chiuso un riquadro con Esc.

### Download
- **CalamoPDF-Setup-1.4.1.exe** — installer per Windows.
- **CalamoPDF.exe** — versione portabile.

Chi ha già una versione precedente riceve questa in automatico.
