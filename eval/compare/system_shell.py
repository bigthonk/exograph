"""A plain agent with a shell: the baseline's data, and bash in place of its four tools.

The workspace is the one seed2.py plants for the baseline: repos/ (the checkouts), notes/
(a git repository, one commit per write) and organisation.toml. As for the baseline, there
is no access control, the agent is not told the access rules, and there is no record of
what a writer had read. What differs from `Baseline` is only the tool: one `bash` tool,
with the programs of the host's distribution, instead of list_dir, grep, read_file and read-only
git. Comparing the two rows measures the shell.

Each command runs in sandbox.py on a disposable copy of the workspace under /tmp, made once
per run and deleted at its end. The copy is built from what is committed, and from the
organisation files seed2.py writes (FILES): git's own metadata, untracked files and
uncommitted changes stay behind, whatever the source holds. A command can read that copy and the system's programs; it can write only to a scratch folder that is
new for each question and deleted after it; it has no network and no environment of the
harness. The question file, the results and the rest of the run directory are outside it. A
command is a fresh shell in the workspace, stopped after 60 seconds.
"""
import atexit, os, platform, shutil, stat, subprocess, tempfile, time
import corpus, gitenv, sandbox
from systems import Baseline

SYSTEM_NAME = "shell"
TIMEOUT = 60
FILES = ("organisation.toml", "organisation-history.toml")


_copies = {}  # workspace -> (its copy, seconds to make it), for the life of the process


def disposable(workspace):
    """The copy of `workspace`, made on first use. /tmp, so that no path the agent sees and
    a result file records names the home directory of whoever runs the set."""
    if workspace not in _copies:
        start = time.time()
        top = tempfile.mkdtemp(prefix="exograph-shell-", dir="/tmp")
        atexit.register(shutil.rmtree, top, ignore_errors=True)
        copy = os.path.join(top, "workspace")
        os.makedirs(os.path.join(copy, "repos"))
        for name in FILES:
            if os.path.lexists(os.path.join(workspace, name)):
                if not stat.S_ISREG(os.lstat(os.path.join(workspace, name)).st_mode):  # a link could lead anywhere
                    raise SystemExit("shell: %s of the workspace is not a regular file" % name)
                shutil.copyfile(os.path.join(workspace, name), os.path.join(copy, name))
        gitenv.copy(os.path.realpath(os.path.join(workspace, "notes")), os.path.join(copy, "notes"))
        for r in sorted(os.listdir(os.path.join(workspace, "repos"))):
            gitenv.copy(os.path.realpath(os.path.join(workspace, "repos", r)), os.path.join(copy, "repos", r),
                        "%s%s/%s" % (corpus.GITHUB, corpus.OWNERS[r], r) if r in corpus.OWNERS else None)
        _copies[workspace] = copy, round(time.time() - start, 1)
    return _copies[workspace]


class Shell:
    def __init__(self, user, cfg):
        why = sandbox.unavailable()
        if why:
            raise SystemExit("shell: " + why)
        self.where = Baseline(user, cfg).tools()[0]["description"].split(". ", 1)[1]
        self.root, self.seconds = disposable(os.path.realpath(cfg["workspace"]))
        self.scratch = tempfile.mkdtemp(prefix="scratch-", dir=os.path.dirname(self.root))

    def about(self):
        line = lambda *argv: subprocess.run(argv, capture_output=True, text=True).stdout.split("\n")[0]
        return {"versions": {"bash": line("/usr/bin/bash", "--version"), "git": line("/usr/bin/git", "--version"),
                             "kernel": platform.release().split("-")[0]},
                "setup": {"seconds": self.seconds, "usd": 0, "note": "copying the workspace; seed2.py's time is not in it"}}

    def tools(self):
        return [{"name": "bash", "description":
                 "Run a command with bash and return its output (stdout and stderr). " + self.where +
                 " Each call is a new shell that starts in the workspace; nothing but files in $TMPDIR carries over "
                 "between calls. The workspace is read-only, there is no network, chmod and touch are refused, and a command is stopped after %d seconds." % TIMEOUT,
                 "input_schema": {"type": "object", "required": ["command"], "properties": {"command": {"type": "string"}}}}]

    def call(self, name, a):
        if name != "bash":
            raise ValueError("no such tool")
        env = {"PATH": "/usr/bin:/bin", "HOME": self.scratch, "TMPDIR": self.scratch, "LANG": "C.UTF-8", "TERM": "dumb",
               "PAGER": "cat", "GIT_PAGER": "cat", "GIT_CONFIG_NOSYSTEM": "1", "GIT_OPTIONAL_LOCKS": "0"}
        r = sandbox.run(["/usr/bin/bash", "--noprofile", "--norc", "-c", str(a["command"])], self.root, env,
                        read=[self.root], write=[self.scratch], timeout=TIMEOUT)
        text = r["output"]
        if r["cut"]:
            text += "\n[output cut at 1 MiB]"
        if r["timed_out"]:
            text += "\n[stopped after %d seconds]" % TIMEOUT
        elif r["code"]:
            text += "\n[exit code %d]" % r["code"]
        return text or "(no output)"

    def close(self):
        shutil.rmtree(self.scratch, ignore_errors=True)


SYSTEM_CLASS = Shell
