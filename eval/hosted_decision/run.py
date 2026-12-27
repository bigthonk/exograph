"""Does a fresh hosted worker use a measurement to route an unseen batch?"""

import argparse
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "examples/hosted-smoke"))
from local_root import CHAINS, VAULT, LocalRoot  # noqa: E402
from mcp_http import Client, Failure, ToolError  # noqa: E402
from score import PHASES, QUERY, TASK, exercise, grade, oracle  # noqa: E402

BINARY = ROOT / "rattle/rust/target/debug/exograph"
PATH = "bench/pools.md"
TITLE = "Pool trial"
PRIVATE = "person/ada"
CANARY = "privatekiln"


class Mismatch(Exception):
    """A completed check gave a negative result."""


def require(condition, reason):
    if not condition:
        raise Mismatch(reason)


def identity(server, label):
    require(server["identity_trust"] == "credential" and server["chain"] == CHAINS[label].split(" > "),
            "identity")
    require(VAULT in server["vaults"] and (PRIVATE in server["vaults"]) == (label == "A"), "vault access")


@contextmanager
def session(endpoint, tokens, label):
    client = Client(label, endpoint, tokens[label], 40)
    client.initialize()
    try:
        identity(client.tool("status", {})["server"], label)
        yield client
    finally:
        client.close()


def append(writer, text, previous=None, vault=VAULT, *, path=PATH, title=TITLE):
    args = dict(vault=vault, note=path, verbosity="detailed")
    if previous and previous["note"] == path:
        args["expected_checksum"] = previous["checksum"]
    else:
        args["title"] = title
    if previous:
        text += f" [[{TITLE}#^{previous['written'][0]['line_id']}]]"
    args["observations"] = [dict(category="supersedes" if previous else "fact", text=text,
                                 provenance="stated", unsourced="synthetic benchmark")]
    receipt = writer.tool("note_append", args)
    require(receipt["author"]["chain"] == CHAINS["A"].split(" > ")
            and receipt["author"]["identity_trust"] == "credential", "author")
    require(receipt["vault"] == vault and receipt["note"] == path and not receipt.get("unresolved")
            and len(receipt["written"]) == 1 and f" {text} " in receipt["text"][0], "write")
    return receipt


def fresh(endpoint, token, task):
    """No writer state, seed, phase or expected answer crosses this boundary."""
    connection = dict(host=endpoint.host, port=endpoint.port, path=endpoint.path)
    request = dict(task=task, endpoint=connection, token=token)
    with tempfile.TemporaryDirectory() as home:
        done = subprocess.run([sys.executable, "-I", str(HERE / "receiver.py")],
                              input=json.dumps(request), capture_output=True, text=True,
                              env={"HOME": home}, cwd=home, timeout=120)
    if done.returncode:
        raise Failure("unavailable", "receiver_unavailable", "receiver failed")
    result = json.loads(done.stdout)
    if "failure" in result:
        raise Failure(result["failure"], result["reason"], "receiver failed")
    return result


def evidence(result, writes):
    """Tie the search, read and chain of corrections to A's actual writes."""
    identity(result["server"], "B")
    shared(result)
    return sources(result["search"], result["note"], writes)


def shared(result):
    encoded = json.dumps(result)
    require(CANARY not in encoded and PRIVATE not in encoded, "private disclosure")


def check_search(search, writes, paths=(PATH,)):
    shared(search)
    require(search["more"] is False and not any(search.get(k) for k in ("partial", "unindexed", "skipped"))
            and VAULT in search["vaults"] and len(search["hits"]) == len(writes), "search")
    for hit in search["hits"]:
        require(hit["loc"]["vault"] == VAULT and hit["loc"]["note"] in paths, "line location")


def sources(search, note, writes):
    if not writes:
        check_search(search, writes)
        require(note is None, "unexpected note")
        return [], []
    return checked_sources(search, {PATH: note}, writes)


def checked_sources(search, notes, writes):
    """Validate one replacement chain, including links across notes."""
    check_search(search, writes, notes)
    shared(notes)
    for path, note in notes.items():
        local = [write for write in writes if write["note"] == path]
        require(local and note["loc"] == dict(vault=VAULT, note=path, checksum=local[-1]["checksum"])
                and note["truncated"] is False and len(note["lines"]) == len(local), "read")
    locations, rows = [], []
    for write in writes:
        path = write["note"]
        note = notes[path]
        lines = note["text"].splitlines()
        stamp, = write["written"]
        number = stamp["line"]
        require(type(number) is int and 1 <= number <= len(lines), "line number")
        raw = lines[number - 1]
        line_id = hashlib.sha256(raw[2:].rstrip().encode()).hexdigest()[:12]
        require([raw] == write["text"] and line_id == stamp["line_id"], "line hash")
        locations.append(dict(note["loc"], lines=[number, number], line_id=line_id))
        rows.append(f"{VAULT}/{path}#^{line_id}")
    for index, (write, loc) in enumerate(zip(writes, locations)):
        note = notes[loc["note"]]
        matches = [item for item in note["lines"] if item["loc"] == loc]
        hits = [item for item in search["hits"] if item["loc"] == loc]
        require(len(matches) == len(hits) == 1, "line location")
        line, hit = matches[0], hits[0]
        require(hit["line"] == line and hit["text"] == write["text"] and line["author"] == write["author"]
                and line["write_id"] == write["write_id"], "read provenance")
        require(line.get("superseded_by", []) == locations[index + 1:index + 2], "replacement")
        if index:
            require(line["pointers"] == [dict(type="supersedes", target=TITLE, resolved=True,
                                              line_id=locations[index - 1]["line_id"])], "pointer")
    return sorted(rows), rows


@contextmanager
def trial(binary):
    host = LocalRoot(str(binary))
    try:
        endpoint, tokens = host.start()
        require(tokens["A"] != tokens["B"], "credentials")
        with session(endpoint, tokens, "A") as writer:
            append(writer, QUERY + " " + CANARY, vault=PRIVATE)
            with session(endpoint, tokens, "B") as other:
                try:
                    other.tool("read", dict(vault=PRIVATE, note=PATH))
                except ToolError as error:
                    if error.reason != "tool_not_found":
                        raise
                else:
                    raise Mismatch("private read")

            yield endpoint, tokens, writer
    finally:
        host.remove()


def steps(writer, observations):
    writes = []
    for name, count in PHASES.items():
        if count > len(writes):
            writes.append(append(writer, observations[len(writes)], writes[-1] if writes else None))
        task = dict(TASK, jobs=None) if name == "underspecified" else TASK
        yield name, task, writes.copy()


def replay(binary, seed):
    phases = {}
    observations, costs = exercise(seed)
    with trial(binary) as (endpoint, tokens, writer):
        for name, task, writes in steps(writer, observations):
            result = fresh(endpoint, tokens["B"], task)
            search, read = evidence(result, writes)
            observed = dict(task=task, search=search, read=read, answer=result["answer"])
            verdict = grade(oracle(name, costs.get(name), read), observed)
            require(verdict == "pass", name + " " + verdict)
            phases[name] = observed
    return dict(deterministic_replay="pass", seed=seed, phases=phases, observations=observations,
                external_client="not_run", verified_model="unverified")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    # Preserve an explicit ./ prefix so LocalRoot never searches PATH for that build.
    parser.add_argument("--binary", default=str(BINARY))
    parser.add_argument("--seed", type=int, default=secrets.randbits(32))
    args = parser.parse_args()
    try:
        print(json.dumps(replay(args.binary, args.seed), indent=2))
        return 0
    except Mismatch as error:
        failed, reason = True, str(error)
    except Failure as error:
        failed, reason = error.kind in ("wrong_answer", "permission"), error.reason
    except (KeyError, IndexError, TypeError, ValueError, AttributeError):
        failed, reason = True, "malformed_response"
    except (OSError, subprocess.SubprocessError) as error:
        failed, reason = False, type(error).__name__
    print(json.dumps(dict(deterministic_replay="fail" if failed else "incomplete", seed=args.seed, reason=reason,
                          external_client="not_run", verified_model="unverified")))
    return 1 if failed else 2


if __name__ == "__main__":
    raise SystemExit(main())
