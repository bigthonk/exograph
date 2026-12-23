"""Run one existing Python evaluation, checking its subprocess launches."""

import os
from pathlib import Path
import runpy
import sys


def identity(binary):
    stat = os.stat(binary)
    return stat.st_dev, stat.st_ino, stat.st_mtime_ns, stat.st_size


def main():
    binary, script, *args = sys.argv[1:]
    launches = 0
    selected = identity(binary)
    rejected = []

    def check(event, fields):
        nonlocal launches
        if event == "subprocess.Popen":
            executable = os.fsdecode(fields[0])
            if executable == "git":
                return
            if executable == binary and identity(binary) == selected:
                launches += 1
            else:
                rejected.append(executable)
                raise RuntimeError(f"unexpected executable {executable!r}, selected {binary!r}")

    sys.addaudithook(check)
    sys.path.insert(0, str(Path(script).parent))
    sys.argv = [script, *args]
    try:
        runpy.run_path(script, run_name="__main__")
    except SystemExit as exc:
        if exc.code:
            raise
    if rejected:
        raise RuntimeError(f"unexpected executable {rejected[0]!r}")
    if not launches:
        raise RuntimeError("evaluation did not launch the selected binary")


if __name__ == "__main__":
    main()
