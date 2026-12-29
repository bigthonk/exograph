# Which decisions should somebody look at again?

Noor is back at the print shop after a month. Eight of the notes' code pins now point at
changed or missing code, or cannot be compared. Which decisions can still lead somebody wrong,
and which should she look at first? This client reads the notes she may read and gives her a
queue of decisions, each with the reasons for its place.

## Try it offline

From the repository root, with Python 3.9+, Git 2.29+ and Cargo, run

```sh
cargo build --manifest-path rattle/rust/Cargo.toml --locked -p exograph
work=$(mktemp -d)
python3 examples/memory-review/sample.py "$work/shop"
python3 examples/memory-review/memory_review.py --root "$work/shop" --as person:noor --on 2026-11-10
python3 examples/memory-review/memory_review.py --root "$work/shop" --as person:kit --on 2026-11-10 --json
```

The shop, its people and its code are made up ([fixture](fixture/root/vaults)). After the build,
no network, credentials, model or running server is needed. The scripts take `--binary PATH`
for another build. The first of Noor's nine items, shortened:

```text
1. org/exports.md:12 #^54b1e00c327e
   Why here: First of all, with competing, the most pressing kind found.
   COMPETING  Statements that hold on the same day compete, so two readers can act differently.
     org/exports.md:13 #^032c21a16d5f replaces org/exports.md:12 #^54b1e00c327e
     org/exports.md:14 #^90718e1b3cb0 replaces org/exports.md:12 #^54b1e00c327e
   CODE_GONE  The pinned file or symbol is not at the indexed head. It was renamed, moved or removed.
     cited: code://example.test/copperplate/shop/exports.py#columns@097a2112b055717843e1b4fec6d1eaafee91bca9
     by: org/exports.md:13 #^032c21a16d5f; org/exports.md:14 #^90718e1b3cb0
```

Kit is not in the billing team. Kit's queue has eight items, and nothing in it, no count either,
tells of the ninth.

## Which repair would help most?

Add `--grouped` to the same command to see common repairs before the individual decisions.

```sh
python3 examples/memory-review/memory_review.py --root "$work/shop" --as person:noor --on 2026-11-10 --grouped
```

Noor gets five repairs. For example, `REPO_UNAVAILABLE` points to the archive repository,
decision 6 and the pin in `org/exports.md`. Check the mirror first, then run the review
again. The client makes no repairs. Each entry gives a next check, the cited evidence and
the lines that use it. Use the decision number to find the statements in the ordinary queue
(for decision 6, use `--skip 5 --limit 1` without `--grouped`).

More current decisions come first. Ties follow this severity order, then vault and target.

| Cause | What shares a check |
| --- | --- |
| `pointer_missing`, `source_missing` | The same missing line pointer or source title in the same vault. |
| `repo_unavailable` | Pins with no head in a repository absent from detailed `status` or with no indexed ref. Check configuration and access before assuming it was deleted. |
| `revision_missing` | The same repository and full revision, even across files. The server reported an indexed head but could not resolve the commit in that mirror. |
| `code_gone`, `code_changed`, `place_changed` | The same kind of drift at the same code location as written, ignoring the pinned revision. Different symbols stay separate, even if one file move might explain both. |
| `unknown` | Each uncertain finding stands alone, including ambiguous short revisions in an indexed repository and targets cut short by the server. |

With `--json`, `repairs.total` counts groups, `repairs.affected` counts distinct decisions,
and `repairs.findings` counts open reference findings. A decision can need several repairs,
so only the findings add up across groups. Repeating a citation within one decision adds
no weight. Disputes and lack of evidence have no target to repair. History and rechecked
pins stay set aside.

For an unconfigured repository the server and client take the first three segments
of the pin as its id. Check that guess before acting. It can combine different
repositories under the same subgroup.

Counts cover the scan before paging. The same `--skip` and `--limit` apply to each queue.
Each group lists up to ten decisions and ten findings per decision, with omission counts.
Page through the individual queue to inspect other decisions. The same identity, vault
filter and coverage limits apply. If detailed repository status fails or is incomplete,
unresolved pins stay separate and coverage is partial. A partial scan with zero repairs
leaves the question open.

## The order

The first kind that a decision has sets its place, then the second, and so on. How many
findings it has does not count. Decisions with the same kinds are in the order of vault, note
and line. `Why here` names the comparison with the item before.

| Kind | What was found |
| --- | --- |
| `competing` | Two or more statements about the decision hold on the day: one contradicts another, two replace the same line, or a replacement is only `#inferred` or a `#hunch` and no person has endorsed it. |
| `pointer_missing` | A `[supersedes]` or `[contradiction]` line names a line that is not there, for example because somebody edited it. The line it meant may still read as current. This stays open when that line is replaced in turn, until what replaced it also replaces a decision or a later line of one. |
| `source_missing` | A cited source is not in the vault. |
| `code_unavailable` | The server could not compare a code pin (`unresolved`). The grouped view checks for a common cause. |
| `code_gone` | The pinned file or symbol is not at the indexed head. |
| `code_changed` | The pinned symbol has other text at the indexed head. |
| `place_changed` | The pinned lines or file have other text there. An edit elsewhere in the file can do that. |
| `no_evidence` | The line cites no source and no code, and does not say who decided it. |

A finding asks a person to look. It never says that a decision is wrong, and the decision holds
until somebody replaces it. To see pinned and current code side by side, use
[drift-review](../drift-review/README.md), or `read` with the `cited` and `now` anchors.

## What is grouped, and what is set aside

- An item is one decision: the `[decision]` line, and the lines that replace or contradict it,
  followed from line to line. Decisions that one line replaces or contradicts together share an
  item. Something that several of its statements cite is one finding that
  names each of them. A line that a note holds twice is one statement, with both line numbers.
  Competing statements are always listed separately.
- Which line holds follows the rules of [current-answer](../current-answer/README.md): a
  replacement counts from its own day, and only if it was stated or a person endorsed it. It has
  to name every side of a dispute to settle it.
- `SET ASIDE` has the findings about lines that do not hold on the day (`superseded`, `ended`,
  `withdrawn` before its first day, or `upcoming`), apart from the open work.
- It also has code that a person has rechecked: a stated `[endorsed]` line that points at the
  decision and pins the same place as it is now, or reconciles a `code_gone` pin with its exact
  replacement pin (see below). If that code changes again, the decision is back in the queue. A
  person's endorsement also answers `no_evidence`. An agent's does neither.

## Endorsing a moved symbol

If a pinned symbol is gone, check the replacement yourself. Use `read` on the old and new
`code://` anchors. If the decision still holds, use `note_append` in the decision's vault
as a person. Choose category `endorsed`, provenance `stated` and a date. In the observation's
`text`, include the following references.

- Point at the active statement with `[[Note Title#^<line_id>]]`.
- Pin one exact replacement at the same granularity (symbol, line span or file). It must be
  a new location for every statement named. If two pins merge into one already on the
  decision, write a `[supersedes]` line instead.
- If any statement cites several pins, include the exact old pin as well. Every statement
  named must cite that old pin. Use separate endorsements for different moves.

In the print shop, `exports.py#columns` became `exports.py#fields`. Both active statements in
`org/exports.md` cite the old pin. Noor can call `note_append` with
these arguments in a fresh copy of the shop. First `read` the note in the `org` vault and
check that its `loc.checksum` matches `expected_checksum`. If the note has changed, review
the current statements and use the checksum from that read.

```json
{
  "vault": "org",
  "note": "exports.md",
  "expected_checksum": "sha256:dd457819da95ac0293a2b101d5f616cff6a6e89734058ac42b51f5d8a1f53c75",
  "observations": [
    {
      "category": "endorsed",
      "provenance": "stated",
      "date": "2026-10-09",
      "text": "Columns became fields [[Exports#^032c21a16d5f]] [[Exports#^90718e1b3cb0]] code://example.test/copperplate/shop/exports.py#columns@097a2112b055717843e1b4fec6d1eaafee91bca9 code://example.test/copperplate/shop/exports.py#fields@84ea6507fa044bf2327b4ef85014af2328619ba1",
      "sources": [
        {
          "title": "Planning"
        }
      ]
    }
  ]
}
```

After the note is indexed, run the queue again. The original pin still reports `code_gone`.
Its finding moves to `SET ASIDE` and drops out of `--grouped` repairs. The dispute stays
open. The queue shows the old and new locations (`cited` and `moved_to` in JSON) and the
supporting review (`rechecked_by`). You can pass either anchor to `read`. If the queue
shortened one at 2,000 characters (`…` in text, `cited_cut` or `moved_to_cut` in JSON), use
`read` on the note line named by `lines` or `rechecked_by` to recover it. Historical
statements stay set aside without move information.

### When the pin stays open

- **Copies.** The queue never infers a move from matching content. A copy without an
  endorsement has no effect. When the original symbol still exists, an endorsement
  pointing to a copy cannot clear a change to the original.
- **Ambiguity.** A review with several possible replacements cannot establish a move.
  If active reviews suggest different places for the same pin, even at different
  granularities, supersede the conflicting reviews or replace the decision. Separate
  explicit pairs for different old pins can be reviewed independently. A review without
  an old pin can conflict with any of them. An unresolved or unrelated target on a joint
  endorsement prevents reconciliation for the statements it names.
- **Later edits.** A change to the replacement, or its disappearance, reopens the old
  finding. After checking the edit, endorse the statement again with the replacement
  at its new revision. Include the exact original pin again for a multi-pin statement.
- **Authorship and scope.** Only dated, active `#stated` endorsements by a human count.
  Pointers stay in their vault. Each reader sees only the vaults they may read, including
  in counts, repairs and `SET ASIDE`.
- **Granularity.** A symbol requires a parsed replacement with `basis: symbol`. An
  unparsed file comparison cannot verify it. A file move requires a file path under
  the longest matching configured repository. A whole commit cannot stand in for a file.
- **Unavailable code.** An unresolved original pin stays `code_unavailable`. If the server
  cannot compare a proposed replacement, the open `code_gone` finding points to the
  review (`replacement_unavailable_at` in JSON). A complete note scan can still report
  unavailable code.
- **Partial coverage.** A cut or incomplete scan of decisions, endorsements or replacements
  can hide a conflict. The queue withholds moves and explains why under `Coverage: PARTIAL`.
  This also applies to inconsistent scans, missing successors, failed or inconsistent
  link checks, skipped notes, configuration errors and indexes reported behind. Incomplete
  detailed repository status prevents file moves. Run the queue again after resolving the gap.

## Before and after

```sh
python3 examples/memory-review/replay.py --check
```

The replay prints [replay.txt](replay.txt). Noor writes one line that replaces both sides of a
dispute, and that item leaves the queue. Sam then edits a function that no decision pins, and
nothing changes. A docstring in a pinned function adds an item, `code_changed`, though the
function returns the same. The server still gives that decision as holding, and so does the queue.

## Your own root

```sh
python3 examples/memory-review/memory_review.py --root myroot --as person:alex
```

- It calls `search` and `status`. It uses `links` to distinguish identical lines in different
  notes and to verify endorsement targets when coverage is partial or repeated scans disagree.
  Each call starts a server process. The queue never writes, endorses, supersedes, syncs or fetches.
- It reads all endorsements, then all replacements and objections, then the decisions, at most
  2,000 lines of each of these three (`--scan`, up to 20,000). At the end it reads all but the
  decisions a second time. It compares the detailed lines, including changes in
  pointers, authorship and code drift that can occur without editing the note.
- It shows 10 decisions (`--limit`, up to 50), and `--skip` passes over the first ones. A list
  inside an item stops at 10 and a line at 400 characters. What was left out is counted.
- `Coverage: PARTIAL` comes with the reasons: the scan stopped, an answer was cut, a note changed
  while it was read, the server left out a note or could not search one, or a repository is
  behind. Then more decisions can need a look, and the order can change. A decision whose
  replacement was not read is shown as if it still held.
- `--vault` reads one vault. Pointers do not leave a vault, so no replacement is missed.
- `--on` sets the day for the notes. Code is always compared with the indexed head.

## Limits

- It does not understand text. Two decisions that disagree, with no pointer between them, are
  not found. Ask `current-answer` about the topic for that.
- A relation line such as `- supersedes [[Note#^id]]`, which has no category, is not read. The
  server does not count it as a replacement either.
- "Complete" speaks of the lines the caller may read. It does not say that there are vaults they
  may not.
- With no date at all, a line counts as holding, and a replacement ends nothing. Both are then shown.
- An endorsed move reconciles only `code_gone` pins with a single unambiguous replacement pin of
  the same basis. It does not infer moves, change drift detection, or rewrite the original
  decision. To replace the wording or permanently repin a decision, write a `[supersedes]` line.
- An objection to or replacement of a line that is no `[decision]`, or one that points at no line
  at all, is only counted (`lines_that_name_no_decision`).
- Where an unconfirmed line replaces only a change or objection still to come, this shows it as
  competing. `current-answer` gives the older decision as current.

## The evaluation question

*What does each of two callers have to recheck in the print shop, in what order, and what is only
history?* The expected queues are written out by hand in `test_memory_review.py`. Before this
client, `drift-review` came closest. It leaves out all four disputes, lists two decisions that
were already replaced among the open ones, and does not list the two lines that replaced one of
them. A test keeps that comparison.

*Which repair helps the most current decisions?* The test adds 20 decisions citing one
missing revision twice each and two independent unresolved short pins. The individual
queue has 31 items. The eight repairs cover 27 decisions, with one revision check first
for all 20 and two separate unknowns last.

*Does an endorsed move clear the old pin without hiding copies or later edits?* In the print shop,
an explicit human endorsement moves a renamed export symbol and a moved billing symbol into
`SET ASIDE` with both locations and the supporting review, while an unapproved identical copy
stays open, a second edit reopens both moved decisions, and Kit sees no trace of the billing
vault's decision or endorsement.

```sh
python3 examples/memory-review/test_memory_review.py
```

The tests take about 30 seconds and use a real server throughout. They also compare the disputes
found in 80 small random histories with `current-answer`. CI does not run them.
