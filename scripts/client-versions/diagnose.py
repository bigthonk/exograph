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
        "pid_target_mismatch",
        "stale_process",
        "source_build",
        "binary_mismatch",
        "binary_not_executable",
        "binary_version_error",
        "binary_digest_mismatch",
        "binary_digest_unreadable",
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
        "live_config_error",
        "partial_status_answer",
        "missing_binary",
        "server_disabled",
        "invalid_server_config",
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
        "unobservable_process_exe",
        "uncorrelated_stdio_evidence",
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


def _strip_internal_pid(pid_info: dict[str, Any] | None) -> dict[str, Any] | None:
    if not pid_info:
        return None
    return {k: v for k, v in pid_info.items() if not k.startswith("_")}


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
    if bin_raw.get("sha256_unreadable"):
        _add_flag(flags, "binary_digest_unreadable")
    elif bin_raw["sha256_matches_expected"] is False:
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
        "different_mount_namespace",
        "different_fs_root",
        "mount_or_root_unreadable",
        "mount_namespace_unreadable",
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


def _evaluate_status_health(
    status_info: dict[str, Any] | None, flags: list[str], notes: list[str]
) -> None:
    if not isinstance(status_info, dict):
        return
    if status_info.get("has_config_error"):
        _add_flag(flags, "live_config_error")
        notes.append(
            "running server reported `server.config_error`; on-disk exograph.toml is not in force"
        )
    if status_info.get("partial_answer"):
        _add_flag(flags, "partial_status_answer")
        notes.append("running server returned a truncated `status` answer (`cut=true`)")


def _pid_compatible_with_target(
    target: str,
    pid_info: dict[str, Any],
    *,
    client_transport: str | None = None,
    expected_peer_ip: str | None = None,
    expected_peer_port: int | None = None,
    expected_url_port: int | None = None,
    expected_url_is_loopback: bool = False,
    expected_chain: list[str] | None = None,
) -> tuple[str, str | None]:
    """Verify the inspected PID corresponds to `target`'s expected transport, identity and socket.

    Returns `(status, reason)` where status is `"ok"`, `"mismatch"`, or `"uncorrelatable"`.
    """
    mode = pid_info.get("transport_mode")
    if target == "http":
        if mode not in ("http", "http_ui"):
            return (
                "mismatch",
                f"PID {pid_info['pid']} is running mode `{mode}`, not an HTTP MCP server (`serve --http`)",
            )
    elif target == "ui":
        if mode not in ("ui", "http_ui"):
            return (
                "mismatch",
                f"PID {pid_info['pid']} is running mode `{mode}`, not a UI server (`ui` or `serve --http --ui`)",
            )
    else:
        if client_transport in ("streamable-http", "sse"):
            return (
                "mismatch",
                f"client `{target}` is configured for remote `{client_transport}`; a local PID cannot certify a remote connection",
            )
        if mode != "stdio":
            return (
                "mismatch",
                f"PID {pid_info['pid']} is running mode `{mode}`, not a stdio MCP server (`serve`)",
            )
        pid_chain = pid_info.get("_pid_chain")
        if expected_chain is not None:
            if pid_chain is None:
                return (
                    "mismatch",
                    f"PID {pid_info['pid']} has no --as/--for identity flags, but client config expects an identity chain",
                )
            if pid_chain != expected_chain:
                return (
                    "mismatch",
                    f"PID {pid_info['pid']} identity chain does not match client's configured --as/--for",
                )

    # Check whether endpoint-to-PID correlation is even possible BEFORE comparing ports!
    if target in ("http", "ui") and expected_url_port is not None:
        if not expected_url_is_loopback:
            return (
                "uncorrelatable",
                f"probed {target} URL is non-loopback; local PID {pid_info['pid']} cannot be positively correlated to a remote endpoint",
            )
        if pid_info.get("same_net_namespace") is not True:
            return (
                "uncorrelatable",
                f"PID {pid_info['pid']} network namespace differs or is unreadable; cannot correlate listening socket",
            )

        explicit_port = pid_info.get("explicit_port")
        if explicit_port is not None and explicit_port != expected_url_port:
            return (
                "mismatch",
                f"PID {pid_info['pid']} binds port {explicit_port}, which differs from probed URL port {expected_url_port}",
            )

        if pid_info.get("listening_sockets_checked") and expected_peer_ip and expected_peer_port:
            raw_sockets = pid_info.get("_listening_sockets_raw") or []
            if (expected_peer_ip, expected_peer_port) in raw_sockets:
                return "ok", None
            # Wildcard bind on matching port could be shadowed by a more-specific loopback bind
            if any(
                pt == expected_peer_port and ip in ("0.0.0.0", "::")
                for ip, pt in raw_sockets
            ):
                return (
                    "uncorrelatable",
                    f"PID {pid_info['pid']} listens on a wildcard address for port {expected_peer_port}; exact loopback address ownership cannot be proven",
                )
            return (
                "mismatch",
                f"PID {pid_info['pid']} is not listening on connected peer {expected_peer_ip}:{expected_peer_port}",
            )
        return (
            "uncorrelatable",
            f"cannot verify whether PID {pid_info['pid']} owns listening socket for port {expected_url_port} on this platform",
        )
    return "ok", None


def _evaluate_pid_flags(
    target: str,
    pid_info: dict[str, Any],
    *,
    client_transport: str | None = None,
    configured_root_id: str | None,
    intended_root_id: str | None,
    expected_peer_ip: str | None = None,
    expected_peer_port: int | None = None,
    expected_url_port: int | None,
    expected_url_is_loopback: bool = False,
    expected_chain: list[str] | None,
    flags: list[str],
    notes: list[str],
) -> bool:
    """Evaluate PID flags and return True only if this PID is positively correlated with `target`."""
    state = pid_info.get("state")
    if state == "not_running":
        _add_flag(flags, "pid_not_running")
        return False
    if state in ("unreadable", "invalid_pid"):
        _add_flag(flags, "pid_unreadable")
        return False

    compat_status, reason = _pid_compatible_with_target(
        target,
        pid_info,
        client_transport=client_transport,
        expected_peer_ip=expected_peer_ip,
        expected_peer_port=expected_peer_port,
        expected_url_port=expected_url_port,
        expected_url_is_loopback=expected_url_is_loopback,
        expected_chain=expected_chain,
    )
    if compat_status == "mismatch":
        _add_flag(flags, "pid_target_mismatch")
        if reason:
            notes.append(reason)
        return False
    if compat_status == "uncorrelatable":
        _add_flag(flags, "unobservable_live_root")
        if reason:
            notes.append(reason)
        return False

    if pid_info.get("exe_deleted"):
        _add_flag(flags, "stale_process")
    if pid_info.get("exe_matches_configured") is False:
        _add_flag(flags, "stale_process")
    if pid_info.get("exe_matches_installed") is False:
        _add_flag(flags, "stale_process")
    if not pid_info.get("exe_identity_checked") or pid_info.get("exe_matches_installed") is None:
        if not pid_info.get("exe_deleted") and pid_info.get("exe_matches_installed") is not False:
            _add_flag(flags, "unobservable_process_exe")
            notes.append(
                f"PID {pid_info['pid']} running executable identity could not be verified against the installed binary"
            )
    if pid_info.get("exe_is_source_build"):
        _add_flag(flags, "source_build")

    live_root = pid_info.get("live_root")
    if isinstance(live_root, dict):
        _evaluate_root_flags(live_root, flags)
        live_id = live_root.get("opaque_id")
        if configured_root_id is not None and live_id is not None and live_id != configured_root_id:
            _add_flag(flags, "stale_process")
            _add_flag(flags, "root_mismatch")
    return True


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
    pids: dict[str, list[int]] | None = None,
    live_status_captures: dict[str, list[dict[str, Any]]] | None = None,
    client_tokens: dict[str, str] | None = None,
    allow_unauthenticated_clients: set[str] | None = None,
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
    captures_map = live_status_captures or {}
    tokens_by_client = client_tokens or {}
    unauth_clients = allow_unauthenticated_clients or set()
    expected = expected_clients or set()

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

    # Installed binary: ONLY explicit `--binary` or explicit default release location (`~/.local/bin/exograph`).
    if binary_path is not None:
        chosen_binary = binary_path
    else:
        found_default = configs.default_installed_binary(home=home, install_dir=install_dir)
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
    if not installed_raw["exists"] and path_first_shown is not None:
        installed_raw["version_note"] = (
            f"no binary at default install location; pass --binary {path_first_shown} to authorize inspecting PATH binary"
        )

    _evaluate_root_flags(intended_root_info, global_flags)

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
        is_enabled = bool(entry.get("enabled")) if isinstance(entry, dict) else False
        client_pids = pids_map.get(client, [])
        client_captures = captures_map.get(client, [])
        client_active = (state == "configured" and is_enabled) or bool(client_pids) or bool(client_captures)

        transport = "none"
        configured_command: str | None = None
        configured_binary: dict[str, Any] | None = None
        configured_stat_key: tuple[int, int] | None = None
        configured_root_info: dict[str, Any] | None = None
        expected_chain: list[str] | None = None
        endpoint_probe: dict[str, Any] | None = None

        if state == "config_parse_error":
            _add_flag(flags, "config_parse_error")
            if cfg.get("error"):
                notes.append(cfg["error"])
        elif state in ("client_missing", "not_configured"):
            if client in expected:
                _add_flag(flags, "expected_client_missing")
            if client_pids or client_captures:
                notes.append(
                    "live evidence was supplied for a client with no saved exograph config entry"
                )
        elif state == "configured" and isinstance(entry, dict):
            transport = entry["transport"]
            expected_chain = entry.get("expected_chain")
            if not is_enabled:
                _add_flag(flags, "server_disabled")
                notes.append("server entry is disabled in client config")

            if entry.get("opaque_wrapper"):
                configured_command = configs.sanitize_command_line(
                    entry["raw_command"], entry["raw_args"], home=home, redact_paths=redact_paths
                )
                if is_enabled:
                    _add_flag(flags, "invalid_server_config")
                    notes.append(
                        "env wrapper uses flags (such as -S/-C) that cannot be resolved safely without executing it"
                    )
            elif entry["command"] is not None:
                parsed = entry.get("parsed_args") or {}
                raw_root = parsed.get("root")
                root_source = "arg"
                if raw_root is None and entry.get("env_root") is not None:
                    raw_root = entry["env_root"]
                    root_source = "env"
                elif raw_root is None:
                    root_source = "home"
                if entry.get("home_unset"):
                    launch_home: pathlib.Path | None = None
                elif entry.get("env_home") is not None:
                    launch_home = pathlib.Path(entry["env_home"])
                else:
                    launch_home = home
                configured_root_info = configs.inspect_root(
                    raw_root,
                    home=launch_home,
                    default_root=(launch_home / "exograph") if launch_home is not None else None,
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

                if entry.get("env_path") is not None:
                    effective_path: str | None = entry["env_path"]
                elif entry.get("path_unset") or entry.get("cleared_env"):
                    effective_path = ""
                else:
                    effective_path = path_env
                bin_raw = configs.inspect_binary(
                    entry["command"],
                    home=home,
                    path_env=effective_path,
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
                    if parsed.get("subcommand") != "serve" or parsed.get("is_http"):
                        _add_flag(flags, "invalid_server_config")
                        notes.append(
                            "configured local assistant command does not launch a stdio MCP server (expected `serve` without `--http`)"
                        )
                    if entry.get("chain_error"):
                        _add_flag(flags, "invalid_server_config")
                        notes.append(f"configured identity flags invalid: {entry['chain_error']}")

            elif entry["remote_url_raw"] is not None:
                configured_command = entry["remote_url"]
                if not is_enabled:
                    notes.append("disabled remote server entry was not probed")
                elif transport == "sse":
                    notes.append(
                        "legacy SSE transport declared; Streamable HTTP probe skipped (use client status capture)"
                    )
                elif probe_configured_remotes:
                    tok = tokens_by_client.get(client)
                    if tok is None and client not in unauth_clients:
                        notes.append(
                            f"configured remote not probed without explicit authorization "
                            f"(pass --client-token-env {client}=<VAR>, --client-token-file {client}=<PATH>, "
                            f"or --allow-unauthenticated-probe {client})"
                        )
                    else:
                        endpoint_probe = probes.probe_http_mcp(
                            entry["remote_url_raw"],
                            token=tok,
                            timeout=timeout,
                        )
                        _record_probe_outcome(endpoint_probe, flags, notes)
                        _evaluate_status_health(endpoint_probe.get("status_info"), flags, notes)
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
            else:
                # Entry exists (`{}`) with neither command nor URL!
                if is_enabled:
                    _add_flag(flags, "invalid_server_config")
                    notes.append("server entry defines neither a local `command` nor a remote `url`")

        # Inspect ALL supplied explicit PIDs for this client
        pid_infos: list[dict[str, Any]] = []
        valid_live_roots: list[dict[str, Any]] = []
        for pid_val in client_pids:
            p_info = probes.inspect_pid(
                pid_val,
                home=home,
                intended_root_id=intended_root_id,
                configured_stat_key=configured_stat_key,
                installed_stat_key=installed_stat_key,
                redact_paths=redact_paths,
            )
            compatible = _evaluate_pid_flags(
                client,
                p_info,
                client_transport=transport,
                configured_root_id=(
                    configured_root_info.get("opaque_id") if configured_root_info else None
                ),
                intended_root_id=intended_root_id,
                expected_url_port=None,
                expected_url_is_loopback=False,
                expected_chain=expected_chain,
                flags=flags,
                notes=notes,
            )
            pid_infos.append(p_info)
            if compatible and isinstance(p_info.get("live_root"), dict) and p_info["live_root"].get("opaque_id"):
                valid_live_roots.append(p_info["live_root"])

        distinct_live_root_ids = {r["opaque_id"] for r in valid_live_roots}
        if len(distinct_live_root_ids) > 1:
            _add_flag(flags, "conflicting_live_evidence")
            _add_flag(flags, "root_mismatch")
            notes.append("multiple supplied PIDs report different live memory roots")
        observed_live_root_info = valid_live_roots[0] if len(distinct_live_root_ids) == 1 else None

        # Evaluate ALL supplied live `status` captures for this client
        observed_versions: list[tuple[str, str]] = []
        observed_chains: list[list[str]] = []
        observed_principals: set[str] = set()
        if endpoint_probe is not None:
            ep_p = (endpoint_probe.get("status_info") or {}).get("_raw_principal")
            if isinstance(ep_p, str):
                observed_principals.add(ep_p)
            ep_c = (endpoint_probe.get("status_info") or {}).get("_raw_chain")
            if isinstance(ep_c, list):
                observed_chains.append(ep_c)
        live_status_info: dict[str, Any] = {}
        for idx_cap, cap in enumerate(client_captures):
            src_label = cap["source"] if len(client_captures) == 1 else f"{cap['source']}[{idx_cap}]"
            observed_versions.append((src_label, cap["observed_live_version"]))
            cap_status = dict(cap.get("status_info") or {})
            _evaluate_status_health(cap_status, flags, notes)
            obs_principal = cap_status.get("_raw_principal")
            if isinstance(obs_principal, str):
                observed_principals.add(obs_principal)
            obs_chain = cap_status.get("_raw_chain")
            if expected_chain is not None:
                if obs_chain is None:
                    _add_flag(flags, "identity_mismatch")
                    notes.append(
                        "captured live `status` omitted `server.chain`, but configured command specifies an identity chain"
                    )
                    cap_status["chain_matches_configured"] = False
                elif obs_chain != expected_chain:
                    _add_flag(flags, "identity_mismatch")
                    notes.append(
                        "captured live `status` chain does not match the client's configured --as/--for identity"
                    )
                    cap_status["chain_matches_configured"] = False
                else:
                    cap_status["chain_matches_configured"] = True
            if obs_chain is not None:
                observed_chains.append(obs_chain)
            if not live_status_info:
                live_status_info = cap_status

        if len({tuple(c) for c in observed_chains}) > 1 or len(observed_principals) > 1:
            _add_flag(flags, "conflicting_live_evidence")
            _add_flag(flags, "identity_mismatch")

        # Cross-check endpoint probe against client captures
        if endpoint_probe is not None and endpoint_probe.get("observed_live_version"):
            ep_v = endpoint_probe["observed_live_version"]
            for _, cap_v in observed_versions:
                if cap_v != ep_v:
                    _add_flag(flags, "conflicting_live_evidence")
                    _add_flag(flags, "version_mismatch")

        distinct_versions = {v for _, v in observed_versions}
        if len(distinct_versions) > 1:
            _add_flag(flags, "conflicting_live_evidence")
            _add_flag(flags, "version_mismatch")
            notes.append(
                "conflicting live capture versions: "
                + ", ".join(f"{src}={ver}" for src, ver in observed_versions)
            )

        observed_live_version = observed_versions[0][1] if observed_versions else None
        live_source = observed_versions[0][0] if observed_versions else None

        for _, ver in observed_versions:
            if intended_rel and ver != intended_rel:
                _add_flag(flags, "version_mismatch")
            cfg_ver = configured_binary.get("version") if configured_binary else None
            if cfg_ver and ver != cfg_ver:
                _add_flag(flags, "version_mismatch")
                _add_flag(flags, "stale_process")
            elif installed_version and ver != installed_version:
                _add_flag(flags, "version_mismatch")
                _add_flag(flags, "stale_process")

        if client_active and not observed_versions:
            if not any(
                f in flags
                for f in ("inaccessible_remote", "unauthorized_probe", "insecure_transport")
            ):
                _add_flag(flags, "unobservable_instance")
                notes.append(
                    "running client MCP server version was not directly observed; a fresh CLI `--version` check only reflects disk"
                )

        # Stdio PID + manual status capture cannot be cryptographically correlated across a private stdio pipe;
        # always report operator-asserted pairing honestly instead of claiming verified session binding.
        pairing_trust: str | None = None
        if client_pids and client_captures:
            pairing_trust = "operator_asserted"
            _add_flag(flags, "uncorrelated_stdio_evidence")
            notes.append(
                "stdio `--pid` and manual `--live-status` capture cannot be independently correlated across a private client stdio pipe (pairing is operator-asserted)"
            )

        live_root_id = (
            observed_live_root_info.get("opaque_id") if observed_live_root_info else None
        )
        # Never claim `root_identity_verified_live` for an assistant client whose stdio pipe cannot be correlated!
        live_root_verified = False
        if client_active and live_root_id is None:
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
                "unobservable_process_exe",
                "uncorrelated_stdio_evidence",
                "stale_process",
                "version_mismatch",
                "conflicting_live_evidence",
                "identity_mismatch",
                "pid_target_mismatch",
                "unauthorized_probe",
                "inaccessible_remote",
                "probe_incomplete",
                "insecure_transport",
            )
        )
        clean_pids = [_strip_internal_pid(p) for p in pid_infos]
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
            "pairing_trust": pairing_trust,
            "live_status": _strip_internal_status(live_status_info),
            "process": clean_pids[0] if len(clean_pids) == 1 else (clean_pids or None),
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
        pid_list=pids_map.get("ui", []),
        capture_list=captures_map.get("ui", []),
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
        pid_list=pids_map.get("http", []),
        capture_list=captures_map.get("http", []),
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
    any_active_target = any(
        targets[name]["state"] == "configured"
        or bool(pids_map.get(name))
        or bool(captures_map.get(name))
        for name in configs.ALL_TARGETS
    )

    if has_problem:
        exit_status = EXIT_PROBLEM
        overall = "mismatch_or_error"
    elif has_unobservable:
        exit_status = EXIT_UNOBSERVABLE
        overall = "unobservable_manual_check_required"
    elif not any_active_target:
        exit_status = EXIT_UNOBSERVABLE
        overall = "no_active_targets"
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
    pid_list: list[int],
    capture_list: list[dict[str, Any]],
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
    configured_command: str | None = None
    remote_status_fingerprint: str | None = None
    expected_url_port: int | None = None
    expected_url_is_loopback = False
    expected_peer_ip: str | None = None
    expected_peer_port: int | None = None
    observed_principals: set[str] = set()
    observed_chains: list[list[str]] = []

    active = (url is not None) or bool(pid_list) or bool(capture_list)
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

        expected_url_port = probe_result.get("url_port")
        expected_url_is_loopback = bool(probe_result.get("url_host_is_loopback"))
        expected_peer_ip = probe_result.get("connected_peer_ip")
        expected_peer_port = probe_result.get("connected_peer_port")
        if probe_result.get("url_had_redacted_parts"):
            notes.append(
                f"URL contained credentials, query or fragment that were redacted; pass tokens via --{target}-token-env or --{target}-token-file"
            )
        _record_probe_outcome(probe_result, flags, notes)
        if probe_result.get("observed_live_version"):
            observed_versions.append((probe_kind, probe_result["observed_live_version"]))
        p_status = probe_result.get("status_info") or {}
        _evaluate_status_health(p_status, flags, notes)
        if isinstance(p_status.get("_raw_principal"), str):
            observed_principals.add(p_status["_raw_principal"])
        if isinstance(p_status.get("_raw_chain"), list):
            observed_chains.append(p_status["_raw_chain"])
        if isinstance(p_status.get("_session_chain"), list):
            observed_chains.append(p_status["_session_chain"])
        if p_status.get("status_version"):
            observed_versions.append((f"{probe_kind}:status", p_status["status_version"]))
        if p_status:
            live_status_info = dict(p_status)
        remote_status_fingerprint = probe_result.get("remote_status_fingerprint")

    pid_infos: list[dict[str, Any]] = []
    valid_live_roots: list[dict[str, Any]] = []
    for pid_val in pid_list:
        p_info = probes.inspect_pid(
            pid_val,
            home=home,
            intended_root_id=intended_root_id,
            configured_stat_key=None,
            installed_stat_key=installed_stat_key,
            redact_paths=redact_paths,
        )
        if configured_command is None and p_info.get("cmdline"):
            configured_command = p_info["cmdline"]
        compatible = _evaluate_pid_flags(
            target,
            p_info,
            client_transport=None,
            configured_root_id=None,
            intended_root_id=intended_root_id,
            expected_peer_ip=expected_peer_ip,
            expected_peer_port=expected_peer_port,
            expected_url_port=expected_url_port,
            expected_url_is_loopback=expected_url_is_loopback,
            expected_chain=None,
            flags=flags,
            notes=notes,
        )
        pid_infos.append(p_info)
        if compatible and isinstance(p_info.get("live_root"), dict) and p_info["live_root"].get("opaque_id"):
            valid_live_roots.append(p_info["live_root"])

    distinct_live_root_ids = {r["opaque_id"] for r in valid_live_roots}
    if len(distinct_live_root_ids) > 1:
        _add_flag(flags, "conflicting_live_evidence")
        _add_flag(flags, "root_mismatch")
        notes.append("multiple supplied PIDs report different live memory roots")
    observed_live_root_info = valid_live_roots[0] if len(distinct_live_root_ids) == 1 else None

    for idx_cap, cap in enumerate(capture_list):
        src_label = cap["source"] if len(capture_list) == 1 else f"{cap['source']}[{idx_cap}]"
        observed_versions.append((src_label, cap["observed_live_version"]))
        cap_status = cap.get("status_info") or {}
        _evaluate_status_health(cap_status, flags, notes)
        if isinstance(cap_status.get("_raw_principal"), str):
            observed_principals.add(cap_status["_raw_principal"])
        if isinstance(cap_status.get("_raw_chain"), list):
            observed_chains.append(cap_status["_raw_chain"])
        if not live_status_info and cap_status:
            live_status_info = dict(cap_status)

    if len(observed_principals) > 1 or len({tuple(c) for c in observed_chains}) > 1:
        _add_flag(flags, "conflicting_live_evidence")
        _add_flag(flags, "identity_mismatch")
        notes.append("conflicting server principal or delegation chain across live observations")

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
    # Require EVERY supplied PID to be positively correlated and conclusive before certifying live root
    live_root_verified = bool(
        live_root_id is not None
        and observed_live_root_info is not None
        and observed_live_root_info.get("matches_intended") is True
        and bool(pid_list)
        and len(valid_live_roots) == len(pid_list)
        and (url is not None and probe_result is not None and probe_result.get("probe_state") == "ok")
        and not any(
            f in flags
            for f in (
                "pid_target_mismatch",
                "pid_not_running",
                "pid_unreadable",
                "stale_process",
                "unobservable_process_exe",
                "unobservable_live_root",
                "root_mismatch",
                "conflicting_live_evidence",
                "identity_mismatch",
            )
        )
    )
    if live_root_id is None:
        if not any(
            f in flags
            for f in (
                "inaccessible_remote",
                "unauthorized_probe",
                "insecure_transport",
                "pid_target_mismatch",
            )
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
            "unobservable_process_exe",
            "stale_process",
            "version_mismatch",
            "conflicting_live_evidence",
            "pid_target_mismatch",
            "unauthorized_probe",
            "inaccessible_remote",
            "probe_incomplete",
            "insecure_transport",
        )
    )
    clean_pids = [_strip_internal_pid(p) for p in pid_infos]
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
        "process": clean_pids[0] if len(clean_pids) == 1 else (clean_pids or None),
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
