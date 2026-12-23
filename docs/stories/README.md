# Friday. Who moved it, and why?

*Product walkthrough · Draft for owner review · 48 seconds*

You remember a Thursday launch. A different assistant, with none of your
old chat, says Friday. What would you need to see before trusting it?
In [this replay](../../eval/memory.md), Exograph keeps the plan, the
correction and who wrote each line together in a Markdown note.

[Watch the handoff](../../demo/launch/launch.mp4) ·
[English captions](../../demo/launch/launch.vtt) ·
[Read the recorded events](../../demo/launch/run.json)

**Fictional scenario.** Scout and Relay are simulated clients acting for
Alice. The screens illustrate a real offline run. The UI is unshipped.

[![Relay finds Alice’s Friday update and the Thursday entry it replaced.](../../demo/launch/history.png)](../../demo/launch/launch.mp4)

| Time | Still | What happens |
| --- | --- | --- |
| 0:00 | [Plan](../../demo/launch/plan.png) | Alice writes “The launch is Thursday.” |
| 0:08 | [Scout](../../demo/launch/scout.png) | Scout reads the checklist. It marks a possible link to the accessibility review as an inference. |
| 0:16 | [Correction](../../demo/launch/correction.png) | Alice writes “The launch is Friday.” Her update points to the Thursday line it replaces. |
| 0:24 | [Relay](../../demo/launch/relay.png) | In a fresh session, ask “Which launch date is current, who decided it and why?” |
| 0:32 | [History](../../demo/launch/history.png) | Relay finds Alice’s Friday decision. Thursday is still there if you need to explain the old plan. |
| 0:40 | [Evidence](../../demo/launch/evidence.png) | The checklist says the review is pending. Alice never gave a reason for Friday. |

**Move the date. Leave the reason blank.** The citation belongs to Scout’s
guess. You can follow it all the way to the checklist without putting
words in Alice’s mouth.

## Try the handoff

[Run the offline demo](../../demo/README.md#try-a-handoff-offline).
From the repository root with Git, Python 3.9+ and the pinned Rust toolchain,
build the original Rust program. The replay command is in this source
checkout and absent from the v0.1.0 release. The demo uses a temporary
root and needs no model or account. Both examples below use the same
binary built under `target/cargo`.

```sh
cargo build --locked --target-dir target/cargo
target/cargo/debug/exograph demo
target/cargo/debug/exograph demo --without-correction
python3 demo/launch/record.py --binary target/cargo/debug/exograph
```

With Alice’s update, Friday is current. Omit it and Thursday stays current.
Scout’s guess remains unconfirmed both times. The last command checks
[both answers](../../eval/memory.md), the saved run and the captions.

## When the code moves too

In a second **fictional** handoff, Ines inherits a webhook client. Why did
Mara choose a 30-second retry interval? The [decision](../../demo/decision/root/vaults/org/retries.md)
takes Ines to the gateway’s rate limit, the alternative Mara rejected
and the exact `return 30` in the old revision.

A docstring edit and a switch to doubling the delay both show up as
`changed`. Only one changes the wait. After a five-minute outage exposed
the two-minute retry window, [Theo’s correction](../../demo/decision/correction.json)
replaces Mara’s decision. The drift flag alone just asks Ines to look.

```sh
python3 demo/decision/run.py --binary target/cargo/debug/exograph
```

With Git 2.29+, follow [seven revisions](../../demo/decision/README.md)
twice. After the rename, `gone` means the old symbol is missing. Ines
still has to check which new symbol took its place. On the second pass,
the code changes just as before and Mara’s decision stands throughout.

[For builders · Why I made a graph decoder reject seven edges](rattle.md)
