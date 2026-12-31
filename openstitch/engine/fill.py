"""Tatami-Füllstich mit Abschnittszerlegung, Musterversatz und unsichtbaren Wegen.

Arbeitsweise:
1. Polygon so drehen, dass die Stichrichtung horizontal liegt.
2. Reihen im Abstand `spacing` mit dem Polygon schneiden.
3. Reihensegmente zu Abschnitten verketten (Boustrophedon-Zerlegung), sodass jeder
   Abschnitt in einem Zug hin und her gestickt werden kann.
4. Abschnitte nach dem nächstgelegenen Einstieg ordnen; Wege dazwischen laufen entlang
   der Kontur (verdeckt) statt mit Sprungstichen.
5. Stichpunkte liegen auf einem globalen Raster mit Musterversatz pro Reihe. Das ergibt
   die gleichmässige, „gewebte“ Optik von professionellem Tatami ohne sichtbare Linien.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from shapely.geometry import LineString, Point, Polygon, box
from shapely.prepared import prep

from .geom import (Pt, clean, dist, path_along_ring, polygons_of, resample_path, rotate_geom,
                   lines_of, resample_uniform, rotate_pt, subdivide)

TRAVEL_MAX_MM = 80.0   # längster Innenweg statt Schnitt innerhalb einer Fläche
COVERED_TRAVEL_MAX_MM = 250.0  # Wege, die der Deckstich später zudeckt

PATTERNS: dict[str, list[float]] = {
    # Versatz je Reihe als Bruchteil der Stichlänge
    "standard": [0.0, 0.4, 0.8, 0.2, 0.6],     # kaum sichtbare Diagonalen
    "diagonal": [0.0, 1 / 3, 2 / 3],          # klassisches Tatami mit leichter Diagonale
    "ziegel": [0.0, 0.5],                     # Ziegelmuster
    "wellen": [0.0, 0.25, 0.5, 0.75, 0.5, 0.25],
    "kontur": [0.0],                          # Organischer Kontur-Füllstich (folgt der Form!)
    "kreis": [0.0],                           # Kreisfüllung: konzentrische Kreise um einen Mittelpunkt
    "maeander": [0.0],                        # Mäander/Stippling: eine verschlungene Linie, die die Fläche füllt
}


MEANDER_MIN_SPACING = 0.8   # mm: dichter wäre kein Mäander mehr, sondern ein Fadenknäuel
MEANDER_MAX_CELLS = 20000


def meander_fill_runs(geom, spacing: float = 2.0, stitch_len: float = 2.5, start: Pt | None = None,
                      seed: int | None = None, zigzag_width: float = 0.0,
                      zigzag_spacing: float = 1.0) -> list[list[Pt]]:
    """Mäanderfüllung (Stippling, Ink/Stitch „meander fill“, Hatch „stipple“): eine geschwungene
    Linie, die sich nie kreuzt und die Fläche im Linienabstand `spacing` gleichmässig füllt.

    Verfahren: Raster mit Zellen von 2·spacing, zufälliger Spannbaum über die Zellen, dann einmal
    um den „dicken“ Baum herum (Rand des Baums, gepuffert um spacing/2). Benachbarte Bahnen liegen
    so genau `spacing` auseinander, die Linie ist geschlossen und kreuzungsfrei. Danach geglättet
    (Chaikin) für den runden Mäander-Look. Gleiche Form und Saat ergeben dieselbe Linie.

    zigzag_width > 0: die Linie wird als Zickzack dieser Breite gestickt (Spitze zu Spitze
    `zigzag_spacing`), das gibt den „Fell“-Look von Ink/Stitch."""
    import random
    from shapely.geometry import MultiLineString
    from shapely.ops import unary_union
    s = max(MEANDER_MIN_SPACING, float(spacing))
    out: list[list[Pt]] = []
    cur = start
    polys = polygons_of(clean(geom, 0.05))
    if cur is not None:
        polys.sort(key=lambda p: p.distance(Point(cur)))
    for poly in polys:
        inner = poly.buffer(-s / 2.0)
        if inner.is_empty:
            continue
        cell = 2.0 * s
        x0, y0, x1, y1 = inner.bounds
        nx, ny = int((x1 - x0) / cell) + 1, int((y1 - y0) / cell) + 1
        while nx * ny > MEANDER_MAX_CELLS:  # sehr grosse Fläche: gröberes Raster statt endloser Rechnung
            cell *= 1.25
            s = cell / 2.0
            nx, ny = int((x1 - x0) / cell) + 1, int((y1 - y0) / cell) + 1
        ox = x0 + ((x1 - x0) - (nx - 1) * cell) / 2.0
        oy = y0 + ((y1 - y0) - (ny - 1) * cell) / 2.0
        pin = prep(inner)
        cells = {(i, j) for i in range(nx) for j in range(ny) if pin.contains(Point(ox + i * cell, oy + j * cell))}
        if not cells:
            continue
        rnd = random.Random(seed if seed is not None else hash((round(poly.area, 3), round(x0, 3), round(y0, 3))) & 0xFFFFFFFF)
        # Knoten leicht verschoben: aus dem Rasterlabyrinth werden organische Bögen
        jit = {c: (ox + c[0] * cell + rnd.uniform(-0.3, 0.3) * s, oy + c[1] * cell + rnd.uniform(-0.3, 0.3) * s)
               for c in sorted(cells)}
        jit = {c: (p if pin.contains(Point(p)) else (ox + c[0] * cell, oy + c[1] * cell)) for c, p in jit.items()}
        seen: set = set()
        for root in sorted(cells):
            if root in seen:
                continue
            # Zufälliger Spannbaum (Tiefensuche mit zufälliger Nachbarreihenfolge, iterativ)
            seen.add(root)
            edges, nodes, stack, bad = [], [root], [root], set()
            while stack:
                c = stack[-1]
                nbr = [(c[0] + dx, c[1] + dy) for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1))]
                nbr = [n for n in nbr if n in cells and n not in seen and (c, n) not in bad]
                if not nbr:
                    stack.pop()
                    continue
                n = rnd.choice(nbr)
                # Verbindung nur, wenn die Strecke in der Fläche liegt (keine Abkürzung über eine Bucht)
                a, b = jit[c], jit[n]
                if not pin.contains(LineString([a, b])):
                    bad.add((c, n))
                    continue
                seen.add(n)
                edges.append((a, b))
                nodes.append(n)
                stack.append(n)
            if edges:
                thick = unary_union(MultiLineString(edges).buffer(s / 2.0, quad_segs=2))
            else:
                thick = Point(jit[nodes[0]]).buffer(s / 2.0)
            for tp in polygons_of(thick):
                ring = list(tp.exterior.coords)[:-1]
                if len(ring) < 3:
                    continue
                ring = list(LineString(ring + [ring[0]]).simplify(0.15 * s).coords)[:-1]
                # Glätten: Chaikin-Runden machen aus den Ecken weiche Bögen
                for _ in range(3):
                    sm = []
                    for k in range(len(ring)):
                        p, q = ring[k], ring[(k + 1) % len(ring)]
                        sm.append((0.75 * p[0] + 0.25 * q[0], 0.75 * p[1] + 0.25 * q[1]))
                        sm.append((0.25 * p[0] + 0.75 * q[0], 0.25 * p[1] + 0.75 * q[1]))
                    ring = sm
                if cur is not None:
                    k = min(range(len(ring)), key=lambda i: dist(ring[i], cur))
                    ring = ring[k:] + ring[:k]
                if zigzag_width > 0.2:
                    zs = max(0.3, float(zigzag_spacing)) / 2.0
                    base = resample_uniform(ring + [ring[0]], zs)
                    half = min(zigzag_width, 8.0) / 2.0  # darf breiter als der Linienabstand sein: Fell überlappt
                    pts = []
                    for k, p in enumerate(base):
                        q0, q1 = base[max(0, k - 1)], base[min(len(base) - 1, k + 1)]
                        dx, dy = q1[0] - q0[0], q1[1] - q0[1]
                        n = math.hypot(dx, dy) or 1.0
                        sg = half if k % 2 else -half
                        pts.append((p[0] - dy / n * sg, p[1] + dx / n * sg))
                else:
                    pts = resample_uniform(ring + [ring[0]], stitch_len)
                if len(pts) >= 2:
                    out.append(pts)
                    cur = pts[-1]
    return out


def circular_fill_runs(geom, spacing: float = 0.8, stitch_len: float = 3.0, center: Pt | None = None,
                       start: Pt | None = None, min_len: float = 0.5,
                       end_spacing: float | None = None) -> list[list[Pt]]:
    """Kreisfüllung (Ink/Stitch „circular fill“): Kreise im Reihenabstand um `center` (sonst um
    die Flächenmitte), auf die Form zugeschnitten. Benachbarte Bögen werden direkt verbunden,
    wenn das Verbindungsstück in der Form liegt; sonst beginnt ein neuer Lauf."""
    from shapely.ops import linemerge
    runs: list[list[Pt]] = []
    cur = start
    spacing = max(0.2, spacing)
    for poly in polygons_of(clean(geom, 0.05)):
        if center is not None:
            c = center
        else:
            pc = poly.centroid if poly.contains(poly.centroid) else poly.representative_point()
            c = (pc.x, pc.y)
        cx, cy = c
        R = max(dist(c, q) for q in poly.exterior.coords) + spacing
        r0 = 0.0 if not poly.contains(Point(c)) else spacing * 0.5
        r0 = max(r0, poly.exterior.distance(Point(c)) - spacing) if not poly.contains(Point(c)) else r0
        # Radien: Abstand wächst (end_spacing) linear vom Mittelpunkt zum äussersten Rand
        s1 = spacing if not end_spacing else max(0.2, end_spacing)
        radii, r = [], r0
        while r <= R + 1e-9 and len(radii) < 3000:
            radii.append(r)
            frac = 0.0 if R <= r0 else min(1.0, (r - r0) / (R - r0))
            r += spacing + (s1 - spacing) * frac
        ok = prep(poly.buffer(0.1))
        # Für Wege am Rand: vereinfachte Kontur (fein gezeichnete Blätter hätten zu viele Ecken)
        tpoly = poly.simplify(0.35, preserve_topology=True)
        tpoly = tpoly if tpoly.geom_type == "Polygon" and not tpoly.is_empty else poly
        rings_in = []
        for ip in polygons_of(poly.buffer(-0.25)):
            rings_in.append(ip.exterior)
            rings_in.extend(ip.interiors)
        arcs = []
        for r in radii:
            if r <= 1e-6:
                continue
            n = max(16, min(4000, int(2 * math.pi * r / 0.35)))
            ring = LineString([(cx + r * math.cos(2 * math.pi * i / n), cy + r * math.sin(2 * math.pi * i / n))
                               for i in range(n + 1)])
            inter = ring.intersection(poly)
            if inter.is_empty:
                continue
            if inter.geom_type == "MultiLineString":
                inter = linemerge(inter)
            # Stichlänge nach Krümmung: Sehne weicht höchstens 0.2 mm vom Kreis ab
            step = max(0.8, min(stitch_len, math.sqrt(8.0 * r * 0.2)))
            for ln in lines_of(inter):
                if ln.length >= min_len:
                    arcs.append((list(ln.coords), step))
        if not arcs:
            continue
        ends = [(a[0][0], a[0][-1]) for a in arcs]
        left = set(range(len(arcs)))
        run: list[Pt] = []
        while left:
            if cur is None:
                i = min(left, key=lambda j: math.hypot(ends[j][0][0] - cx, ends[j][0][1] - cy))
                rev = False
            else:
                i, rev = min(((j, False) for j in left), key=lambda t: dist(cur, ends[t[0]][0]))
                j2 = min(left, key=lambda j: dist(cur, ends[j][1]))
                if dist(cur, ends[j2][1]) < dist(cur, ends[i][0]):
                    i, rev = j2, True
            left.discard(i)
            a, step = arcs[i]
            a = a[::-1] if rev else a
            if dist(a[0], a[-1]) < 1e-6 and cur is not None:  # ganzer Kreis: am nächsten Punkt einsteigen
                k = min(range(len(a) - 1), key=lambda q: dist(a[q], cur))
                a = a[k:-1] + a[:k + 1]
            a = resample_uniform(a, step)
            gap = dist(run[-1], a[0]) if run else math.inf
            via = None
            if gap <= 1.0 or (gap <= 2.5 * max(spacing, s1) + 0.3 and ok.contains(LineString([run[-1], a[0]]))):
                # bis 1 mm auch über eine kleine Kerbe im Rand: ein Stich statt eines Sprungfadens
                via = subdivide(run[-1], a[0], stitch_len)
            elif gap <= 150.0:  # Weg innen am Rand entlang zum nächsten Bogen (wie Ink/Stitch), statt Sprung
                tr = inner_path(tpoly, run[-1], a[0], stitch_len, inset=0.15, max_len=max(8.0, 3.0 * gap))
                if tr is None and rings_in:
                    # Gezackte Blätter: der Weg innen herum ist zu verwinkelt, dann knapp innerhalb
                    # der Kante entlang (wie die normale Füllung) statt eines Sprungs
                    tr = _travel(poly, ok, rings_in, run[-1], a[0], stitch_len)
                if tr is not None:
                    via = list(tr) if tr and dist(tr[-1], a[0]) < 1e-6 else list(tr) + [a[0]]
            if via is not None:
                run.extend(via)
                run.extend(a[1:])
            else:
                if len(run) >= 2:
                    runs.append(run)
                run = list(a)
            cur = run[-1]
        if len(run) >= 2:
            runs.append(run)
    return runs


def contour_fill_runs(geom, spacing: float = 0.45, stitch_len: float = 2.8,
                      start: Pt | None = None) -> list[list[Pt]]:
    """Organischer Kontur-Füllstich (Contour / Spiral Fill):
    Stiche folgen konzentrischen Offset-Ringen von aussen nach innen – ideal für
    Tierfell, Blätter, Flammen und geschwungene Formen."""
    runs: list[list[Pt]] = []
    polys = polygons_of(clean(geom, 0.1))
    if start is not None:
        polys.sort(key=lambda p: p.exterior.distance(Point(start)))
    for poly in polys:
        cur_geom = poly
        pts: list[Pt] = []
        depth = 0
        while not cur_geom.is_empty and depth < 250:
            depth += 1
            sub_polys = polygons_of(cur_geom)
            if not sub_polys:
                break
            # Hauptring dieses Offset-Schritts
            for sp in sub_polys:
                ring = list(sp.exterior.coords)
                if len(ring) < 3:
                    continue
                if pts:
                    k = min(range(len(ring) - 1), key=lambda i: dist(ring[i], pts[-1]))
                    ring = ring[k:-1] + ring[:k + 1]
                    if dist(pts[-1], ring[0]) <= spacing * 4.0:
                        pts.extend(resample_path([pts[-1]] + ring, stitch_len)[1:])
                    else:
                        if len(pts) >= 2:
                            runs.append(pts)
                        pts = resample_path(ring, stitch_len)
                else:
                    anchor = runs[-1][-1] if runs else start
                    if anchor is not None:  # äusserster Ring beginnt beim Einstieg (bzw. beim nächsten Objekt)
                        k = min(range(len(ring) - 1), key=lambda i: dist(ring[i], anchor))
                        ring = ring[k:-1] + ring[:k + 1]
                    pts = resample_path(ring, stitch_len)
            cur_geom = cur_geom.buffer(-spacing * 1.15, join_style=1)
        if len(pts) >= 2:
            runs.append(pts)
    return runs


@dataclass
class _Seg:
    row: int
    y: float
    x0: float
    x1: float


def _row_segments(poly: Polygon, spacing: float, min_seg: float) -> list[list[_Seg]]:
    minx, miny, maxx, maxy = poly.bounds
    k0 = math.floor(miny / spacing)
    k1 = math.ceil(maxy / spacing)
    rows: list[list[_Seg]] = []
    for k in range(k0, k1 + 1):
        y = (k + 0.5) * spacing
        if y <= miny or y >= maxy:
            continue
        line = LineString([(minx - 1, y), (maxx + 1, y)])
        inter = poly.intersection(line)
        segs = []
        for g in getattr(inter, "geoms", [inter]):
            if isinstance(g, LineString) and not g.is_empty:
                xs = [c[0] for c in g.coords]
                x0, x1 = min(xs), max(xs)
                if x1 - x0 >= min_seg:
                    segs.append(_Seg(k, y, x0, x1))
        segs.sort(key=lambda s: s.x0)
        if segs:
            rows.append(segs)
    return rows


def _sections(rows: list[list[_Seg]], spacing: float) -> list[list[_Seg]]:
    done: list[list[_Seg]] = []
    open_secs: list[list[_Seg]] = []
    prev_row_k = None
    for segs in rows:
        k = segs[0].row
        if prev_row_k is not None and k - prev_row_k > 1:
            done.extend(open_secs)
            open_secs = []
        prev_row_k = k

        def ov(a: _Seg, b: _Seg) -> bool:
            return a.x0 < b.x1 and b.x0 < a.x1

        links_sec = {i: [j for j, s in enumerate(segs) if ov(sec[-1], s)] for i, sec in enumerate(open_secs)}
        links_seg = {j: [i for i, sec in enumerate(open_secs) if ov(sec[-1], s)] for j, s in enumerate(segs)}
        new_open = []
        used = set()
        for i, sec in enumerate(open_secs):
            js = links_sec[i]
            if len(js) == 1 and len(links_seg[js[0]]) == 1:
                sec.append(segs[js[0]])
                new_open.append(sec)
                used.add(js[0])
            else:
                done.append(sec)
        for j, s in enumerate(segs):
            if j not in used:
                new_open.append([s])
        open_secs = new_open
    done.extend(open_secs)
    return done


def _row_points(y: float, xa: float, xb: float, stitch_len: float, offset: float,
                min_len: float) -> list[Pt]:
    """Stichpunkte einer Reihe von xa nach xb (Richtung beliebig), inkl. Endpunkt, ohne Start."""
    lo, hi = min(xa, xb), max(xa, xb)
    n0 = math.ceil((lo - offset * stitch_len) / stitch_len)
    xs = []
    n = n0
    while True:
        x = (n + offset) * stitch_len
        if x >= hi:
            break
        if x - lo >= min_len and hi - x >= min_len:
            xs.append(x)
        n += 1
    if xa > xb:
        xs.reverse()
    return [(x, y) for x in xs] + [(xb, y)]


def _stitch_section(sec: list[_Seg], reverse_rows: bool, start_left: bool, stitch_len: float,
                    pattern: list[float], min_len: float, spacing: float, router=None) -> list[Pt]:
    """router(a, b) → Weg oder None: für Reihenwechsel, deren Gerade die Form verlässt (eine
    Bucht zwischen zwei Zacken, bei grossem Reihenabstand der Unterlage)."""
    rows = list(reversed(sec)) if reverse_rows else list(sec)
    pts: list[Pt] = []
    left = start_left
    for i, s in enumerate(rows):
        xa, xb = (s.x0, s.x1) if left else (s.x1, s.x0)
        start = (xa, s.y)
        if pts:
            # Verbindung entlang der Kante, ggf. unterteilt
            link = router(pts[-1], start) if router is not None and dist(pts[-1], start) > 1.2 else None
            pts.extend(link if link else subdivide(pts[-1], start, stitch_len))
        else:
            pts.append(start)
        off = pattern[s.row % len(pattern)]
        pts.extend(_row_points(s.y, xa, xb, stitch_len, off, min_len))
        left = not left
    return pts


def _section_entries(sec: list[_Seg]):
    """Vier Einstiegsvarianten: (reverse_rows, start_left, entry, exit)."""
    out = []
    for rev in (False, True):
        rows = list(reversed(sec)) if rev else sec
        for sl in (True, False):
            first = rows[0]
            entry = (first.x0, first.y) if sl else (first.x1, first.y)
            # Ausgang: Seite hängt von Reihenanzahl ab
            last = rows[-1]
            ends_left = (sl if len(rows) % 2 == 0 else not sl)
            exit_ = (last.x0, last.y) if ends_left else (last.x1, last.y)
            out.append((rev, sl, entry, exit_))
    return out


def _travel(poly: Polygon, prepared, rings, a: Pt, b: Pt, stitch_len: float) -> list[Pt] | None:
    """Unsichtbarer Weg von a nach b innerhalb der Form oder None (→ Sprung)."""
    d_ab = dist(a, b)
    if d_ab < 0.01:
        return []
    line = LineString([a, b])
    if d_ab <= 1.2 or (d_ab <= 4.0 and prepared.contains(line)):
        return subdivide(a, b, stitch_len)
    best = None
    for ring in rings:
        da = ring.distance(Point(a))
        db = ring.distance(Point(b))
        if da < 1.2 and db < 1.2:
            path = path_along_ring(ring, a, b)
            L = sum(dist(p, q) for p, q in zip(path, path[1:]))
            if L <= max(18.0, d_ab * 2.2) and (best is None or L < best[0]):
                best = (L, path)
    if best is None:
        return None
    path = [a] + best[1] + [b]
    # Ecken der Kontur behalten: gleichmässig verteilt schnitten lange Stiche die Spitzen ab
    # (Stern-Unterlage: Wege quer über die Bucht zwischen zwei Zacken, ausserhalb der Form)
    from .geom import adaptive_run
    return adaptive_run(path, max_len=min(stitch_len, 3.5), tol=0.1)[1:]


_INNER_CACHE: dict = {}


def _inner_parts(poly, inset: float):
    """Je Form einmal: die eingerückten Teile. Prüffläche und vereinfachte Kanten rechnet
    _inner_part_prep erst für den Teil, der wirklich gebraucht wird (Kreuzstich-Motive haben
    Dutzende Inseln je Form). inner_path wird pro Objekt oft für dieselbe Form gerufen."""
    # Schlüssel nach Inhalt: dieselbe Form kommt oft als neues Objekt (pro Übergang neu gebaut)
    key = (poly.wkb, inset)
    hit = _INNER_CACHE.get(key)
    if hit is not None:
        return hit
    area = poly.buffer(-inset, join_style=2)
    if area.is_empty:
        area = poly
    parts = [[pg, None] for pg in polygons_of(area)]
    if len(_INNER_CACHE) > 64:
        _INNER_CACHE.clear()
    _INNER_CACHE[key] = parts
    return parts


def _inner_part_prep(part):
    import shapely
    if part[1] is None:
        pg = part[0]
        ok = pg.buffer(0.02)
        shapely.prepare(ok)
        part[1] = (ok, pg.simplify(0.12, preserve_topology=True), pg.simplify(0.3, preserve_topology=True))
    return part[0], *part[1]


def inner_path(poly: Polygon, a: Pt, b: Pt, stitch_len: float, inset: float = 0.2,
               max_len: float = 30.0) -> list[Pt] | None:
    """Kürzester Weg von a nach b durch das Innere der Form (Sichtbarkeitsgraph).

    Rückfall für ``_travel``, wenn weder die Gerade noch der Weg entlang der Kontur passt –
    z. B. zwischen zwei Satin-Ästen eines Serifen-Buchstabens (M, N, E). Ohne ihn wird dort
    getrimmt, obwohl der Buchstabe in einem Stück gestickt werden kann. Der Weg hält
    `inset` Abstand zur Kante, damit er unter dem Satin verschwindet. None, wenn a und b in
    verschiedenen Teilen liegen oder der Weg länger als `max_len` ist."""
    import heapq

    from shapely.ops import nearest_points

    if dist(a, b) < 0.01:
        return []
    parts = _inner_parts(poly, inset)
    pa, pb = Point(a), Point(b)
    ia = min(range(len(parts)), key=lambda k: parts[k][0].distance(pa), default=None)
    ib = min(range(len(parts)), key=lambda k: parts[k][0].distance(pb), default=None)
    if ia is None or ia != ib:
        return None
    part_a, ok_area, simp_fine, simp_coarse = _inner_part_prep(parts[ia])
    if part_a.distance(pa) > 1.2 or part_a.distance(pb) > 1.2:
        return None
    a2 = a if part_a.contains(pa) else tuple(nearest_points(part_a, pa)[0].coords[0])
    b2 = b if part_a.contains(pb) else tuple(nearest_points(part_a, pb)[0].coords[0])
    simp = simp_fine
    nodes: list[Pt] = [a2, b2]
    for ring in [simp.exterior, *simp.interiors]:
        nodes.extend(tuple(c) for c in list(ring.coords)[:-1])
    if len(nodes) > 400:
        simp = simp_coarse
        nodes = [a2, b2]
        for ring in [simp.exterior, *simp.interiors]:
            nodes.extend(tuple(c) for c in list(ring.coords)[:-1])
        if len(nodes) > 600:
            return None
    import numpy as np
    import shapely
    if ok_area.contains(LineString([a2, b2])):
        return resample_path([a, a2, b2, b], stitch_len)[1:]
    arr = np.asarray(nodes, float)
    n = len(nodes)
    INF = float("inf")
    cost = [INF] * n
    prev = [-1] * n
    cost[0] = 0.0
    pq = [(0.0, 0)]
    seen = np.zeros(n, bool)
    costs = np.full(n, INF)
    costs[0] = 0.0
    # A*: Luftlinie zum Ziel als Schätzung – deutlich weniger Knoten als Dijkstra
    h = np.hypot(arr[:, 0] - arr[1, 0], arr[:, 1] - arr[1, 1])
    pq = [(float(h[0]), 0)]
    while pq:
        _f, i = heapq.heappop(pq)
        if seen[i]:
            continue
        seen[i] = True
        c = costs[i]
        if i == 1 or c > max_len:
            break
        d = np.hypot(arr[:, 0] - arr[i, 0], arr[:, 1] - arr[i, 1])
        # nur Kanten, über die der Weg noch unter max_len bleiben kann (Luftlinie als Untergrenze)
        cand = np.nonzero((~seen) & (c + d < costs) & (c + d + h <= max_len + 1e-9))[0]
        if len(cand) == 0:
            continue
        # alle Kandidaten auf einmal prüfen (vektorisiert, vorbereitete Geometrie)
        segs = shapely.linestrings(np.stack([np.repeat(arr[i:i + 1], len(cand), axis=0), arr[cand]], axis=1))
        inside = shapely.contains(ok_area, segs) | (d[cand] <= 1e-6)
        for j in cand[inside]:
            j = int(j)
            nc = c + float(d[j])
            if nc < costs[j]:
                costs[j] = nc
                cost[j] = nc
                prev[j] = i
                heapq.heappush(pq, (nc + float(h[j]), j))
    if cost[1] > max_len:
        return None
    seq = [1]
    while seq[-1] != 0:
        seq.append(prev[seq[-1]])
    path = [a] + [nodes[i] for i in reversed(seq)] + [b]
    return resample_path(path, stitch_len)[1:]


def join_covered_runs(runs: list[list[Pt]], geom, stitch_len: float = 2.5) -> list[list[Pt]]:
    """Verbindet aufeinanderfolgende Läufe mit Laufstichen innerhalb von `geom` statt Trim + Sprung.

    Nur für Läufe, die anschliessend noch überstickt werden (Unterlage → Deckstich,
    Satin-Endkappen → Satinsäule): die Wege liegen dann verdeckt unter dem Deckstich."""
    if len(runs) < 2 or geom is None or geom.is_empty:
        return runs
    area = geom.buffer(0.05)
    prepared = prep(area)
    rings = []
    for p in polygons_of(geom.buffer(-0.3)) or polygons_of(geom):
        rings.append(p.exterior)
        rings.extend(p.interiors)
    out = [list(runs[0])]
    for r in runs[1:]:
        a, b = out[-1][-1], r[0]
        if dist(a, b) < 1e-6 or prepared.contains(LineString([a, b])):
            tr = subdivide(a, b, stitch_len)
        else:
            tr = _travel(area, prepared, rings, a, b, stitch_len)
            if tr is None:
                for part in polygons_of(geom):
                    if part.buffer(0.3).contains(Point(a)) and part.buffer(0.3).contains(Point(b)):
                        # verdeckter Weg (liegt unter dem Deckstich): Länge spielt kaum eine Rolle
                        tr = inner_path(part, a, b, stitch_len, inset=0.3,
                                        max_len=max(COVERED_TRAVEL_MAX_MM, 3.0 * dist(a, b)))
                        break
        if tr is None:
            out.append(list(r))
        else:
            out[-1].extend(tr)
            out[-1].extend(r[1:])
    return out


def _section_poly(sec: list[_Seg], spacing: float):
    """Fläche, die ein Abschnitt bedeckt (Reihen ± halber Reihenabstand)."""
    h = spacing / 2.0
    left = [(s.x0, s.y - h) for s in sec] + [(sec[-1].x0, sec[-1].y + h)]
    right = [(s.x1, s.y + h) for s in reversed(sec)] + [(sec[0].x1, sec[0].y - h)]
    p = Polygon(left + right)
    if not p.is_valid:
        p = p.buffer(0)
    return p


def _covers_line(region, line, tol: float) -> bool:
    """Wie region.buffer(tol).contains(line), aber ohne die ganze Fläche zu puffern: nur die
    Stücke der Linie ausserhalb werden abgetastet (bei grossen Flächen hundertfach schneller)."""
    if region.is_empty:
        return False
    out = line.difference(region)
    if out.is_empty:
        return True
    for piece in lines_of(out):
        n = max(2, min(400, int(piece.length / 0.05) + 2))
        for k in range(n):
            if region.distance(piece.interpolate(k / (n - 1), normalized=True)) > tol:
                return False
    return True


def _hidden_travel(rpoly, pending: list, a: Pt, b: Pt, stitch_len: float, rpoly_in=None,
                   buffered: bool = False):
    """Weg von a nach b, der möglichst unter noch nicht gestickten Abschnitten liegt.

    Industrie-Regel (Wilcom „travel under“, Ink/Stitch Auto-Fill): Verbindungsstiche innerhalb einer
    Füllung laufen dort, wo später noch Reihen darüber kommen – sonst liegt ein sichtbarer Strich auf
    der fertigen Fläche. Rückgabe (Punkte ohne a, sichtbare Länge in mm) oder (None, 0)."""
    from shapely.ops import unary_union
    if dist(a, b) < 0.01:
        return [], 0.0
    # Weg mit Abstand zum Rand (sonst liegt er nach dem Stoffzug neben der Form), nur an den
    # Endpunkten (Reihenenden am Rand) darf er an den Rand
    disks = unary_union([Point(a).buffer(0.6, 8), Point(b).buffer(0.6, 8)]).intersection(rpoly)
    if rpoly_in is None:
        rpoly_in = rpoly.buffer(-0.2)
    core = unary_union(pending if buffered else [p.buffer(0.15) for p in pending]).intersection(rpoly_in)
    region = unary_union([core, disks])
    line = LineString([a, b])
    if dist(a, b) <= 1.2 or _covers_line(region, line, 0.02):
        return subdivide(a, b, stitch_len), 0.0
    max_len = max(TRAVEL_MAX_MM, 3.0 * dist(a, b))
    # Ein Weg von höchstens max_len liegt in der Ellipse um a und b, also nie weiter als max_len/2
    # von der Geraden: nur diesen Streifen absuchen. Bei grossen Flächen mit vielen Inseln
    # (Kreuzstich-Vorlagen) muss sonst jedes Mal die ganze offene Fläche eingerückt werden.
    # (Wegsuche gibt bei mehr als 600 Ecken ohnehin auf). Kleine Flächen bleiben, wie sie sind.
    import shapely
    if shapely.get_num_coordinates(region) > 600:
        corridor = line.buffer(max_len / 2.0 + 1.0, 8)
        if not corridor.contains(box(*region.bounds)):  # Hüllrechteck: billiger Test
            region = region.intersection(corridor)
    for part in polygons_of(region):
        if part.distance(Point(a)) < 0.05 and part.distance(Point(b)) < 0.05:
            # schmale Abschnitte (eine Reihe hoch) zerfallen bei grossem Randabstand: kleiner probieren
            for inset in (0.12, 0.05, 0.01):
                tr = inner_path(part, a, b, stitch_len, inset=inset, max_len=max_len)
                if tr is not None:
                    return tr, 0.0
            break
    # kein verdeckter Weg: gerade Linie durchs Innere zählt als sichtbar (über fertigen Reihen)
    tr = inner_path(rpoly, a, b, stitch_len, inset=0.3, max_len=max(TRAVEL_MAX_MM, 3.0 * dist(a, b)))
    if tr is None:
        return None, 0.0
    path = LineString([a] + tr) if tr else line
    vis = path.difference(region).length
    return tr, vis


def _section_order(secs: list[list[_Seg]], polys, start: Pt | None, spacing: float = 0.4, area=None,
                   strategy: str = "parent"):
    """Reihenfolge der Abschnitte so, dass jeder Verbindungsweg unter noch offenen Abschnitten liegt.

    Die Abschnitte einer Fläche bilden einen Graphen (benachbart = aufeinanderfolgende Reihen, die
    sich überlappen). Gestickt wird in Post-Order eines Spannbaums ab dem Abschnitt am Einstieg:
    erst alle Äste (vom Ast-Ende zurück zum Stamm), der Stamm zuletzt. Der Weg zum nächsten Ast führt
    so immer durch den noch nicht gestickten Stamm – kein Strich auf fertigen Reihen (wie Ink/Stitch
    Auto-Fill und Wilcom „travel under“). Rückgabe [(Abschnitt, Eltern-Abschnitt oder None)]."""
    n = len(secs)
    if n == 1:
        return [(0, None)]

    def ov(a: _Seg, b: _Seg) -> bool:
        return a.x0 < b.x1 and b.x0 < a.x1
    adj = {i: set() for i in range(n)}
    first = {i: secs[i][0] for i in range(n)}
    last = {i: secs[i][-1] for i in range(n)}
    for i in range(n):
        for j in range(n):
            if i != j and last[i].row + 1 == first[j].row and ov(last[i], first[j]):
                adj[i].add(j)
                adj[j].add(i)
    # Abschnitte, die sich zwischen den Reihen berühren (schmale Verbindung, z. B. Stiel am Blatt):
    # nahe beieinander und die kürzeste Verbindung liegt in der Fläche
    from shapely.ops import nearest_points
    from shapely.strtree import STRtree
    tree = STRtree(polys)
    reach = 1.1 * spacing
    for i in range(n):
        for j in tree.query(polys[i].buffer(reach)):
            j = int(j)
            if j == i or j in adj[i]:
                continue
            d = polys[i].distance(polys[j])
            if d < 0.05:
                ok = True
            elif d <= reach and area is not None:
                a, b = nearest_points(polys[i], polys[j])
                ok = area.contains(LineString([a, b]))
            else:
                ok = False
            if ok:
                adj[i].add(j)
                adj[j].add(i)
    if strategy.endswith("-big"):
        # grösster Abschnitt als Stamm: die Äste hängen dann meist direkt daran
        root = max(range(n), key=lambda i: polys[i].area)
        strategy = strategy[:-4]
    elif start is not None:
        root = min(range(n), key=lambda i: polys[i].distance(Point(start)))
    else:
        root = 0
    parent = {root: None}
    order: list = []
    seen = {root}
    comps = []
    # Spannbaum (Breitensuche), auch für nicht verbundene Teile (sollten in einem Polygon nicht vorkommen)
    roots = [root] + [i for i in range(n) if i != root]
    for r in roots:
        if r in seen and r != root:
            continue
        if r != root:
            parent[r] = None
            seen.add(r)
        queue = [r]
        tree = {r: []}
        while queue:
            u = queue.pop(0)
            for v in sorted(adj[u], key=lambda v: polys[u].centroid.distance(polys[v].centroid)):
                if v not in seen:
                    seen.add(v)
                    parent[v] = u
                    tree.setdefault(u, []).append(v)
                    tree.setdefault(v, [])
                    queue.append(v)
        comps.append((r, tree))

    def sorted_kids(u, tree, pos):
        # Der Abschnitt u wird zuletzt gestickt und soll beim Eltern-Abschnitt enden. Also beginnt er am
        # anderen Ende: Äste nahe beim Eltern-Abschnitt zuerst, die am fernen Ende zuletzt (dort steht die
        # Nadel dann, wenn u beginnt). Ohne Eltern (Start): der nächste Ast zuerst.
        kids = tree.get(u, [])
        pu = parent[u]
        if pu is not None and strategy == "parent":
            kids = sorted(kids, key=lambda v: polys[v].distance(polys[pu]))
        elif pos is not None or strategy != "parent":
            ref = Point(pos) if pos is not None else polys[u].centroid
            kids = sorted(kids, key=lambda v: polys[v].distance(ref))
        return kids

    def post(root, tree, pos):
        # Post-Order ohne Rekursion (sehr viele Abschnitte sprengten sonst den Python-Stack).
        # Wie rekursiv: nur das erste Kind erbt die Position, die übrigen beginnen ohne.
        stack = [[root, iter(sorted_kids(root, tree, pos)), pos]]
        while stack:
            top = stack[-1]
            v = next(top[1], None)
            if v is None:
                stack.pop()
                order.append((top[0], parent[top[0]]))
                continue
            vpos, top[2] = top[2], None
            stack.append([v, iter(sorted_kids(v, tree, vpos)), vpos])

    for r, tree in comps:
        post(r, tree, start)
    return order


def fill_runs(geom, angle: float = 45.0, spacing: float = 0.4, stitch_len: float = 3.5,
              pattern: str = "standard", start: Pt | None = None,
              min_len: float = 1.0, hidden_travel: bool = True, center: Pt | None = None,
              end_spacing: float | None = None, zigzag_width: float | None = None) -> list[list[Pt]]:
    """Erzeugt Füllstich-Läufe. Jeder Lauf ist zusammenhängend; zwischen Läufen wird gesprungen.

    hidden_travel=False: für Unterlagen (werden ohnehin zugedeckt) – schneller, ohne die Suche nach
    verdeckten Wegen."""
    if pattern == "kontur":
        return contour_fill_runs(geom, spacing=spacing, stitch_len=min(stitch_len, 2.8), start=start)
    if pattern == "maeander":
        mr = meander_fill_runs(geom, spacing=spacing, stitch_len=min(stitch_len, 3.0), start=start,
                               zigzag_width=zigzag_width or 0.0)
        if mr:
            return mr
        pattern = "standard"  # zu schmal für einen Mäander: normale Füllung statt nichts
    if pattern == "kreis":
        return circular_fill_runs(geom, spacing=spacing, stitch_len=min(stitch_len, 3.0), center=center, start=start,
                                  end_spacing=end_spacing)
    pat = PATTERNS.get(pattern, PATTERNS["standard"])
    runs: list[list[Pt]] = []
    cur = start
    polys = polygons_of(clean(geom, 0.05))
    # Teilflächen nach Nähe zum aktuellen Punkt sortieren
    remaining = list(polys)
    while remaining:
        if cur is not None:
            remaining.sort(key=lambda p: p.exterior.distance(Point(cur)))
        poly = remaining.pop(0)
        rpoly = rotate_geom(poly, -angle, origin=(0, 0))
        rcur = rotate_pt(cur, -angle) if cur is not None else None
        rows = _row_segments(rpoly, spacing, min_seg=min(0.3, spacing))
        secs = _sections(rows, spacing)
        if not secs:
            continue
        prepared = prep(rpoly.buffer(0.05))
        inset = rpoly.buffer(-0.25)
        rings = []
        for ip in polygons_of(inset):
            rings.append(ip.exterior)
            rings.extend(ip.interiors)
        if not rings:
            rings = [rpoly.exterior] + list(rpoly.interiors)

        sec_polys = [_section_poly(sec, spacing) for sec in secs]
        area = rpoly.buffer(0.02)
        sec_buf = [p.buffer(0.15, 4) for p in sec_polys]
        rpoly_in = rpoly.buffer(-0.2)
        # Mehrere Reihenfolgen probieren, die mit den wenigsten sichtbaren Wegen gewinnt
        strategies = ("parent", "nearest", "parent-big") if len(secs) <= 60 and hidden_travel else ("parent",)
        best = None
        for strat in strategies:
            order = _section_order(secs, sec_polys, rcur, spacing, area, strat)
            res = _stitch_in_order(order, secs, sec_polys, rpoly, prepared, rings, rcur, stitch_len,
                                   pat, min_len, spacing, sec_buf if hidden_travel else None, rpoly_in,
                                   hidden_travel)
            key = (len(res[0]), res[1] + 0.02 * res[2])
            if best is None or key < best[0]:
                best = (key, res[0])
            # gut genug (ein Lauf, kaum sichtbare Wege) → weitere Reihenfolgen sparen Rechenzeit nicht ein
            if res[1] <= 1.0 or len(secs) > 25 and best[0][1] <= 3.0:
                break
        for pr in best[1]:
            runs.append([rotate_pt(p, angle) for p in pr])
        if runs:
            cur = runs[-1][-1]
    return runs


def _stitch_in_order(order, secs, sec_polys, rpoly, prepared, rings, rcur, stitch_len, pat, min_len, spacing,
                     sec_buf=None, rpoly_in=None, hidden_travel: bool = True):
    """Abschnitte in der gegebenen Reihenfolge sticken. → (Läufe, sichtbare Weglänge, gesamte Weglänge)"""
    out: list[list[Pt]] = []
    pts_run: list[Pt] = []
    pending = set(range(len(secs)))
    vis_total = 0.0
    travel_total = 0.0

    def router(a, b):
        if prepared.contains(LineString([a, b])):
            return None
        return _travel(rpoly, prepared, rings, a, b, stitch_len)

    for si, parent in order:
        ref = pts_run[-1] if pts_run else rcur
        # Einstieg nahe am aktuellen Punkt, Ausstieg zum Eltern-Abschnitt hin (der noch nicht
        # gestickt ist: der Weg zum nächsten Geschwister liegt dann verdeckt darunter)
        target = sec_polys[parent] if parent is not None else None

        def score(v):
            rev, sl, entry, exit_ = v
            c = dist(ref, entry) if ref is not None else 0.0
            if target is not None:
                c += 1.5 * target.distance(Point(exit_))
            return c
        rev, sl, entry, _ = min(_section_entries(secs[si]), key=score)
        sec_pts = _stitch_section(secs[si], rev, sl, stitch_len, pat, min_len, spacing, router)
        if pts_run:
            a, b = pts_run[-1], sec_pts[0]
            if not hidden_travel:
                tr, vis = None, 0.0
            elif sec_buf is not None:
                tr, vis = _hidden_travel(rpoly, [sec_buf[k] for k in pending], a, b, stitch_len, rpoly_in, True)
            else:
                tr, vis = _hidden_travel(rpoly, [sec_polys[k] for k in pending], a, b, stitch_len)
            if tr is None:
                tr = _travel(rpoly, prepared, rings, a, b, stitch_len)
                vis = 0.0 if tr is None else sum(dist(p, q) for p, q in zip([a] + tr, tr))
            if tr is None:
                # Innerhalb einer zusammenhängenden Fläche wird nie geschnitten (Industrie-Regel,
                # wie Wilcom/Ink/Stitch): Weg durchs Innere, auch wenn er länger ist – notfalls
                # mit kleinerem Randabstand durch schmale Stellen (Stiel am Blatt).
                d_ab = dist(a, b)
                for inset in (0.3, 0.12, 0.03):
                    tr = inner_path(rpoly, a, b, stitch_len, inset=inset, max_len=max(TRAVEL_MAX_MM, 3.0 * d_ab))
                    if tr is not None:
                        break
                vis = 0.0 if tr is None else sum(dist(p, q) for p, q in zip([a] + tr, tr))
            if tr is None:
                out.append(pts_run)
                pts_run = list(sec_pts)
            else:
                vis_total += vis
                travel_total += sum(dist(p, q) for p, q in zip([a] + tr, tr))
                pts_run.extend(tr)
                pts_run.extend(sec_pts[1:])
        else:
            pts_run = list(sec_pts)
        pending.discard(si)
    if pts_run:
        out.append(pts_run)
    return out, vis_total, travel_total



def radial_sectors(poly, center: Pt, min_depth_frac: float = 0.12, merge_deg: float = 15.0,
                   min_area: float = 0.8):
    """Fläche in Lappen zerlegen, deren Stichrichtung vom Zentrum zur Spitze zeigt (Blattadern).

    So digitalisiert man ein Ahornblatt von Hand: jeder Lappen bekommt seinen eigenen
    Stichwinkel entlang der Ader. Die Reihen laufen dann in die Spitzen hinein und machen sie
    spitz, statt sie quer abzuschneiden (fester Winkel → stumpfe Spitzen). Schnitte entstehen an
    den tiefen Einbuchtungen (Konvexitätsdefekte), nur wo die Schnittlinie ganz im Innern liegt.

    Rückgabe: Liste von (Teilfläche, Füllwinkel in Grad), im Uhrzeigersinn ums Zentrum."""
    if poly is None or poly.is_empty or poly.geom_type != "Polygon":
        return [(poly, 0.0)]
    ext = list(poly.exterior.coords)[:-1]
    n = len(ext)
    hull = poly.convex_hull.exterior
    dep = [hull.distance(Point(p)) for p in ext]
    size = math.sqrt(poly.area)
    win = max(3, n // 60)
    body = poly.buffer(0.05)
    cuts = []
    for i in range(n):
        if dep[i] < min_depth_frac * size:
            continue
        if dep[i] < max(dep[(i + k) % n] for k in range(-win, win + 1)):
            continue
        ln = LineString([center, ext[i]])
        if ln.length > 1.0 and body.contains(ln):
            cuts.append(ln)
    parts = [poly]
    if cuts and poly.exterior.distance(Point(center)) > 0.05:
        # Zentrum liegt im Innern: auch zum nächsten Rand schneiden (Blattbasis), sonst hängen
        # die Lappen links und rechts unter dem Zentrum zusammen
        from shapely.ops import nearest_points
        q = nearest_points(poly.exterior, Point(center))[0]
        cuts.append(LineString([center, (q.x, q.y)]))
    if cuts:
        # Sternförmige Schnitte vom Zentrum zu den Einbuchtungen; polygonize, weil die Linien
        # im Zentrum enden (split() braucht Linien, die ganz durchschneiden)
        from shapely.ops import polygonize, unary_union
        segs = []
        for ln in cuts:
            (x0, y0), (x1, y1) = ln.coords
            L = ln.length
            ux, uy = (x1 - x0) / L, (y1 - y0) / L
            segs.append(LineString([(x0, y0), (x1 + ux * 0.05, y1 + uy * 0.05)]))
        rings = [LineString(poly.exterior.coords)] + [LineString(r.coords) for r in poly.interiors]
        faces = [f for f in polygonize(unary_union(rings + segs))
                 if poly.buffer(0.01).contains(f.representative_point()) and f.area > 1e-3]
        faces = [f for f in faces if not any(f.within(h) for h in [Polygon(r) for r in poly.interiors])]
        if faces:
            parts = faces
    def vein(p):
        far = max(p.exterior.coords, key=lambda q: dist(q, center))
        return math.atan2(far[1] - center[1], far[0] - center[0])

    sec = sorted(((vein(p), p) for p in parts if p.area > 1e-3), key=lambda t: t[0])
    # Nachbar-Lappen mit fast gleicher Richtung oder Splitter zusammenlegen
    merged: list[list] = []
    for a, p in sec:
        if merged:
            pa, pp = merged[-1]
            da = abs(math.degrees(math.atan2(math.sin(a - pa), math.cos(a - pa))))
            if (da < merge_deg or p.area < min_area or pp.area < min_area) and pp.buffer(0.05).intersects(p):
                u = pp.union(p).buffer(0.02).buffer(-0.02)
                if u.geom_type == "Polygon":
                    big = pp if pp.area >= p.area else p
                    merged[-1] = [pa if big is pp else a, u]
                    continue
        merged.append([a, p])
    # Füllwinkel: fill_runs misst den Winkel gegen den Uhrzeigersinn bei y nach unten → Vorzeichen
    return [(p, -math.degrees(a)) for a, p in merged]
