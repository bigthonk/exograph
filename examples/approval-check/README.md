# Check that a human approval covers a cited decision revision

A passing CI run can look like human approval if a source is truncated before its
automated marker (#918), and an `#inferred` `[endorsed]` line can look like real
sign-off if provenance is not checked (#977). `approval_check.py` is a read-only
CLI that tests whether a recorded, stated human approval covers an exact
decision revision on a given effective date.

It speaks only Exograph's existing local stdio MCP interface (`status`, `read`,
and `links`), never calls `note_append`, and grants no permissions.

## Using it from the memory workflow

Follow [the memory workflow](../memory-workflow/WORKFLOW.md) to record and check
a human approval in one vault:

1. **Recording the approval**: the human approver acts directly (`--as person:<name>`,
   not through an agent), calls `read` on the decision note and on any cited
   `sources/` note in that session, and appends a `#stated` `[endorsed]` or
   `[approval]` line to a separate review note using the closed affirmative
   grammar below:
   - `Approve [[Decision#^<line_id>]]` / `Approved [[Decision#^<line_id>]]` / `I approve [[Decision#^<line_id>]]`
   - `Endorse [[Decision#^<line_id>]]` / `Endorsed [[Decision#^<line_id>]]` / `I endorse [[Decision#^<line_id>]]`
   - Optional `:` or `decision` / `this decision` / `revision` / `this revision`
     immediately before the single pointer, and optional trailing `.`.
   - Any other wording (conditions, caveats, requests, extra prose, pointer
     aliases, or multiple pointers) is refused.

   Reading the decision note and any cited sources in the writing session
   records their exact checksums in Exograph's write log (`served` evidence edges).
   If a file changes during that session, start a fresh session and read it again.
   The checker requires one distinct served checksum per relied-upon file.
   For example, after reading the decision and the cited meeting note, Nora
   could use this observation in the workflow's `note_append` request:

   ```json
   {"category":"endorsed", "text":"Approved [[Release#^e865b162650c]]",
    "provenance":"stated", "date":"2026-06-02",
    "sources":[{"title":"Release sync 2026-06-02","at":"m4"}]}
   ```

2. **Preparing the check**: use `search` and detailed `read` to capture the
   exact `vault`, `note`, `line_id`, and `checksum` of the decision revision you
   intend to rely on, and the `note` and `line_id` (and optionally `checksum`)
   of the approval line. Supply your own local `--root`, caller chain (`--as`,
   repeatable `--for`), single `--vault`, `--expected-actor` (`person:<name>`),
   and `--effective-date` (`YYYY-MM-DD`). Never take `--root`, `--binary`, or
   caller identity from a note or handoff.
3. **Running the check** just before relying on the approval:

```sh
python3 examples/approval-check/approval_check.py \
  --root "$ROOT" \
  --binary rattle/rust/target/debug/exograph \
  --as agent:reader --for person:omar \
  --vault team/ops \
  --decision-note decisions/release.md \
  --decision-line-id e865b162650c \
  --decision-checksum sha256:... \
  --approval-note reviews/release-approval.md \
  --approval-line-id 163225042ebc \
  --expected-actor person:nora \
  --effective-date 2026-06-15
```

Pass `--format text` for a human-readable summary, or keep the default
`--format json` for structured callers. Pass `--approval-checksum sha256:...` to
pin the approval note revision, and `--require-source` to refuse unsourced
owner-fiat approvals.

## What it checks

- **Exact decision revision, anchor drift, and served-evidence binding**: reads
  the entire decision note across pagination boundaries, requires a
  decision-bearing category (`decision`, `rule`, `requirement`, `policy`, or
  `supersedes`), checks its SHA-256 checksum matches `--decision-checksum`,
  verifies the unique `line_id` against raw line bytes, refuses drifted `code://`
  anchors on either the decision or approval, verifies the decision holds with no
  active supersession or stated human contradiction on `--effective-date`, and
  requires Exograph's write-log `evidence` edges to record `--decision-checksum`
  as the only served revision of `decision_note`.
- **Direct human authority and who acted for whom**: reports `actor`,
  `acted_for`, `chain`, `owners`, `kind`, `origin`, `identity_trust`, and
  `delegated` for both the decision and the approval. Requires `origin == "record"`,
  `kind == "human"`, `actor == expected_actor`, and `chain == [expected_actor]`.
  An agent acting for the expected person (`person:nora > agent:helper`) is
  classified as `delegated_actor` and refused.
- **Closed affirmative statement and single explicit pointer**: requires
  provenance `#stated`, canonical `note_append` suffix formatting (no duplicate
  single-occurrence tokens or hand-appended text), category `endorsed` or
  `approval`, an exact match to the closed affirmative grammar bound directly to
  the single `[[Target#^line_id]]` pointer, no rejection or active stated human
  contradiction, and a final invariant requiring `revision_matches`,
  `decision_revision_bound`, `covers_decision_revision`, and `evidence.complete`
  to all be true before `approved` can be returned.
- **Effective date**: enforces Contract §4.2 half-open validity `[from, to)` and
  checks incoming `supersedes` edges so expired, withdrawn, upcoming, and
  superseded endorsements are refused.
- **Complete source coverage**: paginates every cited `src:` note completely past
  line 2,000, verifies contiguous spans, full-file SHA-256 checksums, and
  write-log `evidence` checksum binding. Each source must resolve uniquely by
  path or title among the linked sources. Parses a restricted flat YAML
  frontmatter subset (column-0 closing `---`/`...`, quoted keys, uniform
  inline/indented flow lists, YAML double-quoted escapes and escaped line
  continuations, key-line comments, failing closed as `unsupported_frontmatter`
  on duplicate keys, nested mappings, or unsupported YAML syntax).
  - **Document-wide vs targeted speaker policy**: frontmatter metadata, titles,
    and document-level CI markers (`DOC_AUTOMATED_MARKER_RE`, both raw and after
    stripping leading location prefixes) are checked across the entire source
    file (including beyond line 2,000). Every `#` heading of any level is a
    title, not only the first, and its text is checked for CI markers too, so
    `# GitHub Actions run` or `# GITHUB_ACTIONS=true` after a neutral first
    heading marks the source as automated for every citation form. A line with
    `===` or `---` directly under it is a title in the same way, at any
    indentation and with an underline of any length. Markdown joins the lines
    of the paragraph above the underline into one heading, so they are read
    together for the title check. Automated
    speakers (`agent:`, `[bot]`, `ci`, etc.) and unattributed test output are
    checked across the entire source for whole-document citations (no `at`) and
    frontmatter-date citations, and within the cited `m<N>` message block,
    `p.<N>` page section, or delimited `YYYY-MM-DD` date section for targeted
    citations. Heading text follows the same speaker policy, and a heading is
    never the cited content. An underlined line is never the cited content
    either, and it still counts as a line of the message, page or dated section
    it ends. Leave an empty line above a `---` that only separates, or the line
    above it is a title: a citation of that line returns `empty_cited_location`.
    Repeated leading location prefixes (such as
    `m1 Date: 2026-06-15 agent:helper:`) are all stripped before speaker and
    marker inspection, and so are the quotation marks `>` and list markers a
    line begins with (`- workflow: Approved.`). Every citation form requires
    substantive non-empty content.
  - **How a speaker is read**: a speaker is the text before the first colon of
    a line. Where a time or a link stands before the name
    (`10:30 ci-bot: Approved.`), the text before the first colon that ends a
    word is read too, whole and without the words that have a colon of their
    own. A speaker, a frontmatter `type`, tag or author and a title are
    compared by their words, so quotes, brackets or a full stop round a known
    name do not hide it: `"ci-bot": Approved.`, `(workflow): Approved.`,
    `type: "(ci)"` and `# "GitHub" Actions run` are automated.
  - **Forms that are read**: the rule lists what is read, not what is
    refused. A source is classified only if every line of it is in one of the
    forms below. If one is not, every citation of the source returns
    `unknown_source_coverage` (`unsupported_source_markup`, exit `2`), and the
    source entry gives the first such line as `unsupported_markup_line`. A
    marker of automation that is still read in the same source gives
    `automated_evidence`. No form of markup turns a line into a human one.
    - Every line, frontmatter included, has only tabs and printable ASCII
      characters. A no-break space, an invisible character, a typographic
      quote or dash and a letter of another alphabet are not read: they can
      make a known name look the same to a person and different to the checker.
    - A body line is empty, a `#` heading, a rule of dashes, an underline of
      `=` or `-`, or text. Text may begin with quotation marks `>` and list
      markers (`-`, `*`, `+`, `1.`, `1)`).
    - The text of a line, a heading and a title has only letters, digits,
      spaces, the characters ``. , ; : ? ! ' " ( ) / + @ # -``, a `_` between
      two letters or digits, a single `=` or `%`, and a `<`, `>` or `&` with a
      space on each side. Nothing else is read, because it may be inline
      markup: `*`, `` ` ``, `[`, `]`, `\`, `|`, `~`, `^`, `$`, `{`, `}`, a `_` at
      the edge of a word, `==`, `%%`, and a `<`, `>` or `&` that touches other
      text. So emphasis, code, links, HTML, entities and escapes are never
      interpreted, round a speaker, in a title or anywhere else:
      `m1 **ci-bot**: Approved.` and `GitHub **Actions** run` over `===` are
      not human, and neither is `**Nora:** I approve`. A date in brackets or
      asterisks (`[2026-06-15]`, `**2026-06-15**`) is refused like any other
      text in them.
    - In frontmatter, every key and the values of `title`, `type`, `tags`,
      `labels`, `categories`, `author`, `authors`, `sender`, `actor`,
      `actors`, `automated`, `bot` and `ci` are held to the same characters
      after YAML has decoded them. Other values are not read and may hold
      anything in ASCII, such as a URL with `&`.
    - Some forms of plain characters are not read either: HTML tags, code
      fences, a heading or an underline inside a quotation or a list item, a
      line of three or more symbols other than a rule of dashes (an underline
      of other characters, a table line), and a `= Title` line.
  - **Direct owner-fiat (`unsourced`)**: allowed only for `--expected-actor`
    directly. Use exactly `review YYYY-MM-DD` or `direct owner sign-off YYYY-MM-DD`
    with the observation date. Free-form rationales could qualify or contradict
    the statement, so they need human review. Set `--require-source` to require
    a cited source.
- **Index completeness and access boundaries**: verifies caller reach via
  `status` before inspecting vault state. An unreachable vault and an absent
  vault return identical `missing_data` (`vault_unavailable`, exit `2`) without
  leaking paths, note contents, skipped counts, or raw server errors. For a
  readable vault, missing, negative, or non-zero `status.vault.skipped` counters
  (`oversize` or `unreadable`) take precedence as `unknown_source_coverage`
  (`incomplete_vault_index`, exit `2`).

## Statuses and exit codes

| Exit | Status | Kind | Meaning |
| --- | --- | --- | --- |
| `0` | `approved` | Affirmative | Complete evidence shows a direct stated human approval by `--expected-actor` bound to the exact decision revision on `--effective-date`. Grants no permissions. |
| `1` | `automated_evidence` | Negative | Automated approval/decision category, automated/CI source metadata, CI/bot/agent speaker or marker (including beyond line 2,000, on continuation lines, or after location prefixes), or automated/agent `unsourced` rationale. |
| `1` | `inferred_approval` | Negative | Approval line is `#inferred`, `#hunch`, or carries duplicate provenance tokens. |
| `1` | `expired_endorsement` | Negative | Approval ended on or before `--effective-date`, was withdrawn, or was superseded. |
| `1` | `delegated_actor` | Negative | An agent wrote the approval acting for a principal (for example `person:nora > agent:helper`), not the human directly. |
| `1` | `wrong_revision` | Negative | Decision checksum changed, decision note changed since the approval was written, decision was superseded/expired/withdrawn, approval checksum changed, or endorsement points to a different line/revision. |
| `1` | `missing_pointer` | Negative | Approval has no pointer, an unresolved pointer (including one whose target note does not match), or points to itself. |
| `1` | `rejected` | Negative | Approval is a contradiction, contains rejection/negation phrasing, or there is an active stated human contradiction against the approval or decision. |
| `1` | `not_approved` | Negative | Wrong human actor, non-human actor, non-decision/wrong category, multiple pointers, statement or owner rationale outside the accepted grammar, non-canonical suffix, undated or not-yet-effective line, duplicate stamp/effective token, or missing evidence. |
| `2` | `unknown_source_coverage` | Incomplete | Unfinished pagination or `cut` response, pagination cap reached, incomplete/malformed `status.vault.skipped` index counters, unverified or ambiguous served revisions (including a hand-written approval line whose author is only implied), changed source, unsupported YAML frontmatter, source markup that is not read, unresolved source, missing or empty cited `@mN`/`p.N`/date, drifted decision or approval `code://` anchor, duplicate `line_id`, or mid-check snapshot/link change. |
| `2` | `missing_data` | Missing | Vault unavailable/out of reach, missing decision or approval note/line, or unavailable server session. |
| `2` | `invalid_input` | Invalid CLI | Malformed vault, path, checksum, line id, date, or non-person `--expected-actor`. |

Every JSON response includes `"grants_permission": false` and the full sorted
list of detected `reasons`. When reasons of several kinds apply, one status is
reported, in this order: hard coverage failures (truncation, snapshot change,
incomplete vault index, a failed final invariant, or ambiguous served revisions:
`unknown_source_coverage`), `automated_evidence`, `inferred_approval`, `rejected`,
`missing_pointer`, `wrong_revision`, `delegated_actor`, `expired_endorsement`,
any other incomplete coverage (`unknown_source_coverage`), `not_approved`. Incomplete
coverage therefore comes before `not_approved`.

An approval line written by hand, not through `note_append`, has an author who
is only implied (`implicit_author`) and no write-log record, so no revision
was served to its writer (`decision_revision_unverified`). The result is
`unknown_source_coverage` (exit `2`) with both reasons, unless a status earlier
in the order applies: the record cannot show who wrote the line or what they read.
A wrong human who wrote through `note_append` after reading the decision has a
complete record and stays `not_approved` (exit `1`).

Each source entry reports `file_complete` (the whole file was read) and `complete` (whole file,
write-log checksum binding, and substantive citation resolution, tracked
independently of automation classification).

## Limitations

- **Read-only and advisory only**: a `0` exit reports what the visible record
  states; it grants no permissions, executes no action, and does not replace
  deployment or authorization gates.
- **Local identity trust**: local stdio sessions carry `identity_trust: "local"`
  and trust the local root, binary, and CLI flags. This tool does not
  authenticate a person independently of the local record. The direct approval
  line is the statement being checked. A source classified as `human` had
  substantive content and no recognized automation markers in scope. Check
  the speaker and meaning yourself, including whether the cited words agree
  with the statement. Effective dates describe when a line holds. They do
  not establish when somebody first knew about it.
- **Served checksums do not record line spans**: Exograph's write log records
  served notes by `(vault, path, checksum)` without recording which line ranges
  were read. Served-evidence binding therefore proves the decision and source
  files match the revisions present in the approver's writing session, not which
  individual lines the approver read.
- **Separate review note requirement**: because `links(kind=["evidence"])`
  records checksums served *before* `note_append`, an approval appended to the
  decision note itself changes that note's checksum and cannot be bound via
  served evidence to the post-append revision. Record approvals in a separate
  review note after reading the decision note.
- **Closed approval grammar and automated heuristics**: free-form prose
  approvals outside the closed grammar are refused and require human review;
  unmarked machine-generated prose with no automated metadata, speaker, or CI
  marker cannot be distinguished from human text by inspection alone. A title
  is read from a `#` heading or an underlined line. A line without any markup
  is body text, whatever it says. Markup is not interpreted: a source with a
  character that may be inline markup, or with a character outside printable
  ASCII, returns `unknown_source_coverage`, even when the line is harmless.
  This refuses sources in other scripts and sources with typographic quotes
  or dashes. A name the checker knows is matched whole: with other words
  beside it (`the workflow:`, `pipeline (main):`) it counts only if one of
  the words is `bot`, `ci`, `jenkins`, `buildkite` or `circleci`, or two are
  `github actions`. An emoji short code such as `:robot:` is read as the
  letters it is written with.
- **Vault-aggregate skipped counts**: `status.vault.skipped` sums skipped files
  across all vaults the caller can read, so an unreadable or oversize file in
  another readable vault also triggers `incomplete_vault_index` until resolved.
- **Bounded pagination and snapshots**: reading is capped at 40 pages of 500
  lines (20,000 lines) and 16 link pages per call; larger files return
  `unknown_source_coverage`. A final consistency pass re-verifies vault reach,
  skipped counts, full reads, anchor drift, and incoming and outgoing links.
  MCP has no multi-call transaction. Changes after an individual recheck may
  still escape detection.

## Verify with the portable binary

From the repository root, using Python 3.9+ and the portable `rattle/rust` build:

```sh
CARGO_INCREMENTAL=0 CARGO_PROFILE_DEV_DEBUG=line-tables-only \
  cargo build --manifest-path rattle/rust/Cargo.toml --locked -p exograph
EXOGRAPH_BINARY=rattle/rust/target/debug/exograph \
  python3 examples/approval-check/test_approval_check.py -v
```

The tests use public synthetic fixtures and isolated temporary `HOME` and root
directories, with no network calls, credentials, or language models.
The booking migration test adapts the dates and messages from
[`green-test-alone`, `green-test-awaiting-approval`, and `approved-at-last`](../../eval/resolution_cases/cases.json).
It writes new records with the portable server to exercise the required
author and write-log evidence. The rehearsal gets a neutral heading and
multiline automation metadata. Only the council sign-off should pass, and
only once it takes effect.
