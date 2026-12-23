# Exograph on GitHub

**Draft for owner approval.** [bigthonk/exograph](https://github.com/bigthonk/exograph)
is the MCP memory server, unrelated to exograph.dev.
[Latest release · v0.1.0](https://github.com/bigthonk/exograph/releases/tag/v0.1.0)
was published on 17 December 2026. The project is **pre-alpha**.

## About

**Description**

> Give your AI assistants a shared memory in Markdown and Git. Exograph is a local MCP server that shows who wrote a note, what changed and which sources each line cites.

**Homepage** [https://github.com/bigthonk/exograph/tree/main/demo](https://github.com/bigthonk/exograph/tree/main/demo)

**Topics** `mcp-server` `model-context-protocol` `ai-memory` `markdown` `git` `code-search`

The demo works as a public destination today. Keep the
[README](../../../README.md) as the install guide ([#368](https://github.com/bigthonk/exograph/issues/368)).
Switch the homepage to the project site ([#367](https://github.com/bigthonk/exograph/issues/367))
only after the owner approves a public URL and checks its demo and install links.

## What can I use?

| Status | What you get |
| --- | --- |
| Stable contract | The [v2 tool contract](https://github.com/bigthonk/exograph/blob/v0.1.0/docs/CONTRACT.md) is frozen. No release has stable support yet. |
| Shipped in v0.1.0 | Use MCP over stdio to append attributed notes and search notes, code and Git history. Local mode trusts the identity supplied at startup. |
| Preview in v0.1.0 | Hosted MCP over HTTP uses credentials. It has no built-in TLS. |
| Source only | The [Brain Inspector](../../../ui/README.md) preview needs a frontend build and the `ui` Cargo feature for its pages. Both `exograph ui` and `exograph serve --http <addr> --ui` are absent from v0.1.0. |
| Source only | The [Rattle rewrites](../../../rattle/COMPARISON.md) are separate builds. The release archives contain the Rust implementation from the repository root. |

**Client setup in v0.1.0** — `exograph init` looks for Claude Code and Codex on
the command path and for the Claude Desktop and Cursor configuration directories.
These are [registration targets](https://github.com/bigthonk/exograph/blob/v0.1.0/src/mcp/clients.rs).
A successful registration still needs a restart and a check in the client.

## Social preview

[![Exograph demo placeholder. Who moved Heron’s launch? Dario stated 2 June 2027. The triage bot inferred 3 February 2027, but the release calendar still says 2 June 2027.](social-preview.png)](social-preview.png)

**Placeholder, 1280 × 640.** This illustration uses the invented
[Larkspur demo](../../../demo/scenario/larkspur.json). The bot cites a calendar that
contradicts its answer. [Watch the tour](../../../demo/media/tour.gif) to see how to
trace the change. To rebuild the image from [the source](social-preview.svg), run
`resvg social-preview.svg social-preview.png` here with DejaVu Sans and DejaVu Sans Mono.

## Contribute

[Search existing issues](https://github.com/bigthonk/exograph/issues) before opening one.
For a bug, include a minimal example with invented data. For a feature, start with
a question Exograph gets wrong. [Contributing](../../../CONTRIBUTING.md) explains the
[evaluation](../../EVAL.md), local checks and `git commit -s` sign-off.
Keep security reports private. See the [security policy](../../../SECURITY.md).

## Owner checklist

- [ ] Confirm [the latest release](https://github.com/bigthonk/exograph/releases/latest)
      still matches the matrix. Reconcile the contribution guide’s “still a draft”
      wording with the frozen v2 contract.
- [ ] Approve the About text, homepage and topics. Approve or replace the placeholder
      before uploading any artwork.
- [ ] Before enabling forms or publishing notes, run
      `gh api repos/bigthonk/exograph/private-vulnerability-reporting --jq .enabled`
      and confirm it returns `true`. While signed out, check that the
      [security page](https://github.com/bigthonk/exograph/security) offers
      **Report a vulnerability**. With a non-collaborator account, follow the
      [security policy](../../../SECURITY.md) link to the private report form.
      Verify the form loads without submitting it.
- [ ] Approve the [draft release notes](release-notes.md) before updating the
      v0.1.0 release description. Keep the installation and checksum instructions.
- [ ] Review the [bug report](ISSUE_TEMPLATE/bug.yml) and
      [feature request](ISSUE_TEMPLATE/feature.yml). Only approved forms belong in
      `.github/ISSUE_TEMPLATE/`. These drafts are inactive. The proposal keeps blank
      issues available for questions that fit neither form.
