#!/usr/bin/env python3
"""Read-only upgrade verification for Exograph clients, UI and HTTP servers.

Reports intended release, installed version, configured command, observed live MCP
server version, transport and opaque root identity separately for Claude Code,
Claude Desktop, Cursor, Codex, UI and HTTP.

Uses explicit paths and authorized probes only — never scans filesystems, process
tables or network ports, never edits clients, never terminates apps, and never
reveals credentials.

Exit codes:
  0  All active targets verified clean with live observations matching intended release and root.
  1  One or more mismatches, stale processes, source builds, wrong roots or inaccessible remotes.
  2  Invalid invocation or unreadable explicit input file.
  3  No mismatches found, but one or more configured instances are unobservable (manual check needed).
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


def _parse_key_value(raw: str, flag_name: str) -> tuple[str, str]:
    if "=" not in raw:
        raise ValueError(f"{flag_name} expects <target>=<value>, got {raw!r}")
    target, value = raw.split("=", 1)
    target = target.strip().lower()
    if target not in configs.ALL_TARGETS:
        allowed = ", ".join(configs.ALL_TARGETS)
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
        except OSError as exc:
            raise ValueError(
                f"could not read --{label}-token-file: {exc.strerror or type(exc).__name__}"
            ) from None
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
    parser.add_argument("--ui-root", help="Explicit local root path expected for the UI server.")
    parser.add_argument("--ui-host-header", help="Optional Host header for the UI probe.")
    parser.add_argument("--ui-ca-file", help="Optional PEM CA bundle for HTTPS UI probes.")

    # Authorized HTTP MCP probe options
    parser.add_argument("--http-url", help="Explicit URL of a running Exograph HTTP /mcp endpoint.")
    parser.add_argument("--http-token-env", help="Environment variable holding the HTTP bearer token.")
    parser.add_argument("--http-token-file", help="Private file holding the HTTP bearer token.")
    parser.add_argument("--http-root", help="Explicit local root path expected for the HTTP server.")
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
        help="Load a captured live `status` tool JSON output for TARGET (manual introspection fallback).",
    )
    parser.add_argument(
        "--probe-configured-remotes",
        action="store_true",
        help="Authorize probing remote HTTP MCP URLs configured inside client configs.",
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
        help="Do not run `--version` on local binaries.",
    )
    parser.add_argument(
        "--redact-paths",
        action="store_true",
        help="Abbreviate home paths in configured_command for shareable output.",
    )
    parser.add_argument(
        "--json",
        dest="as_json",
        action="store_true",
        help="Print the full report as JSON.",
    )
    return parser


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
        live = t["observed_live_version"] or "unobservable"
        if t.get("live_observation_source"):
            live = f"{live} (via {t['live_observation_source']})"
        lines.append(f"  Observed live:    {live}")
        root_id = t["root_identity"] or "unknown"
        root_info = t.get("root") or {}
        if root_info.get("matches_intended") is True:
            root_id = f"{root_id} (matches intended)"
        elif root_info.get("matches_intended") is False:
            root_id = f"{root_id} (MISMATCH vs intended)"
        elif root_info.get("basis") == "remote_status_path_unobservable":
            root_id = f"{root_id} (remote status only; local path unobservable)"
        lines.append(f"  Root identity:    {root_id}")
        if t.get("process"):
            p = t["process"]
            p_desc = f"pid {p['pid']} ({p['state']})"
            if p.get("exe_deleted"):
                p_desc += " [executable replaced/deleted on disk]"
            elif p.get("exe_matches_configured") is False or p.get("exe_matches_installed") is False:
                p_desc += " [running executable differs from disk]"
            elif p.get("exe_matches_installed") is True:
                p_desc += " [exe inode matches disk; live MCP handshake still unverified]"
            lines.append(f"  Process check:    {p_desc}")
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

    # Respect EXOGRAPH_ROOT / CLAUDE_CONFIG_DIR / CODEX_HOME / EXOGRAPH_INSTALL_DIR
    # only when --home was not overridden, so isolated test homes stay isolated.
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
    for client, flag_val in (
        ("claude-code", args.claude_code_config),
        ("claude-desktop", args.claude_desktop_config),
        ("cursor", args.cursor_config),
        ("codex", args.codex_config),
    ):
        if flag_val:
            overrides[client] = pathlib.Path(flag_val)

    pids: dict[str, int] = {}
    for raw in args.pid:
        try:
            target, val = _parse_key_value(raw, "--pid")
            pid = int(val)
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return diagnose.EXIT_USAGE
        pids[target] = pid

    captures: dict[str, dict[str, Any]] = {}
    for raw in args.live_status:
        try:
            target, val = _parse_key_value(raw, "--live-status")
            captures[target] = probes.load_live_status_capture(pathlib.Path(val))
        except (ValueError, OSError) as exc:
            print(f"error: could not load --live-status {raw!r}: {exc}", file=sys.stderr)
            return diagnose.EXIT_USAGE

    try:
        ui_token = _read_token(args.ui_token_env, args.ui_token_file, "ui")
        http_token = _read_token(args.http_token_env, args.http_token_file, "http")
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return diagnose.EXIT_USAGE

    report = diagnose.diagnose(
        intended_release=args.intended_release,
        intended_root=intended_root,
        binary_path=args.binary,
        home=home,
        os_name=os_name,
        path_env=path_env,
        claude_config_dir=claude_dir,
        codex_home=codex_home,
        client_config_overrides=overrides,
        server_name=args.server_name,
        ui_url=args.ui_url,
        ui_token=ui_token,
        ui_root=args.ui_root,
        ui_host_header=args.ui_host_header,
        ui_ca_file=args.ui_ca_file,
        http_url=args.http_url,
        http_token=http_token,
        http_root=args.http_root,
        http_host_header=args.http_host_header,
        http_ca_file=args.http_ca_file,
        pids=pids,
        live_status_captures=captures,
        probe_configured_remotes=args.probe_configured_remotes,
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
