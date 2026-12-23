# Which policy applies on this day?

On 2026-03-01 the rota changes on **Wednesday** ([line 10](root/vaults/org/operations.md#L10)).
The first search hit still says Monday. Cite [line 9](root/vaults/org/operations.md#L9)
for 2026-02-28.

## Client recipe

1. Pick the requested day `D` (today for “now”). Ask
   `search({"scope":["notes"],"query":"rota","as_of":"2026-03-01","verbosity":"detailed"})`.
   This finds matching observations valid on that day. An empty result can mean the wording changed.
2. Repeat without `as_of` for leads. Follow every page of both searches. From each
   relevant observation, `read` its `vault`, `note` and `lines` at `verbosity: "detailed"`.
   Follow every `lines[].superseded_by` location the same way, even across notes.
   Visit each location once. Check the returned line ID and checksum against the
   location. If the note changed or results are incomplete, retry before concluding.
3. Keep observations with `valid.from <= D` and either no `valid.to` or `D < valid.to`.
   A future replacement is already visible. Its existence alone does not retire a rule.
   Cite the effective text and location. If independent statements disagree, cite both
   and report the conflict. Neither rank nor the latest writing date settles it.

See [contract §§3.2, 4.2 and 4.4](../../docs/CONTRACT.md) for the fields and pointer direction.

## Run from the repository root

```sh
cargo build --locked
python3 eval/current/run.py --binary target/debug/exograph
```

The Python standard library and a local Exograph binary suffice. The runner copies the
[synthetic root](root) to a temporary directory, syncs offline and queries MCP as
`person:alex > agent:reader`. It compares answers before and after deleting and
rebuilding the index. Pass another compatible binary with `--binary`.

[Cases](cases.json) specify citations as `vault/note:line` (one-based). `history` is
the unfiltered search order. `valid` gives each observation's interval, open-ended
when `to` is absent. `superseded_by` lists the expected replacements in the fixture.
Each date gives the expected `effective` citation or
both sides of a `conflict`. Dated search should find those same locations unless
`dated` says otherwise. The runner checks the text, line ID and checksum against the
cited file and compares the locations and pointers returned by search and read.

| Query | What the comparison tests |
| --- | --- |
| rota | The old day ranks first even on the change date. |
| pager | Neither replacement says “pager”. Follow two pointers to reach the control room. |
| drill | A change announced in March takes effect the following January. |
| briefing | Two different start times are valid together. Neither replaces the other. |

The score counts exact citation sets per date for the first unfiltered hit, all dated
hits and traversal from all unfiltered hits. These are retrieval checks on single-topic
queries. Only the briefing has simultaneous answers, deliberately incompatible.
