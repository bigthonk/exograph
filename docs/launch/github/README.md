# Exograph on GitHub

What the repository's page on GitHub says about Exograph, and what is still a draft.
The [README](../../../README.md) is the place for installation, status and limits.

## About

Set and read back on 24 December 2026.

**Description**

> Open-source shared memory for people and AI agents. Keep decisions with their authors, evidence and code in Markdown and Git, and search them over MCP. Runs on your computer; self-hosting is in preview.

**Homepage** <https://exograph.ai/>

**Topics** `agent-memory` `ai-agents` `ai-memory` `code-search` `git` `markdown` `mcp`
`mcp-server` `model-context-protocol` `rust`

Read them back with

```sh
gh api repos/bigthonk/exograph --jq '{description, homepage, topics}'
```

To change one, edit it here and run `gh repo edit bigthonk/exograph` with `--description`,
`--homepage`, `--add-topic` or `--remove-topic`. This needs admin access to the repository.

## Search engines

[scripts/discovery](../../../scripts/discovery/README.md) writes the website's `robots.txt`
and `sitemap.xml`, says how a new page gets into them and checks the deployed copies.

## Social preview

No image is uploaded, so GitHub draws its own card for links to the repository. An image
can only be set in the browser, under **Settings → General → Social preview**, by someone
with admin access. [social-preview.png](social-preview.png) is a 1280 × 640 placeholder about the invented
[Larkspur demo](../../../demo/scenario/larkspur.json) and is marked as one. Replace it before
uploading anything. To rebuild it from [the source](social-preview.svg), run
`resvg social-preview.svg social-preview.png` here with DejaVu Sans and DejaVu Sans Mono.

## Drafts that need the owner's approval

- [Release notes](release-notes.md) for v0.1.0. The published release has its own shorter
  text. Keep its installation and checksum instructions when replacing it.
- [Bug report](ISSUE_TEMPLATE/bug.yml) and [feature request](ISSUE_TEMPLATE/feature.yml)
  forms. They are inactive until they are copied to `.github/ISSUE_TEMPLATE/`. Before that,
  check while signed out that the [security page](https://github.com/bigthonk/exograph/security)
  offers **Report a vulnerability**, since the forms send security reports there.
