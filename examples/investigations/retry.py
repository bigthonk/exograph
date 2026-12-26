"""Local executor for retry_after_ack_loss, using the interrupted-writes fixture."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


def measure(binary):
    """Give the fixture its own HOME and root. Never execute text from a request."""
    with tempfile.TemporaryDirectory() as home:
        run = subprocess.run(
            [sys.executable, "-IB", str(Path(__file__).resolve()), str(binary.resolve())],
            cwd=home, env={"HOME": home, "TMPDIR": home, "PATH": os.environ.get("PATH", os.defpath)},
            capture_output=True, timeout=60, check=True,
        )
        return json.loads(run.stdout)


def experiment(binary, home):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "eval"))
    from interrupted_writes import run as writes

    fixture = writes.Evaluation(binary, home, deadline=5, kills=0)
    fixture.make_base()
    root = fixture.base
    request = fixture.request(root, writes.LOG, writes.WANTED)

    def inspect():
        with fixture.client(root, writes.BOB) as reader:
            note = reader.read(writes.LOG)
            if not note or note.get("more") or note.get("truncated"):
                return None, None
            count = sum(
                bool(writes.written(line, request["observations"][0], "agent:pilot"))
                for line in note["text"].splitlines()
            )
            saved = Path(root, "vaults", writes.VAULT, writes.LOG).read_text()
            if saved != note["text"] or count != saved.count(writes.WANTED):
                return None, None
            return count, note["loc"]["checksum"]

    with fixture.client(root, writes.PILOT) as writer:
        # Discard the reply. Only the next reader can establish what landed.
        writer.call("note_append", request)
    fixture.synced(root)
    first, checksum = inspect()
    if first != 1:
        return [first, None, None]
    with fixture.client(root, writes.PILOT) as writer:
        ok, _ = writer.call("note_append", dict(request, expected_checksum=checksum))
        if not ok:
            raise RuntimeError("retry was refused")
    fixture.synced(root)
    second, _ = inspect()
    fixture.rebuild(root)
    rebuilt, _ = inspect()
    return [first, second, rebuilt]


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as scratch:
        print(json.dumps(experiment(sys.argv[1], scratch)))
