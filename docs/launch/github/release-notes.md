# Exograph v0.1.0 · 17 December 2026

Exograph’s first public release is **pre-alpha**. Give one assistant a memory it can search next session, or connect a second assistant to the same notes. Exograph stores the notes as Markdown in local Git repositories. You choose when to commit local changes.

[Download v0.1.0](https://github.com/bigthonk/exograph/releases/tag/v0.1.0) for macOS or Linux on x86_64 or arm64. You’ll also need Git.

1. Download `install.sh` and `SHA256SUMS` from this release into the same directory. There, verify the script with `sha256sum -c SHA256SUMS --ignore-missing` (on macOS, `shasum -a 256 -c SHA256SUMS --ignore-missing`). Once you see `install.sh: OK`, run `sh install.sh` and follow any `PATH` instructions. This copy defaults to v0.1.0. The script command in the [install guide](https://github.com/bigthonk/exograph/blob/v0.1.0/README.md#install) fetches the latest release.
2. Run `exograph init` to create a local root and register detected clients. To connect just Cursor, for example, run `exograph init --client cursor` instead. Restart the client.
3. Ask “Use Exograph to remember that we deploy on Thursdays.” In a new session, ask “Use Exograph to find our deploy day. Who wrote that note?”

The eight MCP tools can search notes and indexed repositories, read exact text, trace symbols and Git history, and append a line with its author and evidence.

Treat local clients as trusted. They choose their identity at startup, and every caller can read the root’s indexed code. Hosted HTTP is a preview and requires a separate TLS proxy for remote use.

[Contribute](https://github.com/bigthonk/exograph/blob/main/CONTRIBUTING.md) · [Security policy](https://github.com/bigthonk/exograph/blob/main/SECURITY.md)
