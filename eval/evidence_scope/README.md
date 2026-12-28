# Cited, or only shown?

A search for "water" finds the garden rule and a note about water balloons. The writer
cites the rule. Can a reviewer tell the two apart afterwards? Yes: the line names its
source, and the server records apart from it what the session was served.
[transcript.md](transcript.md) shows both for eleven lines, one of them
reviewed twice.

## What the words mean in the original transcript

| Word | What is recorded | Where to read it |
|---|---|---|
| **cited** | The line itself names the place, as a `src:` source or a `code://` anchor. The writer put it there. | `read` at `detailed`: `sources` and `anchors` of the line. `links` of kind `relation` (name `src`) and `anchor` |
| **served** | A successful call of this session, before the write, answered with the place as a location of its own. The server records it, the writer cannot add to it. | `links` of kind `evidence`. `served` in the write log, which only counts a note that some readers of that log may not see: the log of the note's own vault names it |
| **unknown** | Neither, as far as this reviewer can see. | Nothing to read |
| **calls counted** | How many calls of each tool succeeded before the write. | `served.tools`, in the log and in the `detailed` answer of the write |

A place can be cited, served, both or neither. No combination says that the writer read
it, used it or relied on it, and nothing in the record can. The inspector's words are the
same: a line's evidence is what it cites, and "Served to the session" stands apart from it.

What not to conclude:

- **From served:** that it mattered. The balloons were served to every later write of that
  session too, because the read-set only grows.
- **From cited but not served:** that the citation is wrong. The writer may know the source
  from elsewhere, or from an earlier session. The server checks that a source exists, not
  that anyone opened it.
- **From unknown:** that the writer did not know the place. A line typed by hand has no
  record of serving at all, and a note in a vault the reviewer may not read is left out
  without a word from the tools.
- **From the counts:** how much was found or read. A search without hits counts, a call
  that fails does not, and one search can serve many places.

## What counts as served

- A concise hit counts, though it holds a location and no text.
- A hit that the size limit (256 KiB) drops from an answer adds nothing. Its place may still
  be recorded for another hit or an earlier answer. A hit that stays counts, though its text
  may be shortened.
- **Served is a location, not every byte of it.** A file whose text is cut at the size limit
  is recorded as the whole file, and the record does not say the text was cut. A read of
  code that `max_lines` stopped short is recorded with the lines sent. A note is always
  recorded whole, by path and checksum, whichever of its lines an answer held.
- The candidates that a failed call lists do not count.
- The far end of an `anchor` or `evidence` edge of `links` does not count: it repeats what a
  line or an earlier log says. So looking up what another session was served does not make
  it served to this one. The note that a returned edge starts from does count.
- Every MCP session starts empty, also beside an open session of the same credential in the
  same server.

The rules are [contract](../../docs/CONTRACT.md) 3.2 and 5.2, and "What the read-set
records" in [ASSUMPTIONS](../../docs/ASSUMPTIONS.md).

## Run it

From the repository root, with Python 3.9 or later and git. Once Exograph is built it needs
no model, no key and no network but the loopback address.

```sh
cargo build --locked
python3 eval/evidence_scope/run.py --binary target/debug/exograph
```

It makes a synthetic root in a temporary directory, runs the sessions over stdio and HTTP,
and reviews every line through `read` and `links`. The expected places are written out in
`run.py` (`EXPECTED`), except which hits the cut answer kept: that is read from the answer
the session got. It reviews again after deleting and rebuilding the index. The transcript
goes to standard output, `PASS` or `FAIL` to standard error. A failure exits 1, and so does
an error of the run itself, with Python's message in place of `FAIL`. After a wanted change
of wording, save the output as `transcript.md`.

The original `run.py` skips requests without a session (protocol `2026-07-28`),
the web UI's write sessions, `[[...#^id]]` pointers between lines, and answers
of `map` and `history`. CI does not run it.

## Which timer change used the garden result?

Two sessions of Scout read the same garden rule and both cite its exact
line in a decision to water at seven. Both have the same serving and citation
records. Only the first attempt has a separate record attributing a
timer edit to that result. Did the setting survive acceptance, and was it
removed later?

Run the original transcript and the extra controls from the repository root
with Python 3.11 or later (`TestCase.enterContext`) and the portable binary.
To reuse the original build above, set `EXOGRAPH_BINARY=target/debug/exograph`
instead. Without the variable the tests look for `exograph` on `PATH`.

```sh
cargo build --manifest-path rattle/rust/Cargo.toml --locked -p exograph
export EXOGRAPH_BINARY=rattle/rust/target/debug/exograph
python3 -B eval/evidence_scope/run.py --binary "$EXOGRAPH_BINARY"
python3 -B eval/evidence_scope/test_actions.py -v
```

The tests create temporary homes and invented vaults. The control table in
[`test_actions.py`](test_actions.py) prints false credits per stage over cases
where that stage should be false **or unknown**. It also prints how often
counting every served and cited pair as use would be wrong. The assertions catch
missed positives and any exchange of false and unknown. A failure exits nonzero.
Replacement and access tests run separately from those counts.

### Reviewing a decision

1. Start with [Activity → Knowledge reuse](../../ui/src/activity/transfers/README.md).
   Check the receiver and follow the exact source and destination. Use
   **Inspect reviewed receipt** only with its own reviewed receipt format.
   This exercise compares Factory observations separately. In this
   fixture, `links` shows **served** for the note and checksum in the write's
   read-set. Here **cited** specifically requires a `mentions` edge to
   `[[Walk#^id]]`. The original transcript scores `src:` and `code://`
   citations, neither of which identifies this observation. The fixture also checks
   the actual detailed reads. A served location alone cannot establish what
   someone read.
2. Keep an authorized inventory for one repository and task. Bind the
   assignment to the recorded worker, the attempt (one decision `write_id`
   here) and a version-specific evidence name for the vault, path, line ID
   and note checksum. Recheck `read` and `superseded_by` as the reviewer.
   A mention can resolve in a newer note while the served checksum stays
   old. Preserve the historical observation and withhold current credit.
3. Compare with an independently collected
   [Factory outcomes trial](https://github.com/bigthonk/factory/pull/209).
   Match its issue, assigned worker, attempt and evidence. To mark the result
   **used**, require both earlier stages and an explicitly attributed
   edit to the expected artifact and change after the decision. An identical
   setting elsewhere proves nothing. After delivery, a complete, matching
   inspection with `actions: []` establishes non-use even without a citation.
   A read alone, missing delivery or a mismatched receipt leaves use unknown.
4. Check the specific value independently in the accepted revision.
   **Retained** records that comparison. A later inspection tied back to
   that revision can show **reversed** without erasing the earlier result.
   In the fixture the timer is set at minute 4, accepted at 7, verified at
   8 and absent in a separate reversal at 10. Neither observation shows
   whether the decision improved anything or what caused it.

[`actions.py`](actions.py) evaluates these fixed controls, with a synthetic
projection of the assignment, action and checks in a team-only source note.
The later reversal is an extra observation beyond Factory's acceptance check.
The fixture supplies trusted identities, attribution, timings and accepted
revisions. It does not authenticate receipts, resolve aliases, import live
data or test concurrent changes.
Keep real inventories and results private and recheck access on both sides.
Bob can see the decisions. The test compares his scores and the full replies
to reads, links from the decision, a direct links query on the inspection
and a search for it. They must stay identical with no inspection, a hidden
reversal or hidden non-use, also after rebuilding the index. This checks
reply contents only, excluding timing.
