# Decision recall

**The default remains `find`.** The opt-in `--decide` now also compares
[two matching lines in one note](#same-note-decisions). That change has
only [development results](#line-cases). It needs an independent test.

**The [previous independent holdout](#second-holdout) did not meet #959’s requirement for fewer wrong
first results.** No class lost a right first answer. All 39 stayed first and
all 51 pins that main found in the first five stayed there (51 of 54).
Wrong first answers stayed at 12 and false positives on tied evidence stayed
at 6.

`decide` flagged 8 of the 12 wrong first answers and all 6 ties with doubt.
Four wrong answers carried no warning. Of the 39 right first answers, 8 also
carried doubt, 6 because a replacement was scheduled. Mean calls per question
rose from 1.0 to 3.0.

On the [development set](#second-set), wrong first answers plus false positives fell from
13 to 5 (10 + 3 to 5 + 0). On the holdout they stayed at 18 (12 + 6).
One likely explanation is that in all 12 misses with a wrong first answer,
the wrong line and the pinned line share a note. The three reasons to change
the order concern note status, replacement of a whole note and project
directory. At that revision a line’s category could raise doubt but could
never change first place.

Use this opt-in example to find lines worth reading in a small project. Each
candidate gives the text, the reason it matched and the source location.
By default, `recall.py` returns the candidates of a single scan (`find`).
Add `--decide` to check the notes and explain [which candidate to read first](#the-first-answer)
or why none was chosen.
`current_answer` is always null. Check the cited line, its provenance, dates and
conflicts before relying on it. The finder leaves normal search and the
[current-answer example](../current-answer/) unchanged.

## Try it locally

From the repository root with Python 3.11+, Git and the portable Rust build, run

```sh
cargo build --manifest-path rattle/rust/Cargo.toml --locked -p exograph
export EXOGRAPH=rattle/rust/target/debug/exograph
example=examples/decision-recall
root=$(mktemp -d)
cp -R "$example/fixture/." "$root/"
"$EXOGRAPH" sync --root "$root" --no-fetch
python3 "$example/recall.py" --binary "$EXOGRAPH" --root "$root" \
  --as agent:quill --for person:ira --project cobalt "image receipt refunds"
python3 "$example/test_recall.py"
python3 "$example/compare.py" --binary "$EXOGRAPH"
```

The copy is disposable. For an already indexed local root, run only
`recall.py` with your own root, identity and optional vault-relative directory.
Use trusted local identity flags as you would for `exograph serve`. The finder
calls only `search` over stdio. With `--decide`, the command can also call
`read` and `links` after the scan. All three MCP tools are read-only.
No model or network service is needed.

- On October 10 Cobalt required photo proof. On October 16 a different session
  recorded `Alias: "image receipt" = "photo proof"` in `cobalt/language.md`.
  The query finds the decision in `cobalt/rules.md` with the alias as evidence.
  Ochre's conflicting photo policy cannot borrow Cobalt's alias.
- Try `BTA approval` without `--project`. Both baggage travel allowance and
  biological transfer authorization appear, with `ambiguous` set. Narrowing
  to `cobalt` or `ochre` selects one project. `BTA holiday approval` is private
  to Zoe and yields no candidates for this reader.
- Try `Dune permits` in Cobalt. The old name leads through Pumice's rename to
  its correction (one firing). `replaces` lists the earlier locations in
  traversal order. Ochre still has an unrelated Dune.
- Try `Lark blue badges` in Slate. The old line says Lark, its successor
  says Heron and the last says Swift accepts blue badges. Without a project,
  `Lark badges` finds Ivory's direct match first and Slate's chain second.
  `Oriole sells` still finds the ferry rule before Sable takes effect in 2099.

## What gets ranked

Each query starts a fresh scan of visible note lines using regex `.` with
detailed results. The server applies access and the optional directory filter
before the finder sees any text. It skips titles and removes observation
stamps, provenance tags, source markers, validity dates and line pointers
before matching. It leaves plain source text intact. A project for alias
purposes is one vault and one exact parent directory. An alias declaration
occupies a whole claim and works in either direction. The finder never
caches vocabulary. It skips expired declarations and those with replacement
links unless all the links are within budget and visibly start in the future.

The order is direct phrase, direct all words, the same two matches via a
replacement, one recorded alias, one initialism, words split across a
replacement and finally same-note context. Tokens are case-folded runs of
letters, digits or underscores. Initials must be consecutive and two to six
letters long. Short forms in notes must be uppercase. In a query, lowercase
initials need at least three letters and another query word. An alias or
initialism requires every other word on the same line.

### Where #874 lost a hit

In [Slate](fixture/vaults/org/slate/rules.md), strict words finds line 14
for `Lark blue badges`. [Notes search](../../rattle/rust/crates/exo_notes/src/search.rs)
checks for all words across a note, then can return lines holding only
some of them. #874 required a complete match on one claim **before**
looking at replacements. Line 12 lacks blue and badges. Lines 13 and 14
lack Lark. The chain never started.

Now a partial match can start a walk. All missing words must occur on the
destination. Of the explicit `superseded_by` links, ignore those whose
targets visibly start in the future. Follow only a single remaining link
in the same vault and parent directory. The source and `replaces` give
the path and only the destination is ranked. A line with a future start
cannot match or take over early. Use the local day, the server's
`valid.from` (falling back to `written`) and exclusive `valid.to`
([contract §4.4](../../docs/CONTRACT.md#44-line-ids-and-pointers)).
An expired destination drops out.

The finder also keeps some of the lexical context that strict words can
return. When a direct match already holds every token, another line in
that same note holding at least half the distinct tokens can fill a spare
slot. It must have no remaining replacement link, future start or expired validity period.
Its reason names the matching words and direct hit. It cannot lead, supply
an alias or establish a rename. For example, `Swift badges` in Slate
finds Swift first, followed by an unrelated Larkspur line sharing the
word badges. `ambiguous` means more than one candidate, including context.
Python callers such as [project vocabulary](../project-vocabulary/) can use
`find(search, question, include_context=False)` to omit those extra lines
before counting candidates. Check the evidence even for a single result.

Deduplicate by final location. For equal evidence prefer the shorter path.
Break ties between locations by vault, path and line. Return the first five
with checksums and line IDs where available. Plain source lines have line
numbers instead of IDs.

Limits are 16 query words in 256 bytes, 12 calls of 50 hits (including titles),
1 MiB of accepted MCP text payload per query, 4,096 characters per input line,
32 alias pairs per project, 80 characters per alias side and eight replacement
edges per path. Check up to eight successor dates per step and follow at
most one link. The client checks the byte
budget after receiving each page. No walk makes another call.

Incomplete pages, changes to the vault list or a note's checksum and
exhausted scan budgets raise `Incomplete` and withhold all results. After
a complete scan a cycle, fork, depth or fan-out limit, or a missing,
undated or out-of-project successor invalidates that path alone. An alias
declaration supplies vocabulary only, so a path into a started declaration
also stops as incomplete. Even a single shared word can start such a path.
The finder marks
independently supported results with `incomplete: true` at the top level.
If none remain it raises `Incomplete` and the CLI exits with an error.
The comparison scores no list for such a question and counts it in the column
`incomplete`. Paging assumes a stable root. Narrow large searches with `--project`. If that excludes a
successor, even a future one, the finder cannot verify its date and treats
the path as incomplete.

## The first answer

`recall.py --decide` makes the same scan as the default finder. It then checks
the standing of the candidates' notes and adds `outcome`, `first`, `first_choice`,
`competing` and `ruled_out` to the answer.

```sh
root=$(mktemp -d)
cp -R "$example/development/." "$root/"
"$EXOGRAPH" sync --root "$root" --no-fetch
python3 "$example/recall.py" --binary "$EXOGRAPH" --root "$root" \
  --as agent:wren --for person:noa --project damson "freezer aisle gloves"
python3 "$example/recall.py" --decide --binary "$EXOGRAPH" --root "$root" \
  --as agent:wren --for person:noa --project damson "freezer aisle gloves"
python3 "$example/recall.py" --decide --binary "$EXOGRAPH" --root "$root" \
  --as agent:wren --for person:noa --project damson "freezer aisle gloves optional"
python3 "$example/recall.py" --decide --binary "$EXOGRAPH" --root "$root" \
  --as agent:wren --for person:noa --project medlar "conveyor belt speed"
python3 "$example/compare.py" --binary "$EXOGRAPH" --second
```

Three checks of notes and directories can change the first candidate of the scan.

- **The status of its note.** The frontmatter says `status:` `abandoned`,
  `archived`, `deprecated`, `draft`, `obsolete`, `rejected`, `retired`,
  `superseded` or `withdrawn`, or `type:` `archive` or `draft`. In Damson the
  archived handbook says gloves are optional and the rules say they are
  mandatory. The scan lists the handbook first, by path. `decide` lists it
  under `ruled_out` with `"says": "status: archived"` and puts the rule first.
  Adding `optional` matches only the handbook, so `--decide` returns
  `nothing_found` with `first` set to null.
- **A replacement in force.** A relation between two notes says that another
  note took this one's place (`supersedes`, `replaces` or `deprecates` in the
  new note, `superseded_by`, `replaced_by` or `deprecated_by` in the old one),
  and the frontmatter of that other note does not put it out of force. A line
  that another line replaced is followed by the scan already, as before.
- **A project that the question names.** Exactly one directory among the
  candidates has a name that the question holds, a line of that directory
  stands, and the candidate lies in another directory. `Sorrel badge colour`
  finds a line in `medlar/` that mentions Sorrel and a line in `sorrel/`. The
  second goes first. The first stays a candidate behind it, because it is
  still a line in force. Sources and notes outside any directory belong to no
  project and are not moved behind. If every line of the named directory is
  ruled out, the name moves nothing.

A line found only through an alias that a note out of force declares is ruled
out with that alias. If a note in force declares the same alias, or the line
matches in another way, it is found through that.

Sometimes the scan cannot tell whether a replacement of an alias has started.
`decide` checks whether keeping such declarations could change the first five
standing matches or how they matched. It tries them together and checks each
possible named project separately, since two names together can cancel the
preference for either one. An extra match behind the five alone changes
nothing. The limit of 32 declarations per project includes these uncertain
ones.

### Same-note decisions

Ask for the rule in force. If exactly two matches besides context stand
and they are the first two of the scan in the same order, `settled` can
put the second one first. Both must be in the same note.

- The first is a direct phrase or all-words match marked `[proposal]` or
  `[question]`. The query has at least two distinct words and does not
  include that category name.
- The other matches a `#stated` `[decision]` or `[rule]` with all query
  words together, in any order. A replacement chain counts if it starts
  on that matching line and each step is a stated `[supersedes]` in the
  same note. Each line in the evidence needs an ID and a start date.
  Words split across a chain, aliases and initials cannot win this way.
- Only a tie and the tentative mark on the first line may be set aside.
  A scheduled replacement on either candidate stops the move. Even a
  possible contradiction of the proposed winner or its chain in the
  scan or cached links stops it. This conservative check can include
  a retired objection or one at a duplicate ID. It makes no extra calls.

For `Cedar workshop` in the [Umber note](line-cases/vaults/org/umber/rules.md#L52-L55),
`find` gives the glove proposal on line 55. With `--decide`, the apron
rule on line 52 leads through two name changes to line 54. In
`first_choice.passed_over`, `by` is `settled`, `loc` points at line 55,
and `evidence` gives the category, text and location of lines 52–54.
Line 55 stays in `competing`.

The category can mislead. A proposal can record an approval and two
uses of a phrase can refer to different things. The example cannot
interpret those sentences. A `[status]` can itself be the current answer.
A later date or a contradiction alone never wins first place.

### Doubts

`first_choice.doubtful` is true and `first_choice.doubts` gives each reason
with a `kind` and a sentence in `why`:

| `kind` | What the reader can see |
|---|---|
| `tied` | Other candidates match in the same way, and only vault, path and line put this one first. `with` lists them. |
| `same_note` | Another returned match in the note competes with the first answer, the line comparison leaves first place unchanged and no other warning applies. `with` lists rivals among the five returned candidates, excluding context. |
| `disputed` | A `[contradiction]` line in force points at it. `disputed_by` gives the places and `dispute_evidence` the text. Pointing at the first answer makes no line a candidate. A contradiction is one only by the rule of `find`: it matches the question, or it stands in the same note and holds half of the question's words. |
| `tentative` | The line is marked `#hunch` or has a category such as `[proposal]`, `[idea]` or `[question]`. |
| `path` | A word of the path reads as not current (`archive`, `drafts`, `legacy`, `old`), and the frontmatter does not say so. |
| `replacement_unclear` | A note is named as replacing this one and is itself a draft or out of force. |
| `replacement_scheduled` | A line that replaces this one starts on a later day. `from` gives the day. |

A dispute is dropped only when its line has ended, when a line of the scan
that has started replaced it, when its note is out of force by the two rules
above, or when `links` shows its pointer at an identical line of another note.
If the scan does not show that a replacing line has started, or the note of
the dispute cannot be judged (its frontmatter is not plain keys, or the note
that replaces it lies outside the scan), the dispute is kept and its entry
says why under `unchecked`. A reading that fails there, by a limit or a note
that changed, is an unfinished reading as anywhere else.

**No first answer is given in two cases, and `outcome` says which.**

- `"nothing_found"`: a complete scan found no line, or every line it found is
  ruled out. `ruled_out` lists up to five of them, each with the reason. This is a
  negative result.
- `"incomplete"`: the reading did not finish, and `first_choice.missing` says
  where. The frontmatter of a candidate's note is not plain `key: value` lines,
  a read ended before a line that the scan returned, the note that replaces a
  candidate or its alias lies outside a scan narrowed with `--project`, a
  replacement chain broke, a line of the scan gives two different lists of
  what replaces it, an uncertain alias could change the returned matches,
  or an answer changed, was cut or went over a limit.
  `candidates` then holds up to five unchecked matches. These can include
  matches through an uncertain alias. A known exclusion of a note or its
  vocabulary holds even if the reading later stops. `ruled_out` lists up to
  five known exclusions, and `incomplete` is true. This indicates missing
  data.

### Reading the answer

1. A non-zero exit means that the scan itself did not finish, or that the query
   or path is invalid. Nothing is printed. This is missing data too.
2. Read `outcome`. With `"found"`, `first` is the line to read first.
   `first_choice.reason` is `"kept"` when it is also the first candidate of
   the scan, and `"moved_up"` when lines ahead of it were ruled out of that
   place or a settled line took priority. `first_choice.passed_over` lists up to five
   with the reason for each move, `settled`, `status`, `replacement`, `project`, or `alias status` and
   `alias replacement` when the vocabulary that matched it no longer counts. A
   line passed over for its project, or one that still matches without that
   vocabulary, stays a candidate behind.
3. Read `first_choice.doubts` before acting on `first`, and `competing` when
   `ambiguous` is true. `candidates` is `first` followed by `competing`: the
   first five matching lines that stand. So a line that `find` cuts off after
   its five can be listed here when lines ahead of it are ruled out, and a
   line behind five of the named project is not listed.
4. Verify `first` with `read` or the [current-answer example](../current-answer/)
   before relying on it. `current_answer` stays null.

Python callers choose. `find(search, question)` gives the candidates of one
scan and makes no other call, as [project vocabulary](../project-vocabulary/)
needs it. `decide(search, question)` gives the answer above. Both take
`include_context=False`. Make a new `Search` for each question: its limits
count over its life.

### What it reads, and its limits

- For each candidate, in order, until five stand: the first 20 lines of its
  note for the frontmatter (more in pieces of 20, up to 100, if the frontmatter
  is longer) and one `links` call for the relations of the note, with one more
  for every further 50 relations. A note is read once, however many candidates
  it holds. A source has no frontmatter of its own and costs the `links` call
  alone. A candidate's note that its status rules out costs no `links` call. The note that
  declares an alias and the note of a contradicting line are read in the same
  way. A note named as a replacement costs the read alone. Where two lines of
  the vault are identical, or the scan is narrowed with `--project`, the
  `links` of a note with a pointer at the first answer are read as well, to
  see which line it means. Expired and visibly replaced pointers need no
  such call. A scan with no matches needs no further call unless an uncertain
  alias could supply a match. Even an empty result can cost a read to rule
  out the note that declares that alias.
- At most 16 such calls follow the scan, within the same 1 MiB of answers.
  Beyond that the outcome is `incomplete`.
- Every answer is held to the scan and to the shape of the contract: `links`
  names the same vaults as the scan, `read` the one vault it was asked for,
  and each note keeps the checksum that the scan saw. The scan holds only the vaults
  that the reader may read, and a relation does not cross from one vault into
  another. So a line in someone else's private vault cannot rule anything out,
  dispute anything or be named, and the answer is the same with it and without
  it. A test pins this.
- The frontmatter is read as top-level `key: value` lines with plain or
  quoted keys. A top-level line that is none (a flow mapping, a tag, an
  anchor or a sequence entry in place of a key, a merge key), a value of
  `status` or `type` that is not a plain or quoted scalar on one line, or
  either key twice gives `incomplete`, because any of them can hide a status.
  The values of other keys are not read, nested or not.
- **A word that is also the name of a directory is read as that project.** In
  a vault with `medlar/` and `tansy/`, `tansy bundles top shelf` puts a line in
  `tansy/` ahead of a line in `medlar/` that is about tansy bundles. A test
  pins this. Name the project with `--project` to avoid it.
- A category is part of what a line says and rules nothing out: a
  `[rejected]` line is the record of a rejection. Only the frontmatter of the
  note and a relation between notes do.
- A relation that names one line (`replaces [[Old#^id]]`) replaces no note and
  is not read. A line is replaced by a `[supersedes]` line, which the scan
  follows. The server gives a relation to a heading as a relation to its note,
  and it is read as one.
- An unfinished reading costs a first answer that `find` would have given. The
  second set has no such case. The tests show each of them.
- `status` is no key of the [contract](../../docs/CONTRACT.md#41-notes), which
  reads `title`, `type` and `author`. It is a convention of the notes. A vault
  that uses neither it nor `type: archive` or `draft` gets no help from the
  first rule.

## Measurements

### Line cases

The [21 Umber questions](line-cases/cases.tsv) are public development
cases written before the rule. Compare the methods locally with

```sh
python3 "$example/compare.py" --binary "$EXOGRAPH" --set "$example/line-cases" --enforce-gates
```

Three wrong first answers became right, including one rename. None
of the 17 right first answers or 20 top-five hits was lost. The unavailable
question stayed empty. There were no false positives or unfinished readings.
The table gives `find` / `decide` and per-question means on the portable build.

| Class | Right first | In first five | Wrong first | Abstain | Bytes | Calls |
|---|---|---|---|---|---|---|
| distractor | 14 / 16 | 16 / 16 | 2 / 0 | 0 / 0 | 42635 / 46897 | 1 / 3 |
| rename | 0 / 1 | 1 / 1 | 1 / 0 | 0 / 0 | 42635 / 46897 | 1 / 3 |
| exact | 1 / 1 | 1 / 1 | 0 / 0 | 0 / 0 | 42635 / 46897 | 1 / 3 |
| acronym | 1 / 1 | 1 / 1 | 0 / 0 | 0 / 0 | 42635 / 46897 | 1 / 3 |
| future | 1 / 1 | 1 / 1 | 0 / 0 | 0 / 0 | 42635 / 46897 | 1 / 3 |
| unavailable | – | – | 0 / 0 | 1 / 1 | 42635 / 42635 | 1 / 1 |

The other two wins are `mixing table` and `clay sifting`. The first
14 distractors are controls. For example, `brush storage` asks where the
brushes go. A rule on cleaning clay storage also mentions a brush.
`shelf height` has a disputed decision, and the successor in
`casting room` replaces another proposal. All three original answers stay.

We tried simpler preferences among the same note's non-context candidates
returned by the earlier `decide`. Picking the first decision or rule
(including its replacement) over a proposal or question without the guards
fixed three Umber answers but lost seven. Doing so over a status fixed none
and lost two. Taking the latest start date, breaking ties in scan order,
fixed two but lost twelve. On the 35-question second set only the date
preference changed any first answers, fixing one and losing three.
None changed a first answer on the original 16 questions.

The guarded rule changes no first answers on either earlier development
set. These checks give no credit for doubt. They cannot establish a gain
on unseen questions.

### Earlier measurements

The sections [Development](#development) and [Holdout](#holdout) measure
`find` and are history: they are as they were before `decide` existed.
[Second set](#second-set) and [Second holdout](#second-holdout) measure the
first answer.

The [development cases](cases.tsv) are independent of
[#393](../../eval/paraphrase/). The finder, fixtures and gate were frozen at
`d67d38115` before aggregate scoring. The tables show the replay at
`a29885d0e` after review. That revision preserves independent hits beside
broken chains and excludes importing #874 from the timer. The scores,
bytes and call counts were identical to the first run. Replays at
`c681cd635` and `2699e58e9` after checking dates before forks and alias
selection also preserved these results. Both gates passed with the same
scores, bytes and call counts at `a0d77afa9` with context on by default.
To run the comparison with the
unmodified [#874 finder](https://github.com/bigthonk/exograph/pull/874)
from a clone with that history, use the portable binary above and a fresh
test home. `--holdout` runs literal, words and the finder, and #874 with
`--with-874`. It does not run `decide`, which was not developed on that set
and is not scored on it.

```sh
mkdir -p target/review
git show c49f3686a:examples/decision-recall/recall.py > target/review/finder874.py
(
  export PYTHONPATH="$PWD/target/review" HOME="$(mktemp -d)" GIT_CONFIG_NOSYSTEM=1
  python3 examples/decision-recall/compare.py --binary "$EXOGRAPH" --with-874
  python3 examples/decision-recall/compare.py --binary "$EXOGRAPH" --with-874 --holdout
)
```

One Linux run on the debug portable binary from `c42d6ea9d`.
Literal is substring search. Strict words discards responses marked
`match: partial` as in #393. Recall checks the pinned vault, path and line.
Wrong first counts nonempty results with a different first location on
answerable questions. FP counts any result on unavailable questions.
Abstention means an empty list. The last three columns are per-question
means for MCP text payload bytes (UTF-8 counted once), search calls and
elapsed milliseconds including local ranking, excluding setup and handshake.
Timing varies. The harness passes only the question and optional development
directory to retrieval. It keeps labels and pins for scoring.

The original gate checks vocabulary gain against strict words. The rename
gate requires top-five rename recall to beat #874 and at least match words.
Against each baseline, every exact and acronym hit must survive at its
cutoff (first and top five) and no class may gain wrong first hits or false
positives.

### Development

| Class | Method | R@1 | R@5 | Wrong first | FP | Abstain | Bytes | Calls | ms |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| exact | literal | 4/4 | 4/4 | 0 | 0 | 0 | 358 | 1.0 | 2.02 |
| exact | words | 4/4 | 4/4 | 0 | 0 | 0 | 528 | 1.0 | 1.68 |
| exact | #874 | 3/4 | 3/4 | 1 | 0 | 0 | 5504 | 1.0 | 2.78 |
| exact | finder | 4/4 | 4/4 | 0 | 0 | 0 | 5504 | 1.0 | 2.99 |
| synonym | literal | 0/1 | 0/1 | 0 | 0 | 1 | 68 | 1.0 | 1.00 |
| synonym | words | 0/1 | 0/1 | 0 | 0 | 1 | 356 | 1.0 | 1.70 |
| synonym | #874 | 1/1 | 1/1 | 0 | 0 | 0 | 6869 | 1.0 | 3.06 |
| synonym | finder | 1/1 | 1/1 | 0 | 0 | 0 | 6869 | 1.0 | 3.11 |
| acronym | literal | 0/2 | 0/2 | 0 | 0 | 2 | 68 | 1.0 | 0.98 |
| acronym | words | 0/2 | 0/2 | 0 | 0 | 2 | 352 | 1.0 | 1.65 |
| acronym | #874 | 2/2 | 2/2 | 0 | 0 | 0 | 4913 | 1.0 | 2.73 |
| acronym | finder | 2/2 | 2/2 | 0 | 0 | 0 | 4913 | 1.0 | 2.54 |
| rename | literal | 0/3 | 0/3 | 1 | 0 | 2 | 211 | 1.0 | 1.05 |
| rename | words | 1/3 | 3/3 | 2 | 0 | 0 | 1337 | 1.0 | 1.80 |
| rename | #874 | 1/3 | 1/3 | 0 | 0 | 2 | 7062 | 1.0 | 3.59 |
| rename | finder | 3/3 | 3/3 | 0 | 0 | 0 | 7062 | 1.0 | 3.40 |
| unavailable | literal | - | - | 0 | 0 | 6 | 68 | 1.0 | 1.83 |
| unavailable | words | - | - | 0 | 1 | 5 | 277 | 1.0 | 1.79 |
| unavailable | #874 | - | - | 0 | 1 | 5 | 6313 | 1.0 | 3.43 |
| unavailable | finder | - | - | 0 | 0 | 6 | 6313 | 1.0 | 3.10 |

### Holdout

| Class | Method | R@1 | R@5 | Wrong first | FP | Abstain | Bytes | Calls | ms |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| synonym | literal | 0/6 | 0/6 | 0 | 0 | 6 | 68 | 1.0 | 1.30 |
| synonym | words | 0/6 | 0/6 | 0 | 0 | 6 | 276 | 1.0 | 1.77 |
| synonym | #874 | 0/6 | 0/6 | 0 | 0 | 6 | 13421 | 2.0 | 7.24 |
| synonym | finder | 0/6 | 0/6 | 0 | 0 | 6 | 13421 | 2.0 | 8.64 |
| acronym | literal | 0/6 | 0/6 | 0 | 0 | 6 | 68 | 1.0 | 0.99 |
| acronym | words | 0/6 | 0/6 | 0 | 0 | 6 | 380 | 1.0 | 1.57 |
| acronym | #874 | 6/6 | 6/6 | 0 | 0 | 0 | 13421 | 2.0 | 6.74 |
| acronym | finder | 6/6 | 6/6 | 0 | 0 | 0 | 13421 | 2.0 | 6.95 |
| rename | literal | 0/6 | 0/6 | 2 | 0 | 4 | 128 | 1.0 | 0.98 |
| rename | words | 1/6 | 2/6 | 2 | 0 | 3 | 363 | 1.0 | 1.48 |
| rename | #874 | 1/6 | 1/6 | 2 | 0 | 3 | 13421 | 2.0 | 6.76 |
| rename | finder | 1/6 | 2/6 | 2 | 0 | 3 | 13421 | 2.0 | 6.95 |
| exact | literal | 6/6 | 6/6 | 0 | 0 | 0 | 248 | 1.0 | 0.93 |
| exact | words | 6/6 | 6/6 | 0 | 0 | 0 | 248 | 1.0 | 1.15 |
| exact | #874 | 6/6 | 6/6 | 0 | 0 | 0 | 13421 | 2.0 | 6.70 |
| exact | finder | 6/6 | 6/6 | 0 | 0 | 0 | 13421 | 2.0 | 6.44 |
| distractor | literal | 4/6 | 5/6 | 2 | 0 | 0 | 309 | 1.0 | 1.16 |
| distractor | words | 4/6 | 5/6 | 2 | 0 | 0 | 462 | 1.0 | 1.42 |
| distractor | #874 | 4/6 | 5/6 | 2 | 0 | 0 | 13421 | 2.0 | 6.55 |
| distractor | finder | 4/6 | 5/6 | 2 | 0 | 0 | 13421 | 2.0 | 7.13 |
| unavailable | literal | - | - | 0 | 0 | 4 | 68 | 1.0 | 0.86 |
| unavailable | words | - | - | 0 | 0 | 4 | 226 | 1.0 | 1.36 |
| unavailable | #874 | - | - | 0 | 0 | 4 | 13421 | 2.0 | 6.37 |
| unavailable | finder | - | - | 0 | 0 | 4 | 13421 | 2.0 | 6.27 |

**Both gates passed. Keep this experimental.** The finder restored top-five
rename recall from 1/6 to 2/6, level with strict words. Only one rename was
first. All six exact and six acronym hits stayed first. Wrong first hits
stayed at four and unavailable false positives at zero. Synonyms stayed
at 0/6. A pinned line counts even as same-note context. Rerunning the
[same questions without that context](../project-vocabulary/README.md#the-questions-of-874)
brings top-five rename recall back to 1/6. The aggregate scores do not tell
us why four renames missed even with context. The scan still costs two calls and 13,421
bytes per question, the same as #874 and considerably more than strict
words. These results support an opt-in trial only.

### The ranking that was not merged

[#1003](https://github.com/bigthonk/exograph/pull/1003) reordered the candidates
by status, project fit and supporting relations and abstained on a tie, a
dispute or a tentative line. It was scored on the holdout above after its rule
was frozen at `98831a059`, and it is not merged. These are its numbers beside
those of `find`, as history. The holdout is used up: it was scored several
times and its results by class are known. Nothing here was tuned on it, and
`decide` was not run on it.

| Holdout class | Method | R@1 | R@5 | Wrong first | FP | Abstain | Bytes | Calls |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| synonym | `find` / #1003 | 0/6 / 0/6 | 0/6 / 0/6 | 0 / 0 | 0 / 0 | 6 / 6 | 13421 / 13421 | 2.0 / 2.0 |
| acronym | `find` / #1003 | 6/6 / 6/6 | 6/6 / 6/6 | 0 / 0 | 0 / 0 | 0 / 0 | 13421 / 13490 | 2.0 / 3.0 |
| rename | `find` / #1003 | 1/6 / 1/6 | 2/6 / 2/6 | 2 / 2 | 0 / 0 | 3 / 3 | 13421 / 13456 | 2.0 / 2.5 |
| exact | `find` / #1003 | 6/6 / 6/6 | 6/6 / 6/6 | 0 / 0 | 0 / 0 | 0 / 0 | 13421 / 13490 | 2.0 / 3.0 |
| distractor | `find` / #1003 | 4/6 / 3/6 | 5/6 / 5/6 | 2 / 1 | 0 / 0 | 0 / 2 | 13421 / 13490 | 2.0 / 3.0 |
| unavailable | `find` / #1003 | - | - | 0 / 0 | 0 / 0 | 4 / 4 | 13421 / 13421 | 2.0 / 2.0 |

Wrong first answers fell from 4 to 3. Right first answers on distractors fell
from 4 of 6 to 3 of 6, because two ties became abstentions. That is the reason
for the rule of `decide`: a tie is doubt about the first answer and does not
take it away.

### Second set

[`development/`](development/) is a second public set with made-up projects of
its own: [35 questions](development/cases.tsv) over five directories, one
source and one private vault. The first version of `decide` was developed on it alone. `finder` is
`find`, which gives the same answers, bytes and calls as on main.

The combined count of wrong first answers and false positives fell from
13 to 5 here. On the [independent holdout](#second-holdout) it stayed at 18.

```sh
python3 examples/decision-recall/compare.py --binary "$EXOGRAPH" --second --enforce-gates
```

"Right first" and "Wrong first" compare the first answer with the pinned line:
the first hit, the first candidate of `find`, or `first` of `decide`. "In first
five" looks at `candidates`, which for `decide` leaves out what is ruled out.
"FP" is any candidate for a question without an answer. "Abstain" is no first
answer, and "Unfinished" those of them with an incomplete reading. "Doubted"
counts the first answers that `decide` marked as doubtful, right ones and wrong
ones apart. One Linux run on the debug portable binary. Timing varies.

| Class | Method | Right first | In first five | Wrong first | FP | Abstain | Unfinished | Doubted right | Doubted wrong | Bytes | Calls | ms |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| exact | literal | 1/5 | 1/5 | 0 | 0 | 4 | 0 | - | - | 116 | 1.0 | 2.29 |
| exact | words | 5/5 | 5/5 | 0 | 0 | 0 | 0 | - | - | 547 | 1.0 | 2.90 |
| exact | finder | 5/5 | 5/5 | 0 | 0 | 0 | 0 | - | - | 10600 | 1.0 | 5.31 |
| exact | decide | 5/5 | 5/5 | 0 | 0 | 0 | 0 | 3 | 0 | 12813 | 3.0 | 9.27 |
| synonym | literal | 0/3 | 0/3 | 0 | 0 | 3 | 0 | - | - | 67 | 1.0 | 1.78 |
| synonym | words | 0/3 | 0/3 | 0 | 0 | 3 | 0 | - | - | 344 | 1.0 | 3.49 |
| synonym | finder | 2/3 | 2/3 | 0 | 0 | 1 | 0 | - | - | 10337 | 1.0 | 5.19 |
| synonym | decide | 2/3 | 2/3 | 0 | 0 | 1 | 0 | 0 | 0 | 12204 | 4.0 | 10.70 |
| acronym | literal | 0/3 | 0/3 | 0 | 0 | 3 | 0 | - | - | 67 | 1.0 | 1.78 |
| acronym | words | 0/3 | 0/3 | 0 | 0 | 3 | 0 | - | - | 257 | 1.0 | 3.38 |
| acronym | finder | 3/3 | 3/3 | 0 | 0 | 0 | 0 | - | - | 10575 | 1.0 | 5.25 |
| acronym | decide | 3/3 | 3/3 | 0 | 0 | 0 | 0 | 0 | 0 | 12706 | 3.0 | 9.19 |
| rename | literal | 0/4 | 0/4 | 3 | 0 | 1 | 0 | - | - | 343 | 1.0 | 1.93 |
| rename | words | 0/4 | 4/4 | 4 | 0 | 0 | 0 | - | - | 1039 | 1.0 | 3.01 |
| rename | finder | 3/4 | 4/4 | 1 | 0 | 0 | 0 | - | - | 12645 | 1.0 | 5.89 |
| rename | decide | 3/4 | 4/4 | 1 | 0 | 0 | 0 | 1 | 0 | 16660 | 3.0 | 10.49 |
| distractor | literal | 2/13 | 8/13 | 7 | 0 | 4 | 0 | - | - | 383 | 1.0 | 2.01 |
| distractor | words | 3/13 | 13/13 | 10 | 0 | 0 | 0 | - | - | 799 | 1.0 | 3.02 |
| distractor | finder | 4/13 | 13/13 | 9 | 0 | 0 | 0 | - | - | 21171 | 1.2 | 9.19 |
| distractor | decide | 9/13 | 13/13 | 4 | 0 | 0 | 0 | 1 | 3 | 24373 | 4.4 | 15.41 |
| unavailable | literal | - | - | 0 | 1 | 6 | 0 | - | - | 103 | 1.0 | 1.83 |
| unavailable | words | - | - | 0 | 5 | 2 | 0 | - | - | 478 | 1.0 | 3.02 |
| unavailable | finder | - | - | 0 | 3 | 4 | 0 | - | - | 10252 | 1.0 | 5.13 |
| unavailable | decide | - | - | 0 | 0 | 7 | 0 | 0 | 0 | 10587 | 1.7 | 6.40 |

Three gates are about `decide`. **Nothing lost** compares it with `finder`
question by question and passes: no right first answer is lost in any class,
no pinned line leaves the first five, and no wrong first answer or false
positive is new. This gate also protects a correct first or top-five match
that `finder` returns beside a broken chain, even though that unfinished
reading earns no recall credit. **Exact and acronym** passes with all five
exact and all three acronym answers right first.
**Fewer wrong** passes on this development set and fails on the holdout.
An unfinished reading scores no line and no first answer, so it loses what
`finder` found, and in the last gate it keeps the count of `finder`: it can
fail a gate and cannot pass one. The set has none.
Here five wrong first answers became right ones (three by status, one by a
replacement between notes, one by the named project), and three false
positives went, because the only matching line was archived, a draft or
replaced. On the holdout no first answer changed.

Five wrong first answers stay, and nothing that rules a line out speaks
against them. They are left first on purpose:

| Question | First answer | Why it stays | Doubt shown |
|---|---|---|---|
| `Smew ledger closes` | the rule under the old name | The rename is told in a `[note]` line, and no line replaces the old rule. | none |
| `ramp inspection weekly` | another decision with the same words | Both lines stand in one note. | `tied` |
| `dock gate closes` | the earlier note | The later line is endorsed. An endorsement of one line does not rule another out. | `tied` |
| `harbour customs seal` | the source line | The decision that cites the source holds the words apart. A source is not ruled out by a line that cites it. | none |
| `conveyor belt speed` | a `[proposal]` marked `#hunch` | A category is part of what the line says. | `tied`, `tentative` |

Of the five wrong first answers that stay, three are marked as doubtful. Of
the 22 right ones, five are: two ties that the scan happens to order well,
two replacements that start in 2099, and one dispute. The doubt separates
right from wrong only in part, and two wrong answers carry none.
On the holdout 8 of 12 wrong and 8 of 39 right first answers carried doubt.

On the first set `decide` gives the candidates and the first answer of `find`
for every question, as no note there says anything of its standing. Where
there is a candidate it costs 3.0 to 5.0 calls by class, against 1.0 for
`find`, and 1,600 to 3,000 bytes more. On this set, every question without
candidates costs what `find` costs.

### Second holdout

**No right first answer or top-five hit was lost in any class. Wrong first
answers stayed at 12 and false positives at 6.** The [cases](holdout2/cases.tsv),
[labels](holdout2/labels.md) and [fixture](holdout2/fixture/) are public.
The archive SHA-256 was
`5d2e0ab6b591a9b3a19788287945caea164754d7dca82a4d26d536aeb7da9905`.

On 29 December 2026 an evaluator who wrote neither the rule nor the cases
scored the 66 questions once. The evaluator compared main’s `find` at
`1d9afe662e1f3e52cedc00bf00107476806a5928` with `decide` frozen at
`4b05aa5c848e705214fb04498cef6e3d262ff31f`. **This holdout is used up.**
The methods returned the same candidates in the same order for every
question. Both finished every reading.

Results through Abstain apply to **both methods**. A dash means the
question has no pinned answer. FP counts any result where the label calls
for abstention. The doubt and cost columns describe `decide`. Main averaged
43,254 bytes and 1.0 call in every class. Bytes count UTF-8 MCP text per
question, excluding setup and handshake.

| Class | Cases | Right first | In first five | Wrong first | FP | Abstain | Right with doubt | Wrong with doubt | FP with doubt | Mean bytes | Mean calls |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| rename | 12 | 8/12 | 12/12 | 4 | 0 | 0 | 0 | 3 | 0 | 50097 | 3.0 |
| distractor | 12 | 4/12 | 12/12 | 8 | 0 | 0 | 2 | 5 | 0 | 50097 | 3.0 |
| synonym | 12 | 9/12 | 9/12 | 0 | 0 | 3 | 0 | 0 | 0 | 49090 | 4.0 |
| exact | 6 | 6/6 | 6/6 | 0 | 0 | 0 | 0 | 0 | 0 | 50097 | 3.0 |
| acronym | 6 | 6/6 | 6/6 | 0 | 0 | 0 | 0 | 0 | 0 | 50097 | 3.0 |
| unavailable | 6 | – | – | 0 | 0 | 6 | 0 | 0 | 0 | 43254 | 1.0 |
| tied | 6 | – | – | 0 | 6 | 0 | 0 | 0 | 6 | 50097 | 3.0 |
| future | 6 | 6/6 | 6/6 | 0 | 0 | 0 | 6 | 0 | 0 | 50097 | 3.0 |
| **Total** | **66** | **39/54** | **51/54** | **12** | **6** | **9** | **8** | **8** | **6** | **49292** | **3.0** |

**Fewer wrong fails, 18 against 18.** The evaluation plan also counted
12 against 18 by exempting all six ties with an explicit `tied` warning.
Each still returned a first answer where the label called for abstention.
The ordinary `compare.py` gate counts all six. Both methods abstained on all six
unavailable questions and missed the same three synonyms.

All eight warnings on wrong answers were `tentative`. Six warnings on
right answers were `replacement_scheduled` and two were `tied`. Four wrong
answers carried no warning. These are the lines each method returned first
and the pins in the same note.

| Question | Note | First | Pin |
|---|---|---:|---:|
| Leafbell binding sample | [Leafbell rules](holdout2/fixture/vaults/org/leafbell/rules.md#L27-L28) | 27 | 28 |
| Briskstep bows | [Cueberry rules](holdout2/fixture/vaults/org/cueberry/rules.md#L17-L19) | 19 | 18 |
| Cueberry prop cart | [Cueberry rules](holdout2/fixture/vaults/org/cueberry/rules.md#L27-L28) | 27 | 28 |
| rehearsal notes binder | [Cueberry rules](holdout2/fixture/vaults/org/cueberry/rules.md#L33-L35) | 35 | 34 |

For example, the prop cart question matched a rule for Podwick word for
word. The Cueberry rule puts the cart backstage. Both are in Cueberry’s
rules note, so the directory preference cannot separate them.

### Format for a fresh set

The second holdout fits the existing `--set` format. Reserve the following
command for a new set after freezing a rule.

```sh
python3 examples/decision-recall/compare.py --binary "$EXOGRAPH" --set DIRECTORY --enforce-gates
```

`DIRECTORY` holds `cases.tsv`, `exograph.toml` and `vaults/` as
[`development/`](development/) does, or `cases.tsv` and `fixture/` as this
directory does. `cases.tsv` has the columns `class`, `project`, `query` and
`line`, and may have `note` for a pin outside `rules.md`. Every pin is a line
of the vault `org`, and a place in any other vault anywhere in an answer
stops the run. The set needs exact and acronym questions for their gate. The
reader is the one agent of `exograph.toml` acting for its owner, or the one
named with `--as` and `--for`.
