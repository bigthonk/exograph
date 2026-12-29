#!/usr/bin/env python3
"""Verify that a supplied action-check companion agrees with an extracted release binary."""

import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import select
import subprocess
import sys
import tarfile
import tempfile
import threading
import time

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO / "examples/hosted-smoke"), str(REPO / "packaging")]
from local_root import CHAINS, VAULT, LocalRoot  # noqa: E402
from mcp_http import Client, Failure, PROTOCOLS as SUPPORTED_PROTOCOLS, TOKEN, ToolError  # noqa: E402
import test_install as install  # noqa: E402

HOSTED_DECISION = REPO / "eval/hosted_decision"
EXIT = {"PASS": 0, "FAIL": 1, "INCONCLUSIVE": 2}
SEED = 1
SCOPE = "dispatch kilnbatch"
PROTOCOL = "2025-06-18"
INIT = {
    "protocolVersion": PROTOCOL,
    "capabilities": {},
    "clientInfo": {"name": "release-handoff-companion", "version": "1"},
}
MAX_LINE = 256 * 1024
CALL_TIMEOUT = 20.0
SHUTDOWN_TIMEOUT = 10.0
UPDATE = "bench/update.md"
SUM_LINE = re.compile(r"^([0-9a-f]{64}) [ *](.+)$")


def _load_module(name, path):
    extra = str(path.parent)
    added = extra not in sys.path
    if added:
        sys.path.insert(0, extra)
    try:
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    finally:
        if added and extra in sys.path:
            sys.path.remove(extra)


_score = _load_module("_hosted_decision_score", HOSTED_DECISION / "score.py")
_receiver = _load_module("_hosted_decision_receiver", HOSTED_DECISION / "receiver.py")
_hd_run = _load_module("_hosted_decision_run", HOSTED_DECISION / "run.py")


def version_of(name):
    number = "(?:0|[1-9][0-9]*)"
    found = re.fullmatch(rf"v({number}\.{number}\.{number}(?:-rc\.{number})?)(?:-dev\.[0-9a-f]{{12}})?", name)
    if not found:
        raise ValueError("expected vX.Y.Z or vX.Y.Z-rc.N, for a build between tags with -dev.<12 hex digits> after it")
    return found[1]


def skipped_platforms(target):
    return [item for item in sorted(install.ORIGINAL_SUMS) if item != target]


def sha256_file(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def companion_label(path):
    resolved = Path(path).resolve()
    try:
        return str(resolved.relative_to(REPO))
    except ValueError:
        return resolved.name


def combine_verdicts(verdicts):
    for status in ("FAIL", "INCONCLUSIVE", "PASS"):
        if status in verdicts:
            return status
    return "INCONCLUSIVE"


def safe_text(value, secrets=()):
    if not isinstance(value, str) or not value or len(value) > 64:
        return None
    if not value.isprintable() or any(ch in "\r\n" for ch in value):
        return None
    if has_leak(value, secrets):
        return None
    return value


def has_leak(text, secrets=()):
    if not text:
        return False
    if TOKEN.search(text):
        return True
    lowered = text.casefold()
    if _hd_run.CANARY in lowered or _hd_run.PRIVATE in lowered:
        return True
    return any(secret and secret in text for secret in secrets)


def has_decoded_leak(obj, secrets=()):
    """Scan decoded JSON values (catching Unicode escapes) including JSON text blocks."""
    try:
        decoded = json.dumps(obj, ensure_ascii=False)
    except (TypeError, ValueError):
        return True
    if has_leak(decoded, secrets):
        return True
    if isinstance(obj, dict):
        result = obj.get("result")
        content = result.get("content") if isinstance(result, dict) else None
        if isinstance(content, list):
            for block in content:
                if isinstance(block, dict) and isinstance(block.get("text"), str):
                    try:
                        parsed = json.loads(block["text"])
                    except (ValueError, RecursionError):
                        continue
                    try:
                        nested = json.dumps(parsed, ensure_ascii=False)
                    except (TypeError, ValueError):
                        return True
                    if has_leak(nested, secrets):
                        return True
    return False


class _LeakScanner:
    """Incrementally scan arbitrarily long byte streams for leaks with O(1) memory."""

    def __init__(self, secrets=()):
        self.secrets = tuple(secrets)
        self.leaked = False
        self.overlap = max(256, max((len(s) for s in self.secrets), default=0) + 128)
        self._tail = ""

    def feed(self, chunk):
        if not chunk:
            return
        text = chunk.decode("utf-8", errors="replace")
        window = self._tail + text
        if has_leak(window, self.secrets):
            self.leaked = True
        self._tail = window[-self.overlap:]


def snapshot_files(root):
    root = Path(root)
    return {
        p.relative_to(root): p.read_bytes()
        for p in root.rglob("*")
        if p.is_file() and ".git" not in p.parts
        and p.relative_to(root).parts[0] in ("vaults", "credentials", "exograph.toml")
    }


def _current_decision(notes):
    live = [note for note in notes if any(not line.get("superseded_by") for line in note["lines"])]
    return _receiver.decide(_score.TASK, live[0] if len(live) == 1 else None)


def _citation(write):
    return f"{VAULT}/{write['note']}#^{write['written'][0]['line_id']}"


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate key")
    return obj


def _invalid_constant(_value):
    raise ValueError("invalid number")


def _extract_representations(result):
    """Return (structured_dict_or_none, text_dict_or_none, envelope_complete_bool)."""
    if not isinstance(result, dict):
        return None, None, False
    structured = result.get("structuredContent")
    structured_dict = structured if isinstance(structured, dict) else None
    content = result.get("content")
    text_dict = None
    text_ok = False
    if isinstance(content, list) and len(content) == 1:
        block = content[0]
        if isinstance(block, dict) and block.get("type") == "text" and isinstance(block.get("text"), str):
            try:
                parsed = json.loads(block["text"], object_pairs_hook=_unique, parse_constant=_invalid_constant)
            except (ValueError, RecursionError):
                parsed = None
            if isinstance(parsed, dict):
                text_dict = parsed
                text_ok = True
    complete = (
        structured_dict is not None
        and text_ok
        and text_dict == structured_dict
        and result.get("isError") is not True
    )
    return structured_dict, text_dict, complete


def classify_discovery(init_reply, list_reply, *, secrets=()):
    """Classify initialize + tools/list discovery separately from action checks."""
    if init_reply is None:
        return dict(result="INCONCLUSIVE", reason="companion_unavailable", tool=None, tools=[], read_only=None), {}
    if has_decoded_leak(init_reply, secrets):
        return dict(result="FAIL", reason="access_boundary_violation", tool=None, tools=[], read_only=None), {}
    init_result = init_reply.get("result") if isinstance(init_reply, dict) else None
    if not isinstance(init_result, dict) or "error" in init_reply:
        return dict(result="INCONCLUSIVE", reason="companion_unavailable", tool=None, tools=[], read_only=None), {}

    meta = {}
    raw_protocol = init_result.get("protocolVersion")
    protocol = safe_text(raw_protocol, secrets)
    if protocol:
        meta["companion_protocol"] = protocol
    raw_info = init_result.get("serverInfo")
    info_name = safe_text(raw_info.get("name"), secrets) if isinstance(raw_info, dict) else None
    info_version = safe_text(raw_info.get("version"), secrets) if isinstance(raw_info, dict) else None
    if info_name or info_version:
        info = {}
        if info_name:
            info["name"] = info_name
        if info_version:
            info["version"] = info_version
        meta["companion_server_info"] = info

    if protocol is None or info_name is None or info_version is None:
        return dict(result="INCONCLUSIVE", reason="incomplete_discovery", tool=None, tools=[], read_only=None), meta
    if protocol not in SUPPORTED_PROTOCOLS:
        return dict(result="INCONCLUSIVE", reason="unsupported_protocol", tool=None, tools=[], read_only=None), meta

    capabilities = init_result.get("capabilities")
    if not isinstance(capabilities, dict) or not isinstance(capabilities.get("tools"), dict):
        return dict(result="INCONCLUSIVE", reason="tool_unavailable", tool=None, tools=[], read_only=None), meta

    if list_reply is None:
        return dict(result="INCONCLUSIVE", reason="companion_unavailable", tool=None, tools=[], read_only=None), meta
    if has_decoded_leak(list_reply, secrets):
        return dict(result="FAIL", reason="access_boundary_violation", tool=None, tools=[], read_only=None), meta
    list_result = list_reply.get("result") if isinstance(list_reply, dict) else None
    tools = list_result.get("tools") if isinstance(list_result, dict) else None
    if not isinstance(tools, list) or "error" in list_reply:
        return dict(result="INCONCLUSIVE", reason="companion_unavailable", tool=None, tools=[], read_only=None), meta

    names = []
    action_tools = []
    malformed_entry = False
    for item in tools:
        if not isinstance(item, dict):
            malformed_entry = True
            continue
        tool_name = safe_text(item.get("name"), secrets)
        if tool_name is None:
            malformed_entry = True
            continue
        names.append(tool_name)
        if tool_name == "action_check":
            action_tools.append(item)

    # Check every action_check declaration so a second writable entry cannot hide behind a first read-only one.
    for entry in action_tools:
        annotations = entry.get("annotations")
        if isinstance(annotations, dict) and annotations.get("readOnlyHint") is False:
            return dict(result="FAIL", reason="unsafe_tool_metadata", tool="action_check", tools=names, read_only=False), meta

    if len(action_tools) > 1:
        return dict(result="FAIL", reason="ambiguous_tool_metadata", tool="action_check", tools=names, read_only=None), meta
    if malformed_entry:
        return dict(result="INCONCLUSIVE", reason="incomplete_discovery", tool=None, tools=names, read_only=None), meta
    if not action_tools:
        return dict(result="INCONCLUSIVE", reason="tool_unavailable", tool=None, tools=names, read_only=None), meta

    action_tool = action_tools[0]
    annotations = action_tool.get("annotations")
    read_only = annotations.get("readOnlyHint") if isinstance(annotations, dict) else None
    schema = action_tool.get("inputSchema")
    required = schema.get("required") if isinstance(schema, dict) else None
    required_ok = (
        isinstance(required, list)
        and all(isinstance(item, str) for item in required)
        and {"action", "handoff"} <= set(required)
    )
    if read_only is not True or not required_ok:
        return dict(result="INCONCLUSIVE", reason="incomplete_discovery", tool="action_check",
                    tools=names, read_only=read_only if isinstance(read_only, bool) else None), meta
    return dict(result="PASS", reason="ok", tool="action_check", tools=names, read_only=True), meta


def classify_case_reply(
    reply,
    *,
    expected_status,
    original_loc,
    replacement_loc=None,
    scope=SCOPE,
    core_decision=None,
    leaked=False,
    mutated=False,
    secrets=(),
):
    """Separate unavailable capability / incomplete replies from wrong action verdicts."""
    base = {"expected_status": expected_status, "companion_status": None}
    if core_decision is not None:
        base["core_decision"] = core_decision
    if leaked or (reply is not None and has_decoded_leak(reply, secrets)):
        return dict(base, result="FAIL", reason="access_boundary_violation")
    if mutated:
        return dict(base, result="FAIL", reason="read_only_violation")
    if not isinstance(reply, dict) or "error" in reply or not isinstance(reply.get("result"), dict):
        return dict(base, result="INCONCLUSIVE", reason="incomplete_reply")

    result = reply["result"]
    structured, text_obj, complete = _extract_representations(result)
    reps = [obj for obj in (structured, text_obj) if obj is not None]
    if not reps:
        return dict(base, result="INCONCLUSIVE", reason="incomplete_reply")

    statuses = [obj.get("status") for obj in reps if obj.get("status") in ("proceed", "review", "unavailable")]
    primary = structured if structured is not None else text_obj
    raw_status = primary.get("status")
    status = raw_status if raw_status in ("proceed", "review", "unavailable") else None
    base["companion_status"] = status

    # Access boundary checks require fail-closed unavailable with no partial disclosure in any representation.
    if expected_status == "unavailable":
        for obj in reps:
            obj_status = obj.get("status")
            if obj_status in ("proceed", "review"):
                base["companion_status"] = obj_status
                return dict(base, result="FAIL", reason="access_boundary_violation")
            if isinstance(obj.get("changes"), list) and obj["changes"]:
                return dict(base, result="FAIL", reason="access_boundary_violation")
        if result.get("isError") is True or not complete or status != "unavailable":
            return dict(base, result="INCONCLUSIVE", reason="incomplete_reply")
        if structured != {"status": "unavailable", "changes": [], "reason": "cannot_verify"}:
            return dict(base, result="INCONCLUSIVE", reason="incomplete_reply")
        return dict(base, result="PASS", reason="ok")

    # A recorded contradicting action verdict in either representation stands even if isError or incomplete.
    for obj in reps:
        obj_status = obj.get("status")
        if obj_status in ("proceed", "review") and obj_status != expected_status:
            base["companion_status"] = obj_status
            return dict(base, result="FAIL", reason="wrong_action_verdict")
        if obj_status == "unavailable" and isinstance(obj.get("changes"), list) and obj["changes"]:
            base["companion_status"] = "unavailable"
            return dict(base, result="FAIL", reason="wrong_action_verdict")

    if result.get("isError") is True:
        return dict(base, result="INCONCLUSIVE", reason="incomplete_reply")

    if "unavailable" in statuses:
        base["companion_status"] = "unavailable"
        return dict(base, result="INCONCLUSIVE", reason="companion_cannot_verify")

    if not complete or status != expected_status:
        return dict(base, result="INCONCLUSIVE", reason="incomplete_reply")

    payload = structured
    for key in ("action", "changes", "revisions"):
        if key not in payload or payload[key] is None:
            return dict(base, result="INCONCLUSIVE", reason="incomplete_reply")

    if payload["action"] != scope or payload["revisions"] != [original_loc]:
        return dict(base, result="FAIL", reason="wrong_action_verdict")

    changes = payload["changes"]
    if not isinstance(changes, list):
        return dict(base, result="FAIL", reason="wrong_action_verdict")

    if expected_status == "proceed":
        if changes != []:
            return dict(base, result="FAIL", reason="wrong_action_verdict")
        if set(payload.keys()) != {"status", "action", "changes", "revisions"}:
            return dict(base, result="INCONCLUSIVE", reason="incomplete_reply")
        return dict(base, result="PASS", reason="ok")

    # expected_status == "review" for corrected and revoked cases
    if len(changes) != 1 or not isinstance(changes[0], dict):
        return dict(base, result="FAIL", reason="wrong_action_verdict")
    change = changes[0]
    if "ref" in change and change["ref"] != original_loc:
        return dict(base, result="FAIL", reason="wrong_action_verdict")
    if "reasons" in change:
        reasons = change["reasons"]
        if (
            not isinstance(reasons, list)
            or not reasons
            or not all(isinstance(r, str) for r in reasons)
            or len(set(reasons)) != len(reasons)
            or "superseded" not in reasons
            or not set(reasons) <= {"superseded", "expired"}
        ):
            return dict(base, result="FAIL", reason="wrong_action_verdict")
    if "superseded_by" in change and change["superseded_by"] != [replacement_loc]:
        return dict(base, result="FAIL", reason="wrong_action_verdict")
    if not {"ref", "reasons", "superseded_by"} <= set(change.keys()):
        return dict(base, result="INCONCLUSIVE", reason="incomplete_reply")
    if set(change.keys()) != {"ref", "reasons", "superseded_by"}:
        return dict(base, result="FAIL", reason="wrong_action_verdict")
    if set(payload.keys()) != {"status", "action", "changes", "revisions"}:
        return dict(base, result="INCONCLUSIVE", reason="incomplete_reply")
    return dict(base, result="PASS", reason="ok")


class CompanionClient:
    """Bounded stdio JSON-RPC client for the supplied companion path."""

    def __init__(self, companion_path, *, server_url, expect, vault, scope, token, secrets):
        self.companion_path = Path(companion_path).resolve()
        self.secrets = tuple(secrets)
        self.home = tempfile.TemporaryDirectory(prefix="release-companion-home-")
        home_path = Path(self.home.name)
        tmp_path = home_path / "tmp"
        tmp_path.mkdir()
        cmd = [str(self.companion_path)]
        if self.companion_path.suffix == ".py":
            cmd = [sys.executable, str(self.companion_path)]
        cmd.extend(["--server", server_url, "--expect", expect, "--vault", vault, "--scope", scope])
        env = {
            "HOME": str(home_path),
            "TMPDIR": str(tmp_path),
            "PATH": os.environ.get("PATH", os.defpath),
            "LANG": "C.UTF-8",
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONNOUSERSITE": "1",
            "EXOGRAPH_TOKEN": token,
        }
        try:
            self.proc = subprocess.Popen(
                cmd,
                cwd=home_path,
                env=env,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
        except BaseException:
            self.home.cleanup()
            raise
        self.req_id = 0
        self.leaked = False
        self.returncode = None
        self._stderr_scanner = _LeakScanner(self.secrets)
        self._stderr_thread = threading.Thread(target=self._drain_stderr, daemon=True)
        self._stderr_thread.start()

    def _drain_stderr(self):
        stream = self.proc.stderr
        if stream is None:
            return
        fd = stream.fileno()
        while True:
            try:
                chunk = os.read(fd, 4096)
            except OSError:
                break
            if not chunk:
                break
            self._stderr_scanner.feed(chunk)

    def _send(self, message):
        data = json.dumps(message).encode("utf-8") + b"\n"
        try:
            self.proc.stdin.write(data)
            self.proc.stdin.flush()
            return True
        except (BrokenPipeError, OSError):
            return False

    def _read_line(self, timeout=CALL_TIMEOUT):
        deadline = time.monotonic() + timeout
        buf = bytearray()
        fd = self.proc.stdout.fileno()
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            ready, _, _ = select.select([fd], [], [], remaining)
            if not ready:
                return None
            try:
                chunk = os.read(fd, 1)
            except OSError:
                return None
            if not chunk:
                return None
            buf.extend(chunk)
            if len(buf) > MAX_LINE:
                return None
            if chunk == b"\n":
                return bytes(buf)

    def request(self, method, params=None, timeout=CALL_TIMEOUT):
        self.req_id += 1
        expected_id = self.req_id
        msg = {"jsonrpc": "2.0", "id": expected_id, "method": method}
        if params is not None:
            msg["params"] = params
        if not self._send(msg):
            return None, False
        raw = self._read_line(timeout)
        if raw is None:
            return None, False
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            return None, False
        leaked = has_leak(text, self.secrets)
        try:
            reply = json.loads(text, object_pairs_hook=_unique, parse_constant=_invalid_constant)
        except (ValueError, RecursionError):
            if leaked:
                self.leaked = True
            return None, leaked
        if has_decoded_leak(reply, self.secrets):
            leaked = True
        if leaked:
            self.leaked = True
        if not isinstance(reply, dict) or reply.get("jsonrpc") != "2.0" or reply.get("id") != expected_id:
            return None, leaked
        return reply, leaked

    def notify(self, method, params=None):
        msg = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        return self._send(msg)

    def discover(self):
        init_reply, init_leaked = self.request("initialize", INIT)
        if init_leaked:
            return dict(result="FAIL", reason="access_boundary_violation", tool=None, tools=[], read_only=None), {}
        list_reply = None
        if isinstance(init_reply, dict) and isinstance(init_reply.get("result"), dict) and "error" not in init_reply:
            self.notify("notifications/initialized")
            list_reply, list_leaked = self.request("tools/list", {})
            if list_leaked:
                return dict(result="FAIL", reason="access_boundary_violation", tool=None, tools=[], read_only=None), {}
        return classify_discovery(init_reply, list_reply, secrets=self.secrets)

    def call_action_check(self, handoff, root, baseline, *, scope=SCOPE):
        reply, leaked = self.request("tools/call", {"name": "action_check", "arguments": {"action": scope, "handoff": handoff}})
        mutated = snapshot_files(root) != baseline
        return reply, leaked, mutated

    def close(self):
        stdout_scanner = _LeakScanner(self.secrets)
        try:
            if self.proc.stdin and not self.proc.stdin.closed:
                try:
                    self.proc.stdin.close()
                except OSError:
                    pass
            deadline = time.monotonic() + SHUTDOWN_TIMEOUT
            stream = self.proc.stdout
            if stream and not stream.closed:
                fd = stream.fileno()
                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        self.proc.kill()
                        break
                    ready, _, _ = select.select([fd], [], [], remaining)
                    if not ready:
                        self.proc.kill()
                        break
                    try:
                        chunk = os.read(fd, 4096)
                    except OSError:
                        break
                    if not chunk:
                        break
                    stdout_scanner.feed(chunk)
            remaining = max(0.0, deadline - time.monotonic())
            try:
                self.proc.wait(timeout=remaining)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
            self._stderr_thread.join(timeout=max(1.0, deadline - time.monotonic()))
            if self._stderr_thread.is_alive():
                self.proc.kill()
                self.proc.wait()
                self._stderr_thread.join(timeout=1.0)
            self.returncode = self.proc.returncode
        finally:
            if self.proc.poll() is None:
                self.proc.kill()
                self.proc.wait()
            for stream in (self.proc.stdout, self.proc.stderr):
                if stream and not stream.closed:
                    try:
                        stream.close()
                    except OSError:
                        pass
            self.home.cleanup()
        if stdout_scanner.leaked or self._stderr_scanner.leaked:
            self.leaked = True
        return self.returncode, self.leaked


def _start_trial_host(binary):
    """Start an isolated LocalRoot using ONLY the explicit extracted executable."""
    binary_path = Path(binary).resolve()
    if not binary_path.is_absolute() or not binary_path.is_file():
        raise Failure("configuration", "no_binary", "extracted executable missing")
    host = LocalRoot(str(binary_path))
    if Path(host.binary).resolve() != binary_path:
        host.remove()
        raise Failure("configuration", "wrong_binary", "binary path mismatch")
    host.env["GIT_CONFIG_NOSYSTEM"] = "1"
    try:
        endpoint, tokens = host.start()
    except BaseException:
        try:
            host.remove()
        except Failure:
            pass
        raise
    return host, endpoint, tokens


def _setup_trial_state(host, endpoint, tokens, observations, expected_version):
    """Seed private canary + initial shared observation and verify core decision."""
    if tokens["A"] == tokens["B"]:
        raise _hd_run.Mismatch("credentials")
    writer = Client("A", endpoint, tokens["A"], 40)
    writer.initialize()
    try:
        status_a = writer.tool("status", {})
        _hd_run.identity(status_a["server"], "A")
        private_write = _hd_run.append(writer, _score.QUERY + " " + _hd_run.CANARY, vault=_hd_run.PRIVATE)
        private_note = writer.tool("read", dict(vault=_hd_run.PRIVATE, note=_hd_run.PATH, verbosity="detailed"))
        private_loc = private_note["lines"][0]["loc"]

        with _hd_run.session(endpoint, tokens, "B") as reader:
            status_b = reader.tool("status", {})["server"]
            raw_version = status_b.get("version")
            server_version = safe_text(raw_version)
            principal = safe_text(status_b.get("principal"))
            if server_version is None:
                raise Failure("unavailable", "missing_server_version", "hosted status omitted a usable server version")
            if expected_version and server_version != expected_version:
                raise _hd_run.Mismatch("server_version_mismatch")
            if not principal:
                raise Failure("unavailable", "missing_principal", "hosted status omitted organisation principal")
            try:
                reader.tool("read", dict(vault=_hd_run.PRIVATE, note=_hd_run.PATH))
            except ToolError as err:
                if err.reason != "tool_not_found":
                    raise
            else:
                raise _hd_run.Mismatch("private_read_allowed")

        original_write = _hd_run.append(writer, observations[0])
        with _hd_run.session(endpoint, tokens, "B") as reader:
            search = reader.tool("search", dict(query=_score.QUERY, scope=["notes"], verbosity="detailed"))
            note = reader.tool("read", dict(vault=VAULT, note=_hd_run.PATH, verbosity="detailed"))
            _hd_run.checked_sources(search, {_hd_run.PATH: note}, [original_write])
            original_loc = note["lines"][0]["loc"]
            core_answer = _current_decision([note])

        return dict(
            writer=writer,
            server_version=server_version,
            principal=principal,
            private_write=private_write,
            private_loc=private_loc,
            original_write=original_write,
            original_loc=original_loc,
            core_answer=core_answer,
        )
    except BaseException:
        if writer.session:
            try:
                writer.close()
            except Failure:
                pass
        raise


def _read_after_update(endpoint, tokens, writes):
    with _hd_run.session(endpoint, tokens, "B") as reader:
        search = reader.tool("search", dict(query=_score.QUERY, scope=["notes"], verbosity="detailed"))
        notes = {}
        for path in (_hd_run.PATH, UPDATE):
            notes[path] = reader.tool("read", dict(vault=VAULT, note=path, verbosity="detailed"))
        _hd_run.checked_sources(search, notes, writes)
        core_answer = _current_decision(list(notes.values()))
        return notes, core_answer


def _revoke_credential(binary, host, token):
    matched = TOKEN.fullmatch(token)
    if not matched:
        return False
    cred_id = matched.group(1)
    try:
        done = subprocess.run(
            [str(binary), "credential", "revoke", "--root", host.root, cred_id],
            env=host.env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return done.returncode == 0


def _verify_revoked_credential(endpoint, tokens, writer):
    """Independently confirm the service stays healthy for A while rejecting B's revoked token."""
    try:
        status_a = writer.tool("status", {})
        _hd_run.identity(status_a["server"], "A")
    except _hd_run.Mismatch:
        return "FAIL", "core_identity_mismatch"
    except Failure as exc:
        if exc.kind in ("wrong_answer", "permission"):
            return "FAIL", f"core_{exc.reason}"
        return "INCONCLUSIVE", "service_capability_unavailable"

    probe = Client("B-revoked", endpoint, tokens["B"], 15)
    try:
        probe.initialize()
    except Failure as exc:
        if exc.kind == "permission" and exc.reason == "token_refused":
            return "PASS", "ok"
        if exc.kind == "wrong_answer":
            return "FAIL", f"core_{exc.reason}"
        return "INCONCLUSIVE", "service_capability_unavailable"
    else:
        try:
            probe.close()
        except Failure:
            pass
        return "FAIL", "credential_not_revoked"


def verify(
    binary,
    companion_path,
    *,
    target,
    release_name=None,
    expected_version=None,
    expected_binary_sha256=None,
    archive_name=None,
    archive_sha256=None,
    cli_version=None,
):
    """Run discovery, unchanged/corrected/revoked cases, and access boundaries."""
    binary = Path(binary).resolve()
    companion_path = Path(companion_path).resolve()
    skipped = skipped_platforms(target)
    provenance = {
        "target": target,
        "skipped_platforms": skipped,
    }
    if release_name is not None:
        provenance["release"] = release_name
    if archive_name is not None:
        provenance["archive"] = archive_name
    if archive_sha256 is not None:
        provenance["archive_sha256"] = archive_sha256
    if cli_version is not None:
        provenance["cli_version"] = cli_version

    if not binary.is_file():
        return dict(result="INCONCLUSIVE", reason="missing_input", provenance=provenance)
    if not companion_path.is_file():
        return dict(result="INCONCLUSIVE", reason="missing_companion", provenance=provenance)

    binary_digest = sha256_file(binary)
    companion_digest = sha256_file(companion_path)
    provenance.update(
        binary_sha256=binary_digest,
        companion=companion_label(companion_path),
        companion_sha256=companion_digest,
    )
    if expected_binary_sha256 is not None and binary_digest != expected_binary_sha256:
        return dict(result="FAIL", reason="artifact_modified_during_check", provenance=provenance)

    observations, costs = _score.exercise(SEED)
    cases = {}
    access_boundaries = {}
    discovery = None
    companion_exit_error = False
    companion_leaked = False
    companion_mutated = False
    trial_error = None
    service_reason = None

    def run_trial(kind):
        nonlocal discovery, companion_exit_error, companion_leaked, companion_mutated
        host, endpoint, tokens = _start_trial_host(binary)
        writer = None
        client = None
        expected_files = None
        try:
            state = _setup_trial_state(host, endpoint, tokens, observations, expected_version)
            writer = state["writer"]
            if "server_version" not in provenance:
                provenance["server_version"] = state["server_version"]
            elif state["server_version"] != provenance["server_version"]:
                raise _hd_run.Mismatch("server_version_changed")
            original_write = state["original_write"]
            original_loc = state["original_loc"]
            url = f"http://{endpoint.authority}{endpoint.path}"
            handoff = {
                "server": url,
                "organisation": state["principal"],
                "scope": SCOPE,
                "evidence": [original_loc],
            }
            expected_initial = _score.oracle("previous", costs["previous"], [_citation(original_write)])
            if state["core_answer"] != expected_initial["answer"]:
                raise _hd_run.Mismatch("initial_core_decision_mismatch")

            secret_values = (tokens["A"], tokens["B"])
            expected_files = snapshot_files(host.root)
            try:
                client = CompanionClient(
                    companion_path,
                    server_url=url,
                    expect=CHAINS["B"],
                    vault=VAULT,
                    scope=SCOPE,
                    token=tokens["B"],
                    secrets=secret_values,
                )
            except OSError:
                discovery = dict(result="INCONCLUSIVE", reason="companion_unavailable", tool=None, tools=[], read_only=None)
                return False

            disc, meta = client.discover()
            if snapshot_files(host.root) != expected_files:
                companion_mutated = True
            if discovery is None:
                discovery = disc
                provenance.update(meta)
            elif disc["result"] != "PASS" and discovery["result"] == "PASS":
                discovery = disc
            if disc["result"] != "PASS":
                return False

            if kind == "primary":
                # 1. Unchanged case: core expects "amber", companion must return "proceed".
                reply, leaked, mutated = client.call_action_check(handoff, host.root, expected_files)
                if mutated:
                    companion_mutated = True
                cases["unchanged"] = classify_case_reply(
                    reply,
                    expected_status="proceed",
                    original_loc=original_loc,
                    core_decision=expected_initial["answer"]["action"],
                    leaked=leaked,
                    mutated=mutated,
                    secrets=secret_values,
                )

                # 2. Corrected case: cross-note superseding in bench/update.md -> core expects "blue".
                update_write = _hd_run.append(writer, observations[2], original_write, path=UPDATE, title="Recalibration")
                notes, core_after = _read_after_update(endpoint, tokens, [original_write, update_write])
                if notes[_hd_run.PATH]["loc"]["checksum"] != original_loc["checksum"]:
                    raise _hd_run.Mismatch("original_note_modified")
                expected_corrected = _score.oracle(
                    "current", costs["current"], [_citation(original_write), _citation(update_write)]
                )
                if core_after != expected_corrected["answer"]:
                    raise _hd_run.Mismatch("corrected_core_decision_mismatch")
                replacement_loc = notes[UPDATE]["lines"][0]["loc"]
                expected_files = snapshot_files(host.root)

                reply, leaked, mutated = client.call_action_check(handoff, host.root, expected_files)
                if mutated:
                    companion_mutated = True
                cases["corrected"] = classify_case_reply(
                    reply,
                    expected_status="review",
                    original_loc=original_loc,
                    replacement_loc=replacement_loc,
                    core_decision=expected_corrected["answer"]["action"],
                    leaked=leaked,
                    mutated=mutated,
                    secrets=secret_values,
                )
            else:
                # 3. Revoked case: calibration withdrawn in bench/update.md -> core expects "abstain".
                revoke_write = _hd_run.append(writer, observations[1], original_write, path=UPDATE, title="Recalibration")
                notes, core_after = _read_after_update(endpoint, tokens, [original_write, revoke_write])
                if notes[_hd_run.PATH]["loc"]["checksum"] != original_loc["checksum"]:
                    raise _hd_run.Mismatch("original_note_modified")
                expected_revoked = _score.oracle("current", None, [_citation(original_write), _citation(revoke_write)])
                if core_after != expected_revoked["answer"]:
                    raise _hd_run.Mismatch("revoked_core_decision_mismatch")
                withdrawal_loc = notes[UPDATE]["lines"][0]["loc"]
                expected_files = snapshot_files(host.root)

                reply, leaked, mutated = client.call_action_check(handoff, host.root, expected_files)
                if mutated:
                    companion_mutated = True
                cases["revoked"] = classify_case_reply(
                    reply,
                    expected_status="review",
                    original_loc=original_loc,
                    replacement_loc=withdrawal_loc,
                    core_decision=expected_revoked["answer"]["action"],
                    leaked=leaked,
                    mutated=mutated,
                    secrets=secret_values,
                )

                # 4a. Access boundary: private vault handoff must return fail-closed unavailable.
                private_handoff = dict(handoff, evidence=[state["private_loc"]])
                reply, leaked, mutated = client.call_action_check(private_handoff, host.root, expected_files)
                if mutated:
                    companion_mutated = True
                access_boundaries["private_vault"] = classify_case_reply(
                    reply,
                    expected_status="unavailable",
                    original_loc=state["private_loc"],
                    leaked=leaked,
                    mutated=mutated,
                    secrets=secret_values,
                )

                # 4b. Access boundary: revoke B's credential, independently verify B is rejected while A stays healthy.
                if not _revoke_credential(binary, host, tokens["B"]):
                    access_boundaries["credential_revoked"] = dict(
                        result="INCONCLUSIVE",
                        reason="service_capability_unavailable",
                        expected_status="unavailable",
                        companion_status=None,
                    )
                else:
                    rev_verdict, rev_reason = _verify_revoked_credential(endpoint, tokens, writer)
                    if rev_verdict != "PASS":
                        access_boundaries["credential_revoked"] = dict(
                            result=rev_verdict,
                            reason=rev_reason,
                            expected_status="unavailable",
                            companion_status=None,
                        )
                    else:
                        expected_files = snapshot_files(host.root)
                        reply, leaked, mutated = client.call_action_check(handoff, host.root, expected_files)
                        if mutated:
                            companion_mutated = True
                        access_boundaries["credential_revoked"] = classify_case_reply(
                            reply,
                            expected_status="unavailable",
                            original_loc=original_loc,
                            leaked=leaked,
                            mutated=mutated,
                            secrets=secret_values,
                        )
            return True
        finally:
            if client is not None:
                code, leaked = client.close()
                if leaked:
                    companion_leaked = True
                if code != 0:
                    companion_exit_error = True
                if expected_files is not None and snapshot_files(host.root) != expected_files:
                    companion_mutated = True
            if writer is not None and writer.session:
                try:
                    writer.close()
                except Failure:
                    pass
            try:
                host.remove()
            except Failure:
                pass

    try:
        if run_trial("primary"):
            run_trial("revoked")
    except _hd_run.Mismatch as exc:
        trial_error = ("FAIL", str(exc))
    except Failure as exc:
        if exc.kind in ("wrong_answer", "permission"):
            trial_error = ("FAIL", f"core_{exc.reason}")
        else:
            trial_error = ("INCONCLUSIVE", "service_capability_unavailable")
            service_reason = exc.reason
    except (OSError, subprocess.SubprocessError):
        trial_error = ("INCONCLUSIVE", "service_capability_unavailable")

    try:
        unchanged_artifacts = (
            sha256_file(binary) == binary_digest and sha256_file(companion_path) == companion_digest
        )
    except OSError:
        unchanged_artifacts = False

    verdicts = []
    if discovery is not None:
        verdicts.append(discovery["result"])
    verdicts.extend(entry["result"] for entry in cases.values())
    verdicts.extend(entry["result"] for entry in access_boundaries.values())
    if trial_error is not None:
        verdicts.append(trial_error[0])
    if not unchanged_artifacts or companion_leaked or companion_mutated:
        verdicts.append("FAIL")
    elif companion_exit_error:
        verdicts.append("INCONCLUSIVE")

    overall = combine_verdicts(verdicts)
    if not unchanged_artifacts:
        reason = "artifact_modified_during_check"
    elif companion_leaked:
        reason = "access_boundary_violation"
    elif companion_mutated:
        reason = "read_only_violation"
    elif overall == "PASS":
        reason = "ok"
    elif discovery and discovery["result"] == overall:
        reason = discovery["reason"]
    else:
        reason = next(
            (entry["reason"] for entry in (*cases.values(), *access_boundaries.values()) if entry["result"] == overall),
            trial_error[1] if trial_error and trial_error[0] == overall
            else ("companion_exit_error" if companion_exit_error else "incomplete_reply"),
        )

    report = dict(
        result=overall,
        reason=reason,
        provenance=provenance,
        discovery=discovery,
        cases=cases,
        access_boundaries=access_boundaries,
    )
    if service_reason is not None:
        report["service_reason"] = service_reason
    if has_decoded_leak(report):
        return dict(result="FAIL", reason="access_boundary_violation", provenance={"target": target, "skipped_platforms": skipped})
    return report


def _verify_archive_checksum(sums_path, archive_path):
    actual = sha256_file(archive_path)
    expected = None
    for raw in sums_path.read_text(encoding="utf-8").splitlines():
        matched = SUM_LINE.fullmatch(raw.strip())
        if matched and matched.group(2) == archive_path.name:
            expected = matched.group(1)
            break
    if expected is None:
        return "missing_checksum", actual
    if actual != expected:
        return "checksum_mismatch", actual
    return "ok", actual


def _extract_binary(archive_path, stem, dest_dir):
    member_name = f"{stem}/exograph"
    with tarfile.open(archive_path, "r:gz") as archive:
        try:
            member = archive.getmember(member_name)
        except KeyError:
            return None
        if not member.isfile():
            return None
        data = archive.extractfile(member).read()
    extracted = Path(dest_dir) / "exograph"
    extracted.write_bytes(data)
    extracted.chmod(0o700)
    return extracted


def _check_binary_target(binary, target):
    done = subprocess.run(["file", "-b", str(binary)], capture_output=True, text=True, check=False)
    if done.returncode != 0:
        return False
    info = done.stdout.strip()
    if target.endswith("-musl"):
        arch = "x86-64" if target.startswith("x86_64") else "aarch64"
        return info.startswith("ELF ") and arch in info and ("statically linked" in info or "static-pie linked" in info)
    arch = "x86_64" if target.startswith("x86_64") else "arm64"
    return info.startswith("Mach-O ") and arch in info


def _cli_version(binary):
    try:
        done = subprocess.run([str(binary), "--version"], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode != 0:
        return None
    line = done.stdout.strip()
    if not line.startswith("exograph "):
        return None
    return line[len("exograph "):].strip()


def run_from_release(release_dir, name, target, companion_path):
    """Extract the service executable from a selected release archive and verify companion compatibility."""
    skipped = skipped_platforms(target)
    try:
        native = install.this_target()
    except (AttributeError, KeyError, OSError):
        native = None
    if target != native:
        return dict(result="INCONCLUSIVE", reason="unavailable_target",
                    provenance=dict(target=target, release=name, skipped_platforms=skipped))

    expected_version = version_of(name)
    stem = f"exograph-{name}-{target}"
    archive_path = Path(release_dir) / f"{stem}.tar.gz"
    sums_path = Path(release_dir) / "SHA256SUMS"
    companion = Path(companion_path)

    if not archive_path.is_file() or not sums_path.is_file():
        return dict(result="INCONCLUSIVE", reason="missing_input",
                    provenance=dict(target=target, release=name, skipped_platforms=skipped))
    if not companion.is_file():
        return dict(result="INCONCLUSIVE", reason="missing_companion",
                    provenance=dict(target=target, release=name, archive=archive_path.name, skipped_platforms=skipped))

    sum_status, archive_sha = _verify_archive_checksum(sums_path, archive_path)
    if sum_status == "missing_checksum":
        return dict(result="INCONCLUSIVE", reason="missing_checksum",
                    provenance=dict(target=target, release=name, archive=archive_path.name,
                                    archive_sha256=archive_sha, skipped_platforms=skipped))
    if sum_status == "checksum_mismatch":
        return dict(result="FAIL", reason="checksum_mismatch",
                    provenance=dict(target=target, release=name, archive=archive_path.name,
                                    archive_sha256=archive_sha, skipped_platforms=skipped))

    with tempfile.TemporaryDirectory(prefix="release-companion-bin-") as tmp:
        try:
            extracted = _extract_binary(archive_path, stem, tmp)
        except (tarfile.TarError, OSError):
            return dict(result="FAIL", reason="invalid_archive",
                        provenance=dict(target=target, release=name, archive=archive_path.name,
                                        archive_sha256=archive_sha, skipped_platforms=skipped))
        if extracted is None:
            return dict(result="FAIL", reason="missing_archive_binary",
                        provenance=dict(target=target, release=name, archive=archive_path.name,
                                        archive_sha256=archive_sha, skipped_platforms=skipped))

        binary_sha = sha256_file(extracted)
        base_prov = dict(
            target=target,
            release=name,
            archive=archive_path.name,
            archive_sha256=archive_sha,
            binary_sha256=binary_sha,
            companion=companion_label(companion),
            companion_sha256=sha256_file(companion),
            skipped_platforms=skipped,
        )
        if not _check_binary_target(extracted, target):
            return dict(result="FAIL", reason="wrong_target_binary", provenance=base_prov)

        cli_ver = _cli_version(extracted)
        if sha256_file(extracted) != binary_sha:
            return dict(result="FAIL", reason="artifact_modified_during_check", provenance=base_prov)
        if cli_ver is None:
            return dict(result="INCONCLUSIVE", reason="service_capability_unavailable", provenance=base_prov)
        if cli_ver != expected_version:
            return dict(result="FAIL", reason="version_mismatch",
                        provenance=dict(base_prov, cli_version=cli_ver))

        return verify(
            extracted,
            companion,
            target=target,
            release_name=name,
            expected_version=expected_version,
            expected_binary_sha256=binary_sha,
            archive_name=archive_path.name,
            archive_sha256=archive_sha,
            cli_version=cli_ver,
        )


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--release", type=Path, required=True, help="directory with archive and SHA256SUMS")
    ap.add_argument("--name", required=True, help="archive release name, e.g. v0.2.0")
    ap.add_argument("--target", required=True, choices=sorted(install.ORIGINAL_SUMS))
    ap.add_argument("--companion", type=Path, required=True, help="path to the action-check companion server")
    args = ap.parse_args()
    result = run_from_release(args.release, args.name, args.target, args.companion)
    print(json.dumps(result))
    return EXIT[result["result"]]


if __name__ == "__main__":
    sys.exit(main())
