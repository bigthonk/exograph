# Return to a project map (#418)

**atlas-return-1.** Can I pin a project note, filter the map, focus a decision at a
past date and save it under a name? Start a new session in the same browser on the
same origin. Open the bookmark and check the filters, decision, date and pins.
Remove a note and try again. The remaining map should still work.

**atlas-return-2.** Can a second signed-in reader open the same view with their
own access, without receiving the name, paths, categories, text or a credential
in the reference? Try a different origin and a reader who lost access.

Run `cd ui && npm test -- src/saved-views` against the synthetic Atlas fixture.
On `970bb5693`, there is no Saved views control. Reloading the Atlas loses
the filters and there is no way to pin a note or provide a reader-safe reference.
