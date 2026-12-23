## Decision records in Exograph

A decision record keeps what was asked, what was on the table, what was chosen, why, and
what follows from it. In Exograph it is not a new kind of note. It is ordinary observation
lines, tied to one `[decision]` line by ordinary pointers. The server needs no new
category, tool, field or index for it, and a note that holds none of these lines reads as
it always did.

### The lines

| Part | Line | Label | Tied by |
|---|---|---|---|
| Question | `[question]`: what had to be decided | as it was said | the decision points at it |
| Option | `[alternative]`: something that was on the table | as it was said | the decision points at it |
| Rejected alternative | `[rejected]`: an option that was turned down | as it was said | the decision points at it |
| Decision | `[decision]`: the choice | as it was said | it holds the pointers |
| Reason | `[reason]`: why, in the words of whoever decided | `stated`, always | it points at the line it explains: the decision, or an option |
| Guess | `[reason]`: what someone else thinks the motive was | `inferred` or `hunch`, never `stated` | as a reason |
| Follow-up | `[next]`: what is to be done | as it was said | it points at the decision |
| Correction | `[supersedes]`: the part in its new words | as it was said | it points at the line it replaces |

- **A pointer** is `[[Note Title#^<line id>]]` in the line's text (contract 4.4). A line is
  never edited, so the pointer is in whichever of two lines is written later. `links` with
  `kind: ["relation"]` serves it from either end, named `mentions`.
- **Evidence is not a line.** It is what each line cites: `src:` with the place in the
  source (`@m4`), and `code://` anchors pinned to a whole commit id. A decision the user
  states directly, with no source, carries the unsourced marker and where it was said.
  So does the reason they state for it.
- **No part is required.** A record may be a decision alone. A part that is missing is
  reported as missing, not filled in.

### When you read one

1. **Start at the `[decision]` line.** Follow `superseded_by` to the latest line, the one
   nothing has replaced. The replaced lines are the record's history: keep them, in
   order, with their dates. A line is in effect from its date: if the latest line's day
   is still ahead, say so, and that the line before it holds until then.
2. **Collect what is tied.** Call `links` on the note with `kind: ["relation"]` and
   `direction: "both"`. A `mentions` edge between any version of the decision and a line
   makes that line part of the record, as the category of its first version says.
   Follow each part's own `superseded_by` the same way.
3. **A reason belongs to the line it points at.** When a decision is replaced, the reason
   for the old line stays with the old line. The new line has a reason only if a
   `[reason]` line points at it. A line that points at a reason does not take it over.
4. **Keep an unstated motive unknown.** With no `stated` reason tied to a line, say "the
   reason is not recorded". A `[reason]` line labelled `inferred` or `hunch` is a guess:
   report it as one, with its label and its author, and never as the reason. Nor is a
   line that says `stated` and is not borne out. A stated reason is borne out by the
   mark of what its owner said directly, or by the messages it cites, in notes under
   `sources/`, each of which holds its words: open them and look. Report any other as
   stated and not borne out, an earlier version of a reason included.
5. **Keep evidence apart from session context.** What a line cites is its evidence. What
   `links` serves with `kind: ["evidence"]` is what the server had shown the writer's
   session before the line was written, each note at the revision it was shown. Having
   been shown a note is not citing it: report it apart, and never as support.
6. **Drift asks for a review.** A pin whose code changed or is gone does not replace a
   decision. Only a `[supersedes]` line does.
7. **Do not tie by guessing.** A line of the same note that no pointer ties to the
   decision is reported as untied, even when its words fit.
8. **A search finds a note, not a record.** Search with `kind` set to every category
   above, not to `decision` alone: a record may hold a word only in a correction or a
   follow-up. `search` matches a note whose lines hold the words between them, and
   answers with the nearest when none does (`match: "partial"`).
   Check that the record you report holds the words asked for. A part of the record
   that is in another note is not what the search looked at.

### When you write one

1. **Preview, then write.** Show the user the exact lines and the vault. Write when they
   said yes to those. A record for a team goes to the team's vault only when the user
   said to share it.
2. **Check every reference first.** Each source is under `sources/` of the vault you
   write to, has the place you cite, and says the words you take from it there. Cite a
   place you can open: a numbered message, not a day or a page you did not look at. Each line
   you name is in the note and is its latest version. Each anchor resolves with `read`.
   The server refuses a source that does not exist. It does not look at the place, and it
   writes a pointer to a line that is not there. A plain `[[Title]]` in a line's text is
   a mention, which nobody checks: it is not evidence, so cite what the line rests on.
3. **The reason comes from whoever decided, in their words.** Write the words of the
   message that gives it, and cite that place. If no source gives it, ask. Write what the
   user answers as `stated`, with the unsourced marker and where they said it. If nobody
   says, write no reason. When they later give another reason, write it the same way as
   a `[supersedes]` line that points at the reason it replaces. Do not reword theirs.
4. **Your own idea of the motive is a guess.** So is your summary of what they said. Write
   it as `[reason]` with `hunch`, or `inferred` if you worked it out from a source or
   from code, and cite what it rests on. Repeating a guess does not make it `stated`.
5. **Write what is pointed at first.** The question and the options, then the decision
   with their line ids, then the reasons and follow-ups with the decision's. A later
   option or follow-up points at the decision instead.
   Say each line in words of its own: identical lines share an id, so the same words
   written for a second record are the first record's line.
6. **Correct by adding.** A part whose words change becomes a `[supersedes]` line that
   points at the line it replaces. If the old line holds for a period of its own
   (`@effective`), give the new one the same `effective_from` and `effective_to`, unless
   the period is what changed: without them it holds from its date. A reason for the new line is a new `[reason]` line
   that points at it. Never point the new line at the old reason: whoever decided has to
   give it again.
7. **Read it back.** Report the vault, the note and the lines, and what is still not
   recorded.

The decision of a record, then one of its reasons, as `note_append` takes them:

```json
{"vault": "team/juniper", "note": "decisions/juniper-launch.md", "expected_checksum": "sha256:...",
 "observations": [{"category": "decision", "provenance": "stated", "date": "2026-12-01",
   "text": "Juniper goes out on Thursday [[Juniper launch#^4b7f936280b7]] [[Juniper launch#^38b0793793dc]]",
   "sources": [{"title": "Juniper sync 2026-12-01", "at": "m2"}]}]}
```

```json
{"vault": "team/juniper", "note": "decisions/juniper-launch.md", "expected_checksum": "sha256:...",
 "observations": [{"category": "reason", "provenance": "stated", "date": "2026-12-02",
   "text": "Thursday is the first day the support lead is back [[Juniper launch#^c26c7b4b748f]]",
   "unsourced": "call with Alice, 2026-12-02"}]}
```
