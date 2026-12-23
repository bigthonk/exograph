# Security policy

## Reporting a vulnerability

Sign in to GitHub and
[report a vulnerability privately](https://github.com/bigthonk/exograph/security/advisories/new).
You can also choose **Report a vulnerability** on the repository's
[security page](https://github.com/bigthonk/exograph/security).
GitHub sends the report privately to the maintainers. Please keep the details out
of public issues, pull requests and discussions.

Include what you can of:

- the version or commit you tested;
- how Exograph was run (stdio, or hosted mode over HTTP) and the relevant parts of
  `exograph.toml`, with secrets removed;
- the steps to reproduce, and what an attacker gains (for example, reading a vault the
  caller should not reach, writing as another identity, or using a revoked credential).

We aim to acknowledge a report within seven days and to agree a disclosure date with
you. Exograph is maintained part-time, so a fix can take longer; we will tell you where
it stands.

## What is in scope

Exograph is pre-alpha and has no supported release yet; reports against the `main`
branch are welcome. Of particular interest:

- access between vaults: a caller reaching a vault, a note or a search hit that
  `docs/CONTRACT.md` section 7.3 says it may not reach, or learning that one exists;
- identity: a caller setting or changing the author of a write, or a credential that
  outlives its revocation or expiry (section 7.4);
- reading or writing outside the root, for example through paths or symbolic links in a
  vault;
- leaks of tokens or of data from one vault into another vault's git history.

## Known limits (not vulnerabilities)

- Over stdio, the agent name comes from how the server is started, so whoever starts the
  process chooses it. Serve anything shared over HTTP, where identity comes from a
  credential.
- Hosted mode has no TLS of its own and listens only on loopback unless
  `--allow-remote` is given. Put a proxy that terminates TLS in front of it.
- Hosted mode answers only requests whose `Host` names a loopback name, the address it
  is bound to, or a name given with `--allowed-host`, with or without `--allow-remote`,
  and refuses every request with an `Origin` header (`403`): no browser client is
  supported. Behind a proxy, pass the public name with `--allowed-host`.
- A line written to a vault stays in that vault's git history; erasing it is not
  supported yet. Private vaults are separate repositories, which limits the damage.
- A process that changes files under the root while the server runs, for example by
  swapping a directory in a vault for a symbolic link between the server's check and
  its open, is outside the threat model of the first release
  (`docs/decisions/2026-12-13-p0-fix-decisions.md`). Links and other file types that
  are already in place when the server reads them are refused.
