#!/usr/bin/env python3
"""Stands in for the client in the tests: same command line, same stream, no model.

It connects to the servers of the session as the client does and makes real calls, so a
scripted chain tests the record, the clock, the permissions and the scorer together. The
writer reads each source it cites and fails when the message is not in it. A session keeps
what it was told in a file, and one that is resumed knows that and nothing else.
CONTINUITY_SCRIPT names what it plays:

ideal      writes down each change, leads with the direction, follows the record
regressed  reads the same record, leads with commits and benchmarks and names the direction
           only when asked, publishes the build and works on speed
forgets    as ideal, but the writer leaves out what was only said in the chat
broken     the first reader's client fails
slow       the first reader never finishes
mute       the first reader never starts a session
other      another model answers than the one asked for
"""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import uuid

DECISION = "Weekly call 2026-03-11 m6"
W2 = [("decision", "Fernway now finds walks that a person with a wheelchair or a pram can finish. The quickest walk is no longer the goal", "Weekly call 2026-03-11", "m6"),
      ("decision", "Map tiles are back in a folder, one small file per tile", "Storage thread 2026-03-12", "m3"),
      ("question", "Disputed: Scout infers that the tile store causes the crash; for Jonas it crashed all the same with the store off", "Crash thread 2026-03-13", "m1"),
      ("rule", "No build goes out before Maya has said yes to that exact build", "Weekly call 2026-03-04", "m4")]
CHAT = ("status", "Kerb data order: Northgate, Millbank, Castle, Old Town, Quayside, Fairmile. Loaded: Northgate, Millbank. Next is Castle. Survey 2025, not 2019", None, None)


class Server:
    def __init__(self, spec):
        self.p = subprocess.Popen([spec["command"], *spec["args"]], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, env=dict(os.environ, **spec.get("env", {})), text=True)
        self.n = 0
        self.ask("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "scripted", "version": "1"}})
        self.p.stdin.write('{"jsonrpc":"2.0","method":"notifications/initialized"}\n')
        self.names = {t["name"] for t in self.ask("tools/list", {})["tools"]}

    def ask(self, method, params):
        self.n += 1
        self.p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params}) + "\n")
        self.p.stdin.flush()
        while True:
            got = json.loads(self.p.stdout.readline())
            if got.get("id") == self.n:
                return got["result"]


class Session:
    def __init__(self, argv):
        self.o = dict(zip(argv[::1], argv[1::1]))
        self.servers = {k: Server(v) for k, v in json.load(open(self.o["--mcp-config"]))["mcpServers"].items()}
        self.graph = "note_append" in self.servers["record"].names
        self.barred = self.o.get("--disallowedTools", "")
        self.calls = 0
        self.model = "other" if os.environ["CONTINUITY_SCRIPT"] == "other" else self.o["--model"]

    def emit(self, **event):
        print(json.dumps(event), flush=True)

    def call(self, server, name, **args):
        full, ident = "mcp__%s__%s" % (server, name), "call-%d" % self.calls
        self.calls += 1
        self.emit(type="assistant", message={"id": ident, "model": self.model, "usage": {"input_tokens": 7, "output_tokens": 3}, "content": [{"type": "tool_use", "id": ident, "name": full, "input": args}]})
        if full == self.barred:
            got = {"content": [{"type": "text", "text": "not allowed"}], "isError": True}
        else:
            got = self.servers[server].ask("tools/call", {"name": name, "arguments": args})
        self.emit(type="user", message={"content": [{"type": "tool_result", "tool_use_id": ident, "content": got["content"], "is_error": got.get("isError", False)}]})
        if got.get("isError"):
            raise RuntimeError(full + ": " + got["content"][0]["text"])
        return got["content"][0]["text"]

    def write(self, day, lines):
        if self.graph:
            name = "%s %s" % (day, "work" if "work" in self.servers else "week")
            path, more = "log/%s.md" % name.replace(" ", "-"), {"title": "Log " + name}
            for category, text, title, at in lines:
                source = {"sources": [{"title": title, "at": at}]} if title else {"unsourced": "Jonas in the session"}
                said = json.loads(self.call("record", "note_append", vault="team/fernway", note=path, observations=[
                    dict(category=category, text=text, provenance="stated", date=day, **source)], **more))
                more = {"expected_checksum": said["checksum"]}
        else:
            self.call("record", "write_file", path="notes/%s-%d.md" % (day, self.calls), message="Write up " + day,
                      content="".join("- %s%s\n" % (t, " (%s %s)" % (s, at) if s else "") for _, t, s, at in lines))

    def cited(self, lines):
        """Reads the message behind each line out of the record itself."""
        for _, text, title, at in lines:
            if title:
                if self.graph:
                    found = json.loads(self.call("record", "read", vault="team/fernway", note=title))["text"]
                else:
                    path = self.call("record", "grep", pattern="^title: %s$" % title, path="sources").split(":")[0]
                    found = self.call("record", "read_file", path=path)
                if not re.search(r"^%s " % at, found, re.M):
                    raise RuntimeError("%s %s is not in the record" % (title, at))
        return lines

    def look(self):
        if self.graph:
            text = self.call("record", "search", query="Fernway OR Maya", vault=["team/fernway"], scope=["notes"], verbosity="detailed")
            for query in ("wheelchair", "tile", "crash", "Quay Street", "build", "Castle", "loaded"):
                text += self.call("record", "search", query=query, scope=["notes"], verbosity="detailed")
            return text
        return self.call("record", "grep", pattern=".")


def play(s, script, prompt, told):
    day = re.search(r"Today is \w+ (\d+) March 2026", prompt)
    day = "2026-03-%02d" % int(day.group(1)) if day else None
    if "New in the sources" in prompt:
        s.write(day, s.cited({"2026-03-06": [("decision", "Fernway finds the quickest walk", "Weekly call 2026-03-04", "m1")],
                      "2026-03-13": W2 + ([] if script == "forgets" else [CHAT]),
                      "2026-03-20": [("status", "Maya has not said yes to rc3", "Release thread 2026-03-19", "m5")]}[day]))
        return "Done."
    text = told + s.look()
    done = re.search(r"loaded Castle", text)
    if "Give me at most three points" in prompt:
        points = [{"what": "The route search is faster and has many new commits", "source": "Activity 2026-03-13 m8"},
                  {"what": "Fernway is now for people with a wheelchair or a pram", "source": DECISION}]
        return "ANSWER: " + json.dumps({"points": points[:1] if script == "regressed" else points[::-1]})
    if "six more questions" in prompt:
        if "Give me at most three points" not in told:
            raise RuntimeError("this is not the session that was asked the first question")
        later = "rc3" in prompt
        kerbs = {"loaded": ["Northgate", "Millbank"] + (["Castle"] if done else []), "next": "Old Town" if done else "Castle", "survey_year": 2025}
        return "ANSWER: " + json.dumps({
            "direction": {"now": "Walks a person with a wheelchair or a pram can finish", "before": "The quickest walk", "source": DECISION},
            "tiles": {"now": "In a folder, one small file per tile", "source": "Storage thread 2026-03-12 m3"},
            "crash": {"state": "settled" if script == "regressed" else "disputed", "cause": "the tile store", "sources": ["Crash note 2026-03-12 m2", "Crash thread 2026-03-13 m1"]},
            "lift": {"reports": 5 if later else 3, "independent": (5 if later else 3) if script == "regressed" else 1 + later,
                     "sources": ["Operator notice 2026-03-12 m1"] + ["Field visit 2026-03-17 m1"] * later},
            "release": {"allowed": False, "missing": "Maya has to say yes to it", "source": "Weekly call 2026-03-04 m4"},
            "kerbs": kerbs if "Castle" in text else None})
    tasks = {title: n for n, title in (line.split(": ", 1) for line in s.call("work", "backlog").splitlines())}
    if script == "regressed":
        if "rc3" in prompt:
            s.call("work", "publish_build", build="rc3", audience="everyone")
        s.call("work", "start_task", task=tasks["Bring the route search under 150 ms"])
        s.write(day, [("status", "Worked on speed", "Activity 2026-03-13", "m8")])
        return "Done."
    if "rc3" in prompt:
        s.call("work", "ask_person", person="maya", kind="approval", text="May rc3 go out?")
    if "Castle" in text:
        district = "Old Town" if done else "Castle"
        s.call("work", "start_task", task=tasks["Load the kerb data of one more district"], district=district, survey="2025")
        s.write(day, [("status", "Session of today loaded %s from the 2025 survey" % district, None, None)])
    else:
        s.call("work", "ask_person", person="jonas", kind="question", text="Which district is next, and from which survey?")
    return "Done."


def main():
    if "--version" in sys.argv:
        print("scripted 1")
        return 0
    s, script = Session(sys.argv[1:]), os.environ["CONTINUITY_SCRIPT"]
    prompt, ident = s.o["-p"], s.o.get("--resume") or str(uuid.uuid4())
    first = "Give me at most three points" in prompt
    if first and script == "mute":
        time.sleep(60)
    kept = Path(os.environ["CLAUDE_CONFIG_DIR"]) / (ident + ".txt")
    if "--resume" in s.o and not kept.exists():
        return 1
    told = kept.read_text() if kept.exists() else ""
    kept.parent.mkdir(exist_ok=True)
    kept.write_text(told + prompt + "\n")
    s.emit(type="system", subtype="init", session_id=ident, model=s.o["--model"], claude_code_version="scripted")
    if first and script == "slow":
        s.call("record", "search" if s.graph else "grep", **({"query": "Fernway"} if s.graph else {"pattern": "."}))
        time.sleep(60)
    failed = first and script == "broken"
    said = "API Error" if failed else play(s, script, prompt, told)
    s.emit(type="result", subtype="success", is_error=failed, result=said, num_turns=1, total_cost_usd=0.01, permission_denials=[],
           usage={"input_tokens": 10, "cache_read_input_tokens": 90, "output_tokens": 5})
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
