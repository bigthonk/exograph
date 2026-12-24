"""A throwaway Exograph root over fixture vaults."""

import contextlib
import hashlib
import os
import shutil
import subprocess
import tempfile

FIXTURE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixture")
WHITE = "\t\n\x0b\x0c\r \x85\xa0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000"


def id_of(text):
    """Contract 4.4: of the text after the marker, without space at its end, which is what Unicode
    calls white space. Python strips four control characters more."""
    return hashlib.sha256(text.strip(WHITE).removeprefix("- ").encode()).hexdigest()[:12]


@contextlib.contextmanager
def fixture_root(binary, source=FIXTURE):
    """Copies `source` to a temporary root, indexes it, and removes it at the end."""
    with tempfile.TemporaryDirectory(prefix="current-answer-") as directory:
        root = os.path.join(directory, "root")
        shutil.copytree(source, root)
        subprocess.run([binary, "sync", "--root", root, "--no-fetch"],
                       check=True, stdout=subprocess.DEVNULL)
        yield root
