# Check whether a second assistant can cite the same note

Open the local UI for your project and choose **Setup** (`g`, then `c`). Follow the
[one-assistant checklist](../../README.md#connect-just-one-assistant) for the first
client. You can stop there. The optional check uses a separate note and never
sends the personal test to the second client.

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
4. **Cancel check** discards the attempt and stops pending UI reads. It cannot
   stop an assistant, clear the clipboard or undo a write. The disposable note
   and its history remain in the shared vault. Use an isolated test project if
   you need to discard the entire history afterwards.

The UI reads the generated path again and compares the decision, recorded
writer chain, indexed write, vault, note, checksum and line ID. It compares the
reported reader chain with the second registration. A match covers this one
observation. Local identities and a pasted reply are not authenticated. A copied
citation or an identical clone can match. A mismatch can also mean a changed
note. Compare the actual root paths before concluding that a root is wrong.

`NO_ACCESS` means the reader reports that its status omitted the vault from a
complete list. `NOT_FOUND` can mean missing data or restricted access.
`UNKNOWN`, an incomplete read or an unready index leaves the check unresolved.
Do not broaden permissions or copy a private record to get a match.

## Repeat with synthetic clients

From the repository root with the UI dependencies and Playwright Chromium
installed, run the Setup tests and the two-root check. The latter starts a
local UI and stdio MCP processes in a temporary home. It puts different text
at the same vault and path in another root and checks both citations. It
does not test real applications or model behavior.

```sh
(cd ui && npm test -- src/setup && npm run build)
cargo build --locked --manifest-path rattle/rust/Cargo.toml -p exograph --features ui
EXOGRAPH_BIN="$PWD/rattle/rust/target/debug/exograph" \
  node --experimental-strip-types ui/src/setup/check-shared.mjs
```

Adjust `EXOGRAPH_BIN` if you set a custom Cargo target directory.
