"""Read one JSON note_append receipt per line on a single local MCP session."""

import argparse
from contextlib import suppress
import json
from pathlib import Path
import subprocess
import sys

from freshness import check

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "eval"))
from mcp import Server  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", default="exograph")
    parser.add_argument("--root", required=True)
    parser.add_argument("--as", dest="actor", required=True)
    parser.add_argument("--timeout", type=float, default=5, help="seconds per receipt")
    parser.add_argument("--attempts", type=int, default=20)
    args = parser.parse_args()
    if not 0 < args.timeout <= 300 or not 1 <= args.attempts <= 100:
        parser.error("timeout must be in (0, 300] and attempts in [1, 100]")

    try:
        server = Server(args.binary, args.root, ["--as", args.actor])
    except OSError:
        print("Could not start the reader.", file=sys.stderr)
        return 1
    initialized = False

    def call(tool, arguments):
        nonlocal initialized
        if not initialized:
            server.handshake("client-freshness")
            initialized = True
        return server.call(tool, arguments)

    failed = False
    try:
        for line in sys.stdin.buffer:
            try:
                ack = json.loads(line)
            except (ValueError, RecursionError):
                ack = None
            report = check(call, ack, timeout=args.timeout, attempts=args.attempts)
            print(json.dumps(report), flush=True)
            if report["status"] != "fresh":
                failed = True
            if report["reason"] in ("deadline", "transport"):
                server.proc.kill()
                server.proc.wait()
                break
    finally:
        proc = server.proc
        # After a timeout the adapter thread can still be unwinding.
        with suppress(OSError, ValueError, RuntimeError):
            proc.stdin.close()
        try:
            proc.wait(timeout=1)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        with suppress(OSError, ValueError, RuntimeError):
            proc.stdout.close()
    return int(failed or proc.returncode != 0)


if __name__ == "__main__":
    sys.exit(main())
