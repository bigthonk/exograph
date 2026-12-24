"""The words that the server's search looks for in notes (contract 3.1 and row 108).

`fixtures/note-words.json` holds this and the server to one table. ../decision-record uses it too.
"""

import unicodedata

ENDS = ".,;:?!…–—。，、；：？！؟،؛"   # what ends a word of a sentence, or a part of the sentence
QUOTES = "\"'`“”„‘’‚«»‹›"
CLOSES = {"(": ")", "[": "]", "{": "}", "（": "）", "「": "」"}
OPENS = {close: open_ for open_, close in CLOSES.items()}


def partners(word):
    """For the place of each bracket in a word, that of the one it belongs to, if there is one."""
    waiting, found = {open_: [] for open_ in CLOSES}, {}
    for at, c in enumerate(word):
        if c in CLOSES:
            waiting[c].append(at)
        elif c in OPENS and waiting[OPENS[c]]:
            other = waiting[OPENS[c]].pop()
            found[at], found[other] = other, at
    return found


def bare(word):
    """A word without the punctuation that a sentence puts around it, which is how the server
    looks for it in notes (contract 3.1). The dot of `.env` and the brackets of `f()` stay."""
    partner, low, high = partners(word), 0, len(word) - 1   # what is left is word[low:high + 1]
    while low <= high:
        first, last = word[low], word[high]
        if partner.get(high, -1) < low if last in OPENS else last in ENDS + QUOTES:
            high -= 1
        elif partner.get(low, high) >= high if first in CLOSES else first in QUOTES + "¿¡":
            low += 1
        else:
            break
    return word[low:high + 1]


def written(query):
    """The words of a query as they are written: whitespace and control characters separate them."""
    return "".join(" " if unicodedata.category(c) == "Cc" else c for c in query).split()


def words_of(query):
    """The words of a query without the punctuation of a sentence, unless there is nothing else
    (contract 3.1)."""
    return [w for w in map(bare, written(query)) if w] or written(query)
