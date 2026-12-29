# Compare evidence available at dispatch with a later backdated correction

An effective date alone cannot show what a worker knew when an action was dispatched.
In the [time axes evaluation](../../eval/time_axes/README.md), Harbor set a €50 refund
limit on 2 February 2026, raised it to €80 from 16 February on a 13 February call, and
wrote that correction down on 10 March. Question `known-feb-20` in `eval/time_axes/case.json`
documents this gap: querying `as_of: 2026-02-20` today returns €80 (making a justified
€50 dispatch look negligent), and no server tool answers write-time history.

This standalone command addresses that gap for preserved dispatch captures without altering
the frozen v2 server contract or `eval/time_axes`. It compares two things for the
**same effective day**:

1. A **preserved read packet** captured from Exograph at dispatch (`capture`), bound by
   its independently retained `sha256:` digest, and
2. A **current scoped reading** against the reviewer's current root and caller chain (`compare`).

Unlike [`examples/recorded-history`](../recorded-history/README.md), it **never infers**
what an actor read from `written` or observation timestamps. When a capture is missing,
unbound, mismatched or incomplete, historical dispatch evidence stays `unknown`.
`known-feb-20` itself remains `unsupported` by raw server tools (as `eval/time_axes/run.py`
verifies); this command adds the preserved-packet workflow for comparing dispatch evidence
against later backdated corrections.

## Try it offline on Harbor

Use Python 3.11+ on a POSIX system and the portable Rust rewrite. Run from the
repository root in a subshell with an isolated temporary directory; neither root is
modified.

```sh
cargo build --locked --manifest-path rattle/rust/Cargo.toml -p exograph
export EXOGRAPH=rattle/rust/target/debug/exograph

(
set -eu
work=$(mktemp -d)
cp -R eval/time_axes/root "$work/before"
cp -R eval/time_axes/root "$work/after"
python3 -c 'import json; from pathlib import Path
case = json.loads(Path("eval/time_axes/case.json").read_text())
note = Path(case["vault"]) / case["note"]
with (Path("'"$work/after/vaults"'") / note).open("a") as f:
    f.write(case["correction"]["line"] + "\n")'

# 1. Capture the read packet available at dispatch for 2026-02-20 and keep its digest.
digest=$(python3 -B examples/dispatch-history/dispatch_history.py capture \
  --binary "$EXOGRAPH" --root "$work/before" --as person:alice \
  --vault team/harbor --note decisions/harbor-refunds.md \
  --effective 2026-02-20 --out "$work/dispatch.json" "refund limit" \
  | python3 -c 'import json, sys; print(json.load(sys.stdin)["digest"])')

# 2. Harbor late correction: originally €50, currently €80 (superseded after dispatch).
python3 -B examples/dispatch-history/dispatch_history.py compare \
  --binary "$EXOGRAPH" --root "$work/after" --as person:alice \
  --vault team/harbor --note decisions/harbor-refunds.md \
  --effective 2026-02-20 --packet "$work/dispatch.json" \
  --expected-digest "$digest" "refund limit"

# 3. No-change control: originally €50, currently €50 (unchanged).
python3 -B examples/dispatch-history/dispatch_history.py compare \
  --binary "$EXOGRAPH" --root "$work/before" --as person:alice \
  --vault team/harbor --note decisions/harbor-refunds.md \
  --effective 2026-02-20 --packet "$work/dispatch.json" \
  --expected-digest "$digest" "refund limit"

# 4. Missing capture: historical dispatch evidence is unknown (not inferred from timestamps).
python3 -B examples/dispatch-history/dispatch_history.py compare \
  --binary "$EXOGRAPH" --root "$work/after" --as person:alice \
  --vault team/harbor --note decisions/harbor-refunds.md \
  --effective 2026-02-20 "refund limit"

rm -rf "$work"
)
```

Run the colocated test suite (uses isolated temporary homes and verifies both roots stay
unchanged, including Harbor late correction, `note_append`, no-change controls, missing,
unbound and mismatched captures, access revocation, line redaction, changed source files,
negative results, packets that name a path outside the vault, a recorded author kind or
citation that the server does not confirm, and a note searched together with its siblings):

```sh
EXOGRAPH=rattle/rust/target/debug/exograph \
  python3 -B -m unittest discover -s examples/dispatch-history -v
```

## Use this from the existing memory workflow

1. **Before dispatching an action**, follow the
   [existing memory workflow](../memory-workflow/WORKFLOW.md) to verify identity, vault
   scope, sources and the active decision for the target effective day.
2. **Preserve the dispatch read packet** using `capture` with the same `--vault`,
   exact derived `--note` path, `--effective YYYY-MM-DD`, caller chain (`--as` and any
   `--for` flags in chain order) and decision words. Write `--out` to a new owner-only
   (`0600`) file **outside `--root`** inside the same access audience, and record the
   printed `sha256:` `digest` separately (for example in the dispatch ticket or audit log).
3. **During a later review**, run `compare` against the **reviewer's own** current root
   and caller chain, passing both `--packet` and the independently retained
   `--expected-digest`. Scope fields alone cannot distinguish two captures of the same
   vault, note, day and query taken before and after a correction, so an unbound packet
   without `--expected-digest` leaves historical dispatch evidence `unknown`
   (`unbound_packet`). Never take `--root`, `--binary`, `--as`, `--for`, `--vault`,
   `--note`, `--effective` or `--expected-digest` from the packet itself.
4. **Read `status`, `supportable_claims` and `difference` together**:
   - Only trust `dispatch.choices` when `supportable_claims.dispatch_evidence_known` is
     `true`.
   - When `status` is `changed` and `difference.kind` is `superseded_after_dispatch`,
     inspect `difference.changes` for the originally evidenced line, the current
     superseding line, `effective_from`, `observed` (`date`) and `written`.
   - When `status` is `unchanged` and `difference.kind` is `same_choice_later_superseded`
     (for example Harbor on `2026-02-10` after a correction starting `2026-02-16`), the
     choice on that effective day did not change, while `difference.changes` cites the
     later superseder that now closes its validity range. When a previously closing
     replacement is itself voided or extended so the interval reopens or shifts without a
     new closer, `difference.kind` is `same_choice_validity_changed` (`validity_reopened`
     or `validity_extended`).

## Reading the output: negative results vs missing data

Each side (`dispatch` and `current`) reports one of four states:

| State | Meaning |
| --- | --- |
| `current` | One stated (or human-endorsed) observation holds on `--effective`. |
| `disputed` | Multiple incompatible or contradicting observations hold on `--effective`. |
| `none` | **Negative result.** A complete, verified reading of the scoped note established that no matching decision applied on `--effective` (`not_yet`, `ended`, or `no_matching_observation`). |
| `unknown` | **Missing or unverified data.** No choice or negative result can be established; check `reason`. |

Common `unknown` reasons:

| Reason | Meaning |
| --- | --- |
| `missing_packet` | No `--packet` was given or the file does not exist. Historical dispatch evidence is unknown; timestamps are never used as a fallback. |
| `unbound_packet` | A `--packet` was supplied without `--expected-digest`. Without an independently retained digest, two same-scope captures from different times cannot be told apart. |
| `mismatched_packet` | The packet's `vault`, `note`, `effective` day, `query` or `--expected-digest` does not match this review. No packet content is displayed. |
| `invalid_packet` | The packet failed JSON, duplicate-key, nesting-depth, regular-file / final-component `O_NOFOLLOW`, 2 MiB size, digest, Contract v2 shape, vault-scope, note-path, unused-response, cross-response metadata consistency or search-vs-note consistency checks. It is also the reason when the server, reading the packet's own Markdown under the current root's configuration and author records, does not give what the packet records of a line: its dates, its pointers, its author's actor, kind or chain, or the target or position of a citation. |
| `incomplete_packet` | The packet lacked a required response or contained a `cut`, `skipped`, `unindexed`, `partial` or error response. |
| `not_found` | The vault or note is absent or outside the current caller's Exograph access boundary. Authorization denial and absent notes produce identical output and withhold all packet content. |
| `restricted_or_unavailable` | An observation line evidenced in the dispatch packet is no longer present verbatim in a note readable by the current caller; dispatch content is withheld rather than displaying newly restricted or redacted text. |
| `undated` | A matching observation lacks an effective range / observation date (such as Harbor's `box supplier` on `2026-02-20`), so applicability on `--effective` is unknown rather than negative. |
| `unconfirmed`, `unconfirmed_replacement`, `indirect`, `leads_only` | The record has only unconfirmed inferences, indirect links or partial leads, not a settled decision. |
| `incomplete`, `server_unavailable` | The live scoped read could not be completed (for example due to local OS filesystem permission errors, symlinks inside the root, skipped files or truncated replies, or a search that left out a line of the note that holds the words) or the local server could not start. All packet content is withheld. |

`capture` exits `0` on a complete capture, `1` on an unavailable, oversized (> 2 MiB
serialized), incomplete or unverifiable capture (writing nothing), and `2` on invalid CLI
arguments or an `--out` path that is inside `--root`, already exists, or has a symlink
final component.
`compare` exits `0` when it prints the JSON report (including `unknown`) and `2` on
invalid CLI arguments.

## Access boundaries and limitations

- **Current access always wins.** `compare` checks the reviewer's current Exograph
  authorization for `--vault` and `--note` on the current root before inspecting the
  packet. If the vault or note is outside the caller's authorized scope or absent, both
  sides return `not_found` with no packet content displayed. Local OS filesystem read
  failures (such as `PermissionError` on a file inside the root) return `incomplete` and
  likewise withhold all packet content. If an individual observation line from the packet
  is no longer present verbatim in the reviewer's current readable notes (for example
  after redaction or deletion), `dispatch` returns `restricted_or_unavailable` without
  displaying that text. If a cited source file was removed or modified since dispatch, its
  `file` metadata is withheld (`resolved: false`, `current_status: "unavailable"` or
  `"changed"`) and `incomplete_evidence` is flagged; a historical citation never silently
  adopts a newer source file's checksum.
- **What a packet proves and does not prove.** A preserved read packet records what
  Exograph's read tools served in that scoped read. It cannot prove that a human or agent
  actually noticed, understood or acted on those lines, or rule out information read
  outside that scope.
- **A capture is checked the way `compare` will check it.** Before `capture` reports
  success it serves the packet's own notes from a scratch root and asks again. If that
  does not give the reading the packet holds, it prints `capture failed:
  unverifiable_capture` and writes nothing. This is so for a note whose path is longer
  than the 1,024 characters or 64 segments that a search takes as `path`: it is searched
  by a directory above it, and when a sibling note matches too, the packet would hold
  hits that its own notes cannot give again. Such a note is captured only while no
  sibling matches.
- **Who wrote a line is what the current root says.** An endorsement counts only from a
  human author. `compare` asks the server, under the current root's configuration and
  author records, who wrote each preserved line. If it names another actor, kind or
  chain than the packet records, or none, the dispatch side is `unknown`
  (`invalid_packet`), also for a genuine packet from a time when the root said otherwise.
- **Words are compared as the resolver compares them.** A line of the note that holds a
  query word anywhere in its text, in any case, with every other word in the line or in
  the note's title, must be among the matches of the search, or the reading is
  `incomplete`. `limit` is held by `limits`. The server itself looks for words by their
  beginnings, so a query word that only occurs inside a longer word of such a line
  (`arbor` in `Harbor`) gives `incomplete` and not a negative result. So does a line that
  holds one of several words in a note whose title the text does not settle.
- **Not a cryptographic signature.** The packet's `digest` checks accidental corruption
  and pairs with `--expected-digest`, but anyone who can replace both the packet and the
  digest can forge a capture. Retain packets and digests in operator-controlled storage
  within the same audience.
- **Append-only assumption for displayed history.** Exograph corrects decisions by
  appending `[supersedes]` lines rather than editing or deleting old lines. If an older
  line was edited or deleted in place, this tool conservatively refuses to display its old
  text from the packet to avoid revealing newly restricted content.
- **Offline, size and path limits.** Both `capture` and `compare` snapshot
  `exograph.toml` and the selected vault into a private `/tmp` scratch directory (leaving
  both source roots unchanged) and strip configured `[[repo]]` entries so the server never
  fetches remotes. Code anchors are preserved with a `code_not_checked` warning and no
  `drift` field. Local `--as` / `--for` identity flags rely on local trust. Roots must be
  small and quiescent (no symlinks inside the root or vault walk, up to 1,000 files /
  32 MiB total / 8 MiB per file, notes fitting within 20 pages of 400 lines), and a
  serialized dispatch packet is capped at 2 MiB on both `capture` and `compare`.
  Every note a packet names must be a Markdown path inside the vault: relative, with no
  empty, `.` or `..` part and no directory that starts with a dot. `compare` checks this
  when it reads the packet, again when it takes the preserved notes from it, and the
  scratch server checks every file it is given before it makes a directory or a file.
  Packet reads and writes enforce `O_NOFOLLOW` on the final pathname component (parent
  directories are trusted by the caller, except that `--out` must never resolve inside
  `--root`, verified by both lexical containment and `(st_dev, st_ino)` identity checks
  across `--root` and its subdirectories to catch symlinks, case-insensitive aliases and
  descendant bind mounts).
