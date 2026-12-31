#!/usr/bin/env python3
"""Runs smoke.py against the portable Rattle build, straight and through a faulty HTTPS proxy.

    cargo build --manifest-path rattle/rust/Cargo.toml --locked -p exograph
    python3 examples/hosted-smoke/test_smoke.py

EXOGRAPH_BINARY names another build. Needs Python 3.9 or later, git, sha256sum and openssl.
The roots are temporary and invented, and nothing leaves this machine.
"""
import hashlib
import http.client
import http.server
import json
import os
import re
import shutil
import signal
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import closing

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import smoke  # noqa: E402
from local_root import CHAINS, LocalRoot  # noqa: E402

BINARY = os.path.abspath(os.environ.get("EXOGRAPH_BINARY") or os.path.join(
    HERE, "../../rattle/rust/target/debug/exograph"))
CANARY = "canary-text-of-the-service"


class Proxy(http.server.ThreadingHTTPServer):
    """TLS in front of the server. `answer(seen)` may answer in its place with (status,
    headers, body), and `change(seen, result)` may edit the result of a JSON-RPC answer."""
    daemon_threads = True

    def __init__(self, certificate, upstream):
        super().__init__(("127.0.0.1", 0), Handler)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(certificate)
        self.socket = context.wrap_socket(self.socket, server_side=True, do_handshake_on_connect=False)
        self.upstream = upstream
        self.seen = []
        self.answer = self.change = lambda *_: None
        self.host = None            # a Host to send on in place of the client's
        self.hold = False           # whether an answer waits here until it is whole
        self.cut = lambda _: False  # whether the answer is dropped once the server gave it
        threading.Thread(target=self.serve_forever, daemon=True).start()
        self.url = "https://localhost:%d/mcp" % self.server_address[1]

    def handle_error(self, *_):
        pass

    def tools(self, name):
        return [s for s in self.seen if s["tool"] == name]


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def serve(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        message = json.loads(body) if body else {}
        params = message.get("params") or {}
        seen = {"http": self.command, "path": self.path,
                "host": self.headers["Host"], "session": self.headers["Mcp-Session-Id"],
                "token": self.headers.get("Authorization", "")[7:], "id": message.get("id"),
                "method": message.get("method"), "tool": params.get("name"), "arguments": params.get("arguments")}
        self.server.seen.append(seen)
        instead = self.server.answer(seen)
        if instead == "hang up":
            return self.connection.close()
        if instead:
            status, headers, body = instead
            return self.give(status, headers, body)
        with closing(http.client.HTTPConnection(self.server.upstream.host, self.server.upstream.port)) as connection:
            self.forward(connection, seen, body)

    def forward(self, connection, seen, body):
        connection.putrequest(self.command, self.path, skip_host=True, skip_accept_encoding=True)
        connection.putheader("Host", self.server.host or self.headers["Host"])
        for name, value in self.headers.items():
            if name.lower() not in ("host", "connection"):
                connection.putheader(name, value)
        connection.endheaders(body)
        answer = connection.getresponse()
        headers = {k: v for k, v in answer.getheaders()
                   if k.lower() not in ("transfer-encoding", "content-length", "connection")}
        if self.command == "GET" and not self.server.hold:
            self.give(answer.status, headers, b"")
            while True:
                data = answer.read1(65536)
                if not data:
                    return
                self.wfile.write(data)
                self.wfile.flush()
        whole = answer.read()
        if self.server.cut(seen):
            return self.give(200, headers, b"data: \n\n")
        self.give(answer.status, headers, self.edited(seen, whole))

    def edited(self, seen, whole):
        lines = whole.split(b"\n")
        for n, line in enumerate(lines):
            if line.startswith(b"data: {"):
                message = json.loads(line[6:])
                body = message.get("result", {}).get("structuredContent")
                self.server.change(seen, message.get("result") if body is None else body)
                if body is not None:
                    message["result"]["content"][0]["text"] = json.dumps(body)
                    message["result"]["isError"] = "error" in body
                lines[n] = b"data: " + json.dumps(message).encode()
        return b"\n".join(lines)

    def give(self, status, headers, body):
        self.send_response(status)
        for name, value in headers.items():
            self.send_header(name, value)
        self.end_headers()
        for part in [body] if isinstance(body, bytes) else body:
            self.wfile.write(part)
            self.wfile.flush()

    do_GET = do_POST = do_DELETE = serve


def refused(status, headers=None):
    return status, dict(headers or {}, **{"Content-Type": "application/json"}), json.dumps(
        {"error": {"code": "refused", "message": CANARY}}).encode()


class Case(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.mkdtemp()
        cls.addClassCleanup(shutil.rmtree, cls.folder)
        cls.certificate = os.path.join(cls.folder, "certificate.pem")
        subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
                        "-nodes", "-days", "2", "-subj", "/CN=localhost", "-addext", "subjectAltName=DNS:localhost",
                        "-addext", "keyUsage=critical,digitalSignature,keyCertSign",
                        "-keyout", cls.certificate + ".key", "-out", cls.certificate],
                       check=True, capture_output=True)
        with open(cls.certificate) as public, open(cls.certificate + ".key") as key:
            cls.pair = os.path.join(cls.folder, "pair.pem")
            with open(cls.pair, "w") as both:
                both.write(key.read() + public.read())

    def setUp(self):
        self.temporary = tempfile.mkdtemp(dir=self.folder)     # where smoke.py makes its root

    def smoke(self, *args, env=None, meanwhile=None):
        """Runs smoke.py. Returns its exit code and its verdict."""
        command = subprocess.Popen(
            [sys.executable, os.path.join(HERE, "smoke.py"), *args], stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, env=dict(os.environ, HOME=self.temporary, TMPDIR=self.temporary,
                                                        **(env or {})))
        if meanwhile:
            meanwhile(command)
        out, err = command.communicate(timeout=120)
        self.output = out + err
        self.assertNotIn("Traceback", err)
        self.assertNotRegex(self.output, r"exg_[0-9a-f]")
        self.assertNotIn(CANARY, self.output)
        verdict = json.loads(out)
        self.assertEqual(command.returncode, verdict["exit_code"])
        self.assertEqual(os.listdir(self.temporary), [])
        return command.returncode, verdict

    def phase(self, verdict, name):
        return next(entry for entry in verdict["phases"] if entry["phase"] == name)

    def assertFailed(self, verdict, name, kind, reason, client=None):
        """`name` is the first phase that failed, and why."""
        entry = next(entry for entry in verdict["phases"] if entry["result"] == "fail")
        failure = entry["failure"]
        self.assertEqual((entry["phase"], failure["kind"], failure["reason"]), (name, kind, reason), self.output)
        self.assertEqual(verdict["exit_code"], smoke.PHASES[name][0])
        self.assertEqual(verdict["verdict"], "fail")
        if client:
            self.assertEqual(failure["client"], client)


class Local(Case):
    def test_a_disposable_root_passes_every_phase_and_leaves_nothing(self):
        code, verdict = self.smoke("--binary", BINARY)
        self.assertEqual((code, verdict["verdict"], verdict["mode"]), (0, "pass", "read-write"), self.output)
        self.assertEqual([(e["phase"], e["result"], e["exit_code"]) for e in verdict["phases"]],
                         [(name, "pass", 0) for name in smoke.PHASES])
        self.assertEqual(self.phase(verdict, "hosts")["evidence"], {"allowed": 2, "foreign_refused_by": "service"})
        self.assertEqual(verdict["cleanup"]["note"], "removed")

    def script(self, text):
        path = os.path.join(self.folder, self.id() + ".sh")
        with open(path, "w") as file:
            file.write("#!/bin/sh\n" + text)
        os.chmod(path, 0o755)
        return path

    def test_a_binary_that_is_missing_or_does_not_serve(self):
        self.assertFailed(self.smoke("--binary", self.folder + "/none")[1], "setup", "configuration", "no_binary")
        self.assertFailed(self.smoke("--binary", self.script("exit 3"))[1], "setup", "unavailable", "no_credential")
        for text in ('echo \'{"token": "none"}\'', "exit 0", "echo '[]'"):
            self.assertFailed(self.smoke("--binary", self.script(text))[1], "setup", "unavailable", "no_credential")
        broken = self.script('[ "$1" = credential ] && exec "%s" "$@"\nexit 3' % BINARY)
        _, verdict = self.smoke("--binary", broken)
        self.assertFailed(verdict, "setup", "unavailable", "server_did_not_start")
        self.assertEqual({e["result"] for e in verdict["phases"][1:-1]}, {"not_run"})

    def test_a_signal_still_stops_the_server_and_removes_the_root(self):
        started = os.path.join(self.folder, "started")
        slow = self.script('[ "$1" = credential ] && exec "%s" "$@"\necho $$ > %s\nexec sleep 60' % (BINARY, started))

        def stop(command):
            wait_for(lambda: os.path.exists(started) and open(started).read().strip())
            command.send_signal(signal.SIGTERM)

        code, verdict = self.smoke("--binary", slow, meanwhile=stop)
        self.assertEqual((code, verdict["verdict"]), (130, "fail"))
        self.assertEqual(self.phase(verdict, "setup")["failure"]["kind"], "interrupted")
        with self.assertRaises(ProcessLookupError):
            os.kill(int(open(started).read()), 0)

    def test_the_guide_lists_every_phase_with_its_code(self):
        with open(os.path.join(HERE, "README.md")) as guide:
            rows = re.findall(r"^\| `(\w+)` \| (\d+) \|", guide.read(), re.M)
        self.assertEqual(rows, [(name, str(code)) for name, (code, _) in smoke.PHASES.items()])


def wait_for(ready):
    end = time.monotonic() + 30
    while not ready():
        if time.monotonic() > end:
            raise AssertionError("waited too long")
        time.sleep(0.02)


class Remote(Case):
    """An "operator's" service: a real server behind an HTTPS proxy, with real-looking notes."""

    def setUp(self):
        super().setUp()
        self.service = LocalRoot(BINARY)
        self.addCleanup(self.service.remove)
        self.upstream, self.tokens = self.service.start()
        self.proxy = Proxy(self.pair, self.upstream)
        self.addCleanup(self.proxy.server_close)
        self.addCleanup(self.proxy.shutdown)
        self.append("person:ben", "team/other-notes", "x.md", ok=False)     # nobody reaches it

    def append(self, person, vault, note, ok=True):
        done = subprocess.run([BINARY, "call", "--root", self.service.root, "--as", person, "note_append", json.dumps({
            "vault": vault, "note": note, "title": "Rota", "observations": [{
                "category": "decision", "text": "Handoff is Monday", "provenance": "stated",
                "unsourced": "invented"}]})], env=self.service.env, capture_output=True)
        self.assertEqual(done.returncode == 0, ok, done.stderr)

    def check(self, *args, tokens=None, url=None, env=None, **more):
        tokens = tokens or self.tokens
        return self.smoke("--url", url or self.proxy.url, "--ca-file", self.certificate, "--token-a", "env:SMOKE_A",
                          "--token-b", "env:SMOKE_B", "--lag-wait", "1.5", "--timeout", "5", *args,
                          env=dict({"SMOKE_A": tokens["A"], "SMOKE_B": tokens["B"]}, **(env or {})), **more)

    def write(self, *args, **more):
        return self.check("--allow-writes", "--disposable-vault", "team/smoke", *args, **more)

    def files(self, service=None):
        service = service or self.service
        found = {}
        for folder, folders, files in os.walk(os.path.join(service.root, "vaults")):
            for name in files:
                path = os.path.join(folder, name)
                if "/.git/" not in path and "/.exograph/" not in path:
                    with open(path, "rb") as file:
                        found[os.path.relpath(path, service.root)] = file.read()
        return found

    # ---- what is allowed ----

    def test_a_remote_check_only_reads_unless_told_otherwise(self):
        self.append("person:ada", "org", "rota.md")
        before = self.files()
        code, verdict = self.check("--expect-a", CHAINS["A"], "--expect-b", CHAINS["B"])
        self.assertEqual((code, verdict["verdict"], verdict["mode"]), (0, "pass_read_only", "read-only"), self.output)
        self.assertEqual({e["phase"] for e in verdict["phases"] if e["result"] == "skipped"}, set(smoke.WRITES))
        self.assertEqual(self.proxy.tools("note_append"), [])
        self.assertEqual(self.files(), before)
        self.assertEqual(verdict["cleanup"]["note"], "not_written")
        self.assertEqual(verdict["layers"], dict(transport="pass", protocol="pass", credential="pass",
                                                 actor="unknown", version="unknown", visibility="unknown",
                                                 revision="unknown"))
        for private in ("localhost", "person:ada", "Handoff", *filter(None, (s["session"] for s in self.proxy.seen))):
            self.assertNotIn(private, self.output)

    def probe(self, *args, vault="team/smoke", **outcomes):
        """The proxy counts attempts even if they failed or the server refused them."""
        path = os.path.join(self.folder, "private-token-file")
        with open(path, "w") as file:
            file.write(self.tokens["B"] + "\n")
        os.chmod(path, 0o600)
        before = self.files()
        code, verdict = self.check("--token-b", "file:" + path, "--reference", vault, "rota.md", *args)
        self.assertEqual(len(self.proxy.tools("note_append")), 0)
        self.assertTrue(self.files() == before)
        for private in (path, "localhost", "person:ada", "person:ben", "agent:smoke", vault, "rota.md",
                        "Handoff", "sha256:", *filter(None, (s["session"] for s in self.proxy.seen))):
            self.assertNotIn(private, self.output)
        expected = dict(transport="pass", protocol="pass", credential="pass", actor="unknown",
                        version="unknown", visibility="unknown", revision="unknown")
        expected.update(outcomes)
        self.assertEqual(verdict["layers"], expected, self.output)
        return code, verdict

    def test_reference_and_revision_as_the_expected_reader(self):
        self.append("person:ada", "team/smoke", "rota.md")
        text = self.files()["vaults/team/smoke/rota.md"]
        checksum = "sha256:" + hashlib.sha256(text).hexdigest()
        version = subprocess.check_output([BINARY, "--version"], env=self.service.env, text=True).split()[1]
        code, verdict = self.probe("--expect-actor", "agent:smoke-reader", "--expect-version", version,
                                   "--expect-checksum", checksum, actor="pass", version="pass",
                                   visibility="pass", revision="pass")
        self.assertEqual((code, verdict["verdict"]), (0, "pass_read_only"))
        reads = self.proxy.tools("read")
        self.assertEqual(len(reads), 1)
        self.assertTrue(reads[0]["token"] == self.tokens["B"])
        self.assertEqual(reads[0]["arguments"], {"vault": "team/smoke", "note": "rota.md"})
        newer = "sha256:" + hashlib.sha256(text + b"Newer revision\n").hexdigest()
        _, verdict = self.probe("--expect-checksum", newer, visibility="pass", revision="fail")
        self.assertFailed(verdict, "read", "wrong_answer", "another_revision", "B")
        self.assertEqual(self.probe(visibility="pass")[0], 0)

    def observation(self, note, category, text, previous=None, date="2020-01-01", service=None):
        """Seed the temporary service outside the probe, retaining the acknowledged line id."""
        service = service or self.service
        args = {"vault": "team/smoke", "note": note, "observations": [
            dict(category=category, text=text, date=date, provenance="stated", unsourced="invented")]}
        if previous:
            args["expected_checksum"] = previous["checksum"]
        else:
            args["title"] = note.removesuffix(".md").title()
        author = "person:ben" if note == "review.md" else "person:ada"
        answer = subprocess.check_output([BINARY, "call", "--root", service.root, "--as", author,
                                          "note_append", json.dumps(args)], env=service.env)
        result = json.loads(answer)
        return dict(result, id=result["written"][0]["line_id"])

    def baseline(self, checksum):
        version = subprocess.check_output([BINARY, "--version"], env=self.service.env, text=True).split()[1]
        return ["--expect-actor", "agent:smoke-reader", "--expect-protocol", "2025-11-25",
                "--expect-version", version, "--reference", "team/smoke", "rota.md",
                "--expect-checksum", checksum]

    def repeat(self, count, *args):
        self.proxy.seen.clear()
        before = self.files()
        code, verdict = self.check("--repeat", str(count), *args)
        self.assertIn("comparison", verdict, self.output)
        self.assertEqual(len(verdict["observations"]), count)
        self.assertLessEqual(len(self.proxy.seen), 30 * count)
        self.assertLessEqual(len(self.proxy.tools("search")), 2 * count)
        self.assertLessEqual(len(self.proxy.tools("read")), count)
        self.assertTrue(all(s["token"] == self.tokens["B"] for s in self.proxy.tools("read")))
        self.assertEqual(len(self.proxy.tools("note_append")), 0)
        self.assertTrue(before == self.files())
        sessions = [s["session"] for s in self.proxy.seen if s["http"] == "DELETE"]
        self.assertEqual(len(set(sessions)), len(sessions))
        self.assertEqual(len(sessions), sum(o["sessions_closed"] for o in verdict["observations"]))
        for private in ("localhost", "team/smoke", "rota.md", "sha256:", "agent:smoke", "person:", "Handoff",
                        "1.2.3", "1.2.4", "2025-06-18", "2025-03-26", "2025-11-25", *sessions):
            self.assertNotIn(private, self.output)
        return code, verdict

    def test_repeat_alternating_backends_then_convergence(self):
        # Same credentials, independent temporary homes, processes and vaults.
        other = LocalRoot(BINARY)
        self.addCleanup(other.remove)
        os.mkdir(other.root, 0o700)
        shutil.copy(os.path.join(self.service.root, "exograph.toml"), other.root)
        shutil.copytree(os.path.join(self.service.root, "credentials"), os.path.join(other.root, "credentials"))
        old = self.observation("rota.md", "decision", "Handoff is Monday", service=other)
        current = self.observation("rota.md", "decision", "Handoff is Tuesday")
        left, right = other.serve(), self.upstream
        other_path = os.path.join(other.root, "vaults/team/smoke/rota.md")
        args = [*self.baseline(current["checksum"]), "--previous-checksum", old["checksum"]]

        def route(*targets):
            pending = iter(targets)
            before = self.files(other)

            def answer(seen):
                if not seen["token"] and seen["host"] != smoke.FOREIGN_HOST:
                    self.proxy.upstream = next(pending)

            self.proxy.answer = answer
            code, verdict = self.repeat(len(targets), *args)
            self.assertEqual(len(self.proxy.seen), 30 * len(targets))
            self.assertEqual(len({s["session"] for s in self.proxy.tools("read")}), len(targets))
            for key in ("actor", "protocol", "version"):
                self.assertEqual(verdict["comparison"][key], "stable")
            self.assertTrue(before == self.files(other))
            return code, verdict["comparison"]["revision"], verdict["observations"]

        code, change, observations = route(left, right, left, right, right)
        self.assertEqual((code, change), (19, "changing"))
        self.assertEqual([o["view"]["revision"] for o in observations],
                         ["previous", "expected", "previous", "expected", "expected"])
        self.assertEqual(route(left, left)[:2], (19, "persistent_mismatch"))
        self.assertEqual(route(left, right, right)[:2], (19, "monotonic_update"))
        # Converge the two fixtures offline and repeat the same routing.
        other.process.send_signal(signal.SIGTERM)
        self.assertEqual(other.process.wait(30), 0)
        shutil.copyfile(os.path.join(self.service.root, "vaults/team/smoke/rota.md"), other_path)
        left = other.serve()
        self.assertEqual(route(left, right, left, right)[:2], (0, "stable"))

    def test_repeat_request_budget_includes_authenticated_foreign_host_ping(self):
        args = self.baseline(self.observation("rota.md", "decision", "Handoff is Tuesday")["checksum"])
        for status, count in ((401, 30), (403, 29)):
            self.proxy.answer = lambda s: (refused(status, {"WWW-Authenticate": "Bearer"})
                                           if s["host"] == smoke.FOREIGN_HOST and not s["token"] else None)
            self.assertEqual(self.repeat(2, *args)[0], 0)
            self.assertEqual(len(self.proxy.seen), 2 * count)
            foreign = [bool(s["token"]) for s in self.proxy.seen if s["host"] == smoke.FOREIGN_HOST]
            self.assertEqual(foreign, [False, True] * 2 if status == 401 else [False] * 2)

    def test_repeat_compares_values_even_when_both_miss_the_baseline(self):
        args = self.baseline("sha256:" + "0" * 64)
        for field, key, values in (("actor", "chain", [["person:ada"], ["person:ben"]]),
                                   ("version", "version", ["1.2.3", "1.2.4"])):
            changes = iter(values)

            def change(seen, body):
                if seen["token"] == self.tokens["B"] and seen["tool"] == "status":
                    body["server"][key] = next(changes)

            self.proxy.change = change
            code, verdict = self.repeat(2, *args)
            self.assertEqual((code, verdict["comparison"][field]), (15, "changing"))
            self.assertEqual(verdict["comparison"]["revision"], "unknown")
            self.assertEqual(self.proxy.tools("read"), [])
            changes = iter([values[0]] * 2)
            code, verdict = self.repeat(2, *args)
            self.assertEqual((code, verdict["comparison"][field]), (15, "persistent_mismatch"))
            self.assertEqual(self.proxy.tools("read"), [])
        versions = iter(["2025-06-18", "2025-03-26"])
        self.proxy.change = lambda s, b: (s["method"] == "initialize" and s["token"] == self.tokens["B"]
                                           and b.update(protocolVersion=next(versions)))
        code, verdict = self.repeat(2, *args)
        self.assertEqual((code, verdict["comparison"]["protocol"]), (13, "changing"))
        self.assertEqual(self.proxy.tools("read"), [])
        versions = iter(["2025-06-18"] * 2)
        code, verdict = self.repeat(2, *args)
        self.assertEqual((code, verdict["comparison"]["protocol"]), (13, "persistent_mismatch"))
        self.assertEqual(self.proxy.tools("read"), [])
        self.proxy.change = lambda *_: None
        self.observation("rota.md", "decision", "Handoff is Tuesday")
        code, verdict = self.repeat(2, *args, "--previous-checksum", "sha256:" + "1" * 64)
        self.assertEqual((code, verdict["comparison"]["revision"]), (19, "persistent_mismatch"))
        self.assertEqual([o["view"]["revision"] for o in verdict["observations"]], ["other_1"] * 2)

    def test_repeat_login_failure_and_missing_evidence(self):
        args = self.baseline(self.observation("rota.md", "decision", "Handoff is Tuesday")["checksum"])
        logins = iter([refused(401), None])
        self.proxy.answer = lambda s: next(logins) if (
            s["method"] == "initialize" and s["token"] == self.tokens["B"]) else None
        code, verdict = self.repeat(2, *args)
        self.assertEqual((code, set(verdict["comparison"].values())), (13, {"unknown"}))
        first, second = verdict["observations"]
        self.assertEqual(first["failures"][0]["reason"], "token_refused")
        self.assertEqual((first["sessions_closed"], second["sessions_closed"]), (1, 2))
        self.assertEqual([o["view"]["revision"] for o in (first, second)], [None, "expected"])
        self.assertEqual(len(self.proxy.tools("read")), 1)
        self.proxy.answer = lambda *_: None
        for tool, reason, visibility in (("search", "not_indexed", "unknown"),
                                         ("read", "not_found", "unknown"), ("read", "refused", "fail")):
            self.proxy.change = lambda s, b: s["tool"] == tool and b.update(error=dict(code=reason))
            code, verdict = self.repeat(2, *args)
            self.assertEqual(code, 16 if tool == "search" else 19)
            self.assertEqual(verdict["comparison"]["revision"], "unknown")
            self.assertEqual([o["layers"]["visibility"] for o in verdict["observations"]], [visibility] * 2)
            if tool == "search":
                self.assertEqual(len(self.proxy.tools("search")), 2)
        self.proxy.change = lambda *_: None
        code, verdict = self.repeat(2, *args, "--reference", "person/ada", "rota.md")
        self.assertEqual((code, verdict["comparison"]["revision"]), (19, "unknown"))
        self.assertEqual(self.proxy.tools("read"), [])

    def test_repeat_interrupt_during_second_observation(self):
        args = self.baseline(self.observation("rota.md", "decision", "Handoff is Tuesday")["checksum"])
        self.proxy.answer = lambda s: time.sleep(5) if s["tool"] == "status" and self.proxy.tools("read") else None

        def stop(command):
            wait_for(lambda: len(self.proxy.tools("status")) == 3)
            command.send_signal(signal.SIGTERM)

        code, verdict = self.check("--repeat", "3", *args, meanwhile=stop)
        self.assertEqual(code, 130)
        self.assertEqual([o["sessions_closed"] for o in verdict["observations"]], [2, 2])
        self.assertEqual(verdict["comparison"]["revision"], "unknown")
        self.assertEqual(len(self.proxy.tools("read")), 1)
        self.assertEqual(self.proxy.tools("note_append"), [])

    def test_repeat_interrupt_during_cleanup_stops_after_closing_both_sessions(self):
        args = self.baseline(self.observation("rota.md", "decision", "Handoff is Tuesday")["checksum"])
        release = threading.Event()

        def pause(seen):
            if seen["http"] == "DELETE":
                release.wait(3)

        def stop(command):
            wait_for(lambda: any(s["http"] == "DELETE" for s in self.proxy.seen))
            command.send_signal(signal.SIGTERM)
            release.set()

        self.proxy.answer = pause
        code, verdict = self.check("--repeat", "2", *args, meanwhile=stop)
        self.assertEqual(code, 130)
        self.assertEqual([o["sessions_closed"] for o in verdict["observations"]], [2])
        self.assertEqual(len(self.proxy.tools("read")), 1)
        self.assertEqual(self.proxy.tools("note_append"), [])

    def test_repeat_requires_bounded_read_only_baseline(self):
        args = self.baseline("sha256:" + "0" * 64)
        for extra in (["--repeat", "1"], ["--repeat", "9"], [], ["--repeat", "2", "--allow-writes",
                      "--disposable-vault", "team/smoke"], ["--repeat", "2", "--previous-checksum", args[-1]],
                      ["--repeat", "2", "--decision", "0123456789ab", "review.md", "fedcba987654"]):
            self.assertEqual(self.check(*args, *extra)[0], 2)
        for start, end in ((0, 2), (2, 4), (4, 6), (6, 9), (9, 11)):
            self.assertEqual(self.check("--repeat", "2", *args[:start], *args[end:])[0], 2)
        self.assertEqual(self.smoke("--repeat", "2")[0], 2)
        self.assertEqual(self.proxy.seen, [])

    def decision(self, rule, approval, outcome):
        self.proxy.seen.clear()
        code, verdict = self.probe("--decision", rule["id"], "review.md", approval["id"],
                                   "--expect-checksum", rule["checksum"], decision=outcome,
                                   visibility="pass", revision="pass")
        for private in ("review.md", "Alder", "approved", "other.md", rule["id"], approval["id"]):
            self.assertNotIn(private, self.output)
        self.assertTrue(self.phase(verdict, "tools")["evidence"]["search_answers"])
        for call in self.proxy.tools("read") + self.proxy.tools("links"):
            self.assertTrue(call["token"] == self.tokens["B"])
            self.assertEqual(call["arguments"]["vault"], "team/smoke")
        self.assertEqual(code, 0 if outcome == "pass" else 19)
        return verdict

    def test_decision_rejects_a_dismissal(self):
        rule = self.observation("rota.md", "decision", "Alder uses gate one.")
        review = self.observation("review.md", "endorsed", "Dismissed [[Rota#^%s]]" % rule["id"])
        self.assertFailed(self.decision(rule, review, "unknown"), "read", "wrong_answer",
                          "decision_unverified", "B")

    def test_decision_requires_the_selected_current_endorsement(self):
        old = self.observation("rota.md", "decision", "Alder uses gate one.")
        approval = self.observation("review.md", "endorsed", "Alder approved [[Rota#^%s]]" % old["id"])
        rule = self.observation("rota.md", "supersedes", "Alder uses gate two [[Rota#^%s]]" % old["id"], old)
        code, _ = self.probe("--expect-checksum", rule["checksum"], visibility="pass", revision="pass")
        self.assertEqual(code, 0)
        verdict = self.decision(rule, approval, "fail")
        self.assertFailed(verdict, "read", "decision", "different_target", "B")
        verdict = self.decision(dict(old, checksum=rule["checksum"]), approval, "fail")
        self.assertFailed(verdict, "read", "decision", "decision_inactive", "B")
        fresh = self.observation("review.md", "endorsed", "Alder approved [[Rota#^%s]]" % rule["id"], approval)
        verdict = self.decision(rule, fresh, "pass")
        self.assertEqual(verdict["verdict"], "pass_read_only")
        self.assertEqual([s["arguments"]["note"] for s in self.proxy.tools("read")], ["rota.md", "review.md"])
        self.assertEqual([s["arguments"]["line_id"] for s in self.proxy.tools("links")], [fresh["id"]])
        self.assertFailed(self.decision(rule, approval, "fail"), "read", "decision", "different_target", "B")
        self.observation("review.md", "supersedes", "Alder withdrawn [[Review#^%s]]" % fresh["id"], fresh)
        self.assertFailed(self.decision(rule, fresh, "fail"), "read", "decision", "endorsement_inactive", "B")

    def test_decision_and_review_in_one_note(self):
        # Partial observation dates yield full validity dates in a detailed read.
        original = self.observation("rota.md", "decision", "Alder uses gate one.", date="2020-01")
        approval = self.observation("rota.md", "endorsed", "Alder approved [[Rota#^%s]]" % original["id"],
                                    original, date="2021")
        code, _ = self.probe("--decision", original["id"], "rota.md", approval["id"],
                             visibility="pass", decision="pass")
        self.assertEqual(code, 0)
        self.assertEqual(len(self.proxy.tools("read")), 1)
        _, verdict = self.probe("--decision", original["id"], "rota.md", original["id"],
                                visibility="pass", decision="fail")
        self.assertFailed(verdict, "read", "decision", "wrong_category", "B")

    def test_decision_missing_dependency_is_unknown(self):
        rule = self.observation("rota.md", "decision", "Alder uses gate one.")
        verdict = self.decision(rule, {"id": "0123456789ab"}, "unknown")
        self.assertFailed(verdict, "read", "wrong_answer", "tool_not_found", "B")
        self.assertEqual(self.proxy.tools("links"), [])
        unresolved = self.observation("review.md", "endorsed", "Alder approved [[Rota#^0123456789ab]]")
        self.assertFailed(self.decision(rule, unresolved, "unknown"), "read", "wrong_answer",
                          "decision_unverified", "B")
        self.assertEqual(self.proxy.tools("links"), [])
        self.proxy.change = lambda s, b: (s["tool"] == "read" and s["arguments"]["note"] == "review.md"
                                           and b.update(error={"code": "refused", "message": CANARY}))
        self.assertFailed(self.decision(rule, unresolved, "unknown"), "read", "permission", "tool_refused", "B")

    def test_decision_checks_the_note_even_when_line_ids_match(self):
        rule = self.observation("rota.md", "decision", "Alder uses gate one.")
        other = self.observation("other.md", "decision", "Alder uses gate one.")
        self.assertEqual(rule["id"], other["id"])
        approval = self.observation("review.md", "endorsed", "Alder approved [[Other#^%s]]" % other["id"])
        self.assertFailed(self.decision(rule, approval, "fail"), "read", "decision", "different_target", "B")
        self.assertEqual([s["arguments"]["note"] for s in self.proxy.tools("read")], ["rota.md", "review.md"])

    def test_decision_requires_complete_consistent_evidence(self):
        rule = self.observation("rota.md", "decision", "Alder uses gate one.")
        approval = self.observation("review.md", "endorsed", "Alder approved [[Rota#^%s]]" % rule["id"])
        self.decision(rule, approval, "pass")
        for tool, change in [
                ("read", lambda b: b["lines"].clear()),
                ("read", lambda b: b["lines"].append(b["lines"][0])),
                ("read", lambda b: b["lines"][0]["loc"].update(lines=[1, 1])),
                ("read", lambda b: b["lines"][0].pop("valid")),
                ("read", lambda b: b["lines"][0]["pointers"][0].update(resolved=False)),
                ("links", lambda b: b.update(more=True)),
                ("links", lambda b: b["edges"].clear()),
                ("links", lambda b: b["edges"][0]["from"].update(note=CANARY)),
                ("links", lambda b: b["edges"][0]["to"].update(checksum="sha256:" + "a" * 64)),
                ("links", lambda b: b["edges"][0]["to"].update(vault="person/ada"))]:
            self.proxy.change = lambda s, b: (s["tool"] == tool and s["arguments"]["note"] == "review.md"
                                               and change(b))
            self.assertFailed(self.decision(rule, approval, "unknown"), "read", "wrong_answer",
                              "decision_unverified", "B")
        self.proxy.change = lambda s, b: (s["tool"] == "read" and s["arguments"]["note"] == "rota.md"
                                           and b["lines"][0]["loc"].update(note=CANARY))
        self.assertFailed(self.decision(rule, approval, "unknown"), "read", "wrong_answer",
                          "decision_unverified", "B")
        today = time.strftime("%Y-%m-%d", time.gmtime())
        self.proxy.change = lambda s, b: (s["tool"] == "read" and s["arguments"]["note"] == "rota.md"
                                           and b["lines"][0]["valid"].update(to=today))
        self.assertFailed(self.decision(rule, approval, "fail"), "read", "decision", "decision_inactive", "B")
        self.proxy.change = lambda *_: None
        future = self.observation("review.md", "endorsed", "Alder approved [[Rota#^%s]]" % rule["id"],
                                  approval, date="2099-12-31")
        self.assertFailed(self.decision(rule, future, "fail"), "read", "decision", "endorsement_inactive", "B")

    def test_decision_does_not_disclose_paths_outside_receiver_access(self):
        args = ("--decision", "0123456789ab", "review.md", "fedcba987654")
        _, verdict = self.probe(*args, vault="person/ada", visibility="fail", decision="unknown")
        self.assertFailed(verdict, "read", "permission", "vault_out_of_reach", "B")
        _, verdict = self.probe(*args, "--expect-actor", "agent:smoke-writer",
                                actor="fail", credential="fail", decision="unknown")
        self.assertFailed(verdict, "status", "permission", "another_identity", "B")
        self.assertEqual(self.proxy.tools("read") + self.proxy.tools("links"), [])
        self.assertNotIn("review.md", self.output)

    def test_empty_and_missing_vault_lists_are_distinct(self):
        def change(seen, body):
            if seen["token"] == self.tokens["B"]:
                if seen["tool"] == "status":
                    body["server"].update(vaults=[], write_vaults=[])
                if seen["tool"] == "search":
                    body.update(vaults=[])

        self.proxy.change = change
        _, verdict = self.probe(visibility="fail")
        self.assertFailed(verdict, "read", "permission", "vault_out_of_reach", "B")
        for client in "AB":
            self.proxy.change = lambda seen, body: (seen["tool"] == "status" and seen["token"] == self.tokens[client]
                                                    and body["server"].pop("vaults"))
            _, verdict = self.probe(credential="unknown")
            self.assertFailed(verdict, "status", "wrong_answer", "status", client)
            self.assertEqual(self.phase(verdict, "tools")["result"], "pass")
        self.assertEqual(len(self.proxy.tools("read")), 0)

    def test_unverified_and_refused_references_are_distinct(self):
        self.append("person:ada", "person/ada", "rota.md")
        _, verdict = self.probe(vault="person/ada", visibility="fail")
        self.assertFailed(verdict, "read", "permission", "vault_out_of_reach", "B")
        self.assertEqual(self.proxy.tools("read"), [])
        _, verdict = self.probe()
        self.assertFailed(verdict, "read", "wrong_answer", "tool_not_found", "B")
        self.append("person:ada", "team/smoke", "rota.md")
        self.proxy.change = lambda seen, body: seen["tool"] == "read" and body.update(
            error={"code": "refused", "message": CANARY})
        _, verdict = self.probe(visibility="fail")
        self.assertFailed(verdict, "read", "permission", "tool_refused", "B")
        for change in (lambda body: body["loc"].update(note=CANARY), lambda body: body.pop("text"),
                       lambda body: body["loc"].pop("checksum"), lambda body: body.update(cut=True),
                       lambda body: body.update(text=CANARY), lambda body: body.update(truncated=True),
                       lambda body: body.update(text="\ud800")):
            self.proxy.change = lambda seen, body: seen["tool"] == "read" and change(body)
            _, verdict = self.probe("--expect-checksum", "sha256:" + "0" * 64)
            self.assertFailed(verdict, "read", "wrong_answer", "reference_unverified", "B")

    def test_reference_is_withheld_until_the_service_and_reader_are_verified(self):
        self.proxy.answer = lambda _: (200, {"Content-Type": "text/html"}, CANARY.encode())
        _, verdict = self.probe(protocol="fail", credential="unknown")
        self.assertFailed(verdict, "endpoint", "wrong_answer", "served_without_token")
        self.assertEqual([s["token"] for s in self.proxy.seen], [""])
        self.proxy.answer = lambda _: None
        _, verdict = self.probe("--expect-actor", "agent:smoke-writer", actor="fail", credential="fail")
        self.assertFailed(verdict, "status", "permission", "another_identity", "B")
        _, verdict = self.probe("--expect-version", "999.0.0", version="fail")
        self.assertFailed(verdict, "status", "wrong_answer", "another_version", "B")
        self.proxy.change = lambda seen, body: seen["tool"] == "status" and body["server"].pop("version")
        _, verdict = self.probe("--expect-version", "999.0.0")
        self.assertFailed(verdict, "status", "wrong_answer", "version_unknown", "B")
        subprocess.run([BINARY, "credential", "revoke", "--root", self.service.root, self.tokens["B"].split("_")[1]],
                       env=self.service.env, check=True, capture_output=True)
        _, verdict = self.probe(protocol="unknown", credential="fail")
        self.assertFailed(verdict, "sessions", "permission", "token_refused", "B")
        self.assertEqual(self.proxy.tools("read"), [])

    def test_reference_redirect_is_never_followed(self):
        self.proxy.answer = lambda seen: (307, {"Location": self.proxy.url + "/other"}, CANARY.encode()) \
            if seen["tool"] == "read" else None
        _, verdict = self.probe()
        self.assertFailed(verdict, "read", "transport", "redirect", "B")
        self.assertEqual(len(self.proxy.tools("read")), 1)
        self.assertEqual({s["path"] for s in self.proxy.seen}, {"/mcp"})

    def test_permitted_writes_leave_one_note_and_a_plan_that_removes_only_it(self):
        self.append("person:ada", "org", "rota.md")
        real = self.files()
        code, verdict = self.write()
        self.assertEqual((code, verdict["verdict"]), (0, "pass"), self.output)
        self.assertEqual(self.write()[1]["verdict"], "pass")        # beside the first run's note
        self.assertEqual(len(self.proxy.tools("note_append")), 2)
        both = self.files()
        left = "vaults/team/smoke/" + verdict["cleanup"]["left"]["note"]
        self.assertEqual(len(both), len(real) + 2)

        # The plan, as an operator would follow it: stop, remove, start.
        self.service.process.send_signal(signal.SIGTERM)
        self.assertEqual(self.service.process.wait(30), 0)
        step = next(step for step in verdict["cleanup"]["steps"] if "git rm" in step)
        shell = step.split(": ", 1)[1].replace("<root>", self.service.root)

        def remove():
            return subprocess.run(["sh", "-c", shell], env=self.service.env, capture_output=True).returncode

        with open(os.path.join(self.service.root, left), "ab") as note:
            note.write(b"- [decision] Somebody relies on this now\n")
        self.assertNotEqual(remove(), 0)            # it is not only this script's any more
        self.assertIn(left, self.files())
        with open(os.path.join(self.service.root, left), "wb") as note:
            note.write(both[left])
        self.assertEqual(remove(), 0)
        del both[left]
        self.assertEqual(self.files(), both)
        self.proxy.upstream = self.service.serve()
        code, verdict = self.write()
        self.assertEqual((code, self.phase(verdict, "write")["evidence"]["earlier_smoke_notes"]), (0, 1), self.output)
        self.service.process.send_signal(signal.SIGTERM)
        self.assertEqual(self.service.process.wait(30), 0)
        vault = os.path.join(self.service.root, "vaults/team/smoke")
        for command, said in (["status", "--porcelain"], ""), (["ls-files", left.split("smoke/", 1)[1]], ""):
            done = subprocess.run(["git", "-C", vault, *command], env=self.service.env, capture_output=True, text=True)
            self.assertEqual((done.returncode, done.stdout), (0, said))     # the service committed the removal

    def test_writes_stay_out_of_a_vault_with_other_notes(self):
        self.append("person:ada", "team/smoke", "rota.md")
        before = self.files()
        self.assertFailed(self.write()[1], "write", "permission", "vault_not_disposable")
        self.assertEqual(self.proxy.tools("note_append"), [])
        self.assertEqual(self.files(), before)

    def test_a_vault_with_many_smoke_notes_is_looked_at_to_the_end(self):
        def change(seen, body):
            if seen["tool"] == "search" and "groups" in body and "cursor" not in seen["arguments"]:
                body.update(groups=[{"key": "team/smoke:hosted-smoke/a.md", "count": 1}], more=True, cursor="next")

        expired = []

        def answer(seen):       # the cursor expires once, and then the second page holds a real note
            if (seen["arguments"] or {}).get("cursor") == "next":
                body = {"groups": [{"key": "team/smoke:rota.md", "count": 1}], "more": False}
                if not expired:
                    expired.append(True)
                    body = {"error": {"code": "cursor_expired", "message": CANARY}}
                return 200, {"Content-Type": "application/json"}, json.dumps({
                    "jsonrpc": "2.0", "id": seen["id"], "result": {
                        "isError": "error" in body, "structuredContent": body,
                        "content": [{"type": "text", "text": json.dumps(body)}]}}).encode()

        self.proxy.change, self.proxy.answer = change, answer
        self.assertFailed(self.write()[1], "write", "permission", "vault_not_disposable")
        self.assertEqual(len([s for s in self.proxy.tools("search") if "cursor" in s["arguments"]]), 2)
        for more in ({"more": True}, {"more": True, "cursor": ""}, {"more": None}):
            self.proxy.change = lambda seen, body: seen["tool"] == "search" and "groups" in body and body.update(more)
            self.assertFailed(self.write()[1], "write", "wrong_answer", "search")
        self.assertEqual(self.proxy.tools("note_append"), [])

    def test_what_is_asked_for_wrongly_sends_nothing(self):
        decision = ["--decision", "123456789abc", "review.md", "123456789abc"]
        loose = os.path.join(self.folder, "loose")
        with open(loose, "w") as file:
            file.write(self.tokens["A"])
        os.chmod(loose, 0o644)
        plain = self.proxy.url.replace("https", "http")
        for args in (["--allow-writes"], ["--disposable-vault", "team/smoke"],
                     ["--allow-writes", "--disposable-vault", "org"],
                     ["--allow-writes", "--disposable-vault", "person/ada"],
                     ["--token-a", self.tokens["A"]], ["--token-a", "env:" + self.tokens["A"]],
                     [self.tokens["A"]], ["--timeout", self.tokens["A"]], ["--timeout", "nan"], ["--lag-wait", "0"],
                     ["--token-a", "file:" + loose], ["--token-a", "env:SMOKE_B"], ["--token-a", "env:PATH"],
                     ["--url", plain], ["--url", self.proxy.url.replace("//", "//me:secret@")],
                     ["--url", self.proxy.url + "?a=b"], ["--url", "https://localhost:0/mcp"],
                     ["--allow-writes", "--disposable-vault", ""], ["--ca-file", ""],
                     ["--ca-file", loose], ["--expect-a", "ada"], ["--expect-actor", "ada"],
                     ["--expect-version", CANARY], ["--expect-checksum", "sha256:" + "0" * 64],
                     ["--reference", "team/*", "rota.md"], ["--reference", "org", "../rota.md"],
                     ["--reference", "team/pLatform", "rota.md"], ["--reference", "org", ".git/rota.md"],
                     decision, ["--reference", "org", "rota.md", *decision[:-1]],
                     ["--reference", "org", "rota.md", *decision, *decision],
                     ["--reference", "org", "rota.md", *decision[:-1], CANARY],
                     ["--reference", "org", "rota.md", "--decision", "123456789abc", "../x.md", "123456789abc"],
                     ["--reference", "org", "rota.md", *decision, "--allow-writes", "--disposable-vault", "team/smoke"],
                     ["--reference", "org", "rota.md", "--expect-checksum", "sha256:" + "A" * 64],
                     ["--reference", "org", "rota.md", "--allow-writes", "--disposable-vault", "team/smoke"]):
            code, verdict = self.check(*args)
            self.assertEqual((code, verdict["failure"]["kind"]), (2, "configuration"), args)
            self.assertNotIn("secret", self.output)
        self.assertEqual(self.smoke("--token-a", "env:SMOKE_A")[0], 2)
        self.assertEqual(self.smoke("--reference", "org", "rota.md")[0], 2)
        self.assertEqual(self.proxy.seen, [])

    def test_a_token_file(self):
        path = os.path.join(self.folder, "token")
        with open(path, "w") as file:
            file.write(self.tokens["A"] + "\n")
        os.chmod(path, 0o600)
        self.assertEqual(self.check("--token-a", "file:" + path)[0], 0)

    # ---- permissions ----

    def test_a_revoked_token_and_an_identity_that_is_not_expected(self):
        subprocess.run([BINARY, "credential", "revoke", "--root", self.service.root, self.tokens["B"].split("_")[1]],
                       env=self.service.env, check=True, capture_output=True)
        self.assertFailed(self.check()[1], "sessions", "permission", "token_refused", "B")
        self.assertFailed(self.check(tokens={"A": self.tokens["B"], "B": self.tokens["A"]})[1],
                          "hosts", "permission", "token_refused", "A")
        other = self.service.issue(CHAINS["B"])
        self.assertFailed(self.check("--expect-b", CHAINS["A"], tokens=dict(self.tokens, B=other))[1],
                          "status", "permission", "another_identity", "B")
        again = self.service.issue(CHAINS["A"])
        _, verdict = self.check(tokens=dict(self.tokens, B=again))
        self.assertFailed(verdict, "status", "configuration", "one_identity")
        self.assertEqual(verdict["layers"]["credential"], "fail")

    def test_a_vault_that_the_clients_do_not_reach(self):
        _, verdict = self.check("--allow-writes", "--disposable-vault", "team/elsewhere")
        self.assertFailed(verdict, "status", "permission", "vault_out_of_reach", "A")
        self.assertEqual(self.proxy.tools("note_append"), [])
        self.proxy.change = lambda seen, body: seen["tool"] == "status" and body["server"].update(
            vaults=["org"]) if body.get("server", {}).get("agent") == "smoke-reader" else None
        self.assertFailed(self.write()[1], "status", "permission", "vault_out_of_reach", "B")

    def test_a_write_that_is_refused(self):
        self.proxy.answer = lambda seen: refused(403) if seen["tool"] == "note_append" else None
        self.assertFailed(self.write()[1], "write", "permission", "forbidden", "A")

    # ---- hosts ----

    def test_a_proxy_that_keeps_other_names_away_never_gets_the_token_for_them(self):
        for status in (200, 301, 401, 421, 503):
            self.proxy.answer = lambda seen: refused(status) if seen["host"] == smoke.FOREIGN_HOST else None
            code, verdict = self.check()
            self.assertEqual(code, 0, self.output)
            self.assertEqual(self.phase(verdict, "hosts")["evidence"]["foreign_refused_by"], "proxy")
        self.proxy.answer = lambda seen: "hang up" if seen["host"] == smoke.FOREIGN_HOST else None
        self.assertEqual(self.check()[0], 0, self.output)
        self.assertEqual({s["token"] for s in self.proxy.seen if s["host"] == smoke.FOREIGN_HOST}, {""})

    def test_a_refusal_that_stalls_or_is_cut_is_no_refusal(self):
        def stalled(seconds):
            yield b'{"error": '
            time.sleep(seconds)

        for host, name in (smoke.FOREIGN_HOST, "hosts"), (self.proxy.url.split("/")[2], "endpoint"):
            self.proxy.answer = lambda seen: (401, {"WWW-Authenticate": "Bearer", "Content-Length": "99"}, stalled(
                3)) if seen["host"] == host else None
            self.assertFailed(self.check("--timeout", "1")[1], name, "transport", "timeout")
            self.proxy.answer = lambda seen: (401, {"WWW-Authenticate": "Bearer", "Content-Length": "99"}, stalled(
                0)) if seen["host"] == host else None
            self.assertFailed(self.check("--timeout", "1")[1], name, "transport", "connection_lost")

    def test_a_host_that_is_not_checked_and_one_that_is_not_allowed(self):
        self.proxy.host = "localhost"
        self.assertFailed(self.check()[1], "hosts", "wrong_answer", "foreign_host_served")
        self.proxy.answer = lambda seen: refused(503) if seen["host"] == smoke.FOREIGN_HOST and seen["token"] else None
        self.assertFailed(self.check()[1], "hosts", "unavailable", "http_503")
        self.proxy.answer = lambda _: None
        self.proxy.host = "memory.elsewhere"
        self.assertFailed(self.check()[1], "hosts", "permission", "forbidden")
        self.proxy.host = None
        self.assertFailed(self.check(url=self.proxy.url.replace("/mcp", "/"))[1],
                          "hosts", "wrong_answer", "path_not_served")

    # ---- transport and availability ----

    def test_an_endpoint_that_is_not_exograph_gets_no_token(self):
        for answer, kind, reason in (
                ((200, {}, b"hello"), "wrong_answer", "served_without_token"),
                ((404, {}, b"hello"), "wrong_answer", "not_exograph"),
                ((401, {"WWW-Authenticate": "Basic"}, b"{}"), "wrong_answer", "not_exograph"),
                ((302, {"Location": "https://localhost/"}, b""), "transport", "redirect"),
                (refused(503), "unavailable", "http_503"), (refused(429), "unavailable", "http_429")):
            self.proxy.answer = lambda _: answer
            _, verdict = self.check()
            self.assertFailed(verdict, "endpoint", kind, reason)
            self.assertEqual({e["result"] for e in verdict["phases"][2:7]}, {"not_run"})
        self.assertEqual({s["token"] for s in self.proxy.seen}, {""})

    def test_no_connection_a_wrong_certificate_and_silence(self):
        with http.server.HTTPServer(("127.0.0.1", 0), Handler) as closed:
            port = closed.server_address[1]
        _, verdict = self.check(url="https://localhost:%d/mcp" % port)
        self.assertFailed(verdict, "endpoint", "transport", "connection_refused")
        self.assertEqual(verdict["layers"]["transport"], "fail")
        self.assertEqual(verdict["layers"]["protocol"], "unknown")
        self.assertFailed(self.check(url=self.proxy.url.replace("localhost", "127.0.0.1"))[1],
                          "endpoint", "transport", "tls_certificate")
        self.proxy.answer = lambda _: time.sleep(3)
        self.assertFailed(self.check("--timeout", "0.5")[1], "endpoint", "transport", "timeout")

    def test_an_answer_that_drips_does_not_hold_the_check(self):
        def drip():
            for _ in range(100):
                time.sleep(0.1)
                yield b":\n"

        self.proxy.answer = lambda seen: (200, {"Content-Type": "text/event-stream"}, drip()) \
            if seen["tool"] == "status" else None
        start = time.monotonic()
        self.assertFailed(self.check("--timeout", "1")[1], "status", "transport", "timeout", "A")
        self.assertLess(time.monotonic() - start, 8)

    def test_a_service_that_goes_away_or_is_too_busy(self):
        self.proxy.answer = lambda seen: refused(503) if seen["tool"] == "search" else None
        self.assertFailed(self.check()[1], "tools", "unavailable", "http_503", "A")
        self.proxy.answer = lambda seen: refused(429, {"Retry-After": "9"}) if seen["token"] else None
        self.assertFailed(self.check()[1], "hosts", "permission", "too_many_refused_tokens")

    def test_a_proxy_that_buffers_and_one_that_loses_the_session(self):
        self.proxy.hold = True
        self.assertFailed(self.check("--timeout", "1")[1], "streaming", "transport", "stream_held_back", "A")
        self.proxy.hold = False
        self.proxy.answer = lambda seen: time.sleep(2) if seen["method"] == "ping" and any(
            s["http"] == "GET" for s in self.proxy.seen[-2:]) else None
        self.proxy.seen.clear()
        self.assertFailed(self.check("--timeout", "1")[1], "streaming", "transport", "timeout", "A")
        self.proxy.answer = lambda seen: (404, {}, CANARY.encode()) \
            if seen["session"] and seen["method"] == "ping" else None
        self.assertFailed(self.check()[1], "sessions", "wrong_answer", "session_lost", "A")

    def test_a_session_that_another_credential_can_use_and_one_that_stays_open(self):
        def pong(seen):
            return 200, {"Content-Type": "application/json"}, json.dumps(
                {"jsonrpc": "2.0", "id": seen["id"], "result": {}}).encode()

        first = []

        def shared(seen):
            if seen["session"] and not first:
                first.append(seen["session"])
            if seen["session"] in first and seen["token"] == self.tokens["B"]:
                return pong(seen)

        self.proxy.answer = shared
        self.assertFailed(self.check()[1], "sessions", "wrong_answer", "session_not_bound", "B")
        self.proxy.seen.clear()
        self.proxy.answer = lambda seen: refused(503) if seen["token"] == self.tokens["B"] and seen["session"] and (
            seen["session"] == next(s["session"] for s in self.proxy.seen if s["session"])) else None
        self.assertFailed(self.check()[1], "sessions", "unavailable", "http_503", "B")
        self.proxy.answer = lambda seen: (202, {}, b"") if seen["http"] == "DELETE" else None
        code, verdict = self.check()
        self.assertFailed(verdict, "cleanup", "wrong_answer", "session_not_closed", "A")
        self.assertEqual((code, verdict["cleanup"]["sessions_closed"]), (20, 0))

    def test_a_signal_during_a_request(self):
        self.proxy.answer = lambda seen: time.sleep(20) if seen["tool"] == "status" else None

        def stop(command):
            wait_for(lambda: self.proxy.tools("status"))
            command.send_signal(signal.SIGTERM)

        code, verdict = self.check("--timeout", "30", meanwhile=stop)
        self.assertEqual((code, verdict["verdict"]), (130, "fail"))
        self.assertEqual(verdict["cleanup"]["sessions_closed"], 2)

    # ---- the index and the answers ----

    def search_change(self, change):
        def on(seen, body):
            if seen["tool"] == "search" and body.get("hits"):
                change(body)
        self.proxy.change = on

    def test_an_index_that_lags_is_waited_for_and_one_that_never_catches_up_is_stale(self):
        left = [2]

        def late(body):
            if left[0]:
                left[0] -= 1
                body["hits"] = []

        self.search_change(late)
        code, verdict = self.write()
        self.assertEqual(code, 0, self.output)
        self.assertEqual(self.phase(verdict, "search")["evidence"]["attempts"], 3)
        self.search_change(lambda body: body.update(hits=[]))
        _, verdict = self.write()
        self.assertFailed(verdict, "search", "stale_index", "note_not_found", "B")
        self.assertGreater(self.phase(verdict, "search")["failure"]["attempts"], 2)
        self.assertEqual(self.phase(verdict, "read")["result"], "pass")

    def test_an_index_that_is_not_ready(self):
        def change(seen, body):
            if seen["tool"] == "search":
                body.clear()
                body["error"] = {"code": "not_indexed", "message": CANARY}

        self.proxy.change = change
        self.assertFailed(self.check()[1], "tools", "stale_index", "not_indexed", "A")

    def test_a_hit_in_another_place_or_by_another_author(self):
        for change, reason in (
                (lambda body: body["hits"][0]["loc"].update(vault="org"), "place"),
                (lambda body: body["hits"][0]["loc"].update(note="hosted-smoke/other.md"), "place"),
                (lambda body: body["hits"].append(body["hits"][0]), "place"),
                (lambda body: body["hits"][0]["loc"].update(line_id="0" * 12), "line_id"),
                (lambda body: body["hits"][0]["by"].update(actor="agent:smoke-reader"), "author"),
                (lambda body: body.update(hits=[CANARY]), "place")):
            self.search_change(change)
            self.assertFailed(self.write()[1], "search", "wrong_answer", reason, "B")

    def test_a_note_read_with_another_author_line_or_text(self):
        for change, reason in (
                (lambda body: body["lines"][0]["author"].update(chain=["person:ben"]), "author"),
                (lambda body: body["lines"][0]["author"].update(identity_trust="local"), "author"),
                (lambda body: body["lines"][0]["author"].update(id="0" * 8), "author"),
                (lambda body: body["lines"][0]["loc"].update(line_id="0" * 12), "line_id"),
                (lambda body: body["loc"].update(vault="org"), "place"),
                (lambda body: body.update(text=body["text"].replace("smoke test", CANARY)), "line_id"),
                (lambda body: body.update(lines=CANARY, text=7), "line_id")):
            self.proxy.change = lambda seen, body: seen["tool"] == "read" and change(body)
            self.assertFailed(self.write()[1], "read", "wrong_answer", reason, "B")

    def test_a_write_whose_answer_is_lost_is_not_repeated(self):
        self.proxy.cut = lambda seen: seen["tool"] == "note_append"
        _, verdict = self.write()
        self.assertFailed(verdict, "write", "transport", "stream_cut", "A")
        self.assertEqual(len(self.proxy.tools("note_append")), 1)
        self.assertEqual(verdict["cleanup"]["note"], "unknown")
        self.assertIn("vaults/team/smoke/" + verdict["cleanup"]["left"]["note"], self.files())
        self.assertFalse(any("git rm" in step for step in verdict["cleanup"]["steps"]))

    def test_json_that_answers_another_request(self):
        for method, name, number in ("tools/call", "status", b"999"), ("initialize", "sessions", b"true"):
            self.proxy.answer = lambda seen: (
                200, {"Content-Type": "application/json", "Mcp-Session-Id": "made-up"},
                b'{"jsonrpc": "2.0", "id": %s, "result": {}}' % number) if seen["method"] == method else None
            self.assertFailed(self.check()[1], name, "wrong_answer", "not_mcp", "A")

    def test_other_tools_and_an_identity_nobody_proved(self):
        self.proxy.change = lambda seen, body: seen["method"] == "tools/list" and body["tools"].pop()
        self.assertFailed(self.check()[1], "tools", "wrong_answer", "other_tools", "A")
        self.proxy.change = lambda seen, body: seen["tool"] == "status" and body["server"].update(
            identity_trust="local", version=CANARY)
        self.assertFailed(self.check()[1], "status", "wrong_answer", "identity_not_proved", "A")
        self.proxy.change = lambda seen, body: seen["tool"] == "status" and body["server"].update(version=CANARY)
        code, verdict = self.check()
        self.assertEqual((code, self.phase(verdict, "status")["evidence"]["server_version"]), (0, "unrecognised"))


if __name__ == "__main__":
    if not os.access(BINARY, os.X_OK):
        sys.exit("no binary to test; build it: cargo build --manifest-path rattle/rust/Cargo.toml"
                 " --locked -p exograph")
    unittest.main()
