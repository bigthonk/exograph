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
   `[approval]` line to a separate review note with an explicit affirmative
   statement and pointer `[[Decision Note#^<line_id>]]`. Reading those notes in
   the writing session records their exact checksums in Exograph's write log
   (`served` evidence edges).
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
  decision note across pagination boundaries, verifies its category is
  decision-bearing (`decision`, `rule`, `requirement`, `policy`, or `supersedes`),
  checks its SHA-256 checksum matches `--decision-checksum`, checks the unique
  `line_id` against raw line bytes, verifies the decision holds on
  `--effective-date`, and requires Exograph's write-log `evidence` edges to show
  that the approval writer's session was served that exact `--decision-checksum`
  (catching post-endorsement edits to the decision note even when the cited line
  itself was untouched).
- **Direct human authority and who acted for whom**: reports `actor`,
  `acted_for`, `chain`, `owners`, `kind`, `origin`, `identity_trust`, and
  `delegated` for both the decision and the approval. Requires `origin == "record"`,
  `kind == "human"`, `actor == expected_actor`, and `chain == [expected_actor]`.
  An agent acting for the expected person (`person:nora > agent:helper`) is
  classified as `delegated_actor` and refused.
- **Stated affirmative approval and explicit pointer**: requires provenance
  `#stated` (never `#inferred`, `#hunch`, missing, or duplicate tokens),
  category `endorsed` or `approval` (never automated categories such as `test`
  or `result`), explicit affirmative wording with no rejection/conditional
  language or active human contradiction, and every `[[Target#^line_id]]`
  pointer resolved against its own target note title/path with coverage of the
  exact decision revision.
- **Effective date**: enforces Contract §4.2 half-open validity `[from, to)` and
  checks incoming `supersedes` edges so expired, withdrawn, upcoming, and
  superseded endorsements are refused.
- **Complete source coverage**: paginates every cited `src:` note completely past
  line 2,000, verifies contiguous spans, full-file SHA-256 checksums, and
  write-log `evidence` version binding. Strictly parses YAML frontmatter
  (including multiline scalars such as `type: GitHub\n  Actions` and quoted
  keys, failing closed on unsupported YAML), inspects cited messages (`@mN`),
  page sections (`p.N`), delimited dates (`@YYYY-MM-DD`), and whole documents
  for automated/CI/agent markers and substantive content. Direct owner-fiat
  (`unsourced`) is allowed only for the expected human actor directly, must
  contain a non-empty, non-automated venue/rationale, and can be disabled with
  `--require-source`.
- **Index completeness and access boundaries**: verifies caller reach via
  `status` before disclosing any vault state. An unreachable vault and an absent
  vault return identical `missing_data` (`vault_unavailable`, exit `2`) without
  leaking paths, note contents, skipped counts, or raw server errors. For a
  readable vault, non-zero `status.vault.skipped` (`oversize` or `unreadable`)
  causes `unknown_source_coverage` (`incomplete_vault_index`, exit `2`) because
  a superseding note could live in a skipped file.

## Statuses and exit codes

| Exit | Status | Kind | Meaning |
| --- | --- | --- | --- |
| `0` | `approved` | Affirmative | Complete evidence shows a direct stated human approval by `--expected-actor` bound to the exact decision revision on `--effective-date`. Grants no permissions. |
| `1` | `automated_evidence` | Negative | Automated approval/decision category, automated/CI source metadata (including multiline or quoted YAML), CI/bot/agent speaker or marker (including beyond line 2,000 or inside cited pages), or automated `unsourced` rationale. |
| `1` | `inferred_approval` | Negative | Approval line is `#inferred`, `#hunch`, or carries duplicate provenance tokens. |
| `1` | `expired_endorsement` | Negative | Approval ended on or before `--effective-date`, was withdrawn, or was superseded. |
| `1` | `delegated_actor` | Negative | An agent wrote the approval acting for a principal (for example `person:nora > agent:helper`), not the human directly. |
| `1` | `wrong_revision` | Negative | Decision checksum changed, decision note changed since the approval was written, decision was superseded/expired/withdrawn, approval checksum changed, or endorsement points to a different line/revision. |
| `1` | `missing_pointer` | Negative | Approval has no pointer, an unresolved pointer (including one whose target note does not match), or points to itself. |
| `1` | `rejected` | Negative | Approval is a contradiction, contains rejection/negation phrasing, or has an active stated human contradiction. |
| `1` | `not_approved` | Negative | Wrong human actor, non-human actor, implicit author record, non-decision/wrong category, conditional or non-affirmative text, undated or not-yet-effective line, duplicate stamp/effective token, or missing evidence. |
| `2` | `unknown_source_coverage` | Incomplete | Truncated or `cut` response, pagination cap reached, incomplete vault index (`skipped` files), unverified or mutated decision/source version in write log, unsupported YAML frontmatter, unresolved source, missing or empty cited `@mN`/`p.N`/date, drifted anchor, duplicate `line_id`, or mid-check snapshot change. |
| `2` | `missing_data` | Missing | Vault unavailable/out of reach, missing decision or approval note/line, or unavailable server session. |
| `2` | `invalid_input` | Invalid CLI | Malformed vault, path, checksum, line id, date, or non-person `--expected-actor`. |

Every JSON response includes `"grants_permission": false` and the full sorted
list of detected `reasons`. Each source entry reports both `file_complete` (the
source file was read whole) and `complete` (file retrieval, write-log version
binding, and citation target coverage all succeeded).

## Limitations

- **Read-only and advisory only**: a `0` exit reports what the visible record
  states; it grants no permissions, executes no action, and does not replace
  deployment or authorization gates.
- **Local identity trust**: local stdio sessions carry `identity_trust: "local"`
  and trust the local root, binary, and CLI flags. This tool does not
  cryptographically authenticate a person or verify the truth of source prose.
- **Separate review note requirement**: because Exograph's `links(kind=["evidence"])`
  records checksums served *before* `note_append`, an approval appended to the
  decision note itself changes that note's checksum and cannot be bound via
  served evidence to the post-append revision. Record approvals in a separate
  review note after reading the decision note.
- **Prose semantics and automated heuristics**: explicit rejection, conditional,
  and affirmative keywords are checked, and automated metadata/speakers/markers
  are scanned across full sources, but nuanced human caveats or unmarked
  machine-generated prose still require human review.
- **Vault-aggregate skipped counts**: `status.vault.skipped` sums skipped files
  across all vaults the caller can read, so an unreadable or oversize file in
  another readable vault also triggers `incomplete_vault_index` until resolved.
- **Bounded pagination and snapshots**: reading is capped at 40 pages of 500
  lines (20,000 lines) and 16 link pages per call; larger files return
  `unknown_source_coverage`. A final consistency pass re-verifies vault reach,
  skipped counts, checksums, and incoming links, but MCP has no multi-call
  transaction and a change can still land after the command exits.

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
