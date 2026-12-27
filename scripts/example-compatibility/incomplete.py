#!/usr/bin/env python3
"""Control for the matrix. Advertise call, but give it an unusable reply."""
import sys

if sys.argv[1:] == ["--version"]:
    print("exograph 0.0.0-fixture")
elif sys.argv[1:] == ["--help"]:
    print("Usage:\n  exograph call --root <dir> <tool>")
elif sys.argv[1:2] == ["call"]:
    print("{}")
else:
    sys.exit(2)
