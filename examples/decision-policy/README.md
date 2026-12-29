# Who can settle the Cedar staffing draft?

In the [disagreement evaluation](../../eval/disagreement/README.md), Reed
reports 13:00, Wren reports 14:00 and Lark endorses Reed. Both times remain
current. Can an independent editor choose a time for the staffing draft
while keeping that dispute open? Who must review publication?

Run from the repository root with Python 3.9+ and the standard library.
The command reads only the named JSON files and prints one JSON result.
It needs no server, model, account or network.

```sh
cd examples/decision-policy
python3 -I evaluate.py --policy policy.json --case cedar.json
python3 -I evaluate.py --policy policy.json --case cedar.json --decision choice.json
python3 -I test_policy.py -v
```

These offline results use `identity_trust: self_report`. Even `adopted` only
records a supplied answer. [Verify the reviewer](#verify-the-reviewer)
and [recheck the evidence](#recheck-the-evidence) before acting.

The first result routes the draft to `agent:reader`, an editor with a
different owner from every participant. The second is the **output
artifact**. Save stdout in a new private file if you need to keep it.
[choice.json](choice.json) supplies the invented reviewer's answer. Staffing
through 14:00 covers both reports. Nothing establishes the actual sailing time.

- `case.observations` preserves the three radio messages by location.
  `case.claims` keeps each derived position by line ID, with links to its
  observations and any earlier claims it relies on.
- `shared_sources` links the 13:00 message to both Reed and Lark. The
  command follows dependencies transitively and groups by exact observation
  ID. Different messages in one document can have a common origin too.
  No count of people or messages establishes independence or selects a winner.
- `decision.supports` links Wren's claim. `decision.dissent` links both
  opposing positions. These are groupings by option, with no assumption that
  the authors saw or replied to the choice. The choice has its own author,
  rationale and reopening condition. Keep the whole result for its scope,
  policy version and evidence. Retain the exact policy file separately
  under its original access controls so you can reproduce the snapshot.

## From a disputed result

If a replay already settled the prediction and only the policy question
remains, [refer that question](#after-a-replay) first.

1. Start with a `disputed` answer from [resolve](../resolve-mcp/README.md)
   or [current-answer](../current-answer/README.md). Check the current lines,
   reviews, source passages and replacement links with detailed reads and
   `links`. Work in one authorized view of one vault. Never combine different
   readers' results to fill gaps. Confirm that the proposed reviewer and
   anyone receiving the artifact may see **all** of it, including dissent.
2. Prepare a small [case](cedar.json) by hand. Supply the scope, decision
   class, proposed reviewer and all participants, including reviewers who
   already influenced the outcome. Use distinct IDs within each collection
   and omit leading and trailing whitespace from record IDs and role names.
   Use a location including the span if a line ID repeats. Copy source text
   separately from your interpretation. Every claim needs a known participant,
   an option, text and a direct or inherited source. Use `depends_on` for
   explicit reliance. Cycles and dangling links hold the case.
   Set `complete` to true only after checking the roster, authority, access
   and evidence. Missing, ambiguous, truncated or inaccessible inputs mean
   stop or use `false`. Omit restricted content entirely.
3. Use a project-controlled [policy](policy.json) for that vault. Each class
   requires one role and a boolean `human_only`. Change the version when
   rules change. List principals with their actual roles, kind, canonical
   person owner and unique aliases. Human IDs are `person:name` and own
   themselves. AI IDs are `agent:name`. Names and bare aliases use lowercase
   ASCII letters, digits, underscores and hyphens. The reviewer and every
   participant must resolve. The same owner on both sides rules out review
   even through another agent. Reading shared evidence alone is fine.
4. Route first. For publication, change `class` to `publication`. Even an
   authorized AI editor gets `human_required`. Propose `person:dee` and
   route again. Obtain the actual person's choice separately. A decision
   must name the eligible canonical reviewer in `by`, copy the returned
   `snapshot`, select an exact option and give the reviewer's own rationale.
   A decision by that person's agent fails the human gate. The snapshot
   binds the full policy and original case, including the reviewer.
5. If evidence changes, retain the artifact. For example, replace the empty
   `corrections` object in a copy of the case with this synthetic addition
   and rerun with the original decision.

   ```json
   {
     "sources/radio.md@m12": {
       "corrects": "sources/radio.md@m6",
       "text": "14:00 was for another ferry."
     }
   }
   ```

   A new ID pointing to any cited observation triggers `reconsider`. The
   original observations stay intact. The old choice appears only under
   `previous_decision`. Start a fresh case and obtain a fresh review after
   resolving corrections. Keep the old artifact alongside the new one.
   For a subsequent authorized write, follow the
   [decision record convention](../decision-record/CONVENTION.md).
   Choosing an action here never supersedes an observation in Exograph.

## After a replay

The [calendar planner](../common-assumptions/README.md#who-may-publish-the-corrected-calendar)
separates predictions from publication questions. Suppose swapping the day
fixture fixes both failures and both controls still pass. Wren's clock
prediction loses, but the proposal to let the builder publish still
needs a decision. The [evaluation](eval/README.md) uses that one synthetic
result under three review policies.

From the repository root, try the public example in a private directory.

```sh
cargo build --locked --manifest-path rattle/rust/Cargo.toml -p exograph
export EXOGRAPH_BINARY="$PWD/rattle/rust/target/debug/exograph"
work=$(mktemp -d)
python3 -B examples/common-assumptions/demo.py --binary "$EXOGRAPH_BINARY" \
  --as person:alex --budget 2 --publication > "$work/plan.json"
python3 -I -B examples/decision-policy/refer.py --plan "$work/plan.json" \
  --case examples/decision-policy/eval/calendar.json \
  --policy examples/decision-policy/policy.json --reviewer desk --reviewer person:dee
python3 -I -B examples/decision-policy/test_referral.py -v
```

The supplied publication policy requires an independent human editor,
so the referral goes to `person:dee`. With only `--reviewer desk` the
destination is null. Under a policy allowing independent agents the same
list of two routes to `agent:reader`. All three keep the question pending,
preserve the cited positions and observations and request zero trials.

1. Keep the exact planner output from one authorized view. Require
   `status: proposed` and `disagreement.status: open`. At review time,
   pin it to the trial record. From this example directory print the
   digest with the following command.

   ```sh
   python3 -B -c 'import sys, pathlib, evaluate; print(evaluate.digest(evaluate.load(pathlib.Path(sys.argv[1]), "plan")))' \
     "$work/plan.json"
   ```

2. Prepare a [referral case](eval/calendar.json) for the policy vault.
   Put one concrete question in `scope`. For each proposition in plan
   order supply its author and, wherever it has a question, the option
   that author supports. These attributions are analyst inputs. Here
   Lark represents the independent review position. Include everyone who
   influenced the outcome in `participants`, even prediction-only authors.
   Use a trusted policy and the actual decision class.
3. After a separately authorized replay, copy the original `plan_digest`,
   a source location for its receipt and every observed `pass` or `fail`
   by run ID. Confirm the substitutions, controls, scope, access and
   completeness before setting `complete` to true. Never combine readers'
   results or include restricted material. Stop if a source has changed.
   Keep the output with the original reader. List only available reviewers
   cleared for **every** source, including any private notes. A role in
   the decision vault alone cannot establish this.
4. Repeat `--reviewer` in preference order. The first eligible candidate
   gets `referred` (exit 0). If none qualifies or the list is empty,
   `pending` has the required role and no destination. The `rejections`
   list collects the first failed check for each candidate without names
   or duplicates. If a human was considered under a human-only rule,
   `reason` explains why the human candidates failed. Mixed ownership and
   role failures give `no_eligible_reviewer`. An empty list gives
   `no_candidates`. Missing evidence, a changed plan or an unknown
   principal gives `hold`. A failed control
   or a complete result matching neither prediction gives `unresolved`.
   These three statuses exit 1. Invalid command syntax exits 2.

The command reads only the supplied files. It compares two predictions
and keeps 2–256 competing positions with at least two authors and options.
A match distinguishes these predictions without proving causation. The
digest covers the plan alone. The observed outcomes must come from a
trusted receipt. The command cannot
check source freshness, identities, permissions, execution or approval.
It sends nothing, schedules nothing and grants no authority. To consider
a choice, use the [disputed result workflow](#from-a-disputed-result)
and verify access, eligibility and any required human approval separately.

## Verify the reviewer

After [routing a disputed result](#from-a-disputed-result) in step 4,
an authorized operator can check the proposed choice in a
fresh hosted session. Use a trusted checkout on a machine where you control
the IPv4 loopback listener. Use the existing [hosted service](../hosted-smoke/README.md)
and supply the reviewer's short-lived credential through `EXOGRAPH_TOKEN`.
Keep it out of arguments, files in the checkout and logs. Never take the
port, expected organisation, policy or expected digest from a submission.

1. Obtain the vault's current policy independently from its administrator.
   Use the [existing format](policy.json). Protect the file from edits by
   submitters. Confirm canonical owners, aliases (including former names),
   roles and decision classes. Canonical names must also work on the server
   (start with a lowercase letter or digit and use no underscores).
   The service supplies the caller's ownership,
   but it cannot attest to the other participants or grant an editor role.
2. Check the case against the original evidence in that same authorized
   view, including the roster, choice and rationale. Run the offline
   command with this trusted policy and the proposed decision. Retain its
   `proposal` value separately at review time. This SHA-256 covers the
   policy, full case and full decision as a JSON array with sorted keys,
   ASCII escapes and compact separators. Keep all 64 lowercase hex digits.
   Unlike `snapshot`, it includes
   the option and rationale. Recomputing it from an incoming packet as
   part of verification would defeat the check.
3. From this example directory, use the trusted port and retained digest.
   For the synthetic Cedar example the organisation is `ferries`. The
   caller is `agent:reader`, alone or acting for `person:dee`.

   ```sh
   python3 -I -B verify.py --port "$PORT" --organisation ferries \
     --trusted-policy "$POLICY" --expected "$PROPOSAL" \
     --case cedar.json --decision choice.json
   ```

Without `--recheck`, the only tool call is detailed [status](../../docs/CONTRACT.md#76-responses-and-tools).
The command checks the organisation, read access to the policy vault, the
credential chain and its author and owner against policy. It sends no case
content and prints no evidence, owners, session IDs or other vaults.

- Exit 0 means `eligible` for the returned proposal only, with
  `identity_trust: credential` and `verified_delegation` for an agent acting
  for its owner or `verified_caller` for a person or agent acting directly.
  It never adopts, writes or grants access.
- Exit 1 means stop. A different caller, overlapping owner or missing role
  is `ineligible`. Missing data, unavailable access, stale inputs or
  conflicting ownership give `hold`. Team ownership and longer chains
  also hold. Corrections give `reconsider` on an otherwise eligible route.
  A blocked route ends the check before choice validation. For example,
  a correction still reopens review if the choice changed too. Only
  `eligible` confirms a matching proposal digest in this mode.
- Exit 2 means invalid command syntax. Usage goes to stderr without JSON.
- Human-only decisions always require separate trusted evidence of the
  person's approval of that exact proposal. Even a direct person credential
  gives `human_required` on an otherwise eligible route. This command
  cannot verify human presence or process that approval.

The result concerns the live check only. It cannot prove who held the
token, that the caller authored the choice, or that a saved result is
authentic. A fresh `eligible` result alone says nothing about the evidence
in the vault. Use only a trusted local service. A process
impersonating it could collect the bearer token and forge status.

## Recheck the evidence

Keep the original case, decision, policy, independent digest and offline
artifact under their original access controls. At review time, retain the
exact `eligible` result above as `assessment` and map **every** claim ID to
its vault-relative note path from the original detailed reads. Protect
this history file separately from submissions. The proposal digest covers
the case, including observation locations and text, but cannot authenticate
the saved assessment or these paths. Here is the file for the public
[Cedar fixture](../../eval/disagreement/README.md) with the delegated reviewer.

```json
{
  "assessment": {
    "status": "eligible",
    "identity_trust": "credential",
    "proposal": "b74a9b90107500588dc482037b63cdcd2a67014e829a17ef378df0cfa9367fb7",
    "reason": "verified_delegation"
  },
  "notes": {
    "c81d4842b021": "reed.md",
    "b0313a728666": "wren.md",
    "f7af39c184b7": "lark.md"
  }
}
```

Once the index has caught up, repeat the check with the **original**
digest and the protected history file. Use this mode at review time
and again immediately before relying on the proposal.

```sh
python3 -I -B verify.py --port "$PORT" --organisation ferries \
  --trusted-policy "$POLICY" --expected "$PROPOSAL" \
  --case cedar.json --decision choice.json --recheck "$HISTORY"
```

The same fresh session must pass all the reviewer and policy checks above,
including the human gate. It sends vault and note names and line IDs to
`read` and `links`. It checks the authors, line IDs, source destinations,
passages, endorsements and incoming reviews on both sides. Keep the
output private. Each pass reads all claims before checking their links
and sources, in ascending claim ID order at each step. It reports the
first failure it encounters. The prior eligibility result appears under
`previous_assessment` when the command can check that history.

- Only `current` (exit 0) confirms the pinned proposal against this view.
  It grants no authority and makes no choice on the sailing time.
- `reconsider` (exit 1) reopens review. For example, editing only message
  `m6` in `sources/radio.md` gives `changed_observation` for Wren's claim
  and marker `m6`. Editing Alder's message leaves Cedar current. A new
  explicit contradiction or endorsement, or a superseded claim or
  endorsement, also reopens review. Keep the old artifact as history,
  resolve the change and obtain a new review. Reauthenticating cannot
  clear a discrepancy.
- `hold` (exit 1) also stops use. Missing or ambiguous evidence cannot
  show whether a position is wrong or an endorsement was withdrawn.
  Restore a complete authorized view and recheck. A source available only
  in another vault looks like a missing source. Never join readers' views.

This check supports small, single-vault cases like Cedar. Use unique
12-hex line IDs for decisions, endorsements and explicit contradictions.
Include their targets in the case and use `depends_on` for endorsements.
Each line can cite one source directly or inherit evidence by endorsement.
Use `sources/path.md@marker` and exactly one `marker message` line in the
source. Markers use ASCII letters, digits, underscores and hyphens. Code
anchors, bounded validity, incomplete reads (including notes over 2,000
lines), paginated relations and skipped files can prevent verification.
The operator still checks dates, scope, interpretation, unlinked claims,
hidden participants and policy freshness. Two passes reduce the risk of a
mixed read. MCP offers no atomic snapshot, and the command cannot detect
unindexed or later changes or remember a change that was reverted.

Run the loopback tests from the repository root with the portable binary.
They issue disposable credentials in an isolated home and check that the
vaults and credentials are unchanged by verification.

```sh
cargo build --manifest-path rattle/rust/Cargo.toml --locked -p exograph
python3 -I -B examples/decision-policy/test_verify.py -v
python3 -I -B examples/decision-policy/test_recheck.py -v
```

Set `EXOGRAPH_BINARY` to use a different build.

## Offline result and limits

| Status | Meaning | Exit |
| --- | --- | --- |
| `eligible` | Send to the proposed independent reviewer. No choice yet. | 0 |
| `adopted` | The supplied choice passed local checks for this case. | 0 |
| `human_required` | Supply an independent human with the role. | 1 |
| `ineligible` | Known participation or common ownership, or the role is absent. | 1 |
| `hold` | Check `reason`. Missing policy, unknown authority, incomplete evidence or an invalid choice cannot establish a result. | 1 |
| `reconsider` | Reopen review before acting on corrected evidence. | 1 |

An invalid command line, such as a misspelled flag, prints usage to stderr
and exits 2 without JSON.

This is a local example for trusted, small inputs (2–256 claims, at least
two authors and two distinct options). Use the exact fields shown. IDs and
options compare literally. With `evaluate.py` alone, the caller must verify
identities, ownership, roles, decision class, completeness and actual human
approval separately. [Verify the reviewer](#verify-the-reviewer) adds live
caller, owner and access checks. The snapshot detects changed inputs and
provides no authentication.
Anyone who controls the files can fabricate assertions. Neither command
discovers hidden dependencies, grants access, writes to a vault or monitors
later changes.

To compare the example with a freshly rebuilt public fixture, from the
repository root run

```sh
cargo build --manifest-path rattle/rust/Cargo.toml --locked -p exograph &&
mkdir -p target &&
python3 eval/disagreement/run.py --binary rattle/rust/target/debug/exograph --out target/disagreement.json &&
DISAGREEMENT_REPORT=target/disagreement.json python3 -I examples/decision-policy/test_policy.py -v
```

The optional test checks the reported Cedar IDs, actors, owners, messages,
options and endorsement against the case. The policy and staffing choice
are additions to the scenario. The evaluation itself still returns `disputed`.
