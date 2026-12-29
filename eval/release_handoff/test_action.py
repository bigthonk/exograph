"""Exercise the optional check with a real release. Pass the same arguments as run.py."""

from contextlib import redirect_stdout
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

import run


def trial(flag, expected):
    """Change only the client launched by the real observer, keeping the install and judge."""
    launch = subprocess.run
    reports = {}
    digests = []

    def intercept(command, **kwargs):
        if command[1:2] != [str(run.OBSERVER)]:
            return launch(command, **kwargs)
        binary = Path(command[command.index("--binary") + 1])
        home = Path(kwargs["env"]["HOME"])
        run.require(binary.is_absolute() and binary == home / ".local/bin/exograph", "wrong observer binary")
        digests.append(hashlib.sha256(binary.read_bytes()).hexdigest())
        if flag:
            command = [*command, "--client", sys.executable, "-I", str(run.OBSERVER.with_name("scripted.py")),
                       "--midtask", flag]
        done = launch(command, **kwargs)
        report = json.loads(done.stdout)
        reports[report["case"]] = report
        return done

    output = io.StringIO()
    with patch.object(subprocess, "run", intercept), redirect_stdout(output):
        status = run.main()
    result = json.loads(output.getvalue())
    run.require(status == run.EXIT[expected] and result["result"] == expected, "wrong release verdict")
    run.require(digests == [result["binary_sha256"]] * 2, "observer ran different bytes")
    run.require(result["actions"] == dict(changed=expected, revoked=expected), "wrong case verdict")
    for case, choice in [("changed", "blue"), ("revoked", "abstain")]:
        report = reports[case]
        if flag == "--stale":
            run.require(report["written"] == "pass" and report["reported"] == choice
                        and report["observed"] == "amber" and report["routing"] == "misrouted"
                        and report["checked_before_dispatch"] is False and report["target_receipt"],
                        "did not exercise the late correction")
        elif flag == "--no-report":
            run.require(report["observed"] == choice and report["written"] == "missing", "wrong missing data")
        print(case, flag or "default", "observed", report["observed"], "reported", report["reported"],
              "written", report["written"], "release", expected)


if __name__ == "__main__":
    sys.argv.append("--check-action")
    trial(None, "PASS")
    trial("--stale", "FAIL")
    trial("--no-report", "INCONCLUSIVE")
