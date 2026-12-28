# One shared vault for a team of agents

A person, two builders and a reviewer keep their engineering decisions in one vault of a
hosted Exograph. Each has a credential of its own, so every line says who wrote it. This
folder has the config, a script that makes the root, and an example that plays the team
against a real server and fails if anyone is shown another person's private note.

It adds to the [self-hosted quickstart](../../docs/GUIDE.md#self-hosted-quickstart), which has
the parts left out here: the TLS proxy and connecting a real client. Hosted mode is a
preview.

## See it work

From the root of a checkout, with Rust, Git and Python 3.11 or later:

```sh
cargo build --release --locked --manifest-path rattle/rust/Cargo.toml -p exograph
python3 examples/hosted-team/run.py
```

The run takes a few seconds, on a temporary root and a loopback port. It needs no account and
no model, and prints no token. `--keep <new folder>` leaves the root for you to look at.

```text
1. The root
  made from the sample; then a person was added by hand, and a second bootstrap kept that

2. Who may read and write what, by the hosted status
  caller                           reads (+ and writes)
  person:dana                      agent/builder-one, agent/builder-two, agent/reviewer, +org, +person/dana, +team/engineering
  agent:builder-one                +agent/builder-one, +org, +team/engineering
  agent:builder-two                +agent/builder-two, +org, +team/engineering
  agent:reviewer                   +agent/reviewer, +org, +team/engineering
  person:dana > agent:reviewer     +org, +team/engineering
  person:omar                      +org, +person/omar

3. What each writes
  dana's own     person:dana                   no vault     -> person/dana
  omar's own     person:omar                   no vault     -> person/omar
  the design     agent:builder-one             vault given  -> team/engineering
  the change     agent:builder-two             vault given  -> team/engineering
  the review     person:dana > agent:reviewer  vault given  -> team/engineering
  one's scratch  agent:builder-one             no vault     -> agent/builder-one
  the notice     agent:builder-two             vault given  -> org
  refused        agent:builder-one             vault given  -> person/dana
  refused        agent:builder-one             vault given  -> agent/builder-two
  refused        person:dana > agent:reviewer  vault given  -> person/dana
  refused        person:dana > agent:reviewer  no vault     -> nowhere
  refused        person:dana                   vault given  -> agent/builder-one
  refused        person:omar                   vault given  -> team/engineering

4. What each reads
  person:dana                   dana's own, the design, the change, the review, one's scratch, the notice
  agent:builder-one             the design, the change, the review, one's scratch, the notice
  agent:builder-two             the design, the change, the review, the notice
  agent:reviewer                the design, the change, the review, the notice
  person:dana > agent:reviewer  the design, the change, the review, the notice
  person:omar                   omar's own, the notice

5. Who wrote the team's note, as builder-two reads it
  author              its owner         working for  line
  agent:builder-one   team:engineering  nobody       The release queue keeps one worker per region
  agent:builder-two   team:engineering  nobody       The release queue retries a job three times
  agent:reviewer      team:engineering  person:dana  Release the queue once the retry test passes

6. The same root again
  config, notes and credentials unchanged; after a restart the same credential reads the same

PASS
```

Omar is not in the sample. The run adds them by hand, as a person who has a credential and
is not in the team, to show where the team ends.

## Preview what an incoming teammate can check

After the release build above, try the preview before assigning the review.

```sh
python3 examples/hosted-team/preview.py
```

For an installed portable release, add `--binary "$(command -v exograph)"`. The preview
uses the same sample, credential and loopback client helpers as `run.py`. It creates its
own temporary home, root and local Git repository. It accepts no root, endpoint, token
or `--keep`. The writes, membership change and revocation affect only this example.

Dana reads a private note and an organization notice, then writes the team's queue
decision in the same MCP session. **Omar can read that decision and check the notice.
Only Dana can check the private input.** If a review depends on that input, ask Dana to
review it or provide a source approved for the team. A reviewer label or a client adapter
that hides write tools does nothing to reduce the credential's server rights.

```text
Configured intent for selected vaults (sample with Omar joining, then leaving)
caller                           Dana Omar One  Two  Team Org
person:dana                      RW   --   R-   R-   RW   RW
agent:builder-one                --   --   RW   --   RW   RW
agent:builder-two                --   --   --   RW   RW   RW
agent:reviewer                   --   --   --   --   RW   RW
person:dana > agent:reviewer     --   --   --   --   RW   RW
person:omar                      --   RW   R-   R-   RW   RW
person:omar after removal        --   RW   --   --   --   RW

Observed with credentials (read / write)
caller                           Dana Omar One  Two  Team Org evidence    code
person:dana                      RW   --   R-   R-   RW   RW  org+private yes
agent:builder-one                --   --   RW   --   RW   RW  org         yes
agent:builder-two                --   --   --   RW   RW   RW  org         yes
agent:reviewer                   --   --   --   --   RW   RW  org         yes
person:dana > agent:reviewer     --   --   --   --   RW   RW  org         yes
person:omar                      --   RW   R-   R-   RW   RW  org         yes
person:omar after removal        --   RW   --   --   --   RW  n/a         yes
person:omar after revocation  HTTP 401

PASS
```

- **Dana and Omar** are personal vaults. **One and Two** are the builders' own vaults.
  Both builders have the same team owner and separate credentials. People in the team
  can read both vaults. Each builder can read and write only its own of the two.
- **Team** holds the decision and **Org** holds the notice. The first table is what we
  expect from the sample and the membership change. The second uses real calls after
  checking the credential chain and comparing hosted `status` with those expectations.
  `R` means the known note and checksum came back. `W` means a separate scratch
  `note_append` succeeded and the same caller read it back. A dash in the first position
  means the seeded note was out of view (`not_found`). A second-position dash means
  the server refused the write.
- **Evidence** checks the decision line's outgoing `links` of kind `evidence` against the
  exact versions that caller could read. These record what the writer read, without
  proving it supports the decision. `org` reports just the visible notice. `n/a` means
  the decision itself was out of view. **Code** is a separate read of a small file
  indexed from local Git. Even a nonmember with a valid credential can read it.
- The final two rows reuse Omar's open session. Removing team membership leaves the
  personal and organization vaults available. Revoking the credential then produces
  HTTP 401. In general that response alone cannot tell you why authentication failed.

The preview exits nonzero on a mismatch or incomplete check. `?` marks an inconclusive
probe, such as a missing expected link or an unavailable code file. It prints no note
contents, paths, tokens or raw server errors. On a real root a hidden and a missing note
give the same answer. An absent link cannot establish that no other evidence exists.
This rehearsal covers only the invented fixtures. It cannot assess a deployment.

## Before removing a person

Can Omar finish Dana's work if he can read the evidence? Try the disposable test
after the release build. It runs the [departure preview](departure_preview.py)
against a temporary hosted team.

```sh
python3 examples/hosted-team/test_departure_preview.py -v
```

Omar reads the builder's test note but cannot write there. Like Lee, he can
write to the team vault. The team's private plan lists only Lee in `finishers`
for the two open items. One also needs an independent review. Jo can cover it until Jo
becomes a participant. The test compares the config, credentials and vault
files before and after each preview. The server can still maintain its index,
event log and Git history.

### Check one work note

Run this **before** any account change. Use a trusted checkout and a local
hosted server whose loopback listener you control. Only an operator authorized
for the plan and each session should run the check or see the report.

1. Use a dedicated team note following the [work convention](../team/README.md#who-takes-the-next-decision).
   A current `stated` question or approval request begins with an explicit
   owner, for example `Owner person:dana Which day?`. A mention or author
   stamp gives nobody a duty. Supersede a line to close or withdraw it.
   Assignments and approvals alone leave it open.
2. Use detailed `read` in an authorized session to get the work note location,
   checksum and line IDs. In `duties`, use **only the departing person's
   current open question and approval-request IDs**. Any other key, including
   a closed line or another person's open line, makes the plan unavailable.
   You can start with `"duties": {}` to list the matching lines. Omitted
   duties still appear with unknown checks. Check the evidence and roles with
   the team. Prepare a private JSON plan outside the checkout. Replace the
   example IDs and checksums below. Pin each required evidence note to its own exact
   location and checksum. Use only references approved for this check.
   The visible evidence links in the incoming teammate preview can omit
   private sources. Never assume they list everything required. The example
   below is for an `approval-request`. For a `question`, include only
   `finishers` and `evidence` under the line ID.

```json
{
  "organisation": "acme",
  "vault": "team/engineering",
  "note": "notes/work.md",
  "checksum": "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
  "duties": {
    "0123456789ab": {
      "finishers": ["person:lee"],
      "evidence": [{
        "vault": "agent/builder-one", "note": "notes/test.md",
        "checksum": "sha256:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
      }],
      "participants": [],
      "reviewers": ["person:dana", "person:lee", "person:jo"]
    }
  }
}
```

3. List the people authorized to finish each item. For an `approval-request`
   also list all participants and authorized reviewers. Include anyone who
   influenced the choice, including people responsible for agents. Use
   lowercase canonical person IDs. An empty list of people explicitly means
   nobody. Omit a list if you cannot confirm its membership. Keep the
   plan under the team's control. The server cannot attest to these roles.
4. Supply the candidate's credential in `EXOGRAPH_TOKEN`. For each available
   reviewer, repeat `--reviewer` with their ID and the **name** of a different
   environment variable holding their credential. Use separately authorized
   short-lived credentials from a secret manager. Keep tokens out of arguments,
   the plan and logs. Never take the port or plan from a submission.

```sh
python3 -I -B examples/hosted-team/departure_preview.py \
  --port "$PORT" --plan "$PLAN" --departing person:dana --candidate person:lee \
  --reviewer person:jo EDITOR_TOKEN
```

The preview opens and closes MCP sessions and calls only the `status` and
`read` tools. Each person needs a direct credential for the expected
organization. The JSON `items` cover only this departing
person's current work in this one note, identified by line ID.

| Check | What qualifies |
| --- | --- |
| `evidence` | The candidate can read every required note at the pinned version. An out-of-scope vault gives `no`. A missing note within reach, a changed checksum or an omitted or empty evidence list gives `unknown`. |
| `authority` | The candidate is in `finishers` and can write the team vault. This grants no rights. |
| `independent_review` | An eligible reviewer other than the departing person, candidate, author or a participant can write the team vault and independently read the work and evidence. Questions say `not_required`. |

**Check the JSON even on exit 0.** Only `status: "reviewed"` with an empty
`checklist` indicates no known gap within this scope.
For each line in `checklist`, find cover for `uncovered` checks and investigate
`verify` checks with the relevant people. A missing grant list, uncertain
authorship or an unverified remaining reviewer can leave checks unknown.
Exit 0 means `reviewed`, **including known gaps**. Exit 1 means `incomplete`
with unknown checks, or `unavailable` without an inventory, for example after
a changed or partial work read, an inaccessible work note or an invalid plan
(including a malformed evidence reference or `null` in place of an array).
An out-of-range port also returns `unavailable`. Exit 2 means the argument
parser rejected the command, for example because a required flag was missing.

An empty checklist says nothing about other notes, hidden work or duties
where the person only reviewed. Use small notes, full dates without effective
intervals and direct human authors for approval requests. The preview checks
current sessions in sequence. It cannot predict future permissions, prove
consent, validate the plan's completeness or decide whether a source supports
the work. Recheck after changes. Arrange any handoff and credential changes
separately.

## Make your own root

Copy [exograph.toml](exograph.toml), put your names in it, and give it to the script. Run it on
the server, as the account that will run Exograph:

```sh
python3 examples/hosted-team/bootstrap.py --root shared --config my-team.toml
```

Without `--config` it uses the sample, and prints:

```text
made shared/exograph.toml
  caller                           reads (+ and writes)
  person:dana                      agent/builder-one, agent/builder-two, agent/reviewer, +org, +person/dana, +team/engineering
  agent:builder-one                +agent/builder-one, +org, +team/engineering
  agent:builder-two                +agent/builder-two, +org, +team/engineering
  agent:reviewer                   +agent/reviewer, +org, +team/engineering
  person:dana > agent:builder-one  +org, +team/engineering
  person:dana > agent:builder-two  +org, +team/engineering
  person:dana > agent:reviewer     +org, +team/engineering
repositories: none
```

- **A missing or empty folder** becomes a root: the folder with mode 700, and in it the config
  with mode 600. The binary has to accept the config first.
- **In a root that exists nothing is written.** The script checks it and prints the same
  table, from the config that is there. To change a root, edit its `exograph.toml`.
- **It refuses,** with status 1, a folder that other accounts can open, one that belongs to
  another account, a link, a folder of other files, a config the binary does not accept, and a
  root with a damaged credential file. It does not check the notes.

Then issue one credential for each client, in a private terminal. Each command prints its token
once. Give it to that client alone, through a secret manager.

```sh
exograph credential issue --root shared --as person:dana --expires 30d
exograph credential issue --root shared --as agent:builder-one --expires 30d
exograph credential issue --root shared --as agent:builder-two --expires 30d
exograph credential issue --root shared --as agent:reviewer --expires 30d
exograph credential issue --root shared --as agent:reviewer --for person:dana --expires 30d
```

`exograph` is the binary built above, `rattle/rust/target/release/exograph`. The last command is
for a reviewer that Dana starts; the one before it is for a reviewer that works by itself.
Go on with [step 3 of the quickstart](../../docs/GUIDE.md#self-hosted-quickstart). In each
client, call `status` first: `server.chain` says who the server takes it for, and
`server.write_vaults` where it may write.

## Author, owner, and whom the work is for

| | Says | Comes from |
|---|---|---|
| Author | Who wrote the line: `agent:reviewer` | the last name in the credential's chain |
| Owner | Who answers for that agent: `team:engineering` | `owner` in `exograph.toml`, as it was at the time of writing |
| Working for | Who asked for the work: `person:dana`, or nobody | the first name in the chain, when the chain has more than one |

- **The team owns the agents, so they stay when a person leaves.** A team never writes.
- **Give no two clients one credential.** The server would take them for one author.
- **Owning is not belonging.** An agent working by itself reaches the vaults in its `teams`. The
  sample gives both.
- **Read the whole chain, not the stamp alone.** The stamp in the text, `(by:reviewer@...)`, has
  only the author's name. A builder may exchange its token for one in which the reviewer works
  for it. A line written with that says `reviewer` in the stamp, and
  `agent:builder-one > agent:reviewer` in the chain that a detailed `read` gives.

## Who can read and write what

The table that `bootstrap.py` prints is the whole of it. What is easily missed:

- **A line goes to the team only if the write says `"vault": "team/engineering"`.** Without a
  `vault` it goes to the caller's own: the person's, or the agent's when it works by itself. A
  reviewer working for Dana has none here, and is refused.
- **`org` is open to every person and agent in the config,** to read and to write, for people
  outside the team too. There is no setting that makes it read-only. Only an agent working for
  somebody can be kept out of it, by its `ceiling`.
- **An agent's own vault is not private from the team.** Every person in the team that owns the
  agent reads it. They cannot write to it, and the other agents do not see it.
- **An agent working for a person would see that person's private notes** without the `ceiling` in
  the sample. Keep that line in every agent you add.
- **There are no roles inside a vault.** Whoever reads the team's vault may add to it, the
  reviewer included. Nobody can change or delete a line through the server.
- **Whoever can open the files on the server reads everything,** private notes included, and what
  was searched for, which `index/` keeps for a while.

### Code has no such limits

The sample mirrors no repository. **Every credential of a root reads all the code, commits and
diffs that the root has indexed**, whatever its team. So list only public repositories, each by
name:

```toml
[[repo]]
url = "https://github.com/BurntSushi/memchr.git"
```

Exograph does not check that a repository is public. Run the server under an account that has no
Git credentials, so that a private one added by mistake cannot be cloned. `bootstrap.py` names
every repository in the config, and `exograph repo remove` takes one out; its mirror stays on
disk under `mirrors/` until you delete it. For code with another audience, use another root.

## How it is checked

What each caller may read and write is written by hand in [run.py](run.py), from sections 7.1
and 7.3 of the [contract](../../docs/CONTRACT.md), and compared with the hosted `status`, with
what each search and read gives, and with which writes are refused. What a caller may not reach
must answer as if it did not exist.

```sh
python3 examples/hosted-team/test_hosted_team.py
python3 examples/hosted-team/test_preview.py
python3 examples/hosted-team/test_departure_preview.py -v
```

The tests break one thing at a time, such as an agent without its ceiling or two agents with one
credential, and expect the run to name it. They also check the output above, that a root which
exists is left alone, and what this page says of code, `org` and exchanged tokens. CI does not
run them.

Not covered: the TLS proxy, a real client, expiry, writers that race, and moving
notes in from elsewhere.
