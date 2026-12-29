# Setup checks for a second assistant

Open the UI for your project and choose **Setup** (`g`, then `c`). Follow the
[one-assistant checklist](../../README.md#connect-just-one-assistant) for a local
client. You can stop there. Both optional checks below are separate from your
personal test note.

## Check whether a second assistant can cite the same note

1. Choose **Check two assistants**, a shared vault and a different, already
   configured assistant. Compare both active registrations with the absolute
   root you opened and the person and agent shown for each client. Stop if you
   cannot confirm them. Only `org` and team vaults you can read and write qualify.
2. Check the audience. **Prepare shared marker** makes a prompt locally. In a
   new chat with the first assistant, approve the single test write only if
   everyone in the vault may see the note and its attribution. **Check shared
   marker** reads it back. Retry the check if indexing is still in progress.
3. Send only the **Read-only prompt** in a fresh conversation with the second
   assistant. Approve only `status` and the specified `read`. Paste its JSON reply
   (or the short error code) into **Second assistant’s reply** and choose
   **Check citation**. Never paste a transcript, credentials or a status dump.
4. A match completes the original check. To test whether the same reader can
   follow a change, choose **Confirm correction**. Only then does Setup make
   another prompt for the first assistant. In a fresh chat, approve one
   `note_append` with the displayed checksum and `supersedes` pointer to the
   disposable marker. If access is refused, choose **Write denied**. If the
   note changed, cancel. Never change the target or retry the write.
5. Choose **Check saved correction**. Retry this read if the index is behind.
   Give only the new **Read-only prompt** to the same second assistant in a
   fresh chat. Paste its JSON reply and choose **Check citation** again.
   The reply needs the replacement token in `marker`, the reader’s `chain`
   and the replacement’s full `loc`, including `lines`. A current token with
   the old citation fails. The original result stays visible either way.
6. **Cancel check** discards the attempt and stops pending UI reads. It cannot
   stop an assistant, clear the clipboard or undo a write. The disposable note
   and its history remain in the shared vault. Use an isolated test project if
   you need to discard the entire history afterwards.

The UI reads the generated path again and compares the decision, recorded
writer chain, indexed write, vault, note, checksum and line ID. It compares the
reported reader chain with the second registration. A match covers this one
observation. Local identities and a pasted reply are not authenticated. A copied
citation or an identical clone can match. A mismatch can also mean a changed
note. Compare the actual root paths before concluding that a root is wrong.
For a correction, Setup checks both the pointer back to the original and
its indexed `superseded_by` link to the new line. This tests one reply.
It cannot establish how the assistant caches answers or what it will say later.

`NO_ACCESS` means the reader reports that its status omitted the vault from a
complete list. `NOT_FOUND` can mean missing data or restricted access.
`UNKNOWN`, an incomplete read or an unready index leaves the check unresolved.
Do not broaden permissions or copy a private record to get a match.

## Compare two assistant identities

The shared-note marker checks whether two clients can see the same note, not
whether they accidentally share the same identity. Use **Compare two assistant
identities** to compare caller observations without writing any note.

- **Local UI**: open **Setup** and choose **Compare two assistant identities**
  at any step, including when investigating an uncertain or mismatched
  registration (`Different root, identity or unsure`).
- **Hosted server** (or a local caller without personal vault write access):
  open **Setup** and choose **Compare two assistant identities** directly. No
  local registration commands are shown on hosted servers.

1. Copy the **Identity check prompt** and send it in a fresh chat with each
   assistant. Approve only the read-only `status` call (`{"verbosity":"detailed"}`).
2. Paste each JSON reply into **First assistant’s identity report** and
   **Second assistant’s identity report**, or choose **Load observed writers** to
   pick from recorded assistant writes in vaults you can read on this server.
   A chosen recorded writer is shown read-only. To replace it, choose **Paste a
   reply for the first assistant instead** (or the second), which empties the
   field first. Never paste bearer tokens, credentials, or transcripts. A token
   spelled with JSON escapes (`\u005f` for `_`) is cleared like any other.
3. Choose **Compare identities** to distinguish:
   - **Same actor**: both observations end at the same actor (either an identical
     chain, as from a copied configuration or reused credential, or the same
     team-owned agent acting through different chains). Intentional shared setups
     are allowed; when both reports include complete write-author records, writes
     from both clients share the same actor attribution (when `status.author` is
     omitted, such as for a non-writing caller, the check establishes reported
     caller identity only).
   - **Shared owner with distinct agents**: distinct actors with the same
     recorded owner (for example, two agents owned by one person or one team).
   - **Shared principal with distinct agents and different owners**: distinct
     agents acting for the same delegated principal while owned by different
     teams.
   - **Independent principals**: distinct actors belonging to different
     principals and different recorded owners.
   - **Unverified caller report**: malformed text, pasted credential-like strings
     (cleared immediately without keeping or echoing them), implicit legacy
     authors, or contradictory fields within or across reports (such as
     mismatched `chain`, `actor`, `identity_trust`, `owners`, `kind`, `origin`,
     or `server.principal`).
   - **Missing identity evidence**: blank inputs, `UNKNOWN`/`NO_ACCESS`,
     truncated (`cut`) responses, missing `chain` or `identity_trust`, agent
     comparisons missing `author.owners` (where shared ownership cannot be ruled
     out), selecting the exact same server-observed writer entry for both sides,
     or selecting two separate historical entries that record the same writer
     identity (across vaults or trust modes). Missing data is never treated as a
     negative result.
4. **Cancel comparison** closes the panel and aborts any pending read of
   observed writers without affecting the personal test or shared-note check.

### Trust and limitations

- **Local trust (`local`)**: over local stdio (`exograph serve --root`), the
  server applies `--as` and `--for` from launch settings. It enforces vault reach
  for answers, but proves nothing about which application ran.
- **Credential-backed trust (`credential`)**: on a hosted server
  (`exograph serve --http`), the server authenticates the reported caller chain
  from a bearer credential checked on every request. The status observations
  show the authenticated chain and trust mode—not which credential ID was used,
  which app or person holds the token, or whether two clients share one token or
  hold separate credentials issued for the same chain.
- **Self-reported replies vs. server-observed writes**: pasted `status` replies
  are self-reported and cannot prove which app sent them or that both clients
  point to the same root. Historical write records establish recorded
  attribution at write time, not which live client applications produced them.
  In the local Setup checklist, combine with **Check two assistants** to test
  shared root visibility; on a hosted server, confirm both clients point to the
  same server URL and can read the same shared vault, and audit issued
  credentials with `exograph credential list` on the host alongside each client’s
  configuration (never paste tokens into Setup).
- **Access boundaries**: **Load observed writers** inspects only the latest page
  (up to 50 entries) of `GET /api/activity` within the signed-in caller’s
  readable vaults, skipping truncated, non-assistant, and implicit records. A
  writer is its chain: records of one chain count as one identity whatever
  owners they hold, and one chain, vault and trust mode gives one entry (the
  first record with an owner for every agent, or else the first record). An
  empty page—or a page where every inspected entry was skipped—means no eligible
  complete assistant writes appeared in that scanned window, not that two
  configurations are distinct; when `more` is set, older pages were not scanned.
  Refreshing rebuilds retained entries from the new page and clears stale
  server-observed selections that are no longer confirmed.

## Repeat with synthetic clients

From the repository root with the UI dependencies and Playwright Chromium
installed, run the Setup tests, the two-root check and the identity check.

The two-root check (`check-shared.mjs`) starts a local UI and stdio MCP
processes in a temporary home. It puts different text at the same vault and
path in another root, checks both citations and counts one write in the test
project before confirmation and two after correction. It also checks the new
token against both the old and new lines.

The identity check (`check-identity.mjs`) starts local UI, hosted HTTP and
stdio MCP processes in temporary homes with invented identities only.

Neither tests real applications or model behavior.

```sh
(cd ui && npm test -- src/setup && npm run build)
cargo build --locked --manifest-path rattle/rust/Cargo.toml -p exograph --features ui
EXOGRAPH_BIN="$PWD/rattle/rust/target/debug/exograph" \
  node --experimental-strip-types ui/src/setup/check-shared.mjs
EXOGRAPH_BIN="$PWD/rattle/rust/target/debug/exograph" \
  node --experimental-strip-types ui/src/setup/check-identity.mjs
```

Adjust `EXOGRAPH_BIN` if you set a custom Cargo target directory.
