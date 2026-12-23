# First run (#374)

**welcome-1.** Can I open a fresh root, try a sample decision, see what
changed and reset it by keyboard without modifying anyone's memory?
Can I then find how to connect an assistant or bring my own Markdown,
and get back to the Atlas?

Run `cd ui && npm test -- src/welcome` and `npm run e2e -- welcome.e2e.ts`.
The browser fixture uses two people in an invented organisation. One has
no notes in reach. The other's private note must stay invisible and the
vault files must be byte-identical after the sample. The second person
should land on their existing Atlas. A refused or unavailable server
must never be presented as an empty root.
