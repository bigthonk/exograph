# Why did search miss a decision?

If you have a citation from an earlier session, compare the query with the exact
line. This local example runs ordinary MCP notes search and a detailed read as
the same caller. It prints a diagnosis and a ready-to-use `read` request. It
doesn't change search or decide which statement is current.

## Try it

From the repository root with Python 3.11+ and the portable Rust build, use
the [decision recall](../decision-recall/) example's synthetic memory.

```sh
cargo build --manifest-path rattle/rust/Cargo.toml --locked -p exograph
export EXOGRAPH="$PWD/rattle/rust/target/debug/exograph"
example=examples/search-explain
root=$(mktemp -d)
cp -R examples/decision-recall/fixture/. "$root/"
"$EXOGRAPH" sync --root "$root" --no-fetch
python3 "$example/explain.py" --binary "$EXOGRAPH" --root "$root" \
  --as agent:quill --for person:ira --vault org --note cobalt/rules.md \
  --line 12 "image receipt refunds"
```

Search offers partial matches and misses line 12. The line says “Photo proof
is mandatory for refunds”. Neither “image” nor “receipt” appears there.
Try the suggested literal search for `Photo proof` in that note, or paste
the JSON after `read` into your MCP client's read arguments. Check the dates and source before relying
on the decision. Discard the temporary root when done.

Keep the same command through `--note cobalt/rules.md` and change the last line
to explore other explanations.

| Arguments | What to check |
| --- | --- |
| `--line 13 --limit 1 "BTA approval"` | Page one ends before the baggage travel allowance hit on page two. Both hits are partial. |
| `--line 16 --mode literal "Dune permits"` | The correction uses the new name Pumice. Try `Pumice permits`. |
| `--line 14 --as-of 2026-10-12 "Dune permits"` | Line 14 stopped applying that day. Read the linked replacement on line 15 and check its dates too. |
| `--line 12 --path ochre refunds` | The search was limited to another project. |
| `--line 12 --search-vault person/ira refunds` | The search excluded the readable organization vault. |

## Test a refinement

Add `--refine` to the original command to try new wording after a miss or a
partial word match. For example, with the same disposable root, run

```sh
python3 "$example/explain.py" --binary "$EXOGRAPH" --root "$root" \
  --as agent:quill --for person:ira --vault org --note cobalt/rules.md \
  --line 12 --mode literal --limit 1 --refine "Photo-proof?"
```

The literal query misses. `Photo proof` finds the line at rank 2 on page 2
among several hits. `Photo proof is mandatory` finds it alone at rank 1.
Copy the `search` object from a `Tested` row into your client's search
arguments under the same identity. Only the query changes. The script keeps
the same server, delegation chain, mode, scope, page size, vault, path and
date. It never writes a vocabulary entry.

* `hit` requires the exact vault, note, checksum and line span. Titles and
  similar lines occupy ranks. `ambiguous` means the search has multiple hits,
  including any on later pages. It says nothing about which decision holds.
  `partial_match` flags the server's fallback even if the target is present.
* `miss` means search ended without that line. For example, try
  `--line 14 --mode literal --as-of 2026-10-12 --refine "Dune-permits?"`.
  Another project still has a match for `Dune permits`. Neither retry
  recovers the expired line.
* `unknown` means the retry reached its page limit with results still to
  check. Both `miss` and `unknown` have a null rank. `page` is the last
  page checked and `hits_seen` counts hits through that page.

The script joins up to eight runs of letters, digits and underscores from
the original query with spaces. It then tries up to four opening words from
the readable line, skipping a simple category and effective date. It considers
only the first 240 characters of each input and skips empty, identical and
repeated queries. This can split names or miss useful wording. Each of the two
retries gets at most two pages. Including ten original pages and two reads,
the ceiling is 16 MCP tool calls. **Only opt in if the line's wording may
appear in local search activity**, even when filters exclude the reference.

## Compare two searches

Add `--snapshot FILE` to keep a baseline. It can record a hit, a miss or
an unknown result. Later, repeat the command with `--compare FILE`.
The second snapshot lives only in memory. Each run reads the line twice
and follows up to ten search pages, stopping on the target or the last page.
Both options print JSON and run separately from `--refine`.

Try the [pager question](../../eval/current/) in a disposable copy. Keep the
binary and `example` variables from above.

```sh
work=$(mktemp -d)
cp -R eval/current/root "$work/memory"
"$EXOGRAPH" sync --root "$work/memory" --no-fetch
python3 "$example/explain.py" --binary "$EXOGRAPH" --root "$work/memory" \
  --as agent:reader --for person:alex --vault org --note operations.md \
  --line 11 --as-of 2026-01-31 --snapshot "$work/before.json" pager
python3 "$example/explain.py" --binary "$EXOGRAPH" --root "$work/memory" \
  --as agent:reader --for person:alex --vault org --note operations.md \
  --line 11 --as-of 2026-02-01 --compare "$work/before.json" pager
```

The line goes from rank 1 to a miss. Only `as_of` changed, and the new day
falls outside the line's recorded validity. The assessment is `day_excluded`.
Run the ordinary explanation for the new day to see the replacement read
request. Discard the temporary directory when finished.

Keep the exact query, root path, actor, chain flags, vault, note and line.
The comparison lists changes to search filters, page size, actual searched
vaults, partial word matching, note revision, replacement links and validity.
Check `before` and `now` alongside `assessment`. The `has_replacement` flag
includes future replacements. A hit can have `more` results after it.

| Assessment | Evidence |
| --- | --- |
| `rank_changed`, `same_rank` | Both searches found the same citation with the same settings. Compare ranks and pages to see if it fell off page one. The server doesn't explain scores. |
| `page_size_changed` | Only the limit changed and the rank held. |
| `mode_changed` | Only the search mode changed. Retry the previous mode to check whether it still finds the line. |
| `scope_excluded`, `day_excluded` | The current path, searched vaults or validity interval rules out the previous hit. |
| `replacement` | The same line gained a replacement link and its validity now ends on or before the same requested day. A link alone is insufficient. |
| `revision_changed` | The note checksum changed. Even an edit elsewhere in that note breaks an exact citation. Omit the optional checksum pin to inspect revision changes. |
| `incomplete` | At least one search stopped after ten pages with more to check and no hit. That result is unknown. |
| `no_baseline_hit` | The first search missed, so there is no disappearance to explain. Check `now.result` to see if it turned up later. |
| `unexplained`, `ambiguous` | The evidence doesn't explain a miss, or changed inputs prevent a single explanation. Inspect `changes`. Several changes can come from one edit. |

If the note changed, only a new hit at the same span gets
`now.result: "different_revision"` and a null rank. A miss or unknown
keeps its original result. The revision change still appears in `changes`.
Only an exhausted search can establish a miss. Absence never establishes
deletion. Incomplete tool replies, a changed read, lost access, a missing
reference or a mismatched baseline give the same unavailable message and
exit 1. A JSON report exits 0, including an inconclusive assessment. Each
run observes a live index. Use stable roots and the same server version.

Choose a new file in a private directory outside the root. On POSIX the
script requests mode 0600 and refuses to overwrite an existing file. It
saves counts, rank, page size, flags, a random salt and fingerprints for
comparison. It saves no query text, note bodies, paths, names, other hits
or cursors. Fingerprints can be guessed from likely inputs. They detect
accidental changes and provide no authentication. Use only your own trusted
snapshots and delete them when done. Shell history and server activity can
still record queries.

## Find the filter that hid a line

A comparison can end in `ambiguous` because the path and the day both changed.
To learn which of them hides the line, repeat the search that missed with
`--isolate as-of`, `--isolate path` or both. Each one names a filter the command
already has. Continue in the pager directory from above.

```sh
python3 "$example/explain.py" --binary "$EXOGRAPH" --root "$work/memory" \
  --as agent:reader --for person:alex --vault org --note operations.md \
  --line 11 --as-of 2026-02-01 --path revisions.md \
  --compare "$work/before.json" pager
python3 "$example/explain.py" --binary "$EXOGRAPH" --root "$work/memory" \
  --as agent:reader --for person:alex --vault org --note operations.md \
  --line 11 --as-of 2026-02-01 --path revisions.md \
  --isolate as-of --isolate path pager
```

The comparison lists `path` and `as_of` under `changes` and reports `ambiguous`.
The second command reports `both_filters`. Removing either filter alone still
misses, and removing both finds the line at rank 1. That took 4 searches and
5 reads. With `--path operations.md` instead, removing the day finds the line
and removing the path doesn't. The report is `date_filter` after 3 searches and
4 reads.

The script reads the line and runs the search as given. It goes on only after a
complete miss in a search that covered the line's vault. Then it removes each
named filter alone, the day first. If two were named and both trials ended in
a miss, a last trial removes both. A trial is the same `search` request
without those keys, sent to the same server process. The caller, query, mode,
page size and `--search-vault` never change. The search as given must list no
vault that `--search-vault` leaves out, and each trial must list the same
vaults as it did. The first answer that doesn't ends the run with no further
page. The script can't see what a server searched before that answer.

* `trials` has one row per removal. `without` names the removed filters and
  `searches` counts the search requests the trial cost before its one read.
  `hit` requires the exact vault, note, checksum and line span. `miss` means
  search ended without the line. `unknown` means the trial stopped at its page
  limit with results left. It is no miss. Try a larger `--limit`.
  `partial_match` flags the server's fallback to lines with some of the words,
  in a trial as in the search as given.
* `evidence` says what the line shows about each date or path filter of the
  search, named or not. It comes from the read alone.
* `assessment` names a filter only when the searches and the read agree.
  `responsible` lists those filters. `kept` lists the vault, date and path
  filters that stayed in every trial.
* `cost` counts this run's requests. `max_calls` is the most the selection can
  take.

| Assessment | What was observed |
| --- | --- |
| `date_filter`, `path_filter` | Removing only that filter found the line. No other trial did, and the read shows that this filter excludes the line and the other one doesn't. |
| `both_filters` | Removing either filter alone missed and removing both found the line. The read shows that each one excludes it. |
| `not_restored` | Every trial ended in a miss. The wording, the mode or a kept filter may hide it. Check `evidence` too. A filter can exclude a line that the query would miss anyway. |
| `not_hidden` | The search as given found the line. No trial ran. |
| `outside_searched_vaults` | The search as given left out the line's vault. No trial ran, because none may widen the vaults. |
| `incomplete` | The search as given or a trial stopped at its page limit. Nothing is concluded from the other rows. |
| `unexplained` | A trial found the line against the read: the removed filter doesn't exclude the line or a remaining one does. Or two different removals found it. |

| Evidence | What the read shows |
| --- | --- |
| `no_validity` | The line has no validity interval. A date filter never matches it. |
| `before_start` | The requested day is earlier than the start of validity. |
| `ended` | Validity ended on or before the requested day. The end is exclusive. |
| `within` | The requested day falls within validity. |
| `outside` | The note is neither the path nor under that directory. |
| `inside` | The note is the path or under that directory. |

The search as given follows up to ten pages and each trial up to 3 pages. The
line is read before the first search and again after every search. A changed
read, a hit in the same note with another checksum or another vault list
ends the run before the next request. The ceiling is 24 MCP tool calls with
both filters named and 16 with one.

A line that can't be read gives the same unavailable message and exit 1 as
any other missing data. That covers a hidden or missing reference, a read that
describes another line, a change during the run and an incomplete answer. No
search runs after a failed first read. A note edited before the run gives a
report about the line as it is now, unless `--checksum` pins the revision. A
JSON report exits 0 and is about a line this caller read. Its `miss` is a
negative result of an exhausted search.

Limits to keep in mind.

* Only `--as-of` and `--path` can be isolated. Wording, mode, page size and
  vaults stay as given. Use the ordinary explanation or `--refine` for those.
* Trials are ordinary searches under the same query. Local search activity can
  record them. No text from the line is sent.
* The report has no query, text, path, name, date or checksum. With
  `--isolate` the script writes no file and leaves a snapshot unchanged. It
  runs separately from `--refine`, `--snapshot` and `--compare`.
* Separate calls have no common snapshot. A change that the read and the vault
  lists don't show can fall between two searches.

## Use an existing memory

Skip the setup and sync. Use your own indexed local root, trusted local
`exograph serve` identity flags and original query. Keep the full delegation
chain. Give `--as` once for the actor and repeat `--for` for each earlier
identity in order. Local roots trust those flags. This script is for local use
by the root operator, with no hosted authentication.

* From the expected hit's `loc`, copy `vault`, `note` and a one-based line number.
  Use the exact vault-relative path. Titles and line IDs alone won't work.
  Pass `--checksum` with the original `loc.checksum` to reject a changed
  note before searching. Otherwise the current line is the target. Verify
  the quoted text (first 240 characters) in case the line moved.
* Reproduce a notes-only search with `--mode words` (default) or `literal`.
  Match the original `--limit` (default 20), optional `--path` (plain file or
  directory), `--search-vault` (one vault or pattern) and `--as-of YYYY-MM-DD`.
  These options filter search. The separate read only asks for the specified
  line in `--vault`. Mixed code searches, other filters, regex and the
  decision recall example's custom ranking are outside this comparison.
* For ordinary explanations and `--refine`, exit 0 means a comparison was possible.
  A miss means the exact line was
  absent through the last page. Exit 1 means the comparison is unavailable.
  A missing or inaccessible reference gives the same message. Check the
  citation and original caller. A tool error, incomplete answer, unindexed
  notes or ten pages without a hit or end also withholds the diagnosis.
  Try a smaller search scope or a larger page size (up to 200).

## What the output can establish

Search order includes titles. Only a later hit proves the first page ended
too soon. A `match: "partial"` fallback is a usable result that some clients
discard. A `partial` scan is incomplete. The server doesn't expose why each
hit got its rank. The comparison checks whitespace-separated terms or the
literal phrase as case-folded substrings of the raw line, including metadata.
Search can handle punctuation differently and match words across a note.
Missing terms are clues. The example infers no synonyms, abbreviations or
renames. Without `--refine`, an undated miss or fallback may produce a manual
suggestion using two words after a category marker. This narrows search
to the referenced vault and path, even if the original scope excluded them.
It never runs the suggestion or guarantees a hit.

`as_of` checks validity, with an inclusive start and exclusive end. A source
line without validity cannot satisfy that filter. A replacement can start in
the future. The example shows the server's replacement references without
following them. Use [current answer](../current-answer/) for a dated review.

Use a stable root. The script checks the target checksum on hits in the same
note, checks the vault list across pages and retries and repeats the read
after all searches. A revision mismatch within one run or a changed read
withholds the report.
Separate calls have no common snapshot. It calls only `read` and `search`
through [the stdio client](../../eval/mcp.py). Only `--snapshot` saves metadata.
Normal `serve` indexing and [activity recording](../../docs/decisions/2026-12-21-live-activity-events.md)
still apply. Activity can include the query and locations under `index/`.
Keep the command and output private.

Run `python3 -m unittest discover -s examples/search-explain` with the binary above.
Tests use disposable homes, compare files outside the server index byte for
byte and check that a rebuild gives the same explanation.
