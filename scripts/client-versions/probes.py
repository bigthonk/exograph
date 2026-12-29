#!/usr/bin/env python3
"""Authorized read-only live probes (HTTP MCP, UI API, single-PID, live status capture).

Never scans ports, never scans the process table, never kills processes, never sends
credentials over non-loopback plaintext HTTP or URL queries/userinfo, and validates all
untrusted server fields against strict allowlists.
"""

from __future__ import annotations

import hashlib
import http.client
import ipaddress
import json
import os
import pathlib
import shlex
import socket
import ssl
import subprocess
import sys
import time
from typing import Any
from urllib.parse import urlsplit

import configs

MCP_PROTOCOL_VERSION = "2025-11-25"
ALLOWED_ROLES = frozenset({"indexer", "reader"})
ALLOWED_TRUST = frozenset({"local", "credential"})
ALLOWED_UI_MODES = frozenset({"local", "hosted"})


def _is_loopback_host(hostname: str) -> bool:
    lower = hostname.strip().lower()
    if lower == "localhost":
        return True
    try:
        return ipaddress.ip_address(lower).is_loopback
    except ValueError:
        return False


def _validate_endpoint_url(
    url: str, *, has_token: bool
) -> tuple[tuple[str, str, int, str] | None, str | None, str | None]:
    """Validate URL scheme, host, port and transport safety.

    Rejects URL userinfo (`user:pass@`) and query parameters (`?...`) outright so embedded
    credentials are never forwarded over the wire.
    """
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return None, "invalid_url", "invalid URL or out-of-range port"

    scheme = parts.scheme.lower()
    if scheme not in ("http", "https") or not parts.hostname:
        return None, "invalid_url", "URL must use http or https with a host name"
    if port is not None and not (1 <= port <= 65535):
        return None, "invalid_url", "URL port out of range"
    if "@" in parts.netloc or parts.query:
        return (
            None,
            "insecure_transport",
            "refused to probe URL containing userinfo or query parameters; pass bearer tokens via --*-token-env or --*-token-file",
        )
    effective_port = port or (443 if scheme == "https" else 80)

    if has_token and scheme == "http" and not _is_loopback_host(parts.hostname):
        return (
            None,
            "insecure_transport",
            "refused to send bearer credential over non-loopback plaintext HTTP (use https://)",
        )
    return (scheme, parts.hostname, effective_port, parts.path), None, None


def _compute_remote_status_fingerprint(
    clean_url: str, status_body: dict[str, Any] | None
) -> str | None:
    """Compute an opaque endpoint/status fingerprint (cannot uniquely identify a local root path)."""
    if not isinstance(status_body, dict):
        return None
    server = status_body.get("server")
    if not isinstance(server, dict):
        return None
    principal = str(server.get("principal") or "")
    schema = str(server.get("schema") if type(server.get("schema")) is int else "")
    seed = f"exograph-remote-status-v1:{clean_url}|{principal}|{schema}"
    digest = hashlib.sha256(seed.encode("utf-8")).hexdigest()[:16]
    return f"remote-status:{digest}"


def _open_connection(
    scheme: str,
    host: str,
    port: int,
    *,
    timeout: float,
    ca_file: str | None,
) -> http.client.HTTPConnection:
    if scheme == "https":
        context = ssl.create_default_context(cafile=ca_file)
        return http.client.HTTPSConnection(host, port=port, timeout=timeout, context=context)
    return http.client.HTTPConnection(host, port=port, timeout=timeout)


BIND_WAIT_SECONDS = 0.5
BIND_POLL_SECONDS = 0.005


def _normalize_sockaddr(addr: Any) -> tuple[str, int] | None:
    """`(ip, port)` of a socket address, with IPv4-mapped IPv6 written as IPv4."""
    if not isinstance(addr, tuple) or len(addr) < 2:
        return None
    try:
        ip = ipaddress.ip_address(str(addr[0]).split("%", 1)[0])
        port = int(addr[1])
    except ValueError:
        return None
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return (str(ip), port)


class _ProbeChannel:
    """Carries every request of one probe and records the TCP connection of each answer.

    A URL names an address, not a responder. Two listeners can share an address
    (`SO_REUSEPORT`, an inherited socket), and a listener can be replaced between two requests.
    So the requests of a probe share one connection for as long as the server keeps it open,
    each further connection is recorded with its own peer, and for every explicit PID in
    `bind_pids` the channel looks in that one process for the server end of the connection (the
    same address pair, an established socket among the process's own descriptors). Only that
    binds an answer to a process. A listener on the address only suggests one.
    """

    def __init__(
        self,
        scheme: str,
        host: str,
        port: int,
        *,
        timeout: float,
        ca_file: str | None,
        bind_pids: list[int] | None,
    ) -> None:
        self._target = (scheme, host, port)
        self._timeout = timeout
        self._ca_file = ca_file
        self._bind_pids = [p for p in dict.fromkeys(bind_pids or []) if p > 0]
        self._conn: http.client.HTTPConnection | None = None
        self._record: dict[str, Any] | None = None
        self._records: list[dict[str, Any]] = []

    def _connect(self) -> None:
        scheme, host, port = self._target
        conn = _open_connection(scheme, host, port, timeout=self._timeout, ca_file=self._ca_file)
        conn.connect()
        record: dict[str, Any] = {"peer": None, "local": None, "holders": {}, "evidence": False}
        if conn.sock is not None:
            try:
                record["peer"] = _normalize_sockaddr(conn.sock.getpeername())
                record["local"] = _normalize_sockaddr(conn.sock.getsockname())
            except OSError:
                pass
        self._conn = conn
        self._record = record
        self._records.append(record)
        self._observe_holders(wait=True)

    def _observe_holders(self, *, wait: bool) -> None:
        record = self._record
        if record is None or not self._bind_pids:
            return
        if record["peer"] is None or record["local"] is None:
            return
        deadline = time.monotonic() + (min(self._timeout, BIND_WAIT_SECONDS) if wait else 0.0)
        while True:
            pending = [p for p in self._bind_pids if p not in record["holders"]]
            for pid in pending:
                ticks = _pid_holds_connection(pid, server=record["peer"], client=record["local"])
                if ticks is not None:
                    record["holders"][pid] = ticks
            if len(record["holders"]) == len(self._bind_pids) or time.monotonic() >= deadline:
                return
            time.sleep(BIND_POLL_SECONDS)

    def _drop(self) -> None:
        if self._conn is not None:
            try:
                self._conn.close()
            except OSError:
                pass
        self._conn = None
        self._record = None

    def close(self) -> None:
        self._drop()

    def request(
        self,
        method: str,
        path: str,
        *,
        headers: dict[str, str],
        body: bytes | None = None,
        limit: int,
        evidence: bool = True,
    ) -> tuple[int, dict[str, str], bytes]:
        """Send one request. `evidence` says whether the answer feeds the report."""
        while True:
            reused = self._conn is not None
            if not reused:
                self._connect()
            conn = self._conn
            record = self._record
            assert conn is not None and record is not None
            try:
                conn.request(method, path, body=body, headers=headers)
                resp = conn.getresponse()
            except (http.client.RemoteDisconnected, BrokenPipeError, ConnectionResetError):
                self._drop()
                if reused:
                    # The server closed a connection it had kept open. The retry runs on a new
                    # connection, which is recorded and bound on its own.
                    continue
                raise
            except BaseException:
                self._drop()
                raise
            try:
                raw = resp.read(limit)
                status = resp.status
                resp_headers = {k.lower(): v for k, v in resp.getheaders()}
                reusable = resp.isclosed() and not resp.will_close
            except BaseException:
                self._drop()
                raise
            if evidence:
                record["evidence"] = True
            # A slow server may accept only when it reads the request. While the connection
            # is still open after the answer, look once more.
            self._observe_holders(wait=False)
            if not reusable:
                self._drop()
            return status, resp_headers, raw

    def summary(self) -> dict[str, Any]:
        """What the answers of this probe were bound to (keys with `_` stay out of reports)."""
        evidence = [r for r in self._records if r["evidence"]]
        peers: list[tuple[str, int]] = []
        for record in evidence:
            if record["peer"] is not None and record["peer"] not in peers:
                peers.append(record["peer"])
        bound: dict[int, int] = {}
        for pid in self._bind_pids:
            ticks = {record["holders"].get(pid) for record in evidence}
            if evidence and len(ticks) == 1 and None not in ticks:
                bound[pid] = next(iter(ticks))
        out: dict[str, Any] = {
            "connected_peer_ip": peers[0][0] if peers else None,
            "connected_peer_port": peers[0][1] if peers else None,
            "evidence_connections": len(evidence),
            "evidence_peers": [f"{ip}:{port}" for ip, port in peers],
            "connection_bound_pids": sorted(bound),
            "_evidence_peers_raw": peers,
            "_bound_pid_ticks": bound,
        }
        return out


def _classify_transport_error(exc: Exception) -> tuple[str, str]:
    if isinstance(exc, ssl.SSLError):
        return ("tls_error", f"TLS handshake failed: {type(exc).__name__}")
    if isinstance(exc, socket.timeout) or isinstance(exc, TimeoutError):
        return ("timeout", "request timed out")
    if isinstance(exc, ConnectionRefusedError):
        return ("connection_refused", "connection refused")
    if isinstance(exc, socket.gaierror):
        return ("dns_error", "host name could not be resolved")
    if isinstance(exc, OSError):
        return ("network_error", exc.strerror or type(exc).__name__)
    if isinstance(exc, http.client.HTTPException):
        return ("http_error", type(exc).__name__)
    return ("probe_error", type(exc).__name__)


def _parse_jsonrpc_for_id(
    content_type: str, raw_body: bytes, expected_id: int
) -> tuple[dict[str, Any] | None, str | None]:
    """Extract the single JSON-RPC 2.0 response matching `expected_id` from SSE or JSON."""
    text = raw_body.decode("utf-8", errors="replace").strip()
    if not text:
        return None, "empty response body"

    objects: list[dict[str, Any]] = []
    media = content_type.split(";", 1)[0].strip().lower()
    if media == "text/event-stream" or text.startswith("data:") or "\ndata:" in text:
        data_lines: list[str] = []
        for line in text.splitlines():
            if line.startswith("data:"):
                data_lines.append(line[5:].lstrip())
            elif line.strip() == "" and data_lines:
                payload = "\n".join(data_lines).strip()
                data_lines = []
                try:
                    parsed = json.loads(payload)
                    if isinstance(parsed, dict):
                        objects.append(parsed)
                except ValueError:
                    pass
        if data_lines:
            payload = "\n".join(data_lines).strip()
            try:
                parsed = json.loads(payload)
                if isinstance(parsed, dict):
                    objects.append(parsed)
            except ValueError:
                pass
    else:
        try:
            parsed = json.loads(text)
            if isinstance(parsed, dict):
                objects.append(parsed)
        except ValueError:
            return None, "response was not valid JSON"

    matching = [
        obj
        for obj in objects
        if obj.get("jsonrpc") == "2.0" and type(obj.get("id")) is int and obj["id"] == expected_id
    ]
    if not matching:
        return None, f"no JSON-RPC 2.0 response matching request id {expected_id}"
    if len(matching) > 1:
        return None, f"multiple conflicting JSON-RPC responses for request id {expected_id}"
    chosen = matching[0]
    if "result" in chosen and "error" in chosen:
        return None, "contradictory JSON-RPC response containing both result and error"
    return chosen, None


def _extract_status_from_mcp_result(
    rpc_msg: dict[str, Any] | None,
) -> tuple[dict[str, Any] | None, str | None]:
    """Extract Exograph `status` payload from a JSON-RPC tools/call response, rejecting errors
    and cross-checking structuredContent against JSON content[].text when both exist."""
    if not isinstance(rpc_msg, dict):
        return None, "status response was not valid JSON-RPC"
    has_error = "error" in rpc_msg and rpc_msg["error"] is not None
    has_result = "result" in rpc_msg and rpc_msg["result"] is not None
    if has_error and has_result:
        return None, "contradictory JSON-RPC response containing both result and error"
    if has_error:
        err_val = rpc_msg["error"]
        if isinstance(err_val, dict) and type(err_val.get("code")) is int:
            return None, f"status RPC returned error code {err_val['code']}"
        return None, "status RPC returned non-integer or malformed error"
    result = rpc_msg.get("result")
    if not isinstance(result, dict):
        return None, "status response missing result object"
    if result.get("isError") is True:
        return None, "status tool call returned isError=true"

    structured = result.get("structuredContent")
    structured_body = (
        structured if (isinstance(structured, dict) and isinstance(structured.get("server"), dict)) else None
    )
    # Every text item that holds a status object is evidence. A client shows any of them, so
    # a later item that reports another version must not be skipped after the first one.
    text_body: dict[str, Any] | None = None
    content = result.get("content")
    if isinstance(content, list):
        for item in content:
            if isinstance(item, dict) and isinstance(item.get("text"), str):
                try:
                    parsed = json.loads(item["text"])
                except ValueError:
                    continue
                if isinstance(parsed, dict) and isinstance(parsed.get("server"), dict):
                    if text_body is not None and parsed != text_body:
                        return None, "contradictory text content items in MCP status tool result"
                    text_body = parsed

    if structured_body is not None and text_body is not None:
        if structured_body != text_body:
            return None, "contradictory structuredContent and text content in MCP status tool result"
        return structured_body, None
    if structured_body is not None:
        return structured_body, None
    if text_body is not None:
        return text_body, None
    return None, "status tool call did not return an Exograph status server object"


def _extract_safe_status_fields(
    status_body: dict[str, Any] | None, *, require_essential: bool = True
) -> tuple[dict[str, Any], list[str]]:
    """Validate and extract strictly allowlisted fields from an Exograph `status` body.

    Exograph's `status.rs` always constructs `server.version`, `server.schema`, `server.role`,
    and `server.principal`. When `require_essential` is True, missing/invalid essential fields
    produce warnings that prevent verification.
    """
    if not isinstance(status_body, dict):
        return {}, ["status payload is not an object"]
    server = status_body.get("server")
    totals = status_body.get("totals")
    out: dict[str, Any] = {}
    warnings: list[str] = []

    if not isinstance(server, dict):
        return {}, ["status payload missing server object"]

    if "version" in server:
        ver = configs.validate_version_field(server.get("version"))
        if ver is not None:
            out["status_version"] = ver
        else:
            warnings.append("invalid or unexpected server.version field rejected")
    elif require_essential:
        warnings.append("status server.version is missing")

    role = server.get("role")
    if isinstance(role, str) and role in ALLOWED_ROLES:
        out["role"] = role
    elif require_essential:
        warnings.append("status server.role is missing or invalid")

    if type(server.get("schema")) is int:
        out["index_schema"] = server["schema"]
    elif require_essential:
        warnings.append("status server.schema is missing or invalid")

    principal = server.get("principal")
    if isinstance(principal, str) and principal.strip():
        out["has_principal"] = True
        out["_raw_principal"] = principal.strip()
    elif require_essential:
        warnings.append("status server.principal is missing")

    trust = server.get("identity_trust")
    if isinstance(trust, str) and trust in ALLOWED_TRUST:
        out["identity_trust"] = trust

    if "chain" in server:
        chain = configs.validate_chain_field(server.get("chain"))
        if chain is not None:
            digest = hashlib.sha256(
                ("exograph-chain-v1:" + " > ".join(chain)).encode("utf-8")
            ).hexdigest()[:16]
            out["chain_digest"] = f"chain:{digest}"
            out["_raw_chain"] = chain
        else:
            warnings.append("invalid or unexpected server.chain field rejected")

    # Detect live config error and truncated status responses without echoing raw error text
    if server.get("config_error"):
        out["has_config_error"] = True
    if status_body.get("cut") or server.get("cut"):
        out["partial_answer"] = True

    if isinstance(totals, dict):
        if type(totals.get("repos")) is int:
            out["repos"] = totals["repos"]
        if type(totals.get("behind")) is int:
            out["behind"] = totals["behind"]
    return out, warnings


def re_protocol_ok(text: str) -> bool:
    return bool(text) and len(text) <= 32 and all(ch.isdigit() or ch == "-" for ch in text)


def probe_http_mcp(
    url: str,
    *,
    token: str | None = None,
    host_header: str | None = None,
    ca_file: str | None = None,
    timeout: float = 5.0,
    bind_pids: list[int] | None = None,
) -> dict[str, Any]:
    """Perform a read-only authorized Streamable HTTP MCP probe (initialize + status + DELETE).

    `bind_pids` are explicit PIDs the operator named for this endpoint. The result says which
    of them held the server end of every connection an answer arrived on.
    """
    clean_url, url_redacted = configs.sanitize_url(url)
    result: dict[str, Any] = {
        "url": clean_url,
        "url_host_is_loopback": False,
        "url_port": None,
        "connected_peer_ip": None,
        "connected_peer_port": None,
        "evidence_connections": 0,
        "evidence_peers": [],
        "connection_bound_pids": [],
        "url_had_redacted_parts": url_redacted,
        "probe_state": "inaccessible",
        "http_status": None,
        "error_code": None,
        "error": None,
        "status_probe_ok": False,
        "status_error": None,
        "server_name": None,
        "observed_live_version": None,
        "protocol_version": None,
        "status_info": {},
        "field_warnings": [],
        "remote_status_fingerprint": None,
    }

    parsed_url, err_code, err_msg = _validate_endpoint_url(url, has_token=bool(token))
    if parsed_url is None:
        result["error_code"] = err_code
        result["error"] = err_msg
        return result

    scheme, host, port, raw_path = parsed_url
    result["url_host_is_loopback"] = _is_loopback_host(host)
    result["url_port"] = port
    path = raw_path or "/mcp"

    base_headers: dict[str, str] = {
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
    }
    if host_header:
        base_headers["Host"] = host_header
    if token:
        base_headers["Authorization"] = f"Bearer {token}"

    session_id: str | None = None
    negotiated_protocol: str = MCP_PROTOCOL_VERSION

    channel = _ProbeChannel(
        scheme, host, port, timeout=timeout, ca_file=ca_file, bind_pids=bind_pids
    )

    def do_request(
        method: str,
        extra_headers: dict[str, str] | None = None,
        body_obj: dict[str, Any] | None = None,
        evidence: bool = True,
    ) -> tuple[int, dict[str, str], bytes]:
        headers = dict(base_headers)
        if extra_headers:
            headers.update(extra_headers)
        payload = json.dumps(body_obj).encode("utf-8") if body_obj is not None else b""
        if body_obj is None:
            headers.pop("Content-Type", None)
        return channel.request(
            method,
            path,
            headers=headers,
            body=payload if body_obj is not None else None,
            limit=2 * 1024 * 1024,
            evidence=evidence,
        )

    try:
        # 1. MCP initialize handshake (id=1)
        init_versions = (MCP_PROTOCOL_VERSION, "2025-03-26")
        status_code = 0
        resp_headers: dict[str, str] = {}
        raw = b""
        msg: dict[str, Any] | None = None
        parse_err: str | None = None
        for proto_ver in init_versions:
            init_req = {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": proto_ver,
                    "capabilities": {},
                    "clientInfo": {"name": "exograph-client-versions", "version": "1.0"},
                },
            }
            status_code, resp_headers, raw = do_request(
                "POST",
                extra_headers={"MCP-Protocol-Version": proto_ver},
                body_obj=init_req,
            )
            if status_code == 400 and proto_ver != init_versions[-1]:
                continue
            if 200 <= status_code < 300:
                msg, parse_err = _parse_jsonrpc_for_id(
                    resp_headers.get("content-type", ""), raw, expected_id=1
                )
                err_obj = msg.get("error") if isinstance(msg, dict) else None
                if (
                    isinstance(err_obj, dict)
                    and err_obj.get("code") == -32022
                    and proto_ver != init_versions[-1]
                ):
                    msg = None
                    parse_err = None
                    continue
            break

        result["http_status"] = status_code
        if status_code in (401, 403):
            result["probe_state"] = "unauthorized"
            result["error_code"] = f"http_{status_code}"
            result["error"] = (
                "authorization required or refused"
                if status_code == 401
                else "request refused (check Host header, Origin, or credential scope)"
            )
            return result
        if 300 <= status_code < 400:
            result["error_code"] = f"http_{status_code}"
            result["error"] = (
                f"server returned HTTP {status_code} redirect (redirects are not followed to protect credentials)"
            )
            return result
        if status_code < 200 or status_code >= 300:
            result["error_code"] = f"http_{status_code}"
            result["error"] = f"server returned HTTP {status_code}"
            return result

        session_id = resp_headers.get("mcp-session-id")
        if msg is None or not isinstance(msg.get("result"), dict):
            result["error_code"] = "invalid_mcp_response"
            result["error"] = parse_err or "response did not contain a valid MCP initialize result"
            return result

        init_result = msg["result"]
        server_info = init_result.get("serverInfo")
        if isinstance(server_info, dict):
            sname = configs.validate_server_name_field(server_info.get("name"))
            if sname is not None:
                result["server_name"] = sname
            else:
                result["field_warnings"].append("unexpected or invalid serverInfo.name rejected")
            sver = configs.validate_version_field(server_info.get("version"))
            if sver is not None:
                result["observed_live_version"] = sver
            else:
                result["field_warnings"].append("invalid or missing serverInfo.version rejected")
        else:
            result["field_warnings"].append("initialize result missing serverInfo")

        if isinstance(init_result.get("protocolVersion"), str) and re_protocol_ok(
            init_result["protocolVersion"]
        ):
            negotiated_protocol = init_result["protocolVersion"]
            result["protocol_version"] = negotiated_protocol

        # 2. notifications/initialized — surface auth/protocol failures instead of silently ignoring
        session_headers = {"MCP-Protocol-Version": negotiated_protocol}
        if session_id:
            session_headers["Mcp-Session-Id"] = session_id
        notif_status, _, _ = do_request(
            "POST",
            extra_headers=session_headers,
            body_obj={"jsonrpc": "2.0", "method": "notifications/initialized"},
        )
        if notif_status in (401, 403):
            result["probe_state"] = "unauthorized"
            result["error_code"] = f"initialized_http_{notif_status}"
            result["status_error"] = f"notifications/initialized refused with HTTP {notif_status}"
            result["error"] = result["status_error"]
            return result
        if notif_status < 200 or notif_status >= 300:
            result["probe_state"] = "partial_error"
            result["error_code"] = f"initialized_http_{notif_status}"
            result["status_error"] = f"notifications/initialized returned HTTP {notif_status}"
            result["error"] = result["status_error"]
            return result

        # 3. Read-only `status` tool call (id=2) — MUST correlate to id=2 and return essential fields
        call_status, call_headers, call_raw = do_request(
            "POST",
            extra_headers=session_headers,
            body_obj={
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": "status", "arguments": {}},
            },
        )
        if call_status in (401, 403):
            result["probe_state"] = "unauthorized"
            result["error_code"] = f"status_http_{call_status}"
            result["status_error"] = f"status tool call refused with HTTP {call_status}"
            result["error"] = result["status_error"]
            return result
        if call_status < 200 or call_status >= 300:
            result["probe_state"] = "partial_error"
            result["error_code"] = f"status_http_{call_status}"
            result["status_error"] = f"status tool call returned HTTP {call_status}"
            result["error"] = result["status_error"]
            return result

        call_msg, call_parse_err = _parse_jsonrpc_for_id(
            call_headers.get("content-type", ""), call_raw, expected_id=2
        )
        if call_msg is None:
            result["probe_state"] = "partial_error"
            result["error_code"] = "invalid_status_response"
            result["status_error"] = call_parse_err or "status response correlation failed"
            result["error"] = result["status_error"]
            return result

        status_body, status_err = _extract_status_from_mcp_result(call_msg)
        if status_body is None:
            result["probe_state"] = "partial_error"
            result["error_code"] = "invalid_status_response"
            result["status_error"] = status_err or "invalid status response"
            result["error"] = result["status_error"]
            return result

        info, field_warnings = _extract_safe_status_fields(status_body, require_essential=True)
        result["field_warnings"].extend(field_warnings)
        result["status_info"] = info
        if result["observed_live_version"] is None and info.get("status_version"):
            result["observed_live_version"] = info["status_version"]
        result["remote_status_fingerprint"] = _compute_remote_status_fingerprint(
            clean_url, status_body
        )

        if result["observed_live_version"] is None or result["field_warnings"]:
            result["probe_state"] = "partial_error"
            result["error_code"] = "invalid_status_fields"
            result["status_error"] = "; ".join(result["field_warnings"]) or "missing server version"
            result["error"] = result["status_error"]
            return result

        result["status_probe_ok"] = True
        result["probe_state"] = "ok"
        return result
    except Exception as exc:
        code, desc = _classify_transport_error(exc)
        result["error_code"] = code
        result["error"] = desc
        if result["observed_live_version"] is not None:
            result["probe_state"] = "partial_error"
            result["status_error"] = desc
        return result
    finally:
        result.update(channel.summary())
        if session_id:
            try:
                do_request(
                    "DELETE",
                    extra_headers={
                        "Mcp-Session-Id": session_id,
                        "MCP-Protocol-Version": negotiated_protocol,
                    },
                    body_obj=None,
                    evidence=False,
                )
            except Exception:
                pass
        channel.close()


def probe_ui(
    url: str,
    *,
    token: str | None = None,
    host_header: str | None = None,
    ca_file: str | None = None,
    timeout: float = 5.0,
    bind_pids: list[int] | None = None,
) -> dict[str, Any]:
    """Perform a read-only authorized probe of Exograph's web UI (/api/session + /api/status).

    `bind_pids` are explicit PIDs the operator named for this endpoint, as in `probe_http_mcp`.
    """
    clean_url, url_redacted = configs.sanitize_url(url)
    result: dict[str, Any] = {
        "url": clean_url,
        "url_host_is_loopback": False,
        "url_port": None,
        "connected_peer_ip": None,
        "connected_peer_port": None,
        "evidence_connections": 0,
        "evidence_peers": [],
        "connection_bound_pids": [],
        "url_had_redacted_parts": url_redacted,
        "probe_state": "inaccessible",
        "http_status": None,
        "error_code": None,
        "error": None,
        "status_probe_ok": False,
        "status_error": None,
        "server_name": None,
        "observed_live_version": None,
        "ui_mode": None,
        "api_version": None,
        "status_info": {},
        "field_warnings": [],
        "remote_status_fingerprint": None,
    }

    parsed_url, err_code, err_msg = _validate_endpoint_url(url, has_token=bool(token))
    if parsed_url is None:
        result["error_code"] = err_code
        result["error"] = err_msg
        return result

    scheme, host, port, raw_path = parsed_url
    result["url_host_is_loopback"] = _is_loopback_host(host)
    result["url_port"] = port
    base_path = raw_path.rstrip("/")
    if base_path.endswith("/api/session"):
        base_path = base_path[: -len("/api/session")]

    headers: dict[str, str] = {"Accept": "application/json"}
    if host_header:
        headers["Host"] = host_header
    if token:
        headers["Authorization"] = f"Bearer {token}"

    channel = _ProbeChannel(
        scheme, host, port, timeout=timeout, ca_file=ca_file, bind_pids=bind_pids
    )
    try:
        status_code, _, raw = channel.request(
            "GET", f"{base_path}/api/session", headers=headers, limit=1024 * 1024
        )

        result["http_status"] = status_code
        if status_code in (401, 403):
            result["probe_state"] = "unauthorized"
            result["error_code"] = f"http_{status_code}"
            result["error"] = (
                "authorization required for UI API (provide --ui-token-env or --ui-token-file)"
                if status_code == 401
                else "UI request refused (check Host header or credential scope)"
            )
            return result
        if status_code == 404:
            result["error_code"] = "http_404"
            result["error"] = "UI API route /api/session not found (0.1.0 or server without --ui)"
            return result
        if 300 <= status_code < 400:
            result["error_code"] = f"http_{status_code}"
            result["error"] = (
                f"UI server returned HTTP {status_code} redirect (redirects are not followed to protect credentials)"
            )
            return result
        if status_code < 200 or status_code >= 300:
            result["error_code"] = f"http_{status_code}"
            result["error"] = f"UI server returned HTTP {status_code}"
            return result

        try:
            session_doc = json.loads(raw.decode("utf-8", errors="replace"))
        except ValueError:
            result["error_code"] = "invalid_ui_response"
            result["error"] = "UI /api/session did not return valid JSON"
            return result

        if not isinstance(session_doc, dict) or not isinstance(session_doc.get("server"), dict):
            result["error_code"] = "invalid_ui_response"
            result["error"] = "UI /api/session response missing server metadata"
            return result

        server = session_doc["server"]
        sname = configs.validate_server_name_field(server.get("name"))
        if sname is not None:
            result["server_name"] = sname
        else:
            result["field_warnings"].append("unexpected or invalid UI server.name rejected")
        sver = configs.validate_version_field(server.get("version"))
        if sver is not None:
            result["observed_live_version"] = sver
        else:
            result["field_warnings"].append("invalid or missing UI server.version rejected")
        mode = session_doc.get("mode")
        if isinstance(mode, str) and mode in ALLOWED_UI_MODES:
            result["ui_mode"] = mode
        if type(session_doc.get("api")) is int:
            result["api_version"] = session_doc["api"]

        session_chain: list[str] | None = None
        caller_doc = session_doc.get("caller")
        if isinstance(caller_doc, dict) and "chain" in caller_doc:
            session_chain = configs.validate_chain_field(caller_doc.get("chain"))
            if session_chain is None:
                result["field_warnings"].append("invalid UI caller.chain rejected")

        # Read-only POST /api/status — MUST succeed and return essential fields
        status_headers = dict(headers)
        status_headers["Content-Type"] = "application/json"
        status_http, _, raw2 = channel.request(
            "POST",
            f"{base_path}/api/status",
            body=b"{}",
            headers=status_headers,
            limit=2 * 1024 * 1024,
        )

        if status_http in (401, 403):
            result["probe_state"] = "unauthorized"
            result["error_code"] = f"status_http_{status_http}"
            result["status_error"] = f"UI /api/status refused with HTTP {status_http}"
            result["error"] = result["status_error"]
            return result
        if status_http < 200 or status_http >= 300:
            result["probe_state"] = "partial_error"
            result["error_code"] = f"status_http_{status_http}"
            result["status_error"] = f"UI /api/status returned HTTP {status_http}"
            result["error"] = result["status_error"]
            return result

        try:
            status_body = json.loads(raw2.decode("utf-8", errors="replace"))
        except ValueError:
            result["probe_state"] = "partial_error"
            result["error_code"] = "invalid_status_response"
            result["status_error"] = "UI /api/status did not return valid JSON"
            result["error"] = result["status_error"]
            return result

        if not isinstance(status_body, dict) or not isinstance(status_body.get("server"), dict):
            result["probe_state"] = "partial_error"
            result["error_code"] = "invalid_status_response"
            result["status_error"] = "UI /api/status missing server object"
            result["error"] = result["status_error"]
            return result

        info, field_warnings = _extract_safe_status_fields(status_body, require_essential=True)
        result["field_warnings"].extend(field_warnings)
        if session_chain is not None:
            info["_session_chain"] = session_chain
        result["status_info"] = info
        result["remote_status_fingerprint"] = _compute_remote_status_fingerprint(
            clean_url, status_body
        )

        if result["observed_live_version"] is None or result["field_warnings"]:
            result["probe_state"] = "partial_error"
            result["error_code"] = "invalid_status_fields"
            result["status_error"] = "; ".join(result["field_warnings"]) or "missing UI version"
            result["error"] = result["status_error"]
            return result

        result["status_probe_ok"] = True
        result["probe_state"] = "ok"
        return result
    except Exception as exc:
        code, desc = _classify_transport_error(exc)
        result["error_code"] = code
        result["error"] = desc
        if result["observed_live_version"] is not None:
            result["probe_state"] = "partial_error"
            result["status_error"] = desc
        return result
    finally:
        result.update(channel.summary())
        channel.close()


def _read_proc_launch_env(proc_dir: pathlib.Path) -> tuple[str | None, pathlib.Path | None, bool]:
    """Read ONLY EXOGRAPH_ROOT and HOME from /proc/<pid>/environ (never retains other vars)."""
    try:
        raw = (proc_dir / "environ").read_bytes()
    except OSError:
        return None, None, False
    exo_root: str | None = None
    proc_home: pathlib.Path | None = None
    for item in raw.split(b"\x00"):
        if not item or b"=" not in item:
            continue
        key_b, val_b = item.split(b"=", 1)
        if key_b == b"EXOGRAPH_ROOT":
            val = val_b.decode("utf-8", errors="replace").strip()
            if val:
                exo_root = val
        elif key_b == b"HOME":
            val = val_b.decode("utf-8", errors="replace").strip()
            if val:
                proc_home = pathlib.Path(val)
    return exo_root, proc_home, True


def _classify_pid_mode(parsed: dict[str, Any] | None) -> str:
    if not isinstance(parsed, dict):
        return "unknown"
    sub = parsed.get("subcommand")
    if sub == "ui":
        return "ui"
    if sub == "serve":
        if parsed.get("is_http"):
            return "http_ui" if parsed.get("ui_flag") else "http"
        return "stdio"
    return "other"


def _decode_proc_ip(hex_ip: str, is_v6: bool) -> str | None:
    try:
        raw = bytes.fromhex(hex_ip)
        if not is_v6 and len(raw) == 4:
            # /proc/net/tcp stores IPv4 in host byte order (little-endian on x86/arm64)
            addr = ipaddress.IPv4Address(raw[::-1] if sys.byteorder == "little" else raw)
            return str(addr)
        if is_v6 and len(raw) == 16:
            # /proc/net/tcp6 stores four 32-bit words in host byte order
            words = [raw[i : i + 4] for i in range(0, 16, 4)]
            fixed = b"".join(w[::-1] if sys.byteorder == "little" else w for w in words)
            addr6 = ipaddress.IPv6Address(fixed)
            if addr6.ipv4_mapped is not None:
                return str(addr6.ipv4_mapped)
            return str(addr6)
    except ValueError:
        return None
    return None


def _read_proc_socket_inodes(proc_dir: pathlib.Path) -> set[str] | None:
    """Inodes of the sockets among this one PID's descriptors, or None when unreadable."""
    socket_inodes: set[str] = set()
    try:
        for entry in (proc_dir / "fd").iterdir():
            try:
                link = os.readlink(str(entry))
            except OSError:
                continue
            if link.startswith("socket:[") and link.endswith("]"):
                socket_inodes.add(link[8:-1])
    except OSError:
        return None
    return socket_inodes


def _read_proc_tcp_rows(
    proc_dir: pathlib.Path, socket_inodes: set[str]
) -> tuple[list[tuple[str, tuple[str, int], tuple[str, int]]], bool]:
    """`(state, local, remote)` of the TCP sockets whose inode is in `socket_inodes`.

    The table is the one of the PID's network namespace. Rows of other processes are dropped
    as they are read, and nothing is learned about them.
    """
    rows: list[tuple[str, tuple[str, int], tuple[str, int]]] = []
    read_any_table = False
    for table, is_v6 in (("tcp", False), ("tcp6", True)):
        try:
            lines = (proc_dir / "net" / table).read_text(
                encoding="utf-8", errors="replace"
            ).splitlines()
            read_any_table = True
        except OSError:
            continue
        for line in lines[1:]:
            cols = line.split()
            if len(cols) < 10 or cols[9] not in socket_inodes:
                continue
            ends: list[tuple[str, int]] = []
            for addr in (cols[1], cols[2]):
                if ":" not in addr:
                    break
                ip_hex, port_hex = addr.rsplit(":", 1)
                ip_str = _decode_proc_ip(ip_hex, is_v6)
                try:
                    port_num = int(port_hex, 16)
                except ValueError:
                    break
                if ip_str is None:
                    break
                ends.append((ip_str, port_num))
            if len(ends) == 2:
                rows.append((cols[3], ends[0], ends[1]))
    return rows, read_any_table


def _read_proc_listening_sockets(proc_dir: pathlib.Path) -> tuple[list[tuple[str, int]] | None, bool]:
    """Return `(listen_ip, listen_port)` pairs that ONLY this explicit PID listens on (no scanning)."""
    socket_inodes = _read_proc_socket_inodes(proc_dir)
    if socket_inodes is None:
        return None, False
    rows, read_any_table = _read_proc_tcp_rows(proc_dir, socket_inodes)
    if not read_any_table:
        return None, False
    return sorted({local for state, local, _ in rows if state == "0A"}), True


def _read_proc_start_ticks(proc_dir: pathlib.Path) -> int | None:
    """Start time of the process in clock ticks since boot: tells a PID from its later reuse."""
    try:
        stat_text = (proc_dir / "stat").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    fields = stat_text.rsplit(")", 1)[-1].split()
    try:
        return int(fields[19])
    except (IndexError, ValueError):
        return None


def _pid_holds_connection(
    pid: int, *, server: tuple[str, int], client: tuple[str, int]
) -> int | None:
    """Start ticks of `pid` if it holds the server end of the connection `client -> server`.

    Looks only at this one PID: an established socket among its own descriptors whose local
    address is `server` and whose remote address is `client`. Within one network namespace
    that address pair names one connection, so the namespace must be the checker's own.
    Returns None when the socket is not there or nothing can be read (other platforms too).
    """
    if not sys.platform.startswith("linux"):
        return None
    proc_dir = pathlib.Path("/proc") / str(pid)
    if _same_namespace(proc_dir, "net") is not True:
        return None
    ticks = _read_proc_start_ticks(proc_dir)
    socket_inodes = _read_proc_socket_inodes(proc_dir)
    if ticks is None or not socket_inodes:
        return None
    rows, read_any_table = _read_proc_tcp_rows(proc_dir, socket_inodes)
    if not read_any_table:
        return None
    if not any(
        state == "01" and local == server and remote == client for state, local, remote in rows
    ):
        return None
    if _read_proc_start_ticks(proc_dir) != ticks:
        return None
    return ticks


def _same_namespace(proc_dir: pathlib.Path, ns_name: str) -> bool | None:
    try:
        return os.readlink(str(proc_dir / "ns" / ns_name)) == os.readlink(f"/proc/self/ns/{ns_name}")
    except OSError:
        return None


def _same_fs_root(proc_dir: pathlib.Path) -> bool | None:
    """Compare `/proc/<pid>/root` device+inode against `/proc/self/root` (detects chroot)."""
    try:
        st_pid = os.stat(str(proc_dir / "root"))
        st_self = os.stat("/proc/self/root")
        return (st_pid.st_dev, st_pid.st_ino) == (st_self.st_dev, st_self.st_ino)
    except OSError:
        return None


def inspect_pid(
    pid: int,
    *,
    home: pathlib.Path,
    intended_root_id: str | None = None,
    configured_stat_key: tuple[int, int] | None = None,
    installed_stat_key: tuple[int, int] | None = None,
    redact_paths: bool = False,
) -> dict[str, Any]:
    """Read-only inspection of one explicit PID (never scans the process table)."""
    info: dict[str, Any] = {
        "pid": pid,
        "state": "unknown",
        "exe_path": None,
        "exe_deleted": False,
        "exe_matches_configured": None,
        "exe_matches_installed": None,
        "exe_identity_checked": False,
        "exe_is_source_build": False,
        "exe_origin": None,
        "cmdline": None,
        "subcommand": None,
        "transport_mode": "unknown",
        "explicit_port": None,
        "listening_sockets": None,
        "listening_sockets_checked": False,
        "same_net_namespace": None,
        "same_mount_namespace": None,
        "same_fs_root": None,
        "_pid_chain": None,
        "_start_ticks": None,
        "endpoint_pairing": None,
        "live_root": None,
        "note": None,
    }
    if pid <= 0:
        info["state"] = "invalid_pid"
        info["note"] = "PID must be a positive integer"
        return info

    proc_dir = pathlib.Path("/proc") / str(pid)
    if sys.platform.startswith("linux") and pathlib.Path("/proc").is_dir():
        if not proc_dir.exists():
            info["state"] = "not_running"
            info["note"] = "no running process with this PID"
            return info

        try:
            raw_cmdline = (proc_dir / "cmdline").read_bytes()
        except PermissionError:
            info["state"] = "unreadable"
            info["note"] = "permission denied reading /proc/<pid>/cmdline"
            return info
        except FileNotFoundError:
            info["state"] = "not_running"
            info["note"] = "process exited before inspection"
            return info
        except OSError as exc:
            info["state"] = "unreadable"
            info["note"] = f"could not read process cmdline: {exc.strerror or type(exc).__name__}"
            return info

        info["_start_ticks"] = _read_proc_start_ticks(proc_dir)
        argv = [part.decode("utf-8", errors="replace") for part in raw_cmdline.split(b"\x00") if part]
        parsed: dict[str, Any] | None = None
        if argv:
            parsed = configs.parse_exograph_args(argv[1:])
            info["subcommand"] = parsed.get("subcommand")
            info["transport_mode"] = _classify_pid_mode(parsed)
            info["explicit_port"] = configs.extract_explicit_port(parsed)
            pid_chain, _ = configs.expected_chain_from_args(parsed)
            info["_pid_chain"] = pid_chain

        cwd: pathlib.Path | None = None
        try:
            cwd = pathlib.Path(os.readlink(str(proc_dir / "cwd")))
        except OSError:
            cwd = None

        try:
            exe_link = os.readlink(str(proc_dir / "exe"))
            exe_deleted = exe_link.endswith(" (deleted)")
            clean_exe = exe_link[: -len(" (deleted)")] if exe_deleted else exe_link
            info["exe_deleted"] = exe_deleted
            info["exe_path"] = configs.redact_path_text(clean_exe, home, redact_paths)
            origin, is_src = configs.detect_binary_origin(clean_exe, clean_exe, None)
            info["exe_origin"] = origin
            info["exe_is_source_build"] = is_src

            exe_stat = os.stat(str(proc_dir / "exe"))
            exe_key = (exe_stat.st_dev, exe_stat.st_ino)
            info["exe_identity_checked"] = True
            if configured_stat_key is not None:
                info["exe_matches_configured"] = (not exe_deleted) and (
                    exe_key == configured_stat_key
                )
            if installed_stat_key is not None:
                info["exe_matches_installed"] = (not exe_deleted) and (
                    exe_key == installed_stat_key
                )
        except PermissionError:
            info["note"] = "permission denied reading /proc/<pid>/exe"
        except OSError as exc:
            info["note"] = f"could not inspect /proc/<pid>/exe: {exc.strerror or type(exc).__name__}"

        sockets_found, sockets_ok = _read_proc_listening_sockets(proc_dir)
        info["listening_sockets"] = (
            [f"{ip}:{pt}" for ip, pt in sockets_found] if sockets_found is not None else None
        )
        info["_listening_sockets_raw"] = sockets_found
        info["listening_sockets_checked"] = sockets_ok
        info["same_net_namespace"] = _same_namespace(proc_dir, "net")
        same_mnt = _same_namespace(proc_dir, "mnt")
        same_root = _same_fs_root(proc_dir)
        info["same_mount_namespace"] = same_mnt
        info["same_fs_root"] = same_root

        if parsed is not None:
            if same_mnt is not True or same_root is not True:
                basis = (
                    "different_mount_namespace"
                    if same_mnt is False
                    else (
                        "different_fs_root"
                        if same_root is False
                        else "mount_or_root_unreadable"
                    )
                )
                info["live_root"] = {
                    "opaque_id": None,
                    "basis": basis,
                    "relative": False,
                    "exists": None,
                    "has_config": None,
                    "config_schema": None,
                    "has_legacy_index": None,
                    "has_rewrite_index": None,
                    "matches_intended": None,
                }
            else:
                raw_root = parsed.get("root")
                if raw_root is not None:
                    info["live_root"] = configs.inspect_root(
                        raw_root,
                        home=None,
                        intended_root_id=intended_root_id,
                        cwd=cwd,
                        source="live_pid_arg",
                    )
                else:
                    proc_exo_root, proc_home, env_ok = _read_proc_launch_env(proc_dir)
                    if not env_ok:
                        info["live_root"] = {
                            "opaque_id": None,
                            "basis": "live_env_unreadable",
                            "relative": False,
                            "exists": None,
                            "has_config": None,
                            "config_schema": None,
                            "has_legacy_index": None,
                            "has_rewrite_index": None,
                            "matches_intended": None,
                        }
                    elif proc_exo_root is not None:
                        info["live_root"] = configs.inspect_root(
                            proc_exo_root,
                            home=proc_home,
                            intended_root_id=intended_root_id,
                            cwd=cwd,
                            source="live_pid_env",
                        )
                    else:
                        info["live_root"] = configs.inspect_root(
                            None,
                            home=proc_home,
                            intended_root_id=intended_root_id,
                            cwd=cwd,
                            source="live_pid_home",
                        )

        if argv:
            live_label = None
            if isinstance(info["live_root"], dict) and info["live_root"].get("opaque_id"):
                live_label = f"<{info['live_root']['opaque_id']}>"
            info["cmdline"] = configs.sanitize_command_line(
                argv[0],
                argv[1:],
                home=home,
                redact_paths=redact_paths,
                root_opaque_label=live_label,
            )

        info["state"] = "running"
        return info

    # Single-PID POSIX fallback (e.g., macOS): never scans all processes.
    try:
        proc = subprocess.run(
            ["ps", "-p", str(pid), "-o", "args="],
            capture_output=True,
            text=True,
            timeout=5.0,
            check=False,
        )
    except OSError as exc:
        info["state"] = "unreadable"
        info["note"] = f"could not inspect PID with ps: {exc.strerror or type(exc).__name__}"
        return info

    line = (proc.stdout or "").strip()
    if proc.returncode != 0 or not line:
        info["state"] = "not_running"
        info["note"] = "no running process with this PID"
        return info

    try:
        try:
            argv = shlex.split(line)
        except ValueError:
            argv = line.split()
        parsed = configs.parse_exograph_args(argv[1:])
        info["subcommand"] = parsed.get("subcommand")
        info["transport_mode"] = _classify_pid_mode(parsed)
        info["explicit_port"] = configs.extract_explicit_port(parsed)
        pid_chain, _ = configs.expected_chain_from_args(parsed)
        info["_pid_chain"] = pid_chain
        origin, is_src = configs.detect_binary_origin(argv[0], argv[0], None)
        info["exe_origin"] = origin
        info["exe_is_source_build"] = is_src
        if parsed.get("root") is not None:
            info["live_root"] = configs.inspect_root(
                parsed.get("root"),
                home=None,
                intended_root_id=intended_root_id,
                cwd=None,
                source="live_pid_arg",
            )
        else:
            info["live_root"] = {
                "opaque_id": None,
                "basis": "live_env_unavailable",
                "relative": False,
                "exists": None,
                "has_config": None,
                "config_schema": None,
                "has_legacy_index": None,
                "has_rewrite_index": None,
                "matches_intended": None,
            }
        live_label = None
        if isinstance(info["live_root"], dict) and info["live_root"].get("opaque_id"):
            live_label = f"<{info['live_root']['opaque_id']}>"
        info["cmdline"] = configs.sanitize_command_line(
            argv[0],
            argv[1:],
            home=home,
            redact_paths=redact_paths,
            root_opaque_label=live_label,
        )
    except Exception:
        pass
    info["state"] = "running"
    info["note"] = "executable inode comparison requires Linux /proc/<pid>/exe"
    return info


def load_live_status_capture(path: pathlib.Path) -> dict[str, Any]:
    """Load an operator-captured live `status` tool JSON output for manual fallback."""
    raw = path.read_text(encoding="utf-8")
    doc = json.loads(raw)
    if not isinstance(doc, dict):
        raise ValueError("live status capture must be a JSON object")

    status_body: dict[str, Any] | None = None
    if isinstance(doc.get("server"), dict) and "result" not in doc and "error" not in doc:
        status_body = doc
    elif "result" in doc or "error" in doc:
        status_body, err = _extract_status_from_mcp_result(doc)
        if status_body is None:
            raise ValueError(err or "capture result is not a valid Exograph status response")
    elif isinstance(doc.get("structuredContent"), dict) or isinstance(doc.get("content"), list):
        status_body, err = _extract_status_from_mcp_result({"result": doc})
        if status_body is None:
            raise ValueError(err or "capture is not a valid Exograph status response")

    if status_body is None or not isinstance(status_body.get("server"), dict):
        raise ValueError("capture does not contain an Exograph `status` `server` object")

    server = status_body["server"]
    ver = configs.validate_version_field(server.get("version"))
    if ver is None:
        raise ValueError("capture `server.version` is missing or not a valid version")

    info, warnings = _extract_safe_status_fields(status_body, require_essential=True)
    if warnings:
        raise ValueError("; ".join(warnings))
    return {
        "observed_live_version": ver,
        "status_info": info,
        "source": "manual_status_capture",
    }
