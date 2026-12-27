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

## Result and limits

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
options compare literally. The caller must verify the identities, ownership,
roles, decision class, completeness and actual human approval outside this
command. The snapshot detects changed inputs and provides no authentication.
Anyone who controls the files can fabricate assertions. There is no discovery
of hidden dependencies, live permission check, access grant, automatic write
or monitoring for later changes.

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
