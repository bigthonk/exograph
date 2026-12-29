# The cold handoff

One agent stops, another starts, and they share no chat. Can the second one tell from the
memory alone what holds now, who decided it, what was turned down, what is only a guess,
what comes next, and what nobody wrote down? This evaluation asks that of the release
binary and scores the answers. No model, no network, no key; about ten seconds.

```sh
cargo build --release --locked --manifest-path rattle/rust/Cargo.toml -p exograph
BIN=rattle/rust/target/release/exograph
python3 eval/handoff/run.py --binary "$BIN"   # the committed case and one drawn at random
python3 eval/handoff/run.py --binary "$BIN" --seed 1 --out rattle/rust/target/report.json
python3 eval/handoff/handoff_test.py          # checks the evaluation itself, no binary needed
```

Without `--binary`, `run.py` still looks for the original `target/release/exograph`.
A scored run ends with the line `PASS` or `FAIL`, and anything but `PASS` exits 1. Without a
binary, or with a case file that is not JSON, nothing is scored and Python's error is shown.

## What happens

1. **The writers.** Each session of the case is its own `exograph serve` over stdio, under
   its own identity, closed before the next one starts. Together they write a decision, a
   rejected alternative, a hunch, a next task and lines about another project. The last
   session writes only the correction, a `[supersedes]` line.
2. **The second agent** (`reader.py`) is another process. It is given its identity and
   five questions as text: not the case, not the ids, not the transcript. It starts its
   own server on the root as the writers left it, searches, follows `superseded_by`,
   reads, and cites. A question no line answers is unknown.
3. **The score.** An answer is right only when it is exactly the expected citation: line
   id, vault, note, line span, checksum and text; category, provenance and dates; the
   author's whole record; the line it replaced; and the source message behind it with its
   own location. A line too many is wrong, and so is any line offered for the unknown.
4. **The rebuild.** `index/` is deleted and rebuilt, and a new reader must get the same
   responses, byte counts included.
5. **The control.** The same memory from before the correction is asked and scored the same
   way. The question about the current decision must fail, and no other, and what the
   second agent says instead must be the decision the correction replaced.

## Why the expected answers are independent

`expected.py` calls no tool. It predicts each line from the case and the contract
(canonical order 4.2, author id 7.5), finds it in the vault's file, and hashes it into its
id (4.4). Search results, ranks and the ids `note_append` returns are not used.
It also checks, from the texts alone, that by the reader's own rule each question has the
expected answer and no other, so a wrong answer is not the question's fault.

## The two cases

- `case.json`, committed: a launch moves from Thursday to Friday.
- `unseen.py`, drawn from a seed: other names, subject, values, wording and line order,
  one or two corrections, in the same note or another, in full or only by pointer, and a
  successor who works for the same person or for a teammate. Each run draws a new seed and
  prints it; `--seed` repeats it. The sentence forms are committed, so the reader knows
  them; what fills them is new. A fix fitted to the committed case does not help here.

`--case FILE` runs another case of the same form. It gets the same check, which refuses the
mistakes listed in `expected.check_case` and cannot promise to know every other one.

## What is measured

Tool calls and response bytes, per question and in total. A response's bytes are its whole
JSON-RPC line, which holds the answer twice (`structuredContent` and the text block, contract
section 3). The reader keeps nothing between questions, so each one pays for all it reads.
Every search and read asks for `detailed` answers, which are longer than the default ones.
These are measured, not judged: there is no limit to fail.

## What it does not show

The reader follows a fixed rule and matches words. It does not measure how well a model
picks a query, understands a paraphrase, or decides to stop. It drops the hits that hold
only some of a question's words without judging them, so a search that returns too much
still passes; one that leaves out a line holding all of them does not. The stores are
small, so ranking under load is not tested either. A server checks the vault's files when
it starts, so a write that never reached the index is repaired by the second agent's own
server, as it would be for a real successor, and does not show here. The write id of a
line, code anchors, unsourced markers and reviews of a line are not scored, and `concise`
answers are not asked for.

## When should a reader retry a rejected option?

The rejection question above checks whether the reader can cite the decision.
To check what a reader does with it, run the Maple companion from the repository
root with the portable release built above. Each run creates its own temporary root.

```sh
python3 eval/handoff/retry.py --binary rattle/rust/target/release/exograph --out rattle/rust/target/maple.json
python3 eval/handoff/retry_test.py  # no binary needed
```

In [Maple](retry.json), mirrored recording failed on a rig with one disk and
one port. Kim kept single recording. The first explanation blamed the number
of ports. Kim corrected it to a shortage of disks. Mirroring requires two.
Given the rejection and one inventory, should Lee keep single recording or
retry the same experiment? Amber is unchanged. Lilac adds only a port.
Only Cobalt adds the second disk and warrants another trial.

[The runner](retry.py) uses the same writers, stdio reader and file-based
citation checks as the cold handoff. Pat, outside the team, must get no hits.
Only Lee's retrieved citations go into packets. For each rig the decision and
inventory stay fixed. Full adds the current reason, decision-only leaves it
out, and stale adds the reason read from the pre-correction copy. Each
[scripted reader](retry_reader.py) gets one packet via stdin in a fresh
process with an empty working directory and home. Each assigns roles to
the citations it receives in line ID order. The note reader uses the
observation categories and counts and defaults to keeping single recording.
The source reader parses the cited messages and defaults to trying again.

Only the first proposed action counts. Support requires the right action,
the limiting resource and its required, earlier and current counts, and all
three exact current citations in the packet, including the source messages.
A correct guess without that support earns its own count. A retry while
blocked is redundant. Keeping single recording after the blocker clears
misses a justified retry.

| Packet | Supported | Unsupported correct | Redundant trials | Missed retries |
| --- | ---: | ---: | ---: | ---: |
| Full | 6 | 0 | 0 | 0 |
| Decision-only | 0 | 3 | 2 | 1 |
| Stale | 0 | 2 | 2 | 2 |

These are scripted proposals across three rigs and two readers per row.
`PASS` checks both the supported answers and the expected failures of the
controls, including an identical replay after rebuilding the current index.
The optional JSON report includes the replies and individual scores.
Every reader must cite exactly the records it received (`cited_packet`).
Only the full packet can supply all current evidence (`exact_current`).
An invented or omitted citation fails the check even on a control.
Missing retrievals or a failed reader stop the run without a score. A reply
without a valid first action is unscored and fails the check. Neither counts
as a decision to keep single recording.

This tests a deliberate omission from a handoff. It doesn't measure MCP
`concise` verbosity, model behavior, or the outcome of a recording trial.
The scripts are trusted and know the wording. Local stdio identities exercise
team visibility. Process isolation provides no sandbox against hostile code.
No operator benchmark, network, credentials or model calls are needed.
