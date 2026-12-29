"""Replay two synthetic registers, an exchanged destination, a revocation and access boundaries."""

import argparse
from contextlib import contextmanager
import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(REPO_ROOT / "eval"))
import mcp  # noqa: E402
import verify as verifier  # noqa: E402

REQUEST_ID = "explore-c6594bc137e06ed4cb49ab5a83be90ce1f51b145e3d30bc32a025f676123adfb"
ASH_REQUEST_ID = "explore-ash-7b4d2e9a1c3f50861234567890abcdef1234567890abcdef12345678"
TEST_ID = "retry_after_ack_loss"
OPERATION = "trial_closure"
PRINCIPAL = "city"


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


@contextmanager
def isolated_home(workdir):
    """Ensure direct mcp.Server subprocesses inherit the isolated UTC home, never the caller's."""
    updates = {
        "HOME": str(workdir),
        "XDG_CONFIG_HOME": str(workdir),
        "TZ": "UTC",
    }
    saved = {key: os.environ.get(key) for key in updates}
    try:
        for key, value in updates.items():
            os.environ[key] = value
        yield
    finally:
        for key, prev in saved.items():
            if prev is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = prev


def default_binary():
    env_bin = os.environ.get("EXOGRAPH")
    if env_bin:
        return env_bin
    local_debug = REPO_ROOT / "rattle/rust/target/debug/exograph"
    if local_debug.exists():
        return str(local_debug)
    return shutil.which("exograph") or str(local_debug)


def sha256_hex(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class SyntheticFixture:
    """Isolated Exograph root with executor, Peak, Ash and Twin synthetic registers."""

    def __init__(self, workdir, binary):
        self.workdir = Path(workdir)
        self.binary = str(binary)
        self.root = self.workdir / "root"
        self.root.mkdir(parents=True, exist_ok=True)
        self.env = {
            "HOME": str(self.workdir),
            "XDG_CONFIG_HOME": str(self.workdir),
            "TZ": "UTC",
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        }
        (self.root / "exograph.toml").write_text(
            'schema = 2\n'
            f'organisation = "{PRINCIPAL}"\n'
            '[people.alex]\n'
            'teams = ["executor", "peak"]\n'
            '[people.bob]\n'
            'teams = ["executor", "ash"]\n'
            '[people.carol]\n'
            'teams = ["executor", "peak", "ash", "twin"]\n'
            '[people.dana]\n'
            'teams = ["ash"]\n'
            '[agents.reviewer]\n'
            'kind = "ai"\n'
            'owner = "person:carol"\n',
            encoding="utf-8",
        )

    def sync(self):
        subprocess.run(
            [self.binary, "sync", "--root", str(self.root), "--no-fetch"],
            env=self.env, capture_output=True, text=True, timeout=30, check=True,
        )

    def add_register_line(self, vault, name, category, data, day):
        if isinstance(data, dict):
            data = json.dumps(data)
        body = f"[{category}] {data} #stated ({day})"
        path = self.root / "vaults" / vault / "exploration" / f"{name}.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            path.write_text(f"# {name}\n\n", encoding="utf-8")
        with path.open("a", encoding="utf-8") as stream:
            stream.write(f"- {body}\n")
        return f"{vault}/exploration/{name}.md#^{sha256_hex(body)[:12]}"

    def add_source(self, vault, rel_path, title, text):
        path = self.root / "vaults" / vault / rel_path
        path.parent.mkdir(parents=True, exist_ok=True)
        content = f"# {title}\n\nm1 {text}\n"
        path.write_text(content, encoding="utf-8")
        return "sha256:" + sha256_hex(content)

    def append_note(self, vault, note, observations, *, title=None, expected_checksum=None,
                    caller=("--as", "person:carol")):
        with isolated_home(self.workdir):
            server = mcp.Server(self.binary, str(self.root), list(caller))
            try:
                server.handshake("executor-mapping-fixture", "1")
                args = {"vault": vault, "note": note, "observations": observations}
                if title is not None:
                    args["title"] = title
                if expected_checksum is not None:
                    args["expected_checksum"] = expected_checksum
                ok, body, _ = server.call("note_append", args)
                if not ok:
                    raise RuntimeError(f"note_append failed: {body}")
                return body
            finally:
                server.close()
                if server.proc.stdout is not None:
                    server.proc.stdout.close()

    def build_register(self, vault, projects, *, start_seq, day, use_nbsp=False,
                       include_request=True, compact_request=False, request_id=REQUEST_ID,
                       test_id=TEST_ID):
        self.add_register_line(vault, "history", "scope", " ".join(projects), day)
        finding_refs = {}
        sep = "\u00a0" if use_nbsp else " "
        for idx, project in enumerate(projects):
            self.add_register_line(vault, project, "project", project, day)
            finding_refs[project] = self.add_register_line(
                vault, project, "finding",
                f"{start_seq + idx}{sep}{test_id} duplicate_save", day,
            )
        if include_request:
            self.add_register_line(vault, projects[0], "context", "Résumé — 再試行", day)
            req_payload = {
                "version": 1,
                "id": request_id,
                "question": (
                    "Save one decision, drop its acknowledgement and retry the same write once. "
                    "Are there two durable copies?"
                ),
                "decision_refs": [],
                "evidence_refs": [finding_refs[p] for p in projects],
                "hypotheses": [
                    "The retry saves the same decision twice.",
                    "Only the display duplicates it. Storage contains one decision.",
                ],
                "test_id": test_id,
                "outcome_rules": {"duplicate_save": "supported", "single_save": "refuted"},
                "max_attempts": 1,
            }
            req_text = (
                json.dumps(req_payload, sort_keys=True, separators=(",", ":"))
                if compact_request else json.dumps(req_payload)
            )
            request_ref = self.add_register_line(vault, "history", "request", req_text, day)
        else:
            request_ref = None
        return finding_refs, request_ref

    def approve_mapping(self, *, mapping_id, issuer, ev_vault, ev_note, ev_title,
                        source_rel, source_title, source_text,
                        valid_from, valid_to, obs_date, operation,
                        pairs, dest_alias, dest_override_by_alias=None,
                        caller=("--as", "person:carol")):
        source_id = self.add_source(ev_vault, source_rel, source_title, source_text)
        self.sync()

        def spec_for(chosen_dest_alias):
            dest_pair = next(p for p in pairs if p[0] == chosen_dest_alias)
            draft = {
                "mapping_id": mapping_id,
                "issuer": issuer,
                "allowed_operation": operation,
                "valid_from": valid_from,
                "valid_to": valid_to,
                "destination": {
                    "alias": chosen_dest_alias,
                    "executor_project": (PRINCIPAL, dest_pair[1][0], dest_pair[1][1]),
                    "receiving_project": (PRINCIPAL, dest_pair[2][0], dest_pair[2][1]),
                },
                "aliases": [
                    {
                        "alias": alias,
                        "executor_project": (PRINCIPAL, exec_proj[0], exec_proj[1]),
                        "receiving_project": (PRINCIPAL, recv_proj[0], recv_proj[1]),
                    }
                    for alias, exec_proj, recv_proj in pairs
                ],
            }
            return verifier.mapping_spec_digest(draft)

        overrides = dest_override_by_alias or {}
        observations = []
        for alias, exec_proj, recv_proj in pairs:
            spec_digest = spec_for(overrides.get(alias, dest_alias))
            text = (
                f"Map mapping {mapping_id} spec {spec_digest} "
                f"alias {alias} "
                f"from {PRINCIPAL}:{exec_proj[0]}:{exec_proj[1]} "
                f"to {PRINCIPAL}:{recv_proj[0]}:{recv_proj[1]} "
                f"for {operation} citing {source_id}"
            )
            observations.append({
                "category": "approval",
                "text": text,
                "provenance": "stated",
                "effective_from": valid_from,
                "effective_to": valid_to,
                "date": obs_date,
                "sources": [{"title": source_title, "at": "m1"}],
            })
        written = self.append_note(ev_vault, ev_note, observations, title=ev_title, caller=caller)
        checksum = written["checksum"]
        aliases_out = []
        dest_entry = None
        for (alias, exec_proj, recv_proj), row in zip(pairs, written["written"]):
            entry = {
                "alias": alias,
                "executor_project": {
                    "principal": PRINCIPAL, "vault": exec_proj[0], "project": exec_proj[1],
                },
                "receiving_project": {
                    "principal": PRINCIPAL, "vault": recv_proj[0], "project": recv_proj[1],
                },
                "evidence": {
                    "vault": ev_vault,
                    "note": ev_note,
                    "line_id": row["line_id"],
                    "checksum": checksum,
                    "source_id": source_id,
                },
            }
            aliases_out.append(entry)
            if alias == dest_alias:
                dest_entry = {
                    "alias": alias,
                    "executor_project": copy.deepcopy(entry["executor_project"]),
                    "receiving_project": copy.deepcopy(entry["receiving_project"]),
                }
        return {
            "version": 1,
            "mapping_id": mapping_id,
            "issuer": issuer,
            "allowed_operation": operation,
            "valid_from": valid_from,
            "valid_to": valid_to,
            "destination": dest_entry,
            "aliases": aliases_out,
        }

    def build_handoff(self, *, exec_vault, exec_projects, exec_findings,
                      recv_vault, recv_projects, recv_findings, recv_request_ref,
                      pairs, dest_project, operation=OPERATION,
                      request_id=REQUEST_ID, test_id=TEST_ID):
        return {
            "version": 1,
            "operation": operation,
            "request_id": request_id,
            "test_id": test_id,
            "executor": {
                "principal": PRINCIPAL,
                "vault": exec_vault,
                "projects": list(exec_projects),
            },
            "receiving": {
                "principal": PRINCIPAL,
                "vault": recv_vault,
                "projects": list(recv_projects),
                "request_ref": recv_request_ref,
                "destination": {
                    "principal": PRINCIPAL,
                    "vault": recv_vault,
                    "project": dest_project,
                },
            },
            "aliases": [
                {
                    "alias": alias,
                    "executor_project": {
                        "principal": PRINCIPAL, "vault": exec_proj[0], "project": exec_proj[1],
                    },
                    "executor_finding_ref": exec_findings[exec_proj[1]],
                    "receiving_project": {
                        "principal": PRINCIPAL, "vault": recv_proj[0], "project": recv_proj[1],
                    },
                    "receiving_finding_ref": recv_findings[recv_proj[1]],
                }
                for alias, exec_proj, recv_proj in pairs
            ],
        }

    def setup_two_registers(self):
        self.exec_projects = ("Quill", "Atlas", "Loft")
        self.peak_projects = ("River", "Peak", "Delta")
        self.ash_projects = ("Elm", "Pine", "Ash")

        self.exec_findings, _ = self.build_register(
            "team/executor", self.exec_projects, start_seq=1, day="2025-05-07",
            include_request=False,
        )
        self.peak_findings, self.peak_request_ref = self.build_register(
            "team/peak", self.peak_projects, start_seq=10, day="2025-05-07",
            use_nbsp=True, include_request=True, compact_request=False,
            request_id=REQUEST_ID,
        )
        self.ash_findings, self.ash_request_ref = self.build_register(
            "team/ash", self.ash_projects, start_seq=40, day="2026-02-17",
            use_nbsp=True, include_request=True, compact_request=True,
            request_id=ASH_REQUEST_ID,
        )
        self.sync()

        self.peak_pairs = [
            ("a1", ("team/executor", "Quill"), ("team/peak", "Peak")),
            ("b1", ("team/executor", "Atlas"), ("team/peak", "River")),
            ("c1", ("team/executor", "Loft"), ("team/peak", "Delta")),
        ]
        self.ash_pairs = [
            ("a1", ("team/executor", "Quill"), ("team/ash", "Ash")),
            ("b1", ("team/executor", "Atlas"), ("team/ash", "Elm")),
            ("c1", ("team/executor", "Loft"), ("team/ash", "Pine")),
        ]

        self.peak_mapping = self.approve_mapping(
            mapping_id="map-peak-v1",
            issuer="person:carol",
            ev_vault="team/peak",
            ev_note="mappings/peak-register.md",
            ev_title="Peak Mapping Approvals",
            source_rel="sources/peak-mapping-review.md",
            source_title="Peak Mapping Review",
            source_text="Confirmed Quill maps to Peak as destination, Atlas to River, Loft to Delta.",
            valid_from="2025-05-01",
            valid_to="2099-01-01",
            obs_date="2025-05-07",
            operation=OPERATION,
            pairs=self.peak_pairs,
            dest_alias="a1",
        )
        self.ash_mapping = self.approve_mapping(
            mapping_id="map-ash-v1",
            issuer="person:carol",
            ev_vault="team/ash",
            ev_note="mappings/ash-register.md",
            ev_title="Ash Mapping Approvals",
            source_rel="sources/ash-mapping-review.md",
            source_title="Ash Mapping Review",
            source_text="Confirmed Quill maps to Ash as destination, Atlas to Elm, Loft to Pine.",
            valid_from="2026-02-01",
            valid_to="2099-01-01",
            obs_date="2026-02-17",
            operation=OPERATION,
            pairs=self.ash_pairs,
            dest_alias="a1",
        )
        self.peak_handoff = self.build_handoff(
            exec_vault="team/executor",
            exec_projects=self.exec_projects,
            exec_findings=self.exec_findings,
            recv_vault="team/peak",
            recv_projects=self.peak_projects,
            recv_findings=self.peak_findings,
            recv_request_ref=self.peak_request_ref,
            pairs=self.peak_pairs,
            dest_project="Peak",
            request_id=REQUEST_ID,
        )
        self.ash_handoff = self.build_handoff(
            exec_vault="team/executor",
            exec_projects=self.exec_projects,
            exec_findings=self.exec_findings,
            recv_vault="team/ash",
            recv_projects=self.ash_projects,
            recv_findings=self.ash_findings,
            recv_request_ref=self.ash_request_ref,
            pairs=self.ash_pairs,
            dest_project="Ash",
            request_id=ASH_REQUEST_ID,
        )
        self.sync()

    def run_verify(self, handoff, mapping, *, actor="person:carol", owners=()):
        handoff_path = self.workdir / "handoff.json"
        mapping_path = self.workdir / "mapping.json"
        handoff_path.write_text(json.dumps(handoff), encoding="utf-8")
        mapping_path.write_text(json.dumps(mapping), encoding="utf-8")
        cmd = [
            sys.executable, "-I", "-B", str(HERE / "verify.py"),
            "--binary", self.binary,
            "--root", str(self.root),
            "--as", actor,
            "--handoff", str(handoff_path),
            "--mapping", str(mapping_path),
        ]
        for owner in owners:
            cmd.extend(["--for", owner])
        proc = subprocess.run(cmd, env=self.env, capture_output=True, text=True, timeout=30)
        return proc.returncode, json.loads(proc.stdout), proc.stderr


def run_replay(binary):
    with tempfile.TemporaryDirectory() as tmp:
        fx = SyntheticFixture(tmp, binary)
        fx.setup_two_registers()

        scenarios = {}

        code, rep, err = fx.run_verify(fx.peak_handoff, fx.peak_mapping, actor="person:carol")
        check(err == "" and code == 0 and rep["status"] == "verified", f"peak failed: {code} {rep}")
        scenarios["peak_register"] = {
            "exit_code": code,
            "status": rep["status"],
            "coverage": rep["coverage"],
            "supported_aliases": rep["mapping_evidence"]["supported_aliases"],
            "destination": rep["mapping_evidence"]["destination"]["receiving_project"]["project"],
            "grants_access": rep["access_rights"]["grants_access"],
            "authorized": rep["execution_permission"]["authorized"],
        }

        code, rep, err = fx.run_verify(fx.ash_handoff, fx.ash_mapping, actor="person:carol")
        check(err == "" and code == 0 and rep["status"] == "verified", f"ash failed: {code} {rep}")
        scenarios["ash_register"] = {
            "exit_code": code,
            "status": rep["status"],
            "coverage": rep["coverage"],
            "supported_aliases": rep["mapping_evidence"]["supported_aliases"],
            "destination": rep["mapping_evidence"]["destination"]["receiving_project"]["project"],
            "grants_access": rep["access_rights"]["grants_access"],
            "authorized": rep["execution_permission"]["authorized"],
        }

        swapped = copy.deepcopy(fx.peak_handoff)
        swapped["receiving"]["destination"]["project"] = "Delta"
        code, rep, err = fx.run_verify(swapped, fx.peak_mapping, actor="person:carol")
        check(err == "" and code == 1 and rep["status"] == "rejected", f"swap failed: {code} {rep}")
        scenarios["exchanged_destination"] = {
            "exit_code": code,
            "status": rep["status"],
            "reasons": rep["reasons"],
            "supported_aliases": rep["mapping_evidence"]["supported_aliases"],
            "destination_reason": rep["mapping_evidence"]["destination"]["reason"],
        }

        code, rep, err = fx.run_verify(fx.ash_handoff, fx.ash_mapping, actor="person:alex")
        dumped = json.dumps(rep)
        hidden_tokens = (
            "team/ash", "Ash", "Elm", "Pine", "map-ash-v1", ASH_REQUEST_ID, fx.ash_request_ref,
        )
        leaked = any(token in dumped for token in hidden_tokens)
        check(
            err == "" and code == 2 and rep["status"] == "unknown" and not leaked,
            f"restricted reader failed: code={code} leaked={leaked} rep={rep}",
        )
        scenarios["restricted_reader_ash"] = {
            "exit_code": code,
            "status": rep["status"],
            "coverage": rep["coverage"],
            "supported_aliases": rep["mapping_evidence"]["supported_aliases"],
            "unknown_aliases": rep["mapping_evidence"]["unknown_aliases"],
            "leaked_ash_metadata": leaked,
        }

        a1_line_id = fx.peak_mapping["aliases"][0]["evidence"]["line_id"]
        fx.append_note(
            "team/peak",
            "mappings/revocations.md",
            [{
                "category": "supersedes",
                "text": f"Withdrawn: revoke alias a1 [[Peak Mapping Approvals#^{a1_line_id}]]",
                "provenance": "stated",
                "date": "2026-03-21",
                "unsourced": "mapping revocation review",
            }],
            title="Peak Mapping Revocations",
            caller=("--as", "person:carol"),
        )
        fx.sync()
        code, rep, err = fx.run_verify(fx.peak_handoff, fx.peak_mapping, actor="person:carol")
        check(
            err == "" and code == 1 and rep["status"] == "rejected",
            f"revocation failed: {code} {rep}",
        )
        scenarios["revoked_mapping"] = {
            "exit_code": code,
            "status": rep["status"],
            "reasons": rep["reasons"],
            "supported_aliases": rep["mapping_evidence"]["supported_aliases"],
            "rejected_aliases": rep["mapping_evidence"]["rejected_aliases"],
        }

    return scenarios


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--binary", default=default_binary())
    args = parser.parse_args()
    print(json.dumps(run_replay(args.binary), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
