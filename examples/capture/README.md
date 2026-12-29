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
  client stops it and looks at the note with the second client. It says that no line was
  added only when the note was there and is exactly as you were shown it. Otherwise it shows
  what it finds, says that it is not settled, and never sends the line again: see
  [When a save is uncertain](#when-a-save-is-uncertain). A server that died in the middle
  of a write may leave what a write makes first, with no line in the note: an entry in the
  vault's log or an author record under `.exograph/`, a new folder, a new vault. The
  client does not look there.
- **Nobody is reading.** If what you have to see cannot be printed, because the output is
  closed or is a pipe whose reader has gone, no question is asked and nothing is written.
  A reader that is still there and does not read is not noticed. Once the write is sent, a
  reader that goes away changes nothing about it, and `--recover` can still tell you of it.

## When a save is uncertain

The connection dropped, the client was killed or the machine restarted between your `yes`
and the receipt. Is the decision recorded? Do not type the command again to find out. Look:

```sh
python3 examples/capture/capture.py --root /tmp/juniper --as person:alice --recover
```

```
  Write 99892ff2, begun 2026-12-26T05:17:27Z, to decisions/launch.md in person/alice
  AMBIGUOUS: one new line reads like yours; the same words are no proof that this write made it, since another session of yours can have written them.
    decisions/launch.md in person/alice, line 12, line id 874328994084, write id c39f747533a4.1, by person:alice (author id dcc87177)
    - [decision] The Juniper launch moves to Friday #stated (by:alice@dcc87177 2026-12-26) (unsourced - owner fiat, planning call, 21 December) (2026-12-21)
  If a line above is your decision, it is recorded: do not write it again.
```

Each write that is not settled is looked for through a server started for it, as the person
you name. `--recover` never writes to a vault and never sends a line again.

| It says | It found | What you do |
|---|---|---|
| **CONFIRMED** | The line, with the write id the server answered this write with | Nothing. The record is dropped, unless something was not as you were shown: then it says `DIFFERENT`, and you read the line |
| **AMBIGUOUS** | One or more lines that read as yours and are, or may be, new, and nothing that says which write made them | Read them. If one is your decision, it is recorded |
| **UNOBSERVED** | It read the whole note, and no new line reads as yours. Or the server finds no such note, as before the write | Give the whole command again if you still want the line |
| **COULD NOT LOOK** | Nothing: the vault is out of your reach now, the note is gone or is not served, or the server gave no answer | Look again later. This is missing data, and does not say that the line is not there |

- **Only a write id is proof.** It is there when the server answered and the client was cut
  off before it could read the line back, unless the disk did not take it then. When the
  answer itself was lost, one matching line is most likely yours, under your author id. But
  a second terminal of yours, saving the same words at that moment, leaves exactly the same
  line. So the client shows it, and you decide.
- **Writing it again takes a new `yes`.** Give the whole command again, since your words were
  not kept. A write that is not settled, with the same words or to the same note, is looked
  for and shown first, and for the same words the question is "Write this line as well?".
  After your `yes` and a receipt for the same note, the record of the earlier write is
  dropped. One that could not be looked for stays, and so does one to another note.
- **A record goes only after you were told.** If the receipt found no reader, the record stays.
- **Settled for you?** `--forget <id>` drops the record. It touches no vault.

What is kept for this is one small file for each write, from just before it is sent until it
is settled. It is on this machine, in `$XDG_STATE_HOME/exograph-capture` or
`~/.local/state/exograph-capture` (`--state` names another folder), and readable by you
alone. It has the vault and path of the note, the note's checksum before the write, your
author id, the write ids of lines that read the same already, the time, and, once the server
answered, the write id and line id it gave and whether the answer was as you were shown.
**It does not have your words**, the title, the source or where you said it: only keyed
digests, by which the client knows the line when it reads it. The key is in the same file,
so someone who can read the file can test a guess. A private vault is named after its
person, so your name is there. If the record cannot be kept and locked, nothing is sent.

## Exit codes, and `--json`

| Code | Means |
|---|---|
| 0 | Written, and read back as you were shown. With `--recover`: no write is left unsettled |
| 1 | No line was added: cancelled, refused, or not possible. After a lost answer: none that the note shows |
| 2 | The command line was not understood |
| 3 | Not settled: the write was sent and could not be confirmed, or what was read back differs from the answer or from what you were shown. Use `--recover` before trying again. With `--recover`: at least one write is still not settled |

With `--json` the outcome is one JSON object on standard output, and everything you are
shown goes to standard error. `outcome` is `written`, `cancelled`, `not_written` or
`unknown`. A written line comes with `vault`, `note`, `line`, `line_id`, `write_id`,
`author` and `text` as the second client read them, `read_back` (who read), `answered`
(always true: a write without an answer is not called written) and `differs` (empty when
all is as shown). `not_written` and `unknown` come with a `reason`, and `unknown` with the
server's `answer` if there was one, or else with `recovery`, what the second client found.
When a write got no answer, `not_written` means that the note reads as you were shown it, with
no line added. It does not say what happened in between: a line that was added and removed
again before the look reads the same. `earlier` lists unsettled writes that were shown before
the question, and `unreadable` the records that could not be read. A command line that was not
understood (exit 2) prints no object.

`--recover` prints `{"outcome": "looked", "writes": [...], "others": <n>, "unreadable":
[...]}`: `others` counts writes of another root or person, `unreadable` names damaged
records. Each write, like `recovery` and those in `earlier`, has `attempt` (its id),
`outcome` (`confirmed`, `ambiguous` or `unobserved`), `looked` (false when it could not
look), `reason`, `started`, `vault`, `note`, `running` (another capture has it open),
`unchanged` (the note is there, as it was before), `absent` (the server finds no such note,
as before the write), `differs` (what of a confirmed line is not as you were shown) and
`matches`. A match has `vault`, `note`, `line`, `line_id`, `write_id`, `author`, `text` and
the note's `checksum`. `--forget` prints `forgotten`, and either prints `failed` with a
`reason` when it could not do it.

## How it works

The client starts `exograph serve --root <root> --as person:<name>` with an argument array,
so no shell reads your words, and speaks MCP over its pipes. It reads only structured
answers. The calls are `status`, `read` and `note_append`, unchanged.

1. `status`: who the session is, the author id its writes will carry, where it may write.
2. `read`: the source, then the note. A missing note means a new one.
3. Show, and ask.
4. Keep the record of the write, then `note_append`, with `vault` always given, `title` for a
   new note or `expected_checksum` for an existing one, and one `stated` observation.
5. End that server. Start another as the same person and `read` the line by its number.
   Compare its id, author, vault, text, category and sources with the answer and with what
   you were shown. A cited source must resolve. If all is as shown, drop the record.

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
- `--recover` knows a line by the whole of it, but for the author id and the day of its
  stamp. A line that was edited since the write is not found, and one that was removed is
  not missed: both read as UNOBSERVED, or as COULD NOT LOOK when the whole note is gone.
  Whether a source resolves is as the index has it, which can be some seconds behind.
- A server cut off with its client can still finish a write it had begun, for up to about
  half a minute. UNOBSERVED says what the note holds now. If the write lands while you are
  asked about a new one to the same note, that one is refused and you are shown the change.
- Of a note that is not there, a server cannot say for certain that there is none: a file it
  cannot read looks the same until it has counted it. The client gives it two seconds. If it
  counts any such file in your vaults by then, that is COULD NOT LOOK. If not, it is
  UNOBSERVED, with this said, and the record stays.
- The record is on one machine. `--recover` on another, or with another `--state`, does not
  know the write. Your shell may keep the command, with your words, in its history.
- An unsettled write stays on record until it is confirmed, written again or forgotten.
- A record is removed from the folder that was opened, and only while its name there is still
  the name of the file that was opened and locked. Captures remove a record only under its
  lock, so one never removes another's. A program that takes no lock and puts another file
  under that name between the look and the removal loses that file: no call removes a name
  only if it is still a given file's.
- Stopping the server means stopping `--binary` and the processes of its group. A wrapper
  that hands the work to a process outside its group is not stopped with it.
- A note the server does not serve, such as one over 8 MiB, looks like no note. The client
  asks for `--title`, and with one the server refuses the write: the note exists.

## Checks

```sh
python3 examples/capture/test_capture.py --binary target/release/exograph                # the Rust implementation
python3 examples/capture/test_capture.py --binary rattle/rust/target/release/exograph    # the portable rewrite
```

119 tests. Eleven look at the record of a write by itself, where the disk or a lock fails
or its name has gone to another file. Two hold up the call that stops a late server until
the server, a stand-in that ends by itself, was reaped: `os.killpg` is replaced there, and no
signal is sent.
Three call one or two functions of the client on made-up lines, and one runs it on the root
that `exograph init` makes. The others run it on a copy of `fixture/`, and those that get
past the command line run a real server. They read the files themselves and use clients of
their own, from `eval/mcp.py`: another person reads a shared line and cannot read a private
one. `flaky_server.py` stands in for the program where the server must stop answering, or
answer something else than it did, or where the client must be cut off before the write is
sent, after it landed or after its answer. It sends no signal: it says when, and the test
kills the client it started. Records of unsettled writes go to a temporary `XDG_STATE_HOME`,
never to yours. POSIX only.
