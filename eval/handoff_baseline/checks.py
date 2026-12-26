"""Offline checks. Only recipe version queries, Codex's no-model probe and scripted clients."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import tomllib

MIXED = Path(__file__).resolve().parents[1] / "mixed_handoff"
sys.path.insert(0, str(MIXED))
import scenario  # noqa: E402
import grade  # noqa: E402
import recipes  # noqa: E402
import simulate  # noqa: E402
import trial  # noqa: E402

P = scenario.PROTOCOL
VERSIONS = {"claude-code": "2.1.354", "codex": "0.179.0"}


class Refused(ValueError):
    """A fixed message safe to show the operator."""


def require(ok, message):
    if not ok:
        raise Refused(message)


def credentials(client):
    return any(os.environ.get(key, "").strip() for key in recipes.recipe(client).KEYS)


def version(client):
    recipe = recipes.recipe(client)
    with tempfile.TemporaryDirectory() as home:
        env = {"PATH": os.environ["PATH"], **recipe.environment(Path(home))}
        result = subprocess.run([recipe.EXECUTABLE, "--version"], cwd=home, env=env, timeout=15,
                                capture_output=True, text=True, check=True)
    require(re.search(r"(?<![\d.])" + re.escape(VERSIONS[client]) + r"(?![\d.])", result.stdout),
            "incompatible client version")
    return VERSIONS[client]


def probe(place):
    plan = trial.load(place / "plan.json")
    wanted = P["tools"][plan["role"]]
    for server, seen in trial.probe(place).items():
        require(seen["client"] and seen["client"]["name"] == recipes.recipe("codex").WIRE_NAME
                and seen["offered"] == wanted[server] and not seen["calls"], "unexpected Codex tools")
    require(not any((place / "cwd").iterdir()), "probe left files in the session")


def branch(t, name):
    require(t["simulated"], "expected a simulation")
    v = grade.grade(t, name)
    if v["status"] == "adapter failure":
        return {"status": v["status"], "problems": v["problems"]}
    return {"status": v["status"], "wrong": {k: why for k, (r, why) in v["items"].items() if r == "wrong"},
            "review": [k for k, (r, _) in v["items"].items() if r == "review"]}


def replay(binary, work):
    # This process has no credentials. Suppress client stderr and never echo an exception or raw output.
    scenario.case()
    manifest = MIXED.parents[1] / "rattle/rust/Cargo.toml"
    portable = "exograph " + tomllib.loads(manifest.read_text())["workspace"]["package"]["version"]
    actual = subprocess.run([binary, "--version"], capture_output=True, text=True, check=True, timeout=15)
    require(actual.stdout.strip() == portable, "expected the portable binary from this checkout")
    expected = trial.load(MIXED / "verdicts.json")
    require(expected.keys() == simulate.TRACES.keys(), "trace list changed")
    for name, (writer, reader, writes, reads) in simulate.TRACES.items():
        path = simulate.run_trace(name, binary, work, work / "out")
        t = trial.load(path)
        require(t["server"] == portable, "binary changed during preflight")
        require(branch(t, name) == expected[name], "unexpected verdict")
        print(json.dumps([t["server"], name, dict(writer=writer, reader=reader, writes=writes,
                                                  reads=reads, status=expected[name]["status"])]), flush=True)


def preflight(binary, parent):
    out = {"live": "unmeasured", "blockers": [], "simulated": {}, "clients": {}}
    for client in VERSIONS:
        if not credentials(client):
            out["blockers"].append("missing " + " or ".join(recipes.recipe(client).KEYS))
        try:
            out["clients"][client] = version(client)
        except (ValueError, OSError, subprocess.SubprocessError):
            out["blockers"].append(f"need {client} {VERSIONS[client]}")
    with tempfile.TemporaryDirectory(dir=parent) as folder:
        work = Path(folder).resolve()
        if work.is_relative_to(Path("/tmp").resolve()):
            out["blockers"].append("choose a workspace outside /tmp")
        env = {"PATH": os.environ["PATH"], "HOME": str(work)}
        done = subprocess.run([sys.executable, __file__, str(binary), str(work)], cwd=work, env=env,
                              capture_output=True, text=True, timeout=300)
        for line in done.stdout.splitlines():
            out["binary"], name, result = json.loads(line)
            out["simulated"][name] = result
        if done.returncode or len(out["simulated"]) != len(simulate.TRACES):
            out["blockers"].append("check the portable binary, case, protocol, tools and scripted verdicts")
        elif "codex" in out["clients"]:
            # Use only the probe homes and logs. trial.probe removes all credential variables.
            for role, place in (("writer", work / "resumed-by-claude-code" / "writer"),
                                ("reader", work / "resumed-by-codex" / "reader-B-1")):
                try:
                    probe(place)
                    out["codex_" + role] = "pinned tools"
                except (Exception, SystemExit):
                    out["blockers"].append("Codex probe failed for " + role)
    return out


if __name__ == "__main__":
    replay(sys.argv[1], Path(sys.argv[2]))
