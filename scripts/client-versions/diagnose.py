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
        "conflicting_live_evidence",
        "identity_mismatch",
        "stale_process",
        "source_build",
        "binary_mismatch",
        "binary_not_executable",
        "binary_version_error",
        "binary_digest_mismatch",
        "path_shadowing",
        "root_mismatch",
        "relative_root_path",
        "missing_root",
        "missing_root_config",
        "legacy_schema_1",
        "inaccessible_remote",
        "unauthorized_probe",
        "probe_incomplete",
        "insecure_transport",
        "missing_binary",
        "server_disabled",
        "config_parse_error",
        "expected_client_missing",
        "pid_not_running",
        "pid_unreadable",
        "no_installed_binary",
    }
)

UNOBSERVABLE_FLAGS = frozenset(
    {
        "unobservable_instance",
        "unobservable_live_root",
        "unobservable_binary_version",
    }
)

MANUAL_FALLBACKS = {
    "claude-code": (
        "In the running Claude Code session, call Exograph's `status` tool with `{}` "
        "(or run `/mcp`) and check `server.version`, `server.role` and `server.chain`. "
        "A fresh shell `exograph --version` does not inspect the running session. "
        "Pass `--live-status claude-code=<file>` and (on Linux) `--pid claude-code=<pid>` "
        "to verify both live version and live root."
    ),
    "claude-desktop": (
        "In an open Claude Desktop conversation, ask it to call Exograph's `status` tool "
        "with `{}` and inspect `server.version` and `server.chain`. After an upgrade, "
        "fully quit Claude Desktop (not just close the window) and reopen it. "
        "Pass `--live-status claude-desktop=<file>` and `--pid claude-desktop=<pid>` "
        "to verify both live version and live root."
    ),
    "cursor": (
        "Open Cursor's MCP settings to confirm the `exograph` server is active, then ask "
        "Cursor to call Exograph's `status` tool with `{}` and check `server.version` and "
        "`server.chain`. Reload MCP servers or fully restart Cursor after an upgrade. "
        "Pass `--live-status cursor=<file>` and `--pid cursor=<pid>` to verify both live "
        "version and live root."
    ),
    "codex": (
        "In an active Codex session, ask it to call Exograph's `status` tool with `{}` "
        "and check `server.version` and `server.chain`. (`codex mcp get exograph` checks "
        "saved config only, not a running session.) Start a fresh Codex session after upgrading. "
        "Pass `--live-status codex=<file>` and `--pid codex=<pid>` to verify both live "
        "version and live root."
    ),
    "ui": (
        "Pass `--ui-url http://127.0.0.1:<port>` with `--ui-token-env <VAR>` (or "
        "`--ui-token-file <PATH>`) and `--pid ui=<pid>` on the host to probe `/api/session` "
        "+ `/api/status` and verify the running root. Note: 0.1.0 has no web UI."
    ),
    "http": (
        "Pass `--http-url https://<host>/mcp` with `--http-token-env <VAR>` (or "
        "`--http-token-file <PATH>`) to run an authorized read-only MCP `initialize` + "
        "`status` probe, and `--pid http=<pid>` on the server host to establish the live "
        "root path (`status` omits local filesystem paths)."
    ),
}


def _add_flag(flags: list[str], flag: str) -> None:
    if flag not in flags:
        flags.append(flag)


def _strip_internal_status(status_info: dict[str, Any] | None) -> dict[str, Any] | None:
    if not status_info:
        return None
    return {k: v for k, v in status_info.items() if not k.startswith("_")}


def _strip_internal_probe(probe_res: dict[str, Any] | None) -> dict[str, Any] | None:
    if not probe_res:
        return None
    out = dict(probe_res)
    if isinstance(out.get("status_info"), dict):
        out["status_info"] = _strip_internal_status(out["status_info"]) or {}
    return out


def _strip_internal_binary(binary: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in binary.items() if k != "stat_key"}


def _evaluate_binary_flags(
    bin_raw: dict[str, Any],
    *,
    intended_rel: str | None,
    installed_version: str | None,
    installed_stat_key: tuple[int, int] | None,
    flags: list[str],
    is_installed_binary: bool,
) -> None:
    if not bin_raw["exists"]:
        _add_flag(flags, "no_installed_binary" if is_installed_binary else "missing_binary")
        return
    if not bin_raw["executable"]:
        _add_flag(flags, "binary_not_executable")
    if bin_raw["sha256_matches_expected"] is False:
        _add_flag(flags, "binary_digest_mismatch")
    if bin_raw["is_source_build"]:
        _add_flag(flags, "source_build")
    if not is_installed_binary:
        if (
            installed_stat_key is not None
            and bin_raw.get("stat_key") is not None
            and bin_raw["stat_key"] != installed_stat_key
        ):
            _add_flag(flags, "binary_mismatch")

    vstate = bin_raw.get("version_state")
    if vstate == "exec_error":
        _add_flag(flags, "binary_version_error")
    elif vstate == "unexecuted":
        _add_flag(flags, "unobservable_binary_version")
    elif vstate == "ok":
        ver = bin_raw["version"]
        if intended_rel and ver and ver != intended_rel:
            _add_flag(flags, "version_mismatch")
        elif not is_installed_binary and installed_version and ver and ver != installed_version:
            _add_flag(flags, "version_mismatch")


def _evaluate_root_flags(root_info: dict[str, Any] | None, flags: list[str]) -> None:
    if root_info is None:
        return
    if root_info.get("relative"):
        _add_flag(flags, "relative_root_path")
        return
    if root_info.get("basis") in (
        "unknown_launch_environment",
        "live_env_unreadable",
        "live_env_unavailable",
    ):
        _add_flag(flags, "unobservable_live_root")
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
        _evaluate_root_flags(live_root, flags)
        live_id = live_root.get("opaque_id")
        if configured_root_id is not None and live_id is not None and live_id != configured_root_id:
            _add_flag(flags, "stale_process")
            _add_flag(flags, "root_mismatch")


def _record_probe_outcome(
    probe_res: dict[str, Any], flags: list[str], notes: list[str]
) -> None:
    pstate = probe_res["probe_state"]
    if pstate == "ok":
        return
    if pstate == "unauthorized":
        _add_flag(flags, "unauthorized_probe")
    elif pstate == "partial_error":
        _add_flag(flags, "probe_incomplete")
    elif probe_res.get("error_code") == "insecure_transport":
        _add_flag(flags, "insecure_transport")
    else:
        _add_flag(flags, "inaccessible_remote")
    if probe_res.get("error"):
        notes.append(probe_res["error"])


def diagnose(
    *,
    intended_release: str | None,
    intended_root: str | None,
    binary_path: str | None,
    expected_sha256: str | None = None,
    home: pathlib.Path,
    os_name: str,
    path_env: str | None,
    claude_config_dir: pathlib.Path | None = None,
    codex_home: pathlib.Path | None = None,
    client_config_overrides: dict[str, pathlib.Path] | None = None,
    server_name: str = "exograph",
    ui_url: str | None = None,
    ui_token: str | None = None,
    ui_host_header: str | None = None,
    ui_ca_file: str | None = None,
    http_url: str | None = None,
    http_token: str | None = None,
    http_host_header: str | None = None,
    http_ca_file: str | None = None,
    pids: dict[str, int] | None = None,
    live_status_captures: dict[str, dict[str, Any]] | None = None,
    client_tokens: dict[str, str] | None = None,
    probe_configured_remotes: bool = False,
    allow_exec_configured: bool = False,
    expected_clients: set[str] | None = None,
    allow_exec: bool = True,
    timeout: float = 5.0,
    redact_paths: bool = False,
    install_dir: pathlib.Path | None = None,
) -> dict[str, Any]:
    """Run read-only version and root diagnostics across all 6 Exograph targets."""
    intended_rel = configs.normalize_release(intended_release)
    overrides = client_config_overrides or {}
    pids_map = pids or {}
    captures = live_status_captures or {}
    tokens_by_client = client_tokens or {}
    expected = expected_clients or set()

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

    # Installed binary inspection (operator-authorized binary)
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
        authorized_stat_keys=None,
        expected_sha256=expected_sha256,
        timeout=timeout,
        redact_paths=redact_paths,
    )
    installed_stat_key = installed_raw.get("stat_key")
    installed_version = installed_raw.get("version")

    global_flags: list[str] = []
    _evaluate_binary_flags(
        installed_raw,
        intended_rel=intended_rel,
        installed_version=installed_version,
        installed_stat_key=installed_stat_key,
        flags=global_flags,
        is_installed_binary=True,
    )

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

    _evaluate_root_flags(intended_root_info, global_flags)

    # Only execute configured client binaries matching the installed binary's inode unless opted in
    auth_keys: set[tuple[int, int]] | None = None
    if not allow_exec_configured:
        auth_keys = {installed_stat_key} if installed_stat_key is not None else set()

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
        configured_root_info: dict[str, Any] | None = None
        observed_live_root_info: dict[str, Any] | None = None
        observed_live_version: str | None = None
        live_source: str | None = None
        live_status_info: dict[str, Any] = {}
        endpoint_probe: dict[str, Any] | None = None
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
            is_enabled = bool(entry["enabled"])
            if not is_enabled:
                _add_flag(flags, "server_disabled")
                notes.append("server entry is disabled in client config")

            if entry["command"] is not None:
                parsed = entry.get("parsed_args") or {}
                raw_root = parsed.get("root")
                root_source = "arg"
                if raw_root is None and entry.get("env_root") is not None:
                    raw_root = entry["env_root"]
                    root_source = "env"
                elif raw_root is None:
                    root_source = "home"
                configured_root_info = configs.inspect_root(
                    raw_root,
                    home=home,
                    default_root=home / "exograph",
                    intended_root_id=intended_root_id,
                    source=root_source,
                )
                cfg_root_label = (
                    f"<{configured_root_info['opaque_id']}>"
                    if configured_root_info.get("opaque_id")
                    else None
                )
                configured_command = configs.sanitize_command_line(
                    entry["raw_command"],
                    entry["raw_args"],
                    home=home,
                    redact_paths=redact_paths,
                    root_opaque_label=cfg_root_label,
                )
                _evaluate_root_flags(configured_root_info, flags)

                # NEVER execute disabled client entries!
                bin_raw = configs.inspect_binary(
                    entry["command"],
                    home=home,
                    path_env=path_env,
                    allow_exec=allow_exec and is_enabled,
                    authorized_stat_keys=auth_keys,
                    expected_sha256=expected_sha256,
                    timeout=timeout,
                    redact_paths=redact_paths,
                )
                configured_stat_key = bin_raw.get("stat_key")
                configured_binary = _strip_internal_binary(bin_raw)
                if is_enabled:
                    _evaluate_binary_flags(
                        bin_raw,
                        intended_rel=intended_rel,
                        installed_version=installed_version,
                        installed_stat_key=installed_stat_key,
                        flags=flags,
                        is_installed_binary=False,
                    )

            elif entry["remote_url_raw"] is not None:
                configured_command = entry["remote_url"]
                if not is_enabled:
                    notes.append("disabled remote server entry was not probed")
                elif transport == "sse":
                    notes.append(
                        "legacy SSE transport declared; Streamable HTTP probe skipped (use client status capture)"
                    )
                elif probe_configured_remotes:
                    # Only use an operator-authorized token for this client, NEVER read arbitrary config env vars!
                    tok = tokens_by_client.get(client)
                    if tok is None and entry.get("bearer_token_env_var"):
                        notes.append(
                            f"config names bearer_token_env_var={entry['bearer_token_env_var']}; "
                            f"not read automatically (pass --client-token-env {client}=<VAR> to authorize)"
                        )
                    endpoint_probe = probes.probe_http_mcp(
                        entry["remote_url_raw"],
                        token=tok,
                        timeout=timeout,
                    )
                    _record_probe_outcome(endpoint_probe, flags, notes)
                    # Endpoint probe reflects a NEW connection from this tool, NOT the client's existing session!
                    ep_ver = endpoint_probe.get("observed_live_version")
                    ep_status_ver = (endpoint_probe.get("status_info") or {}).get("status_version")
                    if ep_ver and ep_status_ver and ep_ver != ep_status_ver:
                        _add_flag(flags, "conflicting_live_evidence")
                        _add_flag(flags, "version_mismatch")
                    if ep_ver and intended_rel and ep_ver != intended_rel:
                        _add_flag(flags, "version_mismatch")
                    elif ep_ver and installed_version and ep_ver != installed_version:
                        _add_flag(flags, "version_mismatch")
                    notes.append(
                        "endpoint probe opened a fresh connection; it cannot prove which backend serves an already-open client session"
                    )
                else:
                    notes.append(
                        "remote MCP server configured; pass --probe-configured-remotes with "
                        f"--client-token-env {client}=<VAR> to probe the endpoint"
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
                configured_root_id=(
                    configured_root_info.get("opaque_id") if configured_root_info else None
                ),
                intended_root_id=intended_root_id,
                flags=flags,
            )
            if isinstance(pid_info.get("live_root"), dict):
                observed_live_root_info = pid_info["live_root"]

        # Optional operator-captured live client `status` output (manual introspection fallback)
        capture = captures.get(client)
        if capture is not None:
            observed_live_version = capture["observed_live_version"]
            live_source = capture["source"]
            live_status_info = capture.get("status_info") or {}

            # Verify capture delegation chain against configured identity if both are known
            expected_chain = entry.get("expected_chain") if isinstance(entry, dict) else None
            observed_chain = live_status_info.get("_raw_chain")
            if expected_chain is not None and observed_chain is not None:
                if observed_chain != expected_chain:
                    _add_flag(flags, "identity_mismatch")
                    notes.append(
                        "captured live `status` chain does not match the client's configured --as/--for identity"
                    )
                    live_status_info["chain_matches_configured"] = False
                else:
                    live_status_info["chain_matches_configured"] = True

            # Check for contradiction between endpoint probe and client session capture
            if endpoint_probe is not None:
                ep_ver = endpoint_probe.get("observed_live_version")
                if ep_ver is not None and ep_ver != observed_live_version:
                    _add_flag(flags, "conflicting_live_evidence")
                    _add_flag(flags, "version_mismatch")

        # Compare observed live client-session version against intended release and disk binaries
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
            if (
                "inaccessible_remote" not in flags
                and "unauthorized_probe" not in flags
                and "insecure_transport" not in flags
            ):
                _add_flag(flags, "unobservable_instance")
                notes.append(
                    "running client MCP server version was not directly observed; a fresh CLI `--version` check only reflects disk"
                )

        # Live root verification: saved config alone CANNOT prove which root a running client uses!
        live_root_id = (
            observed_live_root_info.get("opaque_id") if observed_live_root_info else None
        )
        live_root_verified = bool(
            live_root_id is not None
            and observed_live_root_info is not None
            and observed_live_root_info.get("matches_intended") is True
        )
        if state == "configured" and (entry is not None and entry["enabled"]):
            if live_root_id is None:
                _add_flag(flags, "unobservable_live_root")
                notes.append(
                    "running client's live memory root was not independently observed (`status` omits local paths; pass --pid on Linux to inspect the running process)"
                )

        effective_root_info = (
            observed_live_root_info
            if (observed_live_root_info and observed_live_root_info.get("opaque_id"))
            else configured_root_info
        )
        needs_fallback = any(
            f in flags
            for f in (
                "unobservable_instance",
                "unobservable_live_root",
                "stale_process",
                "version_mismatch",
                "conflicting_live_evidence",
                "identity_mismatch",
                "unauthorized_probe",
                "inaccessible_remote",
                "probe_incomplete",
            )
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
            "observed_endpoint_version": (
                endpoint_probe.get("observed_live_version") if endpoint_probe else None
            ),
            "live_observation_source": live_source,
            "live_status": _strip_internal_status(live_status_info),
            "process": pid_info,
            "endpoint_probe": _strip_internal_probe(endpoint_probe),
            "configured_root_identity": (
                configured_root_info.get("opaque_id") if configured_root_info else None
            ),
            "observed_live_root_identity": live_root_id,
            "root_identity_verified_live": live_root_verified,
            "root_identity": effective_root_info.get("opaque_id") if effective_root_info else None,
            "root": effective_root_info,
            "configured_root": configured_root_info,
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

    all_flags: list[dict[str, str]] = [
        {"target": "installed", "flag": f} for f in global_flags
    ]
    for name in configs.ALL_TARGETS:
        for flag in targets[name]["flags"]:
            all_flags.append({"target": name, "flag": flag})

    has_problem = any(item["flag"] in PROBLEM_FLAGS for item in all_flags)
    has_unobservable = any(item["flag"] in UNOBSERVABLE_FLAGS for item in all_flags)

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
    observed_versions: list[tuple[str, str]] = []
    live_status_info: dict[str, Any] = {}
    probe_result: dict[str, Any] | None = None
    pid_info: dict[str, Any] | None = None
    observed_live_root_info: dict[str, Any] | None = None
    configured_command: str | None = None
    remote_status_fingerprint: str | None = None

    active = any(x is not None for x in (url, pid, capture))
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
            "observed_endpoint_version": None,
            "live_observation_source": None,
            "live_status": None,
            "process": None,
            "endpoint_probe": None,
            "configured_root_identity": None,
            "observed_live_root_identity": None,
            "root_identity_verified_live": False,
            "root_identity": None,
            "root": None,
            "remote_status_fingerprint": None,
            "credentials_redacted": False,
            "flags": flags,
            "notes": [
                f"no explicit --{target}-url, --pid {target}=<pid> or --live-status {target}=<file> given (no port scanning)"
            ],
            "manual_fallback": MANUAL_FALLBACKS[target],
        }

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
        _record_probe_outcome(probe_result, flags, notes)
        if probe_result.get("observed_live_version"):
            observed_versions.append((probe_kind, probe_result["observed_live_version"]))
        p_status = probe_result.get("status_info") or {}
        if p_status.get("status_version"):
            observed_versions.append((f"{probe_kind}:status", p_status["status_version"]))
        if p_status:
            live_status_info = p_status
        remote_status_fingerprint = probe_result.get("remote_status_fingerprint")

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
        _evaluate_pid_flags(
            pid_info,
            configured_root_id=None,
            intended_root_id=intended_root_id,
            flags=flags,
        )
        if isinstance(pid_info.get("live_root"), dict):
            observed_live_root_info = pid_info["live_root"]

    if capture is not None:
        observed_versions.append((capture["source"], capture["observed_live_version"]))
        if not live_status_info:
            live_status_info = capture.get("status_info") or {}

    # Retain and cross-check EVERY supplied live version observation
    distinct_versions = {ver for _, ver in observed_versions}
    if len(distinct_versions) > 1:
        _add_flag(flags, "conflicting_live_evidence")
        _add_flag(flags, "version_mismatch")
        notes.append(
            "conflicting live versions observed: "
            + ", ".join(f"{src}={ver}" for src, ver in observed_versions)
        )

    observed_live_version = observed_versions[0][1] if observed_versions else None
    live_source = observed_versions[0][0] if observed_versions else None

    for _, ver in observed_versions:
        if intended_rel and ver != intended_rel:
            _add_flag(flags, "version_mismatch")
        if installed_version and ver != installed_version:
            _add_flag(flags, "version_mismatch")
            _add_flag(flags, "stale_process")

    if not observed_versions and not any(
        f in flags
        for f in ("inaccessible_remote", "unauthorized_probe", "insecure_transport")
    ):
        _add_flag(flags, "unobservable_instance")
        notes.append(
            f"live {configs.CLIENT_LABELS[target]} server version was not directly observed"
        )

    live_root_id = (
        observed_live_root_info.get("opaque_id") if observed_live_root_info else None
    )
    live_root_verified = bool(
        live_root_id is not None
        and observed_live_root_info is not None
        and observed_live_root_info.get("matches_intended") is True
    )
    if live_root_id is None:
        if not any(
            f in flags
            for f in ("inaccessible_remote", "unauthorized_probe", "insecure_transport")
        ):
            _add_flag(flags, "unobservable_live_root")
            notes.append(
                f"live {configs.CLIENT_LABELS[target]} memory root path was not independently observed "
                f"(`status` omits local filesystem paths; pass --pid {target}=<pid> on the server host)"
            )

    needs_fallback = any(
        f in flags
        for f in (
            "unobservable_instance",
            "unobservable_live_root",
            "stale_process",
            "version_mismatch",
            "conflicting_live_evidence",
            "unauthorized_probe",
            "inaccessible_remote",
            "probe_incomplete",
            "insecure_transport",
        )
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
        "observed_endpoint_version": (
            probe_result.get("observed_live_version") if probe_result else None
        ),
        "live_observation_source": live_source,
        "live_status": _strip_internal_status(live_status_info),
        "process": pid_info,
        "endpoint_probe": _strip_internal_probe(probe_result),
        "configured_root_identity": None,
        "observed_live_root_identity": live_root_id,
        "root_identity_verified_live": live_root_verified,
        "root_identity": live_root_id,
        "root": observed_live_root_info,
        "remote_status_fingerprint": remote_status_fingerprint,
        "credentials_redacted": bool(
            (token is not None)
            or (probe_result is not None and probe_result.get("url_had_redacted_parts"))
        ),
        "flags": flags,
        "notes": notes,
        "manual_fallback": MANUAL_FALLBACKS[target] if needs_fallback else None,
    }
