"""Launch exactly the stdio commands configured in disposable client homes."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import tomllib

REPO = Path(__file__).resolve().parents[2]
RESOLVER = "exograph-resolve"
PROTOCOL = "2025-06-18"


def require(condition, message):
    if not condition:
        raise ValueError(message)


class Home:
    def __init__(self, directory):
        self.path = directory
        (directory / ".codex").mkdir(parents=True)
        self.env = dict(HOME=str(directory), CODEX_HOME=str(directory / ".codex"),
                        CLAUDE_CONFIG_DIR=str(directory), PATH=os.environ["PATH"],
                        CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1",
                        GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
                        GIT_ALLOW_PROTOCOL="file", GIT_COMMITTER_NAME="Test",
                        GIT_COMMITTER_EMAIL="test@example.test")

    def run(self, *args, data=""):
        done = subprocess.run(args, input=data, encoding="utf-8", capture_output=True,
                              timeout=60, cwd=self.path, env=self.env)
        require(done.returncode == 0,
                f"{Path(args[0]).name} exited {done.returncode}: {(done.stderr or done.stdout).strip()}")
        return done.stdout


class Client(Home):
    def __init__(self, base, name, person):
        super().__init__(base / name)
        self.name = name
        self.chain = ["person:" + person, "agent:" + name]
        self.config = self.path / (".codex/config.toml" if name == "codex" else ".claude.json")
        self.reject = ()
        self.calls = []

    def install(self, binary, root):
        cli = "codex" if self.name == "codex" else "claude"
        print(self.run(cli, "--version").strip())
        person, agent = self.chain
        self.run(binary, "init", "--root", root, "--name", person.split(":")[1],
                 "--client", self.name)
        self.run(sys.executable, "-I", REPO / "packaging/resolve/install.py", self.name,
                 "--apply", "--binary", binary, "--root", root, "--as", agent, "--for", person,
                 "--source", REPO / "examples")
        for server in ("exograph", RESOLVER):
            self.run(cli, "mcp", "get", server)
            command = self.command(server)
            require(command[-6:] == ["--root", str(root), "--as", agent, "--for", person],
                    f"wrong root or identity for {server}")
            executable = command[0] if server == "exograph" else command[command.index("--binary") + 1]
            require(Path(executable).samefile(binary), f"wrong binary for {server}")

    def command(self, server):
        text = self.config.read_text(encoding="utf-8")
        if self.name == "codex":
            entry = tomllib.loads(text)["mcp_servers"][server]
        else:
            entry = json.loads(text)["mcpServers"][server]
        require(entry.get("type", "stdio") == "stdio" and entry.get("enabled", True)
                and not entry.get("env"), f"unexpected settings for {server}")
        return [entry["command"], *entry["args"]]

    def break_path(self):
        """Change only the receiver's installed resolver executable, then read it back."""
        command = self.command(RESOLVER)[0]
        text = self.config.read_text(encoding="utf-8")
        missing = str(self.path / "missing")
        encoded = json.dumps(command, ensure_ascii=self.name != "codex")
        require(text.count(encoded) == 1, "cannot isolate resolver command")
        self.config.write_text(text.replace(encoded, json.dumps(missing, ensure_ascii=False)),
                               encoding="utf-8")
        require(self.command(RESOLVER)[0] == missing, "control did not break launch")

    def call(self, tool, **arguments):
        server = RESOLVER if tool == "resolve" else "exograph"
        with self.session(server) as call:
            return call(tool, **arguments)

    @contextmanager
    def session(self, server):
        with subprocess.Popen(self.command(server), cwd=self.path, env=self.env,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, encoding="utf-8") as proc:
            timer = threading.Timer(60, proc.kill)
            timer.start()
            try:
                yield self.connect(proc)
                require(proc.poll() is None, f"{server} exited before disconnect")
                proc.stdin.close()
                require(proc.wait() == 0, f"{server} did not shut down cleanly")
            finally:
                if proc.poll() is None:
                    proc.kill()
                timer.cancel()

    def connect(self, proc):
        ident = 0

        def request(method, **params):
            nonlocal ident
            ident += 1
            frame = dict(jsonrpc="2.0", id=ident, method=method, params=params)
            proc.stdin.write(json.dumps(frame) + "\n")
            proc.stdin.flush()
            reply = json.loads(proc.stdout.readline())
            folded = json.dumps(reply).casefold()
            require(not any(word.casefold() in folded for word in self.reject),
                    "restricted vault exposed")
            require(reply["jsonrpc"] == "2.0" and reply["id"] == ident and "error" not in reply,
                    f"bad MCP reply to {method}")
            return reply["result"]

        hello = request("initialize", protocolVersion=PROTOCOL, capabilities={},
                        clientInfo={"name": "installed-handoff", "version": "1"})
        require(hello["protocolVersion"] == PROTOCOL and "tools" in hello["capabilities"],
                "MCP initialization failed")
        info = hello["serverInfo"]
        proc.stdin.write('{"jsonrpc":"2.0","method":"notifications/initialized"}\n')
        tools = [t["name"] for t in request("tools/list")["tools"]]

        def call(tool, **arguments):
            require(tool in tools, f"{tool} unavailable")
            result = request("tools/call", name=tool, arguments=arguments)
            self.calls.append(f"{info['name']}@{info['version']}/{tool}")
            block, = result["content"]
            body = result["structuredContent"]
            require(block["type"] == "text" and json.loads(block["text"]) == body
                    and not result.get("isError"), f"invalid {tool} result")
            return body

        return call
