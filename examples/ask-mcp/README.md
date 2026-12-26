# Ask the record a question

`ask` is a separate, local MCP server with one read-only tool. It finds the recorded lines
that bear on a question, follows what they rest on and says what holds, what was replaced,
what is disputed and what is missing. It uses fixed rules. A language model can add
inferences only if you configure one and a call asks for it.

Direct search and Exograph's eight default tools stay as they are. For a known decision,
`search` or [`resolve`](../resolve-mcp/README.md) is smaller and enough. Use `ask` to find
out whether a decision rests on something that has since changed.

## Try it offline

Use Linux or macOS with Python 3.10+, Git and the portable Rust build. From the repository root:

```sh
cargo build --locked --manifest-path rattle/rust/Cargo.toml -p exograph
export EXOGRAPH=rattle/rust/target/debug/exograph
python3 examples/ask-mcp/compare.py --binary "$EXOGRAPH"
python3 examples/ask-mcp/studio.py target/ask-studio
"$EXOGRAPH" sync --root target/ask-studio --no-fetch
```

`compare.py` needs no setup. The last two commands write the same invented pottery studio
to a new directory, for a client with this configuration:

```json
{
  "mcpServers": {
    "ask": {
      "command": "python3",
      "args": ["examples/ask-mcp/server.py", "--binary", "rattle/rust/target/debug/exograph",
               "--root", "target/ask-studio", "--as", "person:alice"]
    }
  }
}
```

Make the three paths absolute if the client starts elsewhere. For your own root, set `--as`
to the actor and repeat `--for` for any earlier identities in chain order. A call cannot
change these. Keep your ordinary Exograph server beside this one.

Ask `{"question": "Which pallets may go up?", "day": "2026-06-01"}`. The status is `review`.
The pallet decision holds, but it cites a lifting limit of 80 kg, and that was corrected to
50 kg. Search finds the decision alone.

| Argument | Meaning |
| --- | --- |
| `question` | The words of the question, without common ones such as "where" and "may", must all be in one line with its note's title. `steps` lists both groups. |
| `about` | Words to search for instead. Use it when the record uses other words. |
| `project`, `vault` | One note by title or path, one vault by exact name. |
| `day` | YYYY-MM-DD, default today. What today's record says about that day, not an old snapshot. |
| `use_model` | See [below](#let-a-model-add-inferences). Default false. |

## Read the answer

| `status` | Rule |
| --- | --- |
| `current` | One stated or endorsed line holds, and nothing it was found to rest on is in doubt. |
| `review` | One line holds, but something it rests on was replaced, ended or disputed, is an inference that nobody endorsed, or is not settled for another reason, or pinned code changed, or some of it could not be read. The line itself was not revoked. |
| `disputed` | More than one line holds. None is chosen. |
| `ended` | The record says that what held has ended. |
| `unsettled` | There are lines, but they settle nothing. `reason` says why. |
| `nothing_found` | The search was complete and no line holds the words. This is **missing data, not a no**. `nearest` lists lines with some of the words. |
| `not_checked` | Something could not be read, or no such note or vault is readable. Nothing follows. |

- `follows` says in sentences what the rules conclude, and `cites` which lines carry it.
- `evidence` has each line with a short id, its role, exact quote, place, checksum, author,
  dates and links. `basis` is a line that another rests on, `basis_correction` what
  replaced, disputes or may change that. `needed` marks what may hold and all that bears on it.
- `basis` gives the path from a line to each thing it rests on, and how that stands.
- `origins` lists the source files and code that the citations lead to. `shared` marks one
  reached in more than one way, and `cited_by` lists the lines that cite it themselves.
  Several reports of one notice are one origin.
- `contrary` lists recorded contradictions, `gaps` what could not be followed, `steps` what
  each rule found, and `limits` what no answer can tell.

A line rests on what it cites with `src:`, on the code it pins, and on another line that it
names by its id. A link to a title alone, and what the writer was served, count for nothing.
The dates, corrections and disputes are judged by the
[current-answer example](../current-answer/README.md#what-the-answer-means).

## Let a model add inferences

Two consents are needed. You start the server with `--model-policy FILE`, and a call sets
`use_model`. Without the file, such a call gets the answer by rules and
`assistance.status: "refused"`. No model is built in, and no other is tried.

```json
{
  "name": "my local model",
  "command": ["/usr/bin/python3", "/opt/ask/adapter.py"],
  "vaults": ["org"],
  "max_bytes": 20000,
  "timeout_seconds": 60,
  "env": []
}
```

The command is a program of yours, by its absolute path. It reads one JSON request on
stdin, asks the model and prints one JSON reply. The request holds the instructions and the
shape of the reply. All six fields are required. The file is read at every call, so removing
it withdraws consent. Keep it where an assistant cannot write.

**What is sent.** The question, the day, and for each line of a listed vault its role, dates,
links to other lines sent, and exact text. The text includes its author stamp and the titles
and code it cites. Origins are numbered, which shows where two lines cite the same one. Names
of notes and vaults, checksums and the rest are not sent, unless the text or question has
them. The request numbers its lines anew. In the answer, `sent`, `withheld` and the
inferences use the ids of `evidence`.

- If a line that may hold, or one that bears on it, is outside the policy or the
  budget, nothing is sent. Half a dispute would mislead. Older and future lines can be left
  out, the last ones first, and then the request says that it is not complete.
- If the policy withholds any line, the status is not sent either, since it rests on all. The
  request says that it is not complete, and nothing else about what is missing.
- `max_bytes` covers the whole request. There is one request per call and no second try.
- The program gets an empty working directory and only the environment variables named in
  `env`. At the time limit, or if the question is cancelled, it is ended with the programs
  it started in its process group.

**What comes back.** Each inference must cite at least one line that was sent, and the reply
must say what is uncertain. The whole reply is refused, and none of its text shown, if it

- cites an id that was not sent, or has one in its text,
- has a link, a note's file name or a hash in its text that is not in the question or the lines sent, or
- has any other field, no citation or no uncertainty.

The rest of the answer never changes. Inferences are labelled and authorize nothing. This
server has no way to write to memory.

The check of the text knows the usual ways to write a reference, not every one. Go by `cites`.
A valid citation does not show that the inference is right. The program itself runs with
your rights, and it can send what it was given wherever you let it.

## Limits

- The rules do not understand text. A question whose words are not in the record finds
  nothing. The list of common words is English.
- Two matching lines that could both be true are `disputed`. Narrow the words or the project.
- A cited note with several recorded lines is a gap, since the record does not say which was
  meant. So is a citation that leads nowhere, to a vault this reader cannot read, or in a circle.
- Citations are followed for the first 12 matching lines, to at most 60 recorded lines in all,
  and the first 12 lines that others rest on are checked for corrections. More is a gap, and a
  line whose trace ends that way is `review`.
- What this reader may not read is left out without a word, so `nothing_found` cannot say
  whether somebody else has a record. The count of skipped notes covers all vaults this
  reader may read.
- Each question starts a fresh `exograph serve` and works on one question at a time, eight
  waiting at most. When its input ends, it still answers those it took on, with the model if
  they asked for it. The [limits of current-answer](../current-answer/README.md#limits) apply.
- An answer never holds a diagnostic. What Exograph itself prints goes to the server's stderr.
- Local stdio trusts whoever starts it. Never share a process between people.

## Verify

```sh
python3 examples/ask-mcp/test_ask.py
```

The tests run the server over real stdio on temporary roots, with
[a stand-in for a model](stub_model.py). No model, network or key is used.
