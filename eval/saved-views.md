# Return to a project map (#418)

**atlas-return-1.** Can I pin a project note, filter the map, focus a decision at a
past date and save it under a name? Start a new session in the same browser on the
same origin. Open the bookmark and check the filters, decision, date and pins.
Remove a note and try again. The remaining map should still work.

**atlas-return-2.** Can a second signed-in reader open the same view with their
own access, without receiving the name, paths, categories, text or a credential
in the reference? Try a different origin and a reader who lost access.

**atlas-return-3.** I follow two pinned decisions. Since I last checked them, somebody
wrote a correction dated before that day, and one vault was closed to me. When I return, does
the view show the correction as new and the old decision as replaced, each with a way to its
source? Does it say that the entries of the closed vault are out of my reach, not that they
were removed? Is the answer the same each time I open it, until I say that I have seen it?

Run `cd ui && npm test -- src/saved-views` against the synthetic Atlas fixture.
On `970bb5693`, there is no Saved views control. Reloading the Atlas loses
the filters and there is no way to pin a note or provide a reader-safe reference.

On `c42d6ea9d`, a saved view opens on what is there now, with no way to ask what is new, so
atlas-return-3 has no answer. `changes.test.tsx` asks it of an invented memory, and the last
journey of `ui/e2e/saved-views.e2e.ts` of a real server that an agent writes to.
