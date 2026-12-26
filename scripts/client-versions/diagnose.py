#!/usr/bin/env python3
"""Diagnostic evaluation across Claude Code, Claude Desktop, Cursor, Codex, UI and HTTP."""

from __future__ import annotations

import os
import pathlib
from typing import Any

import configs
import probes

EXIT_OK = 0
EXIT_PROBLEM = 1
EXIT_USAGE = 2
EXIT_UNOBSERVABLE = 3

PROBLEM_FLAGS = frozenset(
    {
        "version_mismatch",
        "stale_process",
        "source_build",
        "binary_mismatch",
        "path_shadowing",
        "root_mismatch",
        "relative_root_path",
        "missing_root",
        "missing_root_config",
        "legacy_schema_1",
        "inaccessible_remote",
        "unauthorized_probe",
        "missing_binary",
        "server_disabled",
        "config_parse_error",
        "expected_client_missing",
        "pid_not_running",
        "pid_unreadable",
        "no_installed_binary",
    }
)

MANUAL_FALLBACKS = {
    "claude-code": (
        "In the running Claude Code session, call Exograph's `status` tool with `{}` "
        "(or run `/mcp`) and check `server.version`, `server.role` and `server.chain`. "
        "A fresh shell `exograph --version` does not inspect the running session. "
        "Optionally save the JSON output and pass `--live-status claude-code=<file>`."
    ),
    "claude-desktop": (
        "In an open Claude Desktop conversation, ask it to call Exograph's `status` tool "
        "with `{}` and inspect `server.version` and `server.chain`. After an upgrade, "
        "fully quit Claude Desktop (not just close the window) and reopen it. "
        "Optionally save the JSON output and pass `--live-status claude-desktop=<file>`."
    ),
    "cursor": (
        "Open Cursor's MCP settings to confirm the `exograph` server is active, then ask "
        "Cursor to call Exograph's `status` tool with `{}` and check `server.version` and "
        "`server.chain`. Reload MCP servers or fully restart Cursor after an upgrade. "
        "Optionally save the JSON output and pass `--live-status cursor=<file>`."
    ),
    "codex": (
        "In an active Codex session, ask it to call Exograph's `status` tool with `{}` "
        "and check `server.version` and `server.chain`. (`codex mcp get exograph` checks "
        "saved config only, not a running session.) Start a fresh Codex session after upgrading. "
        "Optionally save the JSON output and pass `--live-status codex=<file>`."
    ),
    "ui": (
        "Pass `--ui-url http://127.0.0.1:<port>` with `--ui-token-env <VAR>` (or "
        "`--ui-token-file <PATH>`) to probe `/api/session` and `/api/status`, or check "
        "the Status page in the running Brain Inspector. Note: 0.1.0 has no web UI."
    ),
    "http": (
        "Pass `--http-url https://<host>/mcp` with `--http-token-env <VAR>` (or "
        "`--http-token-file <PATH>`) to run an authorized read-only MCP `initialize` + "
        "`status` probe, or ask an authorized connected client to call `status` and check "
        "`server.version` and `server.identity_trust`."
    ),
}


def _add_flag(flags: list[str], flag: str) -> None:
    if flag not in flags:
        flags.append(flag)


def _strip_internal_binary(binary: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in binary.items() if k != "stat_key"}


def _evaluate_root_flags(root_info: dict[str, Any] | None, flags: list[str]) -> None:
    if root_info is None:
        return
    if root_info.get("relative"):
        _add_flag(flags, "relative_root_path")
        return
    if root_info.get("exists") is False:
        _add_flag(flags, "missing_root")
    elif root_info.get("has_config") is False:
        _add_flag(flags, "missing_root_config")
    elif root_info.get("config_schema") == 1:
        _add_flag(flags, "legacy_schema_1")
    if root_info.get("matches_intended") is False:
        _add_flag(flags, "root_mismatch")


def _evaluate_pid_flags(
    pid_info: dict[str, Any] | None,
    *,
    configured_root_id: str | None,
    intended_root_id: str | None,
    flags: list[str],
) -> None:
    if pid_info is None:
        return
    state = pid_info.get("state")
    if state == "not_running":
        _add_flag(flags, "pid_not_running")
        return
    if state in ("unreadable", "invalid_pid"):
        _add_flag(flags, "pid_unreadable")
        return
    if pid_info.get("exe_deleted"):
        _add_flag(flags, "stale_process")
    if pid_info.get("exe_matches_configured") is False:
        _add_flag(flags, "stale_process")
    if pid_info.get("exe_matches_installed") is False:
        _add_flag(flags, "stale_process")
    if pid_info.get("exe_is_source_build"):
        _add_flag(flags, "source_build")
    live_root = pid_info.get("live_root")
    if isinstance(live_root, dict):
        live_id = live_root.get("opaque_id")
        if live_root.get("relative"):
            _add_flag(flags, "relative_root_path")
        elif intended_root_id is not None and live_id is not None and live_id != intended_root_id:
            _add_flag(flags, "root_mismatch")
        if configured_root_id is not None and live_id is not None and live_id != configured_root_id:
            _add_flag(flags, "stale_process")


def diagnose(
    *,
    intended_release: str | None,
    intended_root: str | None,
    binary_path: str | None,
    home: pathlib.Path,
    os_name: str,
    path_env: str | None,
    claude_config_dir: pathlib.Path | None = None,
    codex_home: pathlib.Path | None = None,
    client_config_overrides: dict[str, pathlib.Path] | None = None,
    server_name: str = "exograph",
    ui_url: str | None = None,
    ui_token: str | None = None,
    ui_root: str | None = None,
    ui_host_header: str | None = None,
    ui_ca_file: str | None = None,
    http_url: str | None = None,
    http_token: str | None = None,
    http_root: str | None = None,
    http_host_header: str | None = None,
    http_ca_file: str | None = None,
    pids: dict[str, int] | None = None,
    live_status_captures: dict[str, dict[str, Any]] | None = None,
    probe_configured_remotes: bool = False,
    expected_clients: set[str] | None = None,
    allow_exec: bool = True,
    timeout: float = 5.0,
    redact_paths: bool = False,
    install_dir: pathlib.Path | None = None,
    env_for_tokens: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Run read-only version and root diagnostics across all 6 Exograph targets."""
    intended_rel = configs.normalize_release(intended_release)
    overrides = client_config_overrides or {}
    pids_map = pids or {}
    captures = live_status_captures or {}
    expected = expected_clients or set()
    token_env = env_for_tokens if env_for_tokens is not None else os.environ

    # Intended root identity (opaque)
    intended_root_info = configs.inspect_root(
        intended_root,
        home=home,
        default_root=home / "exograph",
        intended_root_id=None,
        source="intended",
    )
    intended_root_id = intended_root_info.get("opaque_id")
    if intended_root_id is not None:
        intended_root_info["matches_intended"] = True

    # Installed binary inspection
    if binary_path is not None:
        chosen_binary = binary_path
    else:
        found_default = configs.default_installed_binary(
            home=home, path_env=path_env, install_dir=install_dir
        )
        chosen_binary = str(found_default) if found_default is not None else None

    installed_raw = configs.inspect_binary(
        chosen_binary,
        home=home,
        path_env=path_env,
        allow_exec=allow_exec,
        timeout=timeout,
        redact_paths=redact_paths,
    )
    installed_stat_key = installed_raw.get("stat_key")
    installed_version = installed_raw.get("version")

    global_flags: list[str] = []
    if not installed_raw["exists"]:
        _add_flag(global_flags, "no_installed_binary")
    else:
        if installed_raw["is_source_build"]:
            _add_flag(global_flags, "source_build")
        if intended_rel and installed_version and installed_version != intended_rel:
            _add_flag(global_flags, "version_mismatch")

    # PATH shadowing check (first `exograph` on PATH vs chosen installed binary)
    path_binary = configs.find_on_path(path_env, "exograph")
    path_shadowing = False
    path_first_shown = None
    if path_binary is not None:
        path_real = os.path.realpath(str(path_binary))
        path_first_shown = configs.redact_path_text(str(path_binary), home, redact_paths)
        try:
            st = os.stat(path_real)
            if installed_stat_key is not None and (st.st_dev, st.st_ino) != installed_stat_key:
                path_shadowing = True
                _add_flag(global_flags, "path_shadowing")
        except OSError:
            pass

    if intended_root_info.get("relative"):
        _add_flag(global_flags, "relative_root_path")
    elif intended_root_info.get("exists") is False:
        _add_flag(global_flags, "missing_root")
    elif intended_root_info.get("has_config") is False:
        _add_flag(global_flags, "missing_root_config")
    elif intended_root_info.get("config_schema") == 1:
        _add_flag(global_flags, "legacy_schema_1")

    targets: dict[str, dict[str, Any]] = {}

    # 1..4. MCP clients: Claude Code, Claude Desktop, Cursor, Codex
    for client in configs.CLIENTS:
        cfg = configs.read_client_config(
            client,
            home=home,
            os_name=os_name,
            path_env=path_env,
            claude_config_dir=claude_config_dir,
            codex_home=codex_home,
            config_override=overrides.get(client),
            server_name=server_name,
            redact_paths=redact_paths,
        )
        flags: list[str] = []
        notes: list[str] = []
        state = cfg["state"]
        entry = cfg["entry"]
        transport = "none"
        configured_command: str | None = None
        configured_binary: dict[str, Any] | None = None
        configured_stat_key: tuple[int, int] | None = None
        root_info: dict[str, Any] | None = None
        observed_live_version: str | None = None
        live_source: str | None = None
        live_status_info: dict[str, Any] = {}
        remote_probe: dict[str, Any] | None = None
        pid_info: dict[str, Any] | None = None

        if state == "config_parse_error":
            _add_flag(flags, "config_parse_error")
            if cfg.get("error"):
                notes.append(cfg["error"])
        elif state in ("client_missing", "not_configured"):
            if client in expected:
                _add_flag(flags, "expected_client_missing")
        elif state == "configured" and isinstance(entry, dict):
            transport = entry["transport"]
            configured_command = entry["configured_command"]
            if not entry["enabled"]:
                _add_flag(flags, "server_disabled")
                notes.append("server entry is disabled in client config")

            if entry["command"] is not None:
                # Local stdio (or local command) client
                bin_raw = configs.inspect_binary(
                    entry["command"],
                    home=home,
                    path_env=path_env,
                    allow_exec=allow_exec,
                    timeout=timeout,
                    redact_paths=redact_paths,
                )
                configured_stat_key = bin_raw.get("stat_key")
                configured_binary = _strip_internal_binary(bin_raw)

                if not bin_raw["exists"]:
                    _add_flag(flags, "missing_binary")
                else:
                    if bin_raw["is_source_build"]:
                        _add_flag(flags, "source_build")
                    if (
                        installed_stat_key is not None
                        and configured_stat_key is not None
                        and configured_stat_key != installed_stat_key
                    ):
                        _add_flag(flags, "binary_mismatch")
                    if (
                        intended_rel
                        and bin_raw["version"]
                        and bin_raw["version"] != intended_rel
                    ):
                        _add_flag(flags, "version_mismatch")
                    elif (
                        installed_version
                        and bin_raw["version"]
                        and bin_raw["version"] != installed_version
                    ):
                        _add_flag(flags, "version_mismatch")

                parsed = entry.get("parsed_args") or {}
                raw_root = parsed.get("root")
                root_source = "arg"
                if raw_root is None and entry.get("env_root"):
                    raw_root = entry["env_root"]
                    root_source = "env"
                elif raw_root is None:
                    root_source = "home"
                root_info = configs.inspect_root(
                    raw_root,
                    home=home,
                    default_root=home / "exograph",
                    intended_root_id=intended_root_id,
                    source=root_source,
                )
                _evaluate_root_flags(root_info, flags)

            elif entry["remote_url_raw"] is not None:
                # Remote HTTP/SSE MCP client config
                if probe_configured_remotes:
                    tok = None
                    env_var = entry.get("bearer_token_env_var")
                    if env_var:
                        tok = token_env.get(env_var)
                    remote_probe = probes.probe_http_mcp(
                        entry["remote_url_raw"],
                        token=tok,
                        timeout=timeout,
                    )
                    if remote_probe["probe_state"] == "ok":
                        observed_live_version = remote_probe["observed_live_version"]
                        live_source = "http_mcp_probe"
                        live_status_info = remote_probe.get("status_info") or {}
                        if remote_probe.get("remote_root_identity"):
                            root_info = {
                                "opaque_id": remote_probe["remote_root_identity"],
                                "basis": "remote_status_path_unobservable",
                                "relative": False,
                                "exists": None,
                                "has_config": None,
                                "config_schema": None,
                                "has_legacy_index": None,
                                "has_rewrite_index": None,
                                "matches_intended": None,
                            }
                            notes.append(
                                "remote `status` omits the server's local root path; root path parity cannot be proven from `status` alone"
                            )
                    elif remote_probe["probe_state"] == "unauthorized":
                        _add_flag(flags, "unauthorized_probe")
                        if remote_probe.get("error"):
                            notes.append(remote_probe["error"])
                    else:
                        _add_flag(flags, "inaccessible_remote")
                        if remote_probe.get("error"):
                            notes.append(remote_probe["error"])
                else:
                    notes.append(
                        "remote MCP server configured; pass --probe-configured-remotes (or --http-url) to run an authorized live probe"
                    )

        # Optional explicit PID inspection for this client (never scans!)
        if client in pids_map:
            pid_info = probes.inspect_pid(
                pids_map[client],
                home=home,
                intended_root_id=intended_root_id,
                configured_stat_key=configured_stat_key,
                installed_stat_key=installed_stat_key,
                redact_paths=redact_paths,
            )
            _evaluate_pid_flags(
                pid_info,
                configured_root_id=root_info.get("opaque_id") if root_info else None,
                intended_root_id=intended_root_id,
                flags=flags,
            )
            if root_info is None and isinstance(pid_info.get("live_root"), dict):
                root_info = pid_info["live_root"]

        # Optional operator-captured live client `status` output (manual introspection fallback)
        if client in captures:
            cap = captures[client]
            observed_live_version = cap["observed_live_version"]
            live_source = cap["source"]
            live_status_info = cap.get("status_info") or {}

        # Compare observed live version against intended release and on-disk binaries
        if observed_live_version is not None:
            if intended_rel and observed_live_version != intended_rel:
                _add_flag(flags, "version_mismatch")
            cfg_ver = configured_binary.get("version") if configured_binary else None
            if cfg_ver and observed_live_version != cfg_ver:
                _add_flag(flags, "version_mismatch")
                _add_flag(flags, "stale_process")
            elif installed_version and observed_live_version != installed_version:
                _add_flag(flags, "version_mismatch")
                _add_flag(flags, "stale_process")
        elif state == "configured" and (entry is not None and entry["enabled"]):
            # A fresh CLI invocation CANNOT establish a running client's version.
            if (
                "inaccessible_remote" not in flags
                and "unauthorized_probe" not in flags
            ):
                _add_flag(flags, "unobservable_instance")
                notes.append(
                    "running client MCP server version was not directly observed; a fresh CLI `--version` check only reflects disk"
                )

        needs_fallback = (
            "unobservable_instance" in flags
            or "stale_process" in flags
            or "version_mismatch" in flags
            or "unauthorized_probe" in flags
            or "inaccessible_remote" in flags
        )
        targets[client] = {
            "target": client,
            "label": configs.CLIENT_LABELS[client],
            "state": state,
            "config_path": cfg["config_path"],
            "transport": transport,
            "intended_release": intended_rel,
            "installed_version": installed_version,
            "configured_command": configured_command,
            "configured_binary_version": (
                configured_binary.get("version") if configured_binary else None
            ),
            "configured_binary": configured_binary,
            "observed_live_version": observed_live_version,
            "live_observation_source": live_source,
            "live_status": live_status_info or None,
            "process": pid_info,
            "remote_probe": remote_probe,
            "root_identity": root_info.get("opaque_id") if root_info else None,
            "root": root_info,
            "credentials_redacted": bool(entry.get("credentials_redacted")) if entry else False,
            "flags": flags,
            "notes": notes,
            "manual_fallback": MANUAL_FALLBACKS[client] if needs_fallback else None,
        }

    # 5. UI (Brain Inspector)
    targets["ui"] = _diagnose_service(
        target="ui",
        transport="http-ui",
        url=ui_url,
        token=ui_token,
        explicit_root=ui_root,
        host_header=ui_host_header,
        ca_file=ui_ca_file,
        pid=pids_map.get("ui"),
        capture=captures.get("ui"),
        intended_rel=intended_rel,
        intended_root_id=intended_root_id,
        installed_version=installed_version,
        installed_stat_key=installed_stat_key,
        expected="ui" in expected,
        home=home,
        timeout=timeout,
        redact_paths=redact_paths,
    )

    # 6. HTTP (Hosted Streamable HTTP MCP)
    targets["http"] = _diagnose_service(
        target="http",
        transport="streamable-http",
        url=http_url,
        token=http_token,
        explicit_root=http_root,
        host_header=http_host_header,
        ca_file=http_ca_file,
        pid=pids_map.get("http"),
        capture=captures.get("http"),
        intended_rel=intended_rel,
        intended_root_id=intended_root_id,
        installed_version=installed_version,
        installed_stat_key=installed_stat_key,
        expected="http" in expected,
        home=home,
        timeout=timeout,
        redact_paths=redact_paths,
    )

    # Aggregate flags and exit status
    all_flags: list[dict[str, str]] = [
        {"target": "installed", "flag": f} for f in global_flags
    ]
    for name in configs.ALL_TARGETS:
        for flag in targets[name]["flags"]:
            all_flags.append({"target": name, "flag": flag})

    has_problem = any(item["flag"] in PROBLEM_FLAGS for item in all_flags)
    has_unobservable = any(item["flag"] == "unobservable_instance" for item in all_flags)

    if has_problem:
        exit_status = EXIT_PROBLEM
        overall = "mismatch_or_error"
    elif has_unobservable:
        exit_status = EXIT_UNOBSERVABLE
        overall = "unobservable_manual_check_required"
    else:
        exit_status = EXIT_OK
        overall = "verified"

    return {
        "schema_version": 1,
        "overall": overall,
        "exit_status": exit_status,
        "intended_release": intended_rel,
        "intended_root_identity": intended_root_id,
        "intended_root": intended_root_info,
        "installed": {
            **_strip_internal_binary(installed_raw),
            "path_first": path_first_shown,
            "path_shadowing": path_shadowing,
            "flags": global_flags,
        },
        "targets": targets,
        "flags": all_flags,
    }


def _diagnose_service(
    *,
    target: str,
    transport: str,
    url: str | None,
    token: str | None,
    explicit_root: str | None,
    host_header: str | None,
    ca_file: str | None,
    pid: int | None,
    capture: dict[str, Any] | None,
    intended_rel: str | None,
    intended_root_id: str | None,
    installed_version: str | None,
    installed_stat_key: tuple[int, int] | None,
    expected: bool,
    home: pathlib.Path,
    timeout: float,
    redact_paths: bool,
) -> dict[str, Any]:
    flags: list[str] = []
    notes: list[str] = []
    observed_live_version: str | None = None
    live_source: str | None = None
    live_status_info: dict[str, Any] = {}
    probe_result: dict[str, Any] | None = None
    pid_info: dict[str, Any] | None = None
    root_info: dict[str, Any] | None = None
    configured_command: str | None = None

    active = any(x is not None for x in (url, pid, capture, explicit_root))
    state = "configured" if active else "not_configured"

    if not active:
        if expected:
            _add_flag(flags, "expected_client_missing")
        return {
            "target": target,
            "label": configs.CLIENT_LABELS[target],
            "state": state,
            "config_path": None,
            "transport": transport,
            "intended_release": intended_rel,
            "installed_version": installed_version,
            "configured_command": None,
            "configured_binary_version": None,
            "configured_binary": None,
            "observed_live_version": None,
            "live_observation_source": None,
            "live_status": None,
            "process": None,
            "remote_probe": None,
            "root_identity": None,
            "root": None,
            "credentials_redacted": False,
            "flags": flags,
            "notes": [
                f"no explicit --{target}-url, --pid {target}=<pid> or --live-status {target}=<file> given (no port scanning)"
            ],
            "manual_fallback": MANUAL_FALLBACKS[target],
        }

    if explicit_root is not None:
        root_info = configs.inspect_root(
            explicit_root,
            home=home,
            intended_root_id=intended_root_id,
            source="explicit",
        )
        _evaluate_root_flags(root_info, flags)

    if url is not None:
        clean_url, _ = configs.sanitize_url(url)
        configured_command = clean_url
        if target == "ui":
            probe_result = probes.probe_ui(
                url,
                token=token,
                host_header=host_header,
                ca_file=ca_file,
                timeout=timeout,
            )
            probe_kind = "ui_api_probe"
        else:
            probe_result = probes.probe_http_mcp(
                url,
                token=token,
                host_header=host_header,
                ca_file=ca_file,
                timeout=timeout,
            )
            probe_kind = "http_mcp_probe"

        if probe_result.get("url_had_redacted_parts"):
            notes.append(
                f"URL contained credentials, query or fragment that were redacted; pass tokens via --{target}-token-env or --{target}-token-file"
            )
        if probe_result["probe_state"] == "ok":
            observed_live_version = probe_result["observed_live_version"]
            live_source = probe_kind
            live_status_info = probe_result.get("status_info") or {}
            if root_info is None and probe_result.get("remote_root_identity"):
                root_info = {
                    "opaque_id": probe_result["remote_root_identity"],
                    "basis": "remote_status_path_unobservable",
                    "relative": False,
                    "exists": None,
                    "has_config": None,
                    "config_schema": None,
                    "has_legacy_index": None,
                    "has_rewrite_index": None,
                    "matches_intended": None,
                }
                notes.append(
                    "remote `status` omits the server's local root path; pass "
                    f"--{target}-root or --pid {target}=<pid> on the host to compare local root paths"
                )
        elif probe_result["probe_state"] == "unauthorized":
            _add_flag(flags, "unauthorized_probe")
            if probe_result.get("error"):
                notes.append(probe_result["error"])
        else:
            _add_flag(flags, "inaccessible_remote")
            if probe_result.get("error"):
                notes.append(probe_result["error"])

    if pid is not None:
        pid_info = probes.inspect_pid(
            pid,
            home=home,
            intended_root_id=intended_root_id,
            configured_stat_key=None,
            installed_stat_key=installed_stat_key,
            redact_paths=redact_paths,
        )
        if configured_command is None and pid_info.get("cmdline"):
            configured_command = pid_info["cmdline"]
        configured_local_root_id = (
            root_info.get("opaque_id")
            if (root_info and root_info.get("basis") != "remote_status_path_unobservable")
            else None
        )
        _evaluate_pid_flags(
            pid_info,
            configured_root_id=configured_local_root_id,
            intended_root_id=intended_root_id,
            flags=flags,
        )
        # Prefer exact local root from PID over remote-status fingerprint when explicit_root wasn't given
        if isinstance(pid_info.get("live_root"), dict) and (
            root_info is None or root_info.get("basis") == "remote_status_path_unobservable"
        ):
            root_info = pid_info["live_root"]
            _evaluate_root_flags(root_info, flags)

    if capture is not None:
        if observed_live_version is None:
            observed_live_version = capture["observed_live_version"]
            live_source = capture["source"]
            live_status_info = capture.get("status_info") or {}

    status_ver = configs.normalize_release(live_status_info.get("status_version"))
    if observed_live_version is not None:
        if status_ver and status_ver != observed_live_version:
            _add_flag(flags, "version_mismatch")
        if intended_rel and observed_live_version != intended_rel:
            _add_flag(flags, "version_mismatch")
        if installed_version and observed_live_version != installed_version:
            _add_flag(flags, "version_mismatch")
            _add_flag(flags, "stale_process")
    elif "inaccessible_remote" not in flags and "unauthorized_probe" not in flags:
        _add_flag(flags, "unobservable_instance")
        notes.append(
            f"live {configs.CLIENT_LABELS[target]} server version was not directly observed"
        )

    needs_fallback = (
        "unobservable_instance" in flags
        or "stale_process" in flags
        or "version_mismatch" in flags
        or "unauthorized_probe" in flags
        or "inaccessible_remote" in flags
    )
    return {
        "target": target,
        "label": configs.CLIENT_LABELS[target],
        "state": state,
        "config_path": None,
        "transport": transport,
        "intended_release": intended_rel,
        "installed_version": installed_version,
        "configured_command": configured_command,
        "configured_binary_version": None,
        "configured_binary": None,
        "observed_live_version": observed_live_version,
        "live_observation_source": live_source,
        "live_status": live_status_info or None,
        "process": pid_info,
        "remote_probe": probe_result,
        "root_identity": root_info.get("opaque_id") if root_info else None,
        "root": root_info,
        "credentials_redacted": bool(
            (token is not None)
            or (probe_result is not None and probe_result.get("url_had_redacted_parts"))
        ),
        "flags": flags,
        "notes": notes,
        "manual_fallback": MANUAL_FALLBACKS[target] if needs_fallback else None,
    }
