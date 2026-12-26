# Carry an unresolved disagreement into a human review packet

When two visible records in Exograph disagree and the dispute is still open, a human
reviewer should see the strongest evidence on each side, any shared or flawed sources,
recorded authority rules, and what operational choice is requested—without inheriting
the prior conversation or letting repeated claims drown out the other side.

`dispute_packet.py` consumes Exograph's existing read-only tools (`status`, `read`,
`links`) via `exograph call`. It adds no schema, calls no `note_append`, makes no model
or network calls, and never publishes automatically. Python 3.9+ standard library only.

## Try it on synthetic fixtures

From the repository root, using the portable Rust build (or `exograph` on `PATH`):

```sh
cargo build --manifest-path rattle/rust/Cargo.toml --locked -p exograph
export EXOGRAPH=rattle/rust/target/debug/exograph

# 1. Run all offline and live tests in isolated temporary homes
python3 -B -m unittest discover -s examples/dispute-packet -v

# 2. Seed a disposable synthetic root and preview a packet (writes nothing)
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

   Use `--format markdown` or `--format json` to print one view to stdout without writing.
   Pass `--budget N` (or `--md-budget` / `--json-budget`) to bound output size in UTF-8 bytes.

3. **Save local files only after confirmation** (no automatic publication):

   ```sh
   python3 examples/dispute-packet/dispute_packet.py build \
     --root <root> --as person:<you> \
     --vault <vault> --note <path-or-title> \
     --out-md review.md --out-json review.json
   ```

   The command prints the preview and pair digest, then prompts on stdin. Only typing
   `write` saves `0600` local files (never overwriting existing files). For scripts, pass
   `--approve sha256:<pair-digest>` copied from the preview; any change to the underlying
   notes changes the digest and refuses to write.

4. **Check freshness before reuse** (for example, before acting on a packet shared earlier):

   ```sh
   python3 examples/dispute-packet/dispute_packet.py check \
     --root <root> --as person:<reviewer> \
     --packet review.json --markdown review.md [--on YYYY-MM-DD] [--json]
   ```

   Exit codes:
   - `0` (`fresh`): All tracked derived notes and source notes match their recorded
     checksums, no tracked claim was withdrawn/superseded/ended or gained a new cross-note
     dispute, no tracked code anchor drifted, and the Markdown digest matches.
   - `1` (`stale`): Underlying records changed (e.g., a later same-note or cross-note
     `[supersedes]` withdrawal, an `@effective` end date passing, a source update, a new
     shared-source challenge, or code anchor drift). Regenerate before acting.
   - `2` (`unverifiable`): Packet is damaged or mismatched, a tracked note is missing or
     outside the caller's reach, or a read/links call was cut or failed. Never treat
     `unverifiable` as `fresh` or `stale`.

5. **Inspect any visible claim directly** without inheriting the prior conversation:

   Every visible claim in both Markdown and JSON carries its exact `vault`, `note`, `line`,
   and `line_id` (verified against SHA-256 per contract §4.4), with note revisions in the
   freshness manifest. A reviewer can inspect any claim with:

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
  between them are grouped under one side. The packet ranks the strongest representative
  first (`#stated` > `#inferred` > `#hunch`, resolved evidence > unsourced > missing, human
  backing > AI, then deterministic location) and reports both `claim_count` and
  `distinct_visible_origins` by tracing `src:` links through intermediate derived reports.
  Under tight byte budgets, repetitions collapse first so one repeated side cannot starve
  another competing side.
- **Shared sources and flawed measurements**: Sources cited directly or transitively by
  two or more sides appear under `shared_sources`. Incoming `links` on those sources are
  inspected for visible warnings, caveats, defects, retractions, or contradictions (even
  in separate review notes of the same vault), surfacing them as `challenges` with
  `flaw_flagged: true`.
- **Authority requirements**: Active `[authority]`, `[approval]`, `[governance]`,
  `[policy]`, and `[rule]` observations in the dispute scope are preserved with their
  provenance. When none exist, `authority.status` is explicitly `"not_recorded"` rather
  than implying anyone is authorized to settle.
- **Later withdrawals**: Ended `@effective` windows and confirmed `#stated` (or
  human-endorsed) `[supersedes]` replacements move earlier claims into `withdrawn`.
  Replacing only one side—or an unconfirmed `#inferred`/`#hunch` replacement—never invents
  consensus.
- **Missing data vs. negative results**:
  - `unavailable` / `unverifiable` (exit 2): Missing or inaccessible target note, cut
    response, or tool error.
  - `coverage.status: "incomplete"`: A link walk or read hit a gap/limit; never treated as
    proof that no contradiction or shared source exists.
  - `coverage.missing_or_inaccessible_sources` and `coverage.no_evidence_claims`: Flag
    unresolved citations and unsourced defects explicitly.
  - `dispute_status: "no_disagreement_found"` with `coverage.status: "complete"`: A
    negative result within the caller's visible scope only.
- **Access boundaries**: Uses the caller's `--as` / `--for` identity via `exograph call`.
  Vaults outside the caller's reach are never read, counted, or named. Both `build` and
  `check` report identical `unavailable` / `unverifiable` status for a nonexistent note and
  a note in an inaccessible vault.
- **Bounded Markdown and JSON**: Both outputs strictly obey UTF-8 byte caps. JSON is always
  valid parseable JSON linked to the Markdown SHA-256 digest. If a budget is too small to
  hold even the minimal safe packet (all competing sides' inspectable references,
  operational/factual separation, authority status, shared-source flags, and freshness
  metadata), `build` fails closed with exit 1 and reports the minimum required bytes.

## Limitations

- **No language model or prose understanding**: Side grouping matches normalized claim text
  and explicit Exograph pointers (`contradicts`, `supersedes`, `endorses`). Two competing
  notes with different wording and no pointer in a different note will not be linked
  automatically; two rephrasings of the same side without identical normalized text stay
  separate sides rather than being merged by guess.
- **Within-vault pointers**: Per contract §4.4, Exograph line pointers do not cross vaults,
  so cross-vault disagreements are not linked automatically.
- **No snapshot across separate `exograph call` invocations**: `read` verifies full-note
  checksum continuity across pages, and `check` re-verifies notes and incoming links, but
  concurrent writes across different notes during a run can yield an inconsistent view;
  re-run `check` before acting.
- **Local `--as` trust model**: As with `exograph serve`, local CLI invocations trust the
  supplied `--as` / `--for` identity. Share saved packet files only with recipients
  entitled to read the same vault scope.
- **Source contents are not semantically audited**: `check` verifies source document
  checksums and incoming review links, not whether a source passage supports a claim's
  prose.
- **Minimum safe byte budget**: Because the packet refuses to drop competing sides, safety
  notices, or freshness checksums, very tiny budgets below the minimal safe size (typically
  ~1.0 KiB Markdown / ~3.0 KiB JSON for a 2-sided dispute with 4 tracked notes) fail closed
  rather than emitting a partial or one-sided packet.
- **CI**: Like other standalone examples under `examples/`, CI does not run this test suite
  automatically; run `python3 -B -m unittest discover -s examples/dispute-packet -v` locally.

## Files

| File | Purpose |
| --- | --- |
| [dispute_packet.py](dispute_packet.py) | Packet generator (`build`) and freshness verifier (`check`) |
| [fixtures.py](fixtures.py) | Public synthetic fixture seeder for all scenarios |
| [test_dispute_packet.py](test_dispute_packet.py) | Colocated offline unit tests and live Exograph integration tests |
| [README.md](README.md) | Workflow usage guide, design invariants, and limitations |
