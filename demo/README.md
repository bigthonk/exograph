# Exograph demos

## Try a handoff without installing

Try the [simulated replay](https://exograph.ai/demo/) or explore the
[decision stories](https://exograph.ai/scenarios/). The replay uses the
[versioned sample](memory/replay-v1.json) below and calls no model. You can also
[open it offline](../README.md#try-a-handoff-without-installing).
[About the page](../site/demo/README.md).

## Try a handoff offline

Release 0.2.0 includes `exograph demo`. [Install it](../docs/GUIDE.md#install)
with the release installer or Homebrew and run either command from any
directory, even before `exograph init`. Release 0.1.0, including the version
on crates.io, lacks the command.

```sh
exograph demo                 # Switch from Scout to Relay
exograph demo --same-client   # Start a fresh Scout session
```

Alice sets Thursday as the launch day. Scout reads a checklist and guesses
that the launch depends on an accessibility review. Alice moves the launch
to Friday. The next session has no transcript. It finds **Friday**, cites
Alice, and shows Thursday as history. The review is pending, but Alice
never said it explained the date.

Scout and Relay are simulated clients. They act for Alice and use the real
local tools in the same temporary demo root. The command makes no
network requests, registers no clients and removes the root before printing.
It ignores `EXOGRAPH_ROOT` and rejects `--root`. No model, account, checkout
or existing Exograph setup is needed.

```sh
exograph demo --without-correction   # Leave Thursday current
exograph demo --json                 # Print the replay and observed answer
```

The flags combine. In the [versioned sample](memory/replay-v1.json),
`expected` holds both answer keys. The command outputs only the events it
recovered and one `answer` in place of `expected`. Match the IDs in that
answer to `events` to inspect each claim and its evidence. See the
[evaluation](../eval/memory.md) for the replay steps and checks.

## Larkspur, one week

This separate tour runs Exograph locally. At the fictional company Larkspur,
three people (Dario, Amara, Elif), two personal assistants and a triage bot
work on a project called Heron, built on the public
`spf13/cobra` and `spf13/pflag` repositories. The demo asks the same questions of a plain
folder of notes in git and of Exograph. Who may see Amara's private estimate? Who moved
Heron's launch date, from what source, and what had it read first? Which lines did a
person state, and which did an assistant only infer? Has the code under a note changed
since? The answers depend on who is asking, and each is checked against a real server.

### Watch it

- [`media/tour.gif`](media/tour.gif): the tour in two columns, grep and git on the left,
  Exograph on the right. 66 s.
- [`media/viz.gif`](media/viz.gif): the atlas playing the tour's four beats, two readers
  side by side; in beat 3 Amara's assistant reads and then writes a line. 55 s.

### Run the tour

You need `git`, Python 3.9 or later and Exograph: installed and on your `PATH`, or built
here with Rust 1.100 or later. From the repository root:

```sh
cargo build --release --locked --manifest-path rattle/rust/Cargo.toml -p exograph  # skip this if exograph is installed
demo/setup --fresh     # seeds demo/.root, its plain-folder twin and demo/as-*/.mcp.json
demo/tour              # the beats in two columns; add --pace 3 to read along
```

`demo/setup` takes the binary from `--binary`, `$EXOGRAPH_BINARY`,
`rattle/rust/target/release/exograph` or PATH, in that order. Without `--fresh` it will not overwrite
an existing root. With `--fresh` it refuses, and deletes nothing, while a server is
running on `demo/.root`: stop `demo/viz/run` (Ctrl-C) and quit any Claude Code session in
`demo/as-*` first.

The tour prints about 250 lines in half a second. The sharpest beat, 2b (triage-bot had
been shown the platform team's internal Osprey target), starts about a third of the way
in. Add `--pace 3` to read it as it runs.

### See the brain

```sh
demo/viz/run --open    # http://127.0.0.1:7787/, seen as person:amara
```

If 7787 is taken, it says so and uses a free port. Stop it with Ctrl-C before the next
`demo/setup --fresh`; if the root is deleted under it anyway, it stops by itself.

- Type in the ask box: matching lines light in gold across the map as you type, with a
  count on each folder that holds answers. Enter asks the server as the lens.
- Click a note for its plate and a line for its card: who wrote it and for whom, stated
  or inferred, the lines it replaced, and what its writer had read.
- Add `?tour=1` to the address for the tour: a button per beat (or keys 1 to 4), each
  played live as real, read-only calls. Beats 1 to 3 show two people side by side on
  the same layout: a sealed island or a missing thread in one pane is something that
  person may not see. `?beat=2&at=11.5` freezes a beat at a moment.
- Press `m`, or pick "Compare two lenses side by side" in the lens menu, to see the memory as two readers
  at once (`?lens=person:amara&lens2=person:elif`): one camera, and a tag in words on
  every island only one of them reads.
- Replay: `?replay=<session>` plays a recorded session again. The session id is the name
  of its file under `demo/.root/viz/events/`. Add `&at=3` to freeze it at 3 s.
- Open Claude Code in `demo/as-amara` with the command below while the page is open:
  each tool call the session makes shows on the page, and in its ticker and log (`l`).
- Screenshots: headless Chrome needs a frozen clock (`&at=` on a beat or a replay, or a
  state such as `?q=`), with `--virtual-time-budget=6000`.
  [`viz/README.md`](viz/README.md#screenshots) has the command.

The page has no authentication. It binds 127.0.0.1 only and checks Host and Origin. Do
not put it on a network, a tunnel or a shared machine. [`viz/README.md`](viz/README.md)
covers what each mark means, the URL modes and the self-test.

### Use it in Claude Code

```sh
cd demo/as-amara
claude --mcp-config .mcp.json --strict-mcp-config --allowedTools "mcp__exograph__*" --tools ""
```

`--tools ""` turns off Claude Code's own file and shell tools. The vaults are plain files
under `demo/.root`, and the access rules belong to the server, not to your disk.

Use this command, not a bare `claude`: a bare `claude` also loads your own MCP servers and
Claude Code's file and shell tools, and can then read `demo/.root` directly.

The prompts and their expected answers are in [`as-amara/PROMPTS.md`](as-amara/PROMPTS.md)
(prompts 1, 2, 4 and 5) and [`as-elif/PROMPTS.md`](as-elif/PROMPTS.md) (prompt 3). Prompt
4 writes to `demo/.root`. To reset it, quit Claude Code, stop `demo/viz/run`, then run
`demo/setup --fresh`. Our own runs are in
[`scenario/prompt-results.md`](scenario/prompt-results.md): on 2026-12-06 each prompt
passed 3 of 3 runs on `claude-opus-5-5` and on `claude-sonnet-5-5`.

### At scale: `--full`

`demo/setup --fresh --full` also seeds eval set 2: 12 people, 6 agents, 529 writes over
eight public repositories (`docs/EVAL.md`). The root is `demo/.root-full/exo-root-v2`
and its plain-folder twin `demo/.root-full/workspace`. `--clones <dir>` uses local
clones when the directory holds all eight. Measured: 391 MB on disk, with the clones.

To see it:

```sh
demo/viz/run --root demo/.root-full/exo-root-v2 --open
exograph call --root demo/.root-full/exo-root-v2 --as person:amara status '{}'
```

If you built it here instead of installing it, use `rattle/rust/target/release/exograph`.

As `person:amara` the page draws 441 of the 529 lines. The Claude Code folders
`demo/as-*` point at `demo/.root`, not at this root.

### How it is kept true

- [`scenario/larkspur.json`](scenario/larkspur.json) is the data, and
  [`scenario/beats.json`](scenario/beats.json) holds each beat's calls and assertions.
- `demo/tour --check` runs 169 checks: the beats' facts, and every response field the
  tour reads, against `docs/CONTRACT.md` and `docs/contract/tools-v2.json`.
- `python3 demo/viz/check.py` runs 79 checks with Chrome, including the
  `--fresh` safeguards for both indexer leases.
- The `demo` job in [full CI](../.github/workflows/ci.yml) passes the frozen
  binary explicitly to setup, tour and the visualization check. Use the
  commands above to exercise the portable build.
- The GIF is rendered from [`tour.tape`](tour.tape) by `demo/media/render` (needs vhs),
  which refuses to render if a check fails.

### Timings of the original Rust implementation

Measured on an Apple M4 Max, binary already built, on 2026-12-06. Other work was running
on the machine during some runs, and cloning over https varies most.

| Step | Time |
|---|---|
| `demo/setup --fresh`, cloning over https | 8.5 to 19.9 s in nine runs; in the five where it was timed, the https clone took 9.2 to 17.5 s of it |
| `demo/setup --fresh --clones <dir>`, local clones | 5.3 s |
| `demo/tour` / `demo/tour --check` | 0.5 to 0.64 s / 0.4 to 0.6 s |
| `demo/viz/run`, to the address | under 1 s (union about 140 ms) |
| `demo/viz/check.py` | 13 to 18 s (measured 2026-12-09) |
| `demo/setup --fresh --full`, over https / local clones | 154 to 187 s / 76 s |

From a built binary to the first beat on screen takes 9 to 20 s: setup, then the tour.

`cargo build --release` from cold is the slow part: about 60 s measured in a Linux
container on the same machine, and an estimated 3 to 6 minutes on CI's runners.

Last verified: 2026-12-09, on this branch (the times in the table are from 2026-12-06 unless a row says otherwise).
