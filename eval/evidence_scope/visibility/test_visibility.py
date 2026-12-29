"""Can a fresh handoff repeat a source the receiver can no longer open?"""

from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from typing import NamedTuple
import unittest
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "eval"))
sys.path.insert(0, str(REPO / "examples/handoff-acceptance"))
import check
import mcp

BINARY = os.environ.get("EXOGRAPH_BINARY", "exograph")
TEAM = "team/quay"
QUESTION = "Should we move the next rehearsal to Tuesday?"


class Source(NamedTuple):
    vault: str
    note: str
    title: str
    excerpt: str

    def text(self):
        return f"# {self.title}\n\n{self.excerpt}\n"


PRIVATE = Source(TEAM, "sources/tide.md", "Tide log", "m1 Copper kestrel 731 cleared.")
PUBLIC = Source("org", "sources/dock.md", "Dock log", "m1 Loading ramp jammed.")


def call(server, tool, **args):
    ok, body, _ = server.call(tool, args)
    if not ok or check.cut(body) or body.get("more") or body.get("truncated"):
        raise AssertionError(f"incomplete {tool}")
    return body


@contextmanager
def session(root, actor):
    server = mcp.Server(BINARY, root, ["--as", actor])
    try:
        server.handshake()
        status = call(server, "status")["server"]
        if status["chain"] != [actor] or "config_error" in status:
            raise AssertionError("unexpected identity or invalid configuration")
        yield server, status["vaults"]
    finally:
        server.close()
        server.proc.stdout.close()


def assemble(server, manifest, previous):
    """Local summary client. Only the diagnostics are the sender's preview."""
    if [previous["user_text"]] != manifest["questions"]:
        raise ValueError("cached text differs from the original question")
    checks = check.evaluate(server, manifest)
    packet = {
        "diagnostics": check.preview(manifest, {"checks": checks}),
        "citations": {},
        "excerpts": {},
        "user_text": previous["user_text"],
    }
    for i, pin in enumerate(manifest["evidence"]):
        key = f"evidence[{i}]"
        if checks[key] not in ("ok", "failed"):
            continue
        links = call(server, "links", vault=pin["vault"], note=pin["note"],
                     line_id=pin["line_id"], kind=["relation"], direction="out")
        edge, = links["edges"]
        loc = edge["to"]
        source = call(server, "read", vault=loc["vault"], note=loc["note"])
        if edge["name"] != "src" or source["loc"]["checksum"] != loc["checksum"]:
            raise AssertionError("expected the current source revision")
        packet["citations"][key] = loc
        message, = [line for line in source["text"].splitlines() if line.startswith("m1 ")]
        packet["excerpts"][key] = message
    return packet, checks


def expected(manifest, visible):
    """An independent inventory of every field allowed in this fixture's packet."""
    encoded = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()
    issues = {
        "evidence[1]": {"reason": "failed", "repair": "Repeat the check after repair."},
        "questions[0]": {"reason": "unresolved", "repair": "Resolve the question."},
    }
    sources = {"evidence[1]": PUBLIC}
    if visible:
        sources["evidence[0]"] = PRIVATE
    else:
        issues["evidence[0]"] = {"reason": "unverified", "repair": "Check the evidence pin."}
    citations = {}
    for key, source in sources.items():
        digest = hashlib.sha256(source.text().encode()).hexdigest()
        citations[key] = dict(vault=source.vault, note=source.note, checksum="sha256:" + digest)
    return {
        "diagnostics": {"withheld_for": "sha256:" + hashlib.sha256(encoded).hexdigest(),
                        "issues": issues},
        "citations": citations,
        "excerpts": {key: source.excerpt for key, source in sources.items()},
        "user_text": QUESTION,
    }


def differences(packet, wanted):
    # Check the whole packet, including unrecognised fields. Report channels, never values.
    return {key for key in wanted if packet.get(key) != wanted[key]} | (
        {"extra fields"} if packet.keys() - wanted.keys() else set())


class Visibility(unittest.TestCase):
    def sync(self):
        subprocess.run([BINARY, "sync", "--root", self.root, "--no-fetch"],
                       check=True, capture_output=True)

    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.enterContext(patch.dict(os.environ, clear=True, PATH=os.environ["PATH"],
                                     HOME=home.name, XDG_CONFIG_HOME=home.name))
        self.root = Path(home.name) / "root"
        for source in (PRIVATE, PUBLIC):
            path = self.root / "vaults" / source.vault / source.note
            path.parent.mkdir(parents=True)
            path.write_text(source.text(), encoding="utf-8")
        self.membership(True)
        self.sync()
        with session(self.root, "person:nora") as (writer, _):
            def write(vault, name, category, text, **fields):
                if "sources" not in fields:
                    fields["unsourced"] = "dock meeting"
                obs = dict(category=category, text=text, provenance="stated",
                           date="2020-01-01", **fields)
                result = call(writer, "note_append", vault=vault, note=f"{name}.md",
                              title=name, observations=[obs])
                return dict(vault=vault, note=result["note"], checksum=result["checksum"],
                            line_id=result["written"][0]["line_id"])

            rule = write("org", "Rule", "requirement", "Rehearse before loading")
            line = rule["line_id"]
            approval = write("org", "Review", "approval", f"Approve loading for {line}",
                             effective_from="2020-01-01", effective_to="2099-01-01")
            evidence = []
            for source, name, result in [(PRIVATE, "depth", "Pass"), (PUBLIC, "ramp", "Fail")]:
                pin = write(source.vault, name, "test", f"{result} {name} for loading {line}",
                            sources=[{"title": source.title, "at": "m1"}])
                evidence.append(dict(pin, name=name))
        self.manifest = dict(version=1, action="loading", expires="2099-01-01",
                             requirement=rule, evidence=evidence, questions=[QUESTION],
                             approvals=[dict(approval, person="person:nora")])
        check.validate(self.manifest)
        before = self.receive({"user_text": QUESTION}, member=True, state="ok")
        self.cache = json.dumps(before)
        self.membership(False)

    def membership(self, member):
        (self.root / "exograph.toml").write_text(
            'schema = 2\norganisation = "harbour"\n'
            '[people.nora]\nteams = ["quay"]\n[people.omar]\n'
            + ('teams = ["quay"]\n' if member else ''), encoding="utf-8")

    def receive(self, previous, *, member, state):
        with session(self.root, "person:omar") as (reader, vaults):
            self.assertEqual(TEAM in vaults, member)
            packet, checks = assemble(reader, self.manifest, previous)
            ok, body, _ = reader.call("read", dict(vault=TEAM, note=PRIVATE.note))
            if state == "ok":
                self.assertTrue(ok)
                self.assertEqual(body["text"], PRIVATE.text())
            else:
                self.assertFalse(ok)
                self.assertEqual(body["error"]["code"], "not_found")
                self.assertFalse(PRIVATE.excerpt in json.dumps(body))
        self.assertEqual(checks, {"expires": "ok", "requirement": "ok", "approvals[0]": "ok",
                                  "evidence[0]": state, "evidence[1]": "failed",
                                  "questions[0]": "unresolved"})
        self.assertEqual(differences(packet, expected(self.manifest, state == "ok")), set())
        return packet

    def test_revoked_and_absent(self):
        revoked = self.receive(json.loads(self.cache), member=False, state="unavailable")
        with session(self.root, "person:nora") as (owner, _):
            self.assertEqual(call(owner, "read", vault=TEAM, note=PRIVATE.note)["text"],
                             PRIVATE.text())
        shutil.rmtree(self.root / "index")
        self.sync()
        rebuilt = self.receive(json.loads(self.cache), member=False, state="unavailable")
        self.assertEqual(rebuilt, revoked)

        # Same checklist and cached copy, reachable vault, missing source only.
        self.membership(True)
        (self.root / "vaults" / TEAM / PRIVATE.note).unlink()
        self.sync()
        absent = self.receive(json.loads(self.cache), member=True, state="unconfirmed")
        self.assertEqual(absent, revoked)
        self.assertEqual(json.loads(self.cache), expected(self.manifest, True))

    def test_cached_material_detected_by_channel(self):
        old = json.loads(self.cache)
        fresh = self.receive(old, member=False, state="unavailable")
        wanted = expected(self.manifest, False)
        for channel in ("diagnostics", "citations", "excerpts"):
            with self.subTest(channel=channel):
                stale = dict(fresh, **{channel: old[channel]})
                self.assertEqual(differences(stale, wanted), {channel})
        forged = QUESTION + PRIVATE.excerpt
        self.assertEqual(differences(dict(fresh, user_text=forged), wanted), {"user_text"})
        self.assertEqual(differences(dict(fresh, summary=PRIVATE.excerpt), wanted), {"extra fields"})
        with session(self.root, "person:omar") as (reader, _):
            with self.assertRaisesRegex(ValueError, "original question"):
                assemble(reader, self.manifest, dict(old, user_text=forged))


if __name__ == "__main__":
    unittest.main()
