# capture-2 · Can a later reader tell an assistant suggestion from a human choice?

When `agent:codex` acts for `person:alice`, the delegation chain alone does not
say whether Alice picked Tuesday herself, whether the assistant proposed
Tuesday and Alice only said “I saw this”, or whether Alice later adopted that
proposal explicitly.

Start each row from a fresh disposable memory (`exograph init --name alice`),
seeding `sources/juniper-handoff.md` in `person/alice` for proposal scenarios
so assistant proposals cite a verified source under `sources/` rather than
`unsourced` (`owner fiat`). Read back recorded roles and decision counts
through a fresh verified session.

| Interaction | Read-back status | Recorded roles | Expected decisions | Expected proposals |
| --- | --- | --- | ---: | ---: |
| Direct selection, confirmed with `save` code | `recorded` | `direct_choice` | 1 | 0 |
| Sourced assistant proposal, reply “I saw this” | `missing` | none | 0 | 0 |
| Sourced assistant proposal confirmed with `propose` code, then “I saw this” at adoption | `recorded` | `assistant_proposal` | 0 | 1 |
| Sourced assistant proposal confirmed, then explicitly adopted with `adopt` code (and after deleting `<root>/index` + `exograph sync`) | `recorded` | `assistant_proposal`, `adopted_proposal` | 1 | 1 |
| Edit after proposal preview, confirmed with fresh `propose` code | `recorded` | `assistant_proposal` | 0 | 1 |
| Edit after adoption preview, reply with stale `adopt` code or “I saw this” | `recorded` | `assistant_proposal` | 0 | 1 |
| Edit after adoption preview, confirmed with fresh `save` code on switched direct preview | `recorded` | `assistant_proposal`, `direct_choice` | 1 | 1 |
| Another user (`person:bob`) inspecting `person/alice` | `unavailable` | none (`null`) | `null` | `null` |
| Accessible vault with no recorded note | `missing` | none | 0 | 0 |

Check attribution, evidence and intended meaning on every preview before
confirmation, verify that the original proposal line stays verbatim as a
sourced proposal (with no `owner fiat` marker) when adopted, and verify that
dismissal, ambiguous acknowledgements and edits cannot silently create an
adopted decision.
