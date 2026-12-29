# What memory was used for

## Inspect a second session

1. In **Activity** open the **Write log**. Choose the receiving agent, vault and dates,
   then select **Inspect recall and citations**. Without **Since**, the snapshot covers
   the last 24 hours ending at **Until** or now and extends back to include older
   loaded writes. Dates include the whole UTC day up to now.
2. In **Reused across sessions**, the **Downstream breakdown** separates confirmed
   cross-session citation links from **Distinct downstream decisions** (lines with exact
   category `decision`), **Non-decision lines** (any other non-empty category such as
   `fact`, `endorsed`, `contradiction` or `supersedes`) and **Unclassified destinations**
   (confirmed cross-session citations from a read destination line whose category is empty
   or whose observation was shortened by the server while retaining coherent session and
   timing). Candidate records whose cross-session eligibility or destination observation
   cannot be verified (such as a link with no observation `line_id`, an unread destination
   line, missing session identity, uncertain ordering, a cut/missing source line, or
   evidence that cannot be put on one writing of a repeated line) stay under **Not settled
   by the records** (grouped once per destination identity), each with its reason, and are
   never added to confirmed counts. Each grouped item is keyed by its visible observation
   identity (`vault`, `note`, `line_id`), not by its wording.
3. Open **Show the records** on either card for the source-note view, or **Show
   downstream breakdown** on **Reused across sessions** for the grouped destination view.
   Tab to a note or line and press Enter to inspect it. Recall shows calls and notes.
   Reuse links the earlier source and the later line that cites it; the downstream
   breakdown links each grouped destination to every underlying cross-session citation.
   A **Replaced line** is historical. Check its correction in the Inspector before
   relying on it.
4. Change a filter to close the snapshot. Close and reopen it to pick up new records.
   Opening the log alone makes no requests for these measures.

The trace only covers calls visible to you. The agent filter matches the caller, and
the vault filter applies to both ends of a citation and to recall. Provenance filters
the receiving lines. Calls have no provenance, so recall is unavailable with that filter.
The source can predate the window or have a different author or provenance.

For example, if the second session opens two earlier notes, then writes a decision line
naming one of them through several links (such as two lines of the same note, or
`mentions` and `depends_on`) with both notes in its read-set, recall is 2 of 2, reuse is
1 of 2, raw cross-session citations reflect each distinct link, and distinct downstream
decisions is 1. Two separate decisions with the same wording still count as 2 when their
visible observation identities differ. Before the write there is no citation denominator.
A correction written as `supersedes` can itself cite the old line and appears under
**Non-decision lines**, while the earlier decision stays visible and marked **Replaced
line**. Neither measure establishes that a decision was executed, nor shows actions, time
saved or a better outcome.

Each opening checks at most the newest 100 visible calls, outgoing links for 12 lines
of the loaded writes (one page per line), 24 distinct notes and one page of 200
writes to date sources. That is at most 38 extra requests. When `links` and `read` saw two
versions of a note (it was written to between the two calls), `links` is asked again for
that line, and then `read` for its note if the two still differ, at most twice and out of
the same 36 calls, until they speak of one version. A missing, truncated or shortened
page, the first time or when asked again, a note with no call left to read it, or any
unclassified destination, leaves the result **Incomplete** and
qualifies counts as covering only the checked visible records. **Unavailable** shows
**Not known** (never `0`), distinguishing missing data from a complete negative result
(**None in this window**) and from an incomplete empty reading (**None found so far**).
Neither incomplete nor unavailable rules out further citations or decisions. The trace
can expire, and the notes and links are read as they stand now, even for a past window.
Records touching any vault outside `session.vaults.read`, including replacements in
unreadable vaults, are dropped silently.

## Component

`ActivitySnapshot` reads the records. It asks `ActivityValue` for only the first two
measures below. To show all measures from records you already have, use

```tsx
import { ActivityValue, type ValueInput } from '../activity/value';

<ActivityValue input={input} wordsOf={(place) => textOf(place)} />;
```

`measureValue(input)` is the same without the page, a pure function, and `<ValueView
report={report} />` shows its answer. `Example.tsx` is a whole example over invented
records. The view links to the Inspector, so it needs the app's router around it. It has
no `h1`: the page that holds it has one.

## What is counted

A **memory** is a note of a vault. Each thing counts once, whatever number of calls,
sessions or lines show it. There is no total and no score.

| Value                           | Counted                                                                                                                                                                      | Out of                                                           |
| ------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------- |
| Memories recalled               | Notes an agent opened with a `read` that succeeded. A note the same session had written to is its own work and is left out                                                   | Notes a `search` listed for an agent, or that an agent opened    |
| Reused across sessions          | Notes that a new line names, when a line of the note was written before by another session and the write's read-set has the note                                             | Notes of other sessions in the read-set of a new line            |
| Claims independently reinforced | Lines still current, whose `endorsed` line in the window cites an origin that neither the claim nor an earlier endorsement cites                                             | Lines still current with an `endorsed` line in the window        |
| Contradictions resolved         | Disputed lines whose every `contradiction` ended in the window: a later line replaced the disputed line or the contradiction                                                 | Disputed lines whose dispute was open at some time in the window |
| New relationships verified      | Pairs of notes with a typed relation that the baseline lacks, when a write in the window to the linking note has the other note in its read-set                              | Pairs of notes with a typed relation that the baseline lacks     |
| Used by another agent           | Notes that one agent wrote and another cited or acted on, from the caller's records                                                                                          | Notes in the caller's records, those only read included          |
| Explanations avoided            | An estimate only: what people confirmed, each memory once a session; or the reuses times the range of a comparison that somebody validated. Without either it is unavailable | None                                                             |

- An **origin** is a cited note that cites nothing further, a file of a repository, or a
  commit. Citations are followed through `origins`. A cycle, a citation that does not
  resolve, a source nobody followed and an owner's word with no source have no known
  origin, and a claim with one of these is not counted.
- **Not counted** lists the rest of the denominator, with the reason for each.
- **Not settled by the records** lists what is in neither number, because a time is known
  only to the day or a line was not read. A claim with an endorsement that was not read,
  or a dispute with a contradiction that was not read, is here too. The value is then
  marked incomplete.

## What to give it

Choose `window.until` before the first request and give each feed its own coverage.
Use the log cutoff for `writes.until` and the actual reading time for `lines.at` and
`links.at`, preserving all fractional digits. Mark partial readings with `gaps`.
**Knowledge reuse** labels partial reads with its opening cutoff, so their labels
cannot establish when a write was seen or when an unlisted line was written.

| Field           | From                                                                                                                                                                               |
| --------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `readable`      | `session.vaults.read`. A record that names any other vault is dropped, and nothing says so                                                                                         |
| `viewer`        | `session.caller.chain`, to leave out this page's own calls                                                                                                                         |
| `calls`         | `callsFrom(pages, readAt)` over the pages of `GET /api/trace`                                                                                                                      |
| `writes`        | `writesFrom(pages, { since, until })` over the pages of `GET /api/activity`, with no other filter                                                                                  |
| `lines`         | `lines` of `read` at `detailed`, for the notes written to in the window and the notes their links lead to                                                                          |
| `links`         | `links` out of each of those lines, of kinds `relation`, `anchor` and `evidence`. `links` into a claim or a disputed line finds the endorsements and contradictions in other notes |
| `origins`       | For each cited note, its own `src` links. `complete: false` when one does not resolve or was not read                                                                              |
| `relations`     | `edges` of `GET /api/graph` for each vault                                                                                                                                         |
| `baseline`      | The same `edges`, saved when the window began, with the vaults they covered. `as_of` cannot give it: relations have no date                                                        |
| `crossAgent`    | Optional: transfers between agents (issue 677)                                                                                                                                     |
| `confirmations` | Optional: a person's word that a session needed no explanation. Nothing in Exograph records this today                                                                             |

Give `{ state: 'unread', why }` for what was not read, and `gaps` for what is missing from
what was. A value that needs an unread feed says so, and is never shown as zero.

## What the records cannot say

- The trace keeps at most a day of calls, 5,000 in all and 1,000 a session, and shows a
  person their own and their agents' calls only. Over a longer window, memories recalled
  is incomplete.
- A read-set says what the writer was shown, search results included, not what it used.
  Memory that shaped an answer and is named in no line is not seen.
- Activity lists the writes of agents. A person's line has only the day of its stamp, so
  what happened within one day, or at the edge of the window, can stay undecided.
- A line edited or deleted by hand is gone, with its dispute or endorsement.
- A relation has no author or date of its own. The write cited beside it is one that went
  to the same note in the window, and a write of relations alone has no line to cite.
- A source can repeat another without citing it. Separate origins on record do not prove
  independence, and nothing here says that a claim is true.
- The downstream breakdown groups only by exact category `decision` on visible
  observation lines (whitespace-padded variants are not treated as decisions).
  Corrections written with category `supersedes` and other categories are kept under
  **Non-decision lines** rather than merged into or counted as extra decisions, and a
  recorded decision line never proves that the decision was executed.
- In the Activity write-log snapshot, **Unclassified destinations** can display verified
  lines with an empty category or a line shortened by the server (`cut: true`). A failed
  or whole-note truncated `read` drops unverified lines to preserve write-id and access
  checks and marks the card **Incomplete** when other lines verified, or **Unavailable**
  (**Not known**) if every selected line failed `links` or verification. Note-level links
  without a `line_id` do not enter the write-log snapshot (which queries per selected
  line), whereas direct callers of `measureValue(input)` see both unread destinations
  (`missing-line`) and note-level links (`missing-identity`) under **Not settled by the
  records**.
- Identical observation lines within the same note share a computed `line_id` under the
  contract, so they share one observation identity; identical wording in different notes
  or with different `line_id`s stays distinct.
- The first writing of a line decides whose it is. One session's writes are ordered by
  their numbers, even within one second. Between sessions only the time can say, so two
  sessions that wrote the line in the same second can each be the first. Every write that
  can be the first is a candidate, and each is judged by itself. A citation or a decision
  is confirmed only when every candidate is confirmed, a served note is a definite miss
  (0 of 1) only when it is one for every candidate, and a line is left out only when every
  candidate rules it out. Whatever is left is under **Not settled by the records** with
  its reason, and the card is **Incomplete**. When several reasons hold, the one given
  does not depend on the order of the records. The breakdown names no write or time for a
  line with several candidates. **Show the records** lists each of them by what its own
  edges show: **Used in** when it names the note and was served it, **Served before
  writing** when it was served a note it does not cite, and else **Written in**. Only where
  the note's entry says that a line names it and no record shows it was served, the line
  that names it is listed as **Used in**, as before. An entry stands for every line that
  speaks of the note: when another of them leaves the note open for a reason that comes
  first, the entry gives that reason, and the naming line is listed as **Written in**.
- What a write was served, and what it names, belongs to that write alone. The same words
  written again share a `line_id` and stand on other lines of the note. `links` gives each
  edge with the version of the note (`from.checksum`) and the lines it leaves
  (`from.lines`), and `read` gives the same for each line. One function, `leaves` in
  `records.ts`, says whether an edge leaves a writing, and it has three answers: yes, no,
  and unknown. Two versions of the note, a missing checksum, missing lines, two writes at
  the same lines and a writing that was not read are unknown. Unknown is never counted as
  yes and never as no: the line is then unresolved (`evidence-unplaced`). Nothing this
  count or its breakdown shows is read by `line_id` alone.
- The snapshot removes most of these unknowns by asking again (above). A note that keeps
  changing, or an opening that has used its 36 calls, stays unresolved. Direct callers of
  `measureValue(input)` must pass edges and lines of one version, with their checksums
  and lines, as the server gives them.
- A write that the log lists and `read` no longer returns, because the note changed in
  between, confirms nothing and may have been undone, each such write by itself. It is a
  candidate unless a writing that was read is known to precede it. Unless every candidate
  rules the citation out, it stays under **Not settled by the records** (`missing-write`)
  and the card is **Incomplete**. A lost write that came after one that was read changes
  no count.
- If the citing session had already written to the note, a whole-note link cannot
  count as cross-session reuse even when another session's write is missing from the read.
  Otherwise, if no line confirms the citation, a missing foreign write that might
  predate it leaves it open (`line-missing`). The same uncertainty applies when
  deciding whether a served note was passed over.
- In a snapshot of the write log, a line whose first writing is not one of the listed
  writes is no destination, even when a listed write repeated its words later.
- When the cutoff falls partway through a second, a write in that second stays
  **Incomplete** unless a complete read or a preloaded Write log entry shows it
  existed by the cutoff.
  A later refresh can settle it. Until then it contributes neither a citation nor a miss.
- The **Write log** already has the destinations in `destinationWrites` when the snapshot
  opens, so their bound holds whether the clock advances during the requests or stands still.
  The extra history page has no such guarantee.
- Only a complete log and a complete line reading at the same instant (`writes.until`
  equal to `lines.at` to the last fractional digit) can date an unlisted agent write
  before the log by its absence.
  An earlier read may show a line that disappeared before Activity was queried.
  A later read may show a new line. The Write log reads notes after opening, so it
  relies on the day stamp for an unlisted line and leaves uncertain order unresolved.
- This covers **Reused across sessions** and its breakdown. **Claims independently
  reinforced** and **New relationships verified**, which the write log does not show,
  still read the edges of a line by its `line_id`, as before.
- Any observation carrying a `write_id` participates in cross-session checks by its
  session ID regardless of author kind; a non-cut human line with no `write_id` (edited
  outside any session) has no session and is excluded. Any other line with no `write_id`,
  an agent's or a shortened one, may be any session's: where it matters whose it is, the
  note is left open (`session-unknown`), for a citation and for a served note alike.

## Check it

```sh
cd ui
npx vitest run src/activity/value
```

`measure.test.ts` holds the cases that must not inflate a number: retries, repeated reads,
shared and circular origins, a session's own work, and vaults the viewer may not read.
`captured.test.ts` measures what a real server answered. `repeated.test.ts` replays what a
real server answered for a decision written twice to a note that changed between `links`
and `read`. It also holds the rule to a plain one written in the test, in both input orders,
over a table of two or three writes of one line: by three sessions, before, after or in
the same second, each served, not served, served by an edge from no line, or not read,
naming a line, a note or nothing, with `links` in the same version, another or none, and
with a rule note that is plain, holds a shortened line, or has no write id.
The timing table varies the cutoff, the precision and completeness of the readings, and
whether the destinations were preloaded. Two tests go through `loadImpact` to check the
partial readings used by **Knowledge reuse**.

To record both fixtures again, run these commands from the repository root. Each run uses
new temporary roots with invented notes. The ids in `ActivitySnapshot.test.tsx` follow
`captured.json`.

```sh
cargo build --manifest-path rattle/rust/Cargo.toml --locked -p exograph
python3 ui/src/activity/value/capture.py rattle/rust/target/debug/exograph > ui/src/activity/value/captured.json
python3 ui/src/activity/value/capture.py rattle/rust/target/debug/exograph repeated > ui/src/activity/value/repeated.json
cd ui && npx prettier --write src/activity/value/captured.json src/activity/value/repeated.json
```
