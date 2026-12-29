"""Find the imports that a case's copy cannot satisfy, without running anything.

check.py runs a case from a folder that holds only the files the case names. A
file there can import a module that the checkout has and the copy lacks. This
reads the `import` and `from` statements of every named `.py` file, wherever
they stand in a file. It looks for each module beside the importing file and in
the folders that the case lists as put on `sys.path`, and what it finds there
has to be copied. The order of the folders is not modelled, so every match
counts. A module that none of them has passes if its first name is one of the
standard library, and is a fault otherwise.

Not read: `sys.path` itself, which is why a case lists its folders, and
anything that loads code without an import statement.
"""
import ast
from pathlib import PurePosixPath
import sys


def below(repo, folder, parts):
    """The files that a dotted name loads from a folder, or None if the first name is not there."""
    needed = []
    for depth, part in enumerate(parts):
        package, module = folder / part / "__init__.py", folder / (part + ".py")
        if (repo / package).is_file():
            needed.append(package)
        elif (repo / module).is_file():
            return [*needed, module]
        elif not (repo / folder / part).is_dir():
            # The last name of a `from` statement need not be a module.
            return needed if depth else None
        folder = folder / part
    return needed


def faults(repo, names, folders=()):
    """List (path, reason) for each import that a copy of only these files leaves open.

    The path is what is not copied, or else the file that the reason is about.
    """
    found = {}
    for name in names:
        if not name.endswith(".py"):
            continue
        try:
            tree = ast.parse((repo / name).read_bytes())
        except (SyntaxError, ValueError):
            found[name, "this Python cannot parse it"] = None
            continue
        here = PurePosixPath(name).parent
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                wanted = [(alias.name, None) for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                wanted = [(node.module or "", alias.name) for alias in node.names]
            else:
                continue
            level = getattr(node, "level", 0)
            # The dots of a relative import name one folder, and nothing else is searched.
            spots = (here, *here.parents)[level - 1:level] if level else (here, *map(PurePosixPath, folders))
            for module, member in wanted:
                shown = "." * level + module
                parts = [part for part in (*module.split("."), member) if part not in ("", None, "*")]
                hits = [hit for hit in (below(repo, spot, parts) for spot in spots) if hit is not None]
                if not hits and not level and parts[0] not in sys.stdlib_module_names:
                    reason = f"line {node.lineno} imports {shown}, which is in no folder of the case and not standard"
                    found[name, reason] = None
                for path in sum(hits, []):
                    if path.as_posix() not in names:
                        found[path.as_posix(), f"{name} line {node.lineno} imports {shown}"] = None
    return list(found)
