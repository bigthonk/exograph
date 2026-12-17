"""Eval set 3: the code questions (design groups E and F) and the set-2 code regression
sample, with every answer from system git, Python's `ast` over the checkouts, or regular
expressions over Go files at a commit. Called by `questions.py --set3 <org dir>`.

Python call graphs: a node is a top-level function or a method of a top-level class
(`<module>.<function>` or `<module>.<Class>.<method>`, the module relative to the
package, `sansio.app` for `src/flask/sansio/app.py`). Calls inside nested functions count
for the function that holds them. Two graphs are built:

- the *name* graph: a call `x(...)` or `<anything>.x(...)` is an edge to every node
  named x. It over-approximates: it has every edge the code could have.
- the *resolved* graph: an edge only when the callee is certain: `x(...)` to a function
  of the same module or one imported by name from the package, `self.x(...)` to the
  method found first along the class's bases inside the package, and `mod.x(...)` where
  `mod` is a module of the package imported by name. It under-approximates: it has
  only edges that are certain.

A question is kept only when both graphs give the same answer, so an edge the resolver
cannot see can never make an oracle wrong. Go: top-level `func` declarations by regular
expression, bodies by brace matching from the `func` line to the first line that is `}`.
"""
import ast, collections, json, os, random, re, subprocess

PKG = {"click": "src/click", "flask": "src/flask", "werkzeug": "src/werkzeug", "jinja": "src/jinja2",
       "markupsafe": "src/markupsafe", "itsdangerous": "src/itsdangerous"}
PATHS = "Answer with paths written as <repository>/<path inside it>."
QUAL = ("Answer with names written as <module>.<Class>.<method> or <module>.<function>, the module "
        "relative to the package (core.Command.main, not click.core.Command.main).")
GO_FUNC = re.compile(r"^func (?:\(\s*\w*\s*\*?(\w+)(?:\[[^\]]*\])?\s*\) )?([A-Za-z_]\w*)\s*[\[(]", re.M)
NOT_TEST = r"_test\.go$|(^|/)testdata/"  # Go: what `go test` treats as tests


class Git:
    def __init__(self, root):
        self.root = root
        self._cache = {}

    def __call__(self, repo, *args):
        k = (repo,) + args
        if k not in self._cache:
            self._cache[k] = subprocess.run(["git", "-C", os.path.join(self.root, repo)] + list(args), check=True,
                                            capture_output=True, text=True, errors="replace").stdout
        return self._cache[k]

    def files(self, repo, rev="HEAD"):
        return self(repo, "ls-tree", "-r", "--name-only", rev).splitlines()

    def show(self, repo, rev, path):
        return self(repo, "show", "%s:%s" % (rev, path))

    def exists(self, repo, rev, path):
        return subprocess.run(["git", "-C", os.path.join(self.root, repo), "cat-file", "-e", "%s:%s" % (rev, path)],
                              capture_output=True).returncode == 0


# ---------------------------------------------------------------- Python

class PyRepo:
    """The defs and both call graphs of one Python package at a revision."""

    def __init__(self, git, repo, rev="HEAD"):
        self.repo, self.rev = repo, rev
        pkg = PKG[repo]
        self.nodes = collections.OrderedDict()    # qual -> {"module", "cls", "name", "file", "node", "calls"}
        self.classes = {}                         # module.Class -> (base names, {method: qual})
        self.top = collections.defaultdict(dict)  # module -> {name: qual} for top-level functions
        self.imports = collections.defaultdict(dict)  # module -> {local name: (module, name)}
        self.all_defs = collections.Counter()     # simple name -> number of defs anywhere, nested included
        self.files = {}
        for f in git.files(repo, rev):
            if not f.startswith(pkg + "/") or not f.endswith(".py"):
                continue
            mod = f[len(pkg) + 1:-3].replace("/", ".")
            if mod.endswith("__init__"):
                mod = mod[:-9] or "__init__"
            try:
                tree = ast.parse(git.show(repo, rev, f))
            except SyntaxError:
                continue
            self.files[mod] = f
            self.load(mod, f, tree)

    def load(self, mod, f, tree):
        for n in ast.walk(tree):
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                self.all_defs[n.name] += 1
        is_init = f.endswith("__init__.py")
        here = ([] if mod == "__init__" else mod.split(".")) if is_init else mod.split(".")[:-1]
        pkgname = PKG[self.repo].split("/")[-1]
        for n in tree.body:
            if isinstance(n, ast.ImportFrom):
                if n.level:
                    base = here[:len(here) - (n.level - 1)] if n.level > 1 else here
                    src = ".".join(base + ([n.module] if n.module else []))
                elif n.module and n.module.split(".")[0] == pkgname:
                    src = ".".join(n.module.split(".")[1:]) or "__init__"
                else:
                    continue
                for a in n.names:
                    self.imports[mod][a.asname or a.name] = (src, a.name)
            elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                q = "%s.%s" % (mod, n.name)
                self.nodes[q] = {"module": mod, "cls": None, "name": n.name, "file": f, "node": n}
                self.top[mod][n.name] = q
            elif isinstance(n, ast.ClassDef):
                cq = "%s.%s" % (mod, n.name)
                methods = {}
                for m in n.body:
                    if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        q = "%s.%s.%s" % (mod, n.name, m.name)
                        if q in self.nodes:  # a property setter: one node per name
                            continue
                        self.nodes[q] = {"module": mod, "cls": cq, "name": m.name, "file": f, "node": m}
                        methods[m.name] = q
                bases = [b.id if isinstance(b, ast.Name) else b.attr if isinstance(b, ast.Attribute) else None for b in n.bases]
                self.classes[cq] = ([b for b in bases if b], methods)
        self.top_classes = None

    def class_by_name(self, mod, name):
        if "%s.%s" % (mod, name) in self.classes:
            return "%s.%s" % (mod, name)
        if name in self.imports[mod]:
            src, nm = self.imports[mod][name]
            if "%s.%s" % (src, nm) in self.classes:
                return "%s.%s" % (src, nm)
        hits = [c for c in self.classes if c.rsplit(".", 1)[1] == name]
        return hits[0] if len(hits) == 1 else None

    def mro_lookup(self, cq, meth, seen=None):
        seen = seen or set()
        if cq is None or cq in seen or cq not in self.classes:
            return None
        seen.add(cq)
        bases, methods = self.classes[cq]
        if meth in methods:
            return methods[meth]
        mod = cq.rsplit(".", 1)[0]
        for b in bases:
            r = self.mro_lookup(self.class_by_name(mod, b), meth, seen)
            if r:
                return r
        return None

    def calls(self, q):
        """[(kind, name)] for every call in the node's body: kind is "name", "self" or "attr"."""
        out = []
        for n in ast.walk(self.nodes[q]["node"]):
            if isinstance(n, ast.Call):
                f = n.func
                if isinstance(f, ast.Name):
                    out.append(("name", f.id, None))
                elif isinstance(f, ast.Attribute):
                    if isinstance(f.value, ast.Name) and f.value.id in ("self", "cls"):
                        out.append(("self", f.attr, None))
                    else:
                        out.append(("attr", f.attr, f.value.id if isinstance(f.value, ast.Name) else None))
        return out

    def by_name(self):
        if not hasattr(self, "_by_name"):
            self._by_name = collections.defaultdict(list)
            for q, x in self.nodes.items():
                self._by_name[x["name"]].append(q)
        return self._by_name

    def name_edges(self, q):
        bn = self.by_name()
        return sorted(set(t for _, nm, _ in self.calls(q) for t in bn.get(nm, [])))

    def resolved_edges(self, q):
        x = self.nodes[q]
        out = set()
        imports = self.imports[x["module"]]
        for kind, nm, recv in self.calls(q):
            if kind == "name" and nm in self.top[x["module"]]:
                out.add(self.top[x["module"]][nm])
            elif kind == "name" and nm in imports:
                src, real = imports[nm]
                if real in self.top.get(src, {}):
                    out.add(self.top[src][real])
            elif kind == "self" and x["cls"]:
                r = self.mro_lookup(x["cls"], nm)
                if r:
                    out.add(r)
            elif kind == "attr" and recv in imports:
                # `utils.f()` after `from . import utils`: a module of the package
                src, real = imports[recv]
                m = ".".join(p for p in (src, real) if p and p != "__init__")
                if m in self.files and nm in self.top.get(m, {}):
                    out.add(self.top[m][nm])
        out.discard(q)
        return sorted(out)

    def graph(self, resolved):
        if not hasattr(self, "_g"):
            self._g = {}
        if resolved not in self._g:
            f = self.resolved_edges if resolved else self.name_edges
            self._g[resolved] = dict((q, [t for t in f(q) if t != q]) for q in self.nodes)
        return self._g[resolved]

    def callers(self, target, resolved):
        g = self.graph(resolved)
        return sorted(q for q, ts in g.items() if target in ts)

    def within(self, start, hops, resolved):
        g = self.graph(resolved)
        seen, frontier = set(), {start}
        for _ in range(hops):
            frontier = set(t for q in frontier for t in g[q]) - seen - {start}
            seen |= frontier
        return sorted(seen)

    def shortest_paths(self, a, b, resolved, limit=6):
        """Every shortest path from a to b (as lists of nodes), up to `limit` hops."""
        g = self.graph(resolved)
        dist, paths = {a: 0}, {a: [[a]]}
        frontier = [a]
        for k in range(limit):
            nxt = []
            for q in frontier:
                for t in g[q]:
                    if t not in dist:
                        dist[t] = k + 1
                        paths[t] = []
                        nxt.append(t)
                    if dist[t] == k + 1 and len(paths[t]) < 10:
                        paths[t] += [p + [t] for p in paths[q]][:10]
            frontier = sorted(set(nxt))
            if b in dist:
                return paths[b]
        return []


def unambiguous(names, universe):
    """Every wanted qualified name occurs inside exactly one name of the universe (the
    `contains` scoring of score.py cannot then credit a different function)."""
    return all(sum(1 for u in universe if w.lower() in u.lower()) == 1 for w in names)


# ---------------------------------------------------------------- Go

def go_funcs(text):
    """[(receiver type or None, name, first line, last line)] of top-level funcs."""
    lines = text.split("\n")
    out = []
    for m in GO_FUNC.finditer(text):
        start = text.count("\n", 0, m.start())
        end = None
        if lines[start].rstrip().endswith("}"):
            end = start
        else:
            for i in range(start + 1, len(lines)):
                if lines[i] == "}":
                    end = i
                    break
        if end is not None:
            out.append((m.group(1), m.group(2), start + 1, end + 1))
    return out


def go_module(text):
    m = re.search(r"^module (\S+)", text, re.M)
    return m.group(1) if m else None


def go_imports(text):
    """{local name: import path} for a Go file."""
    out = {}
    block = re.search(r"^import \((.*?)^\)", text, re.M | re.S)
    lines = block.group(1).split("\n") if block else []
    lines += [m.group(1) for m in re.finditer(r"^import (.+)$", text, re.M) if not m.group(1).startswith("(")]
    for l in lines:
        m = re.match(r'\s*(\w+\s+)?"([^"]+)"', l)
        if m:
            path = m.group(2)
            alias = (m.group(1) or "").strip() or path.rstrip("/").split("/")[-1]
            out[alias] = path
    return out


# ---------------------------------------------------------------- the questions

class Code3:
    def __init__(self, corpus, org_dir, rng):
        self.C = corpus
        self.git = Git(corpus)
        self.model = json.load(open(os.path.join(org_dir, "org.json")))
        self.rng = rng
        self.out = []
        self.py = {}

    def pyrepo(self, repo, rev="HEAD"):
        if (repo, rev) not in self.py:
            self.py[(repo, rev)] = PyRepo(self.git, repo, rev)
        return self.py[(repo, rev)]

    def add(self, cls, q, answer, kind=None, **extra):
        assert answer and all(str(a).strip() for a in answer), (cls, q)
        item = collections.OrderedDict([("id", "t%03d" % (len(self.out) + 1)), ("class", cls), ("q", q), ("answer", answer)])
        if kind:
            item["kind"] = kind
        item.update(extra)
        self.out.append(item)

    def pin(self, slug):
        """The release a project pins at the end of the period (orggen3's model)."""
        byid = dict((e["id"], e) for e in self.model["events"])
        s = [x for x in self.model["slots"] if x["id"] == slug + ":pin"][0]
        return [byid[x] for x in s["events"]][-1]

    # E1: callers across a dependency edge
    def cross_repo_callers(self):
        n = 0
        go_pairs = [("cobra", "pflag"), ("viper", "pflag"), ("viper", "afero"), ("viper", "cast"), ("hugo", "afero"), ("hugo", "cast")]
        for caller, dep in go_pairs:
            if n >= 6:
                break
            dep_mod = go_module(self.git.show(dep, "HEAD", "go.mod"))
            defs = collections.Counter()
            for f in self.git.files(dep):
                if f.endswith(".go") and not re.search(NOT_TEST, f):
                    for recv, name, a, b in go_funcs(self.git.show(dep, "HEAD", f)):
                        defs[name] += 1 if recv is None and name[0].isupper() else 2  # a method or a second def: ambiguous
            own = set()
            texts = {}
            for f in self.git.files(caller):
                if f.endswith(".go"):
                    t = self.git.show(caller, "HEAD", f)
                    own.update(n2 for _, n2, _, _ in go_funcs(t))
                    if not re.search(NOT_TEST, f):
                        texts[f] = t
            names = sorted(x for x, k in defs.items() if k == 1 and x not in own and len(x) >= 6)
            cands = []
            for name in names:
                hits = []
                for f, t in texts.items():
                    aliases = [a for a, p in go_imports(t).items() if p == dep_mod or p.startswith(dep_mod + "/")]
                    if any(re.search(r"(?<![\w.])" + re.escape(al) + r"\." + re.escape(name) + r"\(", t) for al in aliases):
                        hits.append(caller + "/" + f)
                if 1 <= len(hits) <= 8:
                    cands.append((name, sorted(hits)))
            for name, hits in self.rng.sample(cands, min(1, len(cands))):
                self.add("cross-repo-callers", "Which non-test Go files of the %s repository (any file not ending in _test.go and not under testdata/) call the package-level function %s of %s? %s"
                         % (caller, name, dep, PATHS), hits, "path", dep=dep, symbol=name)
                n += 1
        py_pairs = [("flask", "werkzeug"), ("flask", "jinja"), ("jinja", "markupsafe"), ("flask", "itsdangerous"), ("flask", "click")]
        dep_pkg = {"werkzeug": "werkzeug", "jinja": "jinja2", "markupsafe": "markupsafe", "itsdangerous": "itsdangerous", "click": "click"}
        n = 0
        for caller, dep in py_pairs:
            if n >= 5:
                break
            d = self.pyrepo(dep)
            defs = collections.Counter(x["name"] for x in d.nodes.values() if x["cls"] is None)
            c = self.pyrepo(caller)
            uses = collections.defaultdict(set)
            for mod, f in sorted(c.files.items()):
                tree = ast.parse(self.git.show(caller, "HEAD", f))
                local = {}
                modal = {}
                for node in ast.walk(tree):
                    if isinstance(node, ast.ImportFrom) and node.module and node.module.split(".")[0] == dep_pkg[dep] and not node.level:
                        for a in node.names:
                            local[a.asname or a.name] = a.name
                            modal[a.asname or a.name] = a.name
                    elif isinstance(node, ast.Import):
                        for a in node.names:
                            if a.name.split(".")[0] == dep_pkg[dep]:
                                modal[(a.asname or a.name).split(".")[0]] = a.name
                for node in ast.walk(tree):
                    if isinstance(node, ast.Call):
                        fn = node.func
                        if isinstance(fn, ast.Name) and fn.id in local:
                            uses[local[fn.id]].add(caller + "/" + f)
                        elif isinstance(fn, ast.Attribute) and isinstance(fn.value, (ast.Name, ast.Attribute)):
                            root = fn.value
                            while isinstance(root, ast.Attribute):
                                root = root.value
                            if isinstance(root, ast.Name) and root.id in modal:
                                uses[fn.attr].add(caller + "/" + f)
            cands = sorted((nm, sorted(fs)) for nm, fs in uses.items()
                           if defs.get(nm) == 1 and d.all_defs[nm] == 1 and 1 <= len(fs) <= 8 and nm not in c.by_name()
                           and not nm.startswith("__"))
            for nm, fs in self.rng.sample(cands, min(1, len(cands))):
                self.add("cross-repo-callers", "Which files of the %s package (under %s/) call %s's function %s? %s"
                         % (caller, PKG[caller], dep, nm, PATHS), fs, "path", dep=dep, symbol=nm)
                n += 1

    # E2: the knowledge picks a version, the code answers at that version
    def pinned_version_code(self):
        projects = dict((p["slug"], p) for p in self.model["projects"])
        for slug in [s for s in sorted(projects) if projects[s]["repo"] == "viper"][:4]:
            e = self.pin(slug)
            tag = e["value"]
            mod = self.git.show("viper", tag, "go.mod")
            for dep in ("cast", "afero", "pflag"):
                m = re.search(r"github\.com/spf13/%s (v[\w.\-]+)" % dep, mod)
                if not m or m.group(1) not in self.git(dep, "tag").split():
                    continue
                ver = m.group(1)
                at = collections.defaultdict(list)
                head = collections.defaultdict(list)
                for rev, into in ((ver, at), ("HEAD", head)):
                    for f in self.git.files(dep, rev):
                        if f.endswith(".go") and not re.search(NOT_TEST, f):
                            for recv, name, a, b in go_funcs(self.git.show(dep, rev, f)):
                                if recv is None and name[0].isupper():
                                    into[name].append(f)
                moved = sorted(n for n, fs in at.items() if len(fs) == 1 and len(set(fs)) == 1 and head.get(n) != fs and len(n) >= 6)
                if not moved:
                    continue
                name = self.rng.choice(moved)
                self.add("pinned-version-code", "%s pins a release of viper. At the version of github.com/spf13/%s that the go.mod of that release requires, which file of %s defines the top-level function %s? %s"
                         % (projects[slug]["name"], dep, dep, name, PATHS), [dep + "/" + at[name][0]], "path",
                         refs=[e["id"]], version={"repo": dep, "tag": ver})
                break
        for slug in [s for s in sorted(projects) if projects[s]["repo"] == "flask"][:4]:
            e = self.pin(slug)
            tag = e["value"]
            pyproj = self.git.show("flask", tag, "pyproject.toml") if self.git.exists("flask", tag, "pyproject.toml") else ""
            m = re.search(r'"[Ww]erkzeug>=([\w.]+)"', pyproj)
            if not m or m.group(1) not in self.git("werkzeug", "tag").split():
                continue
            ver = m.group(1)
            then, now = self.pyrepo("werkzeug", ver), self.pyrepo("werkzeug")
            mods = []
            for mod in sorted(then.top):
                gone = sorted(n for n in set(then.top[mod]) - set(now.top.get(mod, {})) if not n.startswith("_"))
                if 1 <= len(gone) <= 6 and mod in now.top:
                    mods.append((mod, gone))
            if not mods:
                continue
            mod, gone = self.rng.choice(mods)
            self.add("pinned-version-code", "%s pins a release of flask. That release's pyproject.toml gives a minimum Werkzeug version. Which top-level functions of werkzeug's %s existed at that Werkzeug version and no longer exist there at the werkzeug head? Answer with function names."
                     % (projects[slug]["name"], then.files[mod]), gone, refs=[e["id"]], version={"repo": "werkzeug", "tag": ver, "module": mod})

    # E3: impact of a change, and reach within two calls
    def impact(self):
        g = self.pyrepo("click")
        universe = list(g.nodes)
        commits = self.git("click", "log", "--no-merges", "--format=%H", "-n", "400", "HEAD", "--", "src/click").split()
        n = 0
        for h in self.rng.sample(commits, len(commits)):
            if n >= 4:
                break
            files = [f for f in self.git("click", "show", "--name-only", "--format=", h).split() if f.startswith("src/click/") and f.endswith(".py")]
            if len(files) != 1:
                continue
            f = files[0]
            if not self.git.exists("click", h, f):
                continue
            diff = self.git("click", "show", "-U0", "--format=", h, "--", f)
            ranges = []
            for m in re.finditer(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@", diff, re.M):
                a, k = int(m.group(1)), int(m.group(2) if m.group(2) is not None else 1)
                ranges.append((a, a + max(k, 1) - 1))
            try:
                tree = ast.parse(self.git.show("click", h, f))
            except SyntaxError:
                continue
            spans = []
            for node in tree.body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    spans.append((node.name, None, node.lineno, node.end_lineno))
                elif isinstance(node, ast.ClassDef):
                    for m2 in node.body:
                        if isinstance(m2, (ast.FunctionDef, ast.AsyncFunctionDef)):
                            first = min([m2.lineno] + [x.lineno for x in m2.decorator_list])
                            spans.append((m2.name, node.name, first, m2.end_lineno))
            touched = set()
            for a, b in ranges:
                hit = [s for s in spans if s[2] <= a and b <= s[3]]
                if len(hit) != 1:
                    touched = None
                    break
                touched.add(hit[0][:2])
            if not touched or len(touched) != 1:
                continue
            name, cls = list(touched)[0]
            mod = f[len("src/click/"):-3].replace("/", ".")
            q = "%s.%s" % (mod, name) if cls is None else "%s.%s.%s" % (mod, cls, name)
            if q not in g.nodes or q in [x.get("target") for x in self.out]:
                continue
            exact, loose = g.callers(q, True), g.callers(q, False)
            if exact != loose or not 2 <= len(exact) <= 10 or not unambiguous(exact, universe):
                continue
            self.add("impact", "Commit %s in the click repository changed the body of exactly one function. Which functions of click at the current head call that function directly? %s"
                     % (h[:12], QUAL), exact, "contains", commit=h, target=q)
            n += 1
        for repo in ("flask", "click", "werkzeug", "jinja"):
            g = self.pyrepo(repo)
            universe = list(g.nodes)
            starts = [q for q in g.nodes if g.nodes[q]["cls"] and not g.nodes[q]["name"].startswith("__")]
            for q in self.rng.sample(starts, len(starts)):
                exact, loose = g.within(q, 2, True), g.within(q, 2, False)
                if exact == loose and 2 <= len(exact) <= 10 and unambiguous(exact, universe) and unambiguous([q], universe):
                    self.add("impact", "Which functions of the %s package are reached within at most two calls from %s? Count a function only once, leave out %s itself. %s"
                             % (repo, q, q.rsplit(".", 1)[1], QUAL), exact, "contains", start=q)
                    break

    # F1: one large file's structure
    def outline(self):
        for repo, mod in (("click", "core"), ("flask", "sansio.app"), ("werkzeug", "routing.map"), ("jinja", "environment")):
            g = self.pyrepo(repo)
            for cq in sorted(c for c in g.classes if c.startswith(mod + ".") and c.count(".") == mod.count(".") + 1):
                methods = g.classes[cq][1]
                if len(methods) < 10:
                    continue
                params = collections.Counter()
                for q in methods.values():
                    a = g.nodes[q]["node"].args
                    for p in set(x.arg for x in a.posonlyargs + a.args + a.kwonlyargs if x.arg not in ("self", "cls")):
                        params[p] += 1
                ok = sorted(p for p, k in params.items() if 2 <= k <= 10)
                if not ok:
                    continue
                p = self.rng.choice(ok)
                want = sorted(m for m, q in methods.items() if p in [x.arg for x in g.nodes[q]["node"].args.posonlyargs +
                                                                      g.nodes[q]["node"].args.args + g.nodes[q]["node"].args.kwonlyargs])
                self.add("outline", "Which methods defined in the class %s of %s's %s take a parameter named %s? Count only methods written in that class, not inherited ones. Answer with method names only, without the class."
                         % (cq.rsplit(".", 1)[1], repo, g.files[mod], p), want, path=repo + "/" + g.files[mod], klass=cq, param=p)
                break
        for repo, f in (("cobra", "command.go"), ("viper", "viper.go"), ("pflag", "flag.go"), ("hugo", "hugolib/site.go")):
            if not self.git.exists(repo, "HEAD", f):
                continue
            fs = go_funcs(self.git.show(repo, "HEAD", f))
            names = collections.Counter(n for _, n, _, _ in fs)
            for limit in (80, 60, 50, 40, 30):
                want = sorted(n for _, n, a, b in fs if b - a + 1 > limit)
                if 2 <= len(want) <= 8 and all(names[w] == 1 for w in want):
                    self.add("outline", "Which top-level functions and methods in %s's %s are longer than %d lines, counting from the line with func to the line with the closing brace? Answer with function or method names only."
                             % (repo, f, limit), want, path=repo + "/" + f, limit=limit)
                    break

    # F2: the path between two functions
    def path_between(self):
        n = 0
        for repo in ("click", "flask", "jinja", "werkzeug"):
            g = self.pyrepo(repo)
            universe = list(g.nodes)
            nodes = sorted(g.nodes)
            tries = 0
            for a in self.rng.sample(nodes, len(nodes)):
                if tries > 300:
                    break
                tries += 1
                far = [b for b in g.within(a, 4, True) if b not in g.within(a, 2, True)]
                for b in far[:5]:
                    exact = g.shortest_paths(a, b, True)
                    loose = g.shortest_paths(a, b, False)
                    if len(exact) == 1 and len(loose) == 1 and exact == loose and 3 <= len(exact[0]) - 1 <= 4 \
                            and unambiguous(exact[0], universe):
                        self.add("path-between", "In the %s package, through which functions does %s reach %s by the fewest direct calls? Answer with every function on that chain, including both ends. %s"
                                 % (repo, a, b, QUAL), exact[0], "contains", start=a, end=b)
                        n += 1
                        break
                else:
                    continue
                break
        return n

    def regression(self, set2_questions, asker):
        """Two questions of each set-2 code class, copied from sets/set2-questions.json:
        their answers depend only on the eight repositories of set 2, at the same heads."""
        by = collections.defaultdict(list)
        for q in set2_questions:
            if q["class"] in ("code", "code-cross-repo", "history", "history-past-state"):
                by[q["class"]].append(q)
        for cls in sorted(by):
            for q in self.rng.sample(by[cls], 2):
                item = collections.OrderedDict((k, v) for k, v in q.items() if k not in ("id", "as"))
                item["class"] = "r-" + cls
                item["from"] = q["id"]
                self.add_raw(item)

    def add_raw(self, item):
        x = collections.OrderedDict([("id", "t%03d" % (len(self.out) + 1))])
        x.update(item)
        self.out.append(x)


def build(corpus, org_dir, set2_file, seed=20261206):
    rng = random.Random(seed)
    c = Code3(corpus, org_dir, rng)
    c.cross_repo_callers()
    c.pinned_version_code()
    c.impact()
    c.outline()
    c.path_between()
    c.regression(json.load(open(set2_file))["questions"], None)
    return c.out
