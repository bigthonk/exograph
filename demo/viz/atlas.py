"""Naming the memory: what is a source, what a note is called, which folder is a
territory, and what each territory says about itself.

    tree(union)             -> territories and districts of every vault (layout.py places them)
    home(tree, vault, path) -> the territory and district of a note written since
    describe(tree, g)       -> the per-lens fields /api/graph adds behind v: 2

Every rule is a pure function of sorted inputs: no model, no network, no clock. A
title comes from the file name, never from the file's text.

A vault is read whole or not at all, and only edges between two notes of one vault
are counted, so every number here about a vault is the same in every lens that reads
it; a lens that may not read a vault gets nothing about it. Three things are per lens
by design: a source's place in the record (`rail`), who cites it (`cites`: lines that
rest on it; `refs`: notes with any link to it; `tint`: the territory that cites it
most), and a territory's `links` to other territories the lens reads.

Python standard library only, 3.9 or later.
"""
import math
import re

MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
SMALL_WORDS = frozenset("a an and as at by for in of on or the to vs with".split())
ACRONYMS = frozenset("ai api cli cto ceo cfo mcp llm ui ux url sql css html json pdf id qa pr ci cd sdk os faq".split())

SMALL_VAULT = 12         # fewer written notes than this: the vault is one territory
SMALL_NOTES = 3          # a folder with fewer notes than this, and
SMALL_LINES = 20         # fewer lines than this, is small
DISTRICT_MIN = 4         # a sub-folder with this many notes is a district
SPLIT_OVER = 80          # a district with more notes than this is split
SPLIT_RUN = 40           # an alphabetical run holds at most this many notes
DATED_SHARE = 0.7        # this share of dated file names makes a folder a dated one
CHIEF = 8
KEYWORDS = 6

_EXT = re.compile(r"\.(md|markdown|txt)$", re.I)
_DATE = re.compile(r"^((?:19|20)\d\d)-(0[1-9]|1[0-2])(?:-([0-2]\d|3[01]))?(?=$|[-_ T])")
_COMPACT = re.compile(r"^((?:19|20)\d\d)(0[1-9]|1[0-2])([0-2]\d|3[01])(?=$|[-_ T])")
_TOKEN = re.compile(r"[a-z0-9][a-z0-9'’]*")

# Words that say nothing about a folder (the prototype's list, S/atlas/js/util.js U.STOP).
STOP = frozenset("""
the a an and or but if then else of in on at to for from by with without into onto over under about as is are was were
be been being am do does did done has have had having not no nor so than that this these those there here it its it's
they them their he him his she her we us our you your i me my mine who whom which what when where why how all any both
each few more most other some such only own same too very can will just should would could may might must shall also
per via vs etc new one two three four five use used using uses make makes made get gets got set sets put see seen say
says said want wants need needs like still even much many well back out up down off again once after before during
while because until against between through above below now then yet already always never often said going go goes
went come comes came take takes took thing things way ways lot bit let lets kind sort rather really quite into onto
across around since upon within whether either neither every another first second last next based don't doesn't isn't
wasn't can't won't it’s don’t i'm i’ve i've asked asks thinks think finds found find wants added adds work works
working write writes written wrote built build builds note notes line lines people person time year years days week
weeks month months good best better high long short part full real true current currently later early plus without
different called named including includes include likely probably mostly mainly something anything nothing everything
someone among toward towards great small large little keep keeps kept give gives given goes look looks looking feel
feels felt know knows known mean means meant tell tells told show shows shown start starts started stop stopped become
becomes became help helps helped move moved moves call calls called turn turns turned change changes changed open
opened close closed read reads run runs running does than them then they this that with have were been being over
under what when where which while will would there their about above below
january february march april june july august september october november december monday tuesday wednesday thursday
friday saturday sunday today yesterday tomorrow almost right wrong wait item items case cases point points
""".split())


# ------------------------------------------------------------------ one note

def folder_of(path):
    return path.rsplit("/", 1)[0] if "/" in path else ""


def is_source(path, n_lines):
    """A raw source: a note with no lines, somewhere under a folder named `sources`."""
    return n_lines == 0 and "sources" in path.split("/")[:-1]


def fmt_date(d):
    """2026-11-30 -> 30 Nov 2026; 2026-11 -> Nov 2026."""
    p = (d or "").split("-")
    if len(p) >= 3:
        return "%d %s %s" % (int(p[2]), MONTHS[int(p[1]) - 1], p[0])
    if len(p) == 2:
        return "%s %s" % (MONTHS[int(p[1]) - 1], p[0])
    return d or ""


def title_date(path):
    """(title, date or None) of a note, from its file name alone."""
    stem = _EXT.sub("", path.rsplit("/", 1)[-1])
    date = None
    m = _DATE.match(stem)
    if m:
        date = "-".join(x for x in m.groups() if x)
    else:
        m = _COMPACT.match(stem)
        if m:
            date = "-".join(m.groups())
    if m:
        stem = stem[m.end():].lstrip("-_ T")
    title = re.sub(r"[-_]+", " ", stem).strip()
    if not title:
        return (fmt_date(date) if date else path.rsplit("/", 1)[-1]), date
    if not any(c.isupper() for c in title):
        words = []
        for i, w in enumerate(title.split()):
            if w in ACRONYMS:
                words.append(w.upper())
            elif i and w in SMALL_WORDS:
                words.append(w)
            else:
                words.append(w[:1].upper() + w[1:])
        title = " ".join(words)
    return title, date


def pretty(seg):
    """A folder's name as written, `-` and `_` as spaces."""
    return re.sub(r"[-_]+", " ", seg).strip()


def note_of(node_id, lines):
    """The note a node id belongs to: itself for a note, its note for a line."""
    if node_id.startswith("n|"):
        return node_id
    if node_id.startswith("l|"):
        ln = lines.get(node_id)
        if ln:
            return "n|%s|%s" % (ln["vault"], ln["note"])
        p = node_id.split("|")
        if len(p) >= 4:
            return "n|%s|%s" % (p[1], "|".join(p[2:-1]))
    return None


def importance(notes, lines, edges):
    """imp(note) = lines + 1.5 x notes of its vault with an edge into it
    + 0.5 x notes of its vault it points to. An edge to or from another vault is not
    counted, so the number is the same for every lens that reads the vault."""
    into, out = {}, {}
    for e in edges:
        a, b = note_of(e["from"], lines), note_of(e["to"], lines)
        if not a or not b or a == b or a not in notes or b not in notes:
            continue
        if notes[a]["vault"] != notes[b]["vault"]:
            continue
        into.setdefault(b, set()).add(a)
        out.setdefault(a, set()).add(b)
    return {k: round(len(n["lines"]) + 1.5 * len(into.get(k, ())) + 0.5 * len(out.get(k, ())), 1)
            for k, n in notes.items()}


# ------------------------------------------------------------------ territories and districts

def _split(notes):
    """Rule 7: the parts of a district of more than SPLIT_OVER notes, as (name, notes).
    notes: [(path, id, title, date)], sorted by path."""
    dated = [n for n in notes if n[3]]
    if len(dated) >= DATED_SHARE * len(notes):
        years = sorted({n[3][:4] for n in dated})
        by_month = len(years) == 1
        groups = {}
        for n in notes:
            key = "" if not n[3] else (n[3][:7] if by_month else n[3][:4])
            groups.setdefault(key, []).append(n)
        out = []
        for key in sorted(groups):
            part = groups[key]
            if not by_month and key and len(part) > SPLIT_OVER:      # a crowded year: by month
                months = {}
                for n in part:
                    months.setdefault(n[3][:7], []).append(n)
                out += [(fmt_date(k), months[k]) for k in sorted(months)]
            else:
                out.append((fmt_date(key) if key else "undated", part))
        return out
    by_title = sorted(notes, key=lambda n: (n[2].casefold(), n[0]))

    def letter(n):
        c = n[2][:1].upper()
        return c if c.isalpha() else "#"
    runs, cur = [], []
    i = 0
    while i < len(by_title):
        j = i
        while j < len(by_title) and letter(by_title[j]) == letter(by_title[i]):
            j += 1
        if cur and len(cur) + (j - i) > SPLIT_RUN:
            runs.append(cur)
            cur = []
        cur = cur + by_title[i:j]
        i = j
    if cur:
        runs.append(cur)
    out = []
    for run in runs:
        a, b = letter(run[0]), letter(run[-1])
        out.append((a if a == b else "%s – %s" % (a, b), sorted(run)))
    return out


def tree(union):
    """The territories and districts of every vault that holds a written note.

    {"territories": {id: {id, vault, name, kind, folder, districts: [ids]}},
     "districts":   {id: {id, terr, vault, name, path, notes: [note ids]}},
     "terr": {note id: territory id}, "dist": {note id: district id}}
    kind is vault (a small vault, whole), folder, root (notes in no folder) or other
    (several small folders together). Sources are in no territory."""
    by_vault = {}
    for n in union["notes"].values():
        if is_source(n["note"], len(n["lines"])):
            continue
        t, d = title_date(n["note"])
        by_vault.setdefault(n["vault"], []).append((n["note"], n["id"], t, d, len(n["lines"])))
    T = {"territories": {}, "districts": {}, "terr": {}, "dist": {}}

    def territory(vault, tail, name, kind):
        tid = "t|%s|%s" % (vault, tail)
        T["territories"][tid] = {"id": tid, "vault": vault, "name": name, "kind": kind, "folder": tail, "districts": []}
        return tid

    def district(tid, vault, path, name, notes):
        parts = _split([n[:4] for n in notes]) if len(notes) > SPLIT_OVER else [(None, notes)]
        for split, part in parts:
            did = "d|%s|%s" % (vault, path) + ("~" + split if split else "")
            T["districts"][did] = {"id": did, "terr": tid, "vault": vault, "path": path,
                                   "name": split if split else name, "notes": [n[1] for n in sorted(part)]}
            T["territories"][tid]["districts"].append(did)
            for n in part:
                T["terr"][n[1]], T["dist"][n[1]] = tid, did

    for vault in sorted(by_vault):
        W = sorted(by_vault[vault])
        top = {}
        for n in W:
            seg = n[0].split("/")
            top.setdefault(seg[0] if len(seg) > 1 else "", []).append(n)
        if len(W) < SMALL_VAULT:                                    # rule 2
            tid = territory(vault, "", vault.replace("/", " / "), "vault")
            for k in sorted(top):
                district(tid, vault, k, pretty(k), top[k])
            continue
        small = sorted(k for k, v in top.items() if len(v) < SMALL_NOTES and sum(n[4] for n in v) < SMALL_LINES)
        if len(small) >= 2:                                         # rule 4
            names = [pretty(k) if k else "unfiled" for k in small]
            name = " · ".join(names) if len(names) <= 3 else " · ".join(names[:2] + ["+%d more" % (len(names) - 2)])
            tid = territory(vault, "~other", name, "other")
            district(tid, vault, "~other", "", [n for k in small for n in top.pop(k)])
        for k in sorted(top):
            notes = top[k]
            if not k:                                               # rule 3: notes in no folder
                tid = territory(vault, "~root", "unfiled", "root")
                district(tid, vault, "~root", "", notes)
                continue
            chain = [k]                                             # rule 5
            while True:
                nxt = {n[0].split("/")[len(chain)] if len(n[0].split("/")) > len(chain) + 1 else None for n in notes}
                if len(nxt) != 1 or None in nxt:
                    break
                chain.append(nxt.pop())
            tid = territory(vault, k, " / ".join(pretty(c) for c in chain), "folder")
            base = "/".join(chain)
            sub = {}
            for n in notes:                                         # rule 6
                seg = n[0].split("/")
                sub.setdefault(seg[len(chain)] if len(seg) > len(chain) + 1 else "", []).append(n)
            core = []
            for s in sorted(sub):
                if s and len(sub[s]) >= DISTRICT_MIN:
                    district(tid, vault, base + "/" + s, pretty(s), sub[s])
                else:
                    core += sub[s]
            if core:
                district(tid, vault, base, "", core)
    for t in T["territories"].values():
        t["districts"].sort()
    return T


def home(T, vault, path):
    """The territory and district a note written since the layout belongs to; makes the
    records (unplaced, without notes) when the folder is new. Returns (territory id,
    district id). The rules are those of tree(), applied to the tree as it stands: a
    vault that was one territory stays one, and nothing already there is renamed."""
    seg = path.split("/")
    top = seg[0] if len(seg) > 1 else ""
    whole = "t|%s|" % vault
    if whole in T["territories"] or not any(t["vault"] == vault for t in T["territories"].values()):
        if whole not in T["territories"]:                           # the vault's first written note
            T["territories"][whole] = {"id": whole, "vault": vault, "name": vault.replace("/", " / "), "kind": "vault",
                                       "folder": "", "districts": []}
        tid, path_d, name = whole, top, pretty(top)
    else:
        tid, path_d, name = "t|%s|%s" % (vault, top or "~root"), top or "~root", ""
        if tid not in T["territories"]:
            other = T["districts"].get("d|%s|~other" % vault)
            if other and any(_top_of(n) == top for n in other["notes"]):
                return other["terr"], other["id"]                   # one of the small folders kept together
            T["territories"][tid] = {"id": tid, "vault": vault, "name": pretty(top) if top else "unfiled",
                                     "kind": "folder" if top else "root", "folder": top or "~root", "districts": []}
        best = None                # the deepest district of the territory whose folder holds the note
        for did in T["territories"][tid]["districts"]:
            d = T["districts"][did]
            if (path + "/").startswith(d["path"] + "/") and (best is None or len(d["path"]) > len(best["path"])):
                best = d
        if best is not None:
            path_d = best["path"]
    did = "d|%s|%s" % (vault, path_d)
    if did not in T["districts"]:
        parts = sorted(d for d in T["territories"][tid]["districts"] if d.startswith(did + "~"))
        if parts:
            return tid, parts[-1]          # a split district: its last part takes the note
        T["districts"][did] = {"id": did, "terr": tid, "vault": vault, "path": path_d, "name": name, "notes": []}
        T["territories"][tid]["districts"] = sorted(T["territories"][tid]["districts"] + [did])
    return tid, did


def _top_of(note_id):
    path = note_id.split("|", 2)[2]
    return path.split("/")[0] if "/" in path else ""


# ------------------------------------------------------------------ what a territory says

def _tokens(text):
    """Lower-case words of four letters or more, without digits; a possessive loses its 's."""
    out = []
    for w in _TOKEN.findall(text.lower()):
        w = w.strip("'’")
        if w.endswith(("'s", "’s")):
            w = w[:-2]
        if len(w) >= 4 and not any(c.isdigit() for c in w):
            out.append(w)
    return out


def _fold(w, vocab):
    """A plural onto its singular, when the vault uses the singular too (twice at least:
    one stray spelling does not rename a word that only happens to end in s)."""
    for cut, add in (("ies", "y"), ("es", ""), ("s", "")):
        if w.endswith(cut) and vocab.get(w[:-len(cut)] + add, 0) >= 2:
            return w[:-len(cut)] + add
    return w


def _keywords(terrs, texts):
    """terrs: {tid: (name, [note ids])}; texts: {note id: [strings]}. Words a territory
    uses at least twice as often as the rest of its vault: {tid: [word, ...]}."""
    if len(terrs) < 2:
        return {t: [] for t in terrs}
    raw = {t: {n: [w for s in texts.get(n, ()) for w in _tokens(s)] for n in ns} for t, (_name, ns) in terrs.items()}
    vocab = {}
    for per in raw.values():
        for ws in per.values():
            for w in ws:
                vocab[w] = vocab.get(w, 0) + 1
    count, notes, total = {}, {}, {}
    for t, per in raw.items():
        c, d, tot = {}, {}, 0
        for n, ws in per.items():
            seen = set()
            for w in ws:
                w = _fold(w, vocab)
                if w in STOP:
                    continue
                c[w] = c.get(w, 0) + 1
                tot += 1
                if w not in seen:
                    seen.add(w)
                    d[w] = d.get(w, 0) + 1
        count[t], notes[t], total[t] = c, d, tot
    everywhere, all_total = {}, sum(total.values())
    for c in count.values():
        for w, k in c.items():
            everywhere[w] = everywhere.get(w, 0) + k
    out = {}
    for t, (name, _ns) in terrs.items():
        own = set(_fold(w, vocab) for w in _tokens(name)) | set(_tokens(name))
        rest_total = all_total - total[t]
        scored = []
        for w, k in count[t].items():
            if k < 3 or notes[t][w] < 2 or w in own:
                continue
            lift = (k / total[t]) / ((everywhere[w] - k + 1.0) / (rest_total + 1.0))
            if lift < 2.0:
                continue
            scored.append((-math.log1p(k) * math.log1p(lift) * math.log1p(notes[t][w]), w))
        scored.sort()
        out[t] = [w for _s, w in scored[:KEYWORDS]] if len(scored) >= 3 else []
    return out


def _whole_words(body):
    """A line's words without the last one when the text was cut (graph.py keeps 240
    characters): half a word is not a word."""
    return body.rsplit(None, 1)[0] if len(body) >= 240 and " " in body else body


def _span(dates):
    """Jul – Dec 2026, or Nov 2025 – Feb 2026, from file-name dates."""
    a, b = min(dates)[:7], max(dates)[:7]
    if len(a) < 7 or len(b) < 7:
        return a[:4] if a[:4] == b[:4] else "%s – %s" % (a[:4], b[:4])
    if a == b:
        return fmt_date(a)
    if a[:4] == b[:4]:
        return "%s – %s" % (MONTHS[int(a[5:7]) - 1], fmt_date(b))
    return "%s – %s" % (fmt_date(a), fmt_date(b))


def _counts(pairs, top=None):
    out = sorted(pairs.items(), key=lambda kv: (-kv[1], kv[0]))
    return [[k, v] for k, v in (out[:top] if top else out)]


def describe(T, g):
    """What /api/graph adds for one lens graph g, from the tree T of the layout.

    {"notes": {note id: {title, date, folder, src, + terr, dist, imp | rail, cites, refs, tint}},
     "territories": [...], "districts": [...]}
    Places and inks are the layout's; the server adds them. Only vaults the lens reads
    are looked at: g holds nothing else."""
    notes, lines, edges = g["notes"], g["lines"], g["edges"]
    imp = importance(notes, lines, edges)
    info = {}
    members, dmembers = {}, {}
    for k in sorted(notes):
        n = notes[k]
        title, date = title_date(n["note"])
        src = is_source(n["note"], len(n["lines"]))
        d = {"title": title, "date": date, "folder": folder_of(n["note"]), "src": src}
        if not src:
            if date is None:
                ds = sorted(lines[i]["date"] for i in n["lines"] if lines[i].get("date"))
                d["date"] = ds[0] if ds else None
            d["fdate"] = date
            d["imp"] = imp[k]
            d["terr"], d["dist"] = T["terr"].get(k), T["dist"].get(k)
            if d["terr"]:
                members.setdefault(d["terr"], []).append(k)
                dmembers.setdefault(d["dist"], []).append(k)
        info[k] = d
    # sources: who cites them, and their order in the record
    cites, refs, by_terr, by_ref, first = {}, {}, {}, {}, {}
    link = {}
    for e in edges:
        a, b = note_of(e["from"], lines), note_of(e["to"], lines)
        if not a or not b or a not in info or b not in info or a == b:
            continue
        ta, tb = info[a].get("terr"), info[b].get("terr")
        if ta and tb and ta != tb:
            link.setdefault(ta, {}).setdefault(tb, 0)
            link.setdefault(tb, {}).setdefault(ta, 0)
            link[ta][tb] += 1
            link[tb][ta] += 1
        if not info[b]["src"]:
            continue
        if a not in refs.setdefault(b, set()):              # any edge: a note that points at the source
            refs[b].add(a)
            if ta:
                by_ref.setdefault(b, {}).setdefault(ta, 0)
                by_ref[b][ta] += 1
        if not e["from"].startswith("l|") or not (e["k"] == "ev" or (e["k"] == "rel" and e.get("name") == "src")):
            continue
        if e["from"] in cites.setdefault(b, set()):         # a line that rests on it
            continue
        cites[b].add(e["from"])
        if ta:
            by_terr.setdefault(b, {}).setdefault(ta, 0)
            by_terr[b][ta] += 1
        dl = (lines.get(e["from"]) or {}).get("date")
        if dl and (b not in first or dl < first[b]):
            first[b] = dl
    srcs = [k for k in info if info[k]["src"]]
    for k in srcs:
        d = info[k]
        if d["date"] is None:
            d["date"] = first.get(k)
        d["cites"] = len(cites.get(k, ()))
        d["refs"] = len(refs.get(k, ()))
        tint = _counts(by_terr.get(k) or by_ref.get(k) or {}, 1)
        d["tint"] = tint[0][0] if tint else None
    for rank, k in enumerate(sorted(srcs, key=lambda k: (info[k]["date"] or "0000", notes[k]["vault"], notes[k]["note"]))):
        info[k]["rail"] = rank
    # territories
    texts, kw = {}, {}
    by_vault = {}
    for tid, ns in members.items():
        by_vault.setdefault(T["territories"][tid]["vault"], {})[tid] = (T["territories"][tid]["name"], ns)
    for vault, terrs in by_vault.items():
        if len(terrs) < 2:
            kw.update({t: [] for t in terrs})
            continue
        for _name, ns in terrs.values():
            for k in ns:
                texts[k] = [info[k]["title"]] + [_whole_words(lines[i].get("body") or "") for i in notes[k]["lines"]]
        kw.update(_keywords(terrs, texts))
    terr_out, dist_out = [], []
    for tid in sorted(members):
        t = T["territories"][tid]
        ns = members[tid]
        chief = sorted(ns, key=lambda k: (-info[k]["imp"], notes[k]["note"]))[:CHIEF]
        cats, prov, kinds, authors, n_lines = {}, {}, {}, {}, 0
        for k in ns:
            for i in notes[k]["lines"]:
                ln = lines[i]
                n_lines += 1
                if ln.get("cat"):
                    cats[ln["cat"]] = cats.get(ln["cat"], 0) + 1
                prov[ln["prov"]] = prov.get(ln["prov"], 0) + 1
                kinds[ln["kind"]] = kinds.get(ln["kind"], 0) + 1
                who = ln.get("actor") or ""
                authors[who] = authors.get(who, 0) + 1
        dated = [info[k]["fdate"] for k in ns if info[k]["fdate"]]
        if len(dated) >= DATED_SHARE * len(ns):
            about = "%d dated %s · %s" % (len(dated), "entry" if len(dated) == 1 else "entries", _span(dated))
        else:
            about = " · ".join(info[k]["title"] for k in chief[:3])
        terr_out.append({
            "id": tid, "vault": t["vault"], "name": t["name"], "kind": t["kind"],
            "notes": len(ns), "lines": n_lines, "about": about,
            "chief": chief, "keywords": kw.get(tid, []), "cats": _counts(cats, 6),
            "prov": {k: prov.get(k, 0) for k in ("stated", "inferred", "hunch")},
            "kinds": {k: kinds.get(k, 0) for k in ("human", "ai", "mixed")},
            "authors": _counts(authors), "links": _counts(link.get(tid, {}), 5),
            "districts": [d for d in t["districts"] if d in dmembers],
        })
        for did in terr_out[-1]["districts"]:
            d = T["districts"][did]
            dist_out.append({"id": did, "terr": tid, "name": d["name"], "notes": len(dmembers[did]),
                             "lines": sum(len(notes[k]["lines"]) for k in dmembers[did])})
    for d in info.values():
        d.pop("fdate", None)
    return {"notes": info, "territories": terr_out, "districts": dist_out}
