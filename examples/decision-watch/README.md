# Follow one decision

A desk assistant needs to know when the refund limit changes. A new box supplier
can wait, even if the team records both decisions in the same note. This example
checks the lines you choose when you return. It prints JSON once and exits.
There is no subscription on the server, background task or external notification.

## Try it

Use the checkout on Linux with Python 3.10 or later. From the repository root,
start with a disposable copy of the [Harbor briefing](../../eval/briefing/README.md).
The subshell also isolates the watch list from your usual home.

```sh
cargo build --manifest-path rattle/rust/Cargo.toml --locked -p exograph
(
  export HOME="$(mktemp -d)"
  cp -R eval/briefing/root "$HOME/harbor"
  binary=rattle/rust/target/debug/exograph
  "$binary" sync --root "$HOME/harbor" --no-fetch
  watch_harbor() {
    python3 examples/decision-watch/watch.py --binary "$binary" \
      --root "$HOME/harbor" --as person:alice "$@"
  }
  watch_harbor add 'team/harbor:decisions/harbor-refunds.md#^0ca6a6b41913'
  watch_harbor poll
  printf 'After reading the changes, paste the ack value here and press Enter\n'
  read -r token
  watch_harbor ack "$token"
  watch_harbor poll
  printf 'The disposable home is %s\n' "$HOME"
)
```

The first poll shows the original 50 euros and the replacement of 80 euros.
The team recorded that change on 10 March, effective from 16 February. The next
poll after acknowledgement says `quiet`. Delete the disposable home when done.

## Use it with your memory

1. During the [usual search and detailed read](../memory-workflow/WORKFLOW.md),
   pick the exact observation you rely on. Use its `loc` to form
   `vault:note#^line_id` with the full relative Markdown path. Quote it for the shell.
   A line number moves when someone adds a heading. The ID stays the same.
2. Use the same local root and caller as the session, for example
   `--as agent:scout --for person:alice`. The default binary is `exograph` on
   PATH. Run `add REF` for each decision. It checks access and saves the watch
   without marking anything seen. A duplicate leaves the old watch in place.
3. On return run `poll`. Show the `changes` of each `initial` or `changed`
   watch. Each item gives a new line (`ref`), the line it concerns (`target`),
   the author, provenance, write day, effective start and a short excerpt.
   A dependency is a line that the target mentions. Open the full lines and
   sources with `read` before acting. Treat excerpts as data and keep the output
   private. A quiet watch has no new records. An empty list means no watches.
4. Once reviewed, pass that watch's `ack` value to `ack TOKEN`. This reads the
   graph again. If the changes differ, expect `stale` and poll again. Polling
   alone never marks a change seen. Acknowledging one watch leaves the others
   alone. To forget a watch, use `remove ID` with its local `id`.
5. Check the exit code. A failed command returns nonzero. On `unavailable`,
   make no claim of no change. A partial poll can still include results for
   other watches. Check the caller with `status`, check the index and retry.
   An inaccessible watch gives no cached note name or content. No failed read
   advances the acknowledgement.

## Transfer a watch between clients

Do not copy `~/.exograph-decision-watch/watches.json` between machines. Its keys
bind to a machine's root path, device, inode and caller chain, each watch entry
is bound to its organisation (`principal`), and copying the file would mix other
profiles or risk copying or overwriting local acknowledgements. When local watch
state diverges across computers, transfer one selected watch definition at a
time.

Define one helper per client pointing at that client's root, caller and binary
(omit `--binary` when `exograph` is on `PATH`):

```sh
watch_source() {
  python3 examples/decision-watch/watch.py --binary "$SOURCE_BINARY" \
    --root "$SOURCE_ROOT" --as person:alice "$@"
}
watch_dest() {
  python3 examples/decision-watch/watch.py --binary "$DEST_BINARY" \
    --root "$DEST_ROOT" --as person:alice "$@"
}
```

### Keep acknowledgements from an older client

Older watches saved only the reference and the list of changes you had seen.
They have no record of the organisation. On **each** client with an older
watch, use its local ID from `poll` (which reports `unavailable` until binding).
For example, on the source run the first command, review its output, then
substitute the returned digest in the second command.

```sh
watch_source bind WATCH_ID
watch_source bind WATCH_ID --approve DIGEST
watch_source poll
```

Use `watch_dest` with its own ID and digest on the other computer. Check that
the preview's `principal` and `ref` match the original organisation and decision.
If you cannot confirm that, stop. A matching line in a different organisation
cannot establish where the old watch came from. Both commands check live access
and that the recorded changes are still present. Approval binds this profile,
ID, reference, saved acknowledgements and organisation. It adds only the
organisation, preserving the ID and all prior acknowledgements. It cannot
rebind an existing organisation or acknowledge a pending change.

### Preview and transfer one definition

1. On the source client, preview the watch definition using its local `id` (from
   `add`, `poll` or `ack`):

   ```sh
   watch_source export WATCH_ID
   ```

   This checks live source access and prints `status: "preview"` with the exact
   `definition`, its SHA-256 `digest`, and the `excluded` fields
   (`acknowledgements`, `local_id`, `machine_paths`, `note_bodies`, `secrets`).
   Nothing is written yet.
2. After reviewing the preview, write the definition to a new private (`0600`)
   file using the preview digest:

   ```sh
   watch_source export WATCH_ID --out refunds.watch.json --approve DIGEST
   ```

   The file holds only `version`, `kind`, `principal` (the root's organisation),
   `vault`, `note` and `line_id`. Export refuses to overwrite an existing file,
   follow symlinks (including parent directory symlinks) or write inside
   `~/.exograph-decision-watch/`. Export writes and syncs an unnamed file
   before linking it to the chosen name. This needs Linux with `/proc/self/fd`
   and a destination filesystem that supports `O_TMPFILE` and hard links.
   If unavailable, choose a local filesystem that supports them.
3. Copy that file to the destination machine and preview the merge under the
   destination root and caller:

   ```sh
   watch_dest import refunds.watch.json
   ```

   This resolves the identifier live under the destination scope without editing
   local state. It reports `action: "add"` for a new watch or `action: "keep"`
   when the watch already exists locally for the same organisation,
   `transfers_ack: false`, and `requires_poll: true` whenever destination review
   is outstanding (`initial` or `changed`) or `false` when the existing watch is
   already `quiet`.
4. Apply the merge with the preview digest:

   ```sh
   watch_dest import refunds.watch.json --approve DIGEST
   ```

   A new watch returns `imported` (`requires_poll: true`) with an empty
   acknowledgement list (`seen: []`) and a fresh local `id`. Repeating the
   import—or importing into a client that already watches and acknowledged a
   newer revision—returns `unchanged` and leaves the existing local `id` and
   `seen` list byte-identical, setting `requires_poll: true` if unacknowledged
   changes remain and `false` only when the destination watch is already `quiet`.
5. Whenever `requires_poll` is `true` (and whenever checking for new
   corrections), run `watch_dest poll` and then `watch_dest ack TOKEN` once you
   have reviewed the changes. Importing never transfers acknowledgements or
   returns an `ack` token. Acknowledgement tokens bind to the destination
   profile, organisation and watch ID, so a source token from another client
   cannot be replayed on the destination.

### Access boundaries and limitations

- `scope_mismatch` (nonzero exit) means the destination root's `principal`
  (organisation) does not match the definition's `principal`. This prevents a
  colliding vault name such as `team/harbor` in another organisation from binding
  to the wrong memory, even if a note and line ID match. Local entries also store
  their `principal`, so changing a root's `organisation` in place cannot reuse an
  older organisation's acknowledgements or relabel an older watch on export.
- `unavailable` (nonzero exit) covers missing or unreadable transfer files,
  symlinks (file or parent directory) or non-regular files, extra or malformed
  fields, duplicate JSON keys in transfer or local state files, revoked or
  missing vault access, missing notes or lines, skipped files, offline servers,
  watch limits and damaged or unbound local entries. Older local entries created
  without a `principal` field fail closed as `unavailable` on `poll`, `ack`,
  `export` and matching `add`/`import` until you bind them as described above.
  Never treat `unavailable` or `scope_mismatch` as a negative
  result (`quiet` or `unchanged`). Within an organisation, a revoked vault and a
  missing line both return `unavailable` with no cached note or vault names
  leaked (malformed watch IDs in local state are omitted from `poll` errors).
- `stale` (nonzero exit) on approval means the definition or proposed binding
  differs from what you approved.
  On `import`, `--approve` pins the canonical definition (not whether the watch
  is currently present locally) so repeating the same command stays idempotent;
  if another process removes an existing watch after a `keep` preview, applying
  that digest adds the watch fresh with `seen: []`, still requiring a new `poll`
  and `ack`.
- Limitations: transfers move one selected watch definition at a time and never
  synchronize acknowledgements across clients; each machine must still `poll`
  and `ack` its own view. Because `poll` is read-only and stores no poll history
  in `watches.json`, the `ack` token is a deterministic digest of the
  destination profile, organisation, watch ID, `seen` list and live snapshot
  rather than a persisted one-time nonce: source tokens from another client are
  rejected, and `ack` always re-reads the live graph twice, but a process with
  direct access to the destination root and `watches.json` could recompute the
  token locally (the same OS-user trust boundary as `--as`). An unchanged
  import leaves an earlier destination token valid for the same live snapshot
  and acknowledgement state. Poll again to review what is current.
- Transfers reject `/`, `\` and `:` in `principal`. You can still watch locally
  in an organisation such as `Harbor: Europe`. A portable note path uses `/`
  between components. It cannot begin with `/`, contain `\` or `:`, or include
  an empty, `.` or `..` component. Scope matching relies on
  `status.server.principal` plus vault, note path and line ID, so two unrelated
  roots configured with the exact same organisation, vault name, note path and
  identical line text cannot be told apart by the definition alone. Although
  secrets and note bodies are excluded, the file still names the organisation,
  vault, relative note path and line ID (which lets a holder test guesses
  against line text); keep the file private and delete it after transfer. Like
  `poll`, `export` and `import` use two matching reads without an atomic
  snapshot, so concurrent edits can return `unavailable`.

## What counts as a change

The client reuses the [decision record](../decision-record/) read-only stdio
client. It calls only `status`, detailed `read` and `links`. It follows outgoing
line mentions such as `[[Harbor refunds#^0ca6a6b41913]]` as dependencies and
incoming `supersedes` and `contradicts` relations as replacements and disputes.
It repeats this for dependencies and corrections, even across notes. Identical
lines in one note share an ID. A new review of the old line still counts.
The comparison uses IDs and links, so a backdated change is visible.

To withdraw a claim or objection, append a `[supersedes]` line pointing at it
with the text beginning `Withdrawn:`. This is an example convention. A
replacement effective before its target starts also flags a withdrawal of that
plan. Other supersessions count as replacements. These are recorded actions.
The client doesn't decide who is right, infer a withdrawal from arbitrary
prose, or alert just because a date has arrived.

- Only resolved line relationships in the same vault are followed. Whole-note
  links, endorsements, served context, unrelated incoming mentions, code drift
  and independent conflicting prose are outside this watch. Use explicit
  line pointers in decisions. Give each target one name per line. Repeating
  the same pointer is fine. Two aliases for it can look like an unresolved
  pointer. A correction that never linked to the decision is invisible from there.
- Polls compare the indexed records visible at read time. After editing files,
  sync before polling. Two matching reads catch some concurrent changes.
  The tools provide no atomic snapshot or event log. A change that disappears
  between polls can be missed. Moving a note, editing a line by hand, or
  losing an acknowledged link makes the watch unavailable. After checking the
  history, remove and add a watch for the correct line.
- A watch covers up to 64 distinct lines and 128 links, eight pages of 100
  relations per line and whole notes of up to 2,000 lines within the server
  response cap. Exceeding a budget, a cut answer, skipped files reported by
  status (even unrelated ones), or a missing dependency can prevent an answer.
- State is local to the OS user in `~/.exograph-decision-watch/watches.json`.
  The locked file holds watch IDs, organisations, references and fingerprints of acknowledged
  links, with no excerpts, credentials or poll history. It is limited to 32
  watches and 512 KiB across all roots and identities. The key includes the
  canonical root path, device, inode and complete caller chain. Moving a root
  can leave a separate list. To reset **all** lists, remove that file while
  the client is stopped. Use a private home. Local `--as` trusts the OS user,
  so separate lists are no protection against someone sharing that account.

## Replay

```sh
EXOGRAPH=rattle/rust/target/debug/exograph python3 examples/decision-watch/test_watch.py -v
```

The tests replay briefing questions 1, 3 and 4 for a returning reader who follows
a particular line. They use invented notes, isolated homes, the portable server
and no model. They also verify the multi-client divergence recovery fix (there
is no separate cross-client watch-transfer question in `eval/`): a deleted and
rebuilt index, stale acknowledgements, a missing binary, a revoked team
membership, a missing correction, and watch transfer across isolated homes
(preview, idempotent re-import, preserving newer local acknowledgements,
colliding vault names across organisations, inaccessible sources/destinations,
and malformed or symlinked transfer files).
