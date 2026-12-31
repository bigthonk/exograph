# One assistant, one saved line (#376)

**Did my assistant really save anything in this root?** Start with an invented
person, a new local root made with `--no-clients` and the embedded UI. Choose
just Codex or Claude Code. Can the person send one prompt and then see the
saved decision, the actual agent acting for them and the exact vault and note?

- Before the write, checking must leave setup incomplete. The page must never
  write on the person's behalf.
- Send the prompt's arguments via MCP from the chosen agent. Check again.
  The saved line must open in the Inspector. A different root, line, agent or
  chain must not count.
- Can the person tell which client and OS combinations were tried, leave an
  existing registration alone, and undo only a registration they just added?

Run `cd ui && npm run e2e -- setup.e2e.ts` for the real server and a synthetic
stdio client, and `npm test -- src/setup` for the variants. For a real client
smoke test, use a disposable root and a separate client profile with no
`exograph` server. Follow Setup, send the prompt in a fresh conversation,
compare the read-back with the Markdown on disk and remove the test registration.
Record the OS and client version. A fixture run alone cannot establish client support.

# Two assistants, one identity (#966)

**Do my two assistants write as one actor without my knowing?** Start with an
invented person and a new local root made with `--no-clients`. Give a second
client a copy of the first one's registration, so both start with the same
`--as` and `--for`. Can the person find out from Setup, without a write and
without pasting a credential?

- Setup must offer a comparison of two identities that is separate from the
  saved line above and from the shared marker. Without that control the
  question fails.
- Call `status` with `{"verbosity":"detailed"}` from each client and paste
  both replies. The answer must be **Same actor**, with local trust named and
  the copied registration given as a possible cause.
- A second agent of the same person must not count as the same actor. A
  missing or cut reply must read as missing evidence and not as two separate
  identities.

Run `node --experimental-strip-types ui/src/setup/check-identity.mjs` with
`EXOGRAPH_BIN` set, as [the Setup notes](../ui/src/setup/README.md#repeat-with-synthetic-clients)
describe. It starts two identical synthetic stdio clients against the real
server and its embedded UI, and `cd ui && npm test -- src/setup` covers the
variants. Neither run shows what a real client reports about itself.
