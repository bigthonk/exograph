# Issue 565

Explore indexed repositories in Atlas even when no notes link to the code. Opened by bigthonk on 2026-12-24.
https://github.com/bigthonk/exograph/issues/565, copied on 2026-12-24.

## User outcome

I just indexed a repository. I want to open Atlas, find the repository by name, and explore its code immediately, even if nobody has written a note or created a code anchor.

Related to #564. That issue covers how search focuses the map. This issue makes code available to browse and search independently of notes. Both should work together when a query matches code alone.

## Why the repository can disappear

The graph overview derives repository markers from the code anchors of readable notes. Atlas draws those markers as hexagons outside the vault islands. A successfully indexed repository with zero anchors can therefore be absent at every zoom level. See `src/mcp/api/graph.rs` (reefs), `rattle/rust/crates/exo_tools/src/graph.rs` and `ui/src/atlas/model.ts`.

## Proposed experience

- Show a clearly labeled **Repositories** entry in Atlas alongside vaults. List repositories the user can browse from the code index, independent of note counts. Give each a named, selectable map target.
- Selecting a repository fits its top-level structure to the canvas. Drill into directories, files and indexed symbols on demand. Keep a breadcrumb and restore the prior map position on Back. Avoid drawing the entire symbol index at once.
- Selecting a symbol shows its definition location and available references. Distinguish code structure and references from note anchors. Show linked notes and evidence when available. “No linked notes yet” belongs in the details panel and should never replace the code view.
- Let a path or symbol search open the matching code in context under #564, even when there are no note hits.

## Acceptance

- [ ] Start with a synthetic indexed repository containing nested directories, a file and a known symbol, with zero notes. From Atlas alone, find the repository by name, reach the symbol and inspect its definition without creating content or knowing a shortcut.
- [ ] Repeat with a dense vault of unrelated notes and zero anchors. The same repository remains easy to find. Searching for the symbol focuses its code context and excludes unrelated notes.
- [ ] Add a readable anchor to the symbol. Its note appears in context without duplicating the repository. Removing the last anchor leaves the code navigable.
- [ ] Enforce repository and vault access independently. Test that hidden repositories, paths, notes and counts do not leak through browsing, search or direct links.
- [ ] Verify keyboard navigation, Back and a large repository with bounded initial loading. Distinguish an empty index, loading failure and a repository with no linked notes.
- [ ] Include an end-to-end test and screenshots of the zero-anchor overview and symbol view using the same fixture.

