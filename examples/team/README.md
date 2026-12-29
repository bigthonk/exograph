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

### Who takes the next decision?

If you don't know which notes to review, [find the open work first](#find-open-work-across-team-notes).

Run [departure.py](departure.py) before changing the team and again after restarting
the servers. Bob can review one shared work note as himself. The command starts a
fresh local session, checks `status` and asks for a detailed `read` of that note only.
It never writes an observation, changes permissions or follows a source into another
note. The server can still maintain its index.

1. Use a dedicated team note, for example `notes/work.md` in `team/platform`.
   Through the usual authorised `note_append` workflow, record a `stated` observation
   of category `question` with text like `Owner person:alice Which day can we deploy?`
   or `approval-request` with text like `Owner person:alice Release the June build`.
   Cite the shared evidence as usual. Only that explicit prefix assigns responsibility.
   A question Bob wrote can belong to Alice. A mention of Alice assigns her nothing.
   Keep private details out of the shared note.
2. Review without any grants first. Use each returned `line_id` to check the
   original words, author and evidence in the team note. If team policy allows
   Bob to take a particular item, rerun with `--allow person:bob=LINE_ID` for
   that item. Repeat the flag for other items. Supply at most one person per
   work line. Remove grants for closed items. The example id below stands for
   one actual id from the first run.

   ```sh
   python3 examples/team/departure.py --binary target/release/exograph \
     --root "$ROOT" --as person:bob --departing person:alice \
     --vault team/platform --note notes/work.md --allow person:bob=0123456789ab
   ```

3. A `candidate` is a preview. The named caller must have team write access,
   be different from the departing person and have the supplied grant. Without
   a grant the item says `authority: missing`. A caller who fails the other checks
   sees `authority: ineligible`. Review each candidate in their own session.
   The flags describe a trusted policy for this one note. They confer no rights.
4. If Bob accepts, he records a new `assignment` observation in that note with
   text `Take 0123456789ab`. Rerun with the same grant. For an approval request
   the report still says `approval: required`. Only after reviewing the evidence
   and deciding to approve does Bob record an `approval` with text
   `Approve 123456789abc`, substituting the **assignment** id returned by the
   rerun. Both lines require Bob acting alone, `provenance: "stated"`,
   `unsourced: "team review"` for his direct statements and the default date.
   An old approval or one by his agent cannot count. A matching later line gives
   `approval: recorded` and its id. This records consent to that assignment's
   request only. It does not establish source access or authorise a deployment.
5. Keep the original lines. Close or withdraw an item with an ordinary
   `supersedes` observation pointing to it, as in step 4 of the walkthrough.
   Until then the item stays in the review with any matching assignment and
   approval. Start a new request for changed work or a new round of consent.

Exit 0 means a complete review of this convention. An empty `items` list means
no matching open lines in this note. Exit 1 with `unavailable` covers refused
sessions and absent or inaccessible notes alike. `incomplete` also exits 1, for
example on a truncated read, a grant outside the open set, an ambiguous id,
two active assignments by the candidate or a question without an owner.
Exit 2 indicates invalid arguments.

Use a small append-only note, lowercase person and team names and full dates
without effective intervals. The review uses local days and note order. It
cannot discover work in other notes, infer consent from prose, verify the policy
or tell whether someone has actually left. Check unresolved or private sources
separately with the appropriate people. Local trust limits below still apply.

The [departure test](#how-it-is-checked) plays the complete handoff, including
the separate writes, in temporary homes.

### Who took this work?

After the writes above, give the next assistant the team vault, note and
**original work line id**. Run [assignment.py](assignment.py) with the current
team policy. For example, replace the sample id with the one from Bob's review.

```sh
WORK=0123456789ab
python3 examples/team/assignment.py --binary target/release/exograph \
  --root "$ROOT" --as agent:release-bot --for person:bob \
  --vault team/platform --note notes/work.md --work "$WORK" \
  --allow "person:bob=$WORK"
```

Bob can also run this as `--as person:bob` alone. For a longer chain, give
`--for` once per earlier identity, in order. Each lookup starts a fresh
local client as the reader, checks its chain and reach with `status`, and
requests one detailed team note. It never switches to the claimant's identity,
follows links, writes a note or changes permissions. The server can maintain
its index. The reader can be an agent. Only a person acting alone can take
the work or approve it.

Supply a grant for each person authorised to take this work. If Cara also
has permission, add `--allow "person:cara=$WORK"`. The flags attest to policy
for this note and work, including eligibility to write. Check that policy
beforehand. The example cannot check another person's current membership,
authenticate a local caller or detect a stale grant. Withdraw an obsolete
assignment with `supersedes` before relying on its replacement.

Exit 0 means the lookup completed. Only JSON `status` of `accepted` confirms
the transfer and any required consent. The `work` citation identifies the
line naming the original `owner`. Citations use `vault/note#^line_id`.

| Status | What the assistant can say |
| --- | --- |
| `pending` | Nobody has taken it, or the named `assignee` took it but still owes approval. |
| `disputed` | Several live assignments overlap. Check the cited `assignments` with the team. Even a later approval cannot break a tie. |
| `accepted` | One live `assignment` identifies the assignee. For an approval request, `approval` cites that person's later consent to this exact assignment. A question needs only the assignment. |
| `revoked` | The cited work, assignment or approval ended. Withdrawing approval alone leaves the assignment in place. |

Use the append order and exact statements above. Once conflicts are resolved,
only the surviving assignment counts. The latest matching approval controls,
including its withdrawal. The lookup also recognises full-day effective dates
and intervals with an exclusive end, using the local day. A same-note
withdrawal takes effect on its start day, even within an interval. Use default
dates for compatibility with the departure preview. Keep the whole history
in this one append-only note. A grant or a citation alone cannot approve a
release.

Exit 1 means abstain. `unavailable` covers refused sessions and absent or
inaccessible notes alike. `missing` means a complete read had no work line
with that id, even if it identifies an assignment. `incomplete` includes
no grants, a partial read, ambiguous ids or unclear validity. It also
covers a missing grant for any live claimant or, if none survives, for
the last withdrawn assignment. Exit 2 means bad arguments, including a
grant for a different work id.

### Find open work across team notes

After restarting the server with the new membership, Bob can check all the
shared notes in a team for work explicitly assigned to Alice. Repeat
`--vault` for each additional team he can read. There is no default scope.

```sh
python3 examples/team/inventory.py --binary target/release/exograph \
  --root "$ROOT" --as person:bob --departing person:alice --vault team/platform
```

Start without grants. Each item cites the original `work`, for example
`team/platform/notes/work.md#^0123456789ab`. Use its vault, note and line id
in [the departure review](#who-takes-the-next-decision). Check policy before
supplying a grant. To reconcile transfers in bulk, rerun the inventory with
`--allow 'person:bob=team/platform/notes/work.md#^0123456789ab'`, substituting
the actual citation. Repeat for each authorised replacement on each open line.
Remove stale grants and check policy again after a move.

The list covers current `question` and `approval-request` lines with the
original `Owner` prefix above. A repeated reference adds no work. The
[assignment rules](#who-took-this-work) apply in the original note. A
withdrawal can also come from another note in the same team when its exact
pointer resolves. Use the inventory for those withdrawals. The single-note
`assignment.py` reports `incomplete` when it needs a second note to check one.
A grant covers just one vault, path and id. A question
leaves the list after a verified transfer. An approval request also needs
the new assignee's own subsequent approval of that exact assignment. Closing
the work itself removes either kind.

Review `pending`, `disputed` and `revoked` items with the team. An
`unverified` item needs policy for a claimant before the transfer can be
confirmed. An assignment alone never conveys consent. The command makes
no writes and follows no sources. It checks local identity and access with
`status`, pages `search` for work and supersessions only in the selected
teams, then checks each hit against a detailed `read`. Use a quiet, indexed
root and the append-only convention above. The calls share no snapshot.

Exit 0 means the scan is `complete`. Check `items` even on success. Only an
empty list means no outstanding handoffs under this convention.
Exit 1 with `unavailable` means the session or a
selected team was unavailable. Exit 1 with `incomplete` withholds the list
on missing coverage, including a page limit, a cut response, inconsistent
locations, an ownerless question or a stale grant. Skipped files reported
by `status` also block the scan because that count spans the caller's reach.
Exit 2 means invalid arguments.

The defaults are `--page-size 50 --max-pages 20`. Use up to 200 hits per
page, 100 pages and 16 named teams. At most 100 distinct notes are read,
each up to 2,000 lines. Use simple relative Markdown paths as in the
departure review. Split large scans by team and keep individual notes small.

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
python3 examples/team/departure_test.py -v
python3 examples/team/assignment_test.py -v
python3 examples/team/inventory_test.py -v
```

The first test script breaks the example in one way after another and expects the run to name each. It also
checks the output above, the edits above on a root that `init` made, the server that is
still running, and the other ways to leave. The second checks Bob's review and
an outsider's before and after departure, a fresh approval and an index rebuild.
The third replays competing claims, replacement, expiry and withdrawn consent
through a returning assistant in temporary homes. The fourth finds an approval
request on page two, checks a move and a withdrawal across notes, and compares the
member, outsider and capped scans.
CI does not run these scripts.

All four default to the release binary built at the top of this page.
To try the handoff tests with the portable rewrite instead, run these commands
below from the repository root. For the walkthrough or the review, pass
`--binary rattle/rust/target/debug/exograph` to use that build.

```sh
cargo build --manifest-path rattle/rust/Cargo.toml --locked -p exograph
EXOGRAPH_BINARY=rattle/rust/target/debug/exograph python3 examples/team/departure_test.py -v
EXOGRAPH_BINARY=rattle/rust/target/debug/exograph python3 examples/team/assignment_test.py -v
EXOGRAPH_BINARY=rattle/rust/target/debug/exograph python3 examples/team/inventory_test.py -v
```
