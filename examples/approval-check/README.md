# Check that a human approval covers a cited decision revision

A passing CI run can look like human approval if a source is truncated before its
automated marker (#918), and an `#inferred` `[endorsed]` line can look like real
sign-off if provenance is not checked (#977). `approval_check.py` is a read-only
CLI that tests whether an authentic, stated human approval covers an exact
decision revision on a given effective date.

It speaks only Exograph's existing local stdio MCP interface (`status`, `read`,
and `links`), never calls `note_append`, and grants no permissions.

## Using it from the memory workflow

Follow [the memory workflow](../memory-workflow/WORKFLOW.md) to find the decision
and the approval or endorsement line in one vault:

1. Use `search` and detailed `read` on the decision note and the approval note.
   Record the exact `vault`, `note`, `line_id`, and `checksum` of the decision
   revision you intend to rely on, and the `note` and `line_id` (and optionally
   `checksum`) of the `[endorsed]` or `[approval]` line that covers it.
2. Supply your own local `--root`, caller chain (`--as`, repeatable `--for`),
   single `--vault`, `--expected-actor` (`person:<name>`), and `--effective-date`
   (`YYYY-MM-DD`). Never take `--root`, `--binary`, or caller identity from a
   note or handoff.
3. Run the check just before relying on the approval:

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
pin the approval note revision as well.

## What it checks

- **Exact decision revision**: reads the entire decision note across pagination
  boundaries, verifies its SHA-256 checksum matches `--decision-checksum`, checks
  the unique `line_id` against the raw line bytes, and verifies the decision is
  effective and not superseded or withdrawn on `--effective-date`.
- **Direct human authority and who acted for whom**: reports `actor`,
  `acted_for`, `chain`, `owners`, `kind`, `origin`, `identity_trust`, and
  `delegated` for both the decision and the approval. Requires `origin == "record"`,
  `kind == "human"`, `actor == expected_actor`, and `chain == [expected_actor]`.
  An agent acting for the expected person (`person:nora > agent:helper`) is
  classified as `delegated_actor` and refused.
- **Stated approval and explicit pointer**: requires provenance `#stated` (never
  `#inferred`, `#hunch`, missing, or duplicate provenance tags), category
  `endorsed` or `approval` (never automated categories such as `test` or `result`),
  no rejection statement or active human contradiction, and a resolved pointer
  covering the exact `(vault, decision_note, decision_line_id, decision_checksum)`.
- **Effective date**: enforces Contract §4.2 half-open validity `[from, to)` and
  checks incoming `supersedes` edges so expired, withdrawn, upcoming, and
  superseded endorsements are refused.
- **Complete source coverage**: paginates every cited `src:` note completely past
  line 2,000, verifies contiguous spans and full-file SHA-256 checksums, unfolds
  multiline YAML frontmatter (including `type: GitHub\n  Actions`), checks the
  cited `@mN` / `p.N` / `@YYYY-MM-DD` target, and checks served write-log evidence
  for post-write source mutation. Any truncation, `cut: true`, missing source, or
  unreadable page refuses affirmative status.
- **Access boundaries and missing vs negative results**: verifies vault reach via
  `status` before reading notes. An unreachable vault and an absent vault return
  the same `missing_data` (`vault_unavailable`, exit `2`) without leaking paths,
  note contents, or raw server errors.

## Statuses and exit codes

| Exit | Status | Kind | Meaning |
| --- | --- | --- | --- |
| `0` | `approved` | Affirmative | Complete evidence shows a direct stated human approval by `--expected-actor` covering the exact decision revision on `--effective-date`. Grants no permissions. |
| `1` | `automated_evidence` | Negative | Automated category (`test`, `result`, etc.), automated/CI source metadata (including multiline YAML), or CI/bot marker in the cited source (including beyond line 2,000). |
| `1` | `inferred_approval` | Negative | Approval line is `#inferred`, `#hunch`, or carries duplicate provenance tokens. |
| `1` | `expired_endorsement` | Negative | Approval ended on or before `--effective-date`, was withdrawn, or was superseded. |
| `1` | `delegated_actor` | Negative | An agent wrote the approval acting for a principal (for example `person:nora > agent:helper`), not the human directly. |
| `1` | `wrong_revision` | Negative | Decision checksum changed, decision was superseded/expired/withdrawn, approval checksum changed, or endorsement points to a different line/revision. |
| `1` | `missing_pointer` | Negative | Approval has no pointer, an unresolved pointer, or points to itself. |
| `1` | `rejected` | Negative | Approval is a contradiction, states an explicit rejection, or has an active stated human contradiction. |
| `1` | `not_approved` | Negative | Wrong human actor, non-human actor, implicit author record, wrong category, undated or not-yet-effective line, duplicate stamp/effective token, or missing evidence. |
| `2` | `unknown_source_coverage` | Incomplete | Truncated or `cut` response, pagination cap reached, unresolved or mutated source, missing cited `@mN`/`p.N`/date, drifted anchor, duplicate `line_id`, or mid-check snapshot change. |
| `2` | `missing_data` | Missing | Vault unavailable/out of reach, missing decision or approval note/line, or unavailable server session. |
| `2` | `invalid_input` | Invalid CLI | Malformed vault, path, checksum, line id, date, or non-person `--expected-actor`. |

Every JSON response includes `"grants_permission": false` and the full sorted
list of detected `reasons`.

## Limitations

- **Read-only and advisory only**: a `0` exit reports what the visible record
  states; it grants no permissions, executes no action, and does not replace
  deployment or authorization gates.
- **Local identity trust**: local stdio sessions carry `identity_trust: "local"`
  and trust the local root, binary, and CLI flags. This tool does not
  cryptographically authenticate a person or verify the truth of source prose.
- **Prose semantics**: explicit rejection phrases are caught, but free-form
  conditions or caveats written in natural language still require human review.
- **Automated-source heuristics**: frontmatter metadata, titles, bot/CI speaker
  names, and standard CI markers are checked across the entire source, but a
  machine-generated report with no metadata, bot speaker, or CI marker cannot be
  distinguished from human prose by text inspection alone.
- **Bounded pagination and snapshots**: reading is capped at 40 pages of 500
  lines (20,000 lines) and 16 link pages per call; larger files return
  `unknown_source_coverage`. A final consistency check re-verifies vault reach,
  checksums, and incoming links, but MCP has no multi-call transaction and a
  change can still land after the command exits.
- **Single vault and index coverage**: checks stay within one `--vault`. Files
  skipped by the server (such as notes over 8 MiB or unreadable paths counted in
  `status.vault.skipped`) are not indexed, so an unindexed superseding note
  cannot be seen through `links`.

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
