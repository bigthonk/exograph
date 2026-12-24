# The words of a question

- Date: 2026-12-24
- Decided by: the pull request that fixes issue #626 ("A question mark makes Search find
  nothing"), filed by the integration checker; open to review there
- Status: in effect from that merge; contract section 3.1 and row 108

## Why

"When does Kestrel launch?" is the question that the README tells a new user to ask.
Search found the two Kestrel lines for `When does Kestrel launch` and nothing for the
same words with the question mark. Only white space and control characters separated
words, so `launch?` was a word that no line holds. `Kestrel?`, `(Kestrel launch)` and
`"Kestrel launch"` found nothing either, and the advice to try fewer words does not
help with one word.

## Decision

1. **In mode `words`, notes are searched for the words without the punctuation that a
   sentence puts around them.** Off the end of a word go `. , ; : ? ! …`, the dashes `–`
   and `—`, the Chinese and Japanese `。，、；：？！`, the Arabic `؟`, `،` and `؛`, and a closing
   bracket that nothing in the word opens. Off its start go `¿`, `¡` and an opening
   bracket that nothing in the word closes. Backticks and the
   quotation marks `" ' “ ” „ ‘ ’ ‚ « » ‹ ›` go off both ends, and so does a pair of
   brackets around the whole word. Brackets are `( )`, `[ ]`, `{ }`, `（ ）` and `「 」`.
2. **What belongs to a name stays:** the dot of `.env`, the brackets of `f()`, `a[0]` and
   `f(`, whatever is inside a word, as in `kestrel.io` and `Sam's`, and every other sign,
   as in `C++`, `@sam` and `--force`.
3. **Punctuation alone is no word**, unless the query has nothing else. `?` still finds
   the lines with a question mark.
4. **A line that holds the word as written still matches.** A word without its
   punctuation is a piece of that word, which the native rewrite proves, so a search that
   found lines with every word finds those and maybe more. Where no line held every word
   as written and one does now, the answer is that full match in place of the partial one,
   as for the query without punctuation. `words` and `matched` of a partial match count
   the words searched for, so which lines hold half of them can change too: `Kestrel` and
   `Kestrel?` were two words and are one. The limits on a query, 4,096 bytes and 64 different words, are
   still those of the query as written.
5. **Code, commit messages and diffs are searched for the words as written**, as before.
   Punctuation says something there: `name:`, `fix:` and `x?` are not `name`, `fix` and
   `x`. So are notes in the modes `literal` and `regex`, for whoever means the sign.
6. **The original does not change** (`2026-12-23-freeze-the-original.md`). The difference
   is `exo_tools/18` in `fixtures/compat/differences.json`.

Searching a second time without the punctuation, only when nothing matched, was the other
way. It would leave `Kestrel?` with the one line that ends in "Kestrel?" and hide the
answer that stands beside it.

No tool's arguments change and no member is new.

## Where to change it

`sentence_words` in `rattle/rust/crates/exo_text/src/plan.rs` and
`rattle/rt/crates/exo_text/src/plan.rt` holds the rule, and `in_notes` of each `search`
says where it applies. The web UI marks the same words (`ui/src/search/words.ts`), and
`examples/current-answer` counts them. `fixtures/note-words.json` is the table that the
tests hold the rewrite, the UI and the example to.
