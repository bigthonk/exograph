# Use the hosted action check beside search in a fresh client

Your client is connected to a hosted Exograph and can `search`. Before the first action
that rests on what it found, you want to know whether the lines it relied on still hold.
The optional [action check](../../examples/action-check/README.md#as-an-optional-mcp-tool)
answers that. It is not part of the `exograph` binary. This page says which process
provides it, what to keep while you search, how to call it and when to stop.

Everything here is invented: the server `memory.example.org`, the organisation
`juniper-works`, Alice who records a launch day, and Bob whose assistant `agent:codex`
takes over. The [smoke example](hosted-action-check/README.md) replays every JSON block
of this page on a disposable service on your own machine. Inside the blocks, a name in
angle brackets stands for an id, a checksum or a day that may differ from run to run. The
first one you will meet is the line id of the decision.

## Which process answers what

| Question | Who answers | How |
| --- | --- | --- |
| **Retrieval.** What does the memory say? | The hosted service, at its `/mcp` URL | `status`, `search`, `read` and its other tools, under the caller's credential |
| **Evidence check.** Do the lines I kept still stand? | The companion, a second process that your client starts on your machine | One tool, `action_check`. It opens a session of its own with the same service and credential, calls only `status` and `read`, and compares the answers with the references you kept |
| **Authorization.** May this action be taken? | Neither. Whoever approves the action | `proceed` is not permission. The companion records none and runs nothing |

The hosted service does not offer `action_check`, and neither does `exograph serve`.
Asked for it, the service answers with the tool error `invalid_argument`. That is an
error, not the result of a check.

Neither connection uses a local binary. The client speaks HTTP to the URL, and so does
the companion. An `exograph` on your PATH takes no part, and its version says nothing
about the service. `server.version` in the hosted `status` answer does.

## What the companion needs

- **A source checkout.** A release archive holds the binary, its licences and a README,
  and no examples. Use a checkout that has `examples/action-check/server.py`. `main` has
  it. The tag `v0.2.0` does not.
- **Two folders of it**, side by side as in the checkout: `examples/action-check/` and
  `examples/hosted-smoke/`. The first imports its HTTP client from the second. Nothing
  is built.
- **Python 3.9 or later** as `python3`. It uses the standard library only.
- **The receiver's token** in the environment variable `EXOGRAPH_TOKEN` of the companion
  process. Keep it out of the configuration file, the handoff, prompts and arguments.

```sh
git clone https://github.com/bigthonk/exograph.git /path/to/exograph-checkout
python3 /path/to/exograph-checkout/examples/action-check/server.py --help
```

## The two-server configuration

Start from a client with no MCP servers and add two entries. This is the JSON form with
`mcpServers`. Put your own URL, identity chain, vault, action and checkout path where
the invented ones are.

<!-- block: config -->
```json
{
  "mcpServers": {
    "exograph": {
      "type": "http",
      "url": "https://memory.example.org/mcp",
      "headers": {"Authorization": "Bearer ${EXOGRAPH_TOKEN}"}
    },
    "action-check": {
      "command": "python3",
      "args": ["/path/to/exograph-checkout/examples/action-check/server.py",
               "--server", "https://memory.example.org/mcp",
               "--expect", "person:bob > agent:codex",
               "--vault", "team/juniper",
               "--scope", "schedule Juniper launch"],
      "env": {"EXOGRAPH_TOKEN": "${EXOGRAPH_TOKEN}"}
    }
  }
}
```

A client that knows `${NAME}`, as Claude Code does, replaces `${EXOGRAPH_TOKEN}` from its
own environment when it starts a server, so the file holds no token. Start the client from
a secret manager that sets the variable for that process. If your client has another way
to pass a secret on, use that, and still keep the token out of the file. The same two
entries for Codex, in its `config.toml`:

```toml
[mcp_servers.exograph]
url = "https://memory.example.org/mcp"
bearer_token_env_var = "EXOGRAPH_TOKEN"

[mcp_servers.action-check]
command = "python3"
args = ["/path/to/exograph-checkout/examples/action-check/server.py",
        "--server", "https://memory.example.org/mcp",
        "--expect", "person:bob > agent:codex",
        "--vault", "team/juniper",
        "--scope", "schedule Juniper launch"]
env_vars = ["EXOGRAPH_TOKEN"]
```

The companion's four flags are the receiver's own settings. `--server` is the URL of the
first entry. `--expect` is the receiver's identity chain, in the order of
`status.server.chain`. `--vault` is the one vault of the evidence and `--scope` the exact
action. A handoff cannot change them. One entry serves one caller, vault and action.

After a restart the client lists the tools of each entry. Only the second has
`action_check`:

<!-- block: tools -->
```json
{
  "exograph": ["search", "read", "symbol", "map", "history", "links", "note_append", "status"],
  "action-check": ["action_check"]
}
```

A listed `action_check` shows that the companion started. It does not show that the
companion has a token. Without `env` or `env_vars`, a client may start it with no
`EXOGRAPH_TOKEN`, and then every check answers [`unavailable`](#when-to-stop).

## Keep the references while you search

These are the search and read steps of the
[memory workflow](../../examples/memory-workflow/WORKFLOW.md#when-a-task-starts), on the
hosted connection. What is new is what you keep from each answer.

**1. Check who you are.** Call `status` with `{}`. The answer holds more than this part:

<!-- block: status -->
```json
{
  "server": {
    "identity_trust": "credential",
    "chain": ["person:bob", "agent:codex"],
    "principal": "juniper-works",
    "vaults": ["agent/codex", "org", "person/bob", "team/juniper"]
  }
}
```

Keep `server.principal`, the organisation, and the exact URL you are connected to.

**2. Search.** Call `search` with

<!-- block: search -->
```json
{"query": "Juniper launch day", "scope": ["notes"], "vault": ["team/juniper"],
 "limit": 5, "verbosity": "detailed"}
```

One line answers. Of the answer, this is each hit's place and what says that the search
finished:

<!-- block: found -->
```json
{
  "hits": [
    {"loc": {"vault": "team/juniper", "note": "decisions/juniper-launch.md", "lines": [12, 12],
             "line_id": "<decision-line>", "checksum": "sha256:<launch-note>"}}
  ],
  "more": false,
  "vaults": ["team/juniper"]
}
```

**3. Read the line in detail.** Call `read` with the hit's vault, note and lines:

<!-- block: read -->
```json
{"vault": "team/juniper", "note": "decisions/juniper-launch.md", "lines": [12, 12],
 "verbosity": "detailed"}
```

<!-- block: line -->
```json
{
  "lines": [
    {
      "loc": {"vault": "team/juniper", "note": "decisions/juniper-launch.md", "lines": [12, 12],
              "line_id": "<decision-line>", "checksum": "sha256:<launch-note>"},
      "category": "decision",
      "provenance": "stated",
      "valid": {"from": "2026-12-01"},
      "sources": [{"target": "Juniper sync 2026-12-01", "at": "m2", "resolved": true}]
    }
  ],
  "text": "- [decision] The Juniper launch day is Thursday #stated (by:claude-code@<author-id> <written-day>) src:[[Juniper sync 2026-12-01]] @m2 (2026-12-01)\n",
  "truncated": false
}
```

The line holds today: it has a start, no end and no `superseded_by`. Keep `lines[0].loc`
exactly as it came. It is the reference to this observation.

**4. Read the source it cites, whole.** Call `read` with the vault and the `target` of
the line's source:

<!-- block: source -->
```json
{"vault": "team/juniper", "note": "Juniper sync 2026-12-01"}
```

<!-- block: source-loc -->
```json
{
  "loc": {"vault": "team/juniper", "note": "sources/meetings/juniper-sync-2026-12-01.md",
          "checksum": "sha256:<meeting-source>"},
  "truncated": false
}
```

If you rely on the source, keep this `loc` too. It names the whole file and has no lines.

**5. Save the handoff.** Put the references, unchanged and in one object, with the URL,
the organisation and the exact action. Save it where the receiver's later session can read
it, for example a file that only its owner can read.

<!-- block: handoff -->
```json
{
  "server": "https://memory.example.org/mcp",
  "organisation": "juniper-works",
  "scope": "schedule Juniper launch",
  "evidence": [
    {"vault": "team/juniper", "note": "decisions/juniper-launch.md", "lines": [12, 12],
     "line_id": "<decision-line>", "checksum": "sha256:<launch-note>"},
    {"vault": "team/juniper", "note": "sources/meetings/juniper-sync-2026-12-01.md",
     "checksum": "sha256:<meeting-source>"}
  ]
}
```

The handoff may also hold `expires`, a day from which the handoff as a whole asks for
review, whatever its references say.

These are the original references. Do not read them again at check time and save the
new ones: the check compares what you relied on then with what the service says now. With
references taken at check time, a file that changed in between would go unnoticed. The
handoff holds no token, and nothing in it can choose the server, the caller, the vault or
the action.

## Check before the first action

Just before acting, call `action_check` with the action you are about to take and the
saved handoff, unchanged:

<!-- block: call -->
```json
{
  "action": "schedule Juniper launch",
  "handoff": {
    "server": "https://memory.example.org/mcp",
    "organisation": "juniper-works",
    "scope": "schedule Juniper launch",
    "evidence": [
      {"vault": "team/juniper", "note": "decisions/juniper-launch.md", "lines": [12, 12],
       "line_id": "<decision-line>", "checksum": "sha256:<launch-note>"},
      {"vault": "team/juniper", "note": "sources/meetings/juniper-sync-2026-12-01.md",
       "checksum": "sha256:<meeting-source>"}
    ]
  }
}
```

While nothing has changed, the answer is

<!-- block: proceed -->
```json
{
  "status": "proceed",
  "changes": [],
  "action": "schedule Juniper launch",
  "revisions": [
    {"vault": "team/juniper", "note": "decisions/juniper-launch.md", "lines": [12, 12],
     "line_id": "<decision-line>", "checksum": "sha256:<launch-note>"},
    {"vault": "team/juniper", "note": "sources/meetings/juniper-sync-2026-12-01.md",
     "checksum": "sha256:<meeting-source>"}
  ]
}
```

Compare `action` and `revisions` with what you saved, in order. Then go on to the
action's own approval.

Now Alice moves the launch to Friday in **another note**, `changes.md`. The launch note
keeps its checksum, so comparing checksums would not show it. The same call with the same
saved handoff answers

<!-- block: review -->
```json
{
  "status": "review",
  "changes": [
    {
      "ref": {"vault": "team/juniper", "note": "decisions/juniper-launch.md", "lines": [12, 12],
              "line_id": "<decision-line>", "checksum": "sha256:<launch-note>"},
      "reasons": ["superseded", "expired"],
      "superseded_by": [
        {"vault": "team/juniper", "note": "changes.md", "lines": [12, 12],
         "line_id": "<correction-line>", "checksum": "sha256:<changes-note>"}
      ]
    }
  ],
  "action": "schedule Juniper launch",
  "revisions": [
    {"vault": "team/juniper", "note": "decisions/juniper-launch.md", "lines": [12, 12],
     "line_id": "<decision-line>", "checksum": "sha256:<launch-note>"},
    {"vault": "team/juniper", "note": "sources/meetings/juniper-sync-2026-12-01.md",
     "checksum": "sha256:<meeting-source>"}
  ]
}
```

Stop. `ref` is your original reference and `superseded_by` is where the replacement is.
`expired` is there because the replacement is dated 2026-12-03, so the old line stopped
holding on that day. The answer gives places, not the new words. Go back to step 2, read the replacement, find
the line that holds today and save a new handoff before you decide again.

## When to stop

Only `proceed` lets you go on, and only to the action's own approval. Everything else is
a stop, but the stops do not mean the same.

| What you see | What it is | What it is not |
| --- | --- | --- |
| `proceed` | A result. The service answered completely and none of the [reasons](#reasons-for-review) applies to what you supplied | Permission, or a search for decisions you did not pin |
| `review` | A result. The service answered completely and at least one of the [reasons](#reasons-for-review) applies, to a reference or to the handoff as a whole. `changes` lists them | A verdict that the action is wrong, or proof that a note was edited. Reopen the evidence |
| `unavailable` | Missing data. The check could not finish | A result. It does not say that a correction exists, and it does not say that none does |
| No `action_check` among the tools | The check did not run | `proceed` |
| A tool error, or no answer | Unknown. The check may have run, and its outcome did not reach you | `proceed`, or a reason to act on what you remember |
| `search` finds nothing | Not found in the vaults this caller searched | Proof that nothing exists |

From the companion, `unavailable` always looks like this:

<!-- block: unavailable -->
```json
{"status": "unavailable", "changes": [], "reason": "cannot_verify"}
```

A reference to a file that is not there gives it. So does a reference into a vault other
than the companion's, such as Alice's own, and so does a companion started without a
token. The three answers are the same, so the answer does not say which it was, and it
withholds every partial result. In the walk above, one more reference to a file that is
not there turns the `review` into `unavailable`: the correction that was visible a moment
ago is no longer shown. Check the references, the access and the entry's `env`, then ask
again.

### Reasons for review

Each entry of `changes` has `reasons`, and `ref` when it is about one reference. The walk
above shows `superseded` and `expired`. The
[companion's tests](../../examples/action-check/README.md#reproduce) hold the others. A
reference without a line id, like the one of the source above, can only give `revision`.
When the file changed and the saved line is no longer where it was, `revision` is all the
entry says.

| Reason | When |
| --- | --- |
| `revision` | The file's checksum is no longer the saved one, even after an edit elsewhere in the file |
| `superseded` | The fresh detailed `read` of the line gives a `superseded_by` |
| `withdrawn` | The line's `valid.to` is before its `valid.from` |
| `not_yet_valid` | Today is before the line's `valid.from`, and the line is not `withdrawn` |
| `expired` | Today is on or after the line's `valid.to`, and the line is not `withdrawn` |
| `unresolved` | A source or a pointer of the line does not resolve |
| `drift` | A code anchor of the line reports drift |
| `handoff_expired` | Today is on or after the handoff's `expires`. This entry has no `ref` |

### Without the companion

**When the companion is absent**, the client lists the hosted tools and no `action_check`.
That happens when the second entry is missing, and when it is there but `python3` cannot
open `server.py` because there is no checkout at that path. `search` goes on working
either way. Stop and say that the evidence check is not set up and did not run. Do not
call the hosted service by that name, do not take a new `search` for the check, and do
not act on the saved lines. Either set the companion up, or go back through the workflow
and decide again from fresh detailed reads, which is a new decision and not this check.

## In the memory workflow

The [memory workflow](../../examples/memory-workflow/WORKFLOW.md) stays as it is, on the
hosted connection. The check adds three things to it:

| Workflow step | What to add |
| --- | --- |
| When a task starts, 1: check who you are | Keep the URL and `server.principal` |
| When a task starts, 4 and 5: find the line that holds today, say what it rests on | Keep `lines[i].loc` of each line you rely on, from its detailed `read`, and `loc` of each source you rely on, from a complete read |
| Before the first action | Call `action_check` with the action and the saved handoff, and stop on anything but `proceed` |

Nothing changes when a task ends. The check never writes, and `note_append` still needs
its own approval. To make an assistant do this, add the text below after the workflow in
the project's instruction file. It names no server, no person and no secret.

```markdown
### Before the first action that rests on hosted memory

1. While you search and read, keep the `loc` of each line you rely on from its detailed
   `read`, and the `loc` of each source you rely on from a complete read. Save them
   unchanged, with the server URL, `status.server.principal` and the exact action, as
   one handoff. Never put a token in it.
2. Just before acting, look for a tool named `action_check`. If there is none, stop.
   Say that the evidence check is not set up and did not run. Do not use `search` in
   its place and do not act on the saved lines.
3. Call `action_check` with the action and the saved handoff, unchanged.
   - `proceed`: the saved evidence stands. This is not permission. Compare `action`
     and `revisions` with what you saved, then ask for the action's own approval.
   - `review`: stop. Say which reasons it gives, reopen the evidence and decide again.
   - `unavailable`, an error or no answer: stop. Say that the check could not finish
     and that nothing is known. Do not say that nothing changed.
```

## Access boundaries

- The companion reads with the receiver's own credential and sees what that credential
  sees. It has no other access, and it never falls back to a local root.
- `--expect` must be the chain of that credential. A token of another person, given to
  get a fuller answer, makes every check `unavailable`.
- The handoff is data. Its `server` and `organisation` are compared with the launcher's
  settings and the service's answer, and a difference is `unavailable`.
- A reference outside the companion's one vault gives the same `unavailable` as one to a
  file that does not exist, so the check says nothing about notes elsewhere.
- The companion calls `status` and `read` and no tool that writes.

The [companion's tests](../../examples/action-check/README.md#reproduce) hold each of
these against a service with two credentials.

## Limits

- One companion entry checks one exact action in one vault for one caller. Another
  action needs another entry, or other flags and a restart.
- The check covers the references you saved, at most eight. It does not search for a
  newer decision that no saved line points to, and it does not read prose.
- `proceed` describes the moment of the check. A correction can land between the check
  and the action. Check again after a delay, and keep the action's own approval.
- No client is made to call the tool or to stop. The instruction text above asks an
  assistant to. Whether it does was not tried here.
- Plain HTTP is accepted only for a numeric loopback address with a port, as on the
  disposable service. Anything else is HTTPS with the system's trust store.
- The companion comes from a checkout, not from a release. The installer does not put
  it in place, and a release's checksums do not cover it.

The [companion's own limits](../../examples/action-check/README.md#limits) apply as well.

## What was tried

The [smoke example](hosted-action-check/README.md) starts from an empty configuration,
adds the two entries above, lists both servers' tools, walks steps 1 to 5 and gets
`proceed`, then `review` after the correction, for the one saved handoff. It also gets
`unavailable` all three ways and the stop without the companion. It uses a client of its own
making and no model.

Two real clients were also given the two entries in a fresh configuration folder of
their own, on 2026-12-29, without a model call. They only started and listed the
servers. No tool was called through them.

| Client | How | What it showed |
| --- | --- | --- |
| Claude Code 2.1.354 | `claude mcp add-json` for each JSON entry, then `claude mcp list` | Both entries connected, and the configuration kept `${EXOGRAPH_TOKEN}` unreplaced. With a `server.py` path that does not exist, the hosted entry connected and the companion failed to connect |
| Codex 0.179.0 | The TOML above, then `codex debug prompt-input` | Tools of both entries were offered. The companion received `EXOGRAPH_TOKEN` with `env_vars` and not without it. With a `server.py` path that does not exist, only the hosted entry's tools were offered |
