"""A throwaway Exograph root over fixture vaults."""

import contextlib
import os
import shutil
import subprocess
import tempfile

FIXTURE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixture")


@contextlib.contextmanager
def fixture_root(binary, source=FIXTURE):
    """Copies `source` to a temporary root, indexes it, and removes it at the end."""
    with tempfile.TemporaryDirectory(prefix="current-answer-") as directory:
        root = os.path.join(directory, "root")
        shutil.copytree(source, root)
        subprocess.run([binary, "sync", "--root", root, "--no-fetch"],
                       check=True, stdout=subprocess.DEVNULL)
        yield root
