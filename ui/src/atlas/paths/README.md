# Find a path in Atlas

1. In the Atlas overview, expand or select the vaults for both projects and any others you want to include in **Vaults you can read**. Select a vault with zero notes to load it because it cannot expand. Do this before choosing the starting note. Atlas loads listings on demand and can drop older ones when it runs out of room.
2. Select the starting note in the tree or on the map. To include what a decision's writer was served, select its observation line at **Now**. This can connect different vaults. The portable server currently resolves ordinary relations and citations within a vault, including between project folders.
3. In the note panel, choose **Find a path** and pick a **Destination** by title, vault and path. With a keyboard, press Enter on the button, Tab to the list and use the arrow keys to choose.
4. Read the numbered records in order. Each step describes the stored link and its direction relative to the previous record. Tab to a record and press Enter to inspect it at the same date. Back restores the Atlas filters. Reopen the finder to search again.

For the [fair in eval/impact](../../../../eval/impact/README.md), how is Tickets connected to Capacity? Tickets **mentions** Seating, which **cites** Capacity. Only Seating explicitly cites that source. Two notes that cite the same source also have a path, with the second citation followed backwards. Neither path establishes why anyone made a decision.

## What the result covers

- The finder uses the graph already on the map. It makes no requests to fill gaps. Note filters apply at both ends and throughout the path. Sources come from the shelves of loaded, unhidden vaults. On a past date the finder excludes notes with no valid lines and uses the server's dated citations. The portable server lists sources regardless of their age, so a newer source may still be offered. Relations are current pointers.
- A named relation such as `depends_on` is what the record says. A mention is a reference. Sharing a folder, position or repository adds no link. The graph has no line numbers for relations or `src` citations, so inspect the whole note to check the wording. Replacements, endorsements and code links are outside this search.
- **Served to writer** means a record was returned to the selected line's writing session. Even a search hit counts. This first step can lead to further relations or citations, without showing that the writer saw those later records. Only the evidence already loaded for that one line is included. The `links` tool has no date filter, so past views omit it.
- The search shows one shortest path in the part searched, up to six links. Equal routes use vault and path order. If two records share several links, the finder shows one per step, preferring a citation. Inspect the records for other relations. Atlas holds up to 2,000 notes. The finder takes at most 2,000 shelf sources and examines at most 12,000 graph edges, including discarded ones.
- A warning means listings or links may be missing, or a limit stopped the search. The starting vault gets the first share of the source and edge budgets. Load the relevant vaults, retry failed listings or narrow the view. A zero note count can hide sources until a listing arrives. Atlas draws no shelf for a vault containing only sources. A complete miss concerns only visible records and these link types. It says nothing about records outside your access.

Run `npm test -- src/atlas/paths` from `ui/` for the synthetic graph and keyboard tests.
