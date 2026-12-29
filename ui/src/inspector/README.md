# Inspector current-state check

Opening a bookmarked `/inspect` permalink to an observation line retains the archived
line's historical context while showing its kind, provenance and standing in **Line status**.
From `1100px` the banner comes first in **Why this line** beside the note, and opening a
line by address scrolls it into view in the note list. Below that width a bookmark opens
with a scrollable status panel above the note that quotes the addressed line and offers
**Show in note** to scroll to it, so status warnings stay in sight. Its height stays
the same as you move between lines. Opening a note without a line leaves that space
for the note itself. In either layout below `1100px`, click a line or use the arrow
keys and press Enter to see its status in the drawer.

## Workflow

1. Open any note line in the Inspector (for example
   `/inspect?vault=<vault>&note=<path>&line=<line_id>`, optionally with `&as_of=YYYY-MM-DD`).
2. While incoming relation links (`links`) and forward replacements (`read`) are being
   checked, the banner displays **Checking status…** (`aria-busy="true"`). No transient
   **Current** badge is shown before verification completes. Once verified, **Why this
   line** also aligns its standing note with disputed, withdrawn, or unverifiable results.
3. Once verified for the selected effective date (`as_of`, or today when viewing **Now**),
   the banner classifies the line into one of five states:

| State            | Meaning on the selected effective date                                                                                                                                                                                                                                                                                                                                                                                                                                     |
| ---------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Current**      | Verified in effect on the date: valid start on or before the date, no active replacement, withdrawal, or contradiction, and all checks completed cleanly. Scheduled future changes (effective after the selected date) are noted separately with a preview link. Non-decision categories are referred to as lines (or open questions for `[question]`), and `#inferred`, `#hunch`, untagged, and `[question]` lines use a neutral banner rather than a green confirmation. |
| **Replaced**     | At least one active replacement has taken effect on or before the selected date. The check walks forward through multi-hop replacement chains to find the applicable terminal successor(s) on that date, without picking a winner on branches, cycles, or incomplete intermediate checks.                                                                                                                                                                                  |
| **Withdrawn**    | The line's explicit `@effective[from, to)` validity ended on or before the selected date (or it carries a `withdrawn`/`retracted` category) with no active replacement found on that date. When replacement checks fail or are incomplete, the banner states that explicitly rather than claiming no replacement exists.                                                                                                                                                   |
| **Disputed**     | An active, unresolved `[contradiction]` line challenges this line (or this contradiction challenges a still-active line) on the selected date. Only lines already in effect on the selected date are classified as actively disputed.                                                                                                                                                                                                                                      |
| **Unverifiable** | Required verification data is missing, malformed (for example a replacement without a `line_id`), truncated, cut by the server byte cap, failed to load, undated, not yet in effect, or blocked by access boundaries. Missing data is never treated as confirmation that a decision is current.                                                                                                                                                                            |

4. Actions available from the banner:
   - **Inspect citation** / **Inspect historical citation** (for replaced, withdrawn, or
     `as_of` historical views): keeps the selected line and selected effective date
     (`as_of`) intact and moves focus to its **Evidence** section (in the side panel on
     wide layouts, or by opening the **Why this line** drawer on narrow layouts below
     `1100px`, including when `as_of` hides the archived line from the filtered list).
   - **Follow applicable successor**: shown only when a single unambiguous, verified
     current terminal successor exists (including through multiple replacements). Opens it
     directly while preserving `as_of` and browser history so **Back** returns to the
     original permalink. When branches, cycles, disputes, withheld successors, or
     incomplete checks exist, readable branches are shown with neutral links
     (**Follow branch N** / **Inspect readable branch** / **Inspect successor**) without
     picking a winner.
   - **Show in note**: shown in the banner above the note below `1100px` when the
     addressed line is visible in the note list; scrolls directly to the line and focuses
     the list.
   - **Retry verification**: shown when a transient server/network error occurred,
     honoring any server-requested `Retry-After` delay before re-sending.

5. **Evidence** in **Why this line** keeps **Trace to recorded origins**, as the lineage
   panel has it elsewhere. Here it asks through the panel's own client, so what it reads
   is held to the same access as the rest of the panel.

## Helpers

- `current-state.ts` (`evaluateCurrentState`): pure bounded-graph evaluation engine
  (enforcing the 40-node cap and cycle detection directly) over `ObsLine`, selected
  effective day, `readableVaults`, incoming `links`, and loaded forward nodes (including
  both incoming and outgoing contradictions on the selected line and terminal successors).
- `useCurrentState.ts` (`useCurrentState`, `cachedLinksCall`): loads incoming relation
  links (capped at 10 pages per line and 40 fetched nodes per run) and walks forward
  replacements and contradictions, sharing page 1 of the selected line's incoming `links`
  within a single selection visit with `LineagePanel`, honoring `Retry-After` cooldowns
  across both the banner and lineage requests, resetting caches when caller identity
  (actor, chain, `identity_trust`, mode), readable vaults, selection visit, or note
  revision change, fetching fresh incoming links for external nodes on each check,
  cancelling underlying requests when all consumers abort, and settling behind `AtRest` /
  narrow selection settling during rapid keyboard navigation.
- `CurrentStateBanner.tsx`: renders the status banner, historical context, successor/branch
  or conflict lists, scheduled future changes, `Retry-After`-aware retry button, and
  separate citation/successor actions on both wide and narrow layouts, suppressing
  protected text and citations when access is denied.

## Access boundaries and limitations

- **Consistent access enforcement**: every successor and contradiction is checked against
  `session.vaults.read` as well as server responses (`404 not_found` / `403 refused`) at
  every stage (`read` and `links`). Only positively verified readable locations
  (`verifiedReadableKeys`) are allowed into the banner, **Why this line**,
  **Replacement**, and **Cited by**; any unverified, failed, or access-denied node is
  withheld (text, vault, note path, and line id). If access to the selected line or note
  vault is denied or revoked while mounted, protected content, citations, and lineage
  details are suppressed. Caches and evaluations reset whenever caller identity
  (including `identity_trust`) or readable vaults change.
- **A refusal lasts**: a line the server refuses (`403` / `404`) is withdrawn the moment
  the refusal is seen, by the status check (even while another of its requests is still
  unanswered, or after Escape calls the check off) or by a request of **Why this line**
  (after a check that only failed with `503`, say, or a later read of a successor already
  shown). It stays withdrawn until the note changes, is read again, or the caller or its
  readable vaults change: a later clean answer does not bring back its text, its preview
  in another line's banner, or **Follow applicable successor**. Its kind, its dates and
  its number leave the note's counts and the time bar's ticks, and a refused line dated
  tomorrow no longer moves **Now**.
- **One place for every refusal**: every `read` and `links` made under the Inspector goes
  through one client (`watchRefusals`): the note's own reading and its refresh, the
  status check, **Why this line** and a correction comparison. A `403` or `404` withdraws
  exactly what the request covered (`withdrawnBy`): the line it named, the lines read in
  the span it asked for (a successor in the open note, read again by its span, is gone
  from the list, from another line's banner and **Follow applicable successor**, from
  **Cited by**, and has no status, citation or composer at its own address), or the whole
  note. A refused read of another note withdraws the lines verified in it.
- **A note has more than one address**: its path, its title, its title in its vault. A
  pointer (`[[Title#^id]]`) names a note by its title, so **Why this line** and the status
  check read the open note by an address the page was not opened with. `watchRefusals`
  sees every answer, and keeps where the note and vault of each `read` led, for the
  session and the revision of the open note. A refusal of any address that led to the
  open note withdraws the note, whoever asked: the status check, the panel, or a drawer
  opened again. An address that has not led anywhere under this revision still withdraws
  the note when something ties it to the note: it led there under an earlier revision, it
  is the name the page was opened with or the note's title (in any case, with or without
  the vault), or a line of the note points by it to another line of the note. An address
  that led to another note withdraws the lines verified in that note and nothing of the
  open one. A name with no tie to the open note withdraws nothing of it, and an
  `ambiguous` answer is no refusal. A withdrawal on a tie alone can be one too many (a
  note of the same title that was removed while the page was open, say): the note comes
  back with its next reading.
- **A refused note**: when a read of the open note as a whole is refused (its refresh
  after the memory changed, say), nothing read of it stays: no title, counts, lines or
  text, no status, citation, **Follow applicable successor** or **Cited by**, and no
  composer by key, button or address. The page says that access does not include the
  note and shows its vault and path, which the address names. An open drawer stays open
  and says the same; **Compare corrections** in it says "Comparison unavailable". The note
  comes back with the next read of it that succeeds. A refresh that only fails (`429`,
  `503`, no network) keeps the note as last read.
- **Cited by waits for the check**: while the check runs, **Cited by** lists only lines of
  the open note. A line of another note is held until the check has read every page of
  incoming links, so that a mention is not shown for a line that a later page calls a
  replacement and that then cannot be read. A replacement past the 40-node budget is not
  read, so none of its relations is listed. Once the check is done, the same holds for
  every line it met that is not verified readable (its record or its incoming links cut,
  cut off at the page cap or malformed), whichever page of links the section shows: such a
  line's mention on the first page is not listed because the edge that makes it a
  replacement is on the second.
- **A bookmark the note does not list**: below `1100px` the banner says so itself, since
  no drawer opens for a line that is not listed. It says **unavailable** only once the
  note is read to its end (removed, or outside your access: the server does not say
  which), and "not in what is read so far" while the note is still being read.
- **Missing data vs. negative result**: server errors (`503`, `429`, network failures),
  server byte-cap truncation (`cut: true`, including cut records in contradiction
  resolution), expired validity (`valid.to <= day`) without an active replacement
  explaining it, malformed replacement/contradiction references lacking `line_id`,
  incoming link paging beyond 10 pages, chain walks beyond 40 nodes, ambiguous titles, or
  missing line ids / effective dates yield **Unverifiable** (or mark a replacement
  ambiguous) rather than **Current**. A contradiction counts as ended only by its own
  written end or by a replacement that was read: one whose replacement is missing or
  refused, or whose recorded end nothing explains, leaves the line **Unverifiable**,
  neither **Current** nor **Disputed**. A record cut by the server, or one whose incoming
  links are cut, truncated or malformed, is not offered as a place to go: **Replacement**
  says that a replacement is recorded and could not be verified. Until the incoming links
  are checked, **Replacement** says it is checking, not that nothing replaced the line;
  a replacement that only an incoming link names is then added to the line's own chain.
- **Deleted vs. unauthorized**: the server intentionally returns `not_found` for both
  deleted notes and vaults the caller cannot read, so both are treated identically as
  withheld/unavailable.
- **Valid time vs. write time**: `as_of` filters by valid time (`@effective` / observation
  dates, per `docs/CONTRACT.md`), and pointers resolve within the pointing note's vault
  (contract 7.8 row 39).
- **Withdrawal representation**: Exograph's contract represents a withdrawn decision via
  an explicit `@effective[from, to)` end date with no active replacement (or an explicit
  `withdrawn`/`retracted` category). Free-text remarks without an effective end or
  `[supersedes]`/`[contradiction]` pointer are not inferred by wording.
- **Clock**: when viewing **Now**, today's date comes from `currentDay` (client clock,
  adjusted by one day if the server has already dated a line tomorrow).

Run `npm test -- src/inspector/` from `ui/` to run the unit and integration tests.
