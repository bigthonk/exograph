# The Kestrel sample

One invented project for the website and the launch video, so that both tell the same
story. [`graph.json`](graph.json) is the finished graph: 29 nodes, 45 edges and 9 events.
A page can draw it with no server.

At the invented company Fernhill, Alice, Theo and Nadia build Kestrel, an app that shows
walkers which paths are flooded or closed. Five clusters are linked: the team, the launch,
offline maps, trail reports and access. The part to show:

1. On 3 November Alice decides that Kestrel launches on **Thursday 3 June 2027**.
2. On 1 December she moves it to **Friday 4 June 2027** and cites the call where it was
   decided. The old line stays as history.
3. On 3 December Relay, her second assistant, asks “When does Kestrel launch?” in a new
   session. It finds Friday, and Thursday as the day that was replaced.
4. Relay then writes a note for launch week, which links the launch to two other clusters.

The people, the company, the notes and the code are made up. Scout and Relay are
**simulated clients**: `seed.py` makes their calls and no model runs. Say so wherever you
show them. The calls and the answers are real.

## Check it

```sh
python3 demo/atlas-sample/graph.py
```

This checks `graph.json` against the format below. It needs Python 3.9 or later and nothing
else. Give it another file's name to check that one.

To see that Exograph still gives these answers, build it and export the graph again. This
also needs git.

```sh
cargo build --release --locked --manifest-path rattle/rust/Cargo.toml
python3 demo/atlas-sample/seed.py
python3 demo/atlas-sample/test_atlas_sample.py
```

`seed.py` makes a root in a temporary folder, plays the story through `exograph serve`, and
compares what the tools answer with `graph.json`, byte for byte. It takes a few seconds, and
the tests a minute or two. `--binary` names another build, for the tests `EXOGRAPH_BINARY`.
CI does not run these yet.

## Record it in the Atlas

```sh
(cd ui && npm ci && npm run build)
cargo build --release --locked --features ui --manifest-path rattle/rust/Cargo.toml
python3 demo/atlas-sample/seed.py --keep target/kestrel
```

`--keep` makes the root in a new folder, leaves it there, and prints the command that opens
it. It refuses a folder that exists. Delete the folder when you are done.

- The whole story is on the `team/kestrel` island. The other four vaults are empty: turn them
  off under Filters.
- The kept root is not for publishing. Its `exograph.toml` holds the folder's path on your
  machine, and each line has the stamp of the day you made it. `graph.json` has neither.
- The web UI prints a link with a token in it. Keep it out of the recording.

## Change the story

Edit [`kestrel.json`](kestrel.json), or [`code.fi`](code.fi) for the made-up code. Then run
`seed.py --write` and look at the difference in `graph.json`. Do not edit `graph.json` by
hand. A new date must not be later than the day on which people will seed the story.

## The format, version 1

One JSON object, UTF-8. Every member below is required, and a file with any other member
is refused.

| Member | Holds |
|---|---|
| `version` | `1` |
| `fictional` | `true`. A page must say that the graph is invented |
| `title`, `summary` | What to call the graph, and what it shows, in words |
| `clusters` | `id`, `label` and `summary` of each group of nodes |
| `nodes`, `edges`, `events` | The lists below |

Ids are lowercase words with hyphens, such as `line-launch-friday`. No two nodes share one,
nor two events, nor two clusters. They stay the same from one export to the next. Dates are
`YYYY-MM-DD`.

**Nodes** have `id`, `label`, `kind`, `cluster` and `summary`. Some kinds have more:

| Kind | More members, then those of `ref` | What it is |
|---|---|---|
| `person` | | Somebody of the team |
| `agent` | | An assistant with an identity of its own |
| `note` | `ref`: `vault`, `note` | A Markdown note |
| `source` | `date`, `text`, `ref`: `vault`, `note` | What a line cites, with all its words |
| `line` | `date`, `text`, `provenance`, `ref`: `vault`, `note`, `line` | One thing remembered: a line of a note |
| `code` | `text`, `ref`: `repo`, `path`, `symbol`, `commit` | A function, as it was at that commit |

`ref` says where the node is in the seeded root. `provenance` is `stated`, `inferred` or
`hunch`: show it, so that an assistant's guess never looks like Alice's decision.

**Edges** have `source`, `target` and `kind`. A `relates` edge also has a `label`, the
relation's own name.

| Kind | From → to | Say it as |
|---|---|---|
| `acts_for` | agent → person | Scout acts for Alice |
| `wrote` | person or agent → line | Alice wrote this |
| `contains` | note → line | This note holds the line |
| `cites` | line → source | The line's evidence |
| `points_at` | line → code | The code that the line is about |
| `replaces` | line → line | The new line replaces the old one |
| `relates` | note → note | Path list uses Offline maps |
| `found` | agent → line | Relay found this line |

**Events** have `id`, `kind`, `nodeIds`, `date` and `summary`, and are in order. `nodeIds`
names every node that the event is about, first the ones to look at:

| Kind | First in `nodeIds` | What happens |
|---|---|---|
| `added` | the note, then its new lines | Somebody writes to a note |
| `corrected` | the new line, then the one it replaces | A line takes the place of an earlier one |
| `retrieved` | the agent, the line it found, then every line that one replaced | An assistant asks and gets the line that holds now |

To replay the graph, start with nothing and add each event's `nodeIds`. Show an edge as
soon as both its ends are there. The last event leaves the whole graph. `graph.py` checks
that such a replay is true at every step:

- A new line comes with its note and its writer. Its evidence, and any line it replaces, is
  there by then, and no source is dated after a line that cites it.
- An event is the first to show only what its new lines need, so no edge shows too early.
  For the same reason the agent of a `retrieved` event is new.
- The line that a `retrieved` event finds is one that nothing has replaced by then.

**Without the picture.** The summaries of the events, read in order, tell the whole story,
and each node's summary says what the node is. A node's summary describes the finished
graph, so Thursday's already says that Friday replaced it. During a replay, use the event's.

**A new version.** `version` goes up when a member or a kind is added, removed or changes
its meaning. A reader should refuse a version it does not know.

## What can get into the export

- `seed.py` exports only the root it has just made. It takes no root to read from.
- The commands get a temporary home folder and only `PATH`, `TZ` and `TMPDIR` from your
  environment, and git may fetch from local folders only.
- `seed.py` knows from the story and from each write what every later answer must be, and
  stops at the first other value. A note or a line that the story does not have stops it
  too. Two tests change, swap the type of and leave out each value of each answer to show
  this. They list the few that do not matter, such as the rank of a search hit.
- Line ids, checksums, stamps, client names and folders are left out.
- `graph.py` refuses other members, repositories outside `example.test` and a wrong weekday
  before a date, as in “Friday 3 June 2027”. It also looks for web and mail addresses,
  common host names, paths and long ids in every text. That is a sieve: it cannot know that
  a plain word is private.

Read a changed story yourself before you publish it. None of this clears a screenshot or a
recording: a person has to look at those.
