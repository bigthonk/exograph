# Save a decision from the terminal

Can you record a decision without writing a JSON object, and without it landing in a shared
vault by accident? This client shows you who is writing, where the line goes and the line
itself. It writes only after you type `yes`, and then a second client reads the line back.

Try it on an invented team. It needs Python 3.9 or later and the `exograph` program:

```sh
cp -r examples/capture/fixture /tmp/juniper
python3 examples/capture/capture.py --root /tmp/juniper --as person:alice \
    --note decisions/launch.md --title "Juniper launch" \
    --i-decided "planning call, 21 December" The Juniper launch moves to Friday
```

```
Nothing is written until you type yes.

  Acting as    person:alice (human), author id dcc87177
               The server takes this name from --as on this machine: identity local, no login.
  Destination  person/alice, your private vault
  Note         decisions/launch.md, a new note titled "Juniper launch"
  Category     decision
  Source       none: your own decision, on your word. Said at: planning call, 21 December
  Line         - [decision] The Juniper launch moves to Friday #stated (by:alice@dcc87177 2026-12-23) (unsourced - owner fiat, planning call, 21 December) (2026-12-23)

Write this line? Type yes to write it, anything else to cancel:
```

After `yes` it prints the author, the vault, the note and line number, the line id and the
write id, as a second server process read them. On your own root, give `--root` and your
name; `--binary` if `exograph` is not on `PATH`.

## What you have to say

| | How | What the client does first |
|---|---|---|
| **Who you are** | `--as person:<name>` | Asks the server who the session is. Stops unless it is that person alone. An agent's name is refused |
| **Where it goes** | nothing, or `--vault team/juniper` | Without `--vault` it is your private vault, `person/<name>`, never another. A shared vault is marked `SHARED` |
| **Which note** | `--note <path>`, and `--title` for a new one | Reads the note. An existing one gets the line added; nothing in it changes |
| **What it rests on** | `--source <title>` with `--at m2`, or `--i-decided <where>` | Reads the source in that vault and shows you the message cited. A missing source or message stops it |
| **The line** | the remaining words | Shows the line as the server will write it |

A line needs one of two things behind it. A **source** is a file under `sources/` of the
vault the line goes to, and you see the message you cite before you confirm. **Your own
word** is for a decision or rule you made yourself: `--i-decided` takes where you said it,
and works for no other category. With neither, the client stops.

## What it does not do

- It adds nothing to your words. The line is `#stated`, written by you, and it names nobody
  else. No model is recorded.
- It does not say who agreed. The reviewing categories (`endorsed`, `supersedes`,
  `contradiction`) are refused. To replace a line, use `note_append` or the web UI.
- It does not check that the source means what your line says. You read the message; the
  client shows it.
- `identity local` means what it says: the server believes `--as`. Nobody logged in.

## When things change under you

- **Cancel.** Anything but `yes`, the end of the input or Ctrl-C at the question writes
  nothing. The vaults are byte for byte as they were. The server may have built its index
  under `index/`, which is derived and holds no record of you.
- **The note changed.** The write carries the checksum of the note you were shown. If someone
  wrote to it meanwhile, the server refuses, the client reads it again, shows what was added
  and asks again. The first `yes` does not count for the changed note. The same happens when
  someone made the note first, and a note that went away is not made again without `--title`.
- **No answer.** If the server ends or hangs at the write (`--timeout`, 60 seconds), the
  client stops it and looks at the note with the second client. It then says the line was
  written, was not written, or that it could not tell.

## Exit codes, and `--json`

| Code | Means |
|---|---|
| 0 | Written, and read back as you were shown |
| 1 | Nothing was written: cancelled, refused, or not possible |
| 2 | The command line was not understood |
| 3 | Not settled: the write was sent and could not be confirmed, or what was read back differs from the answer or from what you were shown. Read the note before trying again |

With `--json` the outcome is one JSON object on standard output (`outcome`, `vault`, `note`,
`line`, `line_id`, `write_id`, `author`, `text`, `differs`), and everything you are shown
goes to standard error.

## How it works

The client starts `exograph serve --root <root> --as person:<name>` with an argument array,
so no shell reads your words, and speaks MCP over its pipes. It reads only structured
answers. The calls are `status`, `read` and `note_append`, unchanged.

1. `status`: who the session is, the author id its writes will carry, where it may write.
2. `read`: the source, then the note. A missing note means a new one.
3. Show, and ask.
4. `note_append`, with `vault` always given, `title` for a new note or `expected_checksum`
   for an existing one, and one `stated` observation.
5. End that server. Start another as the same person and `read` the line by its number.
   Compare its id, author, vault and text with the answer and with what you were shown.

The second client is another process, not another person: a private vault has one reader.
The server records what a session read in the log of its write, so that log names the
source you were shown, and the note if it was already there.

These are the rules issue #375 sets for quick capture in the web UI: a person alone, always
`stated`, nothing written on cancel, and a changed note shown again before it is written to.

## Limits

- One line at a time, with one source. `--at` takes a message number only (`m2`), because
  that is what the client can show you.
- The author record names this client as its harness (`capture-example 1`), as every client
  reports itself. So your author id here is not your id in another client.
- On a new root a source's title is looked up while the index is still being built. The
  client waits up to `--wait` seconds (10), so a mistyped title also takes that long. A
  path (`sources/launch-call.md`) is answered at once.
- If the answer was lost and the same line was already in the note, the client counts: one
  more than before means written.

## Checks

```sh
python3 examples/capture/test_capture.py --binary target/release/exograph                # the Rust implementation
python3 examples/capture/test_capture.py --binary rattle/rust/target/release/exograph    # the portable rewrite
```

45 tests, each on a copy of `fixture/` and a real server. They read the files themselves
and use clients of their own: another person reads a shared line and cannot read a private
one. `flaky_server.py` stands in for the program where the server must stop answering.
