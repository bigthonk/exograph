#!/usr/bin/env python3
"""Checks a hosted Exograph with two independent MCP clients, before builds are sent to it.

    python3 examples/hosted-smoke/smoke.py                      # a disposable local root
    python3 examples/hosted-smoke/smoke.py --url https://memory.example.org/mcp \\
        --token-a env:SMOKE_A --token-b file:/run/secrets/smoke-b      # reads only
        [--allow-writes --disposable-vault team/smoke]                 # also A writes, B reads

One JSON verdict goes to standard output and a line for each phase to standard error. The
exit status is 0, or the code of the first phase that failed (README.md lists them).
Neither holds a token, a session id, or text the service sent.

Python 3.9 or later, standard library only.
"""
import argparse
import hashlib
import json
import math
import os
import re
import secrets
import signal
import ssl
import stat
import sys
import time
import urllib.parse

from decision_probe import CHECKSUM, LINE_ID, verify_decision
from local_root import CHAINS, PUBLIC_NAME, VAULT, LocalRoot
from mcp_http import (EVENTS, PROTOCOLS, TOKEN, Client, Endpoint, Failure, ToolError, dig, http_failure,
                      is_service_refusal, not_refused, until, wrong)

SCHEMA = "exograph-hosted-smoke/1"
# phase: (exit code, the phases it needs)
PHASES = {
    "setup": (10, ()),
    "endpoint": (11, ("setup",)),
    "hosts": (12, ("endpoint",)),
    "sessions": (13, ("endpoint",)),
    "streaming": (14, ("sessions",)),
    "status": (15, ("sessions",)),
    "tools": (16, ("sessions",)),
    "write": (17, ("status", "tools")),
    "search": (18, ("write",)),
    "read": (19, ("write",)),
    "cleanup": (20, ()),
}
WRITES = ("write", "search", "read")
CONFIGURATION, INTERRUPTED = 2, 130

PING = {"jsonrpc": "2.0", "id": 0, "method": "ping"}
TOOLS = {"search", "read", "symbol", "map", "history", "links", "note_append", "status"}
FOREIGN_HOST = "hosted-smoke.invalid"       # .invalid is nobody's name (RFC 2606)
FOLDER = "hosted-smoke/"                    # every note this script writes is under it
WRITE_WAIT = 40         # a write may wait 30 seconds for the root's lock (contract 7.4)
PAGES = 50              # of 200 notes: how far the look at the disposable vault goes
LIKE_A_TOKEN = re.compile(r"exg_\w+")
TEAM_VAULT = re.compile(r"team/[a-z0-9][a-z0-9-]*")
STATUS_VAULT = re.compile(r"org|(?:person|agent|team)/[a-z0-9][A-Za-z0-9-]*")
IDENTITY = re.compile(r"(person|agent):[a-z0-9][A-Za-z0-9-]*")
VERSION = re.compile(r"\d{1,5}\.\d{1,5}\.\d{1,5}(-[a-z]{1,10}(\.\d{1,5})?)?")


def misused(detail):
    return Failure("configuration", "usage", detail)


class Parser(argparse.ArgumentParser):
    def error(self, message):
        # argparse quotes what it was given, and that may be a token in the wrong place.
        option = re.match(r"argument (--[a-z-]+)", message)
        raise misused("the arguments are not understood%s; see --help" % (
            ": " + option.group(1) if option else ""))


def arguments(argv):
    parser = Parser(description="Check a hosted Exograph with two independent MCP clients.",
                    allow_abbrev=False)
    parser.add_argument("--binary", default=os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "../../rattle/rust/target/debug/exograph"),
        help="the exograph that serves the local root (default: the debug build of rattle/rust)")
    parser.add_argument("--url", help="check this HTTPS endpoint instead of a local root")
    for name in "ab":
        parser.add_argument("--token-" + name, metavar="REFERENCE",
                            help="client %s's token: env:NAME or file:PATH, never the token" % name.upper())
        parser.add_argument("--expect-" + name, metavar="CHAIN",
                            help="the identity it must have, such as 'person:ada > agent:smoke-writer'")
    parser.add_argument("--ca-file", help="PEM file of the authorities to trust instead of the system's")
    parser.add_argument("--reference", nargs=2, metavar=("VAULT", "NOTE"),
                        help="read this existing note as B, by vault and relative .md path")
    parser.add_argument("--decision", nargs=3, action="append", metavar=("LINE_ID", "REVIEW_NOTE", "ENDORSEMENT_ID"),
                        help="check this line of --reference and its required endorsement in the same vault")
    parser.add_argument("--expect-checksum", help="expected sha256: checksum of --reference")
    parser.add_argument("--expect-version", help="exact server version in B's authenticated status")
    parser.add_argument("--expect-actor", help="last identity in B's credential chain")
    parser.add_argument("--repeat", type=int, metavar="N",
                        help="compare 2 to 8 read-only probes with all four expectations pinned")
    parser.add_argument("--expect-protocol", choices=PROTOCOLS, help="B's negotiated MCP version for --repeat")
    parser.add_argument("--previous-checksum", help="known predecessor of --expect-checksum for --repeat")
    parser.add_argument("--allow-writes", action="store_true",
                        help="let A write one synthetic note; needs --disposable-vault")
    parser.add_argument("--disposable-vault", metavar="VAULT",
                        help="a team vault that holds nothing but this script's notes")
    parser.add_argument("--timeout", type=float, default=10, help="seconds for one request (default 10)")
    parser.add_argument("--lag-wait", type=float, default=30,
                        help="seconds the index may take to show the note (default 30)")
    options = parser.parse_args(argv)
    for name, most in (("timeout", 300), ("lag_wait", 3600)):
        value = getattr(options, name)
        if not (math.isfinite(value) and 0 < value <= most):
            raise misused("--%s is a number of seconds up to %d" % (name.replace("_", "-"), most))
    remote = ("token_a", "token_b", "expect_a", "expect_b", "ca_file", "allow_writes", "disposable_vault")
    checks = (options.reference, options.expect_checksum, options.expect_version, options.expect_actor)
    if any(value is not None for value in checks) and (options.url is None or options.allow_writes):
        raise misused("the reference, checksum, version and actor checks require read-only --url")
    if options.repeat is not None:
        if not 2 <= options.repeat <= 8 or not all(checks) or not options.expect_protocol or options.decision:
            raise misused("--repeat needs 2 to 8 observations, --reference, --expect-actor, --expect-protocol,"
                          " --expect-version and --expect-checksum, without --decision")
        if options.previous_checksum is not None and (
                not CHECKSUM.fullmatch(options.previous_checksum)
                or options.previous_checksum == options.expect_checksum):
            raise misused("--previous-checksum needs a distinct sha256: checksum")
    elif options.expect_protocol or options.previous_checksum is not None:
        raise misused("--expect-protocol and --previous-checksum need --repeat")
    paths = []
    if options.decision:
        if len(options.decision) != 1:
            raise misused("supply only one --decision")
        options.decision = options.decision[0]
        line, review, endorsement = options.decision
        if not options.reference or not LINE_ID.fullmatch(line) or not LINE_ID.fullmatch(endorsement):
            raise misused("--decision needs --reference and two line ids of 12 lowercase hex digits")
        paths.append(review)
    if options.reference:
        vault, note = options.reference
        # The read input schema requires lowercase even though status can list mixed-case names.
        if not STATUS_VAULT.fullmatch(vault) or vault != vault.lower():
            raise misused("--reference takes one lowercase vault id")
        paths.append(note)
    for path in paths:
        if (not path.endswith(".md") or "\\" in path or not path.isprintable()
                or any(not part or part.startswith(".") for part in path.split("/")[:-1])):
            raise misused("each selected note needs a relative .md path")
    if options.expect_checksum is not None and (
            not options.reference or not CHECKSUM.fullmatch(options.expect_checksum)):
        raise misused("--expect-checksum needs --reference and sha256: followed by 64 lowercase hex digits")
    if options.expect_actor is not None and not IDENTITY.fullmatch(options.expect_actor):
        raise misused("--expect-actor takes a person or agent identity")
    if options.expect_version is not None and not VERSION.fullmatch(options.expect_version):
        raise misused("--expect-version takes a server version such as 0.2.0")
    if options.url is None:
        if any(getattr(options, name) not in (None, False) for name in remote):
            raise misused("the options for tokens, identities, authorities and writes need --url")
    elif options.token_a is None or options.token_b is None:
        raise misused("--url needs --token-a and --token-b")
    elif options.allow_writes != (options.disposable_vault is not None):
        raise misused("a write needs both --allow-writes and --disposable-vault")
    elif options.disposable_vault is not None and not TEAM_VAULT.fullmatch(options.disposable_vault):
        raise misused("--disposable-vault is a team's vault, such as team/smoke: org is everyone's"
                      " and the others are private")
    for chain in (options.expect_a, options.expect_b):
        if chain is not None and not all(IDENTITY.fullmatch(name) for name in chain.split(" > ")):
            raise misused("an expected identity is written 'person:ada > agent:smoke-writer'")
    return options


def token(reference, option):
    """The token behind env:NAME or file:PATH. No message repeats the reference or the value."""
    kind, _, place = reference.partition(":")
    if kind == "env" and place:
        value = os.environ.get(place)
        if value is None:
            raise misused("the variable that %s names is not set" % option)
    elif kind == "file" and place:
        try:
            with open(place, encoding="ascii") as file:
                about = os.fstat(file.fileno())
                if not stat.S_ISREG(about.st_mode) or about.st_mode & 0o077:
                    raise misused("the file that %s names must be a file only its owner can read"
                                  " (chmod 600)" % option)
                value = file.read(4096)
        except (OSError, ValueError):
            raise misused("the file that %s names cannot be read" % option) from None
    else:
        raise misused("%s takes env:NAME or file:PATH, never the token itself" % option)
    value = value.strip()
    if not TOKEN.fullmatch(value):
        raise misused("what %s names is not one Exograph token" % option)
    return value


def endpoint(url, ca_file):
    try:
        parts = urllib.parse.urlsplit(url)
        host, port = parts.hostname, 443 if parts.port is None else parts.port
    except ValueError:
        raise misused("--url is not a URL") from None
    if parts.scheme != "https" or not host or not port or parts.username is not None or parts.password is not None \
            or parts.query or parts.fragment or not re.fullmatch(r"[!-~]+", url):
        raise misused("--url is https://<name>[:port]/<path>, without a user, a query or a fragment")
    if ca_file == "":
        raise misused("--ca-file is empty")
    try:
        tls = ssl.create_default_context(cafile=ca_file)
    except (OSError, ValueError):
        raise misused("the file that --ca-file names holds no certificates") from None
    return Endpoint(host, port, parts.path or "/mcp", tls)


class Run:
    def __init__(self, options):
        self.options = options
        self.local = options.url is None
        self.vault = VAULT if self.local else options.disposable_vault
        self.writes = self.vault is not None
        self.expected = CHAINS if self.local else {"A": options.expect_a, "B": options.expect_b}
        now = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()).lower()
        self.id = now + "-" + secrets.token_hex(4)
        # Not in the title or the path, so that only the written line answers a search for it.
        self.word = "smoke" + secrets.token_hex(8)
        self.note = {"vault": self.vault, "note": FOLDER + self.id + ".md"}
        self.state = "not_written"      # of the note; "unknown" from the moment the write is sent
        self.checksum = self.line = self.author = None
        self.root = self.endpoint = self.a = self.b = None
        self.chains, self.vaults = {}, {}
        self.view = {}                 # private, even when a verified value misses the baseline
        self.layers = dict.fromkeys(("transport", "protocol", "credential", "actor", "version",
                                    "visibility", "revision"), "unknown")
        if options.decision:
            self.layers["decision"] = "unknown"
        self.results = []
        self.failed = None              # the exit code of the first failure
        self.closed = 0

    # ---- running phases ----

    def prepare(self):
        """Reads what the options name. Nothing has been sent to anyone yet."""
        if not self.local:
            self.connect_to(endpoint(self.options.url, self.options.ca_file), {
                "A": token(self.options.token_a, "--token-a"),
                "B": token(self.options.token_b, "--token-b")})

    def run(self):
        try:
            for name in list(PHASES)[:-1]:
                self.phase(name)
        except KeyboardInterrupt:
            self.failed = INTERRUPTED
        finally:
            # Finish closing both sessions, but never start another observation after a stop.
            def stop_after_cleanup(*_):
                self.failed = INTERRUPTED

            handler = stop_after_cleanup if self.options.repeat else signal.SIG_IGN
            handlers = {n: signal.signal(n, handler) for n in (signal.SIGINT, signal.SIGTERM)}
            try:
                self.phase("cleanup")
            finally:
                for number, handler in handlers.items():
                    signal.signal(number, handler)

    def phase(self, name):
        code, needs = PHASES[name]
        passed = {entry["phase"] for entry in self.results if entry["result"] == "pass"}
        entry = {"phase": name, "result": "pass", "exit_code": None}
        self.results.append(entry)
        reference = name == "read" and self.options.reference is not None
        if reference:
            needs = ("hosts", "status", "tools")
        if name in WRITES and not self.writes and not reference:
            entry["result"] = "skipped"
        elif not passed.issuperset(needs) or name == "cleanup" and not self.to_clean():
            entry["result"] = "not_run"
        else:
            start = time.monotonic()
            try:
                entry["evidence"] = getattr(self, "check_" + name)()
                entry["exit_code"] = 0
            except KeyboardInterrupt:
                self.fail(entry, INTERRUPTED, Failure("interrupted", "signal", "stopped by a signal"))
                raise
            except Failure as failure:
                self.fail(entry, code, failure)
            except Exception as error:      # a fault of this script: its text may quote an answer
                self.fail(entry, code, Failure("internal", type(error).__name__, "this script failed"))
            finally:
                entry["ms"] = round((time.monotonic() - start) * 1000)
        failure = entry.get("failure")
        say("%-8s %s%s" % (entry["result"], name, ": %s, %s%s: %s" % (
            failure["kind"], failure["reason"],
            ", client " + failure["client"] if "client" in failure else "", failure["detail"]) if failure else ""))

    def fail(self, entry, code, failure):
        entry.update(result="fail", exit_code=code, failure=described(failure))
        if entry["phase"] == "endpoint" and failure.kind == "transport":
            self.layers["transport"] = "fail"
        if entry["phase"] in ("endpoint", "sessions") and failure.kind == "wrong_answer":
            self.layers["protocol"] = "fail"
        if failure.reason in ("token_refused", "another_identity", "one_identity"):
            self.layers["credential"] = "fail"
        if failure.kind == "decision":
            self.layers["decision"] = "fail"
        if self.failed is None or code == INTERRUPTED:
            self.failed = code

    def to_clean(self):
        return self.root is not None or any(client and client.session for client in (self.a, self.b))

    def verdict(self):
        if self.failed is not None:
            word = "fail"
        else:
            word = "pass" if self.writes else "pass_read_only"
        verdict = {"schema": SCHEMA, "run": self.id, "target": "local" if self.local else "remote",
                   "mode": "read-write" if self.writes else "read-only", "verdict": word,
                   "exit_code": self.failed or 0, "phases": self.results, "cleanup": self.plan()}
        if not self.writes:
            verdict["layers"] = self.layers
        return verdict

    # ---- the phases ----

    def connect_to(self, where, tokens):
        ids = {TOKEN.fullmatch(value).group(1) for value in tokens.values()}
        if len(ids) != 2:
            raise misused("the two clients need a credential each")
        self.endpoint = where
        self.a, self.b = (Client(label, where, tokens[label], self.options.timeout) for label in "AB")

    def check_setup(self):
        if self.local:
            self.root = LocalRoot(self.options.binary)
            self.connect_to(*self.root.start())
        return {"credentials": 2}

    def check_endpoint(self):
        # The tokens are sent only to an endpoint that has shown it is Exograph.
        with self.endpoint.post(PING, self.options.timeout) as answer:
            self.layers["transport"] = "pass"
            if is_service_refusal(answer):
                return {"without_token": 401, "tls": self.endpoint.tls is not None}
            if answer.status == 200:
                raise wrong("served_without_token", "a request without a token was served", http_status=200)
            if answer.status in (401, 403, 404):
                raise wrong("not_exograph", "a request without a token must get Exograph's own 401: is"
                            " this the path of /mcp, and does a proxy answer instead?",
                            http_status=answer.status)
            raise http_failure(answer)

    def check_hosts(self):
        """None of these requests opens a session: they are pings outside one."""
        allowed = [self.endpoint.authority] + ([PUBLIC_NAME] if self.local else [])
        with self.a:
            for name in allowed:
                with self.a_ping(name) as answer:
                    if answer.status not in (200, 400):
                        raise http_failure(answer)
            # Behind a proxy another name may lead to another site, which must not get a token.
            try:
                answer = self.endpoint.post(PING, self.options.timeout, host=FOREIGN_HOST)
            except Failure as failure:
                if failure.reason != "connection_lost":
                    raise
                reaches = False         # a proxy may just hang up
            else:
                with answer:
                    reaches = is_service_refusal(answer)
            if reaches:
                with self.a_ping(FOREIGN_HOST) as answer:
                    if answer.status != 403:
                        raise not_refused(answer, "foreign_host_served", "a Host that is not the service's was not"
                                          " refused: does a proxy forward every name with a loopback Host?")
        return {"allowed": len(allowed), "foreign_refused_by": "service" if reaches else "proxy"}

    def a_ping(self, host):
        return self.endpoint.post(PING, self.options.timeout, self.a.token, host=host)

    def check_sessions(self):
        for client in (self.a, self.b):
            with client:
                client.initialize()
        if self.a.session == self.b.session:
            raise wrong("shared_session", "both clients were given one session")
        for client in (self.a, self.b, self.a, self.b):
            with client:
                client.ping()
        with self.b, self.endpoint.post(PING, self.options.timeout, self.b.token, self.a.session,
                                        version=self.b.version) as answer:
            if answer.status != 404:
                raise not_refused(answer, "session_not_bound", "B's token was not refused in A's session")
        self.view["protocol"] = self.b.version
        if self.options.expect_protocol and self.b.version != self.options.expect_protocol:
            raise wrong("another_protocol", "B negotiated another MCP version")
        self.layers["protocol"] = "pass"
        return {"opened": 2, "protocol": self.a.version, "bound_to_credential": True}

    def check_streaming(self):
        for client in (self.a, self.b):
            with client:
                client.ping()
                if not client.streamed:
                    raise wrong("not_streamed", "answers do not come as event streams")
                with self.standing_stream(client):
                    client.ping()       # the session goes on beside its open stream
        return {"answers": "event-stream", "standing_stream": True}

    @staticmethod
    def standing_stream(client):
        """The client's standing stream, still open after its first event."""
        stream = None
        try:
            stream = client.listen()
            if stream.status != 200:
                raise http_failure(stream)
            if stream.media_type() != EVENTS:
                raise wrong("not_streamed", "the standing stream is not an event stream")
            if next(stream.events(), None) is None:
                raise Failure("transport", "stream_cut", "the standing stream ended at once")
            return stream
        except BaseException as error:
            if stream:
                stream.close()
            if isinstance(error, Failure) and error.reason == "timeout":
                raise Failure("transport", "stream_held_back", "the standing stream did not give its first"
                              " event in time: does a proxy buffer answers?") from None
            raise

    def check_status(self):
        evidence = {}
        for client in (self.a, self.b):
            with client:
                body = client.tool("status", {})
                server = body.get("server")
                chain, vaults = names(dig(server, "chain")), names(dig(server, "vaults"))
                expected = self.expected[client.label]
                if dig(server, "identity_trust") != "credential" or not chain:
                    raise wrong("identity_not_proved", "status does not take the caller from the credential")
                if not self.writes and (
                        "cut" in body or "cut" in server or len(chain) != len(set(chain))
                        or not all(IDENTITY.fullmatch(identity) for identity in chain)
                        or not all(identity.startswith("agent:") for identity in chain[1:])):
                    raise wrong("identity_not_proved", "status did not give a complete, valid identity chain")
                if client is self.b and self.options.expect_actor:
                    self.view["actor"] = chain[-1]
                    if chain[-1] != self.options.expect_actor:
                        self.layers["actor"] = "fail"
                        raise Failure("permission", "another_identity", "B's credential has another actor")
                    self.layers["actor"] = "pass"
                if expected is not None and chain != expected.split(" > "):
                    raise Failure("permission", "another_identity", "the credential is not the expected identity's")
                if self.writes and self.vault not in (
                        names(dig(server, "write_vaults")) if client is self.a else vaults):
                    raise Failure("permission", "vault_out_of_reach",
                                  "A must be able to write the disposable vault and B to read it")
                version, totals = dig(server, "version"), body.get("totals")
                if self.options.reference and (
                        server.get("vaults") != vaults or not all(STATUS_VAULT.fullmatch(v) for v in vaults)):
                    raise wrong("status", "status lacks a usable list of readable vaults")
                evidence = {
                    "identity_trust": "credential", "identities_as_expected": all(self.expected.values()),
                    "server_version": version if isinstance(version, str) and VERSION.fullmatch(version)
                    else "unrecognised",
                    "repositories": number(totals, "repos"), "repositories_behind": number(totals, "behind"),
                    "max_lag_seconds": number(totals, "max_lag_seconds")}
                self.chains[client.label], self.vaults[client.label] = chain, vaults
        if self.chains["A"] == self.chains["B"]:
            raise Failure("configuration", "one_identity",
                          "both credentials are of one identity, so an author would not tell A from B")
        self.layers["credential"] = "pass"
        if self.options.expect_version:
            with self.b:
                if evidence["server_version"] == "unrecognised":
                    raise wrong("version_unknown", "status did not give a usable server version")
                self.view["version"] = evidence["server_version"]
                if evidence["server_version"] != self.options.expect_version:
                    self.layers["version"] = "fail"
                    raise wrong("another_version", "the server version differs from the expected version")
                self.layers["version"] = "pass"
        return evidence

    def check_tools(self):
        for client in (self.a, self.b):
            with client:
                listed = client.request("tools/list").get("tools")
                if not isinstance(listed, list):
                    raise wrong("not_mcp", "tools/list has no list of tools")
                hints = {dig(tool, "name") if isinstance(dig(tool, "name"), str) else None:
                         dig(tool, "annotations", "readOnlyHint") for tool in listed}
                if len(listed) != len(TOOLS) or hints != {name: name != "note_append" for name in TOOLS}:
                    raise wrong("other_tools", "tools/list is not the eight tools of the contract, with"
                                " note_append the only one that writes")
                # A word nobody wrote: the index answers, for all this caller reads, with nothing.
                # Repeat probes have a fixed request budget, including on a stale index.
                found, _ = until(0 if self.options.repeat else self.options.lag_wait, lambda: client.tool("search", {
                    "query": "none" + secrets.token_hex(8), "scope": ["notes"], "limit": 1}))
                if found is None:
                    raise Failure("stale_index", "not_indexed", "the index was not ready in time")
                if found.get("hits") != []:
                    raise wrong("search", "a search for a word nobody wrote must be empty")
                if client.label in self.vaults and names(found.get("vaults")) != self.vaults[client.label]:
                    raise wrong("search", "search and status name different vaults")
        return {"tools": len(TOOLS), "search_answers": True}

    def check_write(self):
        with self.a:
            earlier = self.look_at_vault()
            self.state = "unknown"      # an answer that is lost says nothing about the note
            try:
                body = self.a.tool("note_append", dict(self.note, title="Hosted smoke " + self.id, observations=[{
                    "category": "decision", "provenance": "stated", "unsourced": "synthetic smoke test",
                    "text": "Synthetic smoke test, not a decision: the word is " + self.word}]),
                    max(self.options.timeout, WRITE_WAIT))
            except ToolError as error:
                if error.kind != "unavailable":     # refused before anything was written
                    self.state = "not_written"
                raise
            self.state = "written"
            checksum, written = body.get("checksum"), body.get("written")
            if isinstance(checksum, str) and CHECKSUM.fullmatch(checksum):
                self.checksum = checksum
            line = dig(written[0], "line_id") if isinstance(written, list) and len(written) == 1 else None
            if self.checksum is None or not isinstance(line, str) or not LINE_ID.fullmatch(line):
                raise wrong("write_answer", "the write's answer lacks its checksum or its one line")
            if {key: body.get(key) for key in self.note} != self.note:
                raise wrong("write_place", "the write's answer names another vault or note")
            self.author = body.get("author")
            self.check_author(self.author)
            self.line = line
        return {"lines": 1, "earlier_smoke_notes": earlier}

    def look_at_vault(self):
        """Refuses a vault with any note this script did not name. Returns how many there are."""
        # A cursor expires when the index changes between two pages: then the look starts again.
        count, _ = until(self.options.lag_wait, self.count_smoke_notes)
        if count is None:
            raise Failure("stale_index", "not_indexed", "the index was not ready, or changed all the time")
        return count

    def count_smoke_notes(self):
        prefix, count, query = self.vault + ":" + FOLDER, 0, {
            "query": ".", "mode": "regex", "scope": ["notes"], "vault": [self.vault],
            "group_by": "path", "limit": 200}
        for _ in range(PAGES):
            page = self.a.tool("search", query)
            groups, more, cursor = page.get("groups"), page.get("more"), page.get("cursor")
            if not isinstance(groups, list) or not all(isinstance(dig(group, "key"), str) for group in groups) \
                    or not isinstance(more, bool) or more and not (isinstance(cursor, str) and cursor):
                raise wrong("search", "a search by path lacks its groups or the way to the next page")
            if not all(group["key"].startswith(prefix) for group in groups):
                raise Failure("permission", "vault_not_disposable",
                              "the vault holds notes that are not this script's; nothing was written")
            count += len(groups)
            if not more:
                return count
            query = dict(query, cursor=cursor)
        raise Failure("permission", "vault_not_disposable",
                      "the vault holds too many notes to look at; nothing was written")

    def check_author(self, author):
        if names(dig(author, "chain")) != self.chains["A"] or dig(author, "identity_trust") != "credential":
            raise wrong("author", "the author is not client A, as its credential says")

    def check_search(self):
        start = time.monotonic()

        def attempt():
            body = self.b.tool("search", {"query": self.word, "scope": ["notes"], "vault": [self.vault]})
            if not isinstance(body.get("hits"), list):
                raise wrong("search", "a search has no hits")
            return body["hits"] or None

        with self.b:
            hits, attempts = until(self.options.lag_wait, attempt)
            waited = {"attempts": attempts, "waited_ms": round((time.monotonic() - start) * 1000)}
            if hits is None:
                raise Failure("stale_index", "note_not_found",
                              "B's searches did not find A's note within --lag-wait", **waited)
            loc = dig(hits[0], "loc")
            if len(hits) != 1 or {key: dig(loc, key) for key in self.note} != self.note:
                raise wrong("place", "the hit is not in the vault and note A wrote")
            if dig(loc, "line_id") != self.line:
                raise wrong("line_id", "the hit is not the line A wrote")
            if dig(hits[0], "by", "actor") != self.chains["A"][-1]:
                raise wrong("author", "the hit does not name client A as its author")
        return dict(waited, vault=True, line_id=True, author=True)

    def read_note(self, vault, note):
        args = {"vault": vault, "note": note}
        if self.options.decision:
            args["verbosity"] = "detailed"
        body = self.b.tool("read", args)
        loc, text = body.get("loc"), body.get("text")
        checksum = dig(loc, "checksum")
        try:
            data = text.encode() if isinstance(text, str) else None
        except UnicodeEncodeError:
            data = None
        if (dig(loc, "vault") != vault or dig(loc, "note") != note or body.get("vaults") != [vault]
                or "cut" in body or "cut" in loc or "lines" in loc or "next" in body
                or body.get("truncated") is not False or data is None
                or not isinstance(checksum, str) or not CHECKSUM.fullmatch(checksum)
                or "sha256:" + hashlib.sha256(data).hexdigest() != checksum):
            raise wrong("reference_unverified", "read did not give the complete selected note and its checksum")
        return body

    def read_reference(self):
        """Read only the selected vault as B. An absent note alone proves no denial."""
        vault, note = self.options.reference
        if vault not in self.vaults["B"]:
            self.layers["visibility"] = "fail"
            raise Failure("permission", "vault_out_of_reach", "B cannot read the selected vault")
        try:
            body = self.read_note(vault, note)
        except ToolError as error:
            if error.reason == "tool_refused":
                self.layers["visibility"] = "fail"
            raise
        self.layers["visibility"] = "pass"
        self.view["revision"] = body["loc"]["checksum"]
        if self.options.expect_checksum:
            if body["loc"]["checksum"] != self.options.expect_checksum:
                self.layers["revision"] = "fail"
                raise wrong("another_revision", "the note checksum differs from the expected revision")
            self.layers["revision"] = "pass"
        if self.options.decision:
            line, review, endorsement = self.options.decision
            other = body if review == note else self.read_note(vault, review)
            verify_decision(self.b, self.vaults["B"], body, line, other, endorsement)
            self.layers["decision"] = "pass"
        return {"vault": True, "text": True, "checksum": True}

    def check_read(self):
        if self.options.reference:
            with self.b:
                return self.read_reference()

        def attempt():
            try:
                return self.b.tool("read", dict(self.note, verbosity="detailed"))
            except ToolError as error:
                if error.reason == "tool_not_found":    # status showed that B reaches the vault
                    return None
                raise

        with self.b:
            body, attempts = until(self.options.lag_wait, attempt)
            if body is None:
                raise Failure("stale_index", "note_not_found",
                              "B could not read A's note within --lag-wait", attempts=attempts)
            lines, loc = body.get("lines"), body.get("loc")
            if {key: dig(loc, key) for key in self.note} != self.note or dig(loc, "checksum") != self.checksum:
                raise wrong("place", "the note read is not the one A wrote")
            if not isinstance(lines, list) or len(lines) != 1 or dig(lines[0], "loc", "line_id") != self.line:
                raise wrong("line_id", "the note does not hold just the line A wrote")
            if dig(lines[0], "author") != self.author:     # which the write phase checked
                raise wrong("author", "the line's author is not the one the write gave")
            text = body.get("text") if isinstance(body.get("text"), str) else ""
            # The id is a hash of the line (contract 4.4), so B can work it out for itself.
            if [hashlib.sha256(line[2:].rstrip().encode()).hexdigest()[:12]
                    for line in text.splitlines() if self.word in line and line.startswith("- ")] != [self.line]:
                raise wrong("line_id", "the text B read does not have the line id it came with")
        return {"attempts": attempts, "vault": True, "line_id": True, "author": True, "text": True}

    # ---- leaving ----

    def check_cleanup(self):
        failure = None
        for client in (self.a, self.b):
            if client and client.session:
                try:
                    with client:
                        client.close()
                    self.closed += 1
                except Failure as error:
                    failure = failure or error
        if self.root:
            try:
                self.root.remove()
            except Failure as error:
                failure = failure or error
            if self.state != "not_written" and not os.path.lexists(self.root.folder):
                self.state = "removed"
        if failure:
            raise failure
        return {"sessions_closed": self.closed}

    def plan(self):
        """What is left and how a person removes it. This script removes only its own local root."""
        left = self.state in ("written", "unknown")
        plan = {"sessions_closed": self.closed, "note": self.state, "automatic_removals": 0, "steps": []}
        if left and self.local:
            plan["steps"] = ["Remove the temporary folder that standard error names."]
        elif left:
            plan["left"] = dict(self.note, checksum=self.checksum)
            place = "<root>/vaults/" + self.vault
            plan["steps"] = ["Keep the note if the vault stays in use for this check: the next run accepts it.",
                             "To remove it, stop the service and work on its host."]
            if self.checksum:
                plan["steps"].append(
                    "This removes that one file, and only while it is as this run left it: cd '%s' && echo '%s  %s'"
                    " | sha256sum -c - && git rm -q -- '%s'" % (
                        place, self.checksum[len("sha256:"):], self.note["note"], self.note["note"]))
            else:
                plan["steps"].append(
                    "The write's outcome is unknown. Look whether '%s/%s' is there, and remove it only if its one"
                    " line says it is a synthetic smoke test." % (place, self.note["note"]))
            plan["steps"].append("Start the service again. The vault's git history keeps the removed text.")
        if not self.local:
            plan["steps"].append("Revoke the two credentials if they were issued for this check only:"
                                 " exograph credential list and revoke.")
        return plan


def names(value):
    return value if isinstance(value, list) and all(isinstance(name, str) for name in value) else []


def number(totals, key):
    value = dig(totals, key)
    if type(value) is not int or not 0 <= value < 2 ** 53:
        raise wrong("status", "status lacks its totals")
    return value


def described(failure):
    entry = {"kind": failure.kind, "reason": failure.reason, "detail": failure.detail, **failure.numbers}
    if failure.client:
        entry["client"] = failure.client
    return entry


def say(line):
    print(LIKE_A_TOKEN.sub("[token]", line), file=sys.stderr, flush=True)


def compare(values):
    """Only an explicitly ordered pair can show a forward update."""
    known = set(values) - {None}
    if len(known) > 1:
        if (known == {"previous", "expected"} and None not in values
                and "previous" not in values[values.index("expected"):]):
            return "monotonic_update"
        return "changing"
    if None in values:
        return "unknown"
    return "stable" if known == {"expected"} else "persistent_mismatch"


def repeat(first):
    options = first.options
    # Field-local labels preserve equality even between two unexpected values.
    baseline = dict(actor=options.expect_actor, protocol=options.expect_protocol,
                    version=options.expect_version, revision=options.expect_checksum)
    alternatives = {field: {} for field in baseline}
    observations = []
    code = 0
    try:
        for i in range(options.repeat):
            say("observation %d of %d" % (i + 1, options.repeat))
            run = first
            if i:
                run = Run(options)
                run.connect_to(first.endpoint, {"A": first.a.token, "B": first.b.token})
            run.run()
            view = dict.fromkeys(baseline)
            for field, value in run.view.items():
                if value == baseline[field]:
                    view[field] = "expected"
                elif field == "revision" and value == options.previous_checksum:
                    view[field] = "previous"
                else:
                    names = alternatives[field]
                    view[field] = names.setdefault(value, "other_%d" % (len(names) + 1))
            failures = [dict(entry["failure"], phase=entry["phase"]) for entry in run.results
                        if "failure" in entry]
            observations.append(dict(view=view, layers=run.layers, exit_code=run.failed or 0,
                                     failures=failures, sessions_closed=run.closed))
            if run.failed == INTERRUPTED:
                code = INTERRUPTED
                break
            code = code or run.failed or 0
    except KeyboardInterrupt:
        code = INTERRUPTED
    missing = [None] * (options.repeat - len(observations))
    comparison = {field: compare([o["view"][field] for o in observations] + missing) for field in baseline}
    return dict(schema="exograph-hosted-smoke-repeat/1", mode="read-only", requested=options.repeat,
                verdict="fail" if code else "pass_read_only", exit_code=code,
                comparison=comparison, observations=observations)


def main(argv):
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    run = None
    try:
        run = Run(arguments(argv))
        run.prepare()
    except Failure as failure:
        say("fail     configuration: " + failure.detail)
        verdict = {"schema": SCHEMA, "verdict": "fail", "exit_code": CONFIGURATION, "phases": [],
                   "failure": described(failure)}
    else:
        if run.options.repeat:
            verdict = repeat(run)
        else:
            run.run()
            verdict = run.verdict()
    print(LIKE_A_TOKEN.sub("[token]", json.dumps(verdict, indent=2)), flush=True)
    return verdict["exit_code"]


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
