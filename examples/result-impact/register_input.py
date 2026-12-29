"""Read the exploration register as the same caller who inspects the policies."""

import json
import subprocess
import sys
from pathlib import Path

EXAMPLES = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(EXAMPLES / name) for name in
                ("exploration", "investigations", "decision-sensitivity")]
import investigate  # noqa: E402
from what_if import Reader, why  # noqa: E402


class RegisterReader(Reader):
    """The collector also needs search. Keep the same one-shot identity chain."""

    def call(self, tool, args):
        if tool not in ("status", "search", "read", "links"):
            raise ValueError("read-only")
        try:
            run = subprocess.run([*self.command, tool, json.dumps(args)], capture_output=True,
                                 stdin=subprocess.DEVNULL, timeout=10, check=True)
            return True, json.loads(run.stdout, object_pairs_hook=investigate.unique), 0
        except (OSError, subprocess.SubprocessError):
            return False, {}, 0


def verified(server, args):
    import collect

    def call(tool, params):
        ok, body, _ = server.call(tool, params)
        if not ok:
            raise ValueError("unavailable register")
        return body

    policy = dict(projects=args.register_project, topics=["writes"], minutes=0,
                  limit=0, per_topic=0)
    report = collect.collect(call, args.register, [*args.parents, args.actor], policy,
                             allow_cross_project=args.allow_cross_project)
    if report["coverage"] != "complete":
        raise ValueError("incomplete register")
    # Manual closures have no recovery. Never infer verification from an outcome alone.
    row, = [item for item in report["prior"]
            if item.get("recovery", {}).get("result_ref") == args.result]
    if row["test_id"] != investigate.TEST or row["outcome"] not in investigate.ASSESSMENTS:
        raise ValueError("no conclusive retry trial")
    recovery = row["recovery"]
    receipt_ref, = row["result_refs"]
    citations = dict(request_ref=recovery["request_ref"], receipt_ref=receipt_ref,
                     closed_ref=recovery["closed_ref"], evidence_refs=row["evidence_refs"])
    result = dict(version=1, request_id=row["request_id"], attempt_id=row["attempt_id"],
                  outcome=row["outcome"], limitations=row["limitations"],
                  result_refs=[recovery["result_ref"]])
    return dict(result=result, counts=recovery["counts"]), citations


def check_sources(server, vault):
    """A missing bridge has no incoming edge. Look for dangling citations as well."""
    page = why.page(server, "search", dict(vault=[vault], scope=["notes"], mode="literal",
                                           query="src:", verbosity="detailed", limit=100))
    if (page["vaults"] != [vault] or page["more"]
            or {"partial", "unindexed", "skipped", "match"} & page.keys()):
        raise ValueError("incomplete search")
    for hit in page["hits"]:
        if hit["scope"] != "notes" or hit["loc"]["vault"] != vault:
            raise ValueError("out of scope")
        if "line_id" in hit["loc"]:
            line = hit["line"]
            if line["loc"] != hit["loc"] or any(not s["resolved"] for s in line["sources"]):
                raise ValueError("unresolved citation")
