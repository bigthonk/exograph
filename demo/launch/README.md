# Who moved the launch?

**[Watch the 48-second handoff](launch.mp4)** · [English captions](launch.vtt) ·
[Recorded run](run.json)

Open the MP4 locally in a browser or video player. It’s silent with captions
on screen. You don’t need Exograph, an account or a connection.

Scout and Relay are **simulated clients**. These screens illustrate a real
offline run with invented data. The UI is **unshipped**.

![Relay finds Alice’s Friday launch date and keeps Thursday as history.](history.png)

## Read the walkthrough

| Time | Still | What happens |
|---|---|---|
| 0:00 | [The plan](plan.png) | Alice writes “The launch is Thursday.” in `person/alice/projects/launch.md` (`launch-1`). |
| 0:08 | [Scout](scout.png) | Scout reads the checklist and writes “The launch may depend on the accessibility review.” It marks this as an inference (`launch-2`). |
| 0:16 | [Correction](correction.png) | Alice writes “The launch is Friday.” Her new entry (`launch-3`) points back to the Thursday entry it replaces. |
| 0:24 | [Relay](relay.png) | In a new assistant with no transcript, ask “Which launch date is current, who decided it and why?” A fresh Scout session can use the same note. |
| 0:32 | [History](history.png) | Relay finds Friday, stated by Alice. Thursday remains visible as the previous date. |
| 0:40 | [Evidence](evidence.png) | Scout cited *Review checklist* (`sources/checklist.md`). It says “The accessibility review is still pending.” Alice gave no reason for the move. |

In [the recording](run.json), follow `answer.current` to the event with that
ID, then `supersedes` to the event in `answer.history`. Follow
`answer.unconfirmed` to Scout’s citation and compare its title with
`source.title`. The `launch-*` IDs are [replay aliases](../../eval/memory.md).

## Reproduce it

From the repository root, check the saved run against the
[v1 fixture](../memory/replay-v1.json) and check the captions with Python 3.9+.

```sh
python3 demo/launch/record.py
```

To verify with a fresh [offline handoff](../README.md#try-a-handoff-offline),
use Git and a build that includes `exograph demo`. The second command also
runs the control without Alice’s correction. Thursday must stay current.

```sh
cargo build --locked --manifest-path rattle/rust/Cargo.toml -p exograph
python3 demo/launch/record.py --binary rattle/rust/target/debug/exograph
```

To replace the recording, captions, stills and movie, also install
`resvg` (tested with 0.45.1), DejaVu Sans regular and bold, DejaVu Sans Mono
and FFmpeg with libx264 (tested with 7.0.2). The checked-in run used
Exograph revision `c84ad5e69`.

```sh
python3 demo/launch/record.py --binary rattle/rust/target/debug/exograph --record
```

The script renders each still from the recorded JSON and [frame template](frame.svg),
then encodes the six stills at eight seconds each. Check the text and timing
in the finished movie before committing. For the README or site, use
[history.png](history.png) as the poster and this page as the static alternative.
