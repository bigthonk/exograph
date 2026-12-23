# The second mind around one changing decision

Design work for issue 371: can a first-time visitor tell who decided what, and see how it
changed? Nothing here is built into the product, and no production view changes.

| File | Holds |
|---|---|
| [`SELECTION.md`](SELECTION.md) | The selection contract the map, the list and the evidence panel share |
| [`BASELINE.md`](BASELINE.md) | What the present UI takes to answer the visitor's questions |
| [`lib/`](lib/) | The contract as code: pure functions, no DOM |
| [`fixture/story.json`](fixture/story.json) | The story, as a real server answers it |
| [`check/`](check/) | The contract's tests, and the baseline's measurement |

Still to come here: the two prototypes (map first, and a decision list with a contextual
graph), the evidence panel, empty state and mobile layout, the state tokens and the test
protocol.

## The fixture

`story.json` holds answers of `GET /api/graph`, `read` and `links`, in the types
of `ui/src/api/generated.ts`, at three moments:

| State | Holds |
|---|---|
| `empty` | A vault with no notes |
| `before` | Thursday and the inferred reason. Alice has not corrected anything: this is also the control without the correction |
| `after` | Friday has replaced Thursday |

The people, the agent, the note and the words of its three lines are those of issue 365.
This fixture adds what the design needs and that story does not have: two sources for
the launch, two notes that depend on it, an unrelated decision whose source is gone
(Pricing), and a decision only the agent inferred (Launch measure). Everything is invented.
In the replay of issue 365 (`demo/memory/replay-v1.json`) the two dates name no source and
the reason cites a review checklist. Here Thursday and the reason cite the launch plan and
Friday the release check, so that there are sources to inspect.
The lines carry dates from 2 to 16 December 2026, and the server stamped them on the day
of the capture.

## Run the checks

Node 22.18 or later, and `npm ci` in `ui/` for the type check. The capture and the
baseline also need the binary that `BASELINE.md` builds.

```sh
node --test design/second-mind/check/selection.test.mjs
ui/node_modules/.bin/tsc -p design/second-mind
node design/second-mind/fixture/capture.mjs --check   # a new capture says the same
node design/second-mind/check/baseline.mjs
```

`--check` makes stamp dates, checksums and write ids equal before it compares, because they
change with every capture. It compares everything else: the words, the authors, the shapes
and which id points at which. The binary's version is recorded in the file and not compared.

CI does not run these.
