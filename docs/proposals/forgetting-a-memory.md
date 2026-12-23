# What can “forget this” promise?

**Proposal for discussion · [#403](https://github.com/bigthonk/exograph/issues/403)**

**Today, a future assistant with access to the vault can still retrieve the
line, even after a correction and a full index rebuild.** Ask whether the
person wants to correct the record, keep it out of future answers, or erase
every copy. Only the first is available. Until the intent and the target are
clear, leave the record alone. Avoid repeating the text in the request.

## Three different requests

| Request | Who can ask and act | What to tell the requester |
| --- | --- | --- |
| **Correct an observation in a derived note** (available) | A reader can flag a mistake to a writer. A person or agent chain with write access to that vault can append a correction through MCP. Web review writes require a person acting directly. | After a successful write, “I appended a correction. Readers can still see both lines.” |
| **Suppress from normal recall** (proposed) | A reader could request this for a specific observation. Since it would affect everyone reading the vault, require approval by the person responsible for that vault. An assistant could relay the request, never approve it. | “Exograph cannot hide an individual line from future answers today.” |
| **Delete irreversibly** (unsupported) | Anyone affected can raise a request with the data owner outside Exograph. Only the custodians of the respective stores can assess what they control. No caller, including the operator, has a v2 erase action. | “I cannot erase the record or certify that all copies are gone.” |

Approval for suppression would be a new human responsibility.
[Contract §7.3](../CONTRACT.md#73-who-reaches-what) has no roles within a vault.
For corrections, check `server.write_vaults` in the caller's `status` response.
An owner who can read an agent's vault through ownership alone cannot write
there. Changing access can limit future reads of a whole vault. It leaves
the contents intact, and local callers can choose their own identity
([Guide](../GUIDE.md#teams-and-access-by-hand)).

## A correction that leaves the evidence intact

Suppose Alice recorded “Kestrel meets in Juniper” in the derived note
`meetings/kestrel.md` in `team/platform`, titled *Kestrel*. She decides to
move the meeting to Maple.

1. Alice reads that note with `read` at `detailed` verbosity and checks the
   observation, its `loc.line_id` and the note's `loc.checksum`.
2. With write access, she calls `note_append` on the same vault and path with
   that `expected_checksum`. She adds one `supersedes` observation with text
   `Kestrel meets in Maple [[Kestrel#^<line_id>]]`, substituting the returned
   id. She uses `provenance: "stated"` and `unsourced: "owner decision at planning"`
   for her own decision. No original bytes change.
3. After indexing, an assistant with the same read access searches notes for
   `Juniper`. The old hit has `superseded_by`. A full `read` still shows both
   lines and identifies the replacement under `superseded`. Rebuilding from
   the same files gives the same result. The assistant can answer “Maple”
   for the current room and still explain the change.

Only observations in derived notes can be targets of [supersession](../CONTRACT.md#44-line-ids-and-pointers).
For titles, frontmatter, prose, relations or [immutable source files](../CONTRACT.md#41-notes),
a writer can add a new observation in a derived note, but the original text
will carry no replacement marker. An end date limits when a statement holds.
It does not hide the text.

## Where the original survives

Irreversible deletion would mean nobody could recover the line from any
of these places, even by restoring an old copy. A search returning zero
hits cannot establish that.

| Place | After correction and an index rebuild |
| --- | --- |
| Vault files | The Markdown still contains the original. An interrupted write can also leave a temporary copy beside the note, excluded from hosted commits. Copies in other notes, quotations and immutable `sources/` inputs remain independently readable within their own vaults. |
| Write logs and authors | For a tool write, `.exograph/writes/` keeps the exact appended lines, checksums and author reference. Author records persist. The `served` read-set records locations, with some references logged in the other vault under §7.5. Even an abandoned write can leave text in the log. Rebuilding ignores abandoned entries and never replays them into notes. |
| Vault Git history | The server creates a repository per vault. [Local mode](../ARCHITECTURE.md#local-and-hosted) leaves commits to the user. Hosted mode periodically commits writes, skipping vaults without their own `.git`. Older committed versions of notes and logs remain in history and may also exist in clones. Rebuilding reads the working files, without rewinding Git. |
| Derived indexes and activity | The catalog reconstructs search terms, observations, links and write attribution from the vault. An index-only exclusion would vanish. The separate, bounded [live event log](../decisions/2026-12-21-live-activity-events.md) can contain query fragments and locations. Lost live events are not reconstructed. |
| Repository mirrors | `mirrors/` holds fetched Git objects for configured repositories. Appending a note does not copy it there. The same information in code, commits or diffs can be indexed again and found by any caller of the root, even without vault access. |
| Prior recipients | A client, assistant or person may already hold answers in context, transcripts, exports or other notes. Exograph cannot recall those copies or make a model unlearn them. |
| Backups | Snapshots can preserve any of these files. Restoring an older vault can bring back the original without its correction. Exograph cannot attest to backup expiry or prevent a later restore. |

See the [contract](../CONTRACT.md) §§0, 2.2, 5.2, 7.2, 7.5 and 7.7 and
the [v2 freeze, D11](../decisions/2026-12-05-contract-v2-frozen.md).

## What suppression would have to prove

For Kestrel, can a new assistant with vault access still retrieve the
original observation by searching for the old room **or by reading the
whole note**? Today it can. After an approved suppression, every ordinary
Exograph read would have to omit that observation, before and after a
rebuild. This includes search hits, direct line reads, linked excerpts and
web views such as review and activity. Lowering its rank or clearing an
inbox item would fail this test.

Scope the request to a vault, note path and line id. Confirm the matches
first because identical lines in a note share an id. Titles, source files
and other text outside the targeted observation remain readable.

The proposed approver is the person for a personal vault, a designated
human member for a team or organisation vault, and the agent's owner for
an agent vault (the designated member if a team owns it). Without an
authorised approver the request stays pending. The server would need
separate authority to append a verified approval without copying the text
or granting the approver general write access to the agent's vault.
A local `--as` flag alone cannot prove that a person approved the request.

Every rebuild would have to honour the record. Withhold the entire vault
from ordinary reads if approval records cannot be checked. Older servers
that ignore them must be kept off that root, and a restore predating
approval needs reconciliation before serving reads. Raw files, history
and independent copies remain recoverable.

This would change the promise of verbatim `read`. Before implementation,
capture a failing evaluation and record a contract decision on who can
approve for each vault, how the server verifies and records approval,
and how reads report withheld content. This proposal changes no tools or
storage rules.
