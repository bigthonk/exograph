# Add a second person and a team

Alice has a memory of her own. Bob joins, they share one decision through a team, and each
keeps their own notes. Then Alice leaves. This example plays that against a real server and
checks, at each step, what every person and agent sees.

```sh
cargo build --release
python3 examples/team/run.py          # a few seconds; ends in PASS
```

It needs Python 3.9 or later and `git`. It uses no network, no account and no model, and
its root is a temporary folder: `--keep <new folder>` leaves it for you to look at. The
people, the notes and the organisation are invented.

**This is for one trusted machine.** Read [what local identities do not
do](#local-identities-assume-a-trusted-machine) before you rely on it with a colleague.

## What it shows

There are two people, Alice and Bob, and a team, `platform`. `alice-assistant` is Alice's
personal agent. `release-bot` belongs to the team, and can work for either of them or as
itself. Only `exograph.toml` changes between the stages:
[alone](config/1-alone.toml), [the team](config/2-team.toml) and
[after Alice left](config/3-alice-left.toml). Each caller gets a server process of its own.

```text
1. Alice alone
  alice's own      person:alice > agent:alice-assistant   no vault     -> person/alice
  refused          person:alice > agent:alice-assistant   vault given  -> team/platform

  caller                                 sees
  person:alice                           alice's own
  person:alice > agent:alice-assistant   alice's own
  agent:alice-assistant                  nothing
  person:bob                             refused: person:bob is not under [people]
  agent:release-bot                      refused: agent "release-bot" is not listed under [agents]
  person:alice > agent:release-bot       refused: agent "release-bot" is not listed under [agents]
  person:bob > agent:release-bot         refused: person:bob is not under [people]
  person:bob > agent:alice-assistant     refused: person:bob is not under [people]

2. Bob, the team and its agent are added; every server is started again
  bob's own        person:bob                             no vault     -> person/bob
  the decision     person:alice > agent:alice-assistant   vault given  -> team/platform
  bob's addition   person:bob                             vault given  -> team/platform
  the bot's own    agent:release-bot                      no vault     -> agent/release-bot
  the bot for bob  person:bob > agent:release-bot         no vault     -> person/bob
  assistant's own  agent:alice-assistant                  no vault     -> agent/alice-assistant
  refused          person:bob                             vault given  -> person/alice
  refused          person:bob                             vault given  -> agent/release-bot
  refused          agent:alice-assistant                  vault given  -> team/platform

  caller                                 sees
  person:alice                           alice's own, the decision, bob's addition, the bot's own, assistant's own
  person:alice > agent:alice-assistant   alice's own, the decision, bob's addition, the bot's own, assistant's own
  agent:alice-assistant                  assistant's own
  person:bob                             bob's own, the decision, bob's addition, the bot's own, the bot for bob
  agent:release-bot                      the decision, bob's addition, the bot's own
  person:alice > agent:release-bot       alice's own, the decision, bob's addition, the bot's own, assistant's own
  person:bob > agent:release-bot         bob's own, the decision, bob's addition, the bot's own, the bot for bob
  person:bob > agent:alice-assistant     refused: an agent owned by a person acts only for that person

3. Alice leaves
  a server started before she left, until it is closed:
  person:alice > agent:alice-assistant   alice's own, the decision, bob's addition, the bot's own, assistant's own
  every server is started again:
  caller                                 sees
  person:alice                           refused: person:alice is not under [people]
  person:alice > agent:alice-assistant   refused: person:alice is not under [people]
  agent:alice-assistant                  refused: agent:alice-assistant is suspended
  person:bob                             bob's own, the decision, bob's addition, the bot's own, the bot for bob
  agent:release-bot                      the decision, bob's addition, the bot's own
  person:alice > agent:release-bot       refused: person:alice is not under [people]
  person:bob > agent:release-bot         bob's own, the decision, bob's addition, the bot's own, the bot for bob
  person:bob > agent:alice-assistant     refused: agent:alice-assistant is suspended
  refused          person:bob                             vault given  -> person/alice
  refused          agent:release-bot                      vault given  -> agent/alice-assistant

4. Bob replaces the decision
  the old line is still there, by person:alice > agent:alice-assistant, owned by person:alice

PASS
```

A caller such as `person:alice > agent:alice-assistant` is the agent working for Alice.
Three things to take from the output:

- **A line goes into the team's vault only if the write says so,** with
  `"vault": "team/platform"`. Without a `vault`, it goes to the own vault of whoever
  comes first in the caller. A person's vault is read by that person and by agents working
  for them. An agent's vault is also read by its owner, or by every person in the team that owns
  it. An agent started without `--for` works for nobody, so its lines go to its own vault.
- **What was shared stays, and stays Alice's.** After she leaves, the decision reads back
  with the same line id, author id, agent, person and owner, and no file in any vault has
  changed. When Bob later replaces it, the old line is still there under her name.
- **The team's agent sees what the person it works for sees**, private notes included. With
  `ceiling = ["org", "team"]` in its table it reaches only the organisation's vault and
  those of *all* that person's teams when it works for someone. A write without a `vault`
  is then refused, so it must name one, such as `"vault": "team/platform"`. Working as
  itself, it is not narrowed and still has its own vault.

## Do it on your own memory

On a memory that `exograph init` made, open its `exograph.toml`. It has a table
`[people.<your name>]` already: add the `teams` line inside that table, and do not add a
second table. For Alice it then reads:

```toml
[people.alice]
teams = ["platform"]
```

At the end of the file, add the second person, and an agent for the team if you want one:

```toml
[people.bob]
teams = ["platform"]

[agents.release-bot]
owner = "team:platform"
teams = ["platform"]
```

Then restart every client. Yours stay registered as they are. Bob's servers are started
with his own name: `exograph serve --root <folder> --as person:bob`, or
`--as agent:release-bot --for person:bob` for the team's agent working for him.

### When someone leaves

Before you remove them, you can [check that the next person can still open the evidence
behind shared decisions](../../scripts/handoff-coverage/README.md).

1. Remove their `[people.<name>]` table. To take them out of the team only, remove the team
   from their `teams` instead: they then keep their own notes and lose the team's.
2. **Close every server that is still running, and start again those you need.** A local
   server takes the people and teams from the file when it starts. Until it is closed, one
   that was started for Alice still reads and writes all she could.
3. Decide about their agents. One that is in a team passes to it (to the first, if it is in several), which can then
   read the agent's own vault. One in no team is suspended until you give it a new `owner`,
   as `alice-assistant` is here. The new owner reads the agent's own vault too.

Nothing is deleted. `vaults/person/alice` stays on disk and no server serves it. Do not give
the name to someone else: whoever is `[people.alice]` next gets those notes.

## Local identities assume a trusted machine

A local server believes the `--as` and `--for` it is started with, and `status` says so:
`identity_trust: local`. The rules above decide what it answers. They do not stop anyone:

- Bob can start a server `--as person:alice`, and be Alice.
- Every vault is plain files in one folder, open to whoever runs the server. Bob can read
  Alice's private notes with `cat`, before and after she leaves. The files are private to
  one account of the machine, so two people sharing a local memory share that account.
- Removing Alice from `exograph.toml` takes back no copy she has made.

So here "separate" means that notes do not mix and answers do not leak by accident. Use it
to try a team out, or where everyone at the machine may read everything on it.

**For people who should not read each other's notes, or who work on different machines, the
way is hosted mode, `exograph serve --http`, and it is a preview.** Each caller there has a
credential, and the server takes the identity from that alone. It has not run in a real
deployment, and it needs a proxy for TLS. This example does not run it. See the
[guide](../../docs/GUIDE.md#the-eight-tools) and sections 7.3 and 7.4 of the
[contract](../../docs/CONTRACT.md).

## How it is checked

What each caller must see is written by hand in [run.py](run.py), from the contract. Each
caller searches everything it may read, and also asks for every note by its place, for
concise answers and for detailed ones. The vaults the server names to it are compared too.
A refused write must leave every file as it was, and any refusal must read the same as for
a vault that does not exist. Author records are compared with the ones the contract's rule
for ids gives.

```sh
python3 examples/team/run_test.py     # about a minute, on a busy machine
```

It breaks the example in one way after another and expects the run to name each. It also
checks the output above, the edits above on a root that `init` made, the server that is
still running, and the other ways to leave. CI does not run either script.
