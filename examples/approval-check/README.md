# Check that a human approval covers a cited decision revision

A passing CI run can look like human approval if a source is truncated before its
automated marker (#918), and an `#inferred` `[endorsed]` line can look like real
sign-off if provenance is not checked (#977). `approval_check.py` is a read-only
CLI that tests whether an authentic, stated human approval covers an exact
decision revision on a given effective date.

It speaks only Exograph's existing local stdio MCP interface (`status`, `read`,
and `links`), never calls `note_append`, and grants no permissions.

## Using it from the memory workflow

Follow [the memory workflow](../memory-workflow/WORKFLOW.md) to record and check
a human approval in one vault:

1. **Recording the approval**: the human approver acts directly (`--as person:<name>`,
   not through an agent), calls `read` on the decision note and on any cited
   `sources/` note in that session, and appends a `#stated` `[endorsed]` or
   `[approval]` line to a separate review note. The statement must begin with an
   unconditional present/past affirmative verb (for example `Approved ...` or
   `I approve ...`), carry no rejection, negation, modal, or conditional wording,
   and include exactly one pointer `[[Decision Note#^<line_id>]]`. Reading those
   notes in the writing session records their exact checksums in Exograph's write
   log (`served` evidence edges).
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

- **Exact decision revision and served-evidence binding**: reads the entire
  decision note across pagination boundaries, requires a decision-bearing
  category (`decision`, `rule`, `requirement`, `policy`, or `supersedes`),
  checks its SHA-256 checksum matches `--decision-checksum`, verifies the unique
  `line_id` against raw line bytes, verifies the decision holds and has no
  active supersession or stated human contradiction on `--effective-date`, and
  requires Exograph's write-log `evidence` edges to record `--decision-checksum`
  for `decision_note`.
- **Direct human authority and who acted for whom**: reports `actor`,
  `acted_for`, `chain`, `owners`, `kind`, `origin`, `identity_trust`, and
  `delegated` for both the decision and the approval. Requires `origin == "record"`,
  `kind == "human"`, `actor == expected_actor`, and `chain == [expected_actor]`.
  An agent acting for the expected person (`person:nora > agent:helper`) is
  classified as `delegated_actor` and refused.
- **Stated affirmative approval and single explicit pointer**: requires
  provenance `#stated`, canonical `note_append` suffix formatting (no duplicate
  single-occurrence tokens or hand-appended text), category `endorsed` or
  `approval`, an unconditional affirmative opening statement with no rejection,
  negation, modal, or conditional words, no active stated human contradiction,
  and exactly one `[[Target#^line_id]]` pointer whose target resolves to the
  exact cited decision revision.
- **Effective date**: enforces Contract §4.2 half-open validity `[from, to)` and
  checks incoming `supersedes` edges so expired, withdrawn, upcoming, and
  superseded endorsements are refused.
- **Complete source coverage**: paginates every cited `src:` note completely past
  line 2,000, verifies contiguous spans, full-file SHA-256 checksums, and
  write-log `evidence` checksum binding. Parses a restricted YAML frontmatter
  subset (decoding YAML double-quoted escapes, quoted keys, multiline scalars,
  and key-line comments, and failing closed as `unsupported_frontmatter` on
  duplicate keys, nested mappings, or unsupported YAML syntax). Uniformly strips
  leading `m<N>`, `p.<N>`, and delimited `YYYY-MM-DD` markers across whole
  message/page/date blocks, checks all lines for automated/CI/agent speakers and
  markers, and requires substantive non-empty content at the cited location.
  Direct owner-fiat (`unsourced`) is allowed only for `--expected-actor` directly,
  must carry a non-empty rationale free of automated/CI/agent markers, and can be
  disabled with `--require-source`.
- **Index completeness and access boundaries**: verifies caller reach via
  `status` before inspecting vault state. An unreachable vault and an absent
  vault return identical `missing_data` (`vault_unavailable`, exit `2`) without
  leaking paths, note contents, skipped counts, or raw server errors. For a
  readable vault, missing, negative, or non-zero `status.vault.skipped` counters
  (`oversize` or `unreadable`) return `unknown_source_coverage`
  (`incomplete_vault_index`, exit `2`).

## Statuses and exit codes

| Exit | Status | Kind | Meaning |
| --- | --- | --- | --- |
| `0` | `approved` | Affirmative | Complete evidence shows a direct stated human approval by `--expected-actor` bound to the exact decision revision on `--effective-date`. Grants no permissions. |
| `1` | `automated_evidence` | Negative | Automated approval/decision category, automated/CI source metadata, CI/bot/agent speaker or marker (including beyond line 2,000, on continuation lines, or inside cited pages/dates), or automated/agent `unsourced` rationale. |
| `1` | `inferred_approval` | Negative | Approval line is `#inferred`, `#hunch`, or carries duplicate provenance tokens. |
| `1` | `expired_endorsement` | Negative | Approval ended on or before `--effective-date`, was withdrawn, or was superseded. |
| `1` | `delegated_actor` | Negative | An agent wrote the approval acting for a principal (for example `person:nora > agent:helper`), not the human directly. |
| `1` | `wrong_revision` | Negative | Decision checksum changed, decision note changed since the approval was written, decision was superseded/expired/withdrawn, approval checksum changed, or endorsement points to a different line/revision. |
| `1` | `missing_pointer` | Negative | Approval has no pointer, an unresolved pointer (including one whose target note does not match), or points to itself. |
| `1` | `rejected` | Negative | Approval is a contradiction, contains rejection/negation phrasing, or there is an active stated human contradiction against the approval or decision. |
| `1` | `not_approved` | Negative | Wrong human actor, non-human actor, implicit author record, non-decision/wrong category, multiple pointers, conditional/modal/non-affirmative statement, non-canonical suffix, undated or not-yet-effective line, duplicate stamp/effective token, or missing evidence. |
| `2` | `unknown_source_coverage` | Incomplete | Truncated or `cut` response, pagination cap reached, incomplete/malformed `status.vault.skipped` index counters, unverified or mutated decision/source version in write log, unsupported YAML frontmatter, unresolved source, missing or empty cited `@mN`/`p.N`/date, drifted anchor, duplicate `line_id`, or mid-check snapshot/link change. |
| `2` | `missing_data` | Missing | Vault unavailable/out of reach, missing decision or approval note/line, or unavailable server session. |
| `2` | `invalid_input` | Invalid CLI | Malformed vault, path, checksum, line id, date, or non-person `--expected-actor`. |

Every JSON response includes `"grants_permission": false` and the full sorted
list of detected `reasons`. Each source entry reports both `file_complete` (the
source file was read whole) and `complete` (whole file retrieved, write-log
checksum bound, and cited location resolved with substantive content, tracked
independently of whether the source was classified as automated).

## Limitations

- **Read-only and advisory only**: a `0` exit reports what the visible record
  states; it grants no permissions, executes no action, and does not replace
  deployment or authorization gates.
- **Local identity trust**: local stdio sessions carry `identity_trust: "local"`
  and trust the local root, binary, and CLI flags. This tool does not
  cryptographically authenticate a person or verify the truth of source prose.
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
- **Conservative grammar and automated heuristics**: the affirmative grammar
  rejects modals, conditionals, negations, and multi-pointer approvals, and
  automated metadata/speakers/markers are checked across full sources; however,
  unmarked machine-generated prose or domain-specific human caveats outside these
  patterns still require human review.
- **Vault-aggregate skipped counts**: `status.vault.skipped` sums skipped files
  across all vaults the caller can read, so an unreadable or oversize file in
  another readable vault also triggers `incomplete_vault_index` until resolved.
- **Bounded pagination and snapshots**: reading is capped at 40 pages of 500
  lines (20,000 lines) and 16 link pages per call; larger files return
  `unknown_source_coverage`. A final consistency pass re-verifies vault reach,
  skipped counts, checksums, and both incoming and outgoing links, but MCP has
  no multi-call transaction and a change can still land after the command exits.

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
