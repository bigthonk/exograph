# Session card

## Invitation draft

> How do you pick up work from an earlier coding session? We're studying how
> people use Exograph with a made-up project. Would you try a 25-minute offline
> session and a 10-minute return a week later? No preparation, personal files,
> accounts or purchase needed. Participation is optional.

## Consent and deletion

Before taking notes, explain the study dates including the day-30 cutoff.
Use a private, approved study setting. Read aloud at both visits.

> I'm testing the tool. May I watch you work and mark outcomes and broad feedback
> categories on paper for our investment decision, including your response to
> a hypothetical price and pilot request? Only the study operator sees
> individual marks. No recordings, identifying details or quotes. Skip any question
> or stop at any time. Keep this random code. You can give it to the operator in
> person to remove your row before day 30. Then I'll destroy the rows and keep
> only anonymous internal totals. Do you agree?

Proceed only after an explicit yes to observation. At visit one ask separately
“Do you want to return in seven days?” Give a random paper code and record
consent and return choice separately by code. If they decline the return,
mark a miss and do not pursue them. Agree the return slot in person at visit
one. Match by code only. Never ask for contact details or retain a lookup list.
On withdrawal, shred their card immediately, remove it from any counts and
discard the session environment. A refusal to renew consent counts as withdrawal.
On day 30 compute the decision privately before suppressing small counts.
For the [internal summary](summary.md), pool obstacles and feedback across all
ten. If any count in a measure is one or two (or leaves only one or two in
its group), omit the entire measure including related totals and breakdowns.
Keep only the rule and action if counts could still identify someone. Shred
all cards and scratch paper and verify disposal.
Keep nothing from a declined initial session.

Make one paper card per consenting person. Lock the cards away between visits.

| Mark on the card | Values to record |
| --- | --- |
| Enrollment | Random code, segment, consent, return choice |
| First visit | Separate marks for setup, handoff and source |
| Interview | Pilot response, main objection, main compliment |
| Return | Renewed consent, spontaneous use (yes/no/unknown), week task |
| First obstacle | Earliest task needing help or ending in failure, plus cause, or none |

## First visit

Allow five minutes per task. Start each clock at the prompt. Allow local
`exograph --help`. Observe silently. Mark **pass** only for an independent
demonstration within time, **help** for any hint or rescue, **fail** for other
incomplete attempts, **skip** for a declined task. After scoring, supply the
reference command if needed so one obstacle doesn't prevent the next task.
Mark one observed cause for the first obstacle (finding a command, using a
flag, interpreting output, other or unclear). Use fictional inputs throughout.

1. **Setup.** “The command is installed. Create a memory in the folder
   `study` for `alice`, without registering any clients. How can you tell it worked?”
   Look for `study/exograph.toml` and confirmation of no client registration.
   Reference command is `exograph init --root study --name alice --no-clients`.
   This tests initial configuration only. Explain after scoring that the
   following simulations each use a separate temporary memory.
2. **Handoff.** “Run `exograph demo --without-correction`. What would you put
   on the calendar? Now run `exograph demo`. What would you tell the next
   person, whose decision was it and what happened to the earlier date?”
   Look for Thursday initially, then
   Alice's Friday decision with Thursday identified as superseded. Relay is
   the fresh simulated reader.
3. **Source.** “Open the full source record in the JSON replay and show me
   its text. What, if anything, can you establish about the reason? Who
   suggested it?” Require opening the detailed replay
   (`exograph demo --json`) and pointing to `source.text` in the Review checklist
   (`sources/checklist.md`). It says the accessibility review is pending.
   Scout inferred a connection. Alice gave no reason. Reading a date alone fails.

## Interview and pilot request

Use the remaining ten minutes. Ask one question at a time, let silence stand
and don't defend the product.

> How did you handle the last handoff? Leave out names and project details.
> Where did you hesitate today? What would you keep using, change or abandon?
> How would you decide where the memory lives? What would rule an option out?

Ask both groups the same price question after the open questions.

> Imagine a provider ran this memory for you for $20 per person per month.
> That's a hypothesis. Today you can run it locally and self-hosting is in
> preview. Which would you choose, including doing nothing? What drives that
> choice? Who would need to approve it?
>
> Would you commit to trying a one-month managed pilot at that price if offered?
> If so, choose a start week in the month after our day-30 decision and a
> handoff you'd bring.
> Can you approve that spend yourself?
> There's no booking, charge or obligation today.

Mark **yes** only for an explicit acceptance at $20 with spending authority,
a chosen week and a concrete task. Keep check marks only. Mark **maybe** for
conditions, missing approval or interest alone, **no** for decline and **skip**
for no answer. Separately code the main objection (price, control, trust, setup,
other or none) and main compliment (history, source, other or none). A person
may give both. Never copy their words.

## Seven days later

Renew consent. In a fresh environment ask “Since we met, what, if anything,
did you try again?” Mark reported independent use separately. Then allow five
minutes with help text and no previous output.

> A colleague wants the original launch plan. Use the demo to show what the
> same client would recover in a new session without the update. Show me the
> writer, reader, current date and any history in the JSON output.

Require a new JSON run showing Scout as both writer and reader, Thursday current
and no superseded date. Check `exograph demo --same-client --without-correction
--json` for `launch-1` and empty history. Use the same task marks, plus **miss**
for an absent or unverifiable return. A remembered answer earns no pass.
