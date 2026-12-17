"""English word data: stop words. Contractions appear as the tokenizer
produces them (apostrophes removed: ``don't`` -> ``dont``; the possessive
``'s`` is already gone, so ``it's`` arrives as ``it``)."""

from __future__ import annotations

STOPWORDS_EN = """
a an the
and or but nor so yet if then than that because as while although though
of at by for with about against between into through during before after above below
to from up down in out on off over under again further once
is am are was were be been being
have has had having do does did doing done
i me my mine myself we us our ours ourselves you your yours yourself yourselves
he him his himself she her hers herself it its itself they them their theirs themselves
this these those who whom whose which what when where why how
can could may might must shall should will would
not no
all any both each few more most other some such own same only just very too also
here there
dont doesnt didnt isnt arent wasnt werent hasnt havent hadnt wont wouldnt shouldnt
couldnt cant cannot mustnt mightnt neednt im ive youre youve youll youd theyre theyve
theyll weve lets thats whats theres heres
"""

# Sensitive folder words that apply whatever the language (product owner,
# 2026-12-09). One entry per line.
SENSITIVE_EN = """
private
secret
secrets
password
passwords
credential
credentials
"""
