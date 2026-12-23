# Proposed wording for the next contract review

**A proposal, not a decision.** It changes no behaviour, argument or answer, and nothing in
`docs/CONTRACT.md` or `docs/contract/tools-v2.json` has been edited. Each row describes what
the server does today, as `run.py` checks unless the row says otherwise.

| Where | Now | Proposed | Why |
|---|---|---|---|
| `CONTRACT.md` 3, filter table, `since`, `until` for notes | the line's own date | the line's observation date, else its stamp date | "Own date" does not say which of three dates it is. A line said in February and written in March is not found by `since` 1 March |
| `CONTRACT.md` 3, filter table, `as_of` for notes | lines valid on that date | lines valid on that date, by the vault as last indexed | The present wording can be read as the vault as it was on that date |
| `CONTRACT.md` 3.1, a new item after "Points in history" | | **Dates of a note line.** A line has an observation date (`date`), an effective range (`valid`) and a write date (`written`). `since` and `until` select by the first, or by the third on a line without the first, and `as_of` by the second. No argument selects by the write date of every line: what the notes said on an earlier day is not a question a tool answers. | The three are defined in 4.2, but nowhere does it say which argument reads which |
| `CONTRACT.md` 3.1, `read` | The lines that replace a superseded line hold from their own date. | Unless it has an `@effective` end of its own, a superseded line stops holding at the earliest start among the lines that replace it (4.2). `as_of` does not apply to a note and is refused with `invalid_argument`: no tool serves an earlier version of a note. | "Their own date" again; and the refusal is only in `docs/ASSUMPTIONS.md` |
| `CONTRACT.md` 4.2, Validity | else the start of the first line that supersedes this one (section 4.4), else open | else the earliest start among the lines that supersede this one (section 4.4), whenever they were written, else open. A superseding line with no `valid_from` counts as starting on its stamp date for this, and has no validity of its own; with no stamp either, it closes nothing | A correction written later changes `valid.to` of an older line, and "first" could mean first written. The last sentence is a gap to decide on, not only to word: `as_of` from that day on finds neither line. `note_append` always writes a date, so this takes a line written some other way. `run.py` checks none of: an `@effective` end, several corrections, an undated correction. The last was tried by hand with a stamp; the rest is read from `src/vault/index.rs` |
| `CONTRACT.md` 4.4, after "`valid.to` says from when it stops holding." | | So an answer for an earlier `as_of` can name a line that was written after that day, or that was not yet in force on it. | A reader can take the pointer for something known at the time |
| `tools-v2.json`, `search`, after "the response states the commit it resolved to." | | For notes, as_of selects by effective date and since/until by observation date (the date written if a line has none). | It is the only text a model sees. It adds to every client's context on every turn, so measure the cost (`docs/decisions/2026-12-17-shorter-tool-descriptions.md`) before taking it |

A search by write time would be a new argument. #397 specifies it first.
