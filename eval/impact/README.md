# Which decisions might need another look?

Suppose the fair hall seats **40 people instead of 80**. Start with the original
`org/sources/capacity.md`. The seating decision cites it. The ticket decision
mentions Seating, so a reviewer looking only at direct citations would miss Tickets.

| Decision in `org` | Incoming explicit links | Incoming served evidence |
| --- | --- | --- |
| `seats.md` | 1 hop, cites Capacity | 1 hop, search for “hall” |
| `tickets.md` | 2 hops, mentions Seating | No path |
| `lunch.md` | No path, cites Plan | 1 hop, search for “fair” returned both Capacity and Plan |
| `order.md` | No path, cites Plan | 2 hops, search for “lentil” returned Lunch |
| `badges.md` | No path, mentions Lunch | No path, search for “Sell one” returned Tickets |

Badges tests whether the walk switches kinds. The runner checks the link
from Badges to Lunch and the served location from Badges to Tickets in both
directions. Reaching Badges from Capacity would require switching kinds in
either case, so neither walk should include it.

Seating also mentions Tickets. That closes a cycle at hop 3 without adding a
decision. A second **Capacity** at the same path in `person/alex` concerns a
garage. Only that vault's parking decision should appear in either walk from
the garage. Both vaults are readable.

## Run offline

From the repository root, with Python 3 and no model or key required, run

```sh
cargo build --manifest-path rattle/rust/Cargo.toml --locked -p exograph
python3 eval/impact/run.py
```

Use `--binary PATH` for another build. The runner creates a temporary root,
uses a fresh MCP session for each decision and checks the search locations
and the read set returned by each write. Another session makes only read-only
`links` calls. The correction is hypothetical. Nothing is superseded or
automatically invalidated.

To check whether an editor still applies the old ticket limit after a real
correction, run the separate [first edit case](edit.md) with the same binary.

## Read the results

The runner calls `links` with the vault, note path, `direction: "in"` and one
kind at a time. These are separate questions at every hop.

- `kind: ["relation"]` follows explicit links. Only `src` denotes a citation in
  this case. A `mentions` link is a reference in the text.
- `kind: ["evidence"]` follows locations served to the writer's session before
  each write, including concise search hits. A location may also be cited.
  A second hop here links two different sessions. It does not show that the
  second session saw the original source.

Neither class establishes reliance or causation. Missing links leave use
unknown. A reviewer still needs to inspect the decisions. These distinctions
follow [the contract](../../docs/CONTRACT.md) §§3, 4.2 and 5.2 and the
[cited and served evaluation](https://github.com/bigthonk/exograph/issues/390).

The runner asks for **one edge per page**, keeping the other arguments fixed
when following a cursor. Depth 1 misses later hops even after the last page.
Depth 2 finds all decision IDs in both classes but still misses the edge
closing the cycle. A one-page budget at depth 5 leaves `more` true. Each
incomplete result prints the missing IDs and edges. At depth 5 with up to
eight pages, all paths in this fixture must appear. On an unknown graph,
exhausting the cursor only covers the requested depth.

[The expected paths](run.py) are fixed independently of the responses. The
runner derives checksums, spans and observation IDs from the written files
(the stamp date can change the IDs). It compares the exact edges, including
their direction, hop and relation name, with the expected paths and checks
outgoing links separately. Losing the edge that closes the cycle fails even
if every decision ID is present. A cut answer, unexpected path or missing
page also fails. The runner repeats the checks after deleting and rebuilding
the index. A successful run ends with `PASS`.
