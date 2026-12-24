# Atlas walkthrough

Invented for this evaluation, from what docs/ui/DESIGN.md and the code said on 2026-12-23.

m1 A code repository the caller's notes anchor to is a reef off the coast, labelled with the repository id.
m2 buildWorld places the islands and the reefs. It depends only on the readable vaults, their counts and the reefs.
m3 The server sends reefs with the overview.
m4 PAGE_NOTES caps a page of a vault at 200 notes.
m5 The as-of day comes from scrub.ts.
m6 Search opens over the Atlas.
