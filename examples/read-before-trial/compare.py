"""Compare a current exploration option with a bounded read of existing receipts."""

import argparse
from datetime import date
import json
from pathlib import Path
import subprocess
import sys

EXAMPLES = Path(__file__).resolve().parent.parent
for directory in ("gap-priority", "exploration_portfolio", "reproduction-check"):
    sys.path.insert(0, str(EXAMPLES / directory))
import check  # noqa: E402
import portfolio  # noqa: E402
import priority  # noqa: E402
from explore import TESTS, count, require  # noqa: E402

MAX_SOURCES = 8
MAX_RECORDS = 128


class Reader(priority.Reader):
    """Charge each attempted one-shot read, including an unavailable note."""

    reads = 0

    def call(self, tool, args):
        require(tool == "read")
        self.reads += 1
        return super().call(tool, args)


def bindings(values):
    require(all("=" not in key for key in values))
    return [f"{key}={value}" for key, value in values.items()]


def binding_keys(labels):
    result = set()
    for label in set(labels):
        key, _, value = label.partition("=")
        require(check.label(key) and check.label(value) and key not in result)
        result.add(key)
    return result


def proposal(report, allowed, test, name):
    if report["coverage"] == "incomplete":
        return None
    require(report["coverage"] == "complete")
    request_id = portfolio.current(report).get(test)
    if not request_id or name not in allowed.get(request_id, {}):
        return None
    request = next(c["request"] for c in report["candidates"] if c["request"]["id"] == request_id)
    option = allowed[request_id][name]
    spec = TESTS[test]
    rules = {spec.symptom: "supported", spec.alternative: "refuted"}
    require(count(request["max_attempts"]) == 1 and request["outcome_rules"] == rules)
    require(portfolio.validate(option, spec.hypotheses) is None)
    require(option["predict"] == dict(zip(spec.hypotheses, (spec.symptom, spec.alternative))))

    # A portfolio option uses maps. The receipt convention uses sets of labels.
    premises = option["premises"].copy()
    require("population" in premises)
    controls = dict(test=test, operation=option["operation"], fixtures=[premises.pop("fixture")],
                    retry_policy=premises.pop("retry_policy"),
                    measurement_point=premises.pop("measurement_point"),
                    conditions=bindings(premises), assumptions=bindings(option["replace"]))
    return request, option["cost"], controls


def classify(group, controls, rules, since):
    """Judge original executions, never the number or recency of their copies."""
    expected = check.comparison_key(controls)
    required_conditions = binding_keys(controls["conditions"])
    today = date.today()
    measurements = []
    for run in group["executions"]:
        entries = group["receipts"][run]
        row = entries[0]["record"]
        # The immutable runner ID includes the original measurement day.
        stamp, _, job = run.partition("/")
        day = date.fromisoformat(stamp)
        require(check.label(job) and day.isoformat() == stamp and day <= today)
        require(set(check.PROTOCOL + check.SETS) <= row.keys())
        require(len(set(row["fixtures"])) == 1 and binding_keys(row["assumptions"]))
        require(required_conditions <= binding_keys(row["conditions"]))
        actual = check.comparison_key(row)
        differences = [k for k, a, b in zip(check.CONTROLS, actual, expected) if a != b]
        if differences:
            reason = "different conditions"
        elif day < since:
            reason = "stale"
        elif row["result"] not in rules:
            reason = "inconclusive"
        else:
            reason = "current"
        measurements.append(dict(run=run, result=row["result"], citation=entries[0]["loc"],
                                 receipts=len(entries), differences=differences, reason=reason,
                                 reports=sum(r["execution"] == run for r in group["reports"])))
    return measurements


def assess(reader, args, request, controls):
    runs, runs_ok = check.collect(reader, args.runs, True)
    reports, reports_ok = check.collect(reader, args.reports, False)
    require(runs_ok and reports_ok and len(runs) + len(reports) <= MAX_RECORDS)
    claim = request["question"]
    group = check.compare([r for r in runs if r["record"]["claim"] == claim],
                          [r for r in reports if r["record"]["claim"] == claim])
    require(not group["conflicting_runs"])
    require(all(row["execution"] and row["agrees_with_run"] for row in group["reports"]))

    measurements = classify(group, controls, request["outcome_rules"], args.since)
    reasons = {item["reason"] for item in measurements}
    current = [item for item in measurements if item["reason"] == "current"]
    if len({item["result"] for item in current}) > 1:
        reason = "conflicting measurements"
    elif "inconclusive" in reasons:
        reason = "inconclusive"
    elif current:
        first = current[0]
        return dict(status="settled", reason="matching measurement", measurements=measurements,
                    citation=first["citation"], outcome=request["outcome_rules"][first["result"]])
    elif "stale" in reasons:
        reason = "stale"
    elif reasons:
        reason = "different conditions"
    else:
        reason = "no measurement"
    return dict(status="open", reason=reason, measurements=measurements,
                citation=None, outcome=None)


def compare(args, selected):
    unknown = dict(status="incomplete", outcome=None, citation=None, measurements=None)
    if selected is None:
        return dict(unknown, reason="proposal unavailable", reads=0, launches=0,
                    trial_eligible=None, recommendation="recheck proposal", cost=None)

    request, price, controls = selected
    reader = Reader(args)
    try:
        answer = assess(reader, args, request, controls)
    except (priority.record.Stop, AttributeError, OSError, subprocess.SubprocessError, ValueError,
            LookupError, TypeError, RecursionError):
        answer = dict(unknown, reason="evidence unavailable")
    total = reader.reads * args.read_cost
    cheaper = total < price if answer["status"] != "incomplete" else None
    settled = answer["status"] == "settled"
    recommendation = "keep trial eligible"
    if settled:
        recommendation = "reuse" if cheaper else "settled without a cheaper read"
    return dict(answer, request_id=request["id"], test=args.test, option=args.option,
                since=args.since.isoformat(), reads=reader.reads, launches=0,
                cost=dict(per_read=args.read_cost, reads=total, trial=price, cheaper=cheaper),
                trial_eligible=not settled, recommendation=recommendation)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--binary", default="exograph")
    parser.add_argument("--root", required=True)
    parser.add_argument("--as", dest="actor", required=True)
    parser.add_argument("--for", dest="parents", action="append", default=[])
    parser.add_argument("--test", required=True, choices=TESTS)
    parser.add_argument("--option", required=True)
    parser.add_argument("--allowed", required=True, type=Path)
    parser.add_argument("--since", required=True, type=date.fromisoformat)
    parser.add_argument("--read-cost", required=True, type=int, help="credits per source read")
    for flag in ("--runs", "--reports"):
        parser.add_argument(flag, action="append", nargs=2, default=[], required=flag == "--runs",
                            metavar=("VAULT", "NOTE"))
    args = parser.parse_args()
    try:
        require(len(args.runs) + len(args.reports) <= MAX_SOURCES)
        require(args.since <= date.today() and 0 <= args.read_cost <= 10**9)
        report = portfolio.read(sys.stdin.buffer)
        with args.allowed.open("rb") as stream:
            allowed = portfolio.read(stream)
        selected = proposal(report, allowed, args.test, args.option)
    except (AttributeError, OSError, ValueError, TypeError, LookupError, RecursionError):
        parser.error("invalid proposal, option, source limit, date or cost")
    answer = compare(args, selected)
    print(json.dumps(answer, sort_keys=True, indent=2))
    return int(answer["status"] == "incomplete")


if __name__ == "__main__":
    sys.exit(main())
