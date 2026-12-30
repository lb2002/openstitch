"""Buchstaben-Aufbau nach Vorbild handdigitalisierter Stickschriften.

Eine gute Stickschrift wird nicht aus dem Skelett eines Buchstabens erraten, sondern von Hand
aufgebaut: Beim T zum Beispiel zuerst die zwei Balkenhälften (beide enden auf der Stammitte),
dann der Stamm, der von unter dem Balken bis zum Fuss läuft und die Naht verdeckt, zuletzt der Fuss.
Die Sprossen (Stichrichtung) stehen dabei immer quer zum Strich, nie gefächert.

Dieses Modul nimmt den Aufbau aus einer solchen Schrift (Ink/Stitch-Schriften, SIL OFL) und legt
ihn auf den echten Umriss des Buchstabens: Lage, Richtung, Reihenfolge und Überlappungen kommen
aus der Vorlage, die Breite jeder Säule wird am echten Umriss gemessen. Passt die Vorlage nicht
gut genug (andere Schriftart), wird nichts erzwungen: dann übernimmt wieder die Skelett-Methode.
"""
from __future__ import annotations

import functools
import math
import re

from shapely.geometry import LineString, MultiPoint, Point, Polygon
from shapely.ops import unary_union

Pt = tuple[float, float]

MIN_COVERAGE = 0.88   # so viel der Buchstabenfläche müssen die Säulen decken
MAX_SPILL = 0.06      # so viel darf (über 0.3 mm hinaus) neben den Buchstaben fallen
FAITHFUL_COVERAGE = 0.88  # Profi-Aufbau 1:1: so viel des Logo-Buchstabens muss er treffen
FAITHFUL_SPILL = 0.12
SERIFS_FROM_LOGO = True  # Profi-Schrift 1:1: fehlende Serifen/Füsschen des Logos als kurze Säulen
STROKE_EVEN = 0.8    # dünne Striche mind. 80 % des Stamms (gestickt gleichmässiger)
MIN_SATIN_W = 1.2   # mm: schmalere Satinsäulen wirken gestickt wie ein Steppstich
MIN_RUNG_ANGLE = 45.0  # Grad: flacher zum Strich gestickt wirkt wie Längsfäden, dick und unruhig
JOIN_TOL = 0.035      # Anteil der Buchstabenhöhe: Schienenpunkt liegt im Innern = Verbindungsstelle


def _d(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


def template_names() -> tuple[str, ...]:
    from .glyph_templates import TEMPLATES
    return tuple(sorted(TEMPLATES))


def _load(name: str) -> dict:
    from .glyph_templates import TEMPLATES
    if name in TEMPLATES:
        return TEMPLATES[name]["glyphs"]
    # lokale, lizenzierte Melco-Alphabete (nur wenn auf diesem Rechner vorhanden, nie im Repo)
    from .melco_local import melco_glyphs
    return melco_glyphs(name)


def glyph_from_name(name: str) -> str:
    """'TREEMONT - T' → 'T' (so heissen die Buchstaben eines importierten Schriftzugs)."""
    m = re.search(r" - (\S)$", name or "")
    return m.group(1) if m else ""


def _col_polygon(r0, r1):
    p = Polygon(list(r0) + list(reversed(r1)))
    return p.buffer(0) if not p.is_valid else p


@functools.cache
def _glyph(name: str, ch: str):
    """Vorlage eines Zeichens: Säulen mit ausgerichteten Schienen + Umriss der Vorlage."""
    cols = _load(name).get(ch)
    if not cols:
        return None
    out = []
    for c in cols:
        r0 = [tuple(p) for p in c["r0"]]
        r1 = [tuple(p) for p in c["r1"]]
        if _d(r0[0], r1[0]) + _d(r0[-1], r1[-1]) > _d(r0[0], r1[-1]) + _d(r0[-1], r1[0]):
            r1 = r1[::-1]
        rungs = [[tuple(p) for p in r] for r in c.get("rungs", [])]
        out.append((r0, r1, rungs))
    union = unary_union([_col_polygon(r0, r1) for r0, r1, _ in out])
    return out, union


def _pairs(r0, r1, rungs, step: float):
    """Schienenpaare (A auf r0, B auf r1) im Abstand ~step, abschnittsweise zwischen den Sprossen
    proportional verteilt – wie Ink/Stitch es tut. Dadurch folgen die Stiche der Sprossenrichtung."""
    l0, l1 = LineString(r0), LineString(r1)
    marks = [(0.0, 0.0)]
    for rg in rungs:
        rl = LineString(rg)
        i0, i1 = rl.intersection(l0), rl.intersection(l1)
        if i0.is_empty or i1.is_empty:
            continue
        p0 = i0 if isinstance(i0, Point) else i0.centroid if i0.geom_type != "MultiPoint" else i0.geoms[0]
        p1 = i1 if isinstance(i1, Point) else i1.centroid if i1.geom_type != "MultiPoint" else i1.geoms[0]
        marks.append((l0.project(p0), l1.project(p1)))
    marks.append((l0.length, l1.length))
    marks.sort()
    clean = [marks[0]]
    for m in marks[1:]:
        if m[0] > clean[-1][0] + 1e-6 and m[1] > clean[-1][1] + 1e-6:
            clean.append(m)
    if clean[-1] != marks[-1]:
        clean[-1] = marks[-1]
    pairs = []
    for (a0, b0), (a1, b1) in zip(clean, clean[1:]):
        n = max(1, math.ceil(max(a1 - a0, b1 - b0) / step))
        for k in range(n):
            t = k / n
            pa = l0.interpolate(a0 + (a1 - a0) * t)
            pb = l1.interpolate(b0 + (b1 - b0) * t)
            pairs.append(((pa.x, pa.y), (pb.x, pb.y)))
    pa, pb = l0.interpolate(l0.length), l1.interpolate(l1.length)
    pairs.append(((pa.x, pa.y), (pb.x, pb.y)))
    return pairs


def _ray_piece(poly, c: Pt, u: Pt, reach: float):
    """Stück der Geraden c ± u·reach im Polygon, das c enthält (oder ihm am nächsten liegt)."""
    a = (c[0] - u[0] * reach, c[1] - u[1] * reach)
    b = (c[0] + u[0] * reach, c[1] + u[1] * reach)
    inter = LineString([a, b]).intersection(poly)
    if inter.is_empty:
        return None
    pieces = [g for g in getattr(inter, "geoms", [inter]) if g.geom_type == "LineString" and g.length > 0.05]
    if not pieces:
        return None
    cp = Point(c)
    best = min(pieces, key=lambda g: g.distance(cp))
    if best.distance(cp) > 0.6:
        return None
    vals = sorted(((p[0] - c[0]) * u[0] + (p[1] - c[1]) * u[1]) for p in best.coords)
    return vals[0], vals[-1]


def _drop_crossings(cross):
    """Gekreuzte Querschnitte (Fächer an engen Ecken) in einen sauberen Fächer verwandeln:
    die Innenseite bleibt am Drehpunkt stehen, nur die Aussenseite läuft weiter – so machen es
    Profi-Digitalisierer an Serifen und Ecken. Gekreuzte Stiche gäben sonst Knubbel."""
    out = [cross[0]] if cross else []
    for m, L, R in cross[1:]:
        _, L0, R0 = out[-1]
        if LineString([L0, R0]).crosses(LineString([L, R])):
            x = LineString([L0, R0]).intersection(LineString([L, R]))
            if x.geom_type != "Point":
                continue
            # Innenseite = die Seite näher am Kreuzungspunkt
            if _d((x.x, x.y), L) < _d((x.x, x.y), R):
                L = L0
            else:
                R = R0
            if _d(L, R) < 0.3:
                continue
            m = ((L[0] + R[0]) / 2, (L[1] + R[1]) / 2)
        out.append((m, L, R))
    return out


def _smooth(vals, win=2):
    out = []
    for i in range(len(vals)):
        lo, hi = max(0, i - win), min(len(vals), i + win + 1)
        w = vals[lo:hi]
        out.append(sum(w) / len(w))
    return out


def template_columns(poly, ch: str, spacing: float, name: str | None = None):
    """Säulen (Listen von (c, L, R)) für den Buchstaben `ch` nach Vorlage, in Stickreihenfolge.

    Gibt None zurück, wenn keine Vorlage existiert oder sie nicht gut auf den Umriss passt."""
    if not ch or poly is None or poly.is_empty:
        return None
    if name and name.startswith("direkt:"):
        # Profi-Schrift unverändert: nur Grösse und Lage vom Logo-Buchstaben
        try:
            g = _glyph(name[len("direkt:"):], ch)
        except (OSError, ValueError, KeyError):
            g = None
        res = _fit_faithful(poly, g, spacing, check=False, direct=True) if g is not None else None
        return res[0] if res else None
    names = [name] if name and name != "auto" else list(template_names())
    best = None
    for nm in names:
        try:
            g = _glyph(nm, ch)
        except (OSError, ValueError, KeyError):
            g = None
        if g is None:
            continue
        # Ob die Vorlage passt, wird immer gleich (bei 0.4 mm) entschieden – sonst kippte ein
        # Buchstabe je nach Dichte zwischen Vorlage und Skelett hin und her
        res = _fit_faithful(poly, g, 0.4)
        if res is not None and (best is None or res[1] > best[1][1]):
            best = (nm, res)
    if best is None:
        return None
    if abs(spacing - 0.4) < 1e-9:
        return best[1][0]
    res = _fit_faithful(poly, _glyph(best[0], ch), spacing, check=False)
    return res[0] if res else None


def _median(v):
    v = sorted(v)
    n = len(v)
    return 0.0 if not n else (v[n // 2] if n % 2 else (v[n // 2 - 1] + v[n // 2]) / 2)


@functools.lru_cache(maxsize=256)
def _align_cached(key, poly_wkb, tunion_wkb, x0):
    from scipy.optimize import minimize
    from shapely import wkb
    from shapely.affinity import affine_transform
    poly = wkb.loads(poly_wkb)
    tunion = wkb.loads(tunion_wkb)
    area = poly.area

    def cost(v):
        sx, sy, ox, oy = v
        if sx <= 0 or sy <= 0:
            return 10.0
        t = affine_transform(tunion, [sx, 0, 0, sy, ox, oy])
        inter = t.intersection(poly).area
        return -(inter - 1.5 * (t.area - inter)) / area
    r = minimize(cost, x0, method="Nelder-Mead",
                 options={"xatol": 0.01, "fatol": 1e-4, "maxiter": 400,
                          "initial_simplex": [x0, [x0[0] * 1.06, x0[1], x0[2], x0[3]],
                                              [x0[0], x0[1] * 1.06, x0[2], x0[3]],
                                              [x0[0], x0[1], x0[2] + 0.4, x0[3]],
                                              [x0[0], x0[1], x0[2], x0[3] + 0.4]]})
    v = r.x
    # nur massvolle Korrekturen (sonst schrumpft die Vorlage auf einen Teil des Buchstabens)
    if not (0.85 < v[0] / x0[0] < 1.15 and 0.9 < v[1] / x0[1] < 1.1):
        return tuple(x0)
    return tuple(v)


def _align(poly, tunion, sx, sy, ox, oy):
    try:
        return _align_cached(None, poly.wkb, tunion.wkb, (sx, sy, ox, oy))
    except Exception:  # noqa: BLE001 – Einpassen ist nur eine Verbesserung
        return sx, sy, ox, oy


def _min_rung_angle(columns, min_rungs: int = 20) -> float:
    """Kleinster Median-Winkel (Grad) zwischen Stichrichtung und Strichrichtung über alle Säulen
    mit mindestens `min_rungs` Sprossen. 90 = quer zum Strich, 0 = längs."""
    worst = 90.0
    for col in columns:
        cs = [c for c, _, _ in col]
        if len(cs) < min_rungs:
            continue
        angs = []
        for i in range(2, len(cs) - 2):
            tx, ty = cs[i + 2][0] - cs[i - 2][0], cs[i + 2][1] - cs[i - 2][1]
            _, L, R = col[i]
            ux, uy = R[0] - L[0], R[1] - L[1]
            tl, ul = math.hypot(tx, ty), math.hypot(ux, uy)
            if tl < 1e-6 or ul < 1e-6:
                continue
            angs.append(math.degrees(math.acos(min(1.0, abs(tx * ux + ty * uy) / (tl * ul)))))
        if angs:
            worst = min(worst, _median(angs))
    return worst


def _fit_faithful(poly, glyph, spacing, check: bool = True, direct: bool = False):
    """Profi-Aufbau 1:1 übernehmen – so wie Profi-Stickschriften gebaut sind:

    * ein Strich = eine Säule, Stichrichtung und Enden (Serifen, Stossfugen) genau wie in der Vorlage
    * die Säulen stossen nur aneinander; nichts wird an den Ecken nachgemessen oder aufgefächert
    * vom echten Umriss übernommen wird je Säule nur die Strichstärke (ein Faktor) und eine kleine
      Verschiebung quer zum Strich (Lage des Strichs), gemessen in der Säulenmitte."""
    cols, tunion = glyph
    ta = tunion.bounds
    pb = poly.bounds
    tw, th = ta[2] - ta[0], ta[3] - ta[1]
    if tw <= 0 or th <= 0:
        return None
    sx, sy = (pb[2] - pb[0]) / tw, (pb[3] - pb[1]) / th
    if not (0.6 < sx / sy < 1.7):
        return None
    ox, oy = pb[0] - ta[0] * sx, pb[1] - ta[1] * sy
    # Lage + Grösse so einpassen, dass die Striche der Vorlage auf den Strichen des Logos liegen
    # (die Umrandung allein täuscht: Serifenfüsse machen das Logo breiter als die Vorlage)
    sx, sy, ox, oy = _align(poly, tunion, sx, sy, ox, oy)

    def mp(p):
        return (ox + p[0] * sx, oy + p[1] * sy)

    tb = tunion.boundary
    join_tol = JOIN_TOL * th
    step_t = max(spacing, 0.2) / 2.0 / max(sx, sy)
    raw_cols = []
    ratios_all = []
    for r0, r1, rungs in cols:
        prs = []
        meas = []
        pairs = _pairs(r0, r1, rungs, step_t)
        n = len(pairs)
        for i, (A, B) in enumerate(pairs):
            a, b = mp(A), mp(B)
            w = _d(a, b)
            if w < 1e-6:
                continue
            u = ((b[0] - a[0]) / w, (b[1] - a[1]) / w)
            c = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
            prs.append((c, u, w))
            # gemessen wird nur in der Säulenmitte und nicht an Verbindungsstellen
            if not (0.2 * n <= i <= 0.8 * n):
                continue
            if (tb.distance(Point(A)) > join_tol and tunion.contains(Point(A))) or \
                    (tb.distance(Point(B)) > join_tol and tunion.contains(Point(B))):
                continue
            piece = _ray_piece(poly, c, u, 1.9 * w / 2 + 0.6)
            if piece is None:
                continue
            lo, hi = piece
            if hi - lo <= 0.1 or lo < -(0.95 * w + 0.35) or hi > 0.95 * w + 0.35:
                continue
            meas.append(((hi - lo) / w, (lo + hi) / 2))
        if len(prs) < 2:
            continue
        r = _median([m[0] for m in meas]) if len(meas) >= 2 else None
        off = _median([m[1] for m in meas]) if len(meas) >= 2 else 0.0
        if r is not None:
            ratios_all.append(r)
        raw_cols.append((prs, r, off))
    if not raw_cols:
        return None
    r_glob = _median(ratios_all) if ratios_all else 1.0
    r_glob = max(0.7, min(1.6, r_glob))
    if direct:
        # Profi-Schrift 1:1, aber so kräftig wie das Logo (nie dünner als die Vorlage)
        r_glob = max(1.0, r_glob)
    columns, quads = [], []
    poly_wide = poly.buffer(0.35)
    # dickster Strich des Buchstabens (Stamm): an ihm messen sich die dünnen Striche
    w_stem = max((_median([w for _, _, w in prs]) for prs, _, _ in raw_cols), default=0.0) * r_glob
    for prs, r, off in raw_cols:
        if direct:
            r = r_glob
            # Haarstriche der Druckschrift sind für Satin zu dünn: nach dem Sticken zieht der
            # Stoff sie zusammen, sie sähen wie ein Steppstich aus, und der Buchstabe wirkt
            # ungleichmässig → jede Säule mindestens MIN_SATIN_W und STROKE_EVEN × Stammbreite
            wm = _median([w for _, _, w in prs]) * r
            floor = max(MIN_SATIN_W, STROKE_EVEN * w_stem)
            if 0 < wm < floor:
                r *= floor / wm
        else:
            r = r_glob if r is None else max(0.75 * r_glob, min(1.35 * r_glob, r))
        off = 0.0  # Lage aus der Vorlage: einzeln verschobene Säulen träfen sich nicht mehr
        cross = []
        for c, u, w in prs:
            cc = (c[0] + u[0] * off, c[1] + u[1] * off)
            h = w * r / 2
            lo, hi = -h, h
            if direct and r > 1.0:
                # breiter gemacht: nicht über den Logo-Buchstaben hinaus wachsen (sonst stossen
                # Nachbarbuchstaben zusammen, z. B. R-Bein an E-Fuss)
                pc = _ray_piece(poly_wide, cc, u, h + 1.0)
                if pc is not None:
                    lo = max(lo, min(pc[0], -w / 2))
                    hi = min(hi, max(pc[1], w / 2))
            L = (cc[0] + u[0] * lo, cc[1] + u[1] * lo)
            R = (cc[0] + u[0] * hi, cc[1] + u[1] * hi)
            cross.append((((L[0] + R[0]) / 2, (L[1] + R[1]) / 2), L, R))
        for (_, L0, R0), (_, L1, R1) in zip(cross, cross[1:]):
            q = MultiPoint([L0, R0, R1, L1]).convex_hull
            if q.area > 0:
                quads.append(q)
        columns.append(cross)
    cov = unary_union(quads)
    bars = _serif_bars(poly, cov, spacing)
    if direct and not SERIFS_FROM_LOGO:
        return columns, 1.0
    if direct and bars is None:
        return columns, 1.0
    if bars is None:
        return None
    for bar in bars:
        # Füsschen/Serife vor dem Strich sticken, der darauf steht – er deckt die Stossfuge
        bq = unary_union([MultiPoint([a[1], a[2], b[2], b[1]]).convex_hull for a, b in zip(bar, bar[1:])])
        at = len(columns)
        for k, col in enumerate(columns):
            if any(bq.buffer(0.2).intersects(LineString([L, R])) for _, L, R in col):
                at = k
                break
        columns.insert(at, bar)
        quads.append(bq)
    if not check:
        return columns, 1.0
    if _min_rung_angle(columns) < MIN_RUNG_ANGLE:
        return None  # Stiche lägen fast längs zum Strich (z. B. dicke M-Diagonale der Times)
    cov = unary_union(quads)
    coverage = cov.intersection(poly).area / poly.area
    spill = cov.difference(poly.buffer(0.3)).area / poly.area
    if coverage < FAITHFUL_COVERAGE or spill > FAITHFUL_SPILL:
        return None
    return columns, coverage - spill


def _serif_bars(poly, cov, spacing):
    """Was die Vorlage nicht abdeckt (Serifenfüsse, Spitzen des Logos), wird wie in Profi-Schriften
    eine eigene kurze, gerade Säule – quer gestickt, unter den Strich geschoben. Sind die Reste keine
    schmalen Balken (andere Schriftart), gibt es None: dann passt die Vorlage nicht."""
    from shapely.affinity import rotate
    left = poly.difference(cov.buffer(0.08))
    left = left.buffer(-0.12).buffer(0.12)
    pieces = [g for g in getattr(left, "geoms", [left]) if g.geom_type == "Polygon" and g.area > 0.12]
    if not pieces:
        return []
    # Stücke, die nebeneinander auf einer Linie liegen (Fuss links + rechts vom Stamm), gehören
    # zu einem Balken, der unter dem Stamm durchläuft
    groups = []
    for pc in sorted(pieces, key=lambda g: -g.area):
        for grp in groups:
            u = unary_union(grp + [pc])
            r = u.minimum_rotated_rectangle
            if pc.distance(unary_union(grp)) < 3.0 and r.area < 2.2 * u.area + 0.4:
                grp.append(pc)
                break
        else:
            groups.append([pc])
    bars = []
    for grp in groups:
        u = unary_union(grp)
        rect = u.minimum_rotated_rectangle
        if rect.geom_type != "Polygon":
            continue
        c = list(rect.exterior.coords)[:4]
        e0, e1 = _d(c[0], c[1]), _d(c[1], c[2])
        if e0 >= e1:
            a, b, wdir = c[0], c[1], (c[2][0] - c[1][0], c[2][1] - c[1][1])
        else:
            a, b, wdir = c[1], c[2], (c[3][0] - c[2][0], c[3][1] - c[2][1])
        length, width = max(e0, e1), min(e0, e1)
        if width > 1.6 or length < 1.3 * width:
            if u.area > max(0.6, 0.04 * poly.area):
                return None   # grosser Rest, kein Balken → Vorlage passt nicht
            continue
        region = poly.intersection(rect.buffer(0.15, join_style=2))
        ux, uy = (b[0] - a[0]) / length, (b[1] - a[1]) / length
        wl = math.hypot(*wdir)
        vx, vy = wdir[0] / wl, wdir[1] / wl
        mid0 = (a[0] + vx * width / 2, a[1] + vy * width / 2)
        n = max(2, int(math.ceil(length / (max(spacing, 0.2) / 2))))
        cross = []
        for i in range(n + 1):
            t = 0.08 + 0.84 * i / n   # Enden nicht spitz auslaufen lassen
            cpt = (mid0[0] + ux * length * t, mid0[1] + uy * length * t)
            piece = _ray_piece(region, cpt, (vx, vy), width + 0.4)
            if piece is None:
                continue
            lo, hi = piece
            if hi - lo < 0.25:
                continue
            L = (cpt[0] + vx * lo, cpt[1] + vy * lo)
            R = (cpt[0] + vx * hi, cpt[1] + vy * hi)
            cross.append((((L[0] + R[0]) / 2, (L[1] + R[1]) / 2), L, R))
        if len(cross) >= 3:
            bars.append(cross)
    return bars


def _fit(poly, glyph, spacing, check: bool = True):
    cols, tunion = glyph
    ta = tunion.bounds
    pb = poly.bounds
    tw, th = ta[2] - ta[0], ta[3] - ta[1]
    if tw <= 0 or th <= 0:
        return None
    sx, sy = (pb[2] - pb[0]) / tw, (pb[3] - pb[1]) / th
    if not (0.6 < sx / sy < 1.7):   # ganz andere Proportionen → andere Schrift
        return None

    def mp(p):
        return (pb[0] + (p[0] - ta[0]) * sx, pb[1] + (p[1] - ta[1]) * sy)

    tb = tunion.boundary
    edge_band = poly.boundary.buffer(0.3)
    join_tol = JOIN_TOL * th
    # Querschnitte im Abstand spacing/2 (Satin wechselt bei jedem die Seite → je Kante = spacing)
    step_t = max(spacing, 0.2) / 2.0 / max(sx, sy)
    columns = []
    quads = []
    for r0, r1, rungs in cols:
        raw = []
        for A, B in _pairs(r0, r1, rungs, step_t):
            a, b = mp(A), mp(B)
            w = _d(a, b)
            if w < 1e-6:
                continue
            u = ((b[0] - a[0]) / w, (b[1] - a[1]) / w)
            c = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
            h = w / 2
            # Verbindungsstelle: Schienenpunkt liegt im Innern der Vorlage (z. B. Ende der
            # T-Balkenhälfte im Stamm, Stammanfang unter dem Balken). Dort gibt es keinen Rand zum
            # Messen – die Breite wird vom nächsten gemessenen Querschnitt übernommen.
            ja = tb.distance(Point(A)) > join_tol and tunion.contains(Point(A))
            jb = tb.distance(Point(B)) > join_tol and tunion.contains(Point(B))
            lim = 1.9 * h + 0.35   # fetter als die Vorlage ja, aber nicht quer in andere Striche
            lim_t = 3.0 * h + 0.8  # an freien Enden (Serifen) darf die Säule weiter aufgehen
            piece = _ray_piece(poly, c, u, lim_t + 0.5)
            lo = hi = None
            if piece is not None:
                lo, hi = piece
                lo = None if ja or lo < -lim_t else lo
                hi = None if jb or hi > lim_t else hi
            elif not (ja and jb):
                continue   # Vorlage ragt hier über den Buchstaben hinaus
            raw.append([c, u, h, lo, hi, lim, ja or jb])
        if len(raw) < 2:
            continue
        # Kanten müssen stetig verlaufen: Sprünge (Strahl läuft in einen anderen Strich) und
        # Verbindungsstellen werden vom Nachbarn übernommen, ausgehend von einem sicheren Querschnitt.
        n = len(raw)
        both = [i for i in range(n) if raw[i][3] is not None and raw[i][4] is not None]
        if not both:
            continue
        seed = min(both, key=lambda i: abs(i - n / 2))
        jump = 0.3 + max(spacing, 0.2)
        # Freies Ende (Serife, Strichende) oder Verbindung? Am freien Ende darf die Kante der
        # Serifenausrundung folgen, an Verbindungen nicht (dort liefe der Strahl in den Nachbarstrich).
        free_end = {1: not any(r[6] for r in raw[-3:]), -1: not any(r[6] for r in raw[:3])}
        dl_s, dr_s = [0.0] * n, [0.0] * n
        for side, store, sign in ((3, dl_s, -1), (4, dr_s, 1)):
            store[seed] = max(-raw[seed][5], min(raw[seed][5], raw[seed][side]))
            for direction, rng in ((1, range(seed + 1, n)), (-1, range(seed - 1, -1, -1))):
                prev = store[seed]
                for i in rng:
                    v = raw[i][side]
                    lim = raw[i][5]
                    opening = v is not None and free_end[direction] and sign * v > sign * prev
                    # Serife geht auf: zulassen (bis lim_t); sonst Sprünge/Verbindungen glätten
                    if not opening and (v is None or abs(v - prev) > jump or abs(v) > lim):
                        v = prev
                    store[i] = v
                    prev = v
        sec = [(raw[i][0], dl_s[i], dr_s[i], raw[i][1]) for i in range(n) if dr_s[i] - dl_s[i] >= 0.25]
        if len(sec) < 2:
            continue
        dls = _smooth([s[1] for s in sec])
        drs = _smooth([s[2] for s in sec])
        cross = []
        for (c, _, _, u), dl, dr in zip(sec, dls, drs):
            L = (c[0] + u[0] * dl, c[1] + u[1] * dl)
            R = (c[0] + u[0] * dr, c[1] + u[1] * dr)
            m = ((L[0] + R[0]) / 2, (L[1] + R[1]) / 2)
            cross.append((m, L, R))
        cross = _drop_crossings(cross)
        # Stiche, die längs auf dem Rand liegen (letzter Fächerstrahl an einer Serifenecke),
        # sähen wie ein loser Faden auf der Kante aus → weglassen
        cross = [x for x in cross if not (_d(x[1], x[2]) > 0.8 and edge_band.contains(LineString([x[1], x[2]])))] \
            if len(cross) > 4 else cross
        for (_, L0, R0), (_, L1, R1) in zip(cross, cross[1:]):
            q = MultiPoint([L0, R0, R1, L1]).convex_hull
            if q.area > 0:
                quads.append(q)
        columns.append(cross)
    if not columns or not quads:
        return None
    if not check:
        return columns, 1.0
    if _min_rung_angle(columns) < MIN_RUNG_ANGLE:
        return None  # Stiche lägen fast längs zum Strich (z. B. dicke M-Diagonale der Times)
    cov = unary_union(quads)
    coverage = cov.intersection(poly).area / poly.area
    spill = cov.difference(poly.buffer(0.3)).area / poly.area
    if coverage < MIN_COVERAGE or spill > MAX_SPILL:
        return None
    # Bleiben Stellen offen, die eine Füllung bräuchten, passt die Vorlage nicht wirklich (andere
    # Schriftart): Flickstellen sähen schlechter aus als die Skelett-Methode → lieber die nehmen.
    left = poly.difference(cov.buffer(0.1)).buffer(-0.25).buffer(0.35)
    if not left.is_empty and left.area > max(0.6, 0.01 * poly.area):
        return None
    return columns, coverage - spill
