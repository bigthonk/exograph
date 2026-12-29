# Take chosen decisions from your own memory into a hosted one

You kept engineering decisions in a private Exograph, and now a team shares a hosted one.
This carries over the lines you name, one by one or a note at a time, and nothing else. You
first see the exact lines, and which of them need a look. With `--bind`, approve the
**private record digest** and keep the local memory available so apply can check for
corrections. To transfer a [snapshot without that check](#applying-a-snapshot-without-the-private-memory),
omit `--bind` and approve the **manifest digest**.

**This is a local prototype** on invented data. It copies: your own notes are only read, and
stay as they are.

## See it work

From the root of a checkout, with Rust, Git and Python 3.11 or later:

```sh
cargo build --release --locked --manifest-path rattle/rust/Cargo.toml -p exograph
python3 examples/hosted-seed/demo.py
```

The demo makes an [invented private memory](fixture/home) and a hosted one in a temporary
folder. It plans with `--bind` and keeps the private memory available for the whole run.
It checks the destination, applies twice with the same **private record digest**, verifies
all six lines as a teammate using the **manifest digest**, then restores the hosted vault
from a copy. The second apply writes nothing. A successful run
ends with `PASS`. It needs no account and no network beyond this machine.

## 1. Choose

Write down what may go. Whatever this file does not name stays out.

```toml
version = 1

[from]
vault = "person/alex"

[to]
organisation = "acme"
vault = "team/engineering"
repos = ["github.com/acme/queue"]       # code the team may hear of

[[source]]                              # a source that a line may cite there
from = "sources/meetings/queue-review.md"
to = "sources/meetings/queue-review.md"

[[note]]                                # a whole note: every line that nothing replaces
from = "projects/storage.md"
to = "decisions/storage.md"
title = "Parked jobs"

[[note]]                                # or only some lines of one
from = "projects/queue.md"
to = "decisions/queue.md"
title = "Release queue"

[[note.line]]
id = "646977ca402b"
category = "decision"
```

You give each note its path and title in the shared vault, so neither of yours crosses by
itself. A detailed `read` gives the ids of lines, and so does planning a whole note. Only
observation lines are carried: never a note's other text or its relations, and never the text
of a source. A chat or a transcript cannot be chosen, nor named as a source.

## 2. Plan

```sh
python3 examples/hosted-seed/plan.py --root <your root> --as person:<you> selection.toml
```

This is a dry run. It prints each line as the hosted vault would hold it, under `GOES`, and
under `HELD` those that need a look, with the reason:

| Finding | Why a line is held back | Accept it? |
|---|---|---|
| `credential` | It holds what looks like a password, key or token. The words are not printed | never |
| `code` | It names code outside `repos` | never |
| `replaced` | A later line replaces it | never |
| `category` | It corrects or endorses another line, which has another id there, or the server takes no such category | give the line a `category` |
| `form` | It cannot be written again exactly: no date, no provenance tag, a cut commit id, over 2000 characters, a place in a source that the server does not take | never |
| `maybe-credential` | It has a long random word, or says "the password is" | yes |
| `path` | It names a home or system folder, a file such as `.env`, a folder such as `hr/`, or a mail address | yes |
| `uncited` | It cites a source that no `[[source]]` allows | yes, without the citation |
| `broken` | It cites a source that is not there, or code that changed, is gone or is not mirrored here | yes: a citation is left out, code stays named |
| `reference` | It leans on what the team will not have: a link to a note that does not go, a web address, "as discussed", or the name of another note of yours | yes, without the link |
| `disputed` | Another line objects to it | yes |
| `hidden` | It holds a character that a terminal does not show | yes |

To accept, name the line and write `accept = ["path"]` under its id. For a finding that cannot
be accepted, leave the line out and write a new one in the shared vault.

`--out manifest.json` writes the lines that go into a new file that only you can read. While
lines are held back it writes nothing, unless `--skip-held` leaves them out. `--for` names the
person an agent reads for, and `--binary` another build.

**These checks are lists of patterns. They help you look, and do not replace it.** Read every
line under `GOES`.

### What the manifest gives away

The [manifest](fixture/manifest.json) holds the lines under `GOES`, where they go, who first
wrote them and when. It has no path, id, checksum or count from your memory, and does not say
that anything was held back. It is the same whatever the rest of your memory holds, with one
exception: that rest can hold back a line you chose, by objecting to it, by replacing it, or by
having a name that the line uses.

What `plan.py` prints is for you alone. It quotes your lines, and names what held one back.
In both modes the planner uses local `status` to limit its check for private names to the
caller's readable vaults. That check reads file names and the first 64 KiB of Markdown files
on disk. The selected observations and their review links come from `read` and `links`.

## 3. Approve and apply with a fresh local check

After settling the selection, make two new files on the machine with the private memory.
Keep them outside the vaults.

```sh
python3 examples/hosted-seed/plan.py --root <your root> --as person:<you> selection.toml \
  --out manifest.json --bind private.json
```

The **manifest** is the same file as before. The team can review it and confirm its digest.
**Keep the record and its digest private.** The record includes selected paths, line ids,
findings and hashes that could test guesses about private material. Its digest covers the
manifest digest too. Both files are created with owner-only permissions.

Make a copy on the server's host first, as in [Undo](#undo). From the local machine, check
the record and look at the destination without writing.

```sh
python3 examples/hosted-seed/apply.py manifest.json --url https://memory.example.org/mcp \
  --token env:SEED_TOKEN --bind private.json --selection selection.toml \
  --root <your root> --as person:<you>
```

It says who the lines will be from and how many are new. After reviewing the plan and
confirming approval of that manifest, give the **private record digest** back locally.
Use the same `--for` and `--binary` as when planning if you gave them.

```sh
python3 examples/hosted-seed/apply.py manifest.json --url https://memory.example.org/mcp \
  --token env:SEED_TOKEN --bind private.json --selection selection.toml \
  --root <your root> --as person:<you> --approve sha256:<record digest>
```

Each run starts a fresh local session **before contacting the host**. It repeats the plan,
checks the root, caller, readable vaults and exact selection file, and follows linked
replacements, objections and endorsements in both directions, including reviews in other
notes. Even a second objection to a line you accepted as disputed changes the record.
An unrelated edit that changes none of these or the plan can pass.

If the check stops, look at the first difference it names locally. For example,
`projects/queue.md line 86e6638ededa: linked reviews changed` means to inspect that line's
`read` and `links`. No correction is substituted automatically. Plan to **new files** and
review and approve again, even if the manifest digest stayed the same. Missing or
inaccessible evidence or an incomplete answer cannot establish that there are no corrections.
Local `status` counts skipped files across **all vaults the caller can read**. Even one
skipped file in another readable vault stops the check. Restore access and retry.

**After an interruption**, use the identical bound command. It rechecks even the lines
already written. If the check fails, earlier batches stay on the host and the last attempted
write may have landed. Inspect those notes before approving a new plan. A changed line
gets another import key and can land alongside the old one. Use [Undo](#undo) or explicitly
supersede the old hosted line as appropriate.

### Applying a snapshot without the private memory

The original workflow still works. Omit `--bind` at planning, give apply only the manifest,
`--url` and `--token`, then add `--approve sha256:<manifest digest>` to write.
This checks **no local evidence**. Use it only when deliberately transferring a snapshot.
The host cannot enforce which workflow you used.

### What both workflows check

- **It writes only the manifest that was approved.** One that was edited is refused; plan again.
  The digest says what was approved, and not by whom: anybody who has the file can compute it.
- **The importer is the author.** Every line is stamped with the identity of the credential, as
  any line is. Who wrote it first is said in its text:

  ```text
  - [decision] A failed job is tried three times, then parked (imported 32c13850e27a, written by person:alex on 2026-11-12, by its stamp alone) #stated (by:dana@eb3fb517 2026-12-25) src:[[sources/meetings/queue-review-2026-11-12.md]] @m5 (2026-11-12)
  ```

  "By its stamp alone" means that your memory has no author record for that line. The line keeps
  its own date and its `#stated`, `#inferred` or `#hunch`.
- **A source has to be there already.** The server refuses a citation that leads nowhere, and
  nobody can write under `sources/` through it. Whoever runs the server puts the file into the
  vault. This does not compare it with yours.
- **Running it again is safe.** Each write of up to 50 lines lands whole or not at all, and a line
  that is there is not written again. If a run stops part way, or the answer to a write is lost,
  give the same command again. Two runs at once write each line once.
- **It checks everything before the first write:** the organisation, the vault, every source,
  every title, and every line that is there already. If somebody changed an imported line, it stops.

`--token` takes `env:NAME` or `file:PATH`, never the token. `--url` is https, or http on this
machine. `--ca-file` names other authorities to trust, and `--timeout` the seconds for one request.
The exit status is 0 when all is written, 1 when it stopped, and 2 when the input could not be used.

## 4. Check what a teammate can read (optional)

After either kind of apply, run a separate check with the receiver's credential.
Use the **Digest of the manifest** printed by the approved plan, even if you
approved the private record for the write. Keep that record and its digest private.
Run this where you can hold the manifest and are authorised to use this credential.
The manifest itself contains the selected words. Do not give it to someone to
find out whether they should see them.

```sh
python3 examples/hosted-seed/verify.py manifest.json --digest "$MANIFEST_DIGEST" \
  --url https://memory.example.org/mcp --token env:RECEIVER_TOKEN \
  --importer person:dana --receiver agent:builder-one
```

Use the importer shown by apply and the intended receiver's full identity.
Quote delegated chains such as `'person:dana > agent:builder-one'`. The final
actors must differ. The check opens a fresh session using only the receiver's
token, confirms the organisation, credential chain and readable vault in
`status`, and uses only `read` and `links` after that. It needs no private
memory or write access. The connection options work as for apply.

Each row names the note and line by position in the manifest, counting from
one. For example, `2.1 changed (superseded)` means a correction replaced the
first selected line of the second note. The report omits paths, keys, text,
credentials and server messages. It reveals the shape of the selection and
the results, so keep it with the manifest.

- **retained** means a single matching observation with the expected importer
  and exact approved wording, attribution, dates, tags and citations. Cited
  sources and linked notes must resolve and open at the linked revision.
  Pinned code must open without reported drift.
- **changed** means a conflicting or duplicate import marker, a visible
  replacement or objection, or code reported changed or gone.
- **unverified** means there is no proof either way. A missing marker,
  different writer, inaccessible vault, unresolved dependency, incomplete
  answer or failed request cannot establish a match. Even one skipped file
  in any readable vault could hide a correction.

Exit 0 means every entry was retained, 1 means at least one changed or
remains unverified, and 2 means unusable input. A failed check says nothing
about whether a write landed. Inspect changes or restore access and
[retry **verify only**](#check-again-after-a-repair). It never sends a line
or changes permissions.

This checks the selected observations, not whole notes or whether a decision
is in force today. A link checks reachability. Selected lines in a linked
note get their own rows. The manifest has no source bytes or source checksums,
so the check cannot compare documents or confirm a passage supports the claim.
It opens the first line of each dependency to check access. It sees only
resolved reviews available to that identity, with no lock across requests.
An absent or hidden review and a change after the check can go unnoticed.

### Check again after a repair

A row stays `unverified` while the receiver cannot open the line or something
it depends on. Whoever runs the host repairs that, for example by putting a
source back, correcting a file's mode or adding the receiver to the team. To
see what a repair changed, and what else changed meanwhile, give every check
of this import the same new file as `--receipt`, from the first check on.

```sh
python3 examples/hosted-seed/verify.py manifest.json --digest "$MANIFEST_DIGEST" \
  --url https://memory.example.org/mcp --token env:RECEIVER_TOKEN \
  --importer person:dana --receiver agent:builder-one --receipt receipt.json
```

The first check writes the receipt as a file that only you can read, and
says that there was none to compare with. Each later check reads **every row
again**, exactly as it would without a receipt. It then says how each result
differs from the receipt and replaces the file.
Here the host got one cited source back while somebody replaced the first line:

```text
1.1 changed (superseded), regressed
1.2 retained, newly accessible
1.3 unverified (citation), still missing
1.4 retained
2 retained, 1 changed, 1 unverified
Since the receipt: 1 newly accessible, 1 still missing, 1 regressed
Receipt replaced.
```

| After a result | When |
|---|---|
| `regressed` | An earlier check with this receipt retained the row, the last one or any before it, and this one finds it changed or unverified |
| `retained again` | The row is retained after a regression |
| `newly accessible` | No check retained the row, the last one found it unverified, and this one finds it retained |
| `was unverified` | No check retained the row, the last one found it unverified, and this one finds it changed |
| `still missing` | No check retained the row, and the last one and this one both find it unverified |
| `was changed` | No check retained the row, the last one found it changed, and this one finds it retained or unverified |
| nothing | The row is retained as in the last check, or changed as in the last check and was never retained, or there was no receipt yet |

- **The receipt never supplies a result.** A row is retained only when this
  check, with this credential, was shown all of it. Whatever this check
  could not read is `unverified`, and `regressed` if the row was retained
  before. That is every row when no session opens as the receiver, as with a
  refused credential, a failed connection or another identity's credential.
  When a later request fails or one source is gone, it is the rows that
  needed it. A fresh denial is incomplete evidence, however often the row
  passed.
- **Read the result before the comparison.** `unverified` means that there
  is no proof either way, most often because data is missing, and `changed`
  is a negative result. `regressed` can stand after either. Only a retained
  row is called `newly accessible`. A replacement is found before the sources
  of a line are opened, so `changed (superseded), was unverified` says
  nothing about whether access was repaired.
- **It belongs to one check.** The receipt is for one manifest digest, one
  service address, one receiver's chain and one importer's. The manifest
  names the organisation and the vault. A check for anything else is refused
  with exit 2 before the host is contacted, and the file stays as it is. After
  planning again, or for another teammate, start another receipt in a new file.
- **It holds no content.** The receipt keeps the manifest digest, a digest
  of the service address in place of the URL, and the two chains. For each
  row it keeps two facts: the last result as one of the three words, and
  whether the row was ever retained. It has no text, path, key, line id,
  checksum of a note or source, reason, date, credential or server message.
  Like the report, it shows the shape of the selection and the results, so
  keep it private with the manifest. A receipt that others can read is
  refused until you `chmod 600` it.

With a receipt, exit 1 also means that the receipt could not be saved. The
results printed above that message still stand.

A receipt has these limits:

- `regressed` is said in every check until the row is retained again. When
  the team accepts a correction, start another receipt.
- It compares rows, not references. If one dependency of a row is repaired
  while another fails, the row is `still missing`.
- It cannot notice more than the check does. A source replaced under the
  same name passes both times, because keeping a checksum of a document would
  let a holder of the receipt test a guess at it.
- The file is not signed. Whoever can write it can change what the next check
  is compared with, though never a result.
- Use it for one check at a time. A check looks at the file again just
  before replacing it, and leaves it alone if it changed. That look is not a
  lock: of two checks that end in the same instant, one result can be lost.
- The service is known by its `--url`. The same service at another address
  needs another receipt.

## Undo

The server never deletes a line, and it commits each vault to git. So make the copy before you
apply, with the server stopped:

```sh
cp -a shared shared.before
```

To go back, stop the server again, put that one vault back and remove the index, which the
server builds anew:

```sh
mv shared/vaults/team/engineering shared.undone
cp -a shared.before/vaults/team/engineering shared/vaults/team/engineering
rm -rf shared/index
```

**This also takes back what others wrote to that vault since the copy.** They are in
`shared.undone`, and so is the import, until you delete it. The other vaults keep theirs.

Without access to the host, add a `supersedes` line that points at the imported one. It is then
marked as replaced, and stays readable. An import that must not be readable needs the copy. What
teammates or their agents have read by then cannot be taken back.

## Limits

- Exograph's own server reads your root, so its `index/` is brought up to date, and the
  repositories in your config are fetched as in any session. The notes are not touched.
- A chat is known by its folder, such as `chats/` or `transcripts/`, or by the `type` in its
  frontmatter. Under another name it is not noticed.
- The local check sees only resolved review links visible to the caller. An unlinked
  correction in prose or a pointer that never resolved can go unnoticed. Cited source
  documents are checked for availability as in planning. Their contents are not compared.
- There is no lock across the two memories. Keep the source still from the start of the
  check through the last write. A correction during that interval may only surface on retry.
- Names of people in a line are not looked for.

## Checks

```sh
python3 examples/hosted-seed/test_hosted_seed.py
```

These run against the portable build, on temporary roots with invented notes. They compare every
byte and time of the private vaults before and after, change what was left out and expect the same
manifest, look for private words and hashes in the manifest and in all files of the hosted root,
its git objects included, and lose a write before and after it lands. They also
check the same import as a teammate and an outsider before and after a hosted
correction, and repeat the check after rebuilding the index. With a receipt they
check again after a repair and a replacement, and after access is granted, taken
away and granted again. They count the writes that reach the host and look for
hosted words in the receipt. CI does not run them.
