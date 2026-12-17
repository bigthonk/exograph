#!/usr/bin/env python3
"""A stdio tap between an MCP client and `exograph serve`, for the viz.

    tap.py --events DIR -- <exograph> serve --root R --as A [--for P]...

Bytes pass through unchanged in both directions; the tap parses copies on a side
thread and appends one event per tools/call to DIR/<session>.jsonl (format in
demo/viz/README.md). Events hold locations, never line text. Nothing the tap does can
break the session: a failure to log is dropped. The exit code is the child's.

Python standard library only, 3.9 or later.
"""
import os
import queue
import secrets
import subprocess
import sys
import threading
import time
import json

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import events  # noqa: E402


def usage():
    sys.stderr.write("usage: tap.py --events DIR -- <exograph> serve --root R --as A [--for P]...\n")
    sys.exit(2)


def main():
    argv = sys.argv[1:]
    if "--" not in argv:
        usage()
    i = argv.index("--")
    opts, cmd = argv[:i], argv[i + 1:]
    if len(opts) != 2 or opts[0] != "--events" or not cmd:
        usage()
    events_dir = opts[1]
    session = secrets.token_hex(6)
    chain = events.chain_from_argv(cmd)
    log = events.Writer(events_dir, session, chain, "tap")
    log.emit({"type": "start", "argv_chain": chain})

    try:
        child = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except OSError as e:
        log.emit({"type": "start_failed", "exit": 127, "message": "cannot start %s: %s" % (cmd[0], e)})
        sys.stderr.write("tap: cannot start %s: %s\n" % (cmd[0], e))
        sys.exit(127)

    q = queue.Queue()
    state = {"stdout_bytes": 0, "last_err": ""}
    pending = {}

    def pump(src, dst, tag):
        """Copy bytes as they come; queue complete lines for the parser."""
        buf = b""
        fd = src.fileno()
        while True:
            try:
                b = os.read(fd, 65536)
            except OSError:
                b = b""
            if not b:
                break
            # Queue the parsed copy first, so a request is always seen before its answer.
            try:
                buf += b
                if b"\n" in buf:
                    *lines, buf = buf.split(b"\n")
                    for line in lines:
                        q.put((tag, line))
                if len(buf) > 64 << 20:
                    buf = b""
            except Exception:
                buf = b""
            try:
                dst.write(b)
                dst.flush()
            except (OSError, ValueError):
                pass
            if tag == "out":
                state["stdout_bytes"] += len(b)
        if tag == "in":
            try:
                dst.close()
            except Exception:
                pass

    def pump_err():
        """Tee the child's stderr to ours and keep its last line."""
        buf = b""
        fd = child.stderr.fileno()
        while True:
            try:
                b = os.read(fd, 65536)
            except OSError:
                b = b""
            if not b:
                break
            try:
                sys.stderr.buffer.write(b)
                sys.stderr.buffer.flush()
            except Exception:
                pass
            buf = (buf + b)[-8192:]
            lines = [x for x in buf.decode("utf-8", "replace").splitlines() if x.strip()]
            if lines:
                state["last_err"] = lines[-1].strip()

    def parse():
        while True:
            tag, line = q.get()
            if tag is None:
                return
            try:
                m = json.loads(line)
            except Exception:
                continue
            try:
                handle(tag, m)
            except Exception:
                pass

    def handle(tag, m):
        if not isinstance(m, dict):
            return
        if tag == "in" and m.get("method") in ("tools/call", "initialize") and "id" in m:
            params = m.get("params") or {}
            pending[m["id"]] = (m["method"], params, time.time())
        elif tag == "out" and m.get("id") in pending and "method" not in m:
            method, params, t0 = pending.pop(m["id"])
            if method == "initialize":
                client = params.get("clientInfo") or {}
                server = (m.get("result") or {}).get("serverInfo") or {}
                log.emit({"type": "hello",
                          "client": {"name": str(client.get("name", ""))[:80], "version": str(client.get("version", ""))[:40]},
                          "server": {"name": str(server.get("name", ""))[:80], "version": str(server.get("version", ""))[:40]}})
                return
            if "error" in m:
                ev = {"type": "call", "tool": params.get("name"), "args": events.cap_args(params.get("arguments"), params.get("name")),
                      "ms": round((time.time() - t0) * 1000, 1), "ok": False, "error": "rpc_error",
                      "touched": [], "n_touched": 0, "write": None}
            else:
                ev = events.call_event(params.get("name"), params.get("arguments") or {}, m.get("result"),
                                       (time.time() - t0) * 1000)
            log.emit(ev)

    parser = threading.Thread(target=parse, daemon=True)
    parser.start()
    t_in = threading.Thread(target=pump, args=(sys.stdin.buffer, child.stdin, "in"), daemon=True)
    t_out = threading.Thread(target=pump, args=(child.stdout, sys.stdout.buffer, "out"))
    t_err = threading.Thread(target=pump_err)
    t_in.start()
    t_out.start()
    t_err.start()
    t_out.join()
    rc = child.wait()
    t_err.join(timeout=2)
    q.put((None, None))
    parser.join(timeout=2)
    if state["stdout_bytes"] == 0 and rc != 0:
        log.emit({"type": "start_failed", "exit": rc, "message": state["last_err"][:500]})
    else:
        log.emit({"type": "end", "exit": rc})
    log.close()
    sys.exit(rc)


if __name__ == "__main__":
    main()
