"""A disposable hosted service: its root, its command line and its server process."""

import calendar
import json
import os
import re
import signal
import subprocess
import time

import client
import fixture

START = 60      # seconds for the server to say its address
STOP = 60       # seconds for it to stop
# What the server says of itself. A token is sent to the loopback address and nowhere else.
ADDRESS = rb"over HTTP at http://(127\.0\.0\.1:[0-9]{1,5})/mcp\s"


def epoch(text):
    """RFC 3339 in UTC, to the second, as Unix time."""
    return calendar.timegm(time.strptime(text, "%Y-%m-%dT%H:%M:%SZ"))


class Credential:
    """What `credential issue` or an exchange gave. The token stays in its `Token`."""

    def __init__(self, label, answer):
        self.label = label
        self.token = client.Token(answer["token"], label)
        self.id, self.ref, self.chain = answer["id"], answer.get("ref"), answer["chain"]
        self.expires = epoch(answer["expires"]) if answer["expires"] else None


class Host:
    def __init__(self, binary, work, paged=False):
        self.binary, self.root = binary, os.path.join(work, "root")
        self.log_path = os.path.join(work, "server.log")
        self.upstream = os.path.join(work, "upstream")
        home = os.path.join(work, "home")
        os.makedirs(home)
        # Nothing of the caller's environment or git configuration reaches the service.
        self.env = {"PATH": os.environ["PATH"], "HOME": home, "GIT_CONFIG_NOSYSTEM": "1"}
        self.tokens, self.process, self.address = [], None, None
        self.make_root(paged)

    # ---- the root ----

    def git(self, folder, *args):
        env = dict(self.env, GIT_AUTHOR_DATE="2026-02-03T08:00:00Z", GIT_COMMITTER_DATE="2026-02-03T08:00:00Z")
        return subprocess.run(["git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.test",
                               "-C", folder, *args], check=True, capture_output=True, text=True,
                              env=env, timeout=60).stdout.strip()

    def make_root(self, paged):
        os.makedirs(self.upstream)
        self.git(self.upstream, "init", "-q")
        self.git(self.upstream, "symbolic-ref", "HEAD", "refs/heads/main")
        if paged:
            # A second commit and two symbols for history and symbol to page over.
            with open(os.path.join(self.upstream, "walk.py"), "w") as f:
                f.write("def start():\n    return 1\n\ndef finish():\n    return 2\n")
            self.git(self.upstream, "add", "walk.py")
            self.git(self.upstream, "commit", "-qm", "Add the walk")
        with open(os.path.join(self.upstream, fixture.CODE), "w") as f:
            f.write(fixture.SOURCE)
        self.git(self.upstream, "add", "-A")
        self.git(self.upstream, "commit", "-qm", "Greet the %s" % fixture.COMMIT_WORD)
        self.commit = self.git(self.upstream, "rev-parse", "HEAD")
        mirror = os.path.join(self.root, "mirrors", *fixture.REPO.split("/")) + ".git"
        os.makedirs(os.path.dirname(mirror))
        os.chmod(self.root, 0o700)
        self.git(self.upstream, "clone", "-q", "--bare", self.upstream, mirror)
        self.configure()
        self.run("sync", "--no-fetch")

    def configure(self, people=fixture.PEOPLE, agents=fixture.AGENTS):
        """Writes `exograph.toml` beside itself and renames it into place, so that a
        running server never reads half of one."""
        path = os.path.join(self.root, "exograph.toml")
        with open(path + ".new", "w", encoding="utf-8") as f:
            f.write(fixture.config(self.upstream, people, agents))
        os.replace(path + ".new", path)

    # ---- the command line ----

    def run(self, *args):
        """One command. What it prints is returned and never shown: `credential issue`
        prints a token."""
        words = args[:2] if args[0] == "credential" else args[:1]
        argv = [self.binary, *words, "--root", self.root, *args[len(words):]]
        if client.has_token("\0".join(argv)):
            raise AssertionError("a token among the arguments of a command")
        done = subprocess.run(argv, capture_output=True, text=True, env=self.env, timeout=120)
        if done.returncode != 0:
            # What a failed `issue` prints could be a secret that nobody here knows yet.
            raise RuntimeError("exograph %s: exit %d%s" % (" ".join(words), done.returncode, "" if (
                words[0] == "credential") else ": " + client.redact(done.stderr.strip())[:300]))
        what = "exograph " + " ".join(words)
        if words[-1] == "issue":
            client.look_beside(what, done.stdout, beside=done.stderr)
        else:
            client.look(what, done.stdout + done.stderr)
        return done.stdout

    def keep(self, credential, chain):
        """A credential that was given out: it has to be for `chain`, and reaches what
        that chain reaches."""
        self.tokens.append(credential.token)
        if credential.chain != chain:
            raise RuntimeError("a credential for %s is for %s" % (" > ".join(chain), " > ".join(credential.chain)))
        credential.token.reach = fixture.reach_of(chain)
        return credential

    def issue(self, label, chain, expires=None):
        args = ["--as", chain[-1]]
        for identity in chain[:-1]:
            args += ["--for", identity]
        if expires:
            args += ["--expires", expires]
        return self.keep(Credential(label, client.parse(self.run("credential", "issue", *args))), chain)

    def exchange(self, label, credential, agent):
        """The answer to an exchange, and the new credential when there is one."""
        answer = client.request(self.address, "POST", client.EXCHANGE, credential.token, {"agent": agent})
        made = None
        if answer.status == 200:
            made = self.keep(Credential(label, answer.json()), credential.chain + ["agent:" + agent])
        return answer, made

    def revoke(self, credential):
        return json.loads(self.run("credential", "revoke", credential.id))

    def credentials(self):
        return {c["id"]: c for c in json.loads(self.run("credential", "list"))}

    # ---- the server ----

    def start(self):
        with open(self.log_path, "ab") as log:
            seen = log.tell()
            self.process = subprocess.Popen(
                [self.binary, "serve", "--root", self.root, "--http", "127.0.0.1:0", "--ui"],
                stdin=subprocess.DEVNULL, stdout=log, stderr=log, env=self.env)
        until = time.monotonic() + START
        while time.monotonic() < until:
            with open(self.log_path, "rb") as log:
                log.seek(seen)
                said = re.search(ADDRESS, log.read())
            if said:
                self.address = said.group(1).decode()
                return
            if self.process.poll() is not None:
                break
            time.sleep(0.02)
        raise RuntimeError("the server did not start; see its log with --keep")

    def stop(self):
        """Ends the server as an operator does. Its exit status."""
        if self.process is None:
            return 0
        process, self.process = self.process, None
        process.send_signal(signal.SIGTERM)
        try:
            return process.wait(STOP)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
            return "killed after %d s" % STOP

    def note_file(self, vault, note):
        return os.path.join(self.root, "vaults", *vault.split("/"), *note.split("/"))
