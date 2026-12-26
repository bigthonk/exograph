# Better decisions first, then better questions

- Date: 2026-12-26
- Decided by: the owner, in issue #919. The wording and the table of what 0.2.0 does were
  written by its pull request
- Status: direction. The plans below are not in any release, and this note promises no date

## Why

An organization learns when someone finds a better question to ask. Suppose two teams get
the same surprising result with different models, and both relied on the same test. The
useful question is what happens if they change the test. Neither team can tell from its own
work that the other used the same test. A memory they share could show it.

Exograph keeps the records that would show the connection. A person or an assistant still
has to look for it.

## What 0.2.0 does and what is planned

| To preserve | In 0.2.0 | Planned |
| --- | --- | --- |
| Observations | An observation line written with `note_append` has its writer, a date and a source, a code link or a mark that says it has neither. A correction adds a line and keeps the old one | Link the result of an experiment to the question that asked for it |
| Derived knowledge | The same line says whether it was `stated`, `inferred` or a `hunch` | Work out what follows from several records, and show the steps |
| Choices | A decision is a line like any other. A `supersedes` line that points at it replaces it | Record who was entitled to choose, under which rule, and when to look again |
| Dependencies | `links` follows citations between the notes of one vault, and from notes to code, in both directions | Find the decisions that a new result should reopen |
| Dissent | A `contradiction` line can point at the line it disputes, and both stay | Send a disagreement to someone who may settle it, and keep the losing side |

`search`, `read` and `links` return what is recorded or indexed. No language model runs in the server,
and it doesn't detect that two lines disagree unless a line says so.

## Direction

None of this is in 0.2.0. It is what the work should lead to.

1. **Better decisions should come first.** The work starts with disagreements that could
   change a decision somebody is about to act on, and skips the ones that couldn't.
2. **The five things in the table should stay apart.** Adopting a choice must never rewrite
   an observation or remove a dissent.
3. **Reasoning should be a separate tool that you choose to use.** By default it would follow
   recorded relationships with fixed rules. A language model would take part only if you
   configured your own, and what it suggested would be marked as an inference.
4. **You should set who settles a disagreement.** Some decisions could go to an independent
   reviewer, which may be an agent. Others would require a person, and no agent could satisfy
   that rule. Several agents citing one source would still be one source of evidence. If
   independence or authority couldn't be established, the decision would wait.
5. **Asking for an experiment should not approve it.** Whoever runs it would check the request
   against its own rules, and another runner could take its place. A finished run would be
   evidence to weigh. It would not change a decision by itself.
6. **Exploration should be optional, and off until someone turns it on.** It could use idle
   resources or an explicit budget. It would stay off when there is neither, or when nobody
   can tell how much is left. It would give way to committed work and never treat paid usage
   as spare. Finding no question worth asking would be a valid result.
7. **You should keep control of data and work.** You would choose which notes it may read, what
   may go to a model and which experiments it may request.
8. **Graphs should compose.** Independently run graphs could cite each other's results while
   each side chooses what to share. None of the issues below covers this yet.

## Where the work is

| Issue | Part |
| --- | --- |
| [#913](https://github.com/bigthonk/exograph/issues/913) | Ask a question, with fixed rules or your own model |
| [#914](https://github.com/bigthonk/exograph/issues/914) | Route a disagreement to an independent reviewer or a required person |
| [#915](https://github.com/bigthonk/exograph/issues/915) | Turn a disagreement into an experiment, and reconsider the decision |
| [#917](https://github.com/bigthonk/exograph/issues/917) | Propose questions that belong to no decision yet |
| [bigthonk/factory#110](https://github.com/bigthonk/factory/issues/110) | Accept an authorized experiment and return its results |
| [bigthonk/factory#112](https://github.com/bigthonk/factory/issues/112) | Explore with spare resources, and stop when they are needed |

Factory is a separate project that coordinates coding agents. The four Exograph issues ask
for opt-in examples under `examples/`, tested with invented data.

## What this does not change

- The [contract](2026-12-05-contract-v2-frozen.md), the eight tools and direct search.
- [Explicit supersession](2026-12-05-access-audit-sso-stay-open.md). The server doesn't
  decide which of two lines is right.
- The [evaluation rule](../../CONTRIBUTING.md#the-evaluation-rule). Each part still needs a
  question that fails without it.
- [The vision of 2026-12-03](../VISION.md), which stays as it was written.

## Public wording

Use the present tense for what a release does, and "I want" or "I'm working on" for the
rest. Don't describe a plan as a feature.
