# Take chosen decisions from your own memory into a hosted one

You kept engineering decisions in a private Exograph, and now a team shares a hosted one.
This carries over the lines you name, one by one or a note at a time, and nothing else. You
first see the exact lines, and which of them need a look. Nothing is sent until somebody
approves the manifest by its digest.

**This is a local prototype** on invented data. It copies: your own notes are only read, and
stay as they are.

## See it work

From the root of a checkout, with Rust, Git and Python 3.11 or later:

```sh
cargo build --release --locked --manifest-path rattle/rust/Cargo.toml -p exograph
python3 examples/hosted-seed/demo.py
```

It makes an [invented private memory](fixture/home) and an empty hosted one in a temporary
folder, plays every step below, and ends with `PASS`. It needs no account, and no network
beyond this machine.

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

## 3. Approve and apply

On the server's host, make a copy first: [Undo](#undo) needs it. Then look at the hosted side,
which writes nothing either:

```sh
python3 examples/hosted-seed/apply.py manifest.json --url https://memory.example.org/mcp \
  --token env:SEED_TOKEN
```

It says who the lines will be from, and how many are new. Whoever answers for the shared vault
reads the manifest, and gives its digest back:

```sh
python3 examples/hosted-seed/apply.py manifest.json --url https://memory.example.org/mcp \
  --token env:SEED_TOKEN --approve sha256:<digest>
```

- **It writes only the manifest that was approved.** One that was edited is refused; plan again.
  The digest says what was approved, and not by whom: anybody who has the file can compute it.
- **It never opens your memory.** The manifest is all it reads.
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
- The manifest is as old as the plan. If you corrected a line since, plan again and compare
  the digests.
- A changed line is another line. Planned and applied again, it is added beside the first.
- Names of people in a line are not looked for.

## Checks

```sh
python3 examples/hosted-seed/test_hosted_seed.py
```

These run against the portable build, on temporary roots with invented notes. They compare every
byte and time of the private vaults before and after, change what was left out and expect the same
manifest, look for private words and hashes in the manifest and in all files of the hosted root,
its git objects included, and lose a write before and after it lands. CI does not run them.
