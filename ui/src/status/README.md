# Status checks

## Check server readiness before relying on another assistant

Open **Status** (`g`, then `t`) to review **Readiness for this connection** before
handing work to another assistant or trusting its answers.

Choose **Refresh** and check the caller under **You**. Follow the links on any
warning to see the counts or permissions behind it. Status uses the sign-in
session and a detailed `status` response to assess three tasks.

1. **Reading notes** checks `server.vaults`, `vault.notes`, `vault.skipped.unreadable`,
   `vault.skipped.oversize`, `vault.defects` and `vault.rejected_authors`. Fresh notes
   stay ready even when code repositories lag.
2. **Checking code pins** uses `totals.repos`, `totals.behind`,
   `totals.max_lag_seconds`, `repos[].indexed`, `repos[].lag_seconds`,
   `repos[].sync_error`, `repos[].skipped` (including binary files) and `vault.drifted`.
   Skip counts are per repository. Missing counts leave coverage unknown. A failed
   sync can raise the server’s maximum lag, so the summary uses individual refs
   to distinguish ordinary lag from a sync failure.
3. **Saving a shared decision** uses `server.write_vaults` (distinguishing writable
   `team/<name>` vaults, `org`-only write reach, personal/agent-only write reach,
   read-only team vaults and blind-write vaults), `vault.failed_commits` and
   `vault.rejected_authors`.

Each warning labels its category (**Missing observation**, **Stale data**,
**Identity conflict**, **Write reach**, **Access reach**, **Not configured** or **Integrity**), names the
underlying status field and links to a safe next check (the matching Status card,
**Review**, **Setup** or the phrase check below).

### Workflow and limitations

**Ready** means the relevant checks passed on the last response. **Ready with
caveats** means some results may be incomplete or stale. **Blocked** identifies
a missing tool, resource or permission. **Unconfirmed** means the evidence is
missing or inconsistent. Status performs no test write and checks no individual
pin. Read a specific anchor before citing it and confirm the intended audience
before saving. Commit failures only cover readable vaults. **Check two assistants**
in local Setup uses a disposable shared note and requires a separate, explicit test.

- **Check the connection.** Each result depends on the caller,
  credential or local flags, and vault reach of this browser session. A ready verdict
  here never proves that another assistant shares the same identity, delegation chain,
  root path, PATH/binary or write reach. Have the other assistant call `status` itself
  to inspect its own `server.chain`, `server.vaults` and `server.write_vaults`. For
  local connections, use **Setup** (`g`, then `c`, [Check two assistants](../setup/README.md)).
- **Local identities are self-reported.** In local mode (`identity_trust: local`),
  a matching version or local CLI check does not authenticate a remote or delegated
  caller.
- **Check for missing observations.** If either a
  manual or automatic `status` refresh fails, if live `status` conflicts with the
  cached sign-in identity or omits the chain or trust, or if the server truncates part of the response
  (`cut: true`), affected tasks show **Unconfirmed**.
  Zero visible notes (`vault.notes = 0`) is also flagged as a caveat because notes may
  still be indexing or live in vaults outside this connection’s read reach.
- **Preserve access boundaries.** Never broaden vault permissions, share credentials
  or copy private notes into `team/*` or `org` vaults to clear a warning. On a hosted
  server ask the vault owner to check skipped entries. On a local root, when
  inspecting skipped symlinks or unreadable entries, verify ownership and intended
  audience before copying anything into a shared vault. When `server.write_vaults[0]`
  is a personal vault, pass the intended shared vault explicitly when saving a shared
  decision.

## Check a paragraph missing from Search

1. In Inspector or the Atlas, find the note’s vault and its path inside that vault.
2. Open **Status** (`g`, then `t`). Under **Why is a paragraph missing from search?**,
   choose the vault, enter the exact path including `.md`, and paste a distinctive
   phrase from one line. Match the capitalization and spaces.
3. Choose **Check phrase**. Compare the line numbers with the original Markdown.
   After a recent edit, wait for the index to catch up and choose **Check phrase**
   again. **Refresh** updates status without repeating a phrase search. A change
   in readable vaults clears the form. A failed or truncated access check hides it
   until a complete response arrives. If the caller is missing but the server
   lists readable vaults, the form warns about attribution. Each read and search
   still checks access. Reload the page to update sign-in permissions.

After a complete search, Status reads the same path once more. Even hits that
agree with the first read can predate a save.
If the note changed during the check, choose **Check phrase** again after
saving. If Status could not verify the version, follow the message before
retrying. For an incomplete note, open it in Inspector. For a missing note,
check the path and your access. When both reads return the same checksum but
search returns a different version or unexpected hits, Status warns that the
index may be behind.

Try the [manual edits example](../../../eval/manual_edits/README.md). With
`marigold`, the source at `sources/stall.md` has text hits on lines 6, 10 and 11.
In `stall.md`, search finds observations 10 and 11. The paragraph on line 6 is
readable but has no hit of its own. With `Kiosk`, both titles match without a
line number. Only the source also has a text hit on line 2. In the ordinary note,
line 2 is title metadata. Metadata, headings, relations and fenced code can
contain the phrase without getting their own line hits.

Hand edits are unsupported. A pasted bullet can inherit an author without a
record of who pasted it. If you can verify a fact and have write access, use
**New observation** in Inspector with authentic evidence in the intended vault.
Keep private notes and their evidence private.

### Limits of the phrase check

- The check uses your current access. It sends a detailed `read`, then a
  case-sensitive, literal `search` scoped to notes at that path in that vault.
  A complete search triggers one more detailed `read` of that path.
  Search’s usual word matching, filters and historical dates do not apply.
  The form keeps the phrase in memory only. Editing a field clears the result.
- Paths containing `*` would expand the search and cannot be checked. Use
  single-line paths and phrases, without spaces at either end of the path.
  Each check uses at most two reads (up to 2,000 lines each) and one search
  page (up to 200 hits). The server’s byte limits also apply.
- An incomplete answer, a change between reads or missing access leaves the
  comparison unconfirmed. A missing note and one outside your access can look
  identical. Check the path, access and **Left out** counts. Those counts
  cover all readable vaults and cannot identify a particular file.
- A match or a complete negative result covers only the version served.
  Both tools can lag behind the file on disk. Equal checksums
  cannot reveal an edit undone between reads. This check cannot inspect disk,
  establish authorship, refresh the index or change a note.
