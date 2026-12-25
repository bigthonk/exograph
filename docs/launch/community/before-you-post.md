# Before you post

Issues, comments and pull requests here are public. People who watch the repository get
them by email, and
[anyone can read the earlier versions](https://docs.github.com/en/communities/moderating-comments-and-conversations/tracking-changes-in-a-comment)
of a comment you edit. So take private things out before you post.

## Public or private?

| What you have | Where it goes |
| --- | --- |
| A confusing step, a missing feature, or a wrong answer you can show with invented notes | [Public feedback](feedback.md) |
| Someone can read, change or detect a vault they shouldn't. A write appears under another name. A revoked token still works. A token or private note leaks | [A private report](https://github.com/bigthonk/exograph/security/advisories/new). The [security policy](../../../SECURITY.md) says what to include |
| You aren't sure whether it is a security problem | A private report |
| A real vault, note, index or log, or a whole configuration file | Nowhere, private reports included. Make an invented example. A private report may quote the few settings that matter, without secrets |

A private report reaches the maintainers through GitHub. Take tokens and note text out of
it as well.

## What Exograph's output gives away

| Output | Names | Folder paths | Notes | Token |
| --- | --- | --- | --- | --- |
| `exograph --version` | no | no | no | no |
| `exograph init` | yes | yes | no | no |
| `exograph.toml` | yes | yes | no | no |
| `exograph sync` | no | yes | no | no |
| `exograph repo list` | no | yes | no | no |
| `exograph ui` | yes | yes | no | yes |
| `exograph credential issue` | yes | no | no | yes |
| `exograph credential list` | yes | no | no | no |
| `status` | yes | yes | no | no |
| `search` | yes | yes | yes | no |
| `read` | yes | yes | yes | no |

**Names** are people, the organisation and vaults. **Notes** are their text or file names.
The paths of `sync`, `repo list`, `status`, `search` and `read` come from repositories you
added from your own disk. Their ids contain the whole path, for example
`localhost/home/alice/work/payments`. A remote repository shows its address, which can be
private too. "No" means that we found none in our test. Read what you paste all the same.

Your assistant's transcript and its log can hold all of this. Don't paste them.

## Take it out

- **Tokens.** Replace the whole value with `TOKEN`, not just part of it. Look after
  `"token":`, `Bearer` and `#token=`, and in your assistant's settings.
- **Paths.** Replace everything up to the last folder with `/path/to/`. Your home folder
  usually contains your login name. So does your shell prompt.
- **Your graph.** Replace note text, titles, file names, vaults, people, repositories and
  sources. Replace ids and checksums as well. An author id such as `8f5c015b` is computed
  from the name and other details of the author, and a checksum from the note. Someone can
  use them to confirm a guess.
- **Screenshots.** Paste text instead if you can. Otherwise use an invented memory, show
  only the part that matters, and check the address bar, other tabs, sidebars and
  notifications. An Atlas picture is graph content even when the labels are too small to
  read. Cover private parts with a solid box and export a new picture. Blurred text can
  sometimes be recovered.
  [Anyone can open an uploaded picture](https://docs.github.com/en/get-started/writing-on-github/working-with-advanced-formatting/attaching-files)
  without signing in, and taking it out of your text may not delete the file.

## Show the problem with invented notes

This makes a separate memory in a new temporary folder. It uses the name Alice, connects no
assistant and leaves your own memory alone. It works with release 0.1.0 and with a source
build.

```sh
cd "$(mktemp -d)"
exograph init --root memory --name alice --no-clients
exograph call --root memory --as person:alice note_append '{
  "note": "kestrel.md", "title": "Kestrel",
  "observations": [{"category": "decision", "provenance": "stated",
    "text": "Kestrel launches on Thursday 2027-06-03",
    "unsourced": "invented for a bug report"}]}'
exograph sync --root memory --no-fetch
exograph call --root memory --as person:alice search '{"query": "Kestrel launches"}'
```

The search finds one line. Change the note and the last command until you see your problem,
then post the commands and the part of the answer that is wrong. Leave out what `init`
prints, because it includes the folder of your `exograph` program. Post the commands, not
the folder.

## If something private got out

1. **Make it useless first.** Replace a leaked key where you got it. For a hosted Exograph
   token run `exograph credential revoke --root <folder> <id>`, with the id from
   `exograph credential list --root <folder>`. Stop `exograph ui` to end the link it printed.
2. **Then take it down.** Delete your comment. You can't delete an issue yourself, so
   change its title if that gave anything away, and edit the text or picture out. Then
   [delete the old revision](https://docs.github.com/en/communities/moderating-comments-and-conversations/tracking-changes-in-a-comment)
   from its edit history, or anyone can still read it there. If it was in the title or a
   picture, now reply and ask for the issue to be deleted. Don't repeat what leaked.
3. **Assume it was seen.** Emails already sent can't be recalled.
