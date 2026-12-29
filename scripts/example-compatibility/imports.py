"""Find the imports that a case's copy cannot satisfy, without running anything.

check.py runs a case from a folder that holds only the files the case names. A
file there can import a module that the checkout has and the copy lacks. This
reads the `import` and `from` statements of the named Python files, wherever
they stand in a file, and looks each module up the way the checkout would: in
the folder of every named Python file and in every folder one of them puts on
`sys.path`. The order of those folders is not modelled, so every match has to be
copied. Imports made by other means, such as `importlib`, are not seen.
"""
import ast
from pathlib import PurePosixPath
import sys

ROOT = PurePosixPath(".")


class Unfollowed(Exception):
    pass


def place(node, name, assigned, seen=()):
    """The folder or file in the repository that a path expression names."""
    if isinstance(node, ast.Name):
        if node.id == "__file__":
            return PurePosixPath(name)
        if isinstance(assigned.get(node.id), ast.AST) and node.id not in seen:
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
    """Yield the folders a file puts on sys.path, or the line of a use that is not followed."""
    assigned = {}
    for node in tree.body:
        targets = node.targets if isinstance(node, ast.Assign) else []
        for target in targets:
            if isinstance(target, ast.Name):
                # A name bound twice has no one value to follow.
                assigned[target.id] = None if target.id in assigned else node.value
    entries = {}
    for node in ast.walk(tree):
        path = None
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            path = node.func.value
            if node.func.attr == "insert" and len(node.args) == 2 and not node.keywords:
                entries[id(path)] = node.args[1:]
            elif node.func.attr == "append" and len(node.args) == 1 and not node.keywords:
                entries[id(path)] = node.args
        elif (isinstance(node, ast.Assign) and len(node.targets) == 1
              and isinstance(node.targets[0], ast.Subscript)
              and isinstance(node.targets[0].slice, ast.Slice)
              and isinstance(node.value, (ast.List, ast.Tuple))):
            entries[id(node.targets[0].value)] = node.value.elts
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Attribute) and node.attr == "path"
                and isinstance(node.value, ast.Name) and node.value.id == "sys"):
            continue
        try:
            if id(node) not in entries:
                raise Unfollowed
            for entry in entries[id(node)]:
                yield place(entry, name, assigned)
        except Unfollowed:
            yield node.lineno


def provided(repo, folder, parts, names):
    """The files below one folder that Python loads for a dotted module name."""
    found = []
    for part in parts:
        if (repo / folder / part / "__init__.py").is_file():
            folder = folder / part
            found.append(folder / "__init__.py")
        elif (repo / folder / (part + ".py")).is_file():
            return [*found, folder / (part + ".py")]
        elif (repo / folder / part).is_dir():
            folder = folder / part  # a package without __init__.py
        else:
            return found
    # `from package import name` loads a module of that name if there is one.
    for part in names:
        for module in (folder / (part + ".py"), folder / part / "__init__.py"):
            if (repo / module).is_file():
                found.append(module)
    return found


def faults(repo, names):
    """Yield (path, reason) for each import that a copy of only these files leaves open.

    The path is the module that is not copied, or else the file that the reason is about.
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
                yield name, f"line {entry} uses sys.path in a way that is not followed"
            else:
                folders.add(entry)
    copied = {PurePosixPath(name) for name in names}
    for name, tree in trees.items():
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                wanted = [(alias.name, 0, []) for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                wanted = [(node.module or "", node.level, [alias.name for alias in node.names])]
            else:
                continue
            for module, level, members in wanted:
                shown = "." * level + module
                parts = module.split(".") if module else []
                where = folders
                if level:
                    here = PurePosixPath(name).parents
                    where = [here[level - 1]] if level <= len(here) else []
                hits = sorted({hit for folder in where
                               for hit in provided(repo, folder, parts, members)})
                if not hits and (level or parts[0] not in sys.stdlib_module_names):
                    yield name, f"line {node.lineno} imports {shown}, which no folder of the case has"
                for hit in hits:
                    if hit not in copied:
                        yield hit.as_posix(), f"{name} line {node.lineno} imports {shown}"
