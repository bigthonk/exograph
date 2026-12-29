"""Find the imports that a case's copy cannot satisfy, without running anything.

check.py runs a case from a folder that holds only the files the case names. A
file there can import a module that the checkout has and the copy lacks. This
reads the `import` and `from` statements of the named `.py` files, wherever
they stand in a file, and looks each module up the way the checkout would: in
the folder of every named Python file and in every folder one of them puts on
`sys.path`. The order of those folders is not modelled, so every match has to be
copied. That can ask for a file or a folder that Python would pass over.

What the reader meets and does not follow is a fault as well: see `added`,
`PLAIN`, `LOADERS`, `UNSEEN` and `each`. That part is a help and cannot be
complete: code can reach the import system in ways that no reader of statements
sees. Not seen at all: programs that a file starts, and files that are not
named `.py`.
"""
import ast
from collections import Counter
from functools import cache
from importlib.machinery import BuiltinImporter, FrozenImporter, PathFinder
import os
from pathlib import PurePosixPath
import sys
import sysconfig

ROOT = PurePosixPath(".")
# Modules that load code by a path or by a name held in a value.
LOADERS = {"builtins", "imp", "importlib", "pkgutil", "runpy", "site", "zipimport"}
# Names that import or run code which no statement shows, or change where a package looks.
UNSEEN = {"__builtins__", "__import__", "__path__", "eval", "exec"}
# The attributes of sys that a file may use freely. They do not lead to the import system.
PLAIN = {
    "__stderr__", "__stdin__", "__stdout__", "argv", "byteorder", "dont_write_bytecode", "exc_info",
    "executable", "exit", "flags", "getdefaultencoding", "getfilesystemencoding", "hexversion",
    "implementation", "maxsize", "platform", "stderr", "stdin", "stdout", "version", "version_info",
}
# Names that a path is written with as Python gives them. A file that binds one is not followed.
GIVEN = ("__file__", "str")
# The standard modules that a followed path or patch is written with. The reader takes
# them for what they are, so a module of the checkout under such a name is a fault.
WRITTEN = {"os", "pathlib", "unittest"}
# Where this Python keeps its standard library. Nothing else is searched for a standard module.
HOMES = sorted({home for home in (
    sysconfig.get_path("stdlib"), sysconfig.get_path("platstdlib"), sysconfig.get_config_var("DESTSHARED"),
    os.path.join(sys.base_prefix, sys.platlibdir, "python%d%d.zip" % sys.version_info[:2]),
) if home})


class Unfollowed(Exception):
    pass


def bindings(tree):
    """Yield (name, source, line) for every binding of a name, wherever it stands in a file.

    The source is the dotted name that an import binds, and None for any other binding.
    """
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            if not isinstance(node.ctx, ast.Load):
                yield node.id, None, node.lineno
        elif isinstance(node, ast.Import):
            for alias in node.names:
                first = alias.name.partition(".")[0]
                yield alias.asname or first, alias.name if alias.asname else first, node.lineno
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                source = None if node.level else f"{node.module}.{alias.name}"
                yield alias.asname or alias.name, source, node.lineno
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.ExceptHandler,
                               ast.MatchAs, ast.MatchStar)):
            yield node.name, None, node.lineno
        elif isinstance(node, ast.arg):
            yield node.arg, None, node.lineno
        elif isinstance(node, ast.MatchMapping):
            yield node.rest, None, node.lineno


def dotted(node, known):
    """The dotted name of what a name or an attribute of it is, by the imports of the file."""
    if isinstance(node, ast.Attribute):
        owner = dotted(node.value, known)
        return owner and f"{owner}.{node.attr}"
    return known.get(node.id) if isinstance(node, ast.Name) else None


def is_sys(node):
    return isinstance(node, ast.Name) and node.id == "sys"


def added(repo, name, tree):
    """Yield the folders a file puts on sys.path, then the line of each use that is not followed.

    Followed: `sys.path.insert(i, X)`, `sys.path.append(X)` and `sys.path[:0] = [X, ...]`.
    These only add folders. X is written from `__file__` with `str`, `Path`,
    `os.path.abspath`, `realpath`, `dirname` and `join`, `.resolve()`, `.absolute()`,
    `.parent`, `.parents[n]`, `/` and constant parts, and with names that the file binds
    once, at the top. `Path` and `os` have to be what the file imports under these names
    and nothing else, `str` and `__file__` must not be bound at all, and a file with
    `from ... import *` can bind any name, so no X in it is followed. A path through a
    symbolic link is not followed either. Every other use of `sys.path` is not followed.

    The name `sys` is followed as `sys.<attribute>` for the attributes in PLAIN, and in
    `patch.object(sys, "<one of them>", ...)` of unittest.mock. Any other appearance is
    not: another binding than `import sys`, the module under another name, `sys` as a
    value, an attribute named `sys` such as `os.sys`, and a string such as "sys.path",
    which names a patch.
    """
    sources, count, lines = {}, Counter(), []
    for bind, source, line in bindings(tree):
        if bind:
            sources.setdefault(bind, set()).add(source)
            count[bind] += 1
            if (bind == "sys" or "sys" in (source or "").split(".")) and (bind, source) != ("sys", "sys"):
                lines.append(line)
    known, assigned = {}, {}
    if "*" not in sources:
        known = {bind: min(found) for bind, found in sources.items() if len(found) == 1}
        known.update((given, given) for given in GIVEN if given not in sources)
        assigned = {target.id: node.value for node in tree.body if isinstance(node, ast.Assign)
                    for target in node.targets if isinstance(target, ast.Name) and count[target.id] == 1}

    def real(path):
        # resolve() and realpath() leave a path as it is written only where no part is a link.
        if any((repo / PurePosixPath(*path.parts[:end])).is_symlink() for end in range(1, len(path.parts) + 1)):
            raise Unfollowed
        return path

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
            # Only a plain relative path means the same to os.path and to pathlib.
            if below.is_absolute() or below == ROOT or ".." in below.parts or below.as_posix() != part.value:
                raise Unfollowed
            path = real(path / below)
        return path

    def place(node, seen=()):
        """The folder or file in the repository that a path expression names."""
        if isinstance(node, ast.Name) and node.id in assigned and node.id not in seen:
            return place(assigned[node.id], (*seen, node.id))
        if dotted(node, known) == "__file__":
            return real(PurePosixPath(name))

        def follow(inner):
            return place(inner, seen)

        if isinstance(node, ast.Attribute) and node.attr == "parent":
            return up(follow(node.value))
        if (isinstance(node, ast.Subscript) and isinstance(node.value, ast.Attribute)
                and node.value.attr == "parents" and isinstance(node.slice, ast.Constant)
                and type(node.slice.value) is int and node.slice.value >= 0):
            return up(follow(node.value.value), node.slice.value + 1)
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
            return down(follow(node.left), [node.right])
        if isinstance(node, ast.Call) and not node.keywords and node.args:
            call = dotted(node.func, known)
            first, rest = node.args[0], node.args[1:]
            if call in ("str", "pathlib.Path", "os.path.abspath", "os.path.realpath") and not rest:
                return follow(first)
            if call == "os.path.dirname" and not rest:
                return up(follow(first))
            if call == "os.path.join":
                return down(follow(first), rest)
        if (isinstance(node, ast.Call) and not node.keywords and not node.args
                and isinstance(node.func, ast.Attribute) and node.func.attr in ("resolve", "absolute")):
            return follow(node.func.value)
        raise Unfollowed

    fine, paths, entries = set(), {}, {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute):
            if not is_sys(node.value):
                if node.attr == "sys":
                    lines.append(node.lineno)
            elif node.attr in PLAIN:
                fine.add(id(node.value))
            elif node.attr == "path":
                paths[id(node.value)] = id(node)
        elif isinstance(node, ast.Call):
            if (dotted(node.func, known) == "unittest.mock.patch.object" and len(node.args) > 1
                    and isinstance(node.args[1], ast.Constant) and node.args[1].value in PLAIN):
                fine.add(id(node.args[0]))
            if isinstance(node.func, ast.Attribute) and not node.keywords:
                if node.func.attr == "insert" and len(node.args) == 2:
                    entries[id(node.func.value)] = node.args[1:]
                elif node.func.attr == "append" and len(node.args) == 1:
                    entries[id(node.func.value)] = node.args
        elif isinstance(node, ast.Assign):
            target = node.targets[0]
            # An empty slice at the front adds. Any other slice can take folders away.
            if (len(node.targets) == 1 and isinstance(target, ast.Subscript)
                    and isinstance(target.slice, ast.Slice) and ast.unparse(target.slice) in (":0", "0:0")
                    and isinstance(node.value, (ast.List, ast.Tuple))):
                entries[id(target.value)] = node.value.elts
        elif isinstance(node, ast.Constant):
            if isinstance(node.value, str) and node.value.startswith("sys."):
                if node.value[4:] not in PLAIN and node.value[4:].replace(".", "").isidentifier():
                    lines.append(node.lineno)
    for node in ast.walk(tree):
        if is_sys(node) and isinstance(node.ctx, ast.Load) and id(node) not in fine:
            try:
                if paths.get(id(node)) not in entries:
                    raise Unfollowed
                for entry in entries[paths[id(node)]]:
                    yield place(entry)
            except Unfollowed:
                lines.append(node.lineno)
    yield from sorted(set(lines))


@cache
def shipped(module):
    """How this Python would find a standard module of that dotted name, or None.

    Nothing is imported for it, and only the standard library is searched: not the
    path of this process, which can hold a folder or a file of the same name. Some
    standard modules are for other systems, and a package has only the modules it has.
    """
    parent, _, last = module.rpartition(".")
    if module == "os.path":
        return shipped(os.path.__name__)  # the one standard module that is no file of its package
    if parent:
        above = shipped(parent)
        if above is None or above.submodule_search_locations is None:
            return None
        return PathFinder.find_spec(module, list(above.submodule_search_locations))
    if module not in sys.stdlib_module_names:
        return None
    spec = PathFinder.find_spec(module, HOMES) or BuiltinImporter.find_spec(module) or FrozenImporter.find_spec(module)
    # A folder without __init__.py that is found under the name is not that module.
    return spec if spec and (spec.has_location or spec.origin in ("built-in", "frozen")) else None


def lookup(repo, folders, parts, name, top=False):
    """What Python loads for a dotted module name, and then one name from it, in these folders.

    The folders stand for one search path: the folders of a case, or those of a package
    without __init__.py, whose parts can lie in several of them. The answer is what the
    copy needs, files and folders, and whether the whole name is found at all.
    """
    head, rest = parts[0], parts[1:]
    needed, found, loose = [], False, []
    for folder in folders:
        package, module = folder / head, folder / (head + ".py")
        if (repo / package / "__init__.py").is_file():
            more, there = inside(repo, [package], rest, name, True)
            if there:
                needed += [package / "__init__.py", *more]
                found = True
        elif (repo / module).is_file():
            # A plain module has no submodules, and what it exports is not a file.
            if not rest:
                needed.append(module)
                found = True
        elif (repo / package).is_dir():
            loose.append(package)
    # A module comes before every package without __init__.py, wherever on the path the two
    # are, and a standard module that this Python has is on every path that only grows.
    # Whether another module is on the path of the importing file is not known.
    if loose and not (top and shipped(head)):
        more, there = inside(repo, loose, rest, name, False)
        if there:
            needed += more
            found = True
    return needed, found


def inside(repo, folders, parts, name, defines):
    """Go on below a package that lies in these folders. One with __init__.py can define names."""
    if parts:
        return lookup(repo, folders, parts, name)
    if name == "*" and defines:
        raise Unfollowed  # __all__ can name modules of the package
    if name in (None, "*"):
        # The package itself. Without __init__.py it is there when one of its folders is,
        # and which of them the path of the importing file has is not known.
        return ([], True) if defines else (list(folders), True)
    needed = []
    for folder in folders:
        for module in (folder / name / "__init__.py", folder / (name + ".py"), folder / name):
            if (repo / module).is_file() if module.suffix else (repo / module).is_dir():
                needed.append(module)
                break
    return needed, defines or bool(needed)


def faults(repo, names):
    """Yield (path, reason) for each import that a copy of only these files leaves open.

    The path is what is not copied, or else the file that the reason is about.
    """
    said = set()
    for fault in each(repo, names):
        if fault not in said:
            said.add(fault)
            yield fault


def each(repo, names):
    trees = {}
    for name in names:
        if name.endswith(".py"):
            try:
                trees[name] = ast.parse((repo / name).read_bytes())
            except (SyntaxError, ValueError):
                yield name, "this Python cannot parse it"
    folders = {PurePosixPath(name).parent for name in trees}
    for name, tree in trees.items():
        for entry in added(repo, name, tree):
            if isinstance(entry, int):
                yield name, f"line {entry} uses sys or sys.path in a way that is not followed"
            else:
                folders.add(entry)
    folders = sorted(folders)
    copied = {PurePosixPath(name) for name in names}
    copied.update(folder for name in names for folder in PurePosixPath(name).parents)
    for name, tree in trees.items():
        here = PurePosixPath(name).parents
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                wanted = [(alias.name, 0, None) for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                wanted = [(node.module or "", node.level, alias.name) for alias in node.names]
            else:
                used = node.id if isinstance(node, ast.Name) else getattr(node, "attr", None)
                if used in UNSEEN and (isinstance(node, ast.Name) or used.startswith("__")):
                    yield name, f"line {node.lineno} uses {used}, which is not followed"
                continue
            for module, level, member in wanted:
                shown = "." * level + module
                parts = module.split(".") if module else []
                if not level and parts[0] in LOADERS or member in UNSEEN:
                    yield name, f"line {node.lineno} imports {shown}, which can load modules unseen"
                    continue
                try:
                    if not level:
                        needed, found = lookup(repo, folders, parts, member, True)
                        if found and parts[0] in WRITTEN:
                            yield name, f"line {node.lineno} imports {shown} from the checkout, not the standard one"
                        # Whether a module with code defines the name is not looked at.
                        found = found or shipped(module) is not None
                    elif all((repo / folder / "__init__.py").is_file() for folder in here[:level]):
                        needed, found = inside(repo, here[level - 1:level], parts, member, True)
                        # In the copy too, the file has to be in the packages that the dots count.
                        needed += [folder / "__init__.py" for folder in here[:level]]
                    else:
                        # The parts of a package without __init__.py can lie in several folders.
                        yield name, f"line {node.lineno} imports {shown} from a folder without __init__.py"
                        continue
                except Unfollowed:
                    yield name, f"line {node.lineno} imports * from the package {shown}"
                    continue
                if not found:
                    what = shown if member in (None, "*") else f"{member} from {shown}"
                    yield name, f"line {node.lineno} imports {what}, which no folder of the case has"
                for hit in sorted(set(needed)):
                    if hit not in copied:
                        yield hit.as_posix(), f"{name} line {node.lineno} imports {shown}"
