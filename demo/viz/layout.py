"""Deterministic layout of the union graph: no physics, no randomness.

    place(roster, union) -> {"slots", "avatars", "pos", "half", "foot", "spare", "reefs",
                             "territories", "districts", "tree", "bounds", "params"}

World units, centred on (0, 0). A vault is an island in its own slot; a folder is a
territory of the island; a written note is a disc (its footprint) and its lines sit
inside it. Raw sources (atlas.is_source) get no place: the page lays them along the
record, in time order.
1. Sizes. A line's radius is one constant, whatever the memory holds: a radius that moved
   with the count of all lines would tell a lens how much is written in vaults sealed to
   it. (The page fits the map to its window, so the unit itself shows nowhere.)
2. Footprint. A note of n lines reserves cap(n) = n + max(4, n // 4) places on a
   sunflower round its centre and takes the radius that holds them, so a write never
   resizes a disc. The places are relaxed once, note by note, until none is closer than
   min_gap to another; the unused ones are kept for the lines to come (`spare`).
3. Notes into a district (a sub-folder), most important first, by front-chain packing:
   each disc tangent to two already there, nearest the middle. Districts into a
   territory (a folder), largest first, each in the free place nearest the middle.
4. Territories into an island, largest first, each as near as it can get to the
   territories its notes link to most, so neighbours on the map are the most linked.
5. Slots. An island's slot is the circle that holds it and its coast. Slots of one kind
   (org, team, person, agent) share one radius, the largest that kind needs, so one sealed
   slot does not show how much it holds (the kind's radius still says how much its largest
   member holds: see the README). Slots are packed as before: org in the middle, teams
   touching it, each person next to their team, each agent next to its owner; the sea
   between two slots is set by the smaller of the two, so a speck lies close by a continent.
7. Room for words. A folder's name has a plate of clear ground on top of its notes, and in
   a small vault every note has a strip for its title: both are packed with the discs, so
   no name is written across a mark. Their sizes are estimates in world units of text at
   the zoom the vault is first seen at; the page fits the real words into them.
6. Code: one reef (a disc) per repository, outside the islands, placed from the roster
   and the file counts alone. A file's place is a hash of its path inside the reef.
Coordinates are rounded to 0.1, so two builds give identical bytes. An island is built
from its own vault's notes and the edges between them only, so it is the same picture
for every lens that reads the vault.
Python standard library only, 3.9 or later.
"""
import hashlib
import math

import atlas

GOLDEN = math.pi * (3 - math.sqrt(5))
BASE_LINE_R = 9.5        # the unit other sizes are given in (MIN_R, the reefs)
LINE_R = 12.0            # a line's radius, world units: the same for every memory
MIN_GAP = 2 * LINE_R + 4
CELL_GAP = 16            # between neighbouring slots, at least; place() widens it
TOKEN = {"org": 1.5, "team": 1.25, "person": 1.0, "agent": 0.8}   # a sealed or empty island's disc, in MIN_R
TOKEN_MAX = 0.68         # and never more than this share of its slot
GAP_SHARE = 0.10         # the sea between two slots, as a share of the smaller one's radius
# room for words, in screen px at the zoom a vault is first seen at (the page fits the real text)
SMALL_PX = 3.6           # a small vault is first seen with a line about this many px in radius
BIG_PX = 0.043           # a large one: world units per px = BIG_PX * sqrt(island radius * min_gap)
CAP_EM = 0.92            # a folder's name in tracked capitals: advance per letter, in ems
COUNT_PX = 6.0           # the counts under it, px per letter
TITLE_PX = 7.0           # a note's title, px per letter
TITLE_ROW = 17.0         # and px per row
TITLE_WRAP = 12          # a title longer than this many letters takes two rows
RELAX_ITER = 80
MIN_R = 62.0             # the smallest slot, in units of line_r / BASE_LINE_R
HUES = 12                # territory inks (viz.css --hue-0 .. --hue-11)
SNUG_MAX = 48            # districts of one territory placed one by one; more are packed as notes are
SQUASH = 1.5             # an island grows sideways: vertical distance weighs this much more
STACK = 0.5              # people and agents stack above and below the row of teams: vertical distance weighs this much


def h01(*parts):
    """A stable number in [0, 1) from strings."""
    d = hashlib.sha1("\x1f".join(parts).encode()).digest()
    return int.from_bytes(d[:6], "big") / float(1 << 48)


def note_half(n_lines):
    return 7 + 2.6 * math.sqrt(n_lines)


def vault_kind(v):
    return "org" if v == "org" else v.split("/", 1)[0]


def roster_vaults(roster):
    vs = ["org"] + ["team/" + t for t in roster.teams] + ["person/" + p for p in roster.people] + \
         ["agent/" + a for a in roster.agents]
    return vs


def _ang_dist(a, b):
    d = (a - b) % (2 * math.pi)
    return min(d, 2 * math.pi - d)


def _circ_mean(angles):
    if not angles:
        return None
    x = sum(math.cos(a) for a in angles)
    y = sum(math.sin(a) for a in angles)
    if abs(x) < 1e-9 and abs(y) < 1e-9:
        return angles[0]
    return math.atan2(y, x)


# ------------------------------------------------------------------ sizes

def _line_spacing(min_gap):
    """The sunflower constant for lines round a note: neighbours about min_gap apart."""
    return 0.62 * min_gap


def _cluster_r(n_lines, half, min_gap):
    """The radius a note and its lines take."""
    c = _line_spacing(min_gap)
    j0 = ((half + 0.75 * min_gap) / c) ** 2
    return c * math.sqrt(j0 + max(n_lines, 0)) + min_gap * 0.5


def cap(n_lines):
    """The places a note of n lines reserves: room for a quarter more, four at least."""
    return n_lines + max(4, n_lines // 4)


def foot(n_lines, min_gap):
    """A note's footprint: the radius of the disc that holds its reserved places."""
    if n_lines <= 0:
        return note_half(0) + 0.5 * min_gap
    return _cluster_r(cap(n_lines), note_half(n_lines), min_gap)


# ------------------------------------------------------------------ cells

def _sea(ra, rb, gap):
    """The sea between two slots: `gap` at least, more between two large ones."""
    return max(gap, GAP_SHARE * min(ra, rb))


def _free(x, y, r, placed, gap):
    for o in placed.values():
        if math.hypot(x - o["x"], y - o["y"]) < o["r"] + r + _sea(o["r"], r, gap) - 1e-6:
            return False
    return True


def _nearest_free(px, py, r, placed, gap, step=5.0):
    """The free place nearest (px, py), searched on a fixed sunflower spiral."""
    for k in range(20000):
        rho = step * math.sqrt(k)
        a = k * GOLDEN
        x, y = px + rho * math.cos(a), py + rho * math.sin(a)
        if _free(x, y, r, placed, gap):
            return x, y
    return px, py


def _snug(px, py, r, placed, gap, pull=1.0, squash=1.0):
    """A free place for a cell of radius r: among the places touching one or two cells
    already placed, the one nearest (px, py), pulled a little toward the middle so the
    whole stays round (vertical distance weighs `squash` times more: a brain is wider
    than tall). Fixed candidate order, so the result never varies."""
    cells = sorted(placed.values(), key=lambda o: (o["x"], o["y"]))
    cands = []
    for o in cells:                                   # touching one cell, 24 directions
        d = o["r"] + r + _sea(o["r"], r, gap)
        for k in range(24):
            a = k * math.pi / 12
            cands.append((o["x"] + d * math.cos(a), o["y"] + d * math.sin(a)))
    for i, a in enumerate(cells):                     # touching two cells
        for b in cells[i + 1:]:
            ra, rb = a["r"] + r + _sea(a["r"], r, gap), b["r"] + r + _sea(b["r"], r, gap)
            dx, dy = b["x"] - a["x"], b["y"] - a["y"]
            d = math.hypot(dx, dy)
            if d < 1e-9 or d > ra + rb or d < abs(ra - rb):
                continue
            l = (ra * ra - rb * rb + d * d) / (2 * d)
            h = math.sqrt(max(ra * ra - l * l, 0.0))
            mx, my = a["x"] + dx * l / d, a["y"] + dy * l / d
            cands.append((mx - dy * h / d, my + dx * h / d))
            cands.append((mx + dy * h / d, my - dx * h / d))
    best = None
    for x, y in cands:
        if not _free(x, y, r, placed, gap - 0.01):
            continue
        score = math.hypot(x - px, y - py) + pull * math.hypot(x, y * squash)
        if best is None or score < best[0] - 1e-9:
            best = (score, x, y)
    if best is None:
        return _nearest_free(px, py, r, placed, gap)
    return best[1], best[2]


def _place_cells(roster, radius, gap=CELL_GAP):
    """radius: vault -> slot radius; gap: the sea between two slots.
    Returns vault -> {x, y, r, kind, angle}."""
    placed = {}
    r0 = radius["org"]
    placed["org"] = {"x": 0.0, "y": 0.0, "r": r0, "kind": "org", "angle": -math.pi / 2}
    teams = list(roster.teams)
    n = len(teams)
    team_ang = {}
    if n:
        rt = [radius["team/" + t] for t in teams]
        ring = r0 + max(rt) + _sea(r0, max(rt), gap)
        if n > 1:
            need = max(a + b + _sea(a, b, gap) for a, b in zip(rt, rt[1:] + rt[:1]))
            ring = max(ring, need / (2 * math.sin(math.pi / n)))
        for i, t in enumerate(teams):
            a = math.pi + 2 * math.pi * i / n          # the first team on the left
            team_ang[t] = a
            d = r0 + radius["team/" + t] + _sea(r0, radius["team/" + t], gap)   # touching the org
            if n > 1:
                d = max(d, ring * 0.92)
            x, y = _nearest_free(d * math.cos(a), d * math.sin(a), radius["team/" + t], placed, gap)
            placed["team/" + t] = {"x": x, "y": y, "r": radius["team/" + t], "kind": "team", "angle": a}

    def outward(parent, ang, r):
        p = placed[parent]
        d = p["r"] + r + _sea(p["r"], r, gap)
        return p["x"] + d * math.cos(ang), p["y"] + d * math.sin(ang)

    def put(v, parent, ang):
        r = radius[v]
        px, py = outward(parent, ang, r)
        # The org and its teams make a row; a person or an agent goes above or below that
        # row sooner than out to its ends (sideways distance weighs twice as much), so
        # the whole is nearer the shape of a window, or of half of one. With no team
        # there is no row, and the cells gather round the org as they come.
        x, y = _snug(px, py, r, placed, gap, 1.0, STACK if n else 1.0)
        placed[v] = {"x": x, "y": y, "r": r, "kind": vault_kind(v), "angle": math.atan2(y, x) if (x or y) else 0.0}

    # people: next to their team (the circular mean of their teams' angles), in a
    # stable order; people with no team go into the widest gap round the org
    people = sorted(roster.people.items(), key=lambda kv: kv[0])
    order = []
    no_team = []
    for p, ts in people:
        a = _circ_mean([team_ang[t] for t in ts if t in team_ang])
        if a is None:
            no_team.append(p)
        else:
            order.append((round(a % (2 * math.pi), 6), p, [t for t in ts if t in team_ang]))
    order.sort()
    by_team = {}
    for a, p, ts in order:
        by_team.setdefault(ts[0] if len(ts) == 1 else None, []).append((a, p, ts))
    for key in sorted(by_team, key=lambda k: (k is None, k or "")):
        group = by_team[key]
        k = len(group)
        for i, (a, p, ts) in enumerate(group):
            # fan round the team, toward its sides as much as its outside, so a small
            # organisation packs into a round shape rather than a row
            spread = 1.57 if k == 1 else -1.3 + 2.6 * i / (k - 1)
            if key is not None:
                put("person/" + p, "team/" + key, a + spread)
            else:
                put("person/" + p, "org", a + spread * 0.5)
    for p in no_team:
        angs = sorted(math.atan2(s["y"], s["x"]) % (2 * math.pi) for v, s in placed.items() if v != "org")
        if not angs:
            best_a = 0.0        # beside the org, not above it: the window is wider than tall
        else:
            best, best_a = -1, 0.0
            for i, a in enumerate(angs):
                b = angs[(i + 1) % len(angs)] + (2 * math.pi if i + 1 == len(angs) else 0)
                if b - a > best + 1e-9:
                    best, best_a = b - a, (a + b) / 2
        put("person/" + p, "org", best_a)
    # agents: beside their owner, a little further round
    team_agents = {}
    for name, info in sorted(roster.agents.items()):
        owner = info.get("owner") or ""
        v = "agent/" + name
        if owner.startswith("person:") and "person/" + owner[7:] in placed:
            o = placed["person/" + owner[7:]]
            a = math.atan2(o["y"], o["x"]) + (1.5 if n else 0.5)
            put(v, "person/" + owner[7:], a)
        elif owner.startswith("team:") and "team/" + owner[5:] in placed:
            t = owner[5:]
            team_agents[t] = team_agents.get(t, 0) + 1
            o = placed["team/" + t]
            a = math.atan2(o["y"], o["x"]) - 0.9 * team_agents[t]
            put(v, "team/" + t, a)
        else:
            put(v, "org", -math.pi / 2 + h01(name) * 2 * math.pi)
    return placed


# ------------------------------------------------------------------ a note and its lines

def _line_offset(j, half, min_gap):
    c = _line_spacing(min_gap)
    j0 = ((half + 0.75 * min_gap) / c) ** 2
    r = c * math.sqrt(j0 + j)
    a = (j0 + j) * GOLDEN + 0.6
    return r * math.cos(a), r * math.sin(a)


def _ordered_lines(note, union):
    """Line order with each supersession chain together, oldest first."""
    ids = list(note["lines"])
    sup_by = {i: [s for s in union["lines"][i].get("sup_by", []) if s in ids] for i in ids}
    prev = {}
    for i, succ in sup_by.items():
        for s in succ:
            prev[s] = i
    out, done = [], set()
    for i in ids:
        if i in done:
            continue
        head = i
        while head in prev and prev[head] not in done:
            head = prev[head]
        cur = head
        while cur and cur not in done:
            out.append(cur)
            done.add(cur)
            nxt = [s for s in sup_by.get(cur, []) if s not in done]
            cur = nxt[0] if nxt else None
        if i not in done:
            out.append(i)
            done.add(i)
    return out


def _settle(count, half, min_gap, line_r):
    """`count` sunflower places round a note at (0, 0), relaxed until no two are closer
    than min_gap, none sits on the note's centre mark and all lie within
    foot - 0.5 * min_gap. Fixed order and iteration count. Returns [[dx, dy], ...]."""
    pts = [list(_line_offset(j, half, min_gap)) for j in range(count)]
    lim = _cluster_r(count, half, min_gap) - 0.5 * min_gap
    keep = max(min_gap, 1.15 * half + line_r + 3)
    cell = min_gap
    for _ in range(RELAX_ITER):
        grid = {}
        for i, p in enumerate(pts):
            grid.setdefault((int(math.floor(p[0] / cell)), int(math.floor(p[1] / cell))), []).append(i)
        moved = 0
        for i in range(count):
            pi = pts[i]
            gx, gy = int(math.floor(pi[0] / cell)), int(math.floor(pi[1] / cell))
            for cx in (gx - 1, gx, gx + 1):
                for cy in (gy - 1, gy, gy + 1):
                    for j in grid.get((cx, cy), ()):
                        if j <= i:
                            continue
                        pj = pts[j]
                        dx, dy = pj[0] - pi[0], pj[1] - pi[1]
                        d = math.hypot(dx, dy)
                        if d >= min_gap:
                            continue
                        if d < 1e-6:
                            a = h01(str(i), str(j)) * 2 * math.pi
                            dx, dy, d = math.cos(a), math.sin(a), 1.0
                        push = (min_gap - d) / 2 + 0.01
                        ux, uy = dx / d, dy / d
                        pi[0] -= ux * push
                        pi[1] -= uy * push
                        pj[0] += ux * push
                        pj[1] += uy * push
                        moved += 1
        for p in pts:
            d = math.hypot(p[0], p[1])
            if d < keep - 1e-6:
                k = keep / d if d > 1e-6 else 0.0
                p[0], p[1] = (p[0] * k, p[1] * k) if k else (keep, 0.0)
                moved += 1
            elif d > lim + 1e-6:
                p[0], p[1] = p[0] * lim / d, p[1] * lim / d
                moved += 1
        if not moved:
            break
    return pts


# ------------------------------------------------------------------ packing

def _front_chain(cs):
    """Front-chain packing (the packSiblings method): cs = [{r}], in order; sets x, y.
    Each disc is placed tangent to two on the front chain, nearest the origin."""
    n = len(cs)
    if not n:
        return
    cs[0]["x"] = cs[0]["y"] = 0.0
    if n == 1:
        return
    cs[0]["x"], cs[1]["x"], cs[1]["y"] = -cs[1]["r"], cs[0]["r"], 0.0
    if n == 2:
        return

    def put(b, a, c):
        dx, dy = b["x"] - a["x"], b["y"] - a["y"]
        d2 = dx * dx + dy * dy
        if d2:
            a2, b2 = (a["r"] + c["r"]) ** 2, (b["r"] + c["r"]) ** 2
            if a2 > b2:
                x = (d2 + b2 - a2) / (2 * d2)
                y = math.sqrt(max(0.0, b2 / d2 - x * x))
                c["x"], c["y"] = b["x"] - x * dx - y * dy, b["y"] - x * dy + y * dx
            else:
                x = (d2 + a2 - b2) / (2 * d2)
                y = math.sqrt(max(0.0, a2 / d2 - x * x))
                c["x"], c["y"] = a["x"] + x * dx - y * dy, a["y"] + x * dy + y * dx
        else:
            c["x"], c["y"] = a["x"] + c["r"], a["y"]

    def hit(a, b):
        dr = a["r"] + b["r"] - 1e-6
        dx, dy = b["x"] - a["x"], b["y"] - a["y"]
        return dr > 0 and dr * dr > dx * dx + dy * dy
    nxt, prv = {}, {}

    def score(i):
        a, b = cs[i], cs[nxt[i]]
        ab = a["r"] + b["r"]
        dx = (a["x"] * b["r"] + b["x"] * a["r"]) / ab
        dy = (a["y"] * b["r"] + b["y"] * a["r"]) / ab
        return dx * dx + dy * dy
    put(cs[1], cs[0], cs[2])
    a, b, c = 0, 1, 2
    nxt[a], prv[c], nxt[b], prv[a], nxt[c], prv[b] = b, b, c, c, a, a
    i = 3
    while i < n:
        put(cs[a], cs[b], cs[i])
        j, k, sj, sk = nxt[b], prv[a], cs[b]["r"], cs[a]["r"]
        again = False
        while True:
            if sj <= sk:
                if hit(cs[j], cs[i]):
                    b = j
                    nxt[a], prv[b] = b, a
                    again = True
                    break
                sj += cs[j]["r"]
                j = nxt[j]
            else:
                if hit(cs[k], cs[i]):
                    a = k
                    nxt[a], prv[b] = b, a
                    again = True
                    break
                sk += cs[k]["r"]
                k = prv[k]
            if j == nxt[k]:
                break
        if again:
            continue
        c = i
        prv[c], nxt[c], nxt[a], prv[b] = a, b, c, c
        b = c
        aa = score(a)
        c2 = nxt[c]
        while c2 != b:
            ca = score(c2)
            if ca < aa:
                a, aa = c2, ca
            c2 = nxt[c2]
        b = nxt[a]
        i += 1


def _enclose(cs):
    """Moves cs = [{x, y, r, key}] so a near-minimal enclosing circle is centred on
    (0, 0); returns its radius. Fixed iteration count."""
    x0, x1 = min(c["x"] - c["r"] for c in cs), max(c["x"] + c["r"] for c in cs)
    y0, y1 = min(c["y"] - c["r"] for c in cs), max(c["y"] + c["r"] for c in cs)
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    for t in range(60):
        far = max(cs, key=lambda c: (math.hypot(c["x"] - cx, c["y"] - cy) + c["r"], c["key"]))
        fd = math.hypot(far["x"] - cx, far["y"] - cy) + far["r"]
        if fd < 1e-9:
            break
        k = 0.25 / (1 + t * 0.25)
        cx += (far["x"] - cx) * k * (1 - far["r"] / fd)
        cy += (far["y"] - cy) * k * (1 - far["r"] / fd)
    R = 0.0
    for c in cs:
        c["x"] -= cx
        c["y"] -= cy
        R = max(R, math.hypot(c["x"], c["y"]) + c["r"])
    return R


class _Discs:
    """Placed discs on a hash grid: is a new disc clear of all of them by a gap?"""

    def __init__(self, cell):
        self.cell, self.grid, self.all = max(cell, 1.0), {}, []

    def add(self, x, y, r):
        self.all.append((x, y, r))
        self.grid.setdefault((int(math.floor(x / self.cell)), int(math.floor(y / self.cell))), []).append((x, y, r))

    def clear(self, x, y, r, gap):
        gi, gj = int(math.floor(x / self.cell)), int(math.floor(y / self.cell))
        for i in (gi - 1, gi, gi + 1):
            for j in (gj - 1, gj, gj + 1):
                for ox, oy, orr in self.grid.get((i, j), ()):
                    need = r + orr + gap
                    if (x - ox) ** 2 + (y - oy) ** 2 < need * need:
                        return False
        return True


def _with_tag(c, w, h, ro, above, gap):
    """Makes c, the circle a note is packed as, hold a w x h strip for the note's title
    as well: under the part of the disc that is written on (radius ro), or over it. The
    circle's centre moves off the disc's; c.oy is the way back to the disc, c.ty the way
    to the strip's middle."""
    rf, y0 = c["r"], ro + gap
    y1 = y0 + h
    best = None
    for i in range(41):
        cy = y1 * i / 40.0
        rad = max(rf + cy, math.hypot(w / 2, y1 - cy), math.hypot(w / 2, y0 - cy))
        if best is None or rad < best[0] - 1e-9:
            best = (rad, cy)
    rad, cy = best
    sg = -1.0 if above else 1.0
    c["r"], c["oy"], c["ty"], c["tw"], c["th"] = rad, -sg * cy, sg * ((y0 + y1) / 2 - cy), w, h


def _on_top(cs, w, h, gap):
    """The middle of a w x h plate set on top of packed notes: above the written part of
    every disc and above every title strip under it, as low as it will go."""
    top = None
    for c in cs:
        ox, oy, orr = c["x"], c["y"] + c.get("oy", 0.0), c.get("ro", c["r"])
        dx = max(abs(ox) - w / 2, 0.0)
        if dx < orr + gap:
            y = oy - math.sqrt((orr + gap) ** 2 - dx * dx)
            top = y if top is None else min(top, y)
        if "tw" in c and abs(c["x"]) < (c["tw"] + w) / 2:
            y = c["y"] + c["ty"] - c["th"] / 2 - gap
            top = y if top is None else min(top, y)
    if top is None:
        top = min(c["y"] - c["r"] for c in cs)
    return 0.0, top - h / 2


def _island(terrs, weight, min_gap, words=None):
    """Steps 2 to 4 for one vault. terrs: [{id, districts: [{id, notes: [(id, radius)]}]}],
    notes in packing order. weight(a, b): edges between the notes of two territories.
    words: {"ro": {note: written radius}, "tag": {note: (w, h, above)},
    "plate": fn(district id, radius of its notes) -> (w, h, counts) or None}: room kept
    for titles and for folders' names (step 7).
    Sets, relative to the island's centre: t.x, t.y, t.r; d.x, d.y, d.r; d.cs[i].x, y
    (and d.cs[i].tag, d.plate, each [x, y, w, h, ...] round its middle, relative to the
    district). Returns the island's enclosing radius."""
    words = words or {}
    ro, tag, plate = words.get("ro") or {}, words.get("tag") or {}, words.get("plate")
    for t in terrs:
        for d in t["districts"]:
            d["cs"] = []
            for k, r in d["notes"]:
                c = {"key": k, "r": r + 0.35 * min_gap}
                if k in ro:
                    c["ro"] = ro[k]
                if k in tag:
                    _with_tag(c, tag[k][0], tag[k][1], ro.get(k, r), tag[k][2], 0.2 * min_gap)
                d["cs"].append(c)
            _front_chain(d["cs"])
            R = _enclose(d["cs"])
            pl = plate(d["id"], R) if plate else None
            if pl and pl[3] and len(t["districts"]) == 1:
                # A folder that is one district wears its plate as a cap: a row of small
                # discs over the plate, part of the folder's ground like its district's own
                # disc. Its neighbours then pack against the cap, not against a circle
                # drawn round plate and notes together, half of which would stand empty.
                bx, by = _on_top(d["cs"], pl[0], pl[1], 0.3 * min_gap)
                n = max(2, int(math.ceil(pl[0] / pl[1])))
                step = pl[0] / n
                rc = math.hypot(step / 2, pl[1] / 2) + 0.15 * min_gap
                d["caps"] = [{"x": bx - pl[0] / 2 + (i + 0.5) * step, "y": by, "r": rc, "key": "%s~cap%d" % (d["id"], i)}
                             for i in range(n)]
                d["plate"] = [bx, by, pl[0], pl[1], 1 if pl[2] else 0]
            elif pl:
                bx, by = _on_top(d["cs"], pl[0], pl[1], 0.3 * min_gap)
                mid = {"x": bx, "y": by, "r": 0.0, "key": "~m"}
                corners = [{"x": bx + sx * pl[0] / 2, "y": by + sy * pl[1] / 2, "r": 0.0, "key": "~%d" % i}
                           for i, (sx, sy) in enumerate(((-1, -1), (1, -1), (1, 1), (-1, 1)))]
                R = _enclose(d["cs"] + corners + [mid])
                d["plate"] = [mid["x"], mid["y"], pl[0], pl[1], 1 if pl[2] else 0]
            for c in d["cs"]:                     # from the packed circle back to the disc itself
                if "tw" in c:
                    c["tag"] = [c["x"], c["y"] + c["ty"], c["tw"], c["th"]]
                c["y"] += c.get("oy", 0.0)
            d["r"] = R + 0.5 * min_gap
            d["key"] = d["id"]
        order = sorted(t["districts"], key=lambda d: (-d["r"], d["id"]))
        if len(order) > SNUG_MAX:                     # _snug tries every pair: too slow for this many
            cs = [{"key": d["id"], "r": d["r"] + 0.3 * min_gap} for d in order]
            _front_chain(cs)
            for d, c in zip(order, cs):
                d["x"], d["y"] = c["x"], c["y"]
        else:
            placed = {}
            for d in order:
                d["x"], d["y"] = _snug(0.0, 0.0, d["r"], placed, 0.6 * min_gap, pull=1.0) if placed else (0.0, 0.0)
                placed[d["id"]] = d
        t["caps"] = [dict(c, x=d["x"] + c["x"], y=d["y"] + c["y"]) for d in t["districts"] for c in d.get("caps", ())]
        t["r"] = _enclose(t["districts"] + t["caps"])
    gap = 0.8 * min_gap
    discs = _Discs(2 * max(d["r"] for t in terrs for d in t["districts"]) + gap)
    done = []
    for t in sorted(terrs, key=lambda t: (-t["r"], t["id"])):
        t["x"] = t["y"] = 0.0
        if done:
            sw = sx = sy = 0.0
            for o in done:
                w = weight(t["id"], o["id"])
                sw, sx, sy = sw + w, sx + w * o["x"], sy + w * o["y"]
            px, py = (sx / sw, sy / sw) if sw else (0.0, 0.0)
            cands = []
            for d in sorted(t["districts"], key=lambda d: (-d["r"], d["id"]))[:6]:
                for ox, oy, orr in discs.all:
                    rr = orr + d["r"] + gap
                    for k in range(16):
                        a = k * math.pi / 8
                        cx, cy = ox + rr * math.cos(a) - d["x"], oy + rr * math.sin(a) - d["y"]
                        cands.append((round(math.hypot(cx - px, cy - py) + math.hypot(cx, SQUASH * cy), 3),
                                      round(cx, 2), round(cy, 2)))
            cands.sort()
            for _s, cx, cy in cands:
                if all(discs.clear(cx + d["x"], cy + d["y"], d["r"], gap - 0.01) for d in t["districts"] + t["caps"]):
                    t["x"], t["y"] = cx, cy
                    break
        done.append(t)
        for d in t["districts"] + t["caps"]:
            discs.add(t["x"] + d["x"], t["y"] + d["y"], d["r"])
    # centre the island on the circle that holds its district discs
    flat = [{"x": t["x"] + d["x"], "y": t["y"] + d["y"], "r": d["r"], "key": d.get("id") or d["key"]}
            for t in terrs for d in t["districts"] + t["caps"]]
    before = {c["key"]: (c["x"], c["y"]) for c in flat}
    R = _enclose(flat)
    first = flat[0]
    sx, sy = first["x"] - before[first["key"]][0], first["y"] - before[first["key"]][1]
    for t in terrs:
        t["x"] += sx
        t["y"] += sy
    return R


def _near(layout, a, b):
    """Are two territories neighbours: two of their district discs within 2 * min_gap?"""
    mg = layout["params"]["min_gap"]
    D = layout["districts"]
    for i in layout["tree"]["territories"][a]["districts"]:
        for j in layout["tree"]["territories"][b]["districts"]:
            p, q = D.get(i), D.get(j)
            if p and q and math.hypot(p["x"] - q["x"], p["y"] - q["y"]) < p["r"] + q["r"] + 2 * mg:
                return True
    return False


def _hue(layout, tid):
    """A territory's ink, 0 to 11: from the hash of its vault and folder, the first one
    no other territory of the vault has taken and that stands at least two steps round the
    wheel from every neighbour's (so two pinks never share a border); failing that the
    first one free; when all twelve are taken, the first one no neighbour has. A vault that
    is one territory has none: it wears its kind's colour."""
    t = layout["tree"]["territories"][tid]
    if t["kind"] == "vault":
        return None
    start = int(h01(t["vault"] + "/" + t["folder"]) * HUES) % HUES
    used, close = set(), set()
    for oid, o in layout["tree"]["territories"].items():
        h = (layout["territories"].get(oid) or {}).get("hue")
        if oid == tid or o["vault"] != t["vault"] or h is None:
            continue
        used.add(h)
        if _near(layout, tid, oid):
            close.add(h)
    def apart(a, b):                  # steps round the wheel of eleven; the twelfth ink is a neutral
        if a == HUES - 1 or b == HUES - 1:
            return 0 if a == b else 3
        d = abs(a - b) % (HUES - 1)
        return min(d, HUES - 1 - d)
    for gap in (2, 1):
        for k in range(HUES):
            c = (start + k) % HUES
            if c not in used and all(apart(c, o) >= gap for o in close):
                return c
    for k in range(HUES):
        if (start + k) % HUES not in close:
            return (start + k) % HUES
    return start


# ------------------------------------------------------------------ code

def code_pos(layout, repo, path, commit=False, stack=None):
    """A code file's (or commit's) place inside its repository's reef: the angle and the
    distance from the reef's centre are hashes of the path. With stack=(file_path, k), a
    commit sits k steps outward from that file, on the line from the reef's centre
    through it, oldest nearest. A commit asked about on its own sits on the rim."""
    rp = layout["reefs"].get(repo)
    if not rp:
        return None
    unit = layout["params"]["line_r"] / BASE_LINE_R
    key = stack[0] if stack else path
    a = 2 * math.pi * h01(repo, key)
    rr = 0.85 * rp["r"] * math.sqrt(h01(repo, key, "r"))
    if stack:
        rr += (20 + 17 * stack[1]) * unit
    elif commit:
        rr = rp["r"] + 14 * unit
    return [round(rp["x"] + rr * math.cos(a), 1), round(rp["y"] + rr * math.sin(a), 1)]


# ------------------------------------------------------------------ room for words

def _rows(title):
    """A title on one row, or split in two at the space nearest its middle."""
    title = title[:34]
    if len(title) <= TITLE_WRAP or " " not in title:
        return [title]
    cuts = [i for i, ch in enumerate(title) if ch == " "]
    i = min(cuts, key=lambda i: (abs(i - len(title) / 2), i))
    return [title[:i], title[i + 1:]]


def _words(terrs, tree, notes, feet, written, min_gap, line_r):
    """What _island keeps room for in one vault (step 7). A small vault (one territory):
    a strip for every note's title, and a plate for the name of each of its folders when
    it has two or more. A large one: a plate for each folder's name and counts, on top of
    the largest of its districts. Sizes are text sizes in px times the world units a px is
    at the zoom the vault is first seen at; both are functions of this vault alone."""
    keys = [k for t in terrs for d in t["districts"] for k, _r in d["notes"]]
    small = tree["territories"][terrs[0]["id"]]["kind"] == "vault"
    if small:
        px = line_r / SMALL_PX
    else:
        px = BIG_PX * math.sqrt(math.sqrt(sum((feet[k] + 0.35 * min_gap) ** 2 for k in keys) / 0.55) * min_gap)
    ro = {k: written(k) for k in keys} if small else {}
    tag, carrier = {}, {}

    def counts(ds):
        n = sum(len(d["notes"]) for d in ds)
        m = sum(len(notes[k]["lines"]) for d in ds for k, _r in d["notes"])
        return "%d note%s · %d line%s" % (n, "" if n == 1 else "s", m, "" if m == 1 else "s")
    for t in terrs:
        if small:
            named = [d for d in t["districts"] if tree["districts"][d["id"]]["name"]] if len(t["districts"]) > 1 else []
            for d in t["districts"]:
                one = len(d["notes"]) == 1 and d in named      # a folder of one note: its title goes under the folder's name
                for k, _r in d["notes"]:
                    rows = _rows(atlas.title_date(notes[k]["note"])[0])
                    tag[k] = ((max(len(r) for r in rows) * TITLE_PX + 8) * px, len(rows) * TITLE_ROW * px, one)
            for d in named:
                carrier[d["id"]] = (tree["districts"][d["id"]]["name"], counts([d]))
        else:
            d = sorted(t["districts"], key=lambda d: (-len(d["notes"]), d["id"]))[0]
            carrier[d["id"]] = (tree["territories"][t["id"]]["name"], counts(t["districts"]))

    def plate(did, R):
        if did not in carrier:
            return None
        name, cnt = carrier[did]
        sz = 12.5 if small else min(26.0, max(12.5, 0.15 * R / px))
        w = max(CAP_EM * sz * len(name), COUNT_PX * len(cnt) if cnt else 0.0) + (6 if small else 12)
        h = 1.22 * sz + (16 if cnt else 0) + (3 if small else 6)
        return min(w, max(2.3 * R / px, 150.0)) * px, h * px, bool(cnt), not small
    return {"ro": ro, "tag": tag, "plate": plate}


# ------------------------------------------------------------------ the whole picture

def place(roster, union):
    line_r = LINE_R
    min_gap = 2 * line_r + 4
    tree = atlas.tree(union)
    imp = atlas.importance(union["notes"], union["lines"], union["edges"])
    notes = union["notes"]
    half = {k: note_half(len(notes[k]["lines"])) for k in tree["terr"]}
    feet = {k: foot(len(notes[k]["lines"]), min_gap) for k in tree["terr"]}
    # edges between territories of one vault: what "most linked" means
    link = {}
    for e in union["edges"]:
        a = tree["terr"].get(atlas.note_of(e["from"], union["lines"]))
        b = tree["terr"].get(atlas.note_of(e["to"], union["lines"]))
        if a and b and a != b and tree["territories"][a]["vault"] == tree["territories"][b]["vault"]:
            key = (a, b) if a < b else (b, a)
            link[key] = link.get(key, 0) + 1
    islands, isl_r = {}, {}
    for tid in sorted(tree["territories"]):
        t = tree["territories"][tid]
        ds = [{"id": did, "notes": [(k, feet[k]) for k in sorted(tree["districts"][did]["notes"],
                                                              key=lambda k: (-imp[k], notes[k]["note"]))]}
              for did in t["districts"]]
        islands.setdefault(t["vault"], []).append({"id": tid, "districts": ds})
    settled = {}

    def settle(n):                        # the places of a note of n lines, the same for every such note
        if n not in settled:
            settled[n] = _settle(cap(n), note_half(n), min_gap, line_r)
        return settled[n]

    def written(k):                       # the radius of the part of a disc that is written on
        n = len(notes[k]["lines"])
        if n <= 0:
            return feet[k]
        far = max(math.hypot(p[0], p[1]) for p in settle(n)[:n])
        return min(feet[k], max(far + 0.85 * min_gap, 1.15 * min_gap))
    for v in sorted(islands):
        isl_r[v] = _island(islands[v], lambda a, b: link.get((a, b) if a < b else (b, a), 0), min_gap,
                           _words(islands[v], tree, notes, feet, written, min_gap, line_r))
    all_vaults = roster_vaults(roster)
    vaults = all_vaults + sorted(v for v in set(union["vaults"]) | set(islands) if v not in all_vaults)
    # The coast round an island is as wide as the island calls for, each on its own: one
    # width for all, taken from the largest, would tell a lens how large a sealed island is.
    floor_pad = 0.8 * min_gap
    pads = {v: min(max(0.06 * isl_r[v], floor_pad), 3.5 * min_gap) for v in isl_r}
    fit = {v: (isl_r[v] + pads[v] + 0.75 * min_gap) if v in isl_r else 0.0 for v in vaults}
    # Slots of one kind share one size, each kind on its own, so a slot sealed to a lens
    # does not show how much it holds. The org slot is alone of its kind; every identity
    # of a demo root reads it.
    unit = line_r / BASE_LINE_R
    floor = {"org": 1.6 * MIN_R * unit, "team": 1.2 * MIN_R * unit}
    kind_r = {}
    for v in vaults:
        k = vault_kind(v)
        kind_r[k] = max(kind_r.get(k, floor.get(k, MIN_R * unit)), fit[v])
    radius = {v: kind_r[vault_kind(v)] for v in vaults}
    cell_gap = 2.25 * min_gap                # (and more between two large slots: _sea)
    slots = _place_cells(roster, radius, cell_gap)
    for v in vaults:                      # a vault no roster entry explains
        if v not in slots:
            r = radius[v]
            x, y = _nearest_free(0.0, 0.0, r, slots, cell_gap)
            slots[v] = {"x": x, "y": y, "r": r, "kind": vault_kind(v), "angle": math.atan2(y, x)}
    # centre the archipelago, then the reefs round it
    cx = (min(s["x"] - s["r"] for s in slots.values()) + max(s["x"] + s["r"] for s in slots.values())) / 2
    cy = (min(s["y"] - s["r"] for s in slots.values()) + max(s["y"] + s["r"] for s in slots.values())) / 2
    for s in slots.values():
        s["x"] -= cx
        s["y"] -= cy
    far = max(math.hypot(s["x"], s["y"]) + s["r"] for s in slots.values())
    reefs = {}
    taken = dict(slots)
    repos = sorted(union["repos"], key=lambda r: r["id"])
    for i, rp in enumerate(repos):
        r = min(max(5.5 * math.sqrt(max(rp["files"], 0)) + 20, 60.0), 160.0) * unit
        a = -math.pi / 2 + 2 * math.pi * i / len(repos)
        x, y = _snug(1.2 * far * math.cos(a), 1.2 * far * math.sin(a), r, taken, cell_gap, pull=1.0)
        reefs[rp["id"]] = taken["reef:" + rp["id"]] = {"x": x, "y": y, "r": r, "files": rp["files"]}
    # avatars: the side of the slot an identity's harbour is on. Away from the middle and
    # turned off the straight-out line, where the nearest other slot is farthest. The
    # page puts the marker on the coast along `ang`; x, y here is an estimate for bounds.
    avatars = {}
    for ident in roster.identities():
        kind, name = ident.split(":", 1)
        v = kind + "/" + name
        s = slots.get(v)
        if not s:
            continue
        base = math.atan2(s["y"], s["x"]) if (abs(s["x"]) > 1e-6 or abs(s["y"]) > 1e-6) else -math.pi / 2
        best = None
        for turn in (0.95, -0.95, 1.5, -1.5, 2.2, -2.2):
            ang = base + turn
            d = s["r"] + 26
            x, y = s["x"] + d * math.cos(ang), s["y"] + d * math.sin(ang)
            clear = min([math.hypot(x - o["x"], y - o["y"]) - o["r"] for w, o in taken.items() if w != v] + [999])
            score = (clear >= 22, round(clear, 3))
            if best is None or score > best[0]:
                best = (score, ang, x, y)
        _, ang, x, y = best
        avatars[ident] = {"x": x, "y": y, "ang": round(ang, 4), "kind": kind, "slot": v,
                          "owner": (roster.agents.get(name) or {}).get("owner") if kind == "agent" else None}
    # the world's bounds, and its centre at (0, 0)
    xs, ys = [], []
    for s in slots.values():
        xs += [s["x"] - s["r"], s["x"] + s["r"]]
        ys += [s["y"] - s["r"] - 30, s["y"] + s["r"] + 30]
    for av in avatars.values():
        xs.append(av["x"])
        ys.append(av["y"])
    for rp in reefs.values():
        xs += [rp["x"] - rp["r"] - min_gap, rp["x"] + rp["r"] + min_gap]
        ys += [rp["y"] - rp["r"] - 2 * min_gap, rp["y"] + rp["r"] + 2 * min_gap]
    ox, oy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
    w, h = max(xs) - min(xs) + 40, max(ys) - min(ys) + 40
    out = {"slots": {}, "avatars": {}, "pos": {}, "half": {}, "foot": {}, "spare": {}, "reefs": {},
           "territories": {}, "districts": {}, "plates": {}, "tags": {}, "tree": tree,
           "bounds": [round(-w / 2, 1), round(-h / 2, 1), round(w / 2, 1), round(h / 2, 1)],
           "params": {"line_r": round(line_r, 3), "min_gap": round(min_gap, 3), "coast_pad": round(floor_pad, 3),
                      "cell_gap": round(cell_gap, 3)}}
    for v, s in slots.items():
        out["slots"][v] = {"x": round(s["x"] - ox, 1), "y": round(s["y"] - oy, 1), "r": round(s["r"], 1), "kind": s["kind"],
                           "angle": round(s["angle"], 5)}
        # a sealed island, or one nothing is written in, is drawn as a token: one size for a
        # kind, far smaller than its slot, so it neither crowds the map nor hints at a size
        tok = min(TOKEN_MAX * s["r"], TOKEN.get(s["kind"], 1.0) * MIN_R * unit)
        # and it stands at the side of its slot nearest the middle of the map, by the coast
        # of its neighbours, not alone in the middle of a slot sized for the largest of its kind
        sx, sy = s["x"] - ox, s["y"] - oy
        far_ = math.hypot(sx, sy)
        move = min(max(s["r"] - tok - 0.5 * min_gap, 0.0), far_)
        out["slots"][v].update(token=round(tok, 1), tx=round(sx - (sx / far_ * move if far_ > 1e-6 else 0.0), 1),
                               ty=round(sy - (sy / far_ * move if far_ > 1e-6 else 0.0), 1))
        if v in pads:
            out["slots"][v]["pad"] = round(pads[v], 3)
    for ident, av in avatars.items():
        out["avatars"][ident] = dict(av, x=round(av["x"] - ox, 1), y=round(av["y"] - oy, 1))
    for k, rp in reefs.items():
        out["reefs"][k] = {"x": round(rp["x"] - ox, 1), "y": round(rp["y"] - oy, 1), "r": round(rp["r"], 1), "files": rp["files"]}
    # notes at their place in the island, lines at their settled places round the note
    for v in sorted(islands):
        s = out["slots"][v]
        for t in islands[v]:
            tx, ty = s["x"] + t["x"], s["y"] + t["y"]
            out["territories"][t["id"]] = {"x": round(tx, 1), "y": round(ty, 1), "r": round(t["r"], 1), "hue": None}
            if t["caps"]:                 # the discs over its name's plate: ground of this folder too
                out["territories"][t["id"]]["caps"] = [[round(tx + c["x"], 1), round(ty + c["y"], 1), round(c["r"], 1)] for c in t["caps"]]
            for d in t["districts"]:
                dx, dy = tx + d["x"], ty + d["y"]
                out["districts"][d["id"]] = {"x": round(dx, 1), "y": round(dy, 1), "r": round(d["r"], 1)}
                if "plate" in d:          # a folder's name: its own, or its territory's on a large island
                    pl = d["plate"]
                    whose = t["id"] if tree["territories"][t["id"]]["kind"] != "vault" else d["id"]
                    out["plates"][whose] = [round(dx + pl[0], 1), round(dy + pl[1], 1), round(pl[2], 1), round(pl[3], 1), pl[4]]
                for c in d["cs"]:
                    k = c["key"]
                    n = notes[k]
                    nx, ny = round(dx + c["x"], 1), round(dy + c["y"], 1)
                    out["pos"][k] = [nx, ny]
                    out["half"][k] = round(half[k], 1)
                    out["foot"][k] = round(feet[k], 1)
                    if "tag" in c:
                        out["tags"][k] = [round(dx + c["tag"][0], 1), round(dy + c["tag"][1], 1), round(c["tag"][2], 1), round(c["tag"][3], 1)]
                    if not n["lines"]:
                        continue
                    pts = settle(len(n["lines"]))
                    for j, i in enumerate(_ordered_lines(n, union)):
                        out["pos"][i] = [round(nx + pts[j][0], 1), round(ny + pts[j][1], 1)]
                    out["spare"][k] = [[round(nx + p[0], 1), round(ny + p[1], 1)] for p in pts[len(n["lines"]):]]
    for v in sorted(islands):             # inks, largest territory first
        for t in sorted(islands[v], key=lambda t: (-t["r"], t["id"])):
            out["territories"][t["id"]]["hue"] = _hue(out, t["id"])
    for c in union["code"].values():
        p = code_pos(out, c["repo"], c["path"])
        if p:
            out["pos"][c["id"]] = p
    out["pos"] = dict(sorted(out["pos"].items()))
    return out


# ------------------------------------------------------------------ after a write

def add_line(layout, note_id, line_id, n_existing):
    """Incremental: a new line takes the note's next reserved place, so nothing else
    moves and the footprint keeps its size. A note written past its reserve goes on
    along the sunflower, and only then does its footprint grow."""
    pos = layout["pos"]
    if line_id in pos or note_id not in pos:
        return pos.get(line_id)
    spare = layout["spare"].get(note_id)
    if spare:
        pos[line_id] = spare.pop(0)
        return pos[line_id]
    mg = layout["params"]["min_gap"]
    nx, ny = pos[note_id]
    hs = layout["half"].get(note_id, note_half(1))
    j = max(n_existing, layout.setdefault("past", {}).get(note_id, 0))
    for _ in range(60):
        dx, dy = _line_offset(j, hs, mg)
        x, y = nx + dx, ny + dy
        ok = all(math.hypot(x - p[0], y - p[1]) >= mg for k, p in pos.items()
                 if k.startswith("l|") and abs(x - p[0]) < 3 * mg and abs(y - p[1]) < 3 * mg)
        j += 1
        if ok:
            break
    layout["past"][note_id] = j
    pos[line_id] = [round(x, 1), round(y, 1)]
    reach = round(math.hypot(x - nx, y - ny) + 0.5 * mg + 0.05, 1)
    if reach > layout["foot"].get(note_id, 0):
        layout["foot"][note_id] = reach
        _grow(layout, note_id)
    return pos[line_id]


def _disc(layout, district, x, y, ft):
    """The disc (x, y, r) a district would have with one more note of footprint `ft` at
    (x, y). A district of the first layout that already holds the place is as it was;
    otherwise it becomes the circle round what it was and the note, so it gives up no
    ground and shifts toward the note: widened about a fixed centre it would take ground
    from every neighbour at once. One made since the layout (layout["made"]) began as
    the disc of a single note, with no room kept round it, and is the circle round its
    notes."""
    mg = layout["params"]["min_gap"]
    d = layout["districts"].get(district)
    if d is None:
        return x, y, ft + 0.85 * mg
    if district in layout.get("made", ()):
        pos, foot_of = layout["pos"], layout["foot"]
        return _round([(pos[k][0], pos[k][1], foot_of[k] + 0.85 * mg) for k in layout["tree"]["districts"][district]["notes"]
                       if k in pos and pos[k] != [x, y]] + [(x, y, ft + 0.85 * mg)])
    if math.hypot(x - d["x"], y - d["y"]) + ft + 0.85 * mg <= d["r"]:
        return d["x"], d["y"], d["r"]
    return _round([(d["x"], d["y"], d["r"]), (x, y, ft + 0.85 * mg)])


def _grow(layout, note_id):
    """A district's disc (_disc), and its territory's circle, widened to hold a note's disc."""
    did = layout["tree"]["dist"].get(note_id)
    d = layout["districts"].get(did)
    if not d:
        return
    x, y = layout["pos"][note_id]
    hx, hy, need = _disc(layout, did, x, y, layout["foot"][note_id])
    if (hx, hy, need) != (d["x"], d["y"], d["r"]):
        d["x"], d["y"], d["r"] = round(hx, 1), round(hy, 1), round(need + 0.1, 1)
    tid = layout["tree"]["terr"][note_id]
    t = layout["territories"].get(tid)
    if t is None:
        layout["territories"][tid] = {"x": d["x"], "y": d["y"], "r": d["r"], "hue": None}
        layout["territories"][tid]["hue"] = _hue(layout, tid)
        return
    need = round(math.hypot(d["x"] - t["x"], d["y"] - t["y"]) + d["r"] + 0.05, 1)
    if need > t["r"]:
        t["r"] = need


def _cover(rect):
    """Discs (x, y, r) that cover a rectangle [x, y, w, h, ...] round its middle: what a
    new note keeps clear of where words are written."""
    x, y, w, h = rect[:4]
    r = h / 2
    n = max(1, int(math.ceil(w / max(h, 1e-6))))
    return [(x - w / 2 + (i + 0.5) * w / n, y, max(r, w / n / 2) * 1.2) for i in range(n)]


def _round(cs):
    """A near-least circle (x, y, r) round the discs cs = [(x, y, r)], by the fixed steps
    of _enclose; nothing is moved."""
    cx = (min(c[0] - c[2] for c in cs) + max(c[0] + c[2] for c in cs)) / 2
    cy = (min(c[1] - c[2] for c in cs) + max(c[1] + c[2] for c in cs)) / 2
    for t in range(60):
        far = max(cs, key=lambda c: (math.hypot(c[0] - cx, c[1] - cy) + c[2], c))
        fd = math.hypot(far[0] - cx, far[1] - cy) + far[2]
        if fd < 1e-9:
            break
        k = 0.25 / (1 + t * 0.25)
        cx += (far[0] - cx) * k * (1 - far[2] / fd)
        cy += (far[1] - cy) * k * (1 - far[2] / fd)
    return cx, cy, max(math.hypot(c[0] - cx, c[1] - cy) + c[2] for c in cs)


def _keeps(layout, vault, district, x, y, disc, ft, share=1.0):
    """Would every note still stand on its own folder's ground if `district` took a note
    of footprint `ft` at (x, y) and its disc became `disc` = (x, y, r)? The page gives
    ground to the district disc that is nearest in power distance (d^2 - r^2), so a disc
    that grows or moves takes the border with it; this asks the same question of the new
    note and of every note of the folders near by, its own too: the whole footprint, not
    the centre alone (`share` of it: 1 the whole, 0 the centre), and a margin over for the
    page's warp. The other folders are every
    other district of the vault: those of another territory, and those of its own (the
    folders of a small vault are the districts of its one territory). A note that stood
    too near a border before is not held against a place that leaves the border where it
    was."""
    D, tree, pos, foot_of = layout["districts"], layout["tree"], layout["pos"], layout["foot"]
    was = D.get(district)
    hx, hy, r = disc
    same = was is not None and (hx, hy) == (was["x"], was["y"]) and r <= was["r"]
    terr = tree["districts"][district]["terr"]
    mg = layout["params"]["min_gap"]
    slack = (0.6 * mg) ** 2

    def pd(px, py, d):
        return (px - d["x"]) ** 2 + (py - d["y"]) ** 2 - d["r"] ** 2

    def own(px, py):
        return (px - hx) ** 2 + (py - hy) ** 2 - r * r
    notes = [] if same else [(pos[k], foot_of.get(k, 0.0)) for k in tree["districts"][district]["notes"] if k in pos]
    for oid in tree["territories"]:
        o_t = tree["territories"][oid]
        if o_t["vault"] != vault:
            continue
        # (the caps over a folder's name are that folder's ground among the vault's folders,
        # and no sub-folder's: the page divides a folder among its sub-folders by their discs alone)
        for cx, cy, cr in (layout["territories"].get(oid) or {}).get("caps", ()) if oid != terr else ():
            # (the difference of two power distances changes by twice the distance between the
            # centres for each unit a point moves toward the other disc: the footprint's reach)
            apart = math.hypot(cx - hx, cy - hy)
            for (qx, qy), f in [((x, y), ft)] + notes:
                if own(qx, qy) + slack + 2 * share * f * apart > (qx - cx) ** 2 + (qy - cy) ** 2 - cr * cr:
                    return False
        for did in o_t["districts"]:
            o = D.get(did)
            if not o or did == district:
                continue
            apart = math.hypot(o["x"] - hx, o["y"] - hy)
            if apart > r + o["r"] + mg:
                continue
            for (qx, qy), f in [((x, y), ft)] + notes:
                if own(qx, qy) + slack + 2 * share * f * apart > pd(qx, qy, o):
                    return False
            if same:
                continue
            for k in tree["districts"][did]["notes"]:
                q = pos.get(k)
                if q and pd(q[0], q[1], o) + slack + 2 * share * foot_of.get(k, 0.0) * apart > own(q[0], q[1]):
                    return False
    return True


def _spot(touch, every, R, tx, ty, outside, ok=None):
    """The free place for a disc of radius R nearest (tx, ty), among those touching one
    or two of the discs `touch`, clear of all the discs `every`; places inside the island
    come first, and a place `ok` refuses is passed over. Discs are (x, y, r). None when
    there is no such place."""
    discs = _Discs(2 * max([c[2] for c in every] + [R]))
    for c in every:
        discs.add(*c)
    cands = []
    for ax, ay, ar in touch:                                  # touching one disc
        for k in range(16):
            a = k * math.pi / 8
            cands.append((ax + (ar + R) * math.cos(a), ay + (ar + R) * math.sin(a)))
    for i, (ax, ay, ar) in enumerate(touch):                  # touching two
        for bx, by, br in touch[i + 1:]:
            ra, rb = ar + R, br + R
            dx, dy = bx - ax, by - ay
            d = math.hypot(dx, dy)
            if d < 1e-9 or d > ra + rb or d < abs(ra - rb):
                continue
            l = (ra * ra - rb * rb + d * d) / (2 * d)
            h = math.sqrt(max(ra * ra - l * l, 0.0))
            mx, my = ax + dx * l / d, ay + dy * l / d
            cands.append((mx - dy * h / d, my + dx * h / d))
            cands.append((mx + dy * h / d, my - dx * h / d))
    for _o, _s, cx, cy in sorted((outside(cx, cy, R), round(math.hypot(cx - tx, cy - ty), 3), round(cx, 2), round(cy, 2))
                                 for cx, cy in cands):
        if discs.clear(cx, cy, R, -0.01) and (ok is None or ok(cx, cy)):
            return cx, cy
    return None


def add_note(layout, vault, note_id, district, n_lines=0):
    """Incremental: a note written since the layout. In a district already on the map it
    takes the free place nearest the district's centre among those touching one or two
    of the district's discs, and the district's disc grows if it must. A district not yet
    on the map (atlas.home made its record) is placed against the island as it stands,
    as a territory is in place(); when the island has no room left for a whole district,
    the note takes a free place among the island's notes and its district is that one
    disc (and, being made here with no room kept round it, the circle round its notes as
    more come: _disc). No node that exists moves, no note is set where words are written,
    and a place is refused if taking it would leave any note on another folder's ground
    (_keeps: every footprint whole, failing that half of each, then the centres alone);
    only when no place at all passes is the nearest free one taken regardless, and the
    vault is listed in layout["crowded"]: the next start lays it out afresh. Returns
    [x, y]."""
    pos = layout["pos"]
    if note_id in pos:
        return pos[note_id]
    s = layout["slots"].get(vault)
    tree = layout["tree"]
    rec = tree["districts"].get(district)
    if not s or not rec:
        return None
    P = layout["params"]
    mg, line_r = P["min_gap"], P["line_r"]
    ft = foot(n_lines, mg)
    R = ft + 0.35 * mg
    inner = s["r"] - s.get("pad", P["coast_pad"]) - 0.75 * mg          # the island keeps inside this
    D = layout["districts"]
    isle = [d for d in sorted(tree["districts"]) if tree["districts"][d]["vault"] == vault and d in D]
    every = [(pos[k][0], pos[k][1], layout["foot"][k] + 0.35 * mg)
             for d in isle for k in tree["districts"][d]["notes"] if k in pos]
    for d in isle:                                      # and the ground kept for words
        for k in tree["districts"][d]["notes"]:
            if k in layout.get("tags", {}):
                every += _cover(layout["tags"][k])
        for key in (d, tree["districts"][d]["terr"]):
            if key in layout.get("plates", {}) and (key == d or tree["territories"][key]["districts"][0] == d):
                every += _cover(layout["plates"][key])

    def among(touch, tx, ty):
        # a place that keeps every footprint on its own folder's ground; failing that half
        # of each, then the centres alone
        for share in (1.0, 0.5, 0.0):
            for near in touch:
                at = _spot(near, every, R, tx, ty, outside,
                           lambda cx, cy: _keeps(layout, vault, district, cx, cy, _disc(layout, district, cx, cy, ft), ft, share))
                if at is not None:
                    return at
        return None

    def outside(x, y, r):
        return math.hypot(x - s["x"], y - s["y"]) + r > inner + 1e-6
    here = D.get(district)
    x, y = s["x"], s["y"]
    if here is None:
        rd = R + 0.5 * mg
        if isle:
            t = layout["territories"].get(rec["terr"])
            px, py = (t["x"], t["y"]) if t else (s["x"], s["y"])
            gap = 0.8 * mg
            discs = _Discs(2 * max(D[d]["r"] for d in isle) + 2 * rd + gap)
            for d in isle:
                discs.add(D[d]["x"], D[d]["y"], D[d]["r"])
            cands = []
            for ox, oy, orr in discs.all:
                for k in range(16):
                    a = k * math.pi / 8
                    cx, cy = ox + (orr + rd + gap) * math.cos(a), oy + (orr + rd + gap) * math.sin(a)
                    if not outside(cx, cy, rd):
                        cands.append((round(math.hypot(cx - px, cy - py) + math.hypot(cx - s["x"], SQUASH * (cy - s["y"])), 3),
                                      round(cx, 2), round(cy, 2)))
            found = next(((cx, cy) for _s, cx, cy in sorted(cands) if discs.clear(cx, cy, rd, gap - 0.01)), None)
            if found is None:
                found = among([every], px, py)
            if found is None:
                layout.setdefault("crowded", set()).add(vault)
                found = _spot(every, every, R, px, py, outside) or _nearest_free(
                    px, py, R, {i: {"x": c[0], "y": c[1], "r": c[2]} for i, c in enumerate(every)}, 0.0, step=0.5 * mg)
            x, y = found
        x, y = round(x, 1), round(y, 1)
        D[district] = {"x": x, "y": y, "r": round(rd + 0.05, 1)}
        layout.setdefault("made", set()).add(district)
    else:
        mine = [(pos[k][0], pos[k][1], layout["foot"][k] + 0.35 * mg) for k in rec["notes"] if k in pos]
        found = among([mine, every], here["x"], here["y"])    # (hemmed in: any free place by the island's notes)
        if found is None:
            layout.setdefault("crowded", set()).add(vault)
            found = _spot(mine, every, R, here["x"], here["y"], outside) or _nearest_free(
                here["x"], here["y"], R, {i: {"x": c[0], "y": c[1], "r": c[2]} for i, c in enumerate(every)}, 0.0, step=0.5 * mg)
        x, y = round(found[0], 1), round(found[1], 1)
    pos[note_id] = [x, y]
    hs = note_half(n_lines)
    layout["half"][note_id] = round(hs, 1)
    layout["foot"][note_id] = round(ft, 1)
    if n_lines > 0:
        layout["spare"][note_id] = [[round(x + p[0], 1), round(y + p[1], 1)] for p in _settle(cap(n_lines), hs, mg, line_r)]
    rec["notes"].append(note_id)
    tree["dist"][note_id], tree["terr"][note_id] = district, rec["terr"]
    _grow(layout, note_id)
    return pos[note_id]
