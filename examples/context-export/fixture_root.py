"""A throwaway Exograph root over the fixture vaults."""

import contextlib
import os
import shutil
import subprocess
import tempfile

FIXTURE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixture")
NOTE = os.path.join("vaults", "team", "survey", "projects", "tern.md")


def sync(binary, root):
    subprocess.run([binary, "sync", "--root", root, "--no-fetch"], check=True,
                   stdout=subprocess.DEVNULL)


@contextlib.contextmanager
def fixture_root(binary):
    """Copies the fixture to a temporary root, indexes it, and removes it at the end."""
    with tempfile.TemporaryDirectory(prefix="context-export-") as directory:
        root = os.path.join(directory, "root")
        shutil.copytree(FIXTURE, root)
        sync(binary, root)
        yield root
