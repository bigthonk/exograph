# Which release does this client launch?

Before running the [installed handoff](../../eval/installed_handoff/README.md#release-and-checkout-results),
compare the program in each client's launch settings with the release you chose.
A checkout build can print the same version. A resolver installation can pin
different sources even when its backend matches.

Run from a trusted checkout with Python 3.11+ on Linux or macOS. Use a trusted,
local copy of the [release review](../../docs/launch/release-review/) for
**that release**. Use only files you may inspect, including the destinations
of symlinks. Keep the paths and results private. Work on stable local files
and repeat after any change.

## Check one installation

Suppose the handoff archive and extraction are already staged. Set
`CLIENT_BINARY` to the exact executable path recorded by the client. For the
[resolver](../resolve/README.md), take the value of `--binary` in the registered
arguments. Use the installer you retained from setup for `--helper`.

```sh
target=x86_64-unknown-linux-musl
stem=target/release-check/exograph-v0.2.0-$target
python3 -I packaging/release-inventory/reconcile.py \
  --inventory docs/launch/release-review \
  --archive "$target" "$stem.tar.gz" \
  --asset "$target" "$stem/exograph" \
  --binary "$target" "${CLIENT_BINARY:?set the configured path}" \
  --helper packaging/resolve/install.py
```

Omit files you don't have. Repeat options for other clients and platforms.
Use `--source examples/resolve-mcp/server.py` for a known checkout entry
point, or `--source rattle/rust/target/debug/exograph` for a known local build.
With a bare command or wrapper, first establish the actual path in the
client's launch environment. The tool never searches PATH, reads client
configuration, opens a vault, runs programs under inspection, unpacks
archives, downloads files or changes installations.

## Read the JSON

`entries` follows option order. Paths and file contents are omitted.
The release name and revision come from `candidate.json`. For each requested
target the tool looks up `exograph-<name>-<target>.tar.gz` in `SHA256SUMS`.
It takes the executable SHA-256 from `results/<target>.json` only if the
name, revision, target and archive SHA-256 agree.
[review.py](../../docs/launch/release-review/review.py) reads the candidate
and manifest and writes the per-target reports. Check its release decision
separately. Byte equality says nothing about failed checks or release holds.
Trust in the records comes from the operator. A checksum cannot authenticate
its own source.

| Entry | What the result establishes |
| --- | --- |
| `archive` | `matched` or `mismatch` compares the entire compressed file to the manifest. |
| `asset`, `binary` | `matched` or `mismatch` compares the extracted executable or client file independently to the recorded executable bytes for the requested target. |
| `source` | `source` records your declaration for a readable file. A binary with identical bytes gets `matches_source: true`. This cannot prove how it was built. |
| `helper` | `pin-match` or `pin-mismatch` compares the installer's literal top-level `REV` assignment to the candidate commit. This checks a declaration only. |
| Any | `unknown` means evidence is missing, unreadable, malformed or inconsistent. It gives no negative answer about the file. |

When readable assets are supplied, `matching_assets` lists their **one-based
entry numbers** with the same bytes as the binary, even across targets or
without a manifest. Two local copies can agree and both differ from the
release. A match on one row never clears another row's mismatch.

Exit 0 means all requested checks matched. Exit 1 flags a mismatch or a
declared source. Exit 2 means incomplete evidence or invalid arguments and
takes precedence over 1. Check every row. Inventory files and installer text
must be UTF-8, at most 1 MiB each, with no links within the inventory.
Explicit paths, including the inventory directory itself, can be symlinks.
Use ordinary regular files for the components.

## Follow up

- For a different or unknown binary, check the configured path and symlink
  destination. Obtain the trusted review for the intended target and compare
  a verified extraction with that path again. For a local build, check the
  checkout commit, working changes, build settings and build record separately.
- For a different pin, compare the saved installer with the intended commit
  and verify the resolver's four source digests using its installation record.
  An installed `.pyz` has no `REV` declaration. Without setup evidence its pin
  remains unknown. A matching declaration alone cannot verify its payload,
  imports or runtime behavior.
- Use the intended client target, one of `x86_64-unknown-linux-musl`,
  `aarch64-unknown-linux-musl`, `x86_64-apple-darwin` or `aarch64-apple-darwin`.
  The comparison neither detects host architecture nor tests launchability.
  Check an already running or remote server separately through your authorized
  session. Local files cannot identify the process answering that session.

Run `python3 -I packaging/release-inventory/test_reconcile.py -v` for a
synthetic exercise with temporary homes and local archives for all four
targets. It requires no client installation or published assets.
