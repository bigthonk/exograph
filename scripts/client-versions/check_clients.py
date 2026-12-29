#!/usr/bin/env python3
"""Read-only upgrade verification for Exograph clients, UI and HTTP servers.

Reports intended release, installed version, configured command, observed live MCP
server version, transport and opaque root identity separately for Claude Code,
Claude Desktop, Cursor, Codex, UI and HTTP.

Uses explicit paths and authorized probes only — never scans filesystems, process
tables or network ports, never edits clients, never terminates apps, and never
reveals credentials.

Exit codes:
  0  All active targets verified clean, each with its live version, executable and live root
     bound to one running process.
  1  One or more mismatches, stale processes, source builds, wrong roots, incomplete
     or inaccessible probes, or non-executable binaries.
  2  Invalid invocation or missing/unreadable explicit input file.
  3  No concrete mismatch found, but live version, live root, process executable identity,
     or unexecuted binary version remains unobservable, or the evidence is not bound to one
     instance (manual verification required).
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import sys
from typing import Any

import configs
import diagnose
import probes


def _parse_key_value(
    raw: str, flag_name: str, allowed_targets: tuple[str, ...] = configs.ALL_TARGETS
) -> tuple[str, str]:
    if "=" not in raw:
        raise ValueError(f"{flag_name} expects <target>=<value>, got {raw!r}")
    target, value = raw.split("=", 1)
    target = target.strip().lower()
    if target not in allowed_targets:
        allowed = ", ".join(allowed_targets)
        raise ValueError(f"unknown target {target!r} for {flag_name}; expected one of: {allowed}")
    value = value.strip()
    if not value:
        raise ValueError(f"{flag_name} requires a non-empty value for {target}")
    return target, value


def _read_token(env_var: str | None, token_file: str | None, label: str) -> str | None:
    if env_var and token_file:
        raise ValueError(f"give --{label}-token-env or --{label}-token-file, not both")
    if env_var:
        val = os.environ.get(env_var)
        return val.strip() if val and val.strip() else None
    if token_file:
        try:
            text = pathlib.Path(token_file).read_text(encoding="utf-8").strip()
        except (OSError, UnicodeDecodeError) as exc:
            desc = "not valid UTF-8" if isinstance(exc, UnicodeDecodeError) else (
                exc.strerror or type(exc).__name__
            )
            raise ValueError(f"could not read --{label}-token-file: {desc}") from None
        return text or None
    return None


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="check_clients.py",
        description=(
            "Read-only check of intended release, installed version, configured command, "
            "observed live MCP server version, transport and opaque root identity across "
            "Claude Code, Claude Desktop, Cursor, Codex, UI and HTTP."
        ),
    )
    parser.add_argument(
        "--intended-release",
        help="Target release version to verify against (for example 0.2.0).",
    )
    parser.add_argument(
        "--intended-root",
        help="Explicit intended memory root path (default: $EXOGRAPH_ROOT or <home>/exograph).",
    )
    parser.add_argument(
        "--binary",
        help="Explicit path to the installed exograph executable.",
    )
    parser.add_argument(
        "--expected-sha256",
        help="Optional full SHA-256 hex digest of the trusted release executable.",
    )
    parser.add_argument(
        "--home",
        help="Explicit home directory (useful for isolated or disposable test homes).",
    )
    parser.add_argument(
        "--os",
        dest="os_name",
        choices=("linux", "darwin"),
        help="Override OS config layout (default: current platform).",
    )
    parser.add_argument(
        "--path",
        dest="path_env",
        help="Override PATH used for explicit command lookups.",
    )
    parser.add_argument("--claude-config-dir", help="Explicit CLAUDE_CONFIG_DIR override.")
    parser.add_argument("--codex-home", help="Explicit CODEX_HOME override.")
    parser.add_argument("--claude-code-config", help="Explicit path to Claude Code JSON config.")
    parser.add_argument("--claude-desktop-config", help="Explicit path to Claude Desktop JSON config.")
    parser.add_argument("--cursor-config", help="Explicit path to Cursor mcp.json.")
    parser.add_argument("--codex-config", help="Explicit path to Codex config.toml.")
    parser.add_argument(
        "--server-name",
        default="exograph",
        help="Configured MCP server entry name to inspect (default: exograph).",
    )

    # Authorized UI probe options
    parser.add_argument("--ui-url", help="Explicit URL of a running Exograph UI server.")
    parser.add_argument("--ui-token-env", help="Environment variable holding the UI bearer token.")
    parser.add_argument("--ui-token-file", help="Private file holding the UI bearer token.")
    parser.add_argument("--ui-host-header", help="Optional Host header for the UI probe.")
    parser.add_argument("--ui-ca-file", help="Optional PEM CA bundle for HTTPS UI probes.")

    # Authorized HTTP MCP probe options
    parser.add_argument("--http-url", help="Explicit URL of a running Exograph HTTP /mcp endpoint.")
    parser.add_argument("--http-token-env", help="Environment variable holding the HTTP bearer token.")
    parser.add_argument("--http-token-file", help="Private file holding the HTTP bearer token.")
    parser.add_argument("--http-host-header", help="Optional Host header for the HTTP MCP probe.")
    parser.add_argument("--http-ca-file", help="Optional PEM CA bundle for HTTPS HTTP probes.")

    parser.add_argument(
        "--pid",
        action="append",
        default=[],
        metavar="TARGET=PID",
        help="Inspect one explicit running server PID for TARGET (repeatable; no process scanning).",
    )
    parser.add_argument(
        "--live-status",
        action="append",
        default=[],
        metavar="TARGET=FILE",
        help="Load a captured live `status` tool JSON output for TARGET (repeatable; manual fallback).",
    )
    parser.add_argument(
        "--client-token-env",
        action="append",
        default=[],
        metavar="CLIENT=ENV_VAR",
        help="Explicitly authorize an env var token for probing CLIENT's configured remote URL.",
    )
    parser.add_argument(
        "--client-token-file",
        action="append",
        default=[],
        metavar="CLIENT=FILE",
        help="Explicitly authorize a token file for probing CLIENT's configured remote URL.",
    )
    parser.add_argument(
        "--allow-unauthenticated-probe",
        action="append",
        default=[],
        choices=configs.CLIENTS,
        help="Explicitly authorize probing CLIENT's configured remote URL without a bearer token.",
    )
    parser.add_argument(
        "--probe-configured-remotes",
        action="store_true",
        help="Enable probing authorized remote HTTP MCP URLs configured inside client configs.",
    )
    parser.add_argument(
        "--allow-exec-configured",
        action="store_true",
        help="Allow executing enabled configured client binaries that differ from --binary for `--version`.",
    )
    parser.add_argument(
        "--expect-client",
        action="append",
        default=[],
        choices=configs.ALL_TARGETS,
        help="Flag if the named target is missing or not configured (repeatable).",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=5.0,
        help="Timeout in seconds for authorized probes and --version checks (default: 5.0).",
    )
    parser.add_argument(
        "--no-exec",
        action="store_true",
        help="Do not run `--version` on any local binaries.",
    )
    parser.add_argument(
        "--redact-paths",
        action="store_true",
        help="Replace local paths with opaque or abbreviated placeholders for shareable output.",
    )
    parser.add_argument(
        "--json",
        dest="as_json",
        action="store_true",
        help="Print the full report as JSON.",
    )
    return parser


def _format_pid_line(p: dict[str, Any]) -> str:
    desc = f"pid {p['pid']} ({p['state']}, mode={p.get('transport_mode', 'unknown')})"
    if p.get("exe_deleted"):
        desc += " [executable replaced/deleted on disk]"
    elif p.get("exe_matches_configured") is False or p.get("exe_matches_installed") is False:
        desc += " [running executable differs from disk]"
    elif p.get("exe_matches_installed") is True:
        desc += " [exe inode matches disk]"
    elif p.get("state") == "running":
        desc += " [exe identity unverified]"
    return desc


def format_report(report: dict[str, Any]) -> str:
    """Format the diagnostic report as concise, readable plain text."""
    lines: list[str] = []
    lines.append("Exograph Client & Server Version Check (read-only)")
    lines.append(f"  Overall:          {report['overall']} (exit {report['exit_status']})")
    lines.append(f"  Intended release: {report['intended_release'] or 'unspecified'}")
    lines.append(f"  Intended root:    {report['intended_root_identity'] or 'unknown'}")

    inst = report["installed"]
    inst_ver = inst["version"] or "unknown"
    inst_origin = inst["binary_origin"] or "missing"
    inst_path = inst["configured_path"] or "not found"
    lines.append(f"  Installed binary: {inst_ver} ({inst_origin}) at {inst_path}")
    if inst.get("path_shadowing"):
        lines.append(
            f"  PATH shadowing:   first `exograph` on PATH is {inst.get('path_first')} (differs from installed binary)"
        )
    if inst.get("flags"):
        lines.append(f"  Installed flags:  {', '.join(inst['flags'])}")

    lines.append("")
    for name in configs.ALL_TARGETS:
        t = report["targets"][name]
        lines.append(f"[{t['label']}] ({t['target']})")
        lines.append(f"  State:            {t['state']}")
        lines.append(f"  Transport:        {t['transport']}")
        lines.append(f"  Configured cmd:   {t['configured_command'] or 'none'}")
        if t.get("configured_binary_version") is not None:
            origin = (t.get("configured_binary") or {}).get("binary_origin") or "unknown"
            lines.append(
                f"  On-disk bin ver:  {t['configured_binary_version']} ({origin}; disk only, not live)"
            )
        if t.get("observed_endpoint_version") is not None and t["target"] in configs.CLIENTS:
            lines.append(
                f"  Endpoint probe:   {t['observed_endpoint_version']} (new probe connection, not client's open session)"
            )
        live = t["observed_live_version"] or "unobservable"
        if t.get("live_observation_source"):
            live = f"{live} (via {t['live_observation_source']})"
        lines.append(f"  Observed live:    {live}")

        # Report configured root and observed live root separately so mismatches are never hidden
        cfg_root = t.get("configured_root_identity")
        cfg_root_info = t.get("configured_root") or {}
        if cfg_root:
            cfg_suffix = (
                " (matches intended)"
                if cfg_root_info.get("matches_intended") is True
                else (" (MISMATCH vs intended)" if cfg_root_info.get("matches_intended") is False else "")
            )
            lines.append(f"  Configured root:  {cfg_root}{cfg_suffix}")
        elif t["target"] in configs.CLIENTS:
            lines.append("  Configured root:  none")

        live_root = t.get("observed_live_root_identity")
        live_root_obj = t.get("root") or {}
        if live_root:
            if t.get("root_identity_verified_live"):
                live_suffix = " (live verified)"
            elif live_root_obj.get("matches_intended") is False or "root_mismatch" in t["flags"]:
                live_suffix = " (live MISMATCH)"
            else:
                live_suffix = " (live unverified)"
            if t.get("pairing_trust") and not t.get("root_identity_verified_live"):
                # the root is the named process's; say what ties it to the observed version
                live_suffix += f" [process root; pairing {t['pairing_trust']}]"
            lines.append(f"  Observed root:    {live_root}{live_suffix}")
        elif t.get("remote_status_fingerprint"):
            lines.append(
                f"  Observed root:    unobservable (status fingerprint {t['remote_status_fingerprint']})"
            )
        else:
            lines.append("  Observed root:    unobservable")

        proc_val = t.get("process")
        if isinstance(proc_val, dict):
            lines.append(f"  Process check:    {_format_pid_line(proc_val)}")
        elif isinstance(proc_val, list):
            for item in proc_val:
                lines.append(f"  Process check:    {_format_pid_line(item)}")
        if t["flags"]:
            lines.append(f"  Flags:            {', '.join(t['flags'])}")
        for note in t["notes"]:
            lines.append(f"  Note:             {note}")
        if t.get("manual_fallback"):
            lines.append(f"  Manual fallback:  {t['manual_fallback']}")
        lines.append("")

    if report["flags"]:
        lines.append("Summary of findings:")
        for item in report["flags"]:
            lines.append(f"  - {item['target']}: {item['flag']}")
    elif report.get("overall") == "no_active_targets":
        lines.append("Summary: no configured or active client/server targets were observed (nothing verified).")
    else:
        lines.append("Summary: all active targets verified clean.")

    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.timeout <= 0:
        print("error: --timeout must be positive", file=sys.stderr)
        return diagnose.EXIT_USAGE

    home_raw = args.home if args.home is not None else os.environ.get("HOME")
    if not home_raw:
        print("error: HOME is not set; pass --home <dir>", file=sys.stderr)
        return diagnose.EXIT_USAGE
    home = pathlib.Path(home_raw)

    os_name = args.os_name or ("darwin" if sys.platform == "darwin" else "linux")
    path_env = args.path_env if args.path_env is not None else os.environ.get("PATH")

    isolated = args.home is not None
    intended_root = args.intended_root
    if intended_root is None and not isolated:
        env_root = os.environ.get("EXOGRAPH_ROOT")
        if env_root and env_root.strip():
            intended_root = env_root.strip()

    claude_dir = (
        pathlib.Path(args.claude_config_dir)
        if args.claude_config_dir
        else (
            pathlib.Path(os.environ["CLAUDE_CONFIG_DIR"])
            if (not isolated and os.environ.get("CLAUDE_CONFIG_DIR"))
            else None
        )
    )
    codex_home = (
        pathlib.Path(args.codex_home)
        if args.codex_home
        else (
            pathlib.Path(os.environ["CODEX_HOME"])
            if (not isolated and os.environ.get("CODEX_HOME"))
            else None
        )
    )
    install_dir = (
        pathlib.Path(os.environ["EXOGRAPH_INSTALL_DIR"])
        if (not isolated and os.environ.get("EXOGRAPH_INSTALL_DIR"))
        else None
    )

    overrides: dict[str, pathlib.Path] = {}
    for client, flag_name, flag_val in (
        ("claude-code", "--claude-code-config", args.claude_code_config),
        ("claude-desktop", "--claude-desktop-config", args.claude_desktop_config),
        ("cursor", "--cursor-config", args.cursor_config),
        ("codex", "--codex-config", args.codex_config),
    ):
        if flag_val:
            override_path = pathlib.Path(flag_val)
            if not override_path.is_file():
                print(
                    f"error: explicit config file for {flag_name} does not exist or is not a file",
                    file=sys.stderr,
                )
                return diagnose.EXIT_USAGE
            try:
                override_path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError) as exc:
                desc = "is not valid UTF-8" if isinstance(exc, UnicodeDecodeError) else (
                    exc.strerror or type(exc).__name__
                )
                print(f"error: explicit config file for {flag_name} cannot be read: {desc}", file=sys.stderr)
                return diagnose.EXIT_USAGE
            overrides[client] = override_path

    pids: dict[str, list[int]] = {}
    for raw in args.pid:
        try:
            target, val = _parse_key_value(raw, "--pid")
            pid = int(val)
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return diagnose.EXIT_USAGE
        pids.setdefault(target, []).append(pid)

    captures: dict[str, list[dict[str, Any]]] = {}
    for raw in args.live_status:
        try:
            target, val = _parse_key_value(raw, "--live-status")
            loaded = probes.load_live_status_capture(pathlib.Path(val))
        except (ValueError, OSError, UnicodeDecodeError) as exc:
            print(f"error: could not load --live-status {raw!r}: {exc}", file=sys.stderr)
            return diagnose.EXIT_USAGE
        captures.setdefault(target, []).append(loaded)

    client_tokens: dict[str, str] = {}
    try:
        for raw in args.client_token_env:
            client, env_name = _parse_key_value(raw, "--client-token-env", configs.CLIENTS)
            if client in client_tokens:
                raise ValueError(f"duplicate token authorization for {client}")
            tok = os.environ.get(env_name)
            if tok and tok.strip():
                client_tokens[client] = tok.strip()
        for raw in args.client_token_file:
            client, file_path = _parse_key_value(raw, "--client-token-file", configs.CLIENTS)
            if client in client_tokens:
                raise ValueError(f"duplicate token authorization for {client}")
            tok = pathlib.Path(file_path).read_text(encoding="utf-8").strip()
            if tok:
                client_tokens[client] = tok
        ui_token = _read_token(args.ui_token_env, args.ui_token_file, "ui")
        http_token = _read_token(args.http_token_env, args.http_token_file, "http")
    except (ValueError, OSError, UnicodeDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return diagnose.EXIT_USAGE

    report = diagnose.diagnose(
        intended_release=args.intended_release,
        intended_root=intended_root,
        binary_path=args.binary,
        expected_sha256=args.expected_sha256,
        home=home,
        os_name=os_name,
        path_env=path_env,
        claude_config_dir=claude_dir,
        codex_home=codex_home,
        client_config_overrides=overrides,
        server_name=args.server_name,
        ui_url=args.ui_url,
        ui_token=ui_token,
        ui_host_header=args.ui_host_header,
        ui_ca_file=args.ui_ca_file,
        http_url=args.http_url,
        http_token=http_token,
        http_host_header=args.http_host_header,
        http_ca_file=args.http_ca_file,
        pids=pids,
        live_status_captures=captures,
        client_tokens=client_tokens,
        allow_unauthenticated_clients=set(args.allow_unauthenticated_probe),
        probe_configured_remotes=args.probe_configured_remotes,
        allow_exec_configured=args.allow_exec_configured,
        expected_clients=set(args.expect_client),
        allow_exec=not args.no_exec,
        timeout=args.timeout,
        redact_paths=args.redact_paths,
        install_dir=install_dir,
    )

    if args.as_json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        sys.stdout.write(format_report(report))

    return int(report["exit_status"])


if __name__ == "__main__":
    sys.exit(main())
