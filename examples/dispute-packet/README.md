# Carry an unresolved disagreement into a human review packet

When two visible records in Exograph disagree and the dispute is still open, a human
reviewer should see the strongest evidence on each side, any shared or flawed sources,
recorded authority rules, and what operational choice is requested—without inheriting
the prior conversation or letting repeated claims drown out the other side.

`dispute_packet.py` consumes Exograph's existing read-only tools (`status`, `read`,
`links`) via `exograph call`. It adds no schema, calls no `note_append`, refuses to write
files inside the Exograph root, makes no model or network calls, and never publishes
automatically. Python 3.9+ standard library only.

## Try it on synthetic fixtures

From the repository root, using the portable Rust build (or `exograph` on `PATH`):

```sh
cargo build --manifest-path rattle/rust/Cargo.toml --locked -p exograph
export EXOGRAPH=rattle/rust/target/debug/exograph

# 1. Run all offline and live tests in isolated temporary homes
python3 -B -m unittest discover -s examples/dispute-packet -v

# 2. Seed a disposable synthetic root (must be new or empty) and preview a packet
work=$(mktemp -d)
python3 examples/dispute-packet/fixtures.py "$work/root" --binary "$EXOGRAPH"
python3 examples/dispute-packet/dispute_packet.py build \
  --binary "$EXOGRAPH" --root "$work/root" --as person:maya \
  --vault team/platform --note decisions/retry-window.md --on 2026-12-03 \
  --choice "Hold the 2026-12-05 release or ship with a 30s temporary cap" \
  --option "Hold release" --option "Ship with 30s temporary cap"
```

## Use from an existing Exograph workflow

1. **Locate a disagreement** with your usual Exograph workflow (`search`, `read`,
   [`examples/current-answer/`](../current-answer/README.md), or
   [`examples/memory-review/`](../memory-review/README.md)).
2. **Preview the packet** (writes nothing and publishes nothing):

   ```sh
   python3 examples/dispute-packet/dispute_packet.py build \
     --root <root> --as person:<you> \
     --vault <vault> --note <path-or-title> [--line-id <12-hex>] \
     [--on YYYY-MM-DD] \
     [--question "Precise factual question"] \
     [--choice "Requested interim operational choice"] \
     [--option "Option A"] [--option "Option B"]
   ```

   Use `--format markdown` or `--format json` to emit exact UTF-8 bytes directly to stdout
   without writing (`--format preview` escapes control and invisible characters for terminal
   display; `--replay` is preview-only and refuses `--out-md`/`--out-json`).
   Pass `--budget N` (or `--md-budget` / `--json-budget`) to bound output size in UTF-8 bytes.

3. **Save local files outside the Exograph root only after confirmation** (no automatic publication):

   ```sh
   python3 examples/dispute-packet/dispute_packet.py build \
     --root <root> --as person:<you> \
     --vault <vault> --note <path-or-title> \
     --out-md /path/outside/root/review.md --out-json /path/outside/root/review.json
   ```

   The command prints the preview and pair digest, then prompts on stdin. Only typing
   `write` saves `0600` local files (never overwriting existing files, refusing any
   destination inside `--root` or via symlinks into it). The command checks the root
   identity and resolved destinations again after confirmation and creates files
   exclusively in the checked directories. Use a trusted, stable directory on a POSIX
   filesystem. Concurrent directory moves or mount changes are outside this guard.
   A pair of files is not a transaction. After a late error, inspect any partial
   output yourself. Automatic cleanup could delete an unrelated replacement file.
   For scripts, pass
   `--approve sha256:<pair-digest>` copied from the preview; any change to the
   tracked notes before the new build changes the digest and prevents the write.

4. **Check freshness before reuse** (for example, before acting on a packet shared earlier):

   ```sh
   python3 examples/dispute-packet/dispute_packet.py check \
     --root <root> --as person:<reviewer> \
     --packet review.json --markdown review.md [--approved sha256:<pair-digest>] \
     [--on YYYY-MM-DD] [--json]
   ```

   `check` validates the saved packet structure, checks optional `--approved` and
   `--markdown` SHA-256 digests, verifies every tracked note under the reviewer's own
   access boundary, and rebuilds the packet with the same build engine (requiring exact
   original-date snapshot reconstruction before ever returning `fresh`) so confirmation
   rules, withdrawals, effective-date expiries (including collapsed repetitions, recorded
   endorsements, questions, authority rules, and warnings), single-side caveats, and code anchors
   (including withdrawn claims) are checked even when the display is compact.
   `check` requires a live root. A replay only describes the original recording.

   A fresh result establishes that the evidence still matches for this reviewer.
   Another reader with access to the same notes can run the check. The packet's
   scope checksum detects accidental edits to the saved caller or vault list. Anyone
   who can edit the files can also recompute their checksums. To verify the exact
   scope, question and choice that a person approved, keep the preview digest
   separately and supply it with `--approved` along with both files. The digest
   does not establish the identity of whoever supplied it.

   Exit codes:
   - `0` (`fresh`): All tracked notes match, the saved packet's substantive content matches
     a fresh rebuild for `check`'s date within the caller's visible scope, and optional
     Markdown/approval digests match.
   - `1` (`stale`): Underlying records changed (e.g., a later same-note or cross-note
     `[supersedes]` withdrawal, a newly confirmed or revoked human endorsement, an
     `@effective` window starting or ending, a source update, a newly resolved source, a
     new shared-source or single-side caveat, or code anchor drift). Regenerate before acting.
   - `2` (`unverifiable`): Packet is damaged, malformed, or tampered with
     (`packet_content_mismatch` / `markdown_digest_mismatch` / `approved_digest_mismatch`),
     a tracked note is missing or outside the caller's reach, or a read/links call was cut
     or failed. Never treat `unverifiable` as `fresh` or `stale`.

5. **Inspect any visible claim directly** without inheriting the prior conversation:

   Every visible observation in both Markdown and JSON carries its exact `vault`, `note`,
   `line`, and `line_id` (verified against SHA-256 per contract §4.4), with note revisions
   in the freshness manifest. A reviewer can inspect any observation with:

   ```sh
   exograph call --root <root> --as person:<reviewer> read \
     '{"vault":"<vault>","note":"<note>","lines":[<line>,<line>],"verbosity":"detailed"}'
   ```

   or with [`examples/why/why.py`](../why/why.py):

   ```sh
   python3 examples/why/why.py --root <root> --as person:<reviewer> \
     --vault <vault> --note <note> --line-id <line-id>
   ```

6. **Record a resolution in Exograph** through your normal reviewed `note_append` workflow
   (for example, a `#stated` `[supersedes]` line naming every side's `#^<line_id>`). This
   tool never writes to vaults.

## What the packet preserves and separates

- **Operational choice vs. factual resolution**: Rendered in separate top-level Markdown
  sections and JSON keys (`operational_choice` vs. `factual_resolution`). Choosing an
  interim operational action does not settle the underlying factual disagreement.
- **Repetitions vs. distinct origins**: Identical normalized claims without contradictions
  between them are grouped under one side. Within each side, the packet selects the
  strongest representative in this deterministic order:
  1. Provenance (`#stated` > `#inferred` > `#hunch` > untagged),
  2. Evidence quality (every citation traced to a verified origin > a verified origin beside
     a missing or unverifiable citation > owner-fiat unsourced > missing/unverifiable source
     > no evidence),
  3. Human backing (human author or active human `#stated` endorsement),
  4. Distinct verified underlying origin count (descending),
  5. Latest effective/observation/written date (descending),
  6. Location tie-break `(vault, note, line, line_id)` (ascending).

  A claim whose citations are mixed (one verified, another missing or unverifiable) has
  `evidence_status: "partially_resolved"`, never `resolved`. A twin of equal provenance
  whose citations are all verified represents the side instead. Where a mixed claim does
  represent its side, for example as the only `#stated` one, Markdown shows
  `evidence:partially_resolved`, or `ev:partially_resolved` in the smallest packet.

  The packet reports both `claim_count` and `distinct_visible_origins` by tracing `src:`
  links through intermediate derived reports. Under tight byte budgets, repetitions
  collapse first so one repeated side cannot starve another competing side.
- **Shared sources, intermediate reports, and caveats**: Sources and intermediate derived
  reports cited by two or more sides appear under `shared_sources`. Incoming `links` on all
  cited origins and intermediate reports are inspected for visible warnings, caveats,
  defects, retractions, or contradictions (including separate review notes in the same
  vault), surfacing them as `challenges` on shared dependencies or under `source_caveats`
  for single-side sources—retained even in compact tiers. A `[contradiction]` that points
  at a line of a cited report is a challenge to that report. This holds also for an
  unsourced owner-fiat report, which counts as an origin (`dependency_kind: "origin"`)
  because nothing lies behind it.
- **Authority requirements**: Active `[authority]`, `[approval]`, `[governance]`,
  `[policy]`, and `[rule]` observations in scope are preserved with their provenance and
  inspection references. If an authority requirement is itself contradicted, `authority.status`
  is `"disputed"` while keeping the rule and its objection visible. When none exist,
  `authority.status` is explicitly `"not_recorded"` rather than implying anyone is
  authorized to settle. Authority, `[question]` and action lines are taken from the
  primary note and from every note reached over `contradicts`, `supersedes` or `endorses`
  links, together with objections to them. `--line-id` narrows the factual dispute to one
  line and what is linked to it. The notes reached from there keep their authority,
  question and action lines, as they do in a packet for the whole note.
- **Later withdrawals and endorsement validity**: Endorsement validity is evaluated before
  endorsements can confirm `#inferred`/`#hunch` replacements, so a withdrawn human
  endorsement cannot settle a dispute. Replacing only one side—or an unconfirmed
  replacement—never invents consensus.
- **Missing data vs. negative results**:
  - `unavailable` / `unverifiable` (exit 2): Missing or inaccessible target note, cut
    response, or tool error.
  - `coverage.status: "incomplete"`: A failed read, unreadable source, or cut/limited link
    walk left part of the visible scope unread. `coverage.gaps` names each failure, and
    unreadable sources are never classified as `resolved`. `dispute_status` then follows
    this order:
    1. `"unresolved"` if what was read already shows a conflict: two or more sides, an
       open contradiction, concurrent replacements, an unconfirmed replacement, or a
       contradiction pointer that does not resolve. The sides shown are real, but further
       sides, sources or caveats may be missing. Read `unresolved` together with
       `coverage.status`.
    2. `"incomplete_cannot_determine"` if nothing read shows a conflict. Incomplete
       discovery never yields a negative result, a settlement or a withdrawal.

    `check` needs a complete rebuild, so a packet saved with incomplete coverage never
    checks `fresh`.
  - `coverage.missing_or_inaccessible_sources` and `coverage.no_evidence_claims`: Flag
    unresolved citations and unsourced defects explicitly.
  - `dispute_status: "no_disagreement_found"` with `coverage.status: "complete"`: A
    negative result within the caller's visible scope only (compatible non-conflicting
    facts beside a single decision do not manufacture a fake dispute).
- **Access boundaries**: Uses the caller's `--as` / `--for` identity via `exograph call`.
  Vaults outside the caller's reach are never read, counted, or named. Both `build` and
  `check` report identical `unavailable` / `unverifiable` status for a nonexistent note and
  a note in an inaccessible vault.
- **Bounded Markdown and JSON**: Both outputs strictly obey UTF-8 byte caps. JSON is always
  valid parseable JSON linked to the Markdown SHA-256 digest. Caller-supplied questions and
  operational choices, single-side caveats, competing sides' inspectable references, and
  freshness metadata are never silently discarded; if a budget is too small to hold the
  minimal safe packet, `build` fails closed with exit 1 and reports the minimum required
  bytes.

## Limitations

- **No language model or prose understanding**: Side grouping matches normalized claim text
  and explicit Exograph pointers (`contradicts`, `supersedes`, `endorses`) plus distinct
  `[decision]` lines in the primary note and their replacements. Focusing on one
  such decision also follows the competing decisions in that note. Use a separate
  note per dispute to avoid grouping unrelated decisions. Two competing notes with different wording
  and no pointer in a different note will not be linked automatically; two rephrasings of
  the same side without identical normalized text stay separate sides rather than being
  merged by guess.
- **Within-vault pointers**: Per contract §4.4, Exograph line pointers do not cross vaults,
  so cross-vault disagreements are not linked automatically.
- **No snapshot across separate `exograph call` invocations**: `read` verifies full-note
  checksum continuity across pages, and `check` re-verifies notes and rebuilds the packet,
  but concurrent writes across different notes during a run can yield an inconsistent view;
  re-run `check` before acting.
- **Local `--as` trust model**: As with `exograph serve`, local CLI invocations trust the
  supplied `--as` / `--for` identity. Share saved packet files only with recipients
  entitled to read the same vault scope.
- **Source contents are not semantically audited**: `check` verifies source document
  checksums and incoming review links, not whether a source passage supports a claim's
  prose.
- **Minimum safe byte budget**: Because the packet refuses to drop competing sides,
  caller-supplied questions/choices, source caveats, safety notices, or freshness
  checksums, budgets below the minimal safe size fail closed rather than emitting a partial
  or one-sided packet.
- **CI**: Like other standalone examples under `examples/`, CI does not run this test suite
  automatically. Run `python3 -B -m unittest discover -s examples/dispute-packet -v` locally.
  The suite copies the existing [competing replacement cases](../../eval/resolution_cases/README.md)
  to a disposable root and checks both the open dispute and the later settlement.
  Set `EXOGRAPH_COMPARE` to a second binary to compare the shared-measurement packet
  byte for byte on two separately seeded roots.

## Files

| File | Purpose |
| --- | --- |
| [dispute_packet.py](dispute_packet.py) | Packet generator (`build`) and freshness verifier (`check`) |
| [fixtures.py](fixtures.py) | Public synthetic fixture seeder for all scenarios |
| [test_dispute_packet.py](test_dispute_packet.py) | Colocated offline unit tests and live Exograph integration tests |
| [README.md](README.md) | Workflow usage guide, design invariants, and limitations |
