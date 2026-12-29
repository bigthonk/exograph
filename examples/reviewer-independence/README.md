# Does the reviewer answer to someone behind the proposal?

In the [Cedar staffing exercise](../decision-policy/README.md) Reed, Wren and
Lark state positions and an independent editor reviews the draft. With
several tools in use, Ana can reach the vault as `agent:reed` through one
and as `agent:second` through another. Dee and Ana can also share a tool.
Which of these reviewers is really someone else?

`explain.py` answers for one proposed reviewer. It applies the rule of the
project's [policy record](../decision-policy/policy.json): the reviewer's
owner differs from every participant's owner, the reviewer holds the role
of the decision class, and a `human_only` class needs a person. It then
compares the chains that credentials recorded. One is the reviewer's own
live chain. The others are on the lines the case cites. The printed
explanation holds fixed words, one true or false and four counts. It names
no person, agent, team, vault, note, line or tool.

Run the replays from the repository root with Python 3.9+ and the portable
binary. They use invented people, an isolated home, disposable credentials
and a loopback server. No model, account or network is needed.

```sh
cargo build --manifest-path rattle/rust/Cargo.toml --locked -p exograph
python3 -I -B examples/reviewer-independence/test_explain.py -v
```

Set `EXOGRAPH_BINARY` to use another build.

| Replay | Policy route alone | Explanation |
| --- | --- | --- |
| Ana proposes through Reed in one tool and reviews through Second in another | `ineligible / participant` | `ineligible / common_owner` |
| The same, with Reed still listed under an earlier owner | `eligible`, and `verify.py` agrees | `ineligible / common_owner` |
| Ana, Ben, Cy and Dee each use their own agent in one tool | `eligible` | `eligible / separate_owners` |
| Wren's chain was only given on a command line | `eligible`, and `verify.py` agrees | `hold / missing_identity_evidence` |
| Reed returns in a new session with a new credential | `ineligible / participant` | `ineligible / same_actor` |
| An agent is proposed for publication | `human_required / human_only` | the same, whatever its owner |

Each replay that runs the command compares the config and every file under
the vaults and credentials, outside the vaults' git folders, before and
after it. The replays that watch the calls see only `status` and `read`.

## Use it when you verify the reviewer

Use the same trusted checkout, operator and care as for
[reviewer verification](../decision-policy/README.md#verify-the-reviewer).
This explanation comes before that check and never replaces it.

1. [Route the case](../decision-policy/README.md#from-a-disputed-result)
   through step 4. Keep the administrator's current policy and the complete
   case. Include every participant, with the line that records each one's
   part as a claim.
2. Write down where each claim is. The file maps **every** claim's line ID
   to its note path inside the policy vault, from your original detailed
   reads. It is the `notes` object that the
   [evidence recheck](../decision-policy/README.md#recheck-the-evidence) keeps.

   ```json
   {
     "c81d4842b021": "reed.md",
     "b0313a728666": "wren.md",
     "f7af39c184b7": "lark.md"
   }
   ```

3. Supply the proposed reviewer's short-lived credential through
   `EXOGRAPH_TOKEN`. Keep it out of arguments, files and logs. Take the
   port and organisation from your own records, never from a submission.
   Run this once the index has caught up.

   ```sh
   python3 -I -B examples/reviewer-independence/explain.py --port "$PORT" --organisation ferries \
     --trusted-policy "$POLICY" --case "$CASE" --notes "$NOTES"
   ```

4. Read `status`, `reason`, `condition` and `next`. For Ana's two tools the
   whole output is

   ```json
   {
     "status": "ineligible",
     "reason": "common_owner",
     "condition": "A participant with another name answers to the reviewer's owner, or did when it wrote a cited line.",
     "next": "Propose a reviewer with a different owner.",
     "identity_trust": "credential",
     "caller": "verified_delegation",
     "rule": {
       "owner": "distinct_from_every_participant",
       "role": "held",
       "human_only": false
     },
     "participants": {
       "same_actor": 0,
       "same_owner": 1,
       "separate": 2,
       "unverified": 0
     }
   }
   ```

5. On `eligible`, continue with `verify.py` for the pinned proposal. Only
   that check confirms a proposal digest. After a
   [handoff or a change of owner](../../eval/team_turnover/README.md#use-the-two-checks-together),
   refresh the directory and run both again. Discard earlier explanations.

The command opens one fresh session. Its only tool calls are detailed
`status`, one detailed `read` per cited note and `status` again. It sends
the policy vault's name and the note paths, and nothing else from the case.
It writes no vote, line, review or credential. Every answer must be uncut
and have exactly the shape the [contract](../../docs/CONTRACT.md#76-responses-and-tools)
gives it, as [the evaluation's checker](../../eval/mcp.py) reads it.
Anything else holds the result. One difference from that checker is
allowed: a vault named after a person, agent or team may hold capital
letters after its first character, as such names may.

## Read the explanation

`participants` counts each person or agent on the roster once, by its
relation to the reviewer.

| Count | Meaning |
| --- | --- |
| `same_actor` | The reviewer is this participant. A second session, credential or tool does not make a second reviewer. |
| `same_owner` | Another name with the reviewer's owner. Either the directory lists that owner for both, or a plain credential record shows that owner behind a cited line, now or before a transfer. A person and their own agent count here too. |
| `separate` | Every cited line of this participant has a plain credential record: a person alone, or one agent alone or acting for its person owner. Neither a recorded owner nor the directory's is the reviewer's. |
| `unverified` | Nothing above is shown. The participant has no cited line, or a cited line without a plain record: `local`, implied, through more than one agent, owned by a team, at odds with the policy's kind for its author, or not the record the line itself is stamped with. The directory can still show the reviewer's owner for such a participant, which counts as `same_owner`. |

`caller` is `verified_delegation` for an agent acting for its owner and
`verified_caller` for a person or agent acting directly. The tool a client
reports plays no part. Two people on one tool stay separate, and one person
on two tools does not.

| Status | Reason | Meaning | Exit |
| --- | --- | --- | --- |
| `eligible` | `separate_owners` | Every participant is `separate`, and the reviewer holds the role. No choice is made. | 0 |
| `ineligible` | `same_actor`, `common_owner` | A common owner is shown. A different reviewer is needed. | 1 |
| `ineligible` | `missing_role`, `different_caller` | The role is absent, or the session belongs to someone other than the proposed reviewer. | 1 |
| `human_required` | `human_only` | The class needs a person and an agent was proposed. Counts are for information only. | 1 |
| `human_required` | `independent_human_proof_required` | The person is separate. Their approval of the exact proposal still needs its own trusted evidence. | 1 |
| `hold` | `missing_identity_evidence` | No common owner is shown, and at least one participant is `unverified`. This is not a finding either way. | 1 |
| `hold` | `unverified_owner` | The reviewer's live chain and the directory disagree, a team owns the reviewer, or the chain is longer than a person and one agent. | 1 |
| `hold` | other | An input, the service, the caller's access or a cited line could not be checked. | 1 |
| `reconsider` | `corrected_evidence` | The reviewer is separate. A correction reopens the case. | 1 |

Invalid command syntax prints usage to stderr and exits 2 without JSON.

The human gate comes first, as in the policy. No count turns
`human_required` into anything else, and a person's credential is never
that person's approval. Next come a shown common owner, a missing role and
missing evidence, in that order. A result is never wider than the policy
route. The chains can only narrow it.

A stop before the comparison prints no `participants` at all. Absent
counts mean nothing was compared. Zero counts mean something was. A vault
outside the caller's reach gives the same `hold / unavailable` as one that
never existed. Inside a readable vault, a note found only in another vault
gives the same `hold / unverifiable_evidence` as an absent one. So the
explanation cannot be used to probe for either.

## Share it

The printed JSON is the shareable part. Keep the policy, case, note map
and credential under their own access controls. Say yourself which case
the explanation concerns. It carries no digest of its inputs, because a
digest of a small directory could be tested against guesses of who owns
what.

The finding itself still says something. `same_owner: 1` tells a reader
who knows the roster that one of its members answers to the reviewer's
owner, or did when it wrote a cited line. Share it only where that fact
may be known.

## Limits

This is a local, read-only explanation for small single-vault cases
(2 to 256 claims). It grants nothing, adopts nothing and decides nothing
about the ferry.

- Use a trusted checkout and a loopback service you control. A process
  posing as the service could collect the token and forge every answer.
  The result cannot prove who held a token.
- The directory comes from the operator. A line shows the owner at the
  time of writing, and the directory shows the current one. Both are
  compared with the reviewer's owner. An owner who appears in neither
  stays hidden, and so does a participant left off the roster.
- Ownership by a team and chains through more than one agent are not
  settled here, whoever is first in the chain. For the reviewer they
  give `hold`. For a participant such lines are evidence for nobody. The
  participant is `unverified`, unless it is the reviewer, the directory
  lists the reviewer's owner for it, or another of its cited lines has a
  plain record for that owner.
- A participant known only by name has no chain to compare and is
  `unverified`, unless it is the reviewer or the directory lists the
  reviewer's owner for it. An `unverified` participant holds the result
  only where the [order above](#read-the-explanation) has not already
  settled it: the human gate, a shown common owner and a missing role
  come first. Add the line that records their part as a
  claim. The existing reviewer check accepts the directory alone for
  other participants.
- A claim's `by` must be the identity that wrote the line. A line written
  under a former name of its author, or by a person's agent where the case
  names the person, holds the result as `unverifiable_claim`.
- Only a plain record counts, and only as the record of the line that is
  stamped with it: its fields must hash to the id in the stamp, as the
  [contract](../../docs/CONTRACT.md#75-author-records) sets out.
  Any other record is evidence for nobody, whoever it names. That includes
  a salted record, which a server writes when another record already held
  the id. Its salt is in no answer, so it cannot be recomputed here.
- Only authorship is read. Check the cited text, sources and relations
  with the [evidence recheck](../decision-policy/README.md#recheck-the-evidence).
  Notes over 2,000 lines, files the index skipped, cut answers and
  answers with an unknown or missing field hold the result.
- The reads are separate calls. The caller is checked before and after
  them, but MCP offers no snapshot. Repeat the explanation immediately
  before relying on it.
