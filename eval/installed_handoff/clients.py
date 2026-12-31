"""Launch exactly the stdio commands configured in disposable client homes."""
from contextlib import contextmanager
import errno
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import tomllib

from release import ArchitectureError, check_binary_for_host, host_target

REPO = Path(__file__).resolve().parents[2]
RESOLVER = "exograph-resolve"
PROTOCOL = "2025-06-18"

ALL_CLIENTS = ("claude-code", "codex", "claude-desktop", "cursor")
CLI_CLIENTS = ("claude-code", "codex")
JSON_CLIENTS = ("claude-desktop", "cursor")
RESOLVER_CLIENTS = ("claude-code", "codex")

EXOGRAPH_VERSION_RE = re.compile(r"^exograph\s+(\S+)$")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def parse_exograph_version(output):
    text = output.strip()
    match = EXOGRAPH_VERSION_RE.fullmatch(text)
    require(match is not None, f"unexpected exograph --version output: {text!r}")
    return match.group(1)


def client_config_relpath(name, platform=None):
    plat = platform if platform is not None else sys.platform
    if name == "codex":
        return Path(".codex") / "config.toml"
    if name == "claude-code":
        return Path(".claude.json")
    if name == "claude-desktop":
        if plat == "darwin":
            return Path("Library") / "Application Support" / "Claude" / "claude_desktop_config.json"
        return Path(".config") / "Claude" / "claude_desktop_config.json"
    if name == "cursor":
        return Path(".cursor") / "mcp.json"
    raise ValueError(f"unknown client: {name}")


def client_config_path(home, name, platform=None):
    return Path(home) / client_config_relpath(name, platform=platform)


class Home:
    def __init__(self, directory, path_env=None):
        self.path = Path(directory)
        (self.path / ".codex").mkdir(parents=True, exist_ok=True)
        (self.path / ".config").mkdir(parents=True, exist_ok=True)
        (self.path / ".tmp").mkdir(parents=True, exist_ok=True)
        effective_path = os.environ.get("PATH", "") if path_env is None else path_env
        # Registration only considers absolute PATH entries. Relative entries
        # would also change meaning when a client starts in its private home.
        effective_path = os.pathsep.join(
            p for p in effective_path.split(os.pathsep) if os.path.isabs(p)
        )
        self.env = dict(
            HOME=str(self.path),
            CODEX_HOME=str(self.path / ".codex"),
            CLAUDE_CONFIG_DIR=str(self.path),
            XDG_CONFIG_HOME=str(self.path / ".config"),
            TMPDIR=str(self.path / ".tmp"),
            PATH=effective_path,
            CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1",
            GIT_CONFIG_NOSYSTEM="1",
            GIT_CONFIG_GLOBAL=os.devnull,
            GIT_ALLOW_PROTOCOL="file",
            GIT_COMMITTER_NAME="Test",
            GIT_COMMITTER_EMAIL="test@example.test",
        )

    def run(self, *args, data="", timeout=60):
        argv = [str(arg) for arg in args]
        try:
            done = subprocess.run(
                argv,
                input=data,
                encoding="utf-8",
                capture_output=True,
                timeout=timeout,
                cwd=self.path,
                env=self.env,
            )
        except OSError as exc:
            if exc.errno == errno.ENOEXEC:
                raise ArchitectureError(
                    f"wrong architecture: {argv[0]} cannot execute ({exc})"
                ) from exc
            raise
        require(
            done.returncode == 0,
            f"{Path(argv[0]).name} exited {done.returncode}: {(done.stderr or done.stdout).strip()}",
        )
        return done.stdout


def _probe_cli(command, probe_home, timeout=15):
    # Match exo_cli::clients::find_on_path, including unusable installations.
    found = next((
        str(Path(p) / command) for p in probe_home.env["PATH"].split(os.pathsep)
        if p and (Path(p) / command).is_file()
    ), None)
    if not found:
        return {"available": False, "status": "absent", "path": None, "version": None}
    try:
        done = subprocess.run(
            [found, "--version"],
            capture_output=True,
            encoding="utf-8",
            timeout=timeout,
            cwd=probe_home.path,
            env=probe_home.env,
        )
    except subprocess.TimeoutExpired:
        return {
            "available": False,
            "status": "error",
            "path": found,
            "version": None,
            "error": f"{command} --version timed out after {timeout}s",
        }
    except OSError as exc:
        if exc.errno == errno.ENOEXEC:
            raise ArchitectureError(f"wrong architecture: {found} cannot execute ({exc})") from exc
        return {
            "available": False,
            "status": "error",
            "path": found,
            "version": None,
            "error": str(exc),
        }
    if done.returncode != 0:
        return {
            "available": False,
            "status": "error",
            "path": found,
            "version": None,
            "error": (done.stderr or done.stdout).strip() or f"exited {done.returncode}",
        }
    return {
        "available": True,
        "status": "available",
        "path": found,
        "version": done.stdout.strip().splitlines()[0] if done.stdout.strip() else "",
    }


def file_identity(binary):
    info = Path(binary).stat()
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)


def probe_binary(binary, target=None, path_env=None, require_native=False, probe_home=None, timeout=15):
    """Validate binary architecture, run --version in an isolated home, and compare against PATH."""
    binary = Path(binary)
    identity = file_identity(binary)
    info = check_binary_for_host(binary, target=target, require_native=require_native)
    effective_path = os.environ.get("PATH", "") if path_env is None else path_env

    def _exec(home):
        try:
            done = subprocess.run(
                [str(binary), "--version"],
                capture_output=True,
                encoding="utf-8",
                timeout=timeout,
                cwd=home.path,
                env=home.env,
            )
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(f"exograph --version timed out after {timeout}s") from exc
        except OSError as exc:
            if exc.errno == errno.ENOEXEC:
                raise ArchitectureError(
                    f"wrong architecture: {binary} failed to execute ({exc})"
                ) from exc
            raise
        require(
            done.returncode == 0,
            f"exograph --version exited {done.returncode}: {(done.stderr or done.stdout).strip()}",
        )
        return done

    if probe_home is not None:
        done = _exec(probe_home)
    else:
        with tempfile.TemporaryDirectory(prefix="exograph-probe-") as tmp:
            done = _exec(Home(Path(tmp).resolve(), path_env=effective_path))

    require(file_identity(binary) == identity, "binary changed during preflight")
    cli_version = parse_exograph_version(done.stdout)
    on_path = shutil.which("exograph", path=effective_path)
    if on_path is None:
        path_relation = "absent"
    else:
        try:
            same = Path(on_path).samefile(binary)
        except OSError:
            same = False
        path_relation = "same_binary" if same else "different_binary"
    return {
        "path": str(binary),
        "file_identity": identity,
        "resolved": str(binary.resolve()),
        "format": info.describe(),
        "cli_version": cli_version,
        "cli_output": done.stdout.strip(),
        "on_path": on_path,
        "on_path_status": path_relation,
    }


def probe_environment(binary, target=None, path_env=None, platform=None, require_native=False,
                      probe_timeout=15):
    """Inspect binary, toolchain and client CLI availability inside a disposable Home."""
    effective_path = os.environ.get("PATH", "") if path_env is None else path_env
    with tempfile.TemporaryDirectory(prefix="exograph-probe-") as tmp:
        probe_home = Home(Path(tmp).resolve(), path_env=effective_path)
        exograph = probe_binary(
            binary,
            target=target,
            path_env=effective_path,
            require_native=require_native,
            probe_home=probe_home,
            timeout=probe_timeout,
        )
        git_info = _probe_cli("git", probe_home, timeout=probe_timeout)
        claude_info = _probe_cli("claude", probe_home, timeout=probe_timeout)
        codex_info = _probe_cli("codex", probe_home, timeout=probe_timeout)
    clients = {
        "claude-code": {
            "kind": "cli",
            "cli": "claude",
            "resolver_supported": True,
            "config_relpath": str(client_config_relpath("claude-code", platform=platform)),
            **claude_info,
        },
        "codex": {
            "kind": "cli",
            "cli": "codex",
            "resolver_supported": True,
            "config_relpath": str(client_config_relpath("codex", platform=platform)),
            **codex_info,
        },
        "claude-desktop": {
            "kind": "json_config",
            "cli": None,
            "available": True,
            "status": "config_only",
            "path": None,
            "version": None,
            "resolver_supported": False,
            "config_relpath": str(client_config_relpath("claude-desktop", platform=platform)),
        },
        "cursor": {
            "kind": "json_config",
            "cli": None,
            "available": True,
            "status": "config_only",
            "path": None,
            "version": None,
            "resolver_supported": False,
            "config_relpath": str(client_config_relpath("cursor", platform=platform)),
        },
    }
    return {
        "python": {"path": sys.executable, "version": sys.version.split()[0]},
        "git": git_info,
        "exograph": exograph,
        "clients": clients,
    }


def _rewrite_toml_server_command(text, server, new_command):
    """Replace `command = ...` only inside `[mcp_servers.<server>]` and verify parse."""
    before = tomllib.loads(text)
    require(
        "mcp_servers" in before and server in before["mcp_servers"],
        f"missing [mcp_servers.{server}] in Codex config",
    )
    lines = text.splitlines(keepends=True)
    header_plain = f"[mcp_servers.{server}]"
    header_quoted = f'[mcp_servers."{server}"]'
    in_section = False
    replaced = False
    for idx, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("["):
            in_section = stripped in (header_plain, header_quoted)
            continue
        if in_section and re.match(r"^command\s*=", stripped):
            newline = "\n" if line.endswith("\n") else ""
            encoded = json.dumps(str(new_command), ensure_ascii=False).replace("\x7f", "\\u007f")
            lines[idx] = f"command = {encoded}{newline}"
            replaced = True
            break
    require(replaced, f"cannot locate command entry for {server} in Codex config")
    updated = "".join(lines)
    after = tomllib.loads(updated)
    expected = json.loads(json.dumps(before))
    expected["mcp_servers"][server]["command"] = str(new_command)
    require(after == expected, f"TOML edit altered unexpected fields for {server}")
    return updated


class Client(Home):
    def __init__(self, base, name, person, path_env=None):
        require(name in ALL_CLIENTS, f"unsupported client: {name}")
        super().__init__(Path(base) / name, path_env=path_env)
        self.name = name
        self.has_resolver = name in RESOLVER_CLIENTS
        self.chain = ["person:" + person, "agent:" + name]
        self.config = client_config_path(self.path, name)
        if name in JSON_CLIENTS:
            self.config.parent.mkdir(parents=True, exist_ok=True)
        self.reject = ()
        self.calls = []
        self.launches = []
        self.sessions = []
        self.expected_binary = None
        self.expected_identity = None
        self.expected_version = None
        self._last_handshake = None

    def install(self, binary, root, expected_version=None):
        binary = Path(binary)
        root = Path(root)
        self.expected_binary = binary
        self.expected_identity = file_identity(binary)
        self.expected_version = expected_version
        cli = "codex" if self.name == "codex" else "claude" if self.name == "claude-code" else None
        if cli:
            print(self.run(cli, "--version").strip())
        person, agent = self.chain
        self.run(
            binary, "init", "--root", root, "--name", person.split(":")[1], "--client", self.name
        )
        if self.has_resolver:
            self.run(
                sys.executable,
                "-I",
                REPO / "packaging/resolve/install.py",
                self.name,
                "--apply",
                "--binary",
                binary,
                "--root",
                root,
                "--as",
                agent,
                "--for",
                person,
                "--source",
                REPO / "examples",
            )
        servers = ("exograph", RESOLVER) if self.has_resolver else ("exograph",)
        for server in servers:
            if cli:
                self.run(cli, "mcp", "get", server)
            command = self.command(server)
            require(
                command[-6:] == ["--root", str(root), "--as", agent, "--for", person],
                f"wrong root or identity for {server}",
            )
            executable = command[0] if server == "exograph" else command[command.index("--binary") + 1]
            require(Path(executable).samefile(binary), f"wrong binary for {server}")
            self.launches.append(
                {
                    "client": self.name,
                    "server": server,
                    "config": str(self.config),
                    "command": command,
                    "shell_command": shlex.join(command),
                }
            )

    def command(self, server):
        text = self.config.read_text(encoding="utf-8")
        if self.name == "codex":
            entry = tomllib.loads(text)["mcp_servers"][server]
        else:
            entry = json.loads(text)["mcpServers"][server]
        require(
            entry.get("type", "stdio") == "stdio"
            and entry.get("enabled", True)
            and not entry.get("env"),
            f"unexpected settings for {server}",
        )
        return [entry["command"], *entry.get("args", [])]

    def set_command_executable(self, server, new_executable):
        """Rewrite only `server`'s executable in this client's isolated config, then read back."""
        text = self.config.read_text(encoding="utf-8")
        if self.name == "codex":
            updated = _rewrite_toml_server_command(text, server, new_executable)
        else:
            doc = json.loads(text)
            require(
                "mcpServers" in doc and server in doc["mcpServers"],
                f"missing mcpServers.{server} in {self.config}",
            )
            doc["mcpServers"][server]["command"] = str(new_executable)
            updated = json.dumps(doc, indent=2, ensure_ascii=False) + "\n"
        self.config.write_text(updated, encoding="utf-8")
        require(self.command(server)[0] == str(new_executable), f"control did not update {server}")

    def break_path(self, server=None):
        """Change only the receiver's installed executable to a missing path."""
        target_server = server if server is not None else (RESOLVER if self.has_resolver else "exograph")
        missing = str(self.path / "missing")
        self.set_command_executable(target_server, missing)

    def set_stale_launcher(self, stale_executable, server="exograph"):
        """Point the receiver's registered server command at a stale executable."""
        self.set_command_executable(server, str(stale_executable))

    def call(self, tool, **arguments):
        server = RESOLVER if tool == "resolve" else "exograph"
        with self.session(server) as call:
            return call(tool, **arguments)

    def call_error(self, tool, **arguments):
        """Invoke a tool expecting an MCP tool-level error response (e.g. not_found)."""
        server = RESOLVER if tool == "resolve" else "exograph"
        with self.session(server) as call:
            return call(tool, _expect_error=True, **arguments)

    @contextmanager
    def session(self, server):
        command = self.command(server)
        require(
            file_identity(self.expected_binary) == self.expected_identity,
            "stale launcher: binary changed since preflight",
        )
        detected_target, rosetta = host_target()
        exe = Path(command[0])
        if exe.exists():
            if server == RESOLVER:
                # An Intel Python interpreter under Rosetta can still launch the resolver
                # wrapper; native architecture enforcement applies to the Exograph backend.
                check_binary_for_host(
                    exe, target=detected_target, allow_rosetta_x86_64=rosetta
                )
            else:
                check_binary_for_host(exe, target=detected_target)
        if server == RESOLVER and "--binary" in command:
            backend = Path(command[command.index("--binary") + 1])
            if backend.exists():
                check_binary_for_host(backend, target=detected_target)
        try:
            proc = subprocess.Popen(
                command,
                cwd=self.path,
                env=self.env,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                encoding="utf-8",
            )
        except OSError as exc:
            if exc.errno == errno.ENOEXEC:
                raise ArchitectureError(
                    f"wrong architecture: {command[0]} cannot execute ({exc})"
                ) from exc
            raise
        with proc:
            timer = threading.Timer(60, proc.kill)
            timer.start()
            try:
                call, _meta = self._connect_with_meta(proc, server, command)
                yield call
                require(proc.poll() is None, f"{server} exited before disconnect")
                proc.stdin.close()
                require(proc.wait() == 0, f"{server} did not shut down cleanly")
            finally:
                try:
                    if proc.stdin and not proc.stdin.closed:
                        proc.stdin.close()
                except OSError:
                    pass
                if proc.poll() is None:
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait()
                timer.cancel()

    def _connect_with_meta(self, proc, server, command):
        self._last_handshake = None
        call = self.connect(proc)
        handshake = self._last_handshake or {}
        info = handshake.get("server_info", getattr(call, "server_info", None))
        protocol = handshake.get("protocol_version", getattr(call, "protocol_version", PROTOCOL))
        status_version = None
        status_chain = None
        version_matches = None
        if server == "exograph":
            status = call("status", _record=False)
            srv = status["server"]
            status_version = srv["version"]
            status_chain = srv["chain"]
            if self.expected_version is not None:
                version_matches = (
                    info is not None
                    and info.get("version") == self.expected_version
                    and status_version == self.expected_version
                )
        record = {
            "client": self.name,
            "server": server,
            "launch_command": command,
            "shell_command": shlex.join(command),
            "protocol_version": protocol,
            "server_info": info,
            "status_version": status_version,
            "status_chain": status_chain,
            "version_matches_cli": version_matches,
        }
        self.sessions.append(record)
        if server == "exograph":
            require(
                status_chain == self.chain,
                f"identity mismatch for {server}: got {status_chain}, expected {self.chain}",
            )
            if self.expected_version is not None:
                require(
                    info is not None
                    and info.get("version") == self.expected_version
                    and status_version == self.expected_version,
                    f"stale launcher: {server} reported MCP version "
                    f"{info.get('version') if info else None} (status {status_version}), "
                    f"expected {self.expected_version} via {shlex.join(command)}",
                )
            if self.expected_binary is not None:
                require(
                    file_identity(command[0]) == self.expected_identity,
                    f"stale launcher: {server} launched {command[0]}, "
                    f"expected {self.expected_binary}",
                )
        elif server == RESOLVER and self.expected_binary is not None:
            require("--binary" in command, f"missing --binary in {server} launch command")
            backend = Path(command[command.index("--binary") + 1])
            require(
                file_identity(backend) == self.expected_identity,
                f"stale launcher: {server} targets {backend}, expected {self.expected_binary}",
            )
        return call, record

    def connect(self, proc):
        ident = 0

        def unique_fields(pairs):
            fields = dict(pairs)
            require(len(fields) == len(pairs), "duplicate JSON field in MCP reply")
            return fields

        def request(method, _reject=None, **params):
            nonlocal ident
            ident += 1
            frame = dict(jsonrpc="2.0", id=ident, method=method, params=params)
            proc.stdin.write(json.dumps(frame) + "\n")
            proc.stdin.flush()
            raw = proc.stdout.readline()
            require(bool(raw), f"server closed stdout before replying to {method}")
            # Scan the wire as well as decoded values. Escaping and duplicate
            # fields must not hide a leak from the receiver's privacy check.
            blocked = self.reject if _reject is None else _reject

            def check_private(text):
                folded = text.casefold()
                require(
                    not any(word.casefold() in folded for word in blocked),
                    "restricted vault exposed",
                )

            check_private(raw)
            reply = json.loads(raw, object_pairs_hook=unique_fields)
            check_private(json.dumps(reply))
            require(
                reply["jsonrpc"] == "2.0" and reply["id"] == ident and "error" not in reply,
                f"bad MCP reply to {method}",
            )
            return reply["result"]

        hello = request(
            "initialize",
            protocolVersion=PROTOCOL,
            capabilities={},
            clientInfo={"name": "installed-handoff", "version": "1"},
        )
        require(
            hello["protocolVersion"] == PROTOCOL and "tools" in hello["capabilities"],
            "MCP initialization failed",
        )
        info = hello["serverInfo"]
        self._last_handshake = {
            "server_info": info,
            "protocol_version": hello["protocolVersion"],
        }
        proc.stdin.write('{"jsonrpc":"2.0","method":"notifications/initialized"}\n')
        proc.stdin.flush()
        tools = [t["name"] for t in request("tools/list")["tools"]]

        def call(tool, _record=True, _expect_error=False, **arguments):
            require(tool in tools, f"{tool} unavailable")
            # For an intentional access-boundary probe naming a restricted vault,
            # the error text may echo the requested vault name, so still scan for
            # non-vault secrets (such as the canary) while checking not_found.
            blocked = self.reject
            if _expect_error and "vault" in arguments:
                asked = str(arguments["vault"]).casefold()
                blocked = tuple(w for w in self.reject if w.casefold() != asked)
            result = request("tools/call", _reject=blocked, name=tool, arguments=arguments)
            if _record:
                self.calls.append(f"{info['name']}@{info['version']}/{tool}")
            block, = result["content"]
            body = result["structuredContent"]
            require(
                block["type"] == "text" and json.loads(block["text"], object_pairs_hook=unique_fields) == body,
                f"invalid {tool} result",
            )
            if _expect_error:
                require(bool(result.get("isError")), f"expected error from {tool}")
            else:
                require(not result.get("isError"), f"invalid {tool} result")
            return body

        call.server_info = info
        call.protocol_version = hello["protocolVersion"]
        return call
