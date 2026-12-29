"""Offline driver for check.py. Run only in its disposable home and restricted PATH."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

BASE = Path(__file__).resolve().parents[2]
EVAL = BASE / "eval/codex_workflow"
sys.path.insert(0, str(EVAL))
from run import journey


def exercise(binary):
    profile = BASE / ".codex"
    if (Path.home() != BASE or os.environ.get("CODEX_HOME") != str(profile)
            or os.environ.get("PATH") != str(BASE / "bin")):
        sys.exit("Invoke through check.py --codex-workflow")
    profile.mkdir()
    cli = BASE / "bin/codex"
    shutil.copyfile(EVAL / "codex.py", cli)
    cli.chmod(0o700)
    repo = BASE / "repo"
    repo.mkdir()
    root = BASE / "root"
    scope = (root, "alice", "orchard")
    agents = profile / "AGENTS.md"
    config = profile / "entry.json"

    def command(*args, consent=""):
        # The outer deadline covers the process group. Bound the replies that
        # stay inside this driver too, including the private policy preview.
        with subprocess.Popen(args, cwd=repo, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL) as proc:
            proc.stdin.write(consent.encode())
            proc.stdin.close()
            reply = proc.stdout.read(65537)
            if len(reply) > 65536:
                proc.kill()
                raise OverflowError
            if proc.wait():
                raise RuntimeError
            return reply.decode()

    def workflow(*args, **kwargs):
        return command(binary, "codex-workflow", *args, **kwargs)

    stage = "git init"
    try:
        command("git", "init", "-q")
        stage = "registration"
        command(binary, "init", "--client", "codex", "--name", "alice", "--root", root)
        registration = config.read_bytes()
        before = workflow("check", *scope)
        assert "Registration: matched local stdio" in before
        assert "Installed guidance: none" in before and not agents.exists()

        stage = "private policy"
        workflow("private", *scope, consent="private\n")
        after = workflow("check", *scope)
        assert "Installed guidance: private" in after
        assert "Full managed block visible in project prompt: true" in after
        key, = re.findall(r"codex-workflow verify ([0-9a-f]{64}) orchard", agents.read_text())

        def verify():
            nonlocal stage
            stage = "scope"
            workflow("verify", key, "orchard")
            stage = "recall"

        # Reuse codex-workflow-1, including the fresh Friday receipt, forbidden
        # destination and lost-write controls. Never infer a decision from a miss.
        verify()
        journey(binary, root, verify)
        stage = "cleanup"
        workflow("connection-only")
        assert not agents.exists() and registration == config.read_bytes()
    except OverflowError:
        print("output limit")
        return 1
    except Exception:
        # Only fixed stage names can leave the driver. check.py removes the
        # entire home even on an exception, timeout or interrupted setup.
        print(stage)
        return 1
    print("PASS")
    return 0


if __name__ == "__main__":
    sys.exit(exercise(Path(sys.argv[1])))
