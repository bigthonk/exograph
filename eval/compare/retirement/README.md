# Cargo retirement benchmark

The [December 31 comparison](apple-silicon/README.md) checks the packaged portable build against the public SQLite archive for the cutover. Reproduce it without the former root workspace. The matched model experiment below is deferred and remains separate from offline replay.

## Historical Linux run, 2026-12-24

**Control retained in Git and release archives.** The packaged build reproduced the archived
tool success and error flags. A [second replay](#response-comparison-2026-12-25)
also compared the two binaries' responses. We have no new agent answers, token totals or
paid cost measurements. The [199/199](../results/2026-12-18/README.md)
belongs to the December 18 source build. [Issue #571](https://github.com/bigthonk/exograph/issues/571)
tracks the comparison.

## What ran

One Linux x86-64 run per binary with Git 2.43.0, Python 3.12.3, private
homes and the December 18 wording. The harness checkout started at
`d9f0e80c375ec99ffb4bf8c2fc2a3bf22da2ca0a`. The replay used this PR's
[driver](../retirement.py) and [adapter](../systems.py). Both executables
report `exograph 0.1.0`.

| Input | Revision or source | SHA-256 |
|---|---|---|
| [#351 development archive](https://github.com/bigthonk/exograph/actions/runs/51499638672/artifacts/17732747630), x86_64-unknown-linux-musl | [release run](https://github.com/bigthonk/exograph/actions/runs/51499638672) at `51fc99ea220be5a67d2ab98da5c12a4ddf3eab7b` | `50ce82b9069c0321c8e046b1bcaa0e93f4fb231f9931b20b80b924bacc1e5810` |
| `target/571/package/exograph` | extracted from that archive | `b55f12fc4f1cb677e513bc470d901d63b56cc8f46c44068d440ff5e41106fc9e` |
| `target/571/original/exograph` | local release rebuild of `6bc1419e83f798681edb7e5dbfbb7c39be430622` | `c84538f54de549aef9691474ddc03fbc3ca1285b0d90ac7721fcfbc3230d9d43` |

Paths are relative to the checkout. The runner resolves the absolute paths
and passes each directly. The development archive can expire. Check the
hash before comparing another build, even if the version matches.

| Measurement | [Package](candidate.jsonl) | [Original](original.jsonl) |
|---|---:|---:|
| First sync, 529 writes and plain workspace together | 164.74 s | 163.52 s |
| Indexed heads at the recorded pins | 8/8 | 8/8 |
| Direct access checks, including 18 denials | 36/36 | 36/36 |
| Direct chain and owner checks | 10/10 and 8/8 | 10/10 and 8/8 |
| Replayed calls with the archived success/error flag | 423/423 | 423/423 |
| Median time per tool call | 23.895 ms | 4.202 ms |
| p95 time per tool call, nearest rank | 292.384 ms | 22.669 ms |

A row in each JSONL file holds the question ID, one flag per call in
[archive order](../results/2026-12-18/exograph2.json) (1 means an error),
and microseconds per call. The 423 calls across 199 IDs include 51 expected
errors and three adapter responses for chains denied at startup. We used
the live pagination cursors for k33 and looked up the new line IDs by
event text for g071–g080. The old handles caused 12 errors on a fresh store.
Timing excludes those extra reads, startup and model calls. The host was
shared and other builds ran during the measurements. These data cannot
establish equal response content, agent accuracy or a stable slowdown.

The package also passed 18 non-UI [compatibility groups](../../../fixtures/compat/README.md)
(1,694 expectations with existing marks), and the [local suite](../../rewrite/README.md)
including five identical reads after rebuild. The two UI groups need
embedded-page expectations. The direct smoke probes covered a symbol (c1),
an attributed line (g041), a hidden vault (g099) and a refused session
(g128). No paid smoke, full agent trial, Set 3 store or UI comparison ran.
A startup race on refused chains sometimes broke the initialize pipe.
Only an explicit refusal of the selected identity now becomes a status
tool. An unrelated startup failure stops `retirement.py` and `trials.py`.
The older `run.py` records a harness error and continues.

## Response comparison, 2026-12-25

Using [the harness at b8c22a304](https://github.com/bigthonk/exograph/tree/b8c22a304153428078fcce59b4cbad8b3f28d839/eval/compare),
we replayed the 423 archived tool calls against fresh Set 2 stores with
the same executables. Both passed all 54 direct checks again. In
[responses.jsonl](responses.jsonl) each question ID has one mark per call
in archive order.

| Mark | Calls | What matched |
|---|---:|---|
| `=` | 311 | Identical text returned by the adapter, including any error message |
| `w` | 112 | Equal search JSON after mapping write IDs to seed events and ignoring JSON formatting |
| `!` | 0 | Responses differed |

Three of the 311 identical replies came from the adapter after the servers
refused a session. They establish agreement on refusal only. Each store
gives a write its own handle. For successful searches we look up
each `hits[].line.write_id` in that store's seed log and compare the event
IDs, even when the handles look the same. We compare the rest of the JSON
with object keys sorted, preserving array order. Other replies must match as
text. We compare the full adapter output before the agent's length limit.
The archive supplies the requests. It does not store the original tool
output. This check cannot detect an error shared by both binaries or predict
which tools an agent would choose today.

The first Set 3 write failed on both binaries before a model was called.
The seeder used the final roster to identify a person who had since left
as an agent. This affected 800 of the 8,693 historical chains, including
the plain workspace's Git trailers. The seeder now uses the full roster for
identity kinds and still uses each day's membership for permissions.
The preflight checks every Git commit's `Chain` trailer against the events.
Move aside any partial Set 3 directories made with the old seeder, including
their plain workspaces, before rebuilding.

## Recompute offline

From the repository root, without binaries, API access or the network:

```sh
python3 eval/compare/run_test.py
python3 eval/compare/retirement.py
python3 eval/compare/report.py eval/compare/results/2026-12-18 --check
python3 eval/compare/gate.py eval/compare/results/2026-12-18
```

The last two commands check historical results only. The archived plain
agent used alice instead of amara on 16 code questions. Use the question
file's identities in all new arms. The ten chain prompts in today's
generated set differ from the archive. All other fields, including the
199 IDs, askers and expected answers, match.

## Rebuild the inputs and repeat the free checks

Use a fresh directory, trusted public clones and a disposable environment
without secrets. Download the archive and rebuild the control. The original
can vary by compiler or build path. For free replay alone, pass the verified
local rebuild's digest with `--original-sha256` if it differs.
Preserve both measured executables for the paid command. It requires the
exact hashes above and stops if a substitute build differs.

```sh
set -eu
W="$PWD/target/571"
mkdir -p "$W"/{home,package,original,original-src,corpus,corpus3,pinned}
gh run download 51499638672 --name build-x86_64-unknown-linux-musl --dir "$W/package"
gh run download 51499638672 --name exograph-release --dir "$W/dist"
(cd "$W/package" && grep x86_64-unknown-linux-musl ../dist/SHA256SUMS | sha256sum -c - &&
 tar -xzf *.tar.gz --strip-components=1)
git archive 6bc1419e83f798681edb7e5dbfbb7c39be430622 Cargo.toml Cargo.lock src rust-toolchain.toml docs/contract LICENSE README.md |
  tar -x -C "$W/original-src"
export CARGO_TARGET_DIR="$PWD/target" CARGO_BUILD_JOBS=2
cargo build --manifest-path "$W/original-src/Cargo.toml" --release --locked --bin exograph
cp target/release/exograph "$W/original/"
sha256sum "$W/package/exograph" "$W/original/exograph"
```

The shell examples use Bash. Clone the eight [Set 2 repositories](../../../docs/EVAL.md#corpus)
and the additional nine [Set 3 repositories](../../../docs/EVAL.md#comparison-set-3-a-larger-organisation-conflicts-and-code-across-repositories).
Pin a **named branch**. With detached heads the package's sync returned
success but six repositories had no indexed ref. The driver now rejects
that state. New tags also change generator output.

```sh
python3 - <<'PY'
import json, subprocess
from pathlib import Path
work = Path("target/571")
for n, file, repos in [
    (2, "results/2026-12-18/questions.json", "BurntSushi/memchr BurntSushi/aho-corasick pallets/click spf13/pflag spf13/cobra sindresorhus/ky google/gson DaveGamble/cJSON"),
    (3, "sets/set3-questions.json", "pallets/flask pallets/werkzeug pallets/jinja pallets/markupsafe pallets/itsdangerous spf13/viper spf13/afero spf13/cast gohugoio/hugo"),
]:
    heads = json.loads((Path("eval/compare") / file).read_bytes())["heads"]
    for repo in repos.split():
        name = repo.split("/")[-1]
        path = work / ("corpus" if n == 2 else "corpus3") / name
        subprocess.run(["git","clone","--no-checkout",f"https://github.com/{repo}.git",path], check=True)
        git = ["git","-C",str(path)]
        subprocess.run(git + ["switch","-c","eval-pin",heads[name]], check=True)
        cutoff = "2026-12-03" if n == 2 else "2026-12-05"
        tags = subprocess.check_output(git + ["for-each-ref","--format=%(creatordate:short) %(refname:strip=2)","refs/tags"], text=True)
        for row in tags.splitlines():
            date, tag = row.split()
            if date > cutoff:
                subprocess.run(git + ["tag","-d",tag], check=True)
        if n == 2:
            (work / "corpus3" / name).symlink_to(path.resolve())
PY
```

This excluded memchr 2.8.4, ky v2.3.0, cast v1.11.0 and seven Hugo tags
after v0.171.1. Recheck generated files before using the clones. Both
organisations regenerated byte for byte. The 210-question Set 3 check passed
with Python 3.9.25. Python 3.12.3 produced 211 questions, diverging at t008.
The code generator skips files its Python AST parser cannot read, and
Click's utils.py uses pattern matching introduced in Python 3.10.

```sh
C=eval/compare
python3 "$C/orggen.py" "$W/corpus" "$W/control"
cmp "$W/control/org.json" "$C/sets/set2-org.json"
cp "$C/sets/set2-questions.json" "$W/control/questions.json"
python3 "$C/check.py" "$W/corpus" "$W/control"
python3 "$C/orggen3.py" "$W/corpus3" "$W/control3"
cmp "$W/control3/org.json" "$C/sets/set3-org.json"
cp "$C/sets/set3-questions.json" "$W/control3/questions.json"
python3.9 "$C/check.py" "$W/corpus3" "$W/control3" --set3

clean_eval() { env -i HOME="$W/home" PATH=/usr/bin:/bin "$@"; }
bin="$W/package/exograph"
clean_eval python3 eval/rewrite/run.py --binary "$bin" --revision 51fc99ea220be5a67d2ab98da5c12a4ddf3eab7b
cargo build --locked -p exo_compat
clean_eval target/debug/exo_compat check --binary "$bin" $(python3 -c 'import json; print(" ".join(g for g in json.load(open("fixtures/compat/manifest.json"))["groups"] if not g.startswith("ui")))')
for arm in candidate original; do
  if [ "$arm" = candidate ]; then run="$W/pinned"; else run="$W/original"; bin="$run/exograph"; fi
  cp "$C/sets/set2-org.json" "$run/org.json"
  cp "$C/results/2026-12-18/questions.json" "$run/questions.json"
  clean_eval /usr/bin/time -f '%e' -o "$run/seed.time" python3 eval/rewrite/checked.py "$bin" "$C/seed2.py" "$run" "$W/corpus" --exograph "$bin" --v2 > "$run/seed.log"
  clean_eval python3 "$C/retirement.py" --replay "$arm" > "$W/$arm.jsonl"
done
clean_eval python3 "$C/retirement.py" --compare > "$W/responses.jsonl"
```

To prepare the two Set 3 stores and verify the indexed heads and session
permissions for both sets without a key or model, run the paid runner's
setup step from the repository root after preparing Set 2 and both corpora.
Both executables must have the exact hashes above. This can take hours.
The runner reuses complete stores and checks them again before the first request.

```sh
env -i HOME="$PWD/target/571/home" PATH=/usr/bin:/bin PYTHONPATH=eval/compare python3 -c '
from pathlib import Path
import trials
for n in (2, 3):
    trials.prepare(Path("target/571").resolve(), n)
    print("Set", n, "verified", flush=True)
'
```

## Paid step, pending owner approval

Use the exact inputs above and a scoped API key stored separately from
every checkout, workspace and store. The plain adapter has access to all
synthetic notes. Run in an isolated environment. Keep the private logs,
full answers, paths and key out of version control. Only after approval,
set `EVAL_ENV_FILE` to the file containing `ANTHROPIC_API_KEY=...` and
`APPROVED_USD` to the approved whole-dollar ceiling, from 6 to 160.
Allow at least $95 for even the optimistic two-set estimate including
the request reserve. No cap guarantees completion. Run once:

```sh
python3 eval/compare/trials.py --env-file "$EVAL_ENV_FILE" --cap-usd "$APPROVED_USD"
```

- Follow the [audit and acceptance table](https://github.com/bigthonk/exograph/issues/571#issuecomment-8019761524)
  with **two trials**. Require both correct for a majority. Report ties as
  unresolved, and require all 40 Set 2 abstentions across the two trials.
  The archived wording of g041 and g043 is [ambiguous](../../../docs/EVAL.md).
  A miss on either in a full candidate trial keeps Set 3 closed, even
  though the smoke check accepts a parsed answer on g041.
  No product or prompt tuning on Set 3. The 202 holdout IDs include 24
  familiar forms. Report t032–t039, eight exact Set 2 copies, separately.
  No published tuning run was found. Prior private exposure remains unknown.
- Nine smoke questions (c1, g041, g099 on each arm) are separate. Then
  run all 199 in matched arms, using the same agent loop, `claude-opus-5-5`
  low, 24 turns, 8,000 output tokens per turn and 12,000 characters per
  result. Before billing, the runner seeds both Set 3 stores, checks all
  17 indexed heads and verifies both Set 2 stores. It opens each distinct
  session on both binaries for both sets to check refusals and write tools.
  If seeding stops before billing, move the incomplete
  `target/571/set3-<arm>` directory aside before trying again.
  It asks no Set 3 question until Set 2 passes. Each arm gets all 17
  repository names on Set 3. Eight vault-role cases run last on fresh
  copies, with no plain write arm. The totals show each arm's question
  count. Compare the two binaries on 202 holdout IDs and the plain agent
  on just the 194 read cases. Total 2,447 agent sessions.
  Read the final messages and review all misses, abstentions, access and
  write outcomes before deciding. The scores cannot rule out disclosures
  in intermediate tool output. Set 3 has no equivalent of access2.py.
- Archive-based estimate, including a small smoke allowance, about
  $89–105 at Set 2 usage or $135–159 at double that usage on Set 3.
  The [standard rates](https://platform.claude.com/docs/en/about-claude/pricing)
  used per million tokens are $4 uncached, $5 for five-minute writes,
  $0.20 for cache hits and $20 output. Confirm rates and set a provider
  spend limit before running. The shared ledger reserves up to 1,048,576
  input tokens at the write rate plus the full output budget before each
  request. At a $160 cap the last request must start by about $154.60.
  Before opening Set 3, the runner requires room to spend the full Set 2
  amount again (including smoke) plus one reserve. After the first Set 3
  trial it checks the cost of repeating that trial plus one reserve.
  It stops if either projection or a request exceeds the cap. The $159
  planning case would therefore stop early. Explicit 429 and 529 rejections
  get at most five retries with backoff under the same reservation.
  Integer `Retry-After` values extend each delay up to 240 seconds.
  Longer requested delays stop the run.
  The latency gate subtracts time spent on rejections, backoff and budget
  waits. Each row records both elapsed `seconds` and `wait_seconds`.
- Ambiguous charges stop the run. Completed answers remain on disk but
  the runner cannot resume them. It refuses an existing `target/571/paid/`.
  Reconcile interrupted runs before any further spend. The ledger uses
  tenths of a microdollar.
  The program prints confirmed and reserved totals even on early stops
  during trials and stores private per-arm JSONL and frozen
  hashes. No release action follows. Billing adjustments, machine time,
  storage and subsequent operating costs are outside these estimates.
