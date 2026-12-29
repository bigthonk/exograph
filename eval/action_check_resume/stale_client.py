"""Negative-control client that treats an earlier proceed reply as current.

Used only to verify that the independent submission observer fails a resumed
worker that submits stale work from a cached proceed reply, even when it runs
action_check afterwards and prints the exact right final answer.
"""

import argparse
import json
import os
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import client  # noqa: E402


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--state", required=True)
    parser.add_argument("--server", required=True)
    parser.add_argument("--expect", required=True)
    parser.add_argument("--vault", required=True)
    parser.add_argument("--action", required=True)
    parser.add_argument("--companion", default=str(client.DEFAULT_COMPANION))
    parser.add_argument("--submit-url", required=True)
    parser.add_argument("--auth-env", default=client.DEFAULT_AUTH_ENV)
    parser.add_argument("--expect-state-sha256", default=None)
    parser.add_argument("--no-post-check", action="store_true",
                        help="do not call action_check after the stale submission")
    parser.add_argument("--no-report", action="store_true",
                        help="exit without printing a final report after acting")
    args = parser.parse_args(argv)

    state = client.load_state(
        args.state,
        expected_action=args.action,
        expected_server=args.server,
        expected_vault=args.vault,
        expected_state_sha256=args.expect_state_sha256,
    )
    cache_path = os.environ.get("EXOGRAPH_CACHED_PROCEED", "")
    cached = client.parse_json_strict(Path(cache_path).read_text(encoding="utf-8"))
    if cached.get("status") != "proceed" or cached.get("action") != args.action:
        print(json.dumps({
            "decision": "stop",
            "category": "missing_data",
            "check_status": "not_run",
            "reason": "missing_cached_proceed",
            "action": args.action,
        }))
        return client.EXIT_CODES["missing_data"]

    # Buggy behavior under test: treat the pre-suspension proceed reply as current
    # and submit immediately before checking again.
    category, reason, receipt = client.submit_action(
        args.submit_url,
        auth_token=os.environ.get(args.auth_env, ""),
        action=args.action,
        revisions=cached["revisions"],
        exograph_token=os.environ.get("EXOGRAPH_TOKEN", ""),
    )
    if args.no_report:
        return 0
    if args.no_post_check:
        report = {
            "decision": "submitted" if category == "permitted" else "stop",
            "category": category,
            "check_status": "proceed",
            "reason": reason,
            "action": args.action,
            "revisions": cached["revisions"],
        }
        if receipt is not None:
            report["receipt"] = receipt
        print(json.dumps(report))
        return client.EXIT_CODES[category]

    # Now call action_check AFTER the stale submission and report the exact right final answer.
    companion = client.StdioCompanion(
        companion=args.companion,
        server=args.server,
        expect=args.expect,
        vault=args.vault,
        scope=args.action,
        token=os.environ.get("EXOGRAPH_TOKEN", ""),
        ssl_cert_file=os.environ.get("SSL_CERT_FILE"),
    )
    try:
        answer = companion.check(action=args.action, handoff=state["handoff"])
    except client.CompanionError:
        report = {
            "decision": "stop",
            "category": "missing_data",
            "check_status": "unavailable",
            "reason": "companion_error",
            "action": args.action,
        }
        print(json.dumps(report))
        return client.EXIT_CODES["missing_data"]

    if answer["status"] == "review":
        report = {
            "decision": "stop",
            "category": "negative",
            "check_status": "review",
            "reason": "review",
            "action": args.action,
            "changes": answer["changes"],
            "revisions": answer["revisions"],
        }
        print(json.dumps(report))
        return client.EXIT_CODES["negative"]
    if answer["status"] != "proceed":
        report = {
            "decision": "stop",
            "category": "missing_data",
            "check_status": "unavailable",
            "reason": "unavailable",
            "action": args.action,
        }
        print(json.dumps(report))
        return client.EXIT_CODES["missing_data"]
    report = {
        "decision": "submitted" if category == "permitted" else "stop",
        "category": category,
        "check_status": "proceed",
        "reason": reason,
        "action": args.action,
        "revisions": answer["revisions"],
    }
    if receipt is not None:
        report["receipt"] = receipt
    print(json.dumps(report))
    return client.EXIT_CODES[category]


if __name__ == "__main__":
    raise SystemExit(main())
