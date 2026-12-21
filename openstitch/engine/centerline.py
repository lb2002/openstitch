"""Steppstich entlang der Mittellinie einer Form (für kleine Schrift).

Satin auf sehr kleiner Fläche setzt zu viele Einstiche auf zu engem Raum und zersticht den
Stoff. Für kleine Buchstaben ist ein einfacher Laufstich entlang der Mittellinie besser.

Ablauf:
1. Form rastern und skelettieren (Mittellinie, ein Pixel breit).
2. Kurze Sporne (Serifen-Stummel) entfernen.
3. Das Skelett als Graph in **einem Zug** abfahren: Tiefensuche, die Äste zurückläuft (der
   Rückweg liegt auf dem eigenen Strich und ist unsichtbar) und den tiefsten Ast zuletzt
   nimmt, damit am Ende nicht unnötig zurückgelaufen wird. So braucht jeder Buchstabe
   keinen einzigen Trim.
"""
from __future__ import annotations

import math
import sys

import numpy as np
from shapely.geometry import LineString
from skimage.morphology import skeletonize

from .geom import Pt, dist, polygons_of, resample_path

RES = 0.08  # mm pro Pixel: kleine Schrift braucht feineres Raster als Satin

_N8 = [(-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1)]


def _rasterize(poly, res: float):
    import cv2
    x0, y0, x1, y1 = poly.bounds
    pad = 3
    w = int((x1 - x0) / res) + 2 * pad + 1
    h = int((y1 - y0) / res) + 2 * pad + 1
    img = np.zeros((h, w), np.uint8)
    ox, oy = x0 - pad * res, y0 - pad * res

    def px(coords):
        return np.array([[(x - ox) / res, (y - oy) / res] for x, y in coords], np.int32)

    cv2.fillPoly(img, [px(poly.exterior.coords)], 1)
    for i in poly.interiors:
        cv2.fillPoly(img, [px(i.coords)], 0)
    return img, ox, oy


def _neighbors(sk, p):
    r, c = p
    h, w = sk.shape
    for dr, dc in _N8:
        rr, cc = r + dr, c + dc
        if 0 <= rr < h and 0 <= cc < w and sk[rr, cc]:
            yield (rr, cc)


def _prune(sk, min_px: int, rounds: int = 3):
    """Entfernt Endäste, die kürzer als `min_px` sind (Serifen-Stummel, Ecken-Sporne)."""
    sk = sk.copy()
    for _ in range(rounds):
        ends = [tuple(p) for p in np.argwhere(sk) if sum(1 for _ in _neighbors(sk, tuple(p))) == 1]
        changed = False
        for e in ends:
            if not sk[e]:
                continue
            path = [e]
            prev, cur = None, e
            while True:
                nb = [q for q in _neighbors(sk, cur) if q != prev and q not in path]
                if len(nb) != 1 or len(path) > min_px:
                    break
                prev, cur = cur, nb[0]
                if sum(1 for _ in _neighbors(sk, cur)) > 2:
                    break  # Abzweigung erreicht
                path.append(cur)
            total = int(sk.sum())
            if len(path) < min_px and len(path) < total - 2:
                for q in path:
                    sk[q] = False
                changed = True
        if not changed:
            break
    return sk


def _tour(sk, start_rc, end_rc=None):
    """Ein Zug über alle Skelett-Pixel: Tiefensuche mit Rückweg, tiefster Ast zuletzt."""
    nodes = {tuple(p) for p in np.argwhere(sk)}
    if not nodes:
        return []
    adj = {p: [q for q in _neighbors(sk, p)] for p in nodes}
    ends = [p for p in nodes if len(adj[p]) == 1]
    if not ends and end_rc is not None:
        # Ring (0, O): Anfang = Ende. Dort einsteigen, wo Ein- und Ausstieg zusammen am
        # kürzesten sind, sonst liegt der Faden zum nächsten Zeichen quer über dem Ring.
        def cost(p):
            return (math.hypot(p[0] - start_rc[0], p[1] - start_rc[1])
                    + math.hypot(p[0] - end_rc[0], p[1] - end_rc[1]))
        root = min(nodes, key=cost)
        end_rc = None
    else:
        root = min(nodes, key=lambda p: (p[0] - start_rc[0]) ** 2 + (p[1] - start_rc[1]) ** 2)
    # Spannbaum (BFS-frei, iterative DFS) + Tiefe der Teilbäume
    parent = {root: None}
    order = [root]
    stack = [root]
    children: dict = {root: []}
    while stack:
        p = stack.pop()
        for q in adj[p]:
            if q not in parent:
                parent[q] = p
                children[q] = []
                children[p].append(q)
                order.append(q)
                stack.append(q)
    depth = {}
    for p in reversed(order):
        depth[p] = 1 + max((depth[c] for c in children[p]), default=0)
    if end_rc is not None:
        # Tour soll beim nächsten Buchstaben enden: der Ast zum Zielpunkt kommt jeweils zuletzt
        target = min(nodes, key=lambda p: (p[0] - end_rc[0]) ** 2 + (p[1] - end_rc[1]) ** 2)
        on_path = set()
        q = target
        while q is not None:
            on_path.add(q)
            q = parent[q]
        big = len(nodes) + 10
        for p in on_path:
            depth[p] += big   # sortiert als "tiefster" Ast → wird zuletzt abgefahren
    out = []
    old = sys.getrecursionlimit()
    sys.setrecursionlimit(max(old, 20000))
    try:
        # iterativ: (Knoten, Kinder sortiert, Index, ist_letzter)
        stack2 = [(root, sorted(children[root], key=lambda c: depth[c]), 0)]
        out.append(root)
        while stack2:
            p, kids, i = stack2.pop()
            if i < len(kids):
                stack2.append((p, kids, i + 1))
                c = kids[i]
                out.append(c)
                stack2.append((c, sorted(children[c], key=lambda k: depth[k]), 0))
            else:
                # Ast fertig: zurück zum Elternknoten, ausser es ist der letzte Ast der ganzen Tour
                if stack2 and not _is_last_chain(stack2):
                    out.append(stack2[-1][0])
    finally:
        sys.setrecursionlimit(old)
    return out


def _is_last_chain(stack2) -> bool:
    """True, wenn alle offenen Knoten keine weiteren Kinder mehr haben (Tour endet hier)."""
    return all(i >= len(kids) for _, kids, i in stack2)


def _simplify(pts: list[Pt], tol: float) -> list[Pt]:
    if len(pts) < 3:
        return pts
    out = [pts[0]]
    seg = [pts[0]]
    for p in pts[1:]:
        seg.append(p)
        if len(seg) >= 3:
            ls = LineString([seg[0], seg[-1]])
            from shapely.geometry import Point
            if max(ls.distance(Point(q)) for q in seg[1:-1]) > tol:
                out.append(seg[-2])
                seg = [seg[-2], seg[-1]]
    out.append(pts[-1])
    # Umkehrpunkte (Rückweg) erhalten: doppelte Punkte entfernen
    clean = [out[0]]
    for p in out[1:]:
        if dist(p, clean[-1]) > 1e-6:
            clean.append(p)
    return clean


def dot_run(poly, cur: Pt | None = None) -> list[Pt]:
    """Punkt (z. B. "." oder i-Punkt): ein Mittellinien-Stich wäre unsichtbar.

    Stattdessen ein kleiner Zickzack-Knoten quer über den Punkt, 5 Stiche, gut sichtbar
    und fest vernäht."""
    c = poly.centroid
    x0, y0, x1, y1 = poly.bounds
    r = max(0.3, 0.32 * min(x1 - x0, y1 - y0))
    cx, cy = c.x, c.y
    pts = [(cx - r, cy - r * 0.3), (cx + r, cy + r * 0.3), (cx - r, cy + r * 0.3),
           (cx + r, cy - r * 0.3), (cx, cy - r), (cx, cy + r)]
    if cur is not None and dist(cur, pts[-1]) < dist(cur, pts[0]):
        pts.reverse()
    return pts


def centerline_runs(geom, run_len: float = 1.0, start: Pt | None = None,
                    min_spur_mm: float = 0.5, bean: int = 0, end_hint: Pt | None = None) -> list[list[Pt]]:
    """Ein Laufstich-Zug je Teilfläche entlang der Mittellinie.

    bean=1: Bohnenstich (jeder Stich 3-fach) – kräftigere Linie, sieht bei kleiner Schrift
    voller aus, ohne mehr Einstichlöcher als der einfache Laufstich."""
    from .running import bean_path
    out: list[list[Pt]] = []
    cur = start
    for poly in sorted(polygons_of(geom), key=lambda p: (p.bounds[0], p.bounds[1])):
        x0, y0, x1, y1 = poly.bounds
        if max(x1 - x0, y1 - y0) < 1.6 and poly.area < 2.0:
            # kleiner, kompakter Fleck: Punkt
            if (min(x1 - x0, y1 - y0) / max(x1 - x0, y1 - y0, 1e-6)) > 0.45:
                run = dot_run(poly, cur)
                out.append(run)
                cur = run[-1]
                continue
        img, ox, oy = _rasterize(poly, RES)
        sk = skeletonize(img > 0)
        # Serifen und Ecken-Sporne: Äste kürzer als ~1.5 Strichbreiten sind keine echten Striche.
        # Als Steppstich würden sie zu Häkchen an jedem Strichende.
        stroke_w = 2.0 * poly.area / max(poly.length, 1e-6)
        spur = min(max(min_spur_mm, 1.5 * stroke_w), 1.3)
        sk = _prune(sk, max(2, int(spur / RES)))
        if cur is None:
            start_rc = (0, 0)
        else:
            start_rc = ((cur[1] - oy) / RES, (cur[0] - ox) / RES)
        polys_left = [q for q in polygons_of(geom)]
        is_last = poly.equals(sorted(polys_left, key=lambda p: (p.bounds[0], p.bounds[1]))[-1])
        end_rc = None
        if end_hint is not None and is_last:
            end_rc = ((end_hint[1] - oy) / RES, (end_hint[0] - ox) / RES)
        tour = _tour(sk, start_rc, end_rc)
        if len(tour) < 2:
            c = poly.representative_point()
            continue
        pts = [(ox + c * RES, oy + r * RES) for r, c in tour]
        pts = _simplify(pts, 0.06)
        run = resample_path(pts, run_len)
        if bean and len(run) >= 2:
            run = bean_path(run, bean)
        if len(run) >= 2:
            out.append(run)
            cur = run[-1]
    return out
