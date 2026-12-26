# Inspector current-state check

Opening a bookmarked `/inspect` permalink to an observation line retains the archived
line's historical context while showing a prominent **Decision status** banner above the
note so a reader sees whether the choice still holds before copying it.

## Workflow

1. Open any note line in the Inspector (for example
   `/inspect?vault=<vault>&note=<path>&line=<line_id>`, optionally with `&as_of=YYYY-MM-DD`).
2. While incoming relation links (`links`) and forward replacements (`read`) are being
   checked, the banner displays **Checking status…** (`aria-busy="true"`). No transient
   **Current** badge is shown before verification completes.
3. Once verified for the selected effective date (`as_of`, or today when viewing **Now**),
   the banner classifies the line into one of five states:

| State            | Meaning on the selected effective date                                                                                                                                                                                               |
| ---------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| **Current**      | Verified in effect on the date: no active replacement, withdrawal, or contradiction, and all checks completed cleanly. Scheduled future changes (effective after the selected date) are noted separately with a preview link.        |
| **Replaced**     | At least one active replacement has taken effect on or before the selected date. The check walks forward through multi-hop replacement chains to find the applicable terminal successor(s) on that date.                             |
| **Withdrawn**    | The line's explicit `@effective[from, to)` validity ended on or before the selected date (or it carries a `withdrawn`/`retracted` category) with no active replacement on that date.                                                 |
| **Disputed**     | An active, unresolved `[contradiction]` line challenges this line (or this contradiction challenges a still-active line) on the selected date.                                                                                       |
| **Unverifiable** | Required verification data is missing, truncated, cut by the server byte cap, failed to load, undated, not yet in effect, or blocked by access boundaries. Missing data is never treated as confirmation that a decision is current. |

4. Use the two separate actions from the banner:
   - **Inspect historical citation**: keeps the selected line open and moves focus to its
     **Evidence** section (opening the **Why this line** drawer on narrow layouts below
     `1100px`, or returning to **Now** when `as_of` hides the bookmarked line).
   - **Follow applicable successor**: when a single unambiguous current terminal successor
     exists (including through multiple replacements), opens it directly while preserving
     `as_of` and browser history so **Back** returns to the original permalink. When
     multiple branches or conflicts exist, every readable branch or conflicting line is
     listed individually without picking a winner.

## Helpers

- `current-state.ts` (`evaluateCurrentState`): pure evaluation engine over `ObsLine`,
  selected effective day, `readableVaults`, incoming `links`, and loaded forward nodes.
- `useCurrentState.ts` (`useCurrentState`, `cachedLinksCall`): loads incoming relation
  links and walks forward replacements and contradictions, sharing page 1 of incoming
  `links` with `LineagePanel` per note revision and pausing behind `AtRest` during rapid
  keyboard navigation.
- `CurrentStateBanner.tsx`: renders the status banner, historical context, successor/branch
  or conflict lists, scheduled future changes, and separate citation/successor actions on
  both wide and narrow layouts.

## Access boundaries and limitations

- **Read-vault enforcement**: every successor and contradiction is checked against
  `session.vaults.read` as well as server responses (`404 not_found` / `403 refused`).
  Hidden or revoked successors are withheld: their text, vault, note path, and line id
  are never displayed or linked.
- **Missing data vs. negative result**: server errors (`503`, `429`, network failures),
  server byte-cap truncation (`cut: true`), incoming link paging beyond 10 pages, chain
  walks beyond 40 nodes, ambiguous titles, or missing line ids / effective dates yield
  **Unverifiable** (or mark a replacement ambiguous) rather than **Current**.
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
