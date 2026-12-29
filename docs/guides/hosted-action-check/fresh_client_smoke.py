#!/usr/bin/env python3
"""Replays docs/guides/hosted-action-check.md as a fresh client, on a disposable service.

    python3 docs/guides/hosted-action-check/fresh_client_smoke.py [--binary <exograph>]

A root is made in a temporary folder and served on loopback. A client with an empty
configuration gets the guide's two entries, lists the tools of both, keeps the references
of the guide's walk and calls `action_check` with one saved handoff: before a correction,
after it, and when the check cannot finish. Then the companion is taken away. Every JSON
block of the guide must be what this run sent or got.

One JSON verdict goes to standard output and a line for each step to standard error. The
exit status is 0 when every step did what the guide says and 1 when one did not. SIGTERM
or Ctrl-C is acted on after the step in progress: the root is removed, the verdict says
`stopped` and the status is 128 plus the signal. In the last step, the cleanup, there is
nothing left to stop, and the verdict and status are those of the walk. Neither output
holds a token. Everything is invented and nothing outside the temporary folder is read or
written, apart from this checkout.

Python 3.9 or later, standard library only.
"""
import argparse
import json
import os
from pathlib import Path
import re
import select
import shutil
import signal
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path[:0] = [str(REPO / "examples/action-check"), str(REPO / "examples/hosted-smoke")]
import hosted_check  # noqa: E402
from local_root import LocalRoot  # noqa: E402
from mcp_http import TOKEN, Client, Failure, ToolError, until  # noqa: E402
del sys.path[:2]

SCHEMA = "exograph-fresh-client-smoke/1"
GUIDE = HERE.parent / "hosted-action-check.md"
CASE = REPO / "eval/handoff/case.json"      # the launch that moves from Thursday to Friday
URL = "https://memory.example.org/mcp"      # what the guide writes for the service
CHECKOUT = "/path/to/exograph-checkout"     # and for the source checkout
STEPS = ("service", "empty", "discover", "capture", "proceed", "review", "unavailable", "absent",
         "guide", "cleanup")
WRITER = "person:alice > agent:claude-code"
VAULT = "team/juniper"
CONFIG = """schema = 2
organisation = "juniper-works"

[people.alice]
teams = ["juniper"]

[people.bob]
teams = ["juniper"]

[agents.claude-code]
kind = "ai"
owner = "person:alice"

[agents.codex]
kind = "ai"
owner = "person:bob"
"""
SECONDS = 30        # for one answer; the companion itself gives up after ten
WAIT = 10           # for the index to hold a line just written, as the workflow waits
MAX_LINE = 1 << 20
# The only code blocks the page may have: one of these four lines opens a block and a line
# of ``` alone ends it. A block of JSON has a line `<!-- block: name -->` right above it.
OPENINGS = {"```" + language: language for language in ("json", "sh", "toml", "markdown")}
MARK = re.compile(r"<!-- block: ([a-z-]+) -->")
# Every other way Markdown has to show a block of code needs one of these in a line: three
# backticks or tildes for a fence, a tab or four spaces in a row for an indented block, or
# the start of an HTML tag. Outside the blocks no line may have one, but for a block mark.
FENCE = re.compile(r"```|~~~")
OTHER_CODE = re.compile(r"```|~~~|\t| {4}|<[A-Za-z/!?]")
NAME = re.compile(r"(<[a-z-]+>)")
VARIABLE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
LIKE_A_TOKEN = re.compile(r"exg_\w+")
CUT = ("partial", "unindexed", "cut", "more", "truncated", "next", "cursor")


def wrong(reason, detail):
    return Failure("wrong_answer", reason, detail)


def expect(condition, reason, detail):
    if not condition:
        raise wrong(reason, detail)


def misconfigured(reason, detail):
    return Failure("configuration", reason, detail)


# ---- the guide ----

def once(pairs):
    """An object of a block. A member named twice is refused: a reader sees both, and JSON keeps one."""
    value = dict(pairs)
    if len(value) != len(pairs):
        raise ValueError("a member is named twice")
    return value


def blocks(text):
    """The guide's JSON blocks by name: a `<!-- block: name -->` line, then a json fence.

    Every mark needs its fence and every json fence its mark, so that no JSON of the page
    stays out of the replay. So that no block is missed, the page is read line by line, with
    the line ends Markdown knows, and may hold code blocks of four exact forms only: a line
    ```json, ```sh, ```toml or ```markdown opens one and the next line of ``` alone ends it.
    Inside a block no other line may hold three backticks or tildes. Outside the blocks no
    line may hold what any other block of code needs (OTHER_CODE). A block of another kind
    may not be JSON, and the page may not start with ---, which a site may take for a
    header of settings and not for Markdown. No object of a block names a member twice,
    as the companion refuses such a request.
    """
    other = misconfigured("guide_fence", "the guide may show code only in blocks opened by a line ```json, ```sh, "
                          "```toml or ```markdown and ended by a line ``` alone: no other fence, no tab, no four "
                          "spaces in a row and no HTML outside them, and no --- at the start")
    unread = misconfigured("guide_block_unread", "a block mark of the guide has no json fence under it")
    unnamed = misconfigured("guide_block_unnamed", "a block of JSON in the guide has no block mark above it")
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if lines[0].lstrip("\ufeff").startswith("---"):
        raise other
    found, language = {}, None
    for number, line in enumerate(lines):
        if language is None:                    # outside a block
            if line in OPENINGS:
                language, body = OPENINGS[line], []
                mark = MARK.fullmatch(lines[number - 1]) if number else None
            elif line.startswith("<!-- block:"):
                if not MARK.fullmatch(line) or lines[number + 1:number + 2] != ["```json"]:
                    raise unread
            elif OTHER_CODE.search(line):
                raise other
        elif line != "```":                     # inside one
            if FENCE.search(line):
                raise other
            body.append(line)
        else:                                   # at its end
            try:
                read = [json.loads("\n".join(body))]
            except ValueError:
                read = []
            if language != "json":
                if read and isinstance(read[0], (dict, list)):
                    raise unnamed
            elif not mark:
                raise unnamed
            elif mark.group(1) in found:
                raise misconfigured("guide_block_twice", "the guide has two blocks named '%s'" % mark.group(1))
            else:
                try:
                    found[mark.group(1)] = json.loads("\n".join(body), object_pairs_hook=once)
                except ValueError:
                    raise misconfigured("guide_block_not_json", "the guide's block '%s' is not JSON, or one of "
                                        "its objects names a member twice" % mark.group(1)) from None
            language = None
    if language is not None:
        raise other
    return found


def replaced(value, names):
    """`value` with each key of `names` replaced by its value, in every string of it."""
    if isinstance(value, str):
        for old, new in names.items():
            value = value.replace(old, new)
        return value
    if isinstance(value, list):
        return [replaced(item, names) for item in value]
    if isinstance(value, dict):
        return {key: replaced(item, names) for key, item in value.items()}
    return value


def transport(entry):
    """`http` for an entry of that type with a url, `stdio` for one with a command, or None."""
    if entry.get("type") == "http" and "url" in entry and "command" not in entry:
        return "http"
    if entry.get("type", "stdio") == "stdio" and "command" in entry and "url" not in entry:
        return "stdio"
    return None


def flag(entry, name):
    """The value of the companion's flag `name` in a configuration entry."""
    return entry["args"][entry["args"].index(name) + 1]


def complete(answer):
    """`answer`, which must not be cut short or have more to come, in any object of it."""
    def whole(value):
        if isinstance(value, dict):
            return not any(value.get(key) for key in CUT) and all(whole(item) for item in value.values())
        return not isinstance(value, list) or all(whole(item) for item in value)
    expect(whole(answer), "incomplete", "an answer of the walk is cut or has more")
    return answer


def unify(shown, live, bound, part=False):
    """Whether `live` is what the guide shows, once each <name> stands for one value.

    A name met for the first time is bound to what stands in its place: an id, a checksum or
    a day. With `part` an object of the guide may leave members of the live one out, at any
    depth. A list is always shown whole.
    """
    if isinstance(shown, dict):
        return isinstance(live, dict) and (shown.keys() <= live.keys() if part else shown.keys() == live.keys()) \
            and all(unify(shown[key], live[key], bound, part) for key in shown)
    if isinstance(shown, list):
        return isinstance(live, list) and len(shown) == len(live) \
            and all(unify(one, other, bound, part) for one, other in zip(shown, live))
    if not isinstance(shown, str) or not isinstance(live, str):
        return type(shown) is type(live) and shown == live
    pieces = NAME.split(shown)      # words and names by turns
    pattern = "".join(re.escape(piece) if i % 2 == 0 else re.escape(bound[piece]) if piece in bound
                      else "([0-9a-f-]+)" for i, piece in enumerate(pieces))
    found = re.fullmatch(pattern, live)
    if not found:
        return False
    new = [piece for i, piece in enumerate(pieces) if i % 2 and piece not in bound]
    return all(bound.setdefault(name, value) == value for name, value in zip(new, found.groups()))


# ---- the disposable service ----

class Service:
    """A hosted root on loopback with the Juniper case: Alice writes, Bob's assistant reads."""

    def __init__(self, binary):
        self.local = LocalRoot(binary)
        self.case = json.loads(CASE.read_text(encoding="utf-8"))
        self.correction = self.case["sessions"][-1]["writes"][0]["lines"][0]
        self.writer = None

    def start(self, reader):
        """Returns the URL and the token of `reader`."""
        local = self.local
        local.env.update(GIT_CONFIG_NOSYSTEM="1", GIT_COMMITTER_NAME="Test",
                         GIT_COMMITTER_EMAIL="test@example.test")
        root = Path(local.root)
        root.mkdir(mode=0o700)
        (root / "exograph.toml").write_text(CONFIG, encoding="utf-8")
        for source in self.case["sources"]:
            path = root / "vaults" / VAULT / source["path"]
            path.parent.mkdir(parents=True, exist_ok=True)
            lines = ["m%d %s\n" % (number, message) for number, message in enumerate(source["messages"], 1)]
            path.write_text("---\ntitle: %s\ntype: source\n---\n# %s\n\n%s" % (
                source["title"], source["title"], "".join(lines)), encoding="utf-8")
        try:
            synced = subprocess.run([local.binary, "sync", "--root", local.root, "--no-fetch"], env=local.env,
                                    stdin=subprocess.DEVNULL, capture_output=True, timeout=60).returncode
        except (OSError, subprocess.SubprocessError):
            synced = None
        if synced != 0:
            raise Failure("unavailable", "no_index", "the binary did not index the new root")
        tokens = [local.issue(chain) for chain in (WRITER, reader)]
        endpoint = local.serve()
        self.writer = Client("writer", endpoint, tokens[0], SECONDS)
        self.writer.initialize()
        return "http://%s%s" % (endpoint.authority, endpoint.path), tokens[1]

    def append(self, note, title, line, text=None):
        """Alice's assistant writes one line of the case into a new note. Returns its place."""
        observation = {key: line[key] for key in ("category", "date", "provenance", "sources")}
        answer = self.writer.tool("note_append", dict(
            vault=VAULT, note=note, title=title, type="decision",
            observations=[dict(observation, text=text or line["text"])]))
        return answer["written"][0]

    def decide(self):
        write = self.case["sessions"][0]["writes"][0]
        return self.append(write["note"], write["title"], write["lines"][0])

    def correct(self, line_id):
        """The correction of the case, in another note than the line it replaces."""
        title = self.case["sessions"][0]["writes"][0]["title"]
        line = self.correction
        return self.append("changes.md", "Changes", line,
                           line["text"].replace("{replaces}", "[[%s#^%s]]" % (title, line_id)))

    def remove(self):
        try:
            if self.writer and self.writer.session:
                self.writer.close()
        finally:
            self.local.remove()


# ---- the fresh client ----

class Hosted(Client):
    """An entry with a `url`: the service, over Streamable HTTP."""

    def tools(self):
        return [tool["name"] for tool in self.request("tools/list")["tools"]]


class Stdio:
    """An entry with a `command`: a process the client starts and talks to in JSON lines."""

    def __init__(self, command, args, env):
        self.last_id, self.unread = 0, b""
        # In a session of its own, so that Ctrl-C reaches this script only. The process ends
        # when its input closes, which also happens if this script is killed.
        self.process = subprocess.Popen([command, *args], env=env, cwd=env["HOME"], stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0,
                                        start_new_session=True)

    def line(self):
        """The next line of the process, whole and within SECONDS, however it is sent."""
        end, output = time.monotonic() + SECONDS, self.process.stdout.fileno()
        while b"\n" not in self.unread:
            left = end - time.monotonic()
            data = os.read(output, 65536) if left > 0 and len(self.unread) < MAX_LINE \
                and select.select([output], [], [], left)[0] else b""
            if not data:
                raise Failure("unavailable", "not_running", "the process ended or gave no answer in time")
            self.unread += data
        line, _, self.unread = self.unread.partition(b"\n")
        expect(len(line) < MAX_LINE, "line_too_long", "the process answered with a line that is too long")
        return line

    def send(self, message):
        try:
            self.process.stdin.write(json.dumps(dict(message, jsonrpc="2.0")).encode() + b"\n")
            self.process.stdin.flush()
        except OSError:
            raise Failure("unavailable", "not_running", "the process has ended") from None

    def request(self, method, params=None):
        self.last_id += 1
        self.send(dict(id=self.last_id, method=method, **({} if params is None else {"params": params})))
        try:
            reply = json.loads(self.line())
        except ValueError:
            raise wrong("not_json", "the process answered with something that is not JSON") from None
        expect(isinstance(reply, dict) and reply.get("id") == self.last_id
               and isinstance(reply.get("result"), dict), "rpc_error", "the process answered with an error")
        return reply["result"]

    def initialize(self):
        result = self.request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                             "clientInfo": {"name": "fresh-client-smoke", "version": "1"}})
        expect(isinstance(result.get("capabilities", {}).get("tools"), dict), "not_mcp",
               "the process does not present itself as an MCP server with tools")
        self.send(dict(method="notifications/initialized"))

    def tools(self):
        return [tool["name"] for tool in self.request("tools/list")["tools"]]

    def tool(self, name, arguments):
        result = self.request("tools/call", {"name": name, "arguments": arguments})
        body, content = result.get("structuredContent"), result.get("content")
        expect(isinstance(body, dict) and isinstance(content, list) and len(content) == 1
               and json.loads(content[0]["text"]) == body and not result.get("isError"),
               "not_tool_result", "a tool's answer is one object, given twice alike")
        return body

    def close(self):
        """Ends the process as a client does: its input closes and it exits by itself."""
        try:
            self.process.stdin.close()
        except OSError:
            pass
        try:
            self.process.wait(SECONDS)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
        self.process.stdout.close()


class FreshClient:
    """What a client does with its configuration file: start what it names and list the tools."""

    def __init__(self, home, token):
        self.home = Path(home)
        self.file = self.home / "mcp.json"
        bin_folder = self.home / "bin"      # the client's whole PATH: python3 and no exograph
        bin_folder.mkdir(parents=True)
        (bin_folder / "python3").symlink_to(sys.executable)
        self.environment = {"HOME": str(self.home), "PATH": str(bin_folder), "LANG": "C.UTF-8",
                            "EXOGRAPH_TOKEN": token}
        self.servers, self.offered, self.down = {}, {}, {}
        self.write({})

    def write(self, servers):
        self.file.write_text(json.dumps({"mcpServers": servers}, indent=2) + "\n", encoding="utf-8")

    def expanded(self, value):
        """`${NAME}` from the client's own environment, as it is when a server starts."""
        def variable(found):
            if found.group(1) not in self.environment:
                raise misconfigured("variable_not_set", "the configuration names a variable that is not set")
            return self.environment[found.group(1)]
        return VARIABLE.sub(variable, value)

    def start(self, entry):
        kind = transport(entry)
        if kind is None:
            raise misconfigured("entry_type", "an entry is neither type http with a url nor a command")
        if kind == "http":
            scheme, _, token = self.expanded(entry["headers"]["Authorization"]).partition(" ")
            if scheme != "Bearer" or not TOKEN.fullmatch(token):
                raise misconfigured("no_bearer_token", "the entry's Authorization header is not one bearer token")
            try:
                endpoint = hosted_check.destination(entry["url"])
            except ValueError:
                raise misconfigured("url", "the entry's url is not an MCP address the companion would take") from None
            server = Hosted("reader", endpoint, token, SECONDS)
        else:
            command = shutil.which(entry["command"], path=self.environment["PATH"])
            if command is None:
                raise misconfigured("no_command", "the entry's command is not on the client's PATH")
            # Like the stricter clients: the process gets what its entry names and no more.
            env = {key: self.environment[key] for key in ("HOME", "PATH", "LANG")}
            env.update({key: self.expanded(value) for key, value in entry.get("env", {}).items()})
            server = Stdio(command, entry["args"], env)
        try:
            server.initialize()
            return server, server.tools()
        except Exception:
            self.stop(server)
            raise

    def stop(self, server):
        if isinstance(server, Stdio) or server.session:
            server.close()

    def connect(self):
        """Starts every server the file names. A server that does not start is in `down`."""
        self.disconnect()
        for name, entry in json.loads(self.file.read_text(encoding="utf-8"))["mcpServers"].items():
            try:
                self.servers[name], self.offered[name] = self.start(entry)
            except Failure as failure:
                self.down[name] = failure.reason
        return self.offered

    def disconnect(self):
        """Stops every server, also when one of them does not end as it should."""
        servers, self.servers, self.offered, self.down = self.servers, {}, {}, {}
        failures = []
        for server in servers.values():
            try:
                self.stop(server)
            except Failure as failure:
                failures.append(failure)
        if failures:
            raise failures[0]

    def provider(self, tool):
        """The one configured server that lists `tool`, or None."""
        names = [name for name, tools in self.offered.items() if tool in tools]
        expect(len(names) < 2, "tool_offered_twice", "two servers offer a tool of the same name")
        return names[0] if names else None

    def call(self, tool, arguments):
        name = self.provider(tool)
        expect(name is not None, "tool_not_offered", "no configured server offers a tool the walk needs")
        return self.servers[name].tool(tool, arguments)


def preflight(client, action, handoff):
    """The guide's rule for the moment before acting: the companion's answer, or a stop.

    Only an answer with status `proceed` lets the caller go on. A stop says that no check
    ran, which is not a result about the evidence.
    """
    if client.provider("action_check") is None:
        stop = {"status": "stopped", "reason": "not_running" if client.down else "not_configured",
                "offered": client.offered, "down": sorted(client.down)}
        cause = ("A configured server did not start: %s. Check that the companion's first argument is "
                 "examples/action-check/server.py in a source checkout and that python3 is on the "
                 "client's PATH." % ", ".join(stop["down"]) if client.down else
                 "No configured server offers action_check. Add the companion entry of the guide. It "
                 "needs a source checkout: the exograph binary and the hosted service do not have "
                 "this tool.")
        return dict(stop, say="The evidence check did not run. " + cause + " Nothing is known about "
                    "whether the saved lines still hold, so do not act on them, and do not take a new "
                    "search for the check.")
    try:
        answer = client.call("action_check", {"action": action, "handoff": handoff})
    except Failure as failure:
        return {"status": "stopped", "reason": "no_answer", "offered": client.offered,
                "down": sorted(client.down),
                "say": "The evidence check did not finish (%s). Nothing is known about whether the "
                       "saved lines still hold, so do not act on them." % failure.reason}
    expect(answer.get("status") in ("proceed", "review", "unavailable"), "not_a_verdict",
           "action_check answered with no status the guide knows")
    return answer


# ---- the walk ----

class Stop:
    """SIGTERM or Ctrl-C. It is only noted, and acted on between two steps.

    So no step, and no removal of the root, is ever cut short: whatever a step started is
    known when the run ends. Every wait of a step has a time limit of its own.
    """
    signal = None

    def note(self, number, _frame):
        self.signal = self.signal or number


class Walk:
    def __init__(self, guide, checkout):
        self.guide, self.checkout = guide, checkout
        self.bound, self.used = {}, set()
        self.service = self.client = None

    def block(self, name):
        if name not in self.guide:
            raise misconfigured("guide_block_missing", "the guide has no block named '%s'" % name)
        self.used.add(name)
        return self.guide[name]

    def same(self, name, live, part=False):
        """The guide's block `name` is `live`, under one meaning for each <name>."""
        expect(unify(self.block(name), live, self.bound, part), "guide_differs",
               "the guide's block '%s' is not what this run %s" % (name, "got, in part" if part else "sent or got"))
        return live

    def flag(self, name):
        return flag(self.companion, name)

    def step_service(self, binary):
        config = self.block("config")["mcpServers"]
        hosted = [name for name, entry in config.items() if transport(entry) == "http"]
        local = [name for name, entry in config.items() if transport(entry) == "stdio"]
        if len(hosted) != 1 or len(local) != 1 or len(config) != 2:
            raise misconfigured("guide_config", "the guide's configuration is not one entry of type http "
                                "with a url and one entry with a command")
        self.hosted_name, self.companion_name = hosted[0], local[0]
        self.chain = flag(config[local[0]], "--expect")
        # Before anything starts: no address but the invented one, which becomes the loopback
        # service, and no token. This run must not reach a real service or pass a secret on.
        addresses = [config[hosted[0]]["url"], flag(config[local[0]], "--server")]
        text = json.dumps(config)
        if addresses != [URL] * 2 or text.count("://") != 2 or LIKE_A_TOKEN.search(text):
            raise misconfigured("guide_config", "the guide's configuration names another address than "
                                + URL + ", or holds a token")
        self.service = Service(binary)
        self.url, token = self.service.start(self.chain)
        # From here on the guide's invented address and path are this run's own, in every block.
        self.guide = replaced(self.guide, {URL: self.url, CHECKOUT: str(self.checkout)})
        self.config = self.guide["config"]["mcpServers"]
        self.companion = self.config[self.companion_name]
        self.decided = self.service.decide()
        self.client = FreshClient(Path(self.service.local.folder) / "client", token)
        self.token = token
        return {"address": "loopback", "writer": WRITER, "reader": self.chain}

    def step_empty(self):
        client = self.client
        expect(json.loads(client.file.read_text()) == {"mcpServers": {}} and client.connect() == {},
               "not_empty", "a fresh client has no servers and no tools")
        stop = preflight(client, "", {})
        expect(stop["status"] == "stopped" and stop["reason"] == "not_configured", "no_stop",
               "a client without servers must stop before acting")
        return {"mcpServers": {}, "offered": {}}

    def step_discover(self):
        client = self.client
        client.write(self.config)
        offered = dict(client.connect())
        expect(not client.down, "server_down", "a server of the guide's configuration did not start")
        self.same("tools", offered)
        provides = {tool: client.provider(tool) for tool in ("status", "search", "read", "action_check")}
        expect(provides == dict(dict.fromkeys(("status", "search", "read"), self.hosted_name),
                                action_check=self.companion_name),
               "wrong_provider", "search must come from the url entry and action_check from the command entry")
        expect("${EXOGRAPH_TOKEN}" in client.file.read_text() and self.token not in client.file.read_text(),
               "token_in_file", "the configuration file must hold the variable's name, not the token")
        return {"offered": offered, "provides": provides}

    def step_capture(self):
        client = self.client
        status = client.call("status", {})
        self.same("status", status, part=True)
        server = status["server"]
        expect(" > ".join(server["chain"]) == self.chain == self.flag("--expect")
               and self.flag("--vault") in server["vaults"], "other_caller",
               "the caller and vault of the companion's flags are not those of the hosted connection")

        def search():
            answer = complete(client.call("search", self.block("search")))
            return answer if answer["hits"] else None
        found, _ = until(WAIT, search)
        expect(found is not None, "not_found", "the search of the guide found no line")
        self.same("found", dict(found, hits=[{"loc": hit["loc"]} for hit in found["hits"]]), part=True)

        hit = found["hits"][0]["loc"]
        self.read = self.same("read", dict(vault=hit["vault"], note=hit["note"], lines=hit["lines"],
                                           verbosity="detailed"))
        answer = complete(client.call("read", self.read))
        self.same("line", answer, part=True)
        line, = answer["lines"]
        expect("superseded_by" not in line and "to" not in line["valid"]
               and all(source["resolved"] is True for source in line["sources"]),
               "does_not_hold", "the line the walk relies on must hold today, with its source found")
        whole = self.same("source", dict(vault=hit["vault"], note=line["sources"][0]["target"]))
        source = complete(client.call("read", whole))
        self.same("source-loc", source, part=True)
        expect(set(source["loc"]) == {"vault", "note", "checksum"}, "not_whole",
               "a source is kept by the place of a complete read, which has no lines")

        handoff = self.same("handoff", {
            "server": self.config[self.hosted_name]["url"], "organisation": server["principal"],
            "scope": self.flag("--scope"), "evidence": [line["loc"], source["loc"]]})
        self.saved = client.home / "handoff.json"
        self.saved.touch(mode=0o600)
        self.saved.write_text(json.dumps(handoff, indent=2) + "\n", encoding="utf-8")
        expect(not LIKE_A_TOKEN.search(self.saved.read_text(encoding="utf-8"))
               and not self.saved.stat().st_mode & 0o077, "handoff_file",
               "a handoff holds no token, and here it is a file that only its owner can read")
        return {"service_version": server["version"], "handoff": handoff}

    def check(self, change=None):
        """`action_check` with the saved file as it is on disk, or with `change` made to a copy."""
        handoff = json.loads(self.saved.read_text(encoding="utf-8"))
        if change:
            change(handoff)
        return handoff, preflight(self.client, self.flag("--scope"), handoff)

    def step_proceed(self):
        handoff, answer = self.check()
        self.same("call", {"action": self.flag("--scope"), "handoff": handoff})
        self.same("proceed", answer)
        expect(answer["revisions"] == handoff["evidence"] and answer["action"] == self.flag("--scope"),
               "other_evidence", "proceed must echo the action and the saved references in order")
        return answer

    def step_review(self):
        client = self.client
        written = self.service.correct(self.decided["line_id"])
        now, = client.call("read", self.read)["lines"]
        handoff, answer = self.check()
        self.same("review", answer)
        replacement = client.call("read", dict(vault=VAULT, note="changes.md", verbosity="detailed"))
        change, = answer["changes"]
        expect(now["loc"] == handoff["evidence"][0] == change["ref"], "not_the_original",
               "the correction is in another note, so the pinned note keeps its checksum")
        expect(now["valid"].get("to") == self.service.correction["date"], "not_ended",
               "the replaced line ends on the day of the correction, which is why review says expired")
        expect(change["superseded_by"] == [line["loc"] for line in replacement["lines"]]
               and change["superseded_by"][0]["line_id"] == written["line_id"], "other_replacement",
               "review must name the line the writer added, as the reader sees it")
        expect("Friday" not in json.dumps(answer), "gives_words", "review gives places, not the new words")
        return answer

    def step_unavailable(self):
        client = self.client

        def absent_source(handoff):
            handoff["evidence"].append(dict(handoff["evidence"][1], note="sources/absent.md"))
        unreadable = self.check(absent_source)[1]
        self.same("unavailable", unreadable)

        def other_vault(handoff):       # the writer's own vault, which the reader may not read
            handoff["evidence"].append(dict(handoff["evidence"][1], vault="person/alice"))
        elsewhere = self.check(other_vault)[1]

        client.write({**self.config, self.companion_name: {
            key: value for key, value in self.companion.items() if key != "env"}})
        client.connect()
        listed = client.provider("action_check") == self.companion_name
        no_token = self.check()[1]
        expect(listed and no_token == unreadable == elsewhere, "not_alike",
               "a reference that is not there, one in a vault out of reach and a companion without a "
               "token all give the same unavailable, and the last is still listed")
        return {"absent_reference": unreadable, "reference_out_of_reach": elsewhere, "no_token": no_token,
                "listed_without_token": listed}

    def step_absent(self):
        client = self.client
        hosted = {self.hosted_name: self.config[self.hosted_name]}
        client.write(hosted)
        client.connect()
        missing = self.check()[1]
        expect(missing["status"] == "stopped" and missing["reason"] == "not_configured" and not missing["down"]
               and list(missing["offered"]) == [self.hosted_name], "no_stop",
               "without the companion entry the client must stop and say that no check ran")
        try:
            client.servers[self.hosted_name].tool("action_check", {})
            asked = "answered"
        except ToolError as error:
            asked = error.reason
        expect(asked == "tool_invalid_argument", "service_has_the_tool",
               "the hosted service must refuse the name action_check with a tool error")

        elsewhere = dict(self.companion, args=[str(client.home / "no-checkout/examples/action-check/server.py"),
                                               *self.companion["args"][1:]])
        client.write({**hosted, self.companion_name: elsewhere})
        client.connect()
        failed = self.check()[1]
        expect(failed["status"] == "stopped" and failed["reason"] == "not_running"
               and failed["down"] == [self.companion_name], "no_stop",
               "a companion whose script is not there must be reported as not running")
        expect(complete(client.call("search", self.block("search")))["hits"], "search_lost",
               "search must go on working beside a companion that is absent")
        return {"no_entry": missing, "asking_the_service": asked, "no_checkout": failed, "search": "works"}

    def step_guide(self):
        unused = sorted(set(self.guide) - self.used)
        expect(not unused, "guide_block_unused", "this run replays no block named '%s'" % "', '".join(unused))
        values = list(self.bound.values())
        expect(len(set(values)) == len(values), "guide_names_alike",
               "two names of the guide stand for one value in this run")
        return {"blocks": sorted(self.used), "names": sorted(self.bound)}

    def step_cleanup(self):
        folder = self.service.local.folder
        self.close()
        expect(not os.path.lexists(folder), "left_behind", "the temporary folder is still there")
        return {"temporary_folder": "removed"}

    def close(self):
        """Stops what runs and removes the root, also when a server does not end as it should."""
        client, self.client = self.client, None
        service, self.service = self.service, None
        try:
            if client:
                client.disconnect()
        finally:
            if service:
                service.remove()


def run(binary, guide_text, checkout, stop):
    """The verdict of one walk. `stop.signal` ends it before the next step."""
    steps, walk = [], None
    try:
        walk = Walk(blocks(guide_text), checkout)
        for name in STEPS:
            if stop.signal:
                break
            shows = walk.step_service(binary) if name == "service" else getattr(walk, "step_" + name)()
            steps.append({"step": name, "result": "pass", "shows": shows})
            print("pass  " + name, file=sys.stderr)
    except (Failure, LookupError, TypeError, ValueError, AttributeError, OSError) as error:
        if not isinstance(error, Failure):      # an answer of another shape than the guide shows
            error = wrong("unexpected_answer", "an answer or a file did not have the shape the walk needs")
        name = STEPS[len(steps)] if walk else "service"
        steps.append({"step": name, "result": "fail", "failure": {
            "kind": error.kind, "reason": error.reason, "detail": error.detail}})
        print("FAIL  %s: %s" % (name, error.detail), file=sys.stderr)
    finally:
        if walk:
            try:
                walk.close()
            except Failure as failure:
                if not steps or steps[-1]["result"] == "pass":
                    steps.append({"step": "cleanup", "result": "fail", "failure": {
                        "kind": failure.kind, "reason": failure.reason, "detail": failure.detail}})
    if stop.signal and len(steps) < len(STEPS):     # told to stop before the walk was through
        return {"schema": SCHEMA, "verdict": "stopped", "exit_code": 128 + stop.signal, "steps": steps}
    passed = len(steps) == len(STEPS) and all(step["result"] == "pass" for step in steps)
    return {"schema": SCHEMA, "verdict": "pass" if passed else "fail", "exit_code": 0 if passed else 1,
            "steps": steps}


def main(argv):
    parser = argparse.ArgumentParser(description="Replay the hosted action check guide as a fresh client, "
                                                 "on a disposable local service.", allow_abbrev=False)
    parser.add_argument("--binary", default=os.environ.get("EXOGRAPH") or str(
        REPO / "rattle/rust/target/debug/exograph"),
        help="the exograph that serves the disposable root (default: $EXOGRAPH, or the debug build of rattle/rust)")
    parser.add_argument("--guide", default=str(GUIDE), help="replay this copy of the guide")
    parser.add_argument("--checkout", default=str(REPO),
                        help="start the companion of this source checkout (default: the one this script is in)")
    options = parser.parse_args(argv)
    try:
        guide = Path(options.guide).read_text(encoding="utf-8")
    except (OSError, ValueError):
        parser.error("--guide names no readable text file")
    stop = Stop()
    for number in (signal.SIGTERM, signal.SIGINT):
        signal.signal(number, stop.note)
    verdict = run(options.binary, guide, Path(options.checkout).resolve(), stop)
    text = json.dumps(verdict, indent=2)
    if LIKE_A_TOKEN.search(text):       # nothing above puts one there; never print one
        verdict = {"schema": SCHEMA, "verdict": "fail", "exit_code": 1, "steps": []}
        text = json.dumps(verdict, indent=2)
    print(text)
    return verdict["exit_code"]


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
