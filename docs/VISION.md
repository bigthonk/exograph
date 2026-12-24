# Vision: memory for an organisation

The [project mission](WHY.md) describes the wider goal of collective intelligence.
This document preserves the original organizational vision from 2026-12-03.
For what you can run today, see the [README](../README.md#what-works-today).

`KICKOFF.md` governs how the work is done and `docs/ARCHITECTURE.md` describes what is built; where
either serves only a single user, this file is the reason to change it, through a
decision note.

## The claim

Memory is the problem to solve for AI assistants, and most tools solve it for one person.
What makes agents useful across a business is the memory and context of the organisation.
A model is general intelligence. The intelligence of a company is the interaction of its
people and agents, and that needs a shared memory to run on.

## What follows from it

- **Many writers and many readers.** People and agents both write to the memory and both
  read from it. Who wrote a line, and what they had read before writing it, matters as
  much as the line.
- **Code and knowledge together.** The memory understands codebases, and it holds what
  people and agents have learned over time. Neither half is an add-on to the other.
- **Standalone value.** It is useful to one team on its own repositories before anything
  else is connected to it.
- **Personal memory belongs to the whole.** Each user can keep private memory. The
  personal memories that people and their assistants build up should eventually work
  together with the shared memory as one thing.
- **Access control is built in.** Role-based access, with private and shared memory,
  is part of the design and is not left to a hosted edition.
- **Technical users first.** The first users are engineers and their coding agents.
- **Open source.** The project is Apache-2.0 and is meant to be adopted and contributed
  to widely.

## Open questions at the time

- How private and shared memory are stored and combined: one root with visibility on
  each line, separate roots queried together, or promotion from private to shared.
- The access model itself: roles, groups, and what an agent inherits from the person it
  works for.
- What the first public release must do. The owner's bar is a meaningful start that he
  would put his name on; the list of what that means is not written yet.
