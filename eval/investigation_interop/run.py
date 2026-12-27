#!/usr/bin/env python3
"""Standalone conformance CLI for the Exograph/Factory v1 investigation exchange.

Modes (kept explicitly distinct in every JSON report):
- suite:        fixture_conformance  (self-contained synthetic vectors, no external repo/binary)
- check:        fixture_conformance  (local request.json + result.json + optional receipts)
- adapt:        local_export_adapter (read-only check of real Exograph #915 or Factory #110 exports)
- compat:       compatibility_report (documented v1 alignment and divergences)
- e2e-exograph: end_to_end_execution (optional isolated run of examples/investigations/ with EXOGRAPH_BIN)
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from typing import Any

# Support running both as `python3 eval/investigation_interop/run.py` and `-m eval.investigation_interop.run`.
if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from eval.investigation_interop.adapters import (
        adapt_exograph_export,
        adapt_factory_export,
        build_compatibility_report,
    )
    from eval.investigation_interop.conformance import (
        AttemptRecord,
        Receipt,
        check_exchange,
        parse_standalone_receipt,
    )
    from eval.investigation_interop.schema import (
        MAX_ENVELOPE_BYTES,
        MAX_RECEIPT_BYTES,
        extract_sha256_ref,
        is_sha256_hex,
        is_text,
        load_json_file,
        read_safe_file,
    )
    from eval.investigation_interop.vectors import run_fixture_suite
else:
    from .adapters import (
        adapt_exograph_export,
        adapt_factory_export,
        build_compatibility_report,
    )
    from .conformance import (
        AttemptRecord,
        Receipt,
        check_exchange,
        parse_standalone_receipt,
    )
    from .schema import (
        MAX_ENVELOPE_BYTES,
        MAX_RECEIPT_BYTES,
        extract_sha256_ref,
        is_sha256_hex,
        is_text,
        load_json_file,
        read_safe_file,
    )
    from .vectors import run_fixture_suite

REPO_ROOT = Path(__file__).resolve().parents[2]


def _write_output(payload: dict[str, Any], out_path: Path | None) -> None:
    text = json.dumps(payload, indent=2, sort_keys=True) + "\n"
    if out_path is not None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=out_path.parent, delete=False
        ) as tmp:
            tmp.write(text)
            tmp_name = tmp.name
        os.replace(tmp_name, out_path)
    sys.stdout.write(text)


def _load_receipt_from_dir(
    receipt_dir: Path,
    ref: str,
    *,
    allowed_scopes: set[str] | None = None,
) -> Receipt | None:
    """Resolve a content-addressed sha256:<hex> receipt safely inside receipt_dir."""
    digest_hex = extract_sha256_ref(ref)
    if digest_hex is None:
        return None
    candidate = receipt_dir / f"{digest_hex}.json"
    if not candidate.exists() and not candidate.is_symlink():
        return None
    raw = read_safe_file(candidate, limit=MAX_RECEIPT_BYTES, base_dir=receipt_dir)
    return parse_standalone_receipt(raw, expected_ref=ref, allowed_scopes=allowed_scopes)


def _cmd_suite(args: argparse.Namespace) -> int:
    summary = run_fixture_suite()
    if args.with_compat:
        summary["compatibility_report"] = build_compatibility_report()
    _write_output(summary, args.out)
    return 0 if summary["passed"] else 1


def _cmd_compat(args: argparse.Namespace) -> int:
    report = {
        "mode": "compatibility_report",
        "compatibility": build_compatibility_report(),
    }
    _write_output(report, args.out)
    return 0


def _cmd_check(args: argparse.Namespace) -> int:
    request, _ = load_json_file(args.request, limit=MAX_ENVELOPE_BYTES)
    result_paths: list[Path] = list(args.result)
    receipt_paths: list[Path | None] = list(args.receipt or [])
    if receipt_paths and len(receipt_paths) != len(result_paths):
        raise ValueError("Provide either zero --receipt flags or one --receipt per --result.")
    if not receipt_paths:
        receipt_paths = [None] * len(result_paths)

    allowed = set(args.allowed_scope) if args.allowed_scope else None
    attempts: list[AttemptRecord] = []
    for res_path, rcpt_path in zip(result_paths, receipt_paths):
        res_data, _ = load_json_file(res_path, limit=MAX_ENVELOPE_BYTES)
        receipt: Receipt | None = None
        if rcpt_path is not None:
            raw = read_safe_file(rcpt_path, limit=MAX_RECEIPT_BYTES)
            expected_ref = (
                res_data["result_refs"][0]
                if type(res_data) is dict
                and type(res_data.get("result_refs")) is list
                and res_data["result_refs"]
                and type(res_data["result_refs"][0]) is str
                else None
            )
            receipt = parse_standalone_receipt(
                raw, expected_ref=expected_ref, allowed_scopes=allowed
            )
        elif (
            args.receipt_dir is not None
            and type(res_data) is dict
            and type(res_data.get("result_refs")) is list
            and res_data["result_refs"]
            and type(res_data["result_refs"][0]) is str
        ):
            receipt = _load_receipt_from_dir(
                args.receipt_dir, res_data["result_refs"][0], allowed_scopes=allowed
            )
        attempts.append(AttemptRecord(result=res_data, receipt=receipt))

    if args.expected_test_digest is not None and not is_sha256_hex(args.expected_test_digest):
        raise ValueError("--expected-test-digest must be a 64-character lowercase hex sha256 digest.")

    expected_sources: dict[str, str] | None = None
    if args.expected_sources is not None:
        loaded_sources, _ = load_json_file(args.expected_sources, limit=MAX_ENVELOPE_BYTES)
        if (
            type(loaded_sources) is not dict
            or not loaded_sources
            or not all(is_text(k, 256) and is_sha256_hex(v) for k, v in loaded_sources.items())
        ):
            raise ValueError("--expected-sources must map file names to 64-char hex sha256 digests.")
        expected_sources = loaded_sources

    report = check_exchange(
        request,
        attempts,
        expected_test_digest=args.expected_test_digest,
        expected_source_digests=expected_sources,
        allowed_scopes=allowed,
    )
    payload = {
        "mode": "fixture_conformance",
        "report": report,
    }
    _write_output(payload, args.out)
    return 0 if report["conformant"] else 1


def _cmd_adapt(args: argparse.Namespace) -> int:
    allowed = set(args.allowed_scope) if args.allowed_scope else None
    if args.format == "exograph":
        if args.expected_sources is not None or args.export_dir is not None:
            raise ValueError("--expected-sources and --export-dir are not supported with --format exograph.")
        if args.request is None or args.result is None:
            raise ValueError("exograph adapter requires --request and --result.")
        outcome = adapt_exograph_export(
            args.request,
            args.result,
            ledger_path=args.ledger,
            allowed_scopes=allowed,
            scope_label=args.scope_label,
        )
    elif args.format == "factory":
        if args.result is not None or args.ledger is not None or args.scope_label is not None:
            raise ValueError("--result, --ledger, and --scope-label are not supported with --format factory.")
        if args.export_dir is None or args.request is None:
            raise ValueError("factory adapter requires both --export-dir and --request.")
        expected_sources: dict[str, str] | None = None
        if args.expected_sources is not None:
            loaded_sources, _ = load_json_file(args.expected_sources, limit=MAX_ENVELOPE_BYTES)
            if (
                type(loaded_sources) is not dict
                or not loaded_sources
                or not all(is_text(k, 256) and is_sha256_hex(v) for k, v in loaded_sources.items())
            ):
                raise ValueError("--expected-sources must map file names to 64-char hex sha256 digests.")
            expected_sources = loaded_sources
        outcome = adapt_factory_export(
            args.export_dir,
            request_path=args.request,
            expected_source_digests=expected_sources,
            allowed_scopes=allowed,
        )
    else:
        raise ValueError(f"unsupported adapter format: {args.format}")

    if args.with_compat:
        outcome["compatibility_report"] = build_compatibility_report()
    _write_output(outcome, args.out)
    return 0 if outcome["report"]["conformant"] else 1


def _cmd_e2e_exograph(args: argparse.Namespace) -> int:
    """Optional isolated end-to-end check against local examples/investigations/.

    Runs ONLY the fixed local example script in a disposable HOME with the caller's
    trusted --binary path. Never executes any test named in a request or result.
    """
    binary = Path(args.binary).resolve()
    if not binary.is_file():
        raise ValueError(f"Exograph binary not found: {binary.name}")
    example_script = REPO_ROOT / "examples" / "investigations" / "investigate.py"
    if not example_script.is_file():
        raise ValueError("examples/investigations/investigate.py is not present in this checkout.")

    with tempfile.TemporaryDirectory(prefix="interop-e2e-") as work_str:
        work = Path(work_str)
        home = work / "home"
        state = work / "state"
        home.mkdir(mode=0o700)
        state.mkdir(mode=0o700)
        env = {"HOME": str(home), "TMPDIR": str(home), "PATH": os.environ.get("PATH", os.defpath)}

        def run_cli(*cli_args: str, stdin_text: str | None = None) -> dict[str, Any]:
            proc = subprocess.run(
                [
                    sys.executable,
                    "-B",
                    str(example_script),
                    "--state",
                    str(state),
                    "--binary",
                    str(binary),
                    *cli_args,
                ],
                input=stdin_text,
                text=True,
                capture_output=True,
                timeout=90,
                env=env,
                cwd=str(home),
            )
            if proc.returncode != 0:
                raise RuntimeError(f"examples/investigations command {' '.join(cli_args)} failed")
            return json.loads(proc.stdout)

        before = run_cli("read")
        proposal = before["proposal"]
        request = run_cli("approve", proposal)
        result = run_cli("run", stdin_text=json.dumps(request))
        after = run_cli("accept", stdin_text=json.dumps(result))

        req_path = work / "request.json"
        res_path = work / "result.json"
        req_path.write_text(json.dumps(request), encoding="utf-8")
        res_path.write_text(json.dumps(result), encoding="utf-8")
        ledger_path = state / request["id"]

        adapted = adapt_exograph_export(
            req_path,
            res_path,
            ledger_path=ledger_path,
            allowed_scopes={"team/dock"},
            scope_label=before.get("vault"),
        )
        payload = {
            "mode": "end_to_end_execution",
            "adapter": adapted["adapter"],
            "example_status_before": before["status"],
            "example_status_after": after["status"],
            "report": adapted["report"],
            "adapter_notes": adapted["adapter_notes"],
            "compatibility_report": build_compatibility_report(),
        }
        _write_output(payload, args.out)
        return 0 if adapted["report"]["conformant"] else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command")

    p_suite = sub.add_parser("suite", help="Run all self-contained fixture conformance vectors.")
    p_suite.add_argument("--with-compat", action="store_true", help="Include compatibility summary.")
    p_suite.add_argument("--out", type=Path, help="Write JSON report to this path.")

    p_check = sub.add_parser("check", help="Validate local v1 request, result, and receipt files.")
    p_check.add_argument("--request", type=Path, required=True, help="Path to v1 request JSON.")
    p_check.add_argument(
        "--result", type=Path, action="append", required=True,
        help="Path to v1 result JSON (repeat in attempt order for retries).",
    )
    p_check.add_argument(
        "--receipt", type=Path, action="append",
        help="Path to standalone receipt JSON matching each --result.",
    )
    p_check.add_argument(
        "--receipt-dir", type=Path,
        help="Optional local directory of sha256-addressed standalone receipt JSON files.",
    )
    p_check.add_argument("--expected-test-digest", help="Expected 64-hex sha256 test digest.")
    p_check.add_argument("--expected-sources", type=Path, help="JSON map of expected source digests.")
    p_check.add_argument(
        "--allowed-scope", action="append",
        help="Restrict receipts to these allowed vault/project scopes (repeatable).",
    )
    p_check.add_argument("--out", type=Path, help="Write JSON report to this path.")

    p_adapt = sub.add_parser("adapt", help="Check a real local Exograph (#915) or Factory (#110) export.")
    p_adapt.add_argument("--format", choices=("exograph", "factory"), required=True)
    p_adapt.add_argument("--request", type=Path, help="Path to v1 request JSON.")
    p_adapt.add_argument("--result", type=Path, help="Path to v1 result JSON (exograph format).")
    p_adapt.add_argument("--ledger", type=Path, help="Path to Exograph private state ledger file.")
    p_adapt.add_argument("--scope-label", help="Scope/vault label for an Exograph ledger check.")
    p_adapt.add_argument("--export-dir", type=Path, help="Path to Factory export directory.")
    p_adapt.add_argument("--expected-sources", type=Path, help="JSON map of expected source digests.")
    p_adapt.add_argument("--allowed-scope", action="append", help="Allowed vault/project scope.")
    p_adapt.add_argument("--with-compat", action="store_true", help="Include compatibility summary.")
    p_adapt.add_argument("--out", type=Path, help="Write JSON report to this path.")

    p_compat = sub.add_parser("compat", help="Print the Exograph #915 / Factory #110 compatibility report.")
    p_compat.add_argument("--out", type=Path, help="Write JSON report to this path.")

    p_e2e = sub.add_parser(
        "e2e-exograph",
        help="Optional isolated end-to-end check against examples/investigations/ with a local binary.",
    )
    p_e2e.add_argument(
        "--binary", type=Path, required=True,
        help="Path to a locally built Exograph binary (never taken from untrusted JSON).",
    )
    p_e2e.add_argument("--out", type=Path, help="Write JSON report to this path.")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv if argv is not None else sys.argv[1:])
    command = args.command or "suite"
    if args.command is None:
        args.with_compat = False
        args.out = None
    try:
        if command == "suite":
            return _cmd_suite(args)
        if command == "check":
            return _cmd_check(args)
        if command == "adapt":
            return _cmd_adapt(args)
        if command == "compat":
            return _cmd_compat(args)
        if command == "e2e-exograph":
            return _cmd_e2e_exograph(args)
        parser.error(f"unknown command: {command}")
    except (ValueError, RuntimeError, OSError, KeyError) as exc:
        err = {"mode": "error", "error": str(exc)}
        sys.stderr.write(json.dumps(err) + "\n")
        return 1
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
