#!/usr/bin/env python3
"""Can another installed client recover a corrected decision by its old wording?"""
import argparse
from contextlib import ExitStack, contextmanager
import http.client
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.error
import zlib

from clients import (
    ALL_CLIENTS,
    CLI_CLIENTS,
    Client,
    Home,
    REPO,
    RESOLVER,
    file_identity,
    parse_exograph_version,
    probe_binary,
    probe_environment,
    require,
)
from release import (
    ArchitectureError,
    ChecksumError,
    DEFAULT_RELEASE,
    RELEASE_BASE_URL,
    TARGETS,
    host_target,
    stage_release,
)

CLIENTS = CLI_CLIENTS
PROJECT = "example.test/farm/deliveries"
TEAM = "team/farm"
NOTE = "decisions/deliveries.md"
QUERY = "orchard pickup"
OLD = "Schedule the orchard pickup for Monday"
REASON = "the van is available"
NEW = "Collect the crates on Friday"
OTHER = "Collect the crates on Wednesday"
PRIVATE = "locker key"
CANARY = "VioletPine742"
SOURCE = "sources/revision.md"
PASSAGE = f"m2 mira: {NEW} because the cold store opens then."
CAPTURE = REPO / "examples/dev-memory"
SRC_REF_RE = re.compile(r"src:\[\[([^\]]+)\]\]\s+@([A-Za-z0-9_-]+)")

EXIT_PASS = 0
EXIT_FAIL = 1
EXIT_INCOMPLETE = 2

EXECUTION_BOUNDARIES = {
    "scripted_registration": [
        "exograph init --client in disposable temporary homes (real user configs untouched)",
        "packaging/resolve/install.py --apply for claude-code and codex only",
        "exograph.toml and synthetic local git repository setup",
    ],
    "real_stdio_exchange": [
        "live MCP 2025-06-18 stdio launch of the exact command read back from each client config",
        "initialize serverInfo and live exograph status server.version / chain verification",
        "live search, read, and (where supported) resolve tool calls over stdio",
        "atomic os.replace binary swap with live open-session and fresh-session stdio status probes",
    ],
    "simulated_steps": [
        "people (Alex, Mira, Blair) and conversation prompts",
        "human preview approval (examples/dev-memory check.py -> save.py)",
        "tool selection, call ordering, and human CLI correction calls (exograph call)",
        "pre-swap version label in default single-binary swap check (simulated version proxy unless --pre-swap-binary is supplied)",
    ],
    "interactive_model_decision": {
        "exercised": False,
        "notes": (
            "No LLM or paid model call runs. Autonomous tool choice, interactive client UI "
            "permission prompts, client app reload behavior, and model synthesis are unverified."
        ),
    },
}

_VERSION_PROXY_PY = """import json, os, subprocess, sys, threading

real_bin, fake_ver = sys.argv[1], sys.argv[2]
args = sys.argv[3:]
if args == ["--version"]:
    print(f"exograph {fake_ver}")
    sys.exit(0)
if args and args[0] == "serve":
    proc = subprocess.Popen(
        [real_bin, *args],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=sys.stderr,
    )
    def forward_in():
        try:
            for chunk in iter(lambda: sys.stdin.buffer.readline(), b""):
                proc.stdin.write(chunk)
                proc.stdin.flush()
        finally:
            try:
                proc.stdin.close()
            except OSError:
                pass
    threading.Thread(target=forward_in, daemon=True).start()
    try:
        for raw in proc.stdout:
            try:
                msg = json.loads(raw.decode("utf-8"))
            except Exception:
                sys.stdout.buffer.write(raw)
                sys.stdout.buffer.flush()
                continue
            res = msg.get("result")
            if isinstance(res, dict):
                sinfo = res.get("serverInfo")
                if isinstance(sinfo, dict) and sinfo.get("name") == "exograph":
                    sinfo["version"] = fake_ver
                sc = res.get("structuredContent")
                if isinstance(sc, dict) and isinstance(sc.get("server"), dict) and "version" in sc["server"]:
                    sc["server"]["version"] = fake_ver
                    content = res.get("content")
                    if isinstance(content, list) and len(content) == 1 and isinstance(content[0], dict):
                        content[0]["text"] = json.dumps(sc)
            sys.stdout.buffer.write((json.dumps(msg) + "\\n").encode("utf-8"))
            sys.stdout.buffer.flush()
    finally:
        try:
            proc.stdin.close()
        except OSError:
            pass
        if proc.poll() is None:
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
    sys.exit(proc.wait())
os.execv(real_bin, [real_bin, *args])
"""


def write_version_proxy(proxy_path, real_binary, fake_version):
    """Write a POSIX shell wrapper that proxies `real_binary` with a distinct version tag."""
    proxy_path = Path(proxy_path)
    proxy_path.parent.mkdir(parents=True, exist_ok=True)
    helper = proxy_path.with_name(proxy_path.name + ".helper.py")
    helper.write_text(_VERSION_PROXY_PY, encoding="utf-8")
    wrapper = (
        "#!/bin/sh\n"
        f"exec {shlex.quote(sys.executable)} -I {shlex.quote(str(helper))} "
        f"{shlex.quote(str(real_binary))} {shlex.quote(fake_version)} \"$@\"\n"
    )
    with tempfile.NamedTemporaryFile(dir=proxy_path.parent, mode="w", encoding="utf-8", delete=False) as tmp:
        tmp_path = Path(tmp.name)
        try:
            tmp.write(wrapper)
            tmp.close()
            os.chmod(tmp_path, 0o755)
            os.replace(tmp_path, proxy_path)
        finally:
            tmp_path.unlink(missing_ok=True)
    return proxy_path


@contextmanager
def stage(name):
    try:
        yield
    except Exception as error:
        raise RuntimeError(f"{name} failed: {error}") from error
    print(f"  ok  {name}")


def setup(home, binary, root, writer, reader, expected_version=None):
    print(
        home.run(binary, "--version").strip(),
        f"Python {sys.version.split()[0]}",
        home.run("git", "--version").strip(),
    )
    repo = home.path / "deliveries"
    home.run("git", "init", "-q", "-b", "main", repo)
    (repo / "README.md").write_text("# Farm deliveries\n", encoding="utf-8")
    home.run("git", "-C", repo, "add", "README.md")
    home.run(
        "git", "-C", repo, "-c", "user.name=Test", "-c", "user.email=test@example.test",
        "commit", "-qm", "Start deliveries",
    )
    vault = root / "vaults" / TEAM
    (vault / "sources").mkdir(parents=True)
    (vault / "sources/plan.md").write_text(
        f"# Farm plan\n\nm1 alex: {OLD} because {REASON}.\n", encoding="utf-8"
    )
    (vault / SOURCE).write_text(
        f"# Revised plan\n\nm1 mira: Cancel the van.\n{PASSAGE}\n", encoding="utf-8"
    )
    (root / "exograph.toml").write_text(
        f"""schema = 2
organisation = "farm"
[people.alex]
teams = ["farm"]
[people.blair]
teams = ["farm"]
[people.mira]
teams = ["farm"]
[agents.{writer.name}]
owner = "person:alex"
[agents.{reader.name}]
owner = "person:blair"
[[repo]]
url = {json.dumps(repo.as_uri())}
id = "{PROJECT}"
refs = ["main"]
""",
        encoding="utf-8",
    )
    home.run(binary, "sync", "--root", root)
    for client in writer, reader:
        client.install(binary, root, expected_version=expected_version)


def capture(writer, root, binary, shared):
    config = writer.path / ".exograph-dev.json"
    config.write_text(
        json.dumps(
            dict(
                project=PROJECT,
                root=str(root),
                binary=str(binary),
                person=writer.chain[0],
                agent=writer.chain[1],
                capture="ask",
            )
        ),
        encoding="utf-8",
    )
    claim = dict(category="decision", provenance="stated")
    options = ["--config", config]
    if shared:
        claim.update(text=OLD, because=REASON, sources=[dict(title="Farm plan", at="m1", quote=OLD)])
        options += ["--share", TEAM]
    else:
        claim.update(text=f"Store the {PRIVATE} under {CANARY}", unsourced="private instruction")
    data = json.dumps(dict(note=NOTE, title="Deliveries", claims=[claim]))
    preview = writer.run(sys.executable, CAPTURE / "check.py", *options, data=data)
    codes = re.findall(r"save\.py ([0-9a-f]{16})\b", preview)
    require(len(codes) == 1 and claim["text"] in preview, "no matching preview")
    saved = writer.run(sys.executable, CAPTURE / "save.py", codes[0], *options, data=data)
    require(
        saved.startswith("Saved, and read back:") and claim["text"] in saved,
        "capture readback failed",
    )
    line, = re.findall(r" \^([0-9a-f]{12})\n", saved)
    return line


def human(home, binary, root, person, category, action, target):
    line = dict(category=category, text=f"{action} [[{NOTE}#^{target}]]", provenance="stated")
    if category == "supersedes":
        line["sources"] = [dict(title="Revised plan", at="m2")]
    else:
        line["unsourced"] = "loading crew meeting"
    caller = (binary, "call", "--root", root, "--as", person)
    address = dict(note=NOTE, vault=TEAM)
    before = json.loads(home.run(*caller, "read", json.dumps(address)))
    args = dict(
        address,
        observations=[line],
        verbosity="detailed",
        expected_checksum=before["loc"]["checksum"],
    )
    result = json.loads(home.run(*caller, "note_append", json.dumps(args)))
    require(
        result["author"]["chain"] == [person]
        and result["author"]["kind"] == "human"
        and not result.get("unresolved"),
        f"{category} was not recorded as requested",
    )
    written, = result["written"]
    quote, = result["text"]
    require(quote.startswith(f"- [{category}] {line['text']} "), f"wrong {category} action")
    return written, quote


def key(line_id):
    return f"{TEAM}:{NOTE}#^{line_id}"


def search(reader, query, expected_vaults=None):
    page = reader.call("search", query=query, scope=["notes"], verbosity="detailed")
    required_vaults = expected_vaults if expected_vaults is not None else (TEAM, "person/blair")
    require(
        page["more"] is False
        and all(v in page["vaults"] for v in required_vaults)
        and not any(page.get(k) for k in ("partial", "unindexed", "match", "cut", "skipped")),
        "incomplete search",
    )
    return page["hits"]


def retrieved(reader, old, correction):
    hits = [
        h
        for h in search(reader, QUERY)
        if h["loc"].get("line_id") == old
        and h["loc"]["vault"] == TEAM
        and h["loc"]["note"] == NOTE
    ]
    require(len(hits) == 1, "old wording did not find the saved line")
    link, = hits[0]["superseded_by"]
    require(
        link["lines"] == [correction["line"]] * 2
        and link["line_id"] == correction["line_id"]
        and link["note"] == NOTE
        and link["vault"] == TEAM,
        "search did not point to the correction",
    )
    return link


def resolved(answer, writer_chain, old, correction):
    require(
        answer["state"] == "current",
        f"expected current, got {answer['state']} ({answer['reason']})",
    )
    current, = answer["current"]
    previous, = answer["previous"]
    require(
        previous["id"] == key(old)
        and f"{OLD} (reason: {REASON})" in previous["quote"]
        and previous["by"]["chain"] == writer_chain
        and previous["ended"]["how"] == "replaced"
        and previous["has_source"]
        and previous["sources"][0]["target"] == "Farm plan",
        "original sourced decision missing from history",
    )
    require(
        current["id"] == key(correction["line_id"])
        and NEW in current["quote"]
        and current["provenance"] == "stated"
        and current["by"]["chain"] == ["person:mira"]
        and current["by"]["kind"] == "human"
        and current["replaces"] == [previous["id"]]
        and previous["replaced_by"] == [current["id"]],
        "wrong action, author or replacement",
    )
    return current


def cite(reader, receipt, link, quote):
    require(
        receipt["quote"] == quote
        and receipt["line"] == link["lines"][0]
        and all(receipt[k] == link[k] for k in ("vault", "note", "checksum")),
        "correction location or quote differs from write and search",
    )
    source, = receipt["sources"]
    require(
        receipt["has_source"]
        and source["resolved"]
        and source["target"] == "Revised plan"
        and source["at"] == "m2"
        and source["file"],
        "correction lacks a resolved citation",
    )
    loc = source["file"]
    read = reader.call("read", vault=loc["vault"], note=loc["note"])
    require(
        loc["vault"] == TEAM
        and loc["note"] == SOURCE
        and not read["truncated"]
        and all(read["loc"][k] == loc[k] for k in ("vault", "note", "checksum"))
        and PASSAGE in read["text"].splitlines(),
        "cited passage or version does not match",
    )
    print(f"  {receipt['id']} {receipt['quote']}")
    print(f"  {loc['vault']}/{loc['note']} @{source['at']} - {PASSAGE}")


def cite_direct(reader, link, quote):
    """Verify the correction's src:[[title]] @msg reference via direct MCP read (no resolver)."""
    note_doc = reader.call("read", vault=link["vault"], note=link["note"])
    lines = note_doc["text"].splitlines()
    line_no = link["lines"][0]
    require(
        not note_doc["truncated"]
        and note_doc["loc"]["vault"] == link["vault"]
        and note_doc["loc"]["note"] == link["note"]
        and note_doc["loc"]["checksum"] == link["checksum"]
        and 1 <= line_no <= len(lines)
        and lines[line_no - 1] == quote
        and quote.startswith(f"- [supersedes] {NEW} "),
        "correction line at search pointer does not match note read",
    )
    refs = SRC_REF_RE.findall(lines[line_no - 1])
    require(len(refs) == 1, f"correction line lacks a single src:[[...]] @id citation: {lines[line_no - 1]}")
    cited_title, cited_at = refs[0]
    require(
        cited_title == "Revised plan" and cited_at == "m2",
        f"unexpected citation target {cited_title!r} @{cited_at}",
    )
    source_doc = reader.call("read", vault=link["vault"], note=cited_title)
    loc = source_doc["loc"]
    matched = [ln for ln in source_doc["text"].splitlines() if ln.startswith(cited_at + " ")]
    require(
        not source_doc["truncated"]
        and loc["vault"] == TEAM
        and loc["note"] == SOURCE
        and matched == [PASSAGE],
        "cited source location or message does not match",
    )
    print(f"  {key(link['line_id'])} {lines[line_no - 1]}")
    print(f"  {loc['vault']}/{loc['note']} @{cited_at} (direct read; resolver unverified) - {PASSAGE}")


def journey(base, binary, sender, receiver, broken=False, stale=False,
            expected_version=None, path_env=None, expected_identity=None):
    require(sender != receiver, f"sender and receiver must differ (got {sender})")
    print(f"{sender} -> {receiver}")
    if expected_version is None:
        expected_version = probe_binary(binary, path_env=path_env)["cli_version"]
    with stage("setup"):
        identity = expected_identity or file_identity(binary)
        require(file_identity(binary) == identity, "binary changed since preflight")
        home = Home(base / "admin", path_env=path_env)
        root = base / "memory"
        writer = Client(base, sender, "alex", path_env=path_env)
        reader = Client(base, receiver, "blair", path_env=path_env)
        reader.reject = (CANARY, "person/alex")
        setup(home, binary, root, writer, reader, expected_version=expected_version)
        require(
            writer.expected_identity == reader.expected_identity == identity,
            "binary changed during setup",
        )
    with ExitStack() as sender_session:
        with stage("capture"):
            sender_server = RESOLVER if writer.has_resolver else "exograph"
            call = sender_session.enter_context(writer.session(sender_server))
            old = capture(writer, root, binary, shared=True)
            private = capture(writer, root, binary, shared=False)
            if writer.has_resolver:
                initial = call("resolve", query=QUERY)
                original, = initial["current"]
                require(
                    initial["state"] == "current"
                    and original["id"] == key(old)
                    and OLD in original["quote"],
                    "initial decision missing",
                )
                control = call("resolve", query=PRIVATE)
                secret, = control["current"]
                require(
                    control["state"] == "current"
                    and secret["vault"] == "person/alex"
                    and secret["id"] == f"person/alex:{NOTE}#^{private}"
                    and CANARY in secret["quote"],
                    "owner cannot recover the private canary",
                )
            else:
                shared_hits = [
                    h
                    for h in search(writer, QUERY, expected_vaults=(TEAM, "person/alex"))
                    if h["loc"].get("line_id") == old
                    and h["loc"]["vault"] == TEAM and h["loc"]["note"] == NOTE
                    and OLD in h["text"][0]
                ]
                require(len(shared_hits) == 1, "initial decision missing from sender search")
                priv_hits = [
                    h
                    for h in search(writer, PRIVATE, expected_vaults=(TEAM, "person/alex"))
                    if h["loc"].get("line_id") == private and h["loc"]["vault"] == "person/alex"
                    and h["loc"]["note"] == NOTE and CANARY in h["text"][0]
                ]
                require(len(priv_hits) == 1, "owner cannot recover private canary via search")
        with stage("human correction"):
            correction, quote = human(home, binary, root, "person:mira", "supersedes", NEW, old)
        with stage("sender shutdown"):
            sender_session.close()
    if stale:
        stale_bin = write_version_proxy(base / "stale" / "exograph", binary, "0.1.0-stale")
        reader.set_stale_launcher(stale_bin, server="exograph")
    if broken and not reader.has_resolver:
        reader.break_path(server="exograph")
    with stage("retrieval"):
        link = retrieved(reader, old, correction)
    if reader.has_resolver:
        with ExitStack() as receiver_session:
            with stage("resolver launch"):
                if broken:
                    reader.break_path(server=RESOLVER)
                resolve = receiver_session.enter_context(reader.session(RESOLVER))
            with stage("resolution"):
                answer = resolve("resolve", query=QUERY)
                current = resolved(answer, writer.chain, old, correction)
                receiver_session.close()
        with stage("citation"):
            cite(reader, current, link, quote)
    else:
        print("  skip resolution (exograph-resolve installer supports claude-code and codex only)")
        with stage("citation"):
            cite_direct(reader, link, quote)
    with stage("private search"):
        require(search(reader, PRIVATE) == [], "private query returned search hits")
    with stage("privacy"):
        if reader.has_resolver:
            hidden = reader.call("resolve", query=PRIVATE)
            require(
                hidden["state"] == "unknown"
                and hidden["reason"] == "no_evidence"
                and not any(
                    hidden[k]
                    for k in ("leads", "current", "previous", "undated", "unconfirmed", "upcoming")
                ),
                "private query returned evidence",
            )
        refused = reader.call_error("read", vault="person/alex", note=NOTE)
        require(
            refused.get("error", {}).get("code") == "not_found",
            f"restricted vault read did not answer not_found: {refused}",
        )
    with stage("conflict"):
        rival, objection = human(
            home, binary, root, "person:alex", "contradiction", OTHER, correction["line_id"]
        )
        if reader.has_resolver:
            answer = reader.call("resolve", query=QUERY)
            require(
                answer["state"] == "disputed"
                and answer["reason"] == "contradiction"
                and len(answer["current"]) == 2
                and {row["id"]: row["quote"] for row in answer["current"]}
                == {current["id"]: quote, key(rival["line_id"]): objection},
                "unresolved disagreement did not retain both alternatives",
            )
        else:
            note_doc = reader.call("read", vault=TEAM, note=NOTE)
            lines = note_doc["text"].splitlines()
            require(
                not note_doc["truncated"]
                and note_doc["loc"]["vault"] == TEAM and note_doc["loc"]["note"] == NOTE
                and quote in lines and objection in lines
                and objection.startswith(f"- [contradiction] {OTHER} "),
                "unresolved disagreement missing from note read",
            )
    for client in writer, reader:
        print(f"  {client.name} ({len(client.calls)} calls) " + ", ".join(client.calls))
        for launch in client.launches:
            print(f"    launch [{launch['server']}] ({launch['config']}): {launch['shell_command']}")
        seen_sessions = set()
        for sess in client.sessions:
            sinfo = sess["server_info"] or {}
            sig = (sess["server"], sinfo.get("name"), sinfo.get("version"), sess["status_version"])
            if sig in seen_sessions:
                continue
            seen_sessions.add(sig)
            status_part = (
                f", status={sess['status_version']} (matches_cli={sess['version_matches_cli']})"
                if sess["status_version"] is not None
                else ""
            )
            print(
                f"    mcp    [{sess['server']}] protocol={sess['protocol_version']} "
                f"serverInfo={sinfo.get('name')}@{sinfo.get('version')}{status_part}"
            )
    return {
        "direction": f"{sender} -> {receiver}",
        "sender": sender,
        "receiver": receiver,
        "status": "pass",
        "resolver_exercised": writer.has_resolver or reader.has_resolver,
        "sender_resolver_exercised": writer.has_resolver,
        "receiver_resolver_exercised": reader.has_resolver,
        "citation_mode": "resolver_and_read" if reader.has_resolver else "direct_read_only",
        "clients": {
            client.name: {
                "config": str(client.config),
                "calls": list(client.calls),
                "launches": list(client.launches),
                "sessions": list(client.sessions),
            }
            for client in (writer, reader)
        },
    }


def check_binary_swap(base, binary, expected_version=None, pre_swap_binary=None, path_env=None,
                      expected_identity=None):
    """Verify a live MCP stdio session outlives an atomic binary swap.

    When `pre_swap_binary` is provided, two genuine executables are used. Otherwise,
    a simulated version proxy provides a distinct pre-swap version label while the
    atomic replacement and open-session stdio exchange remain real.
    """
    print("binary-swap -> claude-desktop")
    binary = Path(binary)
    if expected_version is None:
        expected_version = probe_binary(binary, path_env=path_env)["cli_version"]
    identity = expected_identity or file_identity(binary)
    require(file_identity(binary) == identity, "binary changed since preflight")
    swap_dir = Path(base) / "Application Support" / "Exograph Swap"
    staged = swap_dir / "bin" / "exograph"
    staged.parent.mkdir(parents=True, exist_ok=True)
    home = Home(swap_dir / "admin", path_env=path_env)
    root = swap_dir / "memory"
    client = Client(swap_dir, "claude-desktop", "blair", path_env=path_env)
    with stage("binary swap setup"):
        if pre_swap_binary is not None:
            pre_path = Path(pre_swap_binary)
            pre_version = probe_binary(pre_path, path_env=path_env, require_native=True)["cli_version"]
            require(
                pre_version != expected_version,
                f"pre-swap binary version {pre_version} must differ from target {expected_version}",
            )
            shutil.copy2(pre_path, staged)
            os.chmod(staged, 0o755)
            version_source = "genuine_binary"
        else:
            pre_version = "0.1.0-pre-swap"
            require(pre_version != expected_version, "pre-swap version collides with target binary")
            shutil.copy2(binary, staged)
            os.chmod(staged, 0o755)
            version_source = "simulated_version_proxy"
        root.mkdir(parents=True)
        (root / "exograph.toml").write_text(
            """schema = 2
organisation = "farm"
[people.blair]
teams = ["farm"]
[agents.claude-desktop]
owner = "person:blair"
""",
            encoding="utf-8",
        )
        home.run(staged, "sync", "--root", root)
        client.install(staged, root, expected_version=pre_version)
        if version_source == "simulated_version_proxy":
            write_version_proxy(staged, binary, pre_version)
            client.expected_identity = file_identity(staged)
        require(
            parse_exograph_version(home.run(staged, "--version")) == pre_version,
            "pre-swap CLI version mismatch",
        )
    with stage("session outlives binary swap"):
        with client.session("exograph") as open_call:
            before_status = open_call("status", _record=False)["server"]["version"]
            require(
                before_status == pre_version,
                f"expected pre-swap MCP version {pre_version}, got {before_status}",
            )
            # Atomically replace staged binary on disk, matching install.sh (copy beside + rename).
            with tempfile.NamedTemporaryFile(dir=staged.parent, delete=False) as tmp:
                tmp_path = Path(tmp.name)
                try:
                    tmp.close()
                    shutil.copy2(binary, tmp_path)
                    require(file_identity(binary) == identity, "binary changed during swap")
                    os.chmod(tmp_path, 0o755)
                    os.replace(tmp_path, staged)
                finally:
                    tmp_path.unlink(missing_ok=True)
            cli_after = parse_exograph_version(home.run(staged, "--version"))
            require(
                cli_after == expected_version,
                f"CLI after swap reported {cli_after}, expected {expected_version}",
            )
            # The already-open stdio session still serves the pre-swap process.
            open_after = open_call("status", _record=False)["server"]["version"]
            require(
                open_after == pre_version and open_after != cli_after,
                f"open session did not retain pre-swap version: open={open_after}, cli={cli_after}",
            )
    with stage("fresh session after binary swap"):
        client.expected_identity = file_identity(staged)
        client.expected_version = expected_version
        with client.session("exograph") as fresh_call:
            fresh_status = fresh_call("status", _record=False)["server"]["version"]
            require(
                fresh_status == expected_version,
                f"fresh session after swap reported {fresh_status}, expected {expected_version}",
            )
    print(
        f"  swap verified ({version_source}): pre={pre_version}, "
        f"open_after_swap={open_after}, cli_after_swap={cli_after}, fresh_session={fresh_status}"
    )
    return {
        "status": "pass",
        "version_source": version_source,
        "config": str(client.config),
        "launch_command": client.command("exograph"),
        "sessions": client.sessions,
        "pre_swap_version": pre_version,
        "cli_after_swap": cli_after,
        "open_session_after_swap": open_after,
        "fresh_session_after_swap": fresh_status,
        "session_outlived_swap": open_after == pre_version and fresh_status == expected_version,
    }


def select_directions(profile, clients_arg, availability):
    """Return ordered (sender, receiver) pairs to evaluate."""
    if clients_arg:
        raw = [part.strip() for part in clients_arg.split(",") if part.strip()]
        if raw == ["all"]:
            chosen = list(ALL_CLIENTS)
        elif raw == ["available"]:
            broken = [
                f"{c} ({availability[c].get('error', 'probe error')})"
                for c in CLI_CLIENTS
                if availability[c]["status"] == "error"
            ]
            if broken:
                raise ValueError(
                    "broken client installation(s) cannot be omitted by --clients available: "
                    + "; ".join(broken)
                )
            chosen = [c for c in ALL_CLIENTS if availability[c]["available"]]
        else:
            for name in raw:
                if name not in ALL_CLIENTS:
                    raise ValueError(f"unknown client {name!r}; expected one of {', '.join(ALL_CLIENTS)}")
            chosen = list(dict.fromkeys(raw))
        require(len(chosen) >= 2, "select at least two distinct clients for handoff directions")
        pairs = []
        if "claude-code" in chosen and "codex" in chosen:
            pairs.extend([("claude-code", "codex"), ("codex", "claude-code")])
        if "claude-desktop" in chosen and "cursor" in chosen:
            pairs.extend([("claude-desktop", "cursor"), ("cursor", "claude-desktop")])
        covered = {c for pair in pairs for c in pair}
        for name in chosen:
            if name not in covered:
                partner = next(other for other in chosen if other != name)
                pairs.extend([(name, partner), (partner, name)])
                covered.update((name, partner))
        return pairs
    if profile == "macos":
        pairs = [
            ("claude-code", "codex"),
            ("codex", "claude-code"),
            ("claude-desktop", "cursor"),
            ("cursor", "claude-desktop"),
        ]
        cli_avail = [c for c in CLI_CLIENTS if availability[c]["available"]]
        if len(cli_avail) == 1:
            solo = cli_avail[0]
            pairs.extend([(solo, "claude-desktop"), ("claude-desktop", solo)])
        return pairs
    return [("claude-code", "codex"), ("codex", "claude-code")]


def unverified_conditions(host_info):
    items = [
        "interactive model decisions, autonomous tool choice, UI approval prompts, and client app reload",
    ]
    if host_info["platform"] != "darwin":
        items.append("macOS arm64 live execution unverified on this host")
    elif host_info["target"] != "aarch64-apple-darwin":
        items.append("Apple Silicon arm64 native execution (running on x86_64 macOS)")
    return items


def print_environment_report(host_info, staging, probe):
    print("Environment:")
    rosetta_note = " (Rosetta shell -> native arm64 target)" if host_info["rosetta"] else ""
    print(f"  host      {host_info['target']}{rosetta_note}")
    exo = probe["exograph"]
    print(f"  binary    {exo['path']} [{exo['format']}]")
    if staging:
        print(
            f"  release   {staging['version']} ({staging['target']}, {staging['source']}, "
            f"sha256={staging['sha256'][:16]}...)"
        )
    print(f"  cli       {exo['cli_output']} (bare PATH exograph: {exo['on_path_status']})")
    git_info = probe["git"]
    if git_info["status"] == "available":
        git_desc = git_info["version"]
    elif git_info["status"] == "absent":
        git_desc = "git absent"
    else:
        git_desc = f"git error ({git_info.get('error', 'failed')})"
    print(f"  tools     Python {probe['python']['version']}, {git_desc}")
    print("Client availability (isolated homes only; real user registrations untouched):")
    for name in ALL_CLIENTS:
        info = probe["clients"][name]
        resolver = (
            "exograph + exograph-resolve"
            if info["resolver_supported"]
            else "exograph only (resolver installer unsupported)"
        )
        if info["kind"] == "cli":
            if info["status"] == "available":
                detail = info["version"]
            elif info["status"] == "absent":
                detail = f"{info['cli']} CLI absent on PATH"
            else:
                detail = f"{info['cli']} CLI error: {info.get('error', 'probe failed')}"
            print(f"  {name:<15} {info['status']:<12} {detail} [{resolver}]")
        else:
            print(f"  {name:<15} {info['status']:<12} {info['config_relpath']} [{resolver}]")
    print("Execution boundaries:")
    print("  scripted registration  real exograph init / resolve installer in isolated temp homes")
    print("  real stdio exchange    live MCP 2025-06-18 processes launched from read-back configs")
    print("  simulated steps        people, approvals, tool choice/dispatch, human CLI calls, default pre-swap version proxy")
    print("  interactive model      NOT EXERCISED (no LLM, no paid model calls, UI prompts unverified)")
    print("Unverified conditions:")
    for item in unverified_conditions(host_info):
        print(f"  - {item}")


class UsageParser(argparse.ArgumentParser):
    """An invalid command line is a failure: argparse's own status 2 means INCOMPLETE here."""

    def error(self, message):
        self.print_usage(sys.stderr)
        self.exit(EXIT_FAIL, f"{self.prog}: error: {message}\n")


def build_parser():
    parser = UsageParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--binary", type=Path, help="path to an existing exograph binary")
    source.add_argument(
        "--release",
        nargs="?",
        const=DEFAULT_RELEASE,
        help=f"stage and verify a published release archive (default: {DEFAULT_RELEASE})",
    )
    source.add_argument(
        "--release-dir",
        type=Path,
        help="stage and verify a release archive from a local directory with SHA256SUMS",
    )
    parser.add_argument(
        "--release-version",
        help=f"version tag to stage when using --release-dir (default: {DEFAULT_RELEASE})",
    )
    parser.add_argument("--target", choices=sorted(TARGETS), help="override target triple")
    parser.add_argument(
        "--download-url",
        default=RELEASE_BASE_URL,
        help="HTTPS base URL for published releases",
    )
    parser.add_argument(
        "--profile",
        choices=("default", "macos"),
        default="default",
        help="default: claude-code <-> codex; macos: multi-client paths, spaces, and binary swap",
    )
    parser.add_argument(
        "--clients",
        help="comma-separated client list (claude-code,codex,claude-desktop,cursor), 'all', or 'available'",
    )
    parser.add_argument(
        "--check-swap",
        action="store_true",
        help="verify a live MCP stdio session outliving an atomic binary swap",
    )
    parser.add_argument(
        "--pre-swap-binary",
        type=Path,
        help="optional genuine pre-swap executable for --check-swap (must report a different version)",
    )
    parser.add_argument(
        "--break-client",
        choices=ALL_CLIENTS,
        help="negative control: break this receiver's registered executable path",
    )
    parser.add_argument(
        "--stale-client",
        choices=ALL_CLIENTS,
        help="negative control: point this receiver's exograph command at a stale executable",
    )
    parser.add_argument(
        "--json-report",
        type=Path,
        help="write a structured JSON operator report to this path",
    )
    return parser


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="backslashreplace")
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.break_client and args.stale_client:
        parser.error("use only one of --break-client or --stale-client at a time")

    report = {
        "host": {"target": None, "rosetta": False, "platform": sys.platform},
        "profile": args.profile,
        "boundaries": EXECUTION_BOUNDARIES,
        "unverified": [],
        "staging": None,
        "environment": None,
        "directions": [],
        "binary_swap": None,
        "status": "fail",
        "error": None,
    }

    def finalize(code):
        if args.json_report:
            args.json_report.parent.mkdir(parents=True, exist_ok=True)
            args.json_report.write_text(
                json.dumps(report, indent=2, default=str) + "\n", encoding="utf-8"
            )
        return code

    temp_prefix = "Application Support Exograph " if args.profile == "macos" else "exograph-handoff-"
    with tempfile.TemporaryDirectory(prefix=temp_prefix, ignore_cleanup_errors=True) as stage_tmp:
        stage_base = Path(stage_tmp).resolve()
        try:
            detected_target, rosetta = host_target()
            host_info = {"target": detected_target, "rosetta": rosetta, "platform": sys.platform}
            report["host"] = host_info
            report["unverified"] = unverified_conditions(host_info)

            if args.release_version is not None and args.release_dir is None:
                raise ValueError("--release-version requires --release-dir")
            if args.binary is not None:
                binary = Path(os.path.abspath(args.binary))
                staging = None
            elif args.release_dir is not None:
                staging = stage_release(
                    stage_base / "release",
                    version=DEFAULT_RELEASE if args.release_version is None else args.release_version,
                    target=args.target or detected_target,
                    release_dir=args.release_dir,
                )
                binary = staging["binary"]
            else:
                staging = stage_release(
                    stage_base / "release",
                    version=args.release,
                    target=args.target or detected_target,
                    download_url=args.download_url,
                )
                binary = staging["binary"]
            report["staging"] = (
                {k: (str(v) if isinstance(v, Path) else v) for k, v in staging.items()}
                if staging
                else None
            )
            probe = probe_environment(
                binary,
                target=detected_target,
                require_native=(staging is not None),
            )
            if staging is not None:
                expected_ver = staging["version"].lstrip("v")
                actual_ver = probe["exograph"]["cli_version"]
                require(
                    actual_ver == expected_ver,
                    f"release version mismatch: staged {staging['version']} reported exograph {actual_ver}",
                )
            report["environment"] = probe
            print_environment_report(host_info, staging, probe)
        except (
            ArchitectureError,
            ChecksumError,
            FileNotFoundError,
            PermissionError,
            ValueError,
            OSError,
            RuntimeError,
            tarfile.TarError,
            EOFError,
            zlib.error,
            subprocess.TimeoutExpired,
            urllib.error.URLError,
            http.client.HTTPException,
        ) as error:
            report["status"] = "fail"
            report["error"] = str(error)
            print(f"FAIL preflight: {error}", file=sys.stderr)
            return finalize(EXIT_FAIL)

        git_status = probe["git"]["status"]
        if git_status == "error":
            detail = probe["git"].get("error", "git probe failed")
            report["status"] = "fail"
            report["error"] = f"broken git installation: {detail}"
            print(f"FAIL preflight: broken git installation: {detail}", file=sys.stderr)
            return finalize(EXIT_FAIL)

        try:
            pairs = select_directions(args.profile, args.clients, probe["clients"])
        except ValueError as error:
            report["status"] = "fail"
            report["error"] = str(error)
            print(f"FAIL configuration: {error}", file=sys.stderr)
            return finalize(EXIT_FAIL)

        control_target = args.break_client or args.stale_client
        if control_target:
            pairs = [pair for pair in pairs if pair[1] == control_target]
            if not pairs:
                partner = next(
                    c for c in ALL_CLIENTS if c != control_target and probe["clients"][c]["available"]
                )
                pairs = [(partner, control_target)]

        # A known probe failure takes precedence over a missing prerequisite.
        broken = [
            f"{c} ({probe['clients'][c].get('error', 'probe error')})"
            for c in CLI_CLIENTS
            if probe["clients"][c]["status"] == "error" and any(c in pair for pair in pairs)
        ]
        if broken:
            report["error"] = "broken client installation: " + "; ".join(broken)
            print(f"FAIL preflight: {report['error']}", file=sys.stderr)
            return finalize(EXIT_FAIL)
        if git_status == "absent":
            report["status"] = "incomplete"
            report["error"] = "git CLI absent on PATH"
            print("INCOMPLETE: git CLI absent on PATH (missing prerequisite, not a negative result)")
            return finalize(EXIT_INCOMPLETE)

        skipped = []
        cli_version = probe["exograph"]["cli_version"]
        for sender, receiver in pairs:
            missing = [
                c for c in (sender, receiver) if probe["clients"][c]["status"] == "absent"
            ]
            if missing:
                reason = f"absent client(s): {', '.join(missing)}"
                print(f"{sender} -> {receiver}")
                print(f"  skip direction ({reason}; missing prerequisite, not a negative result)")
                skipped.append({"direction": f"{sender} -> {receiver}", "missing": missing})
                report["directions"].append(
                    {
                        "direction": f"{sender} -> {receiver}",
                        "sender": sender,
                        "receiver": receiver,
                        "status": "skipped_missing_client",
                        "missing_clients": missing,
                    }
                )
                continue
            with tempfile.TemporaryDirectory(prefix=temp_prefix, ignore_cleanup_errors=True) as run_tmp:
                try:
                    result = journey(
                        Path(run_tmp).resolve(),
                        binary,
                        sender,
                        receiver,
                        broken=(args.break_client == receiver),
                        stale=(args.stale_client == receiver),
                        expected_version=cli_version,
                        expected_identity=probe["exograph"]["file_identity"],
                    )
                except (RuntimeError, ValueError, OSError) as error:
                    report["status"] = "fail"
                    report["error"] = f"{sender} -> {receiver}: {error}"
                    report["directions"].append(
                        {
                            "direction": f"{sender} -> {receiver}",
                            "sender": sender,
                            "receiver": receiver,
                            "status": "fail",
                            "error": str(error),
                        }
                    )
                    print(f"FAIL {sender} -> {receiver}: {error}", file=sys.stderr)
                    return finalize(EXIT_FAIL)
            report["directions"].append(result)

        if (args.check_swap or args.profile == "macos" or args.pre_swap_binary) and not control_target:
            with tempfile.TemporaryDirectory(prefix=temp_prefix, ignore_cleanup_errors=True) as swap_tmp:
                try:
                    pre_bin = (
                        Path(os.path.abspath(args.pre_swap_binary))
                        if args.pre_swap_binary
                        else None
                    )
                    report["binary_swap"] = check_binary_swap(
                        Path(swap_tmp).resolve(),
                        binary,
                        expected_version=cli_version,
                        expected_identity=probe["exograph"]["file_identity"],
                        pre_swap_binary=pre_bin,
                    )
                except (RuntimeError, ValueError, OSError) as error:
                    report["status"] = "fail"
                    report["error"] = f"binary-swap: {error}"
                    report["binary_swap"] = {"status": "fail", "error": str(error)}
                    print(f"FAIL binary-swap: {error}", file=sys.stderr)
                    return finalize(EXIT_FAIL)

        if skipped:
            report["status"] = "incomplete"
            names = ", ".join(item["direction"] for item in skipped)
            print(
                f"INCOMPLETE: skipped {len(skipped)} direction(s) due to absent client(s) "
                f"({names}); missing prerequisite, not a negative result"
            )
            return finalize(EXIT_INCOMPLETE)

        report["status"] = "pass"
        print("PASS")
        return finalize(EXIT_PASS)


if __name__ == "__main__":
    sys.exit(main())
