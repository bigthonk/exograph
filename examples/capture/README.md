# Save a decision from the terminal

Can you record a decision without writing a JSON object, and without it landing in a shared
vault by accident? This client shows you who is writing, where the line goes and the line
itself. It writes only after you type `yes`, and then a second client reads the line back.

Try it on an invented team. It needs Python 3.9 or later and the `exograph` program. Copy
the fixture to a folder that does not exist yet:

```sh
cp -r examples/capture/fixture /tmp/juniper
python3 examples/capture/capture.py --root /tmp/juniper --as person:alice \
    --note decisions/launch.md --title "Juniper launch" --date 2026-12-21 \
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
  Line         - [decision] The Juniper launch moves to Friday #stated (by:alice@dcc87177 2026-12-23) (unsourced - owner fiat, planning call, 21 December) (2026-12-21)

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
| **When** | nothing, or `--date 2026-12-21` | Without `--date` the line is dated today. The stamp's day is always today |
| **The line** | the remaining words | Shows the line as the server will write it |

A line needs one of two things behind it. A **source** is a file under `sources/` of the
vault the line goes to. With `--at` you see the message you cite before you confirm.
Without it the whole source is cited, and you see only its path, its length and its first
line. **Your own word** is for a decision or rule you made yourself: `--i-decided` takes
where you said it, and works for no other category. With neither, the client stops.

## What it does not do

- It adds nothing to your words. The line is `#stated`, written by you, and it names nobody
  else. No model is recorded.
- It does not say who agreed. The reviewing categories (`endorsed`, `supersedes`,
  `contradiction`) are refused. To replace a line, use `note_append` or the web UI.
- It does not check that the source means what your line says. You read the message; the
  client shows it.
- `identity local` means what it says: the server believes `--as`. Nobody logged in.

## When things change under you

- **Cancel.** Anything but `yes`, the end of the input and Ctrl-C at the question write
  nothing. The vaults are byte for byte as they were, their logs included. Your words, the
  title and where you said it are sent only after `yes`, so no file holds them. What the
  server does keep is under `index/`: its derived index, and in the Rust implementation a
  file of live activity that says for 24 hours which tools you called and which note you
  asked about (contract 7.8, row 100). The questions were asked, and that is recorded.
- **The note changed.** The write carries the checksum of the note you were shown. If
  someone wrote to it meanwhile, the server refuses, the client reads it again, shows every
  line that changed and asks again. The first `yes` does not count for the changed note,
  and at a terminal neither does anything typed before the question appeared. Piped input
  is read line by line, one line for each question. The same happens when someone made the
  note first, and a note that went away is not made again without `--title`.
- **No answer.** If the server ends or hangs at the write (`--timeout`, 60 seconds), the
  client stops it and looks at the note with the second client. It says "written" when the
  line is there. It says nothing was written to the note only when the note is exactly as
  you were shown it. If the note changed or is gone and the line is not in it, it says it
  cannot tell. A server that died in the middle of a write may leave what a write makes
  first, with no line in the note: an entry in the vault's log or an author record under
  `.exograph/`, a new folder, a new vault. The client does not look there.
- **Nobody is reading.** If what you have to see cannot be printed, because the output is
  closed or is a pipe whose reader has gone, no question is asked and nothing is written.
  A reader that is still there and does not read is not noticed. Once the write is sent, a
  reader that goes away changes nothing about it.

## Exit codes, and `--json`

| Code | Means |
|---|---|
| 0 | Written, and read back as you were shown |
| 1 | The line is not in the note: cancelled, refused, or not possible |
| 2 | The command line was not understood |
| 3 | Not settled: the write was sent and could not be confirmed, or what was read back differs from the answer or from what you were shown. Read the note before trying again |

With `--json` the outcome is one JSON object on standard output, and everything you are
shown goes to standard error. `outcome` is `written`, `cancelled`, `not_written` or
`unknown`. A written line comes with `vault`, `note`, `line`, `line_id`, `write_id`,
`author` and `text` as the second client read them, `read_back` (who read), `answered`
(whether the write itself got an answer) and `differs` (empty when all is as shown).
`not_written` and `unknown` come with a `reason`, and `unknown` with the server's `answer`
if there was one. A command line that was not understood (exit 2) prints no object.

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
   Compare its id, author, vault, text, category and sources with the answer and with what
   you were shown. A cited source must resolve.

The second client is another process, not another person: a private vault has one reader.
The server records what a session read in the log of its write, so that log names the
source you were shown, and the note if it was already there.

These are the rules issue #375 sets for quick capture in the web UI: a person alone, always
`stated`, nothing written on cancel, and a changed note shown again before it is written to.

## Limits

- A person whose name has a capital cannot use it: the tools take `person/<name>` in
  lowercase only, and the client always names the vault.
- One line at a time, with one source. `--at` takes a message number only (`m2`), because
  that is what the client can show you.
- The author record names this client as its harness (`capture-example 1`), as every client
  reports itself. So your author id here is not your id in another client.
- On a new root a source's title is looked up while the index is still being built. The
  client waits up to `--wait` seconds (10), so a mistyped title also takes that long. A
  path (`sources/launch-call.md`) is answered at once.
- If the answer was lost and the same line was already in the note, the client counts: one
  more than before means written.
- Stopping the server means stopping `--binary` and the processes of its group. A wrapper
  that hands the work to a process outside its group is not stopped with it.
- A note the server does not serve, such as one over 8 MiB, looks like no note. The client
  asks for `--title`, and with one the server refuses the write: the note exists.

## Checks

```sh
python3 examples/capture/test_capture.py --binary target/release/exograph                # the Rust implementation
python3 examples/capture/test_capture.py --binary rattle/rust/target/release/exograph    # the portable rewrite
```

67 tests. Two call one function of the client on made-up lines, and one runs it on the
root that `exograph init` makes. The others run it on a copy of `fixture/`, and those that
get past the command line run a real server.
They read the files themselves and use clients of their own, from `eval/mcp.py`: another
person reads a shared line and cannot read a private one. `flaky_server.py` stands in for
the program where the server must stop answering, or answer something else than it did.
POSIX only.
