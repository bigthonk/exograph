# Explicit Atlas bookmarks and hosted references (#418)

The ordinary selection remains transient. Save view explicitly adds a local
bookmark to the preferences allowed in browser storage by UI design section 15.
Each key identifies the UI mode, actor, chain and a random bookmark ID. Its
value holds the chosen name and a view reference. Browser storage is shared
by everyone with the same browser profile and origin. Sign-out keeps bookmarks.
No note bodies, graph answers or credentials are cached.

A hosted reader can generate a reference to the current view without saving
a bookmark. The link uses the serving origin and an Atlas fragment. It carries
a version, random salt, origin and mode check, date, fixed filter choices,
line ID and opaque selectors for vaults, folders, categories and note paths.
Each selector is the first 128 bits of SHA-256 over a JSON array of version,
origin, mode, salt, type and identifying fields. The server check omits the
type and fields. Web Crypto requires HTTPS or a trustworthy local origin.
A reference fits in 8192 fragment characters. The user's name for the view
is local only.

Treat a reference as project metadata. Salting prevents direct comparisons
across references. Someone who already suspects a label can test a guess.
Only distribute references to intended readers on that server. Server
identity here means the browser origin. Reusing an origin for a different
root can match identical paths there.

Opening a view goes through the existing sign-in gate. Resolve selectors only
against a fresh graph under the current reader's session. Discard inaccessible
or missing selections and pins with a neutral notice. Replace the fragment
with the normal #372 Atlas selection so the scrubber and Inspector still work.
No new tool, server route, public link service or write to a vault is involved.
