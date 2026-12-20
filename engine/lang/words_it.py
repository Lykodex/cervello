"""Italian word data: stop words, built-in sensitive folder words, and the
-e nouns the stemmer must keep apart from the -a nouns (``pesce`` / ``pesca``).

Written plainly (accents and capitals allowed); the language unit folds them.
Everything here is invented from general language knowledge.
"""

from __future__ import annotations

# Words that carry no weight in a search: articles, prepositions (simple and
# joined), pronouns, demonstratives, auxiliary verb forms, conjunctions and a
# few very common adverbs. Elided forms (``dell'``) arrive as ``dell`` because
# the tokenizer splits at the apostrophe.
STOPWORDS_IT = """
il lo la i gli le l un uno una
di a da in con su per tra fra
del dello della dei degli delle dell
al allo alla ai agli alle all
dal dallo dalla dai dagli dalle dall
nel nello nella nei negli nelle nell
sul sullo sulla sui sugli sulle sull
col coi
d c m t s v po
io tu lui lei noi voi loro egli ella esso essa essi esse
mi ti ci vi si me te se ne
mio mia miei mie tuo tua tuoi tue suo sua suoi sue
nostro nostra nostri nostre vostro vostra vostri vostre
questo questa questi queste quest quello quella quelli quelle quell quel quei quegli
codesto codesta
che chi cui qual quale quali quanto quanta quanti quante cosa cos
ciò
ogni alcun alcuno alcuna alcuni alcune nessun nessuno nessuna
tutto tutta tutti tutte
sono sei è siamo siete era eri eravamo eravate erano fui fu fummo foste furono
sarò sarai sarà saremo sarete saranno sarei saresti sarebbe saremmo sareste sarebbero
sia siano siate fossi fosse fossimo fossero essere essendo
ho hai ha abbiamo avete hanno avevo avevi aveva avevamo avevate avevano
ebbi ebbe ebbero avrò avrai avrà avremo avrete avranno avrebbe avrebbero
abbia abbiate abbiano avuto avuta avuti avute avendo avere
sto stai sta stiamo stanno stava stavano stare
posso puoi può possiamo potete possono devo devi deve dobbiamo dovete devono
e ed o od ma se anche però perché poiché quindi dunque mentre né neppure
nemmeno oppure cioè ovvero come quando dove così più meno molto troppo poco
già ancora sempre mai non no sì qui qua lì là allora poi
dopo prima durante senza sotto sopra verso presso contro entro oltre
ad
"""

# Words that name a sensitive folder (list narrowed by the product owner,
# 2026-12-09): passwords and secrets, private and personal, identity,
# money, tax, invoices, clients, salary. One entry per line; an entry of two
# words is a phrase (consecutive words). Matching is by whole word, so
# singular, plural and genders are listed. Health, bank, law and the like are
# not in the list: those notes stay searchable unless the user adds them.
SENSITIVE_IT = """
password
credenziale
credenziali
segreto
segreta
segreti
segrete
riservato
riservata
riservati
riservate
privato
privata
privati
personale
personali
privacy
identità
cassaforte
casseforti
finanza
finanze
tassa
tasse
imposta
imposte
fattura
fatture
cliente
clienti
stipendio
stipendi
busta paga
buste paga
"""

# -e nouns (and a few adjectives) whose singular ends in -e and whose plural in
# -i. The stemmer folds plain -e/-a endings into one class (``case`` = ``casa``),
# so these are listed to keep ``pesce`` away from ``pesca``.
E_NOUNS_IT = """
pesce cane nome notte parte fine mese padre madre fiore mare sole voce croce sede legge
luce pelle classe fase base frase chiave carne gente fame fiume ponte monte nave neve
cantiere ingegnere infermiere mestiere bicchiere corriere
verde grande dolce forte breve lieve serie specie
pallone cartone bottone padrone leone salone limone melone sapone
"""
