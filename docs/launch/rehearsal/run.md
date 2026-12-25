# Repeat the rehearsal

Use a clean, full checkout on Linux x86-64 with Git, curl, Python 3.11+, Node 24,
npm and GitHub CLI signed in for Actions artifacts. Work from the repository
root. Keep the staging directory, browser logs and sign-in links private.

To reproduce this record, use commit `f22fcd27f7d5056bce26eb0f2918a9c64462d512`.
It has the rehearsal tests and the same site, handoff fixture and release
records as the Pages revision below. That earlier revision alone lacks the tests.

## Stage fresh downloads

Run the three blocks together as a private Bash script. A failed command
can exit the shell. The public fetch uses the homepage’s latest route without
credentials. Stop if it has changed. The Actions artifact is the one from
[release review](../release-review/README.md) and expires in March 2027.
If missing, leave that comparison unverified. Never substitute a local build.

```sh
set -eu
REHEARSAL=$(mktemp -d)
export REHEARSAL
printf 'Private staging directory %s\n' "$REHEARSAL"
mkdir "$REHEARSAL/public"
for file in SHA256SUMS install.sh \
  exograph-v0.1.0-x86_64-unknown-linux-musl.tar.gz exograph-v0.1.0-aarch64-unknown-linux-musl.tar.gz \
  exograph-v0.1.0-x86_64-apple-darwin.tar.gz exograph-v0.1.0-aarch64-apple-darwin.tar.gz
do
  curl -fsSL "https://github.com/bigthonk/exograph/releases/latest/download/$file" \
    -o "$REHEARSAL/public/$file"
done
curl -fsSL https://github.com/bigthonk/exograph/releases/download/v0.1.0/install.sh \
  -o "$REHEARSAL/quickstart.sh"
cmp "$REHEARSAL/quickstart.sh" "$REHEARSAL/public/install.sh"
gh run download 51800171041 -R bigthonk/exograph -n exograph-release -D "$REHEARSAL/candidate"
(cd ui && npm ci && npx playwright install chromium-headless-shell)
```

## Check offline

For a new rehearsal, export `HEAD` in the new checkout and record its revision.
Run the other checks, including Atlas capture, on the same checkout.
For a different release or candidate, first review the run number, archive
names, checksum pins, version and expected commands against that build.

```sh
here=docs/launch/rehearsal
python3 scripts/pages/pages.py export 507521e6db7d1e1de1cd834e4e333f1f49af0afd "$REHEARSAL/site"
python3 scripts/pages/pages.py check "$REHEARSAL/site"
node --test "$here/journey.test.mjs"
python3 -B "$here/downloads_test.py"
python3 docs/launch/release-review/review.py decide
python3 docs/launch/community/check.py
node --test demo/atlas-film/exports/cut.test.mjs
python3 eval/launch_metrics/scorecard.py eval/launch_metrics/fixture --as-of 2027-03-30
```

Expect four browser passes and two download passes. Before each install the
tests check that build's manifest, all four archives and installer against
pinned hashes. Only the native archive runs. A pass reproduces the [hold](README.md).
The release table should show four holds. The film bytes test skips without
private media. Compare the synthetic counts with the [fixture](../../../eval/launch_metrics/fixture/report.md).

## Check privacy separately

```sh
ATLAS_CAPTURE=1 node --test site/atlas/*.test.mjs
atlas=0
card=0
python3 scripts/launch-privacy/preflight.py check site/atlas/tests/manifest.json target/atlas || atlas=$?
python3 scripts/launch-privacy/preflight.py check "$here/social.json" "$REHEARSAL/site/social" || card=$?
echo "Atlas exit $atlas"
echo "Card exit $card"
case "$atlas,$card" in
  0,0) exit 0 ;;
  3,0|0,3|3,3) exit 3 ;;
  *) exit 1 ;;
esac
```

Both preflights ran and the script ended with 3 here, pending human review.
Any preflight error makes the last block exit 1. Only 0 clears a folder.
See the [review instructions](../../../scripts/launch-privacy/README.md).
Repeat on any changed input. These manual tests do not run in CI.
