#!/usr/bin/env python3
"""Authorized read-only live probes (HTTP MCP, UI API, single-PID, live status capture).

Never scans ports, never scans the process table, never kills processes, and never
emits credential values in outputs or errors.
"""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import pathlib
import shlex
import socket
import ssl
import subprocess
import sys
from typing import Any
from urllib.parse import urlsplit

import configs

MCP_PROTOCOL_VERSION = "2025-11-25"


def _compute_remote_status_id(clean_url: str, status_body: dict[str, Any] | None) -> str | None:
    """Compute an opaque identifier for a remote instance whose filesystem path is hidden."""
    if not isinstance(status_body, dict):
        return None
    server = status_body.get("server")
    if not isinstance(server, dict):
        return None
    principal = str(server.get("principal") or "")
    schema = str(server.get("schema") if server.get("schema") is not None else "")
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


def _parse_sse_or_json(content_type: str, raw_body: bytes) -> dict[str, Any] | None:
    text = raw_body.decode("utf-8", errors="replace").strip()
    if not text:
        return None
    media = content_type.split(";", 1)[0].strip().lower()
    if media == "text/event-stream" or text.startswith("data:") or "\ndata:" in text:
        # Collect JSON-RPC message objects from SSE event data lines.
        data_lines: list[str] = []
        last_obj: dict[str, Any] | None = None
        for line in text.splitlines():
            if line.startswith("data:"):
                data_lines.append(line[5:].lstrip())
            elif line.strip() == "" and data_lines:
                payload = "\n".join(data_lines).strip()
                data_lines = []
                try:
                    parsed = json.loads(payload)
                    if isinstance(parsed, dict):
                        last_obj = parsed
                except ValueError:
                    pass
        if data_lines:
            payload = "\n".join(data_lines).strip()
            try:
                parsed = json.loads(payload)
                if isinstance(parsed, dict):
                    last_obj = parsed
            except ValueError:
                pass
        return last_obj
    try:
        parsed = json.loads(text)
    except ValueError:
        return None
    return parsed if isinstance(parsed, dict) else None


def _extract_status_from_mcp_result(rpc_msg: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(rpc_msg, dict):
        return None
    result = rpc_msg.get("result")
    if not isinstance(result, dict):
        return None
    structured = result.get("structuredContent")
    if isinstance(structured, dict) and isinstance(structured.get("server"), dict):
        return structured
    content = result.get("content")
    if isinstance(content, list):
        for item in content:
            if isinstance(item, dict) and isinstance(item.get("text"), str):
                try:
                    parsed = json.loads(item["text"])
                    if isinstance(parsed, dict) and isinstance(parsed.get("server"), dict):
                        return parsed
                except ValueError:
                    continue
    return None


def _extract_safe_status_fields(status_body: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(status_body, dict):
        return {}
    server = status_body.get("server")
    totals = status_body.get("totals")
    out: dict[str, Any] = {}
    if isinstance(server, dict):
        if isinstance(server.get("version"), str):
            out["status_version"] = server["version"]
        if isinstance(server.get("role"), str):
            out["role"] = server["role"]
        if isinstance(server.get("schema"), int):
            out["index_schema"] = server["schema"]
        if isinstance(server.get("identity_trust"), str):
            out["identity_trust"] = server["identity_trust"]
        if isinstance(server.get("chain"), list) and all(
            isinstance(x, str) for x in server["chain"]
        ):
            out["chain"] = list(server["chain"])
    if isinstance(totals, dict):
        if isinstance(totals.get("repos"), int):
            out["repos"] = totals["repos"]
        if isinstance(totals.get("behind"), int):
            out["behind"] = totals["behind"]
    return out


def probe_http_mcp(
    url: str,
    *,
    token: str | None = None,
    host_header: str | None = None,
    ca_file: str | None = None,
    timeout: float = 5.0,
) -> dict[str, Any]:
    """Perform a read-only authorized Streamable HTTP MCP probe (initialize + status + DELETE)."""
    clean_url, url_redacted = configs.sanitize_url(url)
    result: dict[str, Any] = {
        "url": clean_url,
        "url_had_redacted_parts": url_redacted,
        "probe_state": "inaccessible",
        "http_status": None,
        "error_code": None,
        "error": None,
        "server_name": None,
        "observed_live_version": None,
        "protocol_version": None,
        "status_info": {},
        "remote_root_identity": None,
    }
    try:
        parts = urlsplit(url)
    except ValueError:
        result["error_code"] = "invalid_url"
        result["error"] = "invalid URL"
        return result

    scheme = parts.scheme.lower()
    if scheme not in ("http", "https") or not parts.hostname:
        result["error_code"] = "invalid_url"
        result["error"] = "URL must use http or https with a host name"
        return result

    host = parts.hostname
    port = parts.port or (443 if scheme == "https" else 80)
    path = parts.path or "/mcp"
    if parts.query:
        path = f"{path}?{parts.query}"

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

    def do_request(
        method: str,
        extra_headers: dict[str, str] | None = None,
        body_obj: dict[str, Any] | None = None,
    ) -> tuple[int, dict[str, str], bytes]:
        headers = dict(base_headers)
        if extra_headers:
            headers.update(extra_headers)
        payload = json.dumps(body_obj).encode("utf-8") if body_obj is not None else b""
        if body_obj is None:
            headers.pop("Content-Type", None)
        conn = _open_connection(scheme, host, port, timeout=timeout, ca_file=ca_file)
        try:
            conn.request(method, path, body=payload if body_obj is not None else None, headers=headers)
            resp = conn.getresponse()
            raw = resp.read(2 * 1024 * 1024)
            resp_headers = {k.lower(): v for k, v in resp.getheaders()}
            return resp.status, resp_headers, raw
        finally:
            conn.close()

    try:
        # 1. MCP initialize handshake (fall back to 2025-03-26 if server rejects 2025-11-25)
        init_versions = (MCP_PROTOCOL_VERSION, "2025-03-26")
        status_code = 0
        resp_headers: dict[str, str] = {}
        raw = b""
        msg: dict[str, Any] | None = None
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
                msg = _parse_sse_or_json(resp_headers.get("content-type", ""), raw)
                err_obj = msg.get("error") if isinstance(msg, dict) else None
                if (
                    isinstance(err_obj, dict)
                    and err_obj.get("code") == -32022
                    and proto_ver != init_versions[-1]
                ):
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
        if msg is None:
            msg = _parse_sse_or_json(resp_headers.get("content-type", ""), raw)
        if not isinstance(msg, dict) or not isinstance(msg.get("result"), dict):
            result["error_code"] = "invalid_mcp_response"
            result["error"] = "response did not contain a valid MCP initialize result"
            return result

        init_result = msg["result"]
        server_info = init_result.get("serverInfo")
        if isinstance(server_info, dict):
            if isinstance(server_info.get("name"), str):
                result["server_name"] = server_info["name"]
            if isinstance(server_info.get("version"), str):
                result["observed_live_version"] = configs.normalize_release(server_info["version"])
        if isinstance(init_result.get("protocolVersion"), str):
            negotiated_protocol = init_result["protocolVersion"]
            result["protocol_version"] = negotiated_protocol

        # 2. notifications/initialized (best-effort)
        session_headers = {"MCP-Protocol-Version": negotiated_protocol}
        if session_id:
            session_headers["Mcp-Session-Id"] = session_id
        try:
            do_request(
                "POST",
                extra_headers=session_headers,
                body_obj={"jsonrpc": "2.0", "method": "notifications/initialized"},
            )
        except Exception:
            pass

        # 3. Read-only `status` tool call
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
        if 200 <= call_status < 300:
            call_msg = _parse_sse_or_json(call_headers.get("content-type", ""), call_raw)
            status_body = _extract_status_from_mcp_result(call_msg)
            if status_body is not None:
                info = _extract_safe_status_fields(status_body)
                result["status_info"] = info
                if result["observed_live_version"] is None and info.get("status_version"):
                    result["observed_live_version"] = configs.normalize_release(
                        info["status_version"]
                    )
                result["remote_root_identity"] = _compute_remote_status_id(clean_url, status_body)

        result["probe_state"] = "ok"
        return result
    except Exception as exc:
        code, desc = _classify_transport_error(exc)
        result["error_code"] = code
        result["error"] = desc
        return result
    finally:
        # 4. Cleanly close the probe session if one was opened.
        if session_id:
            try:
                do_request(
                    "DELETE",
                    extra_headers={
                        "Mcp-Session-Id": session_id,
                        "MCP-Protocol-Version": negotiated_protocol,
                    },
                    body_obj=None,
                )
            except Exception:
                pass


def probe_ui(
    url: str,
    *,
    token: str | None = None,
    host_header: str | None = None,
    ca_file: str | None = None,
    timeout: float = 5.0,
) -> dict[str, Any]:
    """Perform a read-only authorized probe of Exograph's web UI (/api/session + /api/status)."""
    clean_url, url_redacted = configs.sanitize_url(url)
    result: dict[str, Any] = {
        "url": clean_url,
        "url_had_redacted_parts": url_redacted,
        "probe_state": "inaccessible",
        "http_status": None,
        "error_code": None,
        "error": None,
        "server_name": None,
        "observed_live_version": None,
        "ui_mode": None,
        "api_version": None,
        "status_info": {},
        "remote_root_identity": None,
    }
    try:
        parts = urlsplit(url)
    except ValueError:
        result["error_code"] = "invalid_url"
        result["error"] = "invalid URL"
        return result

    scheme = parts.scheme.lower()
    if scheme not in ("http", "https") or not parts.hostname:
        result["error_code"] = "invalid_url"
        result["error"] = "URL must use http or https with a host name"
        return result

    host = parts.hostname
    port = parts.port or (443 if scheme == "https" else 80)
    base_path = parts.path.rstrip("/")
    if base_path.endswith("/api/session"):
        base_path = base_path[: -len("/api/session")]

    headers: dict[str, str] = {"Accept": "application/json"}
    if host_header:
        headers["Host"] = host_header
    if token:
        headers["Authorization"] = f"Bearer {token}"

    try:
        conn = _open_connection(scheme, host, port, timeout=timeout, ca_file=ca_file)
        try:
            conn.request("GET", f"{base_path}/api/session", headers=headers)
            resp = conn.getresponse()
            raw = resp.read(1024 * 1024)
            status_code = resp.status
        finally:
            conn.close()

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
        if isinstance(server.get("name"), str):
            result["server_name"] = server["name"]
        if isinstance(server.get("version"), str):
            result["observed_live_version"] = configs.normalize_release(server["version"])
        if isinstance(session_doc.get("mode"), str):
            result["ui_mode"] = session_doc["mode"]
        if isinstance(session_doc.get("api"), int):
            result["api_version"] = session_doc["api"]

        # Read-only POST /api/status (does not open a write session)
        status_headers = dict(headers)
        status_headers["Content-Type"] = "application/json"
        conn = _open_connection(scheme, host, port, timeout=timeout, ca_file=ca_file)
        try:
            conn.request("POST", f"{base_path}/api/status", body=b"{}", headers=status_headers)
            resp2 = conn.getresponse()
            raw2 = resp2.read(2 * 1024 * 1024)
            if 200 <= resp2.status < 300:
                status_body = json.loads(raw2.decode("utf-8", errors="replace"))
                if isinstance(status_body, dict):
                    result["status_info"] = _extract_safe_status_fields(status_body)
                    result["remote_root_identity"] = _compute_remote_status_id(
                        clean_url, status_body
                    )
        except Exception:
            pass
        finally:
            conn.close()

        result["probe_state"] = "ok"
        return result
    except Exception as exc:
        code, desc = _classify_transport_error(exc)
        result["error_code"] = code
        result["error"] = desc
        return result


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
        "exe_is_source_build": False,
        "exe_origin": None,
        "cmdline": None,
        "parsed_args": None,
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

        argv = [part.decode("utf-8", errors="replace") for part in raw_cmdline.split(b"\x00") if part]
        if argv:
            info["cmdline"] = configs.sanitize_command_line(
                argv[0], argv[1:], home=home, redact_paths=redact_paths
            )
            parsed = configs.parse_exograph_args(argv[1:])
            info["parsed_args"] = parsed
        else:
            parsed = None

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

        if parsed is not None:
            info["live_root"] = configs.inspect_root(
                parsed.get("root"),
                home=home,
                intended_root_id=intended_root_id,
                cwd=cwd,
                source="live_pid",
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
        info["cmdline"] = configs.sanitize_command_line(
            argv[0], argv[1:], home=home, redact_paths=redact_paths
        )
        parsed = configs.parse_exograph_args(argv[1:])
        info["parsed_args"] = parsed
        origin, is_src = configs.detect_binary_origin(argv[0], argv[0], None)
        info["exe_origin"] = origin
        info["exe_is_source_build"] = is_src
        info["live_root"] = configs.inspect_root(
            parsed.get("root"),
            home=home,
            intended_root_id=intended_root_id,
            cwd=None,
            source="live_pid",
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

    # Accept: raw status body, MCP tools/call result, or full JSON-RPC response.
    status_body: dict[str, Any] | None = None
    if isinstance(doc.get("server"), dict):
        status_body = doc
    elif isinstance(doc.get("result"), dict):
        status_body = _extract_status_from_mcp_result(doc)
    elif isinstance(doc.get("structuredContent"), dict) or isinstance(doc.get("content"), list):
        status_body = _extract_status_from_mcp_result({"result": doc})

    if status_body is None or not isinstance(status_body.get("server"), dict):
        raise ValueError("capture does not contain an Exograph `status` `server` object")

    server = status_body["server"]
    raw_version = server.get("version")
    if not isinstance(raw_version, str) or not raw_version.strip():
        raise ValueError("capture `server.version` is missing or empty")

    info = _extract_safe_status_fields(status_body)
    return {
        "observed_live_version": configs.normalize_release(raw_version),
        "status_info": info,
        "source": "manual_status_capture",
    }
