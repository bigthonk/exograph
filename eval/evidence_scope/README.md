# Cited, or only shown?

A search for "water" finds the garden rule and a note about water balloons. The writer
cites the rule. Can a reviewer tell the two apart afterwards? Yes: the line names its
source, and the server records apart from it what the session was served.
[transcript.md](transcript.md) shows both for eleven lines, one of them
reviewed twice.

## What the words mean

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

Not covered: requests without a session (protocol `2026-07-28`), the web UI's write
sessions, `[[...#^id]]` pointers between lines, and answers of `map` and `history`. CI does
not run it.
