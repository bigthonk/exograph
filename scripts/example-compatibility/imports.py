"""Find the imports that a case's copy cannot satisfy, without running anything.

check.py runs a case from a folder that holds only the files the case names. A
file there can import a module that the checkout has and the copy lacks. This
reads the `import` and `from` statements of every named `.py` file, wherever
they stand in a file. It looks for each module beside the importing file and in
the folders that the case lists as put on `sys.path`, and what it finds there
has to be copied. The order of the folders is not modelled, so every match
counts. A module is `name.py` or a folder `name` with `__init__.py`: any other
folder of that name is no match.

A module that none of them has is a fault, unless its first name is one of the
standard library. Then it still is one if a file of that name is somewhere
below ROOTS or the top folders of the case and is not copied: a folder that the
list forgot may put it before the standard one. A listed folder in which no
import finds a module is reported too, apart from the faults (`unused`), so a
list with a wrong folder or one too many does not pass either.

Check direct additions to `sys.path` against the list too. A copied module
could otherwise hide a different one in a folder that the case forgot.
"""
import ast
import os
from pathlib import Path, PurePosixPath
import sys

# Searched for a file that could stand in for a standard module, besides the top folders of the case.
ROOTS = ("examples", "eval")


def below(repo, folder, parts):
    """The files that a dotted name loads from a folder, or None if the folder has no module of the first name."""
    needed = []
    for depth, part in enumerate(parts):
        package, module = folder / part / "__init__.py", folder / (part + ".py")
        if (repo / package).is_file():
            needed.append(package)
        elif (repo / module).is_file():
            return [*needed, module]
        elif not depth:
            # A folder without __init__.py is not taken for the module, whatever it holds.
            return None
        elif not (repo / folder / part).is_dir():
            # The last name of a `from` statement need not be a module.
            return needed
        folder = folder / part
    return needed


def modules(repo, roots):
    """Where each module name is defined below the roots, as name.py or name/__init__.py."""
    index = {}
    for root in sorted(roots):
        for folder, inner, files in os.walk(Path(repo, root)):
            inner.sort()
            folder = PurePosixPath(Path(folder).relative_to(repo).as_posix())
            for file in sorted(files):
                if file.endswith(".py"):
                    index.setdefault(folder.name if file == "__init__.py" else file[:-3], []).append(folder / file)
    return index


def path_value(node, paths):
    """Read just the file-relative path expressions used by the cases. Never run them."""
    match node:
        case ast.Name(id=name):
            return paths[name]
        case ast.Call(func=ast.Name(id="Path" | "str"), args=[arg], keywords=[]):
            return path_value(arg, paths)
        case ast.Call(func=ast.Attribute(value=arg, attr="resolve"), args=[], keywords=[]):
            return path_value(arg, paths)
        case ast.Attribute(value=arg, attr="parent"):
            return path_value(arg, paths).parent
        case ast.Subscript(value=ast.Attribute(value=arg, attr="parents"), slice=ast.Constant(value=int(i))):
            return path_value(arg, paths).parents[i]
        case ast.BinOp(left=arg, op=ast.Div(), right=ast.Constant(value=str(part))):
            return path_value(arg, paths) / part
        case ast.Call(func=ast.Attribute(value=ast.Attribute(value=ast.Name(id="os"), attr="path"),
                                         attr=method), args=args, keywords=[]):
            match method, args:
                case "abspath", [arg]:
                    return path_value(arg, paths)
                case "dirname", [arg]:
                    return path_value(arg, paths).parent
                case "join", [arg, ast.Constant(value=str(part))]:
                    return path_value(arg, paths) / part
    raise ValueError


def additions(tree, name, references):
    """Yield (line, folder) for direct sys.path additions, or None for unknown uses."""
    paths = {"__file__": PurePosixPath(name)}
    for stmt in tree.body:
        match stmt:
            case ast.Assign(targets=[ast.Name(id=key)], value=value):
                try:
                    paths[key] = path_value(value, paths)
                except (KeyError, ValueError, IndexError):
                    paths.pop(key, None)
                continue
            case ast.Expr(value=ast.Call(func=ast.Attribute(value=target, attr="insert"), args=[_, arg])):
                values = [arg]
            case ast.Expr(value=ast.Call(func=ast.Attribute(value=target, attr="append"), args=[arg])):
                values = [arg]
            case ast.Assign(targets=[ast.Subscript(value=target, slice=ast.Slice())], value=ast.List(elts=values)):
                pass
            case _:
                continue
        if target not in references:
            continue
        del references[target]
        for value in values:
            try:
                yield stmt.lineno, path_value(value, paths)
            except (KeyError, ValueError, IndexError):
                yield stmt.lineno, None
    for node in references:
        yield node.lineno, None


def read(repo, names, folders=(), *, require_added=False):
    """Check imports and unused folders. For a complete case, also require each folder to be added."""
    found = {}
    unlisted = {}
    added = set()
    index = None
    unused = dict.fromkeys(map(PurePosixPath, folders))
    for name in names:
        if not name.endswith(".py"):
            continue
        try:
            tree = ast.parse((repo / name).read_bytes())
        except (SyntaxError, ValueError):
            found[name, "this Python cannot parse it"] = None
            continue
        here = PurePosixPath(name).parent
        references = {}
        for node in ast.walk(tree):
            if (isinstance(node, ast.Attribute) and node.attr == "path"
                    and isinstance(node.value, ast.Name) and node.value.id == "sys"):
                references[node] = None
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
                hits = {spot: hit for spot in spots if (hit := below(repo, spot, parts)) is not None}
                if not level:
                    for spot in hits:
                        # Its own folder is searched for a file anyway and needs no listing.
                        if spot != here:
                            unused.pop(spot, None)
                if not hits and not level and parts[0] not in sys.stdlib_module_names:
                    reason = f"line {node.lineno} imports {shown}, which is in no folder of the case and not standard"
                    found[name, reason] = None
                elif not hits and not level:
                    if index is None:
                        tops = [*(PurePosixPath(path).parent for path in names), *map(PurePosixPath, folders)]
                        # Never a folder outside the checkout, whatever the list says.
                        inside = {top.parts[0] for top in tops if top.parts[:1] not in ((), ("/",), ("..",))}
                        index = modules(repo, {*ROOTS, *inside})
                    for path in index.get(parts[0], ()):
                        if path.as_posix() not in names:
                            reason = (f"{name} line {node.lineno} imports {shown}, a standard name"
                                      " that this file outside the folders of the case has too")
                            found[path.as_posix(), reason] = None
                for path in sum(hits.values(), []):
                    if path.as_posix() not in names:
                        found[path.as_posix(), f"{name} line {node.lineno} imports {shown}"] = None
        if references:
            for line, folder in additions(tree, name, references):
                if folder is None:
                    unlisted[name, f"cannot check sys.path at line {line}"] = None
                elif folder != here:
                    added.add(folder)
                    if folder.as_posix() not in folders:
                        unlisted[folder.as_posix(), f"{name} line {line} adds an unlisted folder to sys.path"] = None
    if require_added:
        for folder in map(PurePosixPath, folders):
            if folder not in added:
                unused[folder] = None
    # Prefer a specific broken import when it already explains a stale folder list.
    return list(found or unlisted), [folder.as_posix() for folder in unused]


def faults(repo, names, folders=()):
    """List (path, reason) for each import that a copy of only these files leaves open.

    The path is what is not copied, or else the file that the reason is about.
    """
    return read(repo, names, folders)[0]


def unused(repo, names, folders):
    """The listed folders from which no file outside them imports a module: the list is wrong there."""
    return read(repo, names, folders)[1]
