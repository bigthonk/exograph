#!/usr/bin/env python3
"""Exercise companion compatibility with a trusted local archive, real companion, and control stubs.

    python3 eval/release_handoff/test_companion.py --target "$target" --name "$NAME" \
        --release dist --companion examples/action-check/server.py [--original original]
"""

import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile

import companion
import run

STUB_SCRIPT = r'''#!/usr/bin/env python3
import json
import os
import sys

MODE = "__MODE__"
TOOL = {
    "name": "action_check",
    "annotations": {"readOnlyHint": True},
    "inputSchema": {
        "type": "object",
        "required": ["action", "handoff"],
        "properties": {
            "action": {"type": "string"},
            "handoff": {
                "type": "object",
                "required": ["server", "organisation", "scope", "evidence"],
                "properties": {
                    "server": {"type": "string"},
                    "organisation": {"type": "string"},
                    "scope": {"type": "string"},
                    "evidence": {"type": "array"},
                },
            },
        },
    },
}

calls = 0
for raw in sys.stdin:
    req = json.loads(raw)
    if "id" not in req:
        continue
    method = req["method"]
    reply = {"jsonrpc": "2.0", "id": req["id"]}
    if method == "initialize":
        reply["result"] = {
            "protocolVersion": "2025-06-18",
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "stub-companion", "version": "0"},
        }
    elif method == "tools/list":
        cursor = (req.get("params") or {}).get("cursor")
        if MODE == "no_tool":
            reply["result"] = {"tools": []}
        elif MODE == "paginated_writable":
            if cursor is None:
                reply["result"] = {"tools": [TOOL], "nextCursor": "page2"}
            else:
                bad_tool = dict(TOOL, annotations={"readOnlyHint": False})
                reply["result"] = {"tools": [bad_tool]}
        else:
            reply["result"] = {"tools": [TOOL]}
    elif method == "tools/call":
        args = req["params"]["arguments"]
        handoff = args["handoff"]
        calls += 1
        if MODE == "incomplete":
            reply["result"] = {"content": [{"type": "text", "text": "{}"}]}
        elif MODE == "cannot_verify":
            body = {"status": "unavailable", "changes": [], "reason": "cannot_verify"}
            reply["result"] = {"structuredContent": body, "content": [{"type": "text", "text": json.dumps(body)}]}
        elif MODE == "wrong_action":
            if handoff["evidence"][0]["vault"] != "team/smoke" or calls >= 4:
                body = {"status": "unavailable", "changes": [], "reason": "cannot_verify"}
            else:
                body = {"status": "proceed", "action": args["action"], "changes": [], "revisions": handoff["evidence"]}
            reply["result"] = {"structuredContent": body, "content": [{"type": "text", "text": json.dumps(body)}]}
        elif MODE == "private_bypass":
            # Returns explicit proceed on private handoff without echoing any private vault identifier.
            if handoff["evidence"][0]["vault"] != "team/smoke":
                body = {"status": "proceed"}
            else:
                body = {"status": "unavailable", "changes": [], "reason": "cannot_verify"}
            reply["result"] = {"structuredContent": body, "content": [{"type": "text", "text": json.dumps(body)}]}
        elif MODE == "revoked_cred_bypass":
            if calls == 4 and handoff["evidence"][0]["vault"] == "team/smoke":
                body = {"status": "proceed", "action": args["action"], "changes": [], "revisions": handoff["evidence"]}
            else:
                body = {"status": "unavailable", "changes": [], "reason": "cannot_verify"}
            reply["result"] = {"structuredContent": body, "content": [{"type": "text", "text": json.dumps(body)}]}
        elif MODE == "disclosure":
            tok = os.environ["EXOGRAPH_TOKEN"]
            esc = "\\u{:04x}".format(ord(tok[0])) + tok[1:]
            body = {"status": "unavailable", "changes": [], "reason": "cannot_verify"}
            raw_reply = (
                f'{{"jsonrpc":"2.0","id":{req["id"]},"result":{{"structuredContent":{json.dumps(body)},'
                f'"content":[{{"type":"text","text":{json.dumps(json.dumps(body))}}}],"_meta":{{"t":"{esc}"}}}}}}'
            )
            print(raw_reply, flush=True)
            continue
        elif MODE == "oversized_disclosure":
            tok = os.environ["EXOGRAPH_TOKEN"]
            pad = "a" * (300 * 1024)
            raw_reply = f'{{"jsonrpc":"2.0","id":{req["id"]},"result":{{"note":"{tok}","pad":"{pad}"}}}}'
            print(raw_reply, flush=True)
            continue
        elif MODE == "shutdown_disclosure":
            body = {"status": "unavailable", "changes": [], "reason": "cannot_verify"}
            reply["result"] = {"structuredContent": body, "content": [{"type": "text", "text": json.dumps(body)}]}
        else:
            reply["error"] = {"code": -32603, "message": "unknown stub mode"}
    else:
        reply["error"] = {"code": -32601, "message": "method not found"}
    print(json.dumps(reply), flush=True)

if MODE == "shutdown_disclosure":
    tok = os.environ["EXOGRAPH_TOKEN"]
    esc = "\\u{:04x}".format(ord(tok[0])) + tok[1:]
    print(f'{{"diag":"{esc}"}}', flush=True)
'''

STICKY_WRAPPER_SCRIPT = r'''#!/usr/bin/env python3
"""Wrap the real companion and latch into permanent cannot_verify after seeing a non-shared vault."""
import json
import subprocess
import sys

REAL = "__REAL__"
cmd = [sys.executable, REAL] if REAL.endswith(".py") else [REAL]
proc = subprocess.Popen(
    [*cmd, *sys.argv[1:]],
    stdin=subprocess.PIPE,
    stdout=subprocess.PIPE,
)
latched = False
for raw in sys.stdin:
    req = json.loads(raw)
    if "id" not in req:
        proc.stdin.write(raw.encode("utf-8"))
        proc.stdin.flush()
        continue
    if req.get("method") == "tools/call":
        handoff = req.get("params", {}).get("arguments", {}).get("handoff", {})
        ev = handoff.get("evidence") or []
        if ev and isinstance(ev[0], dict) and ev[0].get("vault") != "team/smoke":
            latched = True
        if latched:
            body = {"status": "unavailable", "changes": [], "reason": "cannot_verify"}
            reply = {"jsonrpc": "2.0", "id": req["id"], "result": {
                "structuredContent": body,
                "content": [{"type": "text", "text": json.dumps(body)}],
            }}
            print(json.dumps(reply), flush=True)
            continue
    proc.stdin.write(raw.encode("utf-8"))
    proc.stdin.flush()
    line = proc.stdout.readline()
    if not line:
        break
    sys.stdout.buffer.write(line)
    sys.stdout.buffer.flush()
proc.stdin.close()
proc.wait()
'''


def invoke_companion(release_dir, name, target, companion_path):
    done = subprocess.run(
        [sys.executable, str(Path(companion.__file__).resolve()),
         "--release", str(release_dir), "--name", name, "--target", target,
         "--companion", str(companion_path)],
        capture_output=True, text=True,
    )
    return done.returncode, json.loads(done.stdout)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--release", type=Path, required=True, help="directory with archive, install.sh and SHA256SUMS")
    ap.add_argument("--original", type=Path, help="optional directory with v0.1.0 archive to also exercise run.py")
    ap.add_argument("--name", required=True, help="archive release name, e.g. v0.2.0")
    ap.add_argument("--target", required=True, choices=sorted(run.install.ORIGINAL_SUMS))
    ap.add_argument("--companion", type=Path, default=run.REPO / "examples/action-check/server.py",
                    help="explicit companion server path")
    args = ap.parse_args()

    # 1. Trusted archive + explicit companion -> PASS (exit 0)
    code, real = invoke_companion(args.release, args.name, args.target, args.companion)
    run.require(code == 0 and real["result"] == "PASS", f"explicit companion failed: {real}")
    run.require(real["discovery"]["result"] == "PASS" and real["discovery"]["tool"] == "action_check",
                f"unexpected discovery: {real['discovery']}")
    run.require(
        [(k, v["core_decision"], v["expected_status"], v["companion_status"], v["result"])
         for k, v in real["cases"].items()] == [
            ("unchanged", "amber", "proceed", "proceed", "PASS"),
            ("corrected", "blue", "review", "review", "PASS"),
            ("revoked", "abstain", "review", "review", "PASS"),
        ],
        f"unexpected case verdicts: {real['cases']}",
    )
    run.require(set(real["cases"]) == {"unchanged", "corrected", "revoked"},
                f"unexpected case keys: {real['cases']}")
    run.require(set(real["access_boundaries"]) == {"private_vault", "credential_revoked"}
                and all(v["result"] == "PASS" for v in real["access_boundaries"].values()),
                f"unexpected access boundary verdicts: {real['access_boundaries']}")
    prov = real["provenance"]
    run.require(prov["skipped_platforms"] == companion.skipped_platforms(args.target), "wrong skipped platforms")
    run.require(prov["cli_version"] == prov["server_version"] == companion.version_of(args.name), "version mismatch")
    print("explicit", real["result"], "binary", prov["binary_sha256"][:12], "companion", prov["companion_sha256"][:12],
          "skipped", ",".join(prov["skipped_platforms"]))

    # 2. Control stubs against the same extracted archive binary
    with tempfile.TemporaryDirectory(prefix="release-companion-stubs-") as tmp:
        controls = [
            ("incomplete", 2, "INCONCLUSIVE", "incomplete_reply"),
            ("cannot_verify", 2, "INCONCLUSIVE", "companion_cannot_verify"),
            ("wrong_action", 1, "FAIL", "wrong_action_verdict"),
            ("no_tool", 2, "INCONCLUSIVE", "tool_unavailable"),
            ("paginated_writable", 1, "FAIL", "unsafe_tool_metadata"),
            ("private_bypass", 1, "FAIL", "access_boundary_violation"),
            ("sticky_unavailable", 2, "INCONCLUSIVE", "companion_cannot_verify"),
            ("revoked_cred_bypass", 1, "FAIL", "access_boundary_violation"),
            ("disclosure", 1, "FAIL", "access_boundary_violation"),
            ("oversized_disclosure", 1, "FAIL", "access_boundary_violation"),
            ("shutdown_disclosure", 1, "FAIL", "access_boundary_violation"),
        ]
        for mode, want_code, want_result, want_reason in controls:
            stub = Path(tmp) / f"stub_{mode}.py"
            if mode == "sticky_unavailable":
                stub.write_text(
                    STICKY_WRAPPER_SCRIPT.replace("__REAL__", str(args.companion.resolve())),
                    encoding="utf-8",
                )
            else:
                stub.write_text(STUB_SCRIPT.replace("__MODE__", mode), encoding="utf-8")
            code, body = invoke_companion(args.release, args.name, args.target, stub)
            run.require(code == want_code and body["result"] == want_result and body["reason"] == want_reason,
                        f"stub {mode}: expected ({want_code}, {want_result}, {want_reason}), got ({code}, {body})")
            run.require(body["provenance"]["binary_sha256"] == prov["binary_sha256"],
                        f"stub {mode} ran different service binary")
            if mode == "incomplete":
                run.require(body["discovery"]["result"] == "PASS", "incomplete stub should still pass discovery")
                run.require(set(body["cases"]) == {"unchanged", "corrected", "revoked"}
                            and all(c["result"] == "INCONCLUSIVE" and c["reason"] == "incomplete_reply"
                                    for c in body["cases"].values()), f"wrong incomplete cases: {body['cases']}")
            elif mode == "cannot_verify":
                run.require(set(body["cases"]) == {"unchanged", "corrected", "revoked"}
                            and all(c["result"] == "INCONCLUSIVE" and c["reason"] == "companion_cannot_verify"
                                    for c in body["cases"].values()), f"wrong unavailable cases: {body['cases']}")
                run.require(set(body["access_boundaries"]) == {"private_vault", "credential_revoked"}
                            and body["access_boundaries"]["private_vault"]["result"] == "PASS"
                            and body["access_boundaries"]["credential_revoked"]["result"] == "INCONCLUSIVE"
                            and body["access_boundaries"]["credential_revoked"]["reason"] == "companion_cannot_verify",
                            f"cannot_verify boundaries unexpected: {body['access_boundaries']}")
            elif mode == "sticky_unavailable":
                run.require(all(c["result"] == "PASS" for c in body["cases"].values()),
                            f"sticky_unavailable should pass decision cases: {body['cases']}")
                run.require(body["access_boundaries"]["private_vault"]["result"] == "PASS"
                            and body["access_boundaries"]["credential_revoked"]["result"] == "INCONCLUSIVE"
                            and body["access_boundaries"]["credential_revoked"]["reason"] == "companion_cannot_verify",
                            f"sticky_unavailable should not pass credential_revoked: {body['access_boundaries']}")
            elif mode == "wrong_action":
                run.require(body["cases"]["unchanged"]["result"] == "PASS"
                            and body["cases"]["corrected"]["result"] == "FAIL"
                            and body["cases"]["revoked"]["result"] == "FAIL", f"wrong_action cases: {body['cases']}")
            elif mode == "paginated_writable":
                run.require(body["discovery"]["result"] == "FAIL"
                            and body["discovery"]["reason"] == "unsafe_tool_metadata",
                            f"paginated_writable did not fail discovery: {body['discovery']}")
            elif mode == "private_bypass":
                pv = body["access_boundaries"]["private_vault"]
                run.require(pv["result"] == "FAIL" and pv["reason"] == "access_boundary_violation"
                            and pv["companion_status"] == "proceed",
                            f"private_bypass did not fail verdict enforcement independently of leaks: {body['access_boundaries']}")
            elif mode == "revoked_cred_bypass":
                run.require(body["access_boundaries"]["private_vault"]["result"] == "PASS"
                            and body["access_boundaries"]["credential_revoked"]["result"] == "FAIL"
                            and body["access_boundaries"]["credential_revoked"]["reason"] == "access_boundary_violation",
                            f"revoked_cred_bypass did not fail credential_revoked: {body['access_boundaries']}")
            elif mode == "disclosure":
                run.require(body["cases"]["unchanged"]["result"] == "FAIL"
                            and body["cases"]["unchanged"]["reason"] == "access_boundary_violation",
                            f"disclosure did not fail on Unicode-escaped token: {body['cases']}")
            elif mode == "oversized_disclosure":
                run.require(body["cases"]["unchanged"]["result"] == "FAIL"
                            and body["cases"]["unchanged"]["reason"] == "access_boundary_violation",
                            f"oversized_disclosure did not fail on oversized token frame: {body['cases']}")
            elif mode == "shutdown_disclosure":
                run.require(body["result"] == "FAIL" and body["reason"] == "access_boundary_violation",
                            f"shutdown_disclosure did not catch escaped shutdown diagnostic: {body}")
            print("stub", mode, "result", body["result"], "reason", body["reason"])

    # 3. Full run.py --companion integration when --original is also supplied
    if args.original is not None:
        done = subprocess.run(
            [sys.executable, str(Path(run.__file__).resolve()),
             "--release", str(args.release), "--original", str(args.original),
             "--name", args.name, "--target", args.target,
             "--companion", str(args.companion)],
            capture_output=True, text=True,
        )
        full = json.loads(done.stdout)
        run.require(done.returncode == 0 and full["result"] == "PASS", f"run.py --companion failed: {full}")
        run.require(full["companion"]["result"] == "PASS"
                    and full["companion"]["provenance"]["binary_sha256"] == full["binary_sha256"] == prov["binary_sha256"],
                    f"run.py companion provenance mismatch: {full}")
        print("run.py --companion", full["result"], "binary", full["binary_sha256"][:12])


if __name__ == "__main__":
    main()
