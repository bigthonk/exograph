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
* Exit 0 means a comparison was possible. A miss means the exact line was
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
after all searches. A revision mismatch or changed read withholds the report.
Separate calls have no common snapshot. It calls only `read` and `search`
through [the stdio client](../../eval/mcp.py). It saves no evidence or report.
Normal `serve` indexing and [activity recording](../../docs/decisions/2026-12-21-live-activity-events.md)
still apply. Activity can include the query and locations under `index/`.
Keep the command and output private.

Run `python3 examples/search-explain/test_explain.py` with the binary above.
Tests use disposable homes, compare files outside the server index byte for
byte and check that a rebuild gives the same explanation.
