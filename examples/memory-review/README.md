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

## The order

The first kind that a decision has sets its place, then the second, and so on. How many
findings it has does not count. Decisions with the same kinds are in the order of vault, note
and line. `Why here` names the comparison with the item before.

| Kind | What was found |
| --- | --- |
| `competing` | Two or more statements about the decision hold on the day: one contradicts another, two replace the same line, or a replacement is only `#inferred` or a `#hunch` and no person has endorsed it. |
| `pointer_missing` | A `[supersedes]` or `[contradiction]` line names a line that is not there, for example because somebody edited it. The line it meant may still read as current. This stays open when that line is replaced in turn, until what replaced it also replaces a decision or a later line of one. |
| `source_missing` | A cited source is not in the vault. |
| `code_unavailable` | The repository or commit of a code pin is not here (`unresolved`), so nothing was compared. |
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
  decision and pins the same place as it is now. If that code changes again, the decision is
  back in the queue. A person's endorsement also answers `no_evidence`. An agent's does neither.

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

- It calls `search`, `status` and, where two notes of a vault hold the same line, `links`. It never
  writes, endorses, supersedes, syncs or fetches. To act on an item, a person writes the
  line with `note_append`.
- It reads all endorsements, then all replacements and objections, then the decisions, at most
  2,000 lines of each of these three (`--scan`, up to 20,000). At the end it reads all but the
  decisions a second time, to notice a line written meanwhile.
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
- Code that moved or was renamed cannot be rechecked with an endorsement that pins its new place.
  It is another place to this client. Write a replacement of the decision with the new pin.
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

```sh
python3 examples/memory-review/test_memory_review.py
```

The tests take about 30 seconds and use a real server throughout. They also compare the disputes
found in 80 small random histories with `current-answer`. CI does not run them.
