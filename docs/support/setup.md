# Check one assistant before restarting it

For one local assistant acting for one person, compare the saved launch
command with a read-only `status` call. Don't rerun `init` (even `--no-clients`
can create a root), start a server, run `sync` or try a write as a test.
The call leaves configuration, clients, notes and indexed data alone.
SQLite can create `-wal` and `-shm` files when reading an existing index.

## 1. Find the launch command

Look for `exograph` in the client's active MCP settings. Check the executable
and arguments. For example, Codex acting for Alice over stdio would use
`serve --root … --as agent:codex --for person:alice`. If you kept the original
`init` output, compare the folder and person on its first line. The location
in parentheses after `registered` or `already has a server named exograph`
can help you find the settings.

- **Different roots or binaries?** Stop and decide which launch entry you meant
  to use. An explicit `--root` wins, then a nonempty `EXOGRAPH_ROOT`, then
  `~/exograph`. Resolve relative paths in the launcher's working directory.
  Your shell and the client can have different defaults. If you can't establish
  the client's root, label it unknown. `status` omits the path and two roots can
  have the same organisation and people.
- **No entry?** Check the selected client profile and the client's line in the
  earlier `init` report. `not installed`, `not found on this machine` and
  `not registered` mean that run didn't add it. `No client was registered.`
  can also follow `--no-clients`. An agent in the config alone proves nothing
  about registration. If the entry is missing, consult the
  [client setup instructions](../GUIDE.md#teams-and-access-by-hand).
- **Entry present?** `registered` describes that run. `already has a server
  named exograph, left as it is` can leave an older root or identity in place.
  Neither confirms the client loaded it. Compare the saved arguments before
  considering a restart.

## 2. Check the intended identity and destination

In a private terminal, set `exe` to the absolute path of the client's binary.
The two builds below use separate indexes, so the wrong one can make a
healthy repository look unindexed. Set `root` to the intended absolute folder
(use `$HOME` as shown for the default, since a quoted `~` stays literal).
Substitute your person and agent. This tests **the arguments you supply**.
It can't see a client's session.

The `jq` filter hides raw errors, names, paths, ref names, URLs and author
details. Keep the unfiltered JSON, logs, config, client settings, credentials
and note content out of support requests.

```sh
exe='/path/to/exograph'
root="$HOME/exograph"
person=alice
agent=codex
"$exe" call --root "$root" --as "agent:$agent" --for "person:$person" \
  status '{"verbosity":"detailed"}' 2>/dev/null |
jq --arg p "$person" --arg a "$agent" '
  if .error then
    if .error.message | contains("has no exograph.toml") then "missing config"
    elif .error.message | startswith("config: schema = 1 was withdrawn") then "old config"
    elif .error.message | startswith("config:") then "config error"
    else {error: .error.code} end
  elif .cut or .server.cut then "partial answer"
  else {
    schema: .server.schema, role: .server.role,
    chain_accepted: (.server.chain == ["person:"+$p, "agent:"+$a]),
    private_writable: (.server.write_vaults | index("person/"+$p) != null),
    repos: .totals.repos, behind: .totals.behind,
    refs: [.repos[] | {indexed: has("indexed"), failing: has("sync_error"),
                       lag_seconds, checked_at, different_head:
                         (if .remote and .indexed then .remote != .indexed else null end)}]
  } end'
```

| Result | What you know and what to check next |
| --- | --- |
| `"missing config"` | The binary couldn't find `exograph.toml` there. Check the folder and access to the file. For a genuinely new root, start with [first setup](../GUIDE.md#set-up-for-one-person). |
| `"old config"` | Configuration **schema 1** was withdrawn. Review the [conversion notes](../decisions/2026-12-11-schema-1-withdrawn.md) before making changes. A healthy `exograph.toml` uses **schema 2**. |
| `"config error"` | The root didn't open. Compare the file locally with the [schema 2 example](../GUIDE.md#teams-and-access-by-hand). Even `schema = 2` alone fails without an organisation. |
| `"schema": 1` on success | This is `server.schema`, the **index** schema. Leave the config at 2. |
| `refused`, `invalid_argument` or `"chain_accepted": false` | Check spelling, the order of the chain, the person under `[people]` and the agent's owner under `[agents]`. Confirm the delegation with the root owner. |
| `"private_writable": false` | Check the agent's `ceiling` and the intended vault with the owner. Don't fall back to a shared vault. |
| `not_indexed` | SQLite may be waiting for a damaged or incompatible catalog to be rebuilt. Confirm the binary, check its indexer's log and retry after the rebuild. Leave index files in place. |
| `"partial answer"` | Some fields are unavailable. Narrow the JSON argument to `{"verbosity":"detailed","repo":["<id>"]}` with one configured repository ID. The totals still cover all repositories. |
| Other error or no output | Treat missing information as unknown. Check that the executable and `jq` are available, check local config access and record only the error code. |

For `<id>` use the `id` in the repository's `[[repo]]` table. If omitted,
Exograph derives it from the URL. For example, `https://github.com/BurntSushi/memchr.git`
gives `github.com/BurntSushi/memchr`. If filtering returns `not_found`, check
the ID and selected root.

On a working test root, the original `server` fields included
`"chain": ["person:alice", "agent:codex"]`, `"identity_trust": "local"` and
`"write_vaults": ["person/alice", "org"]`. With both checks true, the default
destination for this chain is `person/alice` under `vaults/`. The directory
may first appear on a write. This checks permission under the configured
rules. It can't prove filesystem access or that a note was saved.

`server.principal` is the organisation. `server.vaults` lists readable vaults.
Only `server.write_vaults` lists write permissions, with the default first
when allowed. A call without an identity gives empty lists even on this
working root. Repeat with the client's chain. Zero note counts alone don't
establish that the vault is empty.

## 3. Check the indexer and freshness

**The one-shot call always says `reader`.** If the client already has a live
session, compare its own Exograph `status` result locally. If its chain or
write vaults differ, stop and recheck that profile's launch command.
`indexer` means that server holds the lease at that moment. A live `reader`
can still serve requests. Without a live result the client's actual identity
and role remain unknown.

An earlier `another exograph process is indexing this root` means a lease
was busy then. Leave the lock alone, let the holder work and repeat the
status check. A lock file's presence doesn't identify a holder or prove
it's still busy. The two builds tested here both reported `exograph 0.1.0`.
The 0.1.0 release installer and Homebrew tap used the repository root build, and so does
`cargo install exograph`. From 0.2.0, the release installer and the Homebrew tap install
the `rattle/rust` build.

| Build | Lease mentioned on refusal | Local Git repository |
| --- | --- | --- |
| Repository root (SQLite) | `index/lease.lock` | Uses system Git. Check that the source is an accessible full clone. |
| `rattle/rust` | `index/rattle-v1/sync.lock` | Can accept a path in `init` but fetches only over HTTP(S). A local path, `file://` or SSH source needs an existing mirror and won't refresh from that URL. Check for a supported remote with the owner. |

Read `repos` and `behind` as repository counts. Each row in `refs` describes
one tracked ref. Detailed status includes current refs too.

- **No repos** is normal for notes alone. If you expected code, check the
  selected root's `[[repo]]` entries.
- **`indexed: false`** means no indexed head was available. Check that each
  configured `refs` name exists in the repository, then check the source
  type above and the existing server's latest fetch or mirror error locally.
  One unindexed fixture had `behind: 1` even with `max_lag_seconds: 0` in the
  original totals.
- **`failing: true`** means the repository's last clone, fetch or remote check
  failed. The unfiltered answer gives the reason and the time the failures
  began in that entry's `sync_error`. Read it locally, check the address and
  the credentials Git uses, and let the indexer try again. It goes once an
  attempt works. Only the `rattle/rust` build and its native twin report it.
  With the repository root build `failing` is always false, so check the
  indexer's log there.
- **Indexed with null lag** means remote freshness is unknown. If an indexer
  can poll that source, check again after its next poll. Otherwise freshness
  may stay unknown. Zero lag reflects agreement at the last check only.
  Look at `checked_at` before relying on it.
- **Positive lag or a persistent backlog** warrants checking the running
  indexer's logs. `different_head: true` shows a recorded mismatch. A failed
  fetch or poll can also put a repository behind. A null comparison means
  one of the heads is unavailable.

## Before asking for help

Report only whether the saved launch entry matched the intended root and
chain, whether the private vault was writable by policy, whether registration
was present, the role from the client's live session (or **unknown**) and
the freshness category.
Mark anything you couldn't check **unknown**. The call can't discover which
process owns a lease, tell which settings a client loaded or verify a saved
note.

If the entry and permissions match but a client left open during setup
still lacks the tools or shows an old chain, the next step after diagnosis
is to restart just that client and compare its own `status` again.
