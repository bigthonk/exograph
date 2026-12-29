"""Find the imports that a case's copy cannot satisfy, without running anything.

check.py runs a case from a folder that holds only the files the case names. A
file there can import a module that the checkout has and the copy lacks. This
reads the `import` and `from` statements of the named `.py` files, wherever
they stand in a file, and looks each module up the way the checkout would: in
the folder of every named Python file and in every folder one of them puts on
`sys.path`. The order of those folders is not modelled, so every match has to be
copied. That can ask for a file or a folder that Python would pass over.

What is not followed is a fault as well: see `added`, `LOADERS`, `UNSEEN` and
`faults`. Not seen at all: programs that a file starts, and files that are not
named `.py`.
"""
import ast
from collections import Counter
from functools import cache
from importlib.util import find_spec
from pathlib import PurePosixPath
import sys

ROOT = PurePosixPath(".")
# Modules that load code by a path or by a name held in a value.
LOADERS = {"imp", "importlib", "pkgutil", "runpy", "site", "zipimport"}
# Names that import or run code which no statement shows.
UNSEEN = {"__import__", "eval", "exec"}


class Unfollowed(Exception):
    pass


def place(node, name, assigned, seen=()):
    """The folder or file in the repository that a path expression names."""
    if isinstance(node, ast.Name):
        if node.id == "__file__":
            return PurePosixPath(name)
        if node.id in assigned and node.id not in seen:
            return place(assigned[node.id], name, assigned, (*seen, node.id))
        raise Unfollowed

    def follow(inner):
        return place(inner, name, assigned, seen)

    def up(path, levels=1):
        for _ in range(levels):
            if path == ROOT:
                raise Unfollowed
            path = path.parent
        return path

    def down(path, parts):
        for part in parts:
            if not isinstance(part, ast.Constant) or not isinstance(part.value, str):
                raise Unfollowed
            below = PurePosixPath(part.value)
            if below.is_absolute() or ".." in below.parts:
                raise Unfollowed
            path = path / below
        return path

    if isinstance(node, ast.Attribute) and node.attr == "parent":
        return up(follow(node.value))
    if (isinstance(node, ast.Subscript) and isinstance(node.value, ast.Attribute)
            and node.value.attr == "parents" and isinstance(node.slice, ast.Constant)
            and type(node.slice.value) is int and node.slice.value >= 0):
        return up(follow(node.value.value), node.slice.value + 1)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
        return down(follow(node.left), [node.right])
    if isinstance(node, ast.Call) and not node.keywords and node.args:
        call = ast.unparse(node.func)
        first, rest = node.args[0], node.args[1:]
        if call in ("str", "Path", "pathlib.Path", "os.fspath", "os.path.abspath",
                    "os.path.realpath") and not rest:
            return follow(first)
        if call == "os.path.dirname" and not rest:
            return up(follow(first))
        if call == "os.path.join":
            return down(follow(first), rest)
    if (isinstance(node, ast.Call) and not node.keywords and not node.args
            and isinstance(node.func, ast.Attribute) and node.func.attr in ("resolve", "absolute")):
        return follow(node.func.value)
    raise Unfollowed


def added(tree, name):
    """Yield the folders a file puts on sys.path, then the line of each use that is not followed.

    Followed: `sys.path.insert(i, X)`, `sys.path.append(X)` and `sys.path[a:b] = [X, ...]`,
    where X is written from `__file__`, constant parts and names that the file binds
    once, at the top. Every other use of `sys.path` is not followed. Neither is `sys`
    under another name: bound by anything but `import sys`, read as an attribute such
    as `os.sys`, asked for `sys.__dict__` or another such attribute, named in the
    string "sys.path", or used as a value. The one value use that is followed is
    `patch.object(sys, "argv", ...)` and the like: an argument of a call that also
    names an attribute as a constant other than "path".
    """
    bound = Counter()  # every way a file can bind a name, counted per name
    lines = []
    owned, passed, entries = set(), set(), {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            binds = [] if isinstance(node.ctx, ast.Load) else [node.id]
        elif isinstance(node, ast.Import):
            binds = [alias.asname or alias.name.partition(".")[0] for alias in node.names]
            if any((alias.name == "sys") != (bind == "sys") for alias, bind in zip(node.names, binds)):
                lines.append(node.lineno)
            binds = [bind for bind in binds if bind != "sys"]
        elif isinstance(node, ast.ImportFrom):
            binds = [alias.asname or alias.name for alias in node.names]
            if node.module == "sys" and not node.level and {"path", "*"} & {a.name for a in node.names}:
                lines.append(node.lineno)
        elif isinstance(node, ast.alias):
            binds = []  # counted with its statement above
        else:
            # Functions, classes, parameters, `except ... as` and match patterns.
            binds = [value for value in (getattr(node, field, None) for field in ("name", "arg", "rest"))
                     if isinstance(value, str)]
        bound.update(binds)
        if "sys" in binds:
            lines.append(node.lineno)
        if isinstance(node, ast.Attribute):
            owned.add(id(node.value))
            if node.attr == "sys" or node.attr.startswith("__") and ast.unparse(node.value) == "sys":
                lines.append(node.lineno)
        elif isinstance(node, ast.Constant) and node.value == "sys.path":
            lines.append(node.lineno)
        elif isinstance(node, ast.Call):
            given = [*node.args, *(keyword.value for keyword in node.keywords)]
            named = {value.value for value in given
                     if isinstance(value, ast.Constant) and isinstance(value.value, str)}
            if named and "path" not in named:
                passed.update(id(value) for value in given)
            if isinstance(node.func, ast.Attribute) and not node.keywords:
                if node.func.attr == "insert" and len(node.args) == 2:
                    entries[id(node.func.value)] = node.args[1:]
                elif node.func.attr == "append" and len(node.args) == 1:
                    entries[id(node.func.value)] = node.args
        elif (isinstance(node, ast.Assign) and len(node.targets) == 1
              and isinstance(node.targets[0], ast.Subscript)
              and isinstance(node.targets[0].slice, ast.Slice)
              and isinstance(node.value, (ast.List, ast.Tuple))):
            entries[id(node.targets[0].value)] = node.value.elts
    assigned = {target.id: node.value for node in tree.body if isinstance(node, ast.Assign)
                for target in node.targets if isinstance(target, ast.Name) and bound[target.id] == 1}
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id == "sys":
            if isinstance(node.ctx, ast.Load) and id(node) not in owned | passed:
                lines.append(node.lineno)
        elif (isinstance(node, ast.Attribute) and node.attr == "path"
              and isinstance(node.value, ast.Name) and node.value.id == "sys"):
            try:
                if id(node) not in entries:
                    raise Unfollowed
                for entry in entries[id(node)]:
                    yield place(entry, name, assigned)
            except Unfollowed:
                lines.append(node.lineno)
    yield from sorted(set(lines))


@cache
def standard(module):
    """Whether this Python has the standard module of that name. Some are for other systems."""
    try:
        return module in sys.stdlib_module_names and find_spec(module) is not None
    except (ImportError, ValueError):
        return False


def provided(repo, folder, parts, names):
    """What Python loads below one folder for a dotted module name.

    None means the whole name is not there. Otherwise the answer is whether the
    name starts at a package without __init__.py, and what the copy needs: the
    files to load, and the folder of each package without __init__.py, which a
    copy has when it has a file below.
    """
    found = []
    loose = False
    for index, part in enumerate(parts):
        if (repo / folder / part / "__init__.py").is_file():
            folder = folder / part
            found.append(folder / "__init__.py")
        elif (repo / folder / (part + ".py")).is_file():
            # A plain module has no submodules, and what it exports is not a file.
            return None if parts[index + 1:] else (loose, [*found, folder / (part + ".py")])
        elif (repo / folder / part).is_dir():
            folder = folder / part
            found.append(folder)
            loose = loose or not index
        else:
            return None
    # `from package import name` loads a module of that name if there is one. Only a
    # package with __init__.py can define the name itself. It may do so even where a
    # folder has the name, and then that folder is asked for too.
    defines = (repo / folder / "__init__.py").is_file()
    for part in names:
        if part == "*":
            raise Unfollowed  # __all__ can name modules of the package
        for module in (folder / part / "__init__.py", folder / (part + ".py")):
            if (repo / module).is_file():
                found.append(module)
                break
        else:
            if (repo / folder / part).is_dir():
                found.append(folder / part)
            elif not defines:
                return None
    return loose, found


def faults(repo, names):
    """Yield (path, reason) for each import that a copy of only these files leaves open.

    The path is what is not copied, or else the file that the reason is about.
    """
    trees = {}
    for name in names:
        if name.endswith(".py"):
            try:
                trees[name] = ast.parse((repo / name).read_bytes())
            except (SyntaxError, ValueError):
                yield name, "this Python cannot parse it"
    folders = {PurePosixPath(name).parent for name in trees}
    for name, tree in trees.items():
        for entry in added(tree, name):
            if isinstance(entry, int):
                yield name, f"line {entry} uses sys or sys.path in a way that is not followed"
            else:
                folders.add(entry)
    copied = {PurePosixPath(name) for name in names}
    copied.update(folder for name in names for folder in PurePosixPath(name).parents)
    for name, tree in trees.items():
        here = PurePosixPath(name).parents
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                wanted = [(alias.name, 0, []) for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                wanted = [(node.module or "", node.level, [alias.name for alias in node.names])]
            else:
                used = node.id if isinstance(node, ast.Name) else getattr(node, "attr", None)
                if used in UNSEEN and (isinstance(node, ast.Name) or used == "__import__"):
                    yield name, f"line {node.lineno} uses {used}, which is not followed"
                continue
            for module, level, members in wanted:
                shown = "." * level + module
                parts = module.split(".") if module else []
                where = folders
                if level:
                    # The parts of a package without __init__.py can lie in several folders.
                    if not all((repo / folder / "__init__.py").is_file() for folder in here[:level]):
                        yield name, f"line {node.lineno} imports {shown} from a folder without __init__.py"
                        continue
                    where = here[level - 1:level]
                elif parts[0] in LOADERS:
                    yield name, f"line {node.lineno} imports {shown}, which can load modules unseen"
                    continue
                try:
                    matches = [match for match in (provided(repo, folder, parts, members)
                                                   for folder in where) if match is not None]
                except Unfollowed:
                    yield name, f"line {node.lineno} imports * from the package {shown}"
                    continue
                # A module comes before every package without __init__.py, wherever on the
                # path the two are, and a standard module is always on the path. Whether
                # another module is on the path of this file is not known, so then both count.
                if not level and standard(parts[0]):
                    matches = [(loose, found) for loose, found in matches if not loose]
                if not matches and (level or parts[0] not in sys.stdlib_module_names):
                    yield name, f"line {node.lineno} imports {shown}, which no folder of the case has"
                for hit in sorted({hit for _, found in matches for hit in found}):
                    if hit not in copied:
                        yield hit.as_posix(), f"{name} line {node.lineno} imports {shown}"
