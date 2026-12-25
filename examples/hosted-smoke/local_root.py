"""A disposable root in a temporary folder, with a hosted server of its own on loopback.

Everything in it is invented: two people who share the vault `team/smoke`, and an agent for
each. Nothing outside the temporary folder is read or written.
"""
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time

from mcp_http import TOKEN, Endpoint, Failure

VAULT = "team/smoke"
PUBLIC_NAME = "memory.example"      # what a proxy's clients would use; given with --allowed-host
CHAINS = {"A": "person:ada > agent:smoke-writer", "B": "person:ben > agent:smoke-reader"}
CONFIG = """schema = 2
organisation = "smoke"

[people.ada]
teams = ["smoke"]

[people.ben]
teams = ["smoke"]

[agents.smoke-writer]
owner = "person:ada"

[agents.smoke-reader]
owner = "person:ben"
"""
START = 30      # seconds until the server says its address
STOP = 45       # a stopping server waits up to 35 seconds for its calls (contract 7.4)
SERVING = re.compile(r"over HTTP at http://127\.0\.0\.1:(\d+)(/\S*)\n")


class LocalRoot:
    def __init__(self, binary):
        found = shutil.which(binary)
        if found is None:
            raise Failure("configuration", "no_binary",
                          "there is no exograph binary there; build it, or name one with --binary")
        self.binary = os.path.abspath(found)
        self.process = None
        self.folder = tempfile.mkdtemp(prefix="exograph-hosted-smoke-")     # mode 700
        self.root = os.path.join(self.folder, "root")
        self.log = os.path.join(self.folder, "server.log")
        # HOME is here too, so that nobody's git configuration takes part.
        self.env = {"HOME": self.folder, "LANG": "C.UTF-8", "PATH": os.environ.get("PATH", os.defpath)}

    def issue(self, chain):
        person, agent = chain.split(" > ")
        try:
            done = subprocess.run(
                [self.binary, "credential", "issue", "--root", self.root, "--as", agent, "--for", person,
                 "--expires", "1h"], env=self.env, stdin=subprocess.DEVNULL, capture_output=True, timeout=START)
            token = json.loads(done.stdout)["token"]
            if done.returncode == 0 and TOKEN.fullmatch(token):
                return token
        except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
            pass
        raise Failure("unavailable", "no_credential", "the binary did not issue a credential")

    def start(self):
        """Returns the endpoint and the token of each client."""
        os.mkdir(self.root, 0o700)
        with open(os.path.join(self.root, "exograph.toml"), "w", encoding="utf-8") as config:
            config.write(CONFIG)
        tokens = {label: self.issue(chain) for label, chain in CHAINS.items()}
        return self.serve(), tokens

    def serve(self):
        with open(self.log, "wb") as log:
            self.process = subprocess.Popen(
                [self.binary, "serve", "--root", self.root, "--http", "127.0.0.1:0",
                 "--allowed-host", PUBLIC_NAME],
                env=self.env, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                start_new_session=True)     # Ctrl-C reaches this script, which stops the server
        end = time.monotonic() + START
        while time.monotonic() < end and self.process.poll() is None:
            with open(self.log, encoding="utf-8", errors="replace") as log:
                serving = SERVING.search(log.read())
            if serving:
                return Endpoint("127.0.0.1", int(serving.group(1)), serving.group(2), None)
            time.sleep(0.05)
        raise Failure("unavailable", "server_did_not_start",
                      "the local server did not start; run the binary's serve by hand to see why")

    def remove(self):
        """Stops the server and removes the folder made here, and nothing else."""
        clean = True
        if self.process and self.process.poll() is None:
            self.process.send_signal(signal.SIGTERM)
            try:
                self.process.wait(STOP)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        if self.process:
            clean = self.process.returncode == 0
        shutil.rmtree(self.folder, ignore_errors=True)
        if os.path.lexists(self.folder):
            print("left behind: %s" % self.folder, file=sys.stderr)
            raise Failure("internal", "root_not_removed", "the temporary root could not be removed")
        if not clean:
            raise Failure("unavailable", "server_did_not_stop", "the local server did not stop with status 0")
