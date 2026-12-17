# Memory is stored per scope, identity comes from a credential, and agents are identities of their own

- Date: 2026-12-03
- Decided by: the owner, on the recommendations in `docs/landscape/reviews/2026-12.md`
  (decisions 1 to 3)
- Status: in effect for parts 1 and 2. Part 3 is accepted in outline; the owner asked
  for it to be thought through carefully. Open questions 1 to 4 were settled by the
  owner the same day; 5 to 7 are still open.
- Edited on 2026-12-11: the statements about other tools in parts 1 to 3 rested on probe
  runs that are not published. They were removed or reworded to what `docs/landscape/`
  cites from each project's own material. The decision is unchanged.

This note replaces the tenancy rule reopened in
`docs/decisions/2026-12-03-organisational-memory.md`.

## 1. One vault per scope

Memory is held in scopes: one per person (private), one per team, and one for the
organisation. Each scope is its own vault, and each vault is its own git repository.
One server process serves all the scopes a deployment holds and answers each request
from the scopes the caller may read.

Why: it keeps the truth in files in git, readable and rebuildable without loss. And a
private vault is a separate repository, so it can never be pushed or cloned along with a
shared one.

Consequences:

- Access is decided per scope, and so per repository. Finer control inside a scope
  (one secret line in a team vault) is not offered; such a line belongs in a narrower
  scope.
- Moving a fact to a wider scope is a new write in that scope that links back to the
  original line, not a move of the old one.
- Search answers from many scopes at once, so results must say which scope each hit
  came from.

## 2. Identity comes from a credential

Anything served to more than one person is served over HTTP, and the server takes the
caller's identity only from the credential it presents. No tool argument and no header
the caller chooses can set or change an author. `exograph serve --agent <name>` over
stdio stays for one person on their own machine, where the caller and the data owner
are the same.

Why: a name the caller chooses proves nothing about who is calling. mcp-memory-service
describes its own agent id that way, as a label of authorship and not a credential
(`docs/landscape/tools/mcp-memory-service.md`). Krimto, Cognee and PipesHub take identity
from a credential.

Consequences:

- The hosted mode moves from "later" into the first organisational release.
- The `author.harness_trust` field already distinguishes what the server knows from
  what the client claims; the identity fields become server-known in hosted mode.

## 3. Agents are identities of their own (in outline)

The owner's caution, in his words: "agents can be a child identity of a person, but an
agent might also be acting essentially autonomously within an organization. Agentic
identity is tricky."

So the recommendation that an agent be simply a child of a person is widened. The model
below separates three questions that "child identity" ran together: **who acted**,
**for whom**, and **who answers for it**.

### Identities

- **Person.** A human member of the organisation.
- **Agent.** A lasting identity of its own, with its own credentials. It is not a
  session and not a model: the same agent can change model, and the model is recorded
  on each write.
- **Team.** A group of people and agents. Teams own scopes and hold grants; a team never
  writes.

Every agent has an **owner**: a person or a team who is accountable for it, can see its
activity and can revoke it. There is no agent without an owner.

### Two ways an agent acts

- **On behalf of a person (delegated).** A person's coding assistant, or a team bot
  invoked by someone. The credential names both the agent and the person. The agent can
  reach only what **both** may reach: the person's scopes, cut down to the agent's own
  grants. A delegated agent never sees more than the person it acts for, and a person
  cannot use an agent to reach more than they could themselves.
- **As itself (autonomous).** A triage bot or a scheduled agent working for the
  organisation. It reaches what its own grants allow, through the teams it belongs to,
  and nothing of any person's private scope.

"On behalf of" belongs to the credential and the session, not to the agent: the same
team bot may act for Alice in the morning, for Bob in the afternoon, and as itself at
night. This is the shape of OAuth token exchange (RFC 8693), where a token names a
subject and, separately, the actor working for it.

### What every line records

- the agent or person who wrote it (the actor);
- the person it was written for, or none if the agent acted as itself;
- the agent's owner at the time of writing;
- whether the actor is a person or an agent, the model, and the harness;
- the credential's id;
- what the writer had been served in that session (the read-set, as today).

An answer can then say "written by triage-bot, acting for no one, owned by the platform
team", or "written by Alice's assistant for Alice".

### Open questions, to settle before the contract changes

1. **Chains. Settled:** when agent A, acting for Alice, calls agent B, the whole chain
   (Alice, A, B) is recorded, as RFC 8693 nests actors, and reach is cut down at every
   link.
2. **An autonomous agent's own memory. Settled:** an agent may have a private scope,
   and its owner may read it, since nobody else answers for it.
3. **Where a delegated agent may write.** Only into scopes the person may write to,
   further limited by the agent's own write grants? Or can a person allow an agent to
   read on their behalf but not write?
4. **When an owner leaves. Settled in outline:** if the agent belongs to a team,
   ownership passes to that team; if not, the agent is suspended until someone takes it
   over. Lines it wrote stay attributed to the owner at the time. The owner called this
   "an interesting problem": what happens to the agent's private scope, and to work it
   was doing for the departed person, is still to be designed.
5. **Revocation.** Revoking a credential or an agent never removes its lines. Should
   answers flag lines written under a credential that was later revoked for misuse?
6. **The `principal` field. Settled:** it splits into "for whom" and "owner". This is
   a contract change and gets its own note.
7. **`kind = "mixed"`.** A person typing with an assistant's suggestions. Keep it as a
   kind, or record it as a person acting with an agent in the chain?

## Not decided here

- Whether git stays the store as writes grow. See "Is git the right store" in the
  owner's session of 2026-12-03 (recorded in `docs/landscape/reviews/2026-12.md`): the
  known weak points are write throughput from many agents and deleting a line from
  history.
- Roles inside a scope (who may write, who may only read): to be designed with part 3.
- Any code change. `docs/CONTRACT.md` changes first, in its own note.
