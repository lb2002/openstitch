"""Satinstich mit automatischer Mittellinie (Skelett), drehender Stichrichtung,
Kurzstich in Innenkurven, Split-Satin für breite Säulen und Unterlage.

Die Mittellinie wird aus einem Rasterbild der Form per Skelettierung gewonnen und in
Äste zerlegt. Für jeden Ast werden die Stiche senkrecht zur lokalen Richtung gelegt.
So drehen sich die Stiche fliessend um Kurven wie bei handdigitalisierten Buchstaben.
"""
from __future__ import annotations

import bisect
import math
from dataclasses import dataclass, field

import cv2
import numpy as np
from scipy import ndimage
from shapely.geometry import LineString, MultiPoint, Point, Polygon
from shapely.ops import unary_union
from shapely.prepared import prep
from skimage.morphology import skeletonize

from .geom import Pt, clean, dist, polygons_of, resample_path, resample_uniform, subdivide

TEMPLATE_CLIP_JOINS = True  # Vorlagen-Säulen an Stossfugen kappen (Profi-Vorlagen sind schon sauber)
JOIN_OVERLAP = 0.5  # mm: so weit überlappt ein Ast die Säule, an die er stösst
SHORT_GAP = 0.3     # mm: engere Einstiche auf einer Kante → Kurzstich
MIN_COLUMN_MM = 1.0  # schmalste Satinsäule (40er Faden), sonst wird der Strich zu dünn
DP_MAX_SEGMENTS = 11  # bis hier exakte Reihenfolge (Serifenbuchstaben wie N, M haben 9–11 Äste)
EXIT_JUMP_MM = 4.0
START_JUMP_MM = 6.5  # Einstieg weiter weg als das → Schnitt (Settings.jump_no_trim = 7)  # Ausstieg so nah am nächsten Objekt, dass ohne Schnitt gesprungen wird
CORNER_DEG = 65.0  # Knick im Skelett ab diesem Winkel → zwei Säulen statt Fächer
RES = 0.16  # mm pro Pixel (2.5x schneller bei identischer Stickgenauigkeit)


@dataclass
class Branch:
    pts: list[Pt]            # Mittellinie in mm
    hw: list[float]          # halbe Breite je Punkt
    leaf_start: bool = False
    leaf_end: bool = False
    corner_start: bool = False   # Ende an einem Knick (Gehrung: weiter bis an den Rand)
    corner_end: bool = False


@dataclass
class SatinResult:
    runs: list[list[Pt]] = field(default_factory=list)
    leftover: object = None   # nicht abgedeckte Fläche (→ Füllstich)
    template: bool = False    # Buchstabe nach Profi-Vorlage aufgebaut (glyph_template)


# ---------------------------------------------------------------------------
# Skelett
# ---------------------------------------------------------------------------
def _rasterize(poly, res: float):
    minx, miny, maxx, maxy = poly.bounds
    pad = 3
    w = int(math.ceil((maxx - minx) / res)) + 2 * pad
    h = int(math.ceil((maxy - miny) / res)) + 2 * pad
    img = np.zeros((h, w), np.uint8)
    ox, oy = minx - pad * res, miny - pad * res

    def to_px(coords):
        return np.array([[(x - ox) / res, (y - oy) / res] for x, y in coords], np.int32)

    for p in polygons_of(poly):
        cv2.fillPoly(img, [to_px(p.exterior.coords)], 1)
        for hole in p.interiors:
            cv2.fillPoly(img, [to_px(hole.coords)], 0)
    return img, ox, oy


_NB = [(-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1)]


def _trace_branches(sk: np.ndarray) -> list[list[tuple[int, int]]]:
    pix = set(zip(*np.nonzero(sk)))

    def nbrs(p):
        r, c = p
        return [(r + dr, c + dc) for dr, dc in _NB if (r + dr, c + dc) in pix]

    deg = {p: len(nbrs(p)) for p in pix}
    nodes = {p for p, d in deg.items() if d != 2}
    visited_edges = set()
    branches = []
    for n in nodes:
        for nb in nbrs(n):
            if (n, nb) in visited_edges:
                continue
            path = [n, nb]
            visited_edges.add((n, nb))
            visited_edges.add((nb, n))
            prev, cur = n, nb
            while cur not in nodes:
                nxt = [q for q in nbrs(cur) if q != prev and (cur, q) not in visited_edges]
                if not nxt:
                    break
                # bevorzugt 4-Nachbarn (glatterer Pfad)
                nxt.sort(key=lambda q: abs(q[0] - cur[0]) + abs(q[1] - cur[1]))
                q = nxt[0]
                visited_edges.add((cur, q))
                visited_edges.add((q, cur))
                path.append(q)
                prev, cur = cur, q
            branches.append(path)
    # Reine Schleifen (z. B. Buchstabe O) ohne Knoten
    seen = {p for b in branches for p in b}
    for p in pix:
        if p in seen or deg[p] != 2:
            continue
        loop = [p]
        seen.add(p)
        prev, cur = None, p
        while True:
            nxt = [q for q in nbrs(cur) if q != prev and q not in seen]
            if not nxt:
                break
            prev, cur = cur, nxt[0]
            loop.append(cur)
            seen.add(cur)
        if len(loop) > 3:
            loop.append(loop[0])
            branches.append(loop)
    return branches, deg


def skeleton_branches(poly, res: float = RES, prune_factor: float = 1.6) -> list[Branch]:
    img, ox, oy = _rasterize(poly, res)
    dt = ndimage.distance_transform_edt(img) * res
    sk = skeletonize(img > 0)
    for _ in range(3):
        branches, deg = _trace_branches(sk)
        changed = False
        for b in branches:
            a, z = b[0], b[-1]
            leaf = (deg.get(a, 0) == 1) != (deg.get(z, 0) == 1)  # genau ein Blatt-Ende
            if not leaf:
                continue
            junction = z if deg.get(a, 0) == 1 else a
            length = len(b) * res
            if length < prune_factor * dt[junction] and len(branches) > 1:
                for p in b:
                    if p != junction:
                        sk[p] = False
                changed = True
        if not changed:
            break
        sk = skeletonize(sk)
    branches, deg = _trace_branches(sk)
    out = []
    for b in branches:
        if len(b) < 3:
            continue
        pts = [(ox + c * res, oy + r * res) for r, c in b]
        hw = [float(dt[r, c]) for r, c in b]
        out.append(Branch(pts, hw, deg.get(b[0], 0) == 1, deg.get(b[-1], 0) == 1))
    out = _serif_bars(out, poly)
    out = _merge_through_junctions(out)
    return [p for b in out for p in _split_at_corners(b)]


def _end_info(br: Branch, at_start: bool, probe: float = 1.2):
    """Endpunkt, Richtung vom Ende ins Innere des Asts und halbe Breite etwas vom Ende entfernt
    (direkt an der Kreuzung ist das Skelett verfälscht)."""
    pts = br.pts if at_start else list(reversed(br.pts))
    hws = br.hw if at_start else list(reversed(br.hw))
    acc, k = 0.0, len(pts) - 1
    for i in range(1, len(pts)):
        acc += dist(pts[i - 1], pts[i])
        if acc >= probe:
            k = i
            break
    d = dist(pts[0], pts[k])
    if d < 1e-6:
        return pts[0], (0.0, 0.0), hws[0]
    u = ((pts[k][0] - pts[0][0]) / d, (pts[k][1] - pts[0][1]) / d)
    return pts[0], u, float(np.median(hws[k // 2:k + 1])) if k else hws[0]


def _serif_bars(brs: list[Branch], poly, tol: float = 0.6) -> list[Branch]:
    """Serifen-Füsse (T, N, E, R …): Das Skelett macht daraus ein V – zwei kurze Äste schräg
    nach links und rechts unten. Satin quer zu einem V fächert in der Mitte auf, die Füsse
    sehen ausgefranst aus. Stattdessen eine gerade Säule von Spitze zu Spitze: Stiche alle
    parallel, wie man einen Serifenfuss von Hand digitalisiert."""
    from shapely.geometry import Point as _P
    brs = list(brs)
    bnd = poly.boundary
    changed = True
    while changed:
        changed = False
        spurs = []
        for i, b in enumerate(brs):
            if len(b.pts) < 3 or b.leaf_start == b.leaf_end:
                continue
            L = sum(dist(x, y) for x, y in zip(b.pts, b.pts[1:]))
            if L >= 3.0:
                continue
            junc, tip = (b.pts[-1], b.pts[0]) if b.leaf_start else (b.pts[0], b.pts[-1])
            spurs.append((i, junc, tip))
        for a in range(len(spurs)):
            for c in range(a + 1, len(spurs)):
                i, ja, ta = spurs[a]
                j, jb, tb = spurs[c]
                if dist(ja, jb) > tol:
                    continue
                ua = (ta[0] - ja[0], ta[1] - ja[1])
                ub = (tb[0] - jb[0], tb[1] - jb[1])
                na, nb = math.hypot(*ua), math.hypot(*ub)
                if na < 1e-6 or nb < 1e-6:
                    continue
                cosv = (ua[0] * ub[0] + ua[1] * ub[1]) / (na * nb)
                if cosv > math.cos(math.radians(70)):      # zu spitz: kein Fuss
                    continue
                if not poly.buffer(0.1).contains(LineString([ta, tb])):
                    continue   # Verbindung liefe aus der Form (Ecke eines Rings): kein Serifenfuss
                n = max(3, int(dist(ta, tb) / RES) + 1)
                pts = [(ta[0] + (tb[0] - ta[0]) * k / (n - 1), ta[1] + (tb[1] - ta[1]) * k / (n - 1)) for k in range(n)]
                hw = [max(0.15, float(bnd.distance(_P(p)))) for p in pts]
                brs = [b for k, b in enumerate(brs) if k not in (i, j)] + [Branch(pts, hw, True, True)]
                changed = True
                break
            if changed:
                break
    return brs


def _merge_through_junctions(brs: list[Branch], tol: float = 0.6, max_dev: float = 40.0) -> list[Branch]:
    """Verbindet an einer Kreuzung die zwei Äste, die geradeaus ineinander übergehen.

    Das Skelett zerlegt jeden Buchstaben an jeder Kreuzung: der T-Balken in linke und rechte
    Hälfte, der E-Stamm in drei Stücke, beim N die Diagonale und ein kurzes Stück bis in die
    Spitze. Jedes Stück bekam eine eigene kleine Säule – mit Absätzen, Fächern und
    Querblöcken („abgehakt“). Profis stechen einen Strich als eine Säule durch. Gewählt wird
    das Paar, das am geradesten weiterläuft und ähnlich breit ist (N-Spitze: die breite
    Diagonale läuft in die Spitze, nicht der dünne Stamm)."""
    brs = list(brs)
    while True:
        ends = []
        for i, b in enumerate(brs):
            if len(b.pts) < 3 or dist(b.pts[0], b.pts[-1]) < 0.35:
                continue
            for at_start in (True, False):
                leaf = b.leaf_start if at_start else b.leaf_end
                if leaf:
                    continue
                p, u, hw = _end_info(b, at_start)
                other_leaf = b.leaf_end if at_start else b.leaf_start
                L = sum(dist(x, y) for x, y in zip(b.pts, b.pts[1:]))
                spur = other_leaf and L < 3.0
                ends.append((i, at_start, p, u, hw, spur))
        best = None
        for a in range(len(ends)):
            for c in range(a + 1, len(ends)):
                i, sa, pa, ua, ha, spa = ends[a]
                j, sb, pb, ub, hb, spb = ends[c]
                if i == j or dist(pa, pb) > tol:
                    continue
                cosv = -(ua[0] * ub[0] + ua[1] * ub[1])      # 1 = genau geradeaus
                dev = math.degrees(math.acos(max(-1.0, min(1.0, cosv))))
                if dev > (max_dev + 15.0 if spa != spb else max_dev):
                    continue
                if spa != spb:
                    # kurzes Endstück (Spitze): gehört zum breitesten Strich, der hineinläuft
                    wmax = max(e[4] for e in ends if dist(e[2], pa) <= tol)
                    score = 0.3 * dev - 40.0 * (hb if spa else ha) / max(wmax, 1e-6)
                else:
                    score = dev + 40.0 * abs(ha - hb) / max(ha, hb, 1e-6)
                if best is None or score < best[0]:
                    best = (score, ends[a], ends[c])
        if best is None:
            return brs
        _, (i, sa, *_), (j, sb, *_) = best
        A, B = brs[i], brs[j]
        a_pts, a_hw = (list(reversed(A.pts)), list(reversed(A.hw))) if sa else (A.pts, A.hw)
        a_leaf = A.leaf_end if sa else A.leaf_start           # äusseres Ende von A
        b_pts, b_hw = (B.pts, B.hw) if sb else (list(reversed(B.pts)), list(reversed(B.hw)))
        b_leaf = B.leaf_end if sb else B.leaf_start
        merged = Branch(a_pts + b_pts[1:], a_hw + b_hw[1:], a_leaf, b_leaf)
        brs = [b for k, b in enumerate(brs) if k not in (i, j)] + [merged]


def _split_at_corners(br: Branch, min_part_mm: float = 1.2) -> list[Branch]:
    """Teilt einen Ast an einem scharfen Knick (R: Bogen → Bein, V-Spitze, Z-Ecken).

    Über einen Knick gelegt fächern die Satinstiche auf der Aussenseite zu langen, schrägen
    Stichen auf. Profis digitalisieren dort zwei Säulen: die erste läuft über die Ecke hinaus
    bis an den Rand (Gehrung), die zweite schliesst daran an. Die neuen Enden werden wie
    freie Enden behandelt (bis an den Rand verlängert)."""
    pts = br.pts
    n = len(pts)
    if n < 9 or dist(pts[0], pts[-1]) < 0.35:
        return [br]
    seg_len = [0.0]
    for a, b in zip(pts, pts[1:]):
        seg_len.append(seg_len[-1] + dist(a, b))
    total = seg_len[-1]
    best, best_ang = None, CORNER_DEG
    j0 = 0
    for i in range(n):
        s_i = seg_len[i]
        if s_i < min_part_mm or total - s_i < min_part_mm:
            continue
        w = max(0.8, 2.0 * br.hw[i])          # Fenster ~ Säulenbreite
        while j0 < i and s_i - seg_len[j0] > w:
            j0 += 1
        k = i
        while k < n - 1 and seg_len[k] - s_i < w:
            k += 1
        a, c, b = pts[max(j0 - 1, 0)], pts[i], pts[k]
        v1 = (c[0] - a[0], c[1] - a[1])
        v2 = (b[0] - c[0], b[1] - c[1])
        l1, l2 = math.hypot(*v1), math.hypot(*v2)
        if l1 < 1e-6 or l2 < 1e-6:
            continue
        cosang = max(-1.0, min(1.0, (v1[0] * v2[0] + v1[1] * v2[1]) / (l1 * l2)))
        ang = math.degrees(math.acos(cosang))
        if ang > best_ang:
            best, best_ang = i, ang
    if best is None:
        return [br]
    a = Branch(pts[:best + 1], br.hw[:best + 1], br.leaf_start, True, br.corner_start, True)
    b = Branch(pts[best:], br.hw[best:], True, br.leaf_end, True, br.corner_end)
    return _split_at_corners(a, min_part_mm) + _split_at_corners(b, min_part_mm)


def _straighten(pts: list[Pt], tol: float = 0.13) -> list[Pt]:
    """Mittellinie ohne Pixeltreppe: Das Skelett aus dem Raster hat Stufen von 0.16 mm. Mit
    gleitendem Mittel bleiben davon Wellen, und weil die Stiche quer zur Mittellinie liegen,
    wackelt jeder Stichwinkel – die Kante wirkt unruhig („nicht wie eine schöne Schrift“).
    Douglas-Peucker macht gerade Striche exakt gerade (alle Stiche parallel); Chaikin rundet
    die übrigen Knickpunkte, damit Bögen (O, R, S) gleichmässig drehen."""
    if len(pts) < 3:
        return list(pts)
    closed = dist(pts[0], pts[-1]) < 1e-6
    ls = LineString(pts).simplify(tol, preserve_topology=False)
    q = [tuple(c) for c in ls.coords]
    if len(q) < 2:
        return list(pts)
    for _ in range(2):
        if len(q) < 3:
            break
        out = [q[0]] if not closed else []
        for a, b in zip(q, q[1:]):
            out.append((0.75 * a[0] + 0.25 * b[0], 0.75 * a[1] + 0.25 * b[1]))
            out.append((0.25 * a[0] + 0.75 * b[0], 0.25 * a[1] + 0.75 * b[1]))
        if closed:
            out.append(out[0])
        else:
            out.append(q[-1])
        q = out
    # Sicherheitsnetz: Weicht die vereinfachte Linie spürbar vom Skelett ab (Ringe mit scharfen
    # Ecken, Schleifen), lieber das alte gleitende Mittel – sonst liefen Säulen aus der Form.
    orig = LineString(pts)
    if max(orig.distance(Point(p)) for p in q) > 0.35:
        return _smooth(list(pts), 9)
    return q


def _smooth(pts: list[Pt], win: int) -> list[Pt]:
    if len(pts) < 3 or win < 2:
        return pts
    a = np.array(pts, float)
    closed = dist(pts[0], pts[-1]) < 1e-6
    k = np.ones(win) / win
    if closed:
        ext = np.concatenate([a[-win:-1], a, a[1:win]])
        xs = np.convolve(ext[:, 0], k, "same")[win - 1:win - 1 + len(a)]
        ys = np.convolve(ext[:, 1], k, "same")[win - 1:win - 1 + len(a)]
    else:
        pad = win
        ext = np.concatenate([np.repeat(a[:1], pad, 0), a, np.repeat(a[-1:], pad, 0)])
        xs = np.convolve(ext[:, 0], k, "same")[pad:pad + len(a)]
        ys = np.convolve(ext[:, 1], k, "same")[pad:pad + len(a)]
        xs[0], ys[0], xs[-1], ys[-1] = a[0, 0], a[0, 1], a[-1, 0], a[-1, 1]
    return list(zip(xs.tolist(), ys.tolist()))


# ---------------------------------------------------------------------------
# Satin entlang eines Asts
# ---------------------------------------------------------------------------
def _rails_for_branch(poly, prepared_poly, br: Branch, spacing: float, pull_comp: float,
                      covered=None, pull_pct: float = 0.0):
    """Liefert Liste von (center, left, right) Querschnitten."""
    pts = _straighten(br.pts)
    # Enden bis zum Rand verlängern (innerhalb des Polygons)
    def extend(p, q, hw, corner=False):
        d = dist(q, p)
        if d < 1e-9:
            return []
        ux, uy = (p[0] - q[0]) / d, (p[1] - q[1]) / d
        out_ext = []
        # An einem Knick bis in die äussere Ecke (Gehrung), sonst bliebe ein Zwickel frei
        for t in ((0.3, 0.6, 0.9, 1.2, 1.5, 1.8) if corner else (0.3, 0.6, 0.85)):
            cand = (p[0] + ux * hw * t, p[1] + uy * hw * t)
            if prepared_poly.contains(Point(cand)):
                out_ext.append(cand)
        return out_ext

    closed = dist(pts[0], pts[-1]) < 0.35
    if closed:
        pts[-1] = pts[0]
    else:
        step_k = min(4, len(pts) - 1)
        if br.leaf_start and step_k >= 1:
            pts = list(reversed(extend(pts[0], pts[step_k], min(br.hw[0], 2.5), br.corner_start))) + pts
        if br.leaf_end and step_k >= 1:
            pts = pts + extend(pts[-1], pts[-1 - step_k], min(br.hw[-1], 2.5), br.corner_end)
    path = resample_uniform(pts, spacing / 2.0, closed=closed)
    if len(path) < 2:
        return []
    arr = np.array(path)
    end_dev = None if closed else _end_cut_devs(poly, arr, br)
    # Tangenten über ein breiteres Fenster → ruhige Stichrichtung
    n = len(arr)
    out = []
    win = max(2, int(round(0.8 / (spacing / 2))))
    hw_line = LineString(br.pts) if len(br.pts) > 1 else None
    # typische Säulenbreite des Asts: Querschnitte in engen Kurven messen schräg und wären breiter
    branch_w = 2.0 * float(np.median(br.hw)) if len(br.hw) else 0.0
    bp = np.array(br.pts, float)
    for i in range(n):
        if closed:
            a = arr[(i - win) % (n - 1)]
            b = arr[(i + win) % (n - 1)]
        else:
            a = arr[max(0, i - win)]
            b = arr[min(n - 1, i + win)]
        t = b - a
        tl = math.hypot(*t)
        if tl < 1e-9:
            continue
        nx, ny = -t[1] / tl, t[0] / tl
        if end_dev is not None and end_dev[i][1] > 1e-3:
            tgt, wgt = end_dev[i]
            cur = math.atan2(ny, nx)
            dv = (tgt - cur + math.pi / 2) % math.pi - math.pi / 2
            dv = max(-END_ALIGN_LOCAL, min(END_ALIGN_LOCAL, dv)) * wgt
            cs, sn = math.cos(dv), math.sin(dv)
            nx, ny = nx * cs - ny * sn, nx * sn + ny * cs
        c = tuple(arr[i])
        if covered is not None and covered.contains(Point(c)):
            out.append(None)
            continue
        # lokale halbe Breite aus dem Skelett
        if hw_line is not None:
            d2 = (bp[:, 0] - c[0]) ** 2 + (bp[:, 1] - c[1]) ** 2
            hw = br.hw[int(np.argmin(d2))]
        else:
            hw = 1.0
        reach = hw * 1.6 + 0.6
        ray = LineString([(c[0] - nx * reach, c[1] - ny * reach), (c[0] + nx * reach, c[1] + ny * reach)])
        inter = poly.intersection(ray)
        seg = None
        for g in getattr(inter, "geoms", [inter]):
            if isinstance(g, LineString) and g.distance(Point(c)) < 0.15:
                seg = g
                break
        if seg is None:
            continue
        p0, p1 = seg.coords[0], seg.coords[-1]
        # Seiten zuordnen und begrenzen
        def side_dist(p):
            return (p[0] - c[0]) * nx + (p[1] - c[1]) * ny
        dl, dr = side_dist(p0), side_dist(p1)
        if dl > dr:
            dl, dr = dr, dl
        lim = hw * 1.3 + 0.25
        dl, dr = max(dl, -lim), min(dr, lim)
        # Zugausgleich: fester Anteil + Anteil der Säulenbreite (breite Säulen ziehen mehr ein)
        pc = pull_comp + pull_pct * max(dr - dl, 0.0) + wide_pull(min(max(dr - dl, 0.0), branch_w))
        dl, dr = dl - pc, dr + pc
        if dr - dl < 0.3:
            continue
        if dr - dl < MIN_COLUMN_MM and 2 * hw < MIN_COLUMN_MM:  # nur echte Haarstriche, nicht Säulenenden
            # Haarstriche (Serifenschrift): schmaler als ~1 mm zieht der Faden zu einem dünnen
            # Strich zusammen, der Buchstabe wirkt dünner als die Vorlage. Auf Mindestbreite.
            g = (MIN_COLUMN_MM - (dr - dl)) / 2
            dl, dr = dl - g, dr + g
        L = (c[0] + nx * dl, c[1] + ny * dl)
        R = (c[0] + nx * dr, c[1] + ny * dr)
        if covered is not None and getattr(covered, "geom", None) is not None:
            # Abzweigung (R-Bein, E-Arm): der Ast darf nur ~0.5 mm in die schon gelegte Säule
            # hineinreichen, sonst fächern lange Stiche quer über den Hauptstrich.
            L = _clamp_into(covered.geom, c, L, JOIN_OVERLAP)
            R = _clamp_into(covered.geom, c, R, JOIN_OVERLAP)
            if dist(L, R) < 0.3:
                continue
        if pc > 0:
            # An Ecken (Serifen, Knick) liefe der Zugausgleich diagonal über die Ecke hinaus
            # → Stacheln. Die Kante darf höchstens pc über die Form hinausragen.
            L = _clamp_out(poly, c, L, pc)
            R = _clamp_out(poly, c, R, pc)
        out.append((c, L, R))
    return out


END_ALIGN = True          # Stichrichtung an gerade Endschnitte anlehnen (wie Profi-Schriften)
END_ALIGN_MAX = math.radians(40)     # gegen die Hauptachse der Säule
END_ALIGN_LOCAL = math.radians(65)   # gegen die örtliche Senkrechte (Skelett biegt an Spitzen ab)


def _edge_dev(poly, arr, hw: float, at_start: bool):
    """Winkel (rad) zwischen 'senkrecht zur Säule' und der Endkante am Säulenende.

    Profi-Schriften schneiden Strichenden meist parallel zur Grund-/Oberlinie und lassen die
    Stiche schon vorher in diese Richtung drehen (X, V, schräge Beine). Gemessen: in schrägen
    Säulen weichen die Profi-Stiche im Mittel 12–15° von 'senkrecht zur Säule' ab.
    Gesucht wird die längste gerade Umrisskante nahe der Spitze, die quer zur Säule liegt.
    Liefert None, wenn das Ende rund oder unklar ist."""
    n = len(arr)
    # Achsrichtung aus dem ruhigen Mittelteil (das Skelett biegt an der Spitze in die Ecke ab)
    k1 = min(n - 1, max(1, int(round(n * 0.2))))
    k2 = min(n - 1, max(k1 + 1, int(round(n * 0.5))))
    if at_start:
        tip, inner, outer = arr[0], arr[k2], arr[k1]
    else:
        tip, inner, outer = arr[-1], arr[n - 1 - k2], arr[n - 1 - k1]
    ax = outer - inner
    al = math.hypot(*ax)
    if al < 1e-6:
        return None
    # nur gerade Striche (X, V, Z, Beine): bei Bögen (C, S, U) bleiben Profis senkrecht
    k3 = min(n - 1, max(k2 + 1, int(round(n * 0.8))))
    far = arr[n - 1 - k3] if not at_start else arr[k3]
    ax2 = inner - far
    l2 = math.hypot(*ax2)
    if l2 < 1e-6:
        return None
    if (ax[0] * ax2[0] + ax[1] * ax2[1]) / (al * l2) < math.cos(math.radians(12)):
        return None
    ux, uy = ax / al
    simp = poly.simplify(min(0.12, 0.08 * hw + 0.03))
    rings = [simp.exterior] + list(simp.interiors) if simp.geom_type == "Polygon" else []
    best = None
    tipP = Point(float(tip[0]), float(tip[1]))
    for ring in rings:
        cs = list(ring.coords)
        for p0, p1 in zip(cs, cs[1:]):
            ex, ey = p1[0] - p0[0], p1[1] - p0[1]
            el = math.hypot(ex, ey)
            if el < 1.1 * hw:
                continue
            if LineString([p0, p1]).distance(tipP) > 0.6 * hw + 0.1:
                continue
            cosang = abs(ex * ux + ey * uy) / el
            if cosang > math.cos(math.radians(45)):
                continue            # liegt längs der Säule: Seitenkante, keine Endkante
            if best is None or el > best[0]:
                best = (el, ex, ey)
    if best is None:
        return None
    edge = math.atan2(best[2], best[1])
    perp = math.atan2(ux, -uy)
    dev = (edge - perp + math.pi / 2) % math.pi - math.pi / 2
    if abs(dev) < math.radians(4):
        return None
    # absolute Stichrichtung (Winkel mod 180°), höchstens END_ALIGN_MAX schräg zur Säule
    return perp + max(-END_ALIGN_MAX, min(END_ALIGN_MAX, dev))


def _end_cut_devs(poly, arr, br):
    """Je Querschnitt (Zielrichtung absolut, Gewicht 0..1) oder None.

    Zwei gerade Endschnitte: die Richtung dreht gleichmässig von der einen Endkante zur anderen
    (Gewicht 1 – so liegen die Stiche im ganzen X-Balken parallel zur Grundlinie). Nur ein
    gerader Endschnitt: Gewicht von 1 an der Kante auf 0 nach ~3 Säulenbreiten."""
    if not END_ALIGN or len(arr) < 6:
        return None
    # an der Spitze ist die Skelett-Breite fast 0 → typische Breite des Astes nehmen
    hwm = float(np.median(br.hw)) if br.hw else 1.0
    a0 = _edge_dev(poly, arr, hwm, True) if br.leaf_start and not br.corner_start else None
    a1 = _edge_dev(poly, arr, hwm, False) if br.leaf_end and not br.corner_end else None
    if a0 is None and a1 is None:
        return None
    seg = np.hypot(*np.diff(arr, axis=0).T)
    s = np.concatenate([[0.0], np.cumsum(seg)])
    L = s[-1]
    if L < 1e-6:
        return None
    blend = max(6 * hwm, 1.0)
    if a0 is not None and a1 is not None:
        dd = (a1 - a0 + math.pi / 2) % math.pi - math.pi / 2
        return [(a0 + dd * t, 1.0) for t in s / L]
    if a0 is not None:
        return [(a0, float(w)) for w in np.clip(1 - s / min(blend, L), 0, 1)]
    return [(a1, float(w)) for w in np.clip(1 - (L - s) / min(blend, L), 0, 1)]

def _clamp_into(area, c: Pt, p: Pt, overlap: float) -> Pt:
    """Strecke c→p höchstens `overlap` weit in `area` hineinreichen lassen."""
    seg = LineString([c, p])
    if not seg.intersects(area):
        return p
    inter = seg.intersection(area)
    if inter.is_empty:
        return p
    # Eintrittspunkt: der Punkt der Schnittmenge, der c am nächsten ist
    d_in = min(Point(c).distance(g) for g in getattr(inter, "geoms", [inter]))
    L = dist(c, p)
    if L < 1e-9 or d_in + overlap >= L:
        return p
    t = (d_in + overlap) / L
    return (c[0] + (p[0] - c[0]) * t, c[1] + (p[1] - c[1]) * t)


def _clamp_out(poly, c: Pt, p: Pt, allow: float) -> Pt:
    """p auf der Strecke c→p so weit zurückziehen, dass es höchstens `allow` ausserhalb liegt."""
    if poly.distance(Point(p)) <= allow + 0.03:
        return p
    lo, hi = 0.0, 1.0
    for _ in range(7):
        t = (lo + hi) / 2
        q = (c[0] + (p[0] - c[0]) * t, c[1] + (p[1] - c[1]) * t)
        if poly.distance(Point(q)) <= allow:
            lo = t
        else:
            hi = t
    return (c[0] + (p[0] - c[0]) * lo, c[1] + (p[1] - c[1]) * lo)


def _split_runs(cross):
    runs, cur = [], []
    for x in cross:
        if x is None:
            if len(cur) >= 2:
                runs.append(cur)
            cur = []
        else:
            cur.append(x)
    if len(cur) >= 2:
        runs.append(cur)
    return runs


def _zigzag(cross, max_stitch: float, short_stitch: bool = True) -> list[Pt]:
    """Echter Satin-Zickzack: jeder Querschnitt (im Abstand spacing/2) wechselt die Seite L ↔ R.

    Damit beträgt der Abstand zweier Einstiche auf derselben Kante exakt `spacing` (z. B. 0.40 mm).
    In engen Innenkurven verkürzt Short-Stitching jeden zweiten Einstich auf der Innenseite,
    damit keine Fadenknäuel (Stichhäufung) entstehen."""
    pts: list[Pt] = []
    last = [None, None]          # letzter (ungekürzter) Einstich je Seite
    run = [0, 0]                 # wie viele Einstiche in Folge schon zu eng lagen
    for i, (c, L, R) in enumerate(cross):
        side = i % 2
        target = L if side == 0 else R
        orig = target
        # Kurzstich (wie Ink/Stitch / Wilcom): liegen auf einer Seite Einstiche enger als
        # SHORT_GAP (Innenkurve, Drehpunkt eines Fächers an Serife/Ecke), werden sie abgestuft zur
        # Mitte hin gekürzt (0 / tief / halb / sehr tief …) – so verteilen sich die Einstiche auf
        # mehrere Löcher statt alle ins selbe zu stechen (Knubbel, Loch im Stoff).
        if short_stitch and last[side] is not None:
            d = dist(last[side], target)
            if d < SHORT_GAP and dist(c, target) > 0.35:
                run[side] += 1
                tight = 1.0 - d / SHORT_GAP
                if tight < 0.5:
                    # sanfte Innenkurve: jeder zweite kürzer
                    inset = 0.25 + 0.4 * tight if run[side] % 2 else 0.0
                else:
                    # Drehpunkt: abgestuft über vier Längen
                    inset = (0.0, 0.25 + 0.4 * tight, 0.3, 0.55)[run[side] % 4]
                target = (target[0] + (c[0] - target[0]) * inset, target[1] + (c[1] - target[1]) * inset)
            else:
                run[side] = 0
        last[side] = orig
        if not pts:
            pts.append(target)
            continue
        prev = pts[-1]
        w = dist(prev, target)
        # Split-Satin bei breiten Säulen (> max_stitch): versetzte Zwischenstiche
        if w > max_stitch:
            # Der Versatz verlängert ein Teilstück um 17.5 % → auch das muss unter max_stitch bleiben
            nseg = int(math.ceil(w * 1.175 / max_stitch))
            shift = 0.35 if (i % 2) else -0.35
            for k in range(1, nseg):
                # Grenzen relativ zu nseg: feste 0.15/0.85 liessen bei sehr breiten Säulen das
                # letzte Teilstück über die Maschinengrenze wachsen
                t = max(0.5 / nseg, min(1 - 0.5 / nseg, (k + shift * 0.5) / nseg))
                pts.append((prev[0] + (target[0] - prev[0]) * t, prev[1] + (target[1] - prev[1]) * t))
        pts.append(target)
    return pts


UNDERLAY_STYLES = ["auto", "mitte", "kante", "zickzack", "kante+zickzack"]


def auto_underlay_style(width_avg: float, knit: bool | str = False) -> str:
    """Unterlage nach Säulenbreite und Stoff – Werte aus den Melco-DesignShop-Fabric-Styles.

    knit: False/"woven" = gewebt (Default), True/"light" = leichte Maschenware (Jersey, Piqué),
    "heavy" = schwere Maschenware (Fleece, Frottee). Auf Maschenware früher die stärkere
    Unterlage: der Stoff dehnt sich unter dem Satin, die Kanten wellen sonst."""
    group = "light" if knit is True else ("woven" if knit is False else knit)
    if group == "none":
        # Ohne Stickvlies: Unterlage nur zum Fixieren der Kanten. Ein Zickzack-Gitter bringt selbst
        # nochmals Faden und Zug in einen Stoff, der nichts hält (Probestick Hoodie ohne Vlies).
        if width_avg < 1.8:
            return "mitte"
        return "kante"
    if group == "heavy":
        # Melco Heavyweight Knits: <2 Zickzack, 2–4 Zickzack+Kante, darüber doppelt (hier Kante+Zickzack)
        if width_avg < 2.0:
            return "zickzack"
        return "kante+zickzack"
    if group == "light":
        # Melco Lightweight Knits: <2 Kante, 2–4 Zickzack, darüber Kante+Zickzack
        if width_avg < 2.0:
            return "kante"
        if width_avg < 4.0:
            return "zickzack"
        return "kante+zickzack"
    # Melco Default: <2 Mittellauf, 2–4 Kantenlauf, 4–6 Zickzack+Kante
    if width_avg < 2.0:
        return "mitte"
    if width_avg < 4.0:
        return "kante"
    return "kante+zickzack"


# Satin-Reihenabstand nach Säulenbreite (mm) – Melco DesignShop "AutoDensity" je Fabric-Style.
# Schmale Säulen LOCKERER (sonst Fadenhäufung, Fransen, Fadenbrüche), breite dichter.
MELCO_DENSITY = {
    "woven": ((0.5, 0.50), (1.0, 0.47), (2.0, 0.40), (3.0, 0.38), (4.0, 0.37), (5.0, 0.36)),
    "light": ((0.5, 0.48), (1.0, 0.45), (2.0, 0.40), (3.0, 0.37), (4.0, 0.36), (5.0, 0.35), (6.0, 0.34), (7.0, 0.33)),
    "heavy": ((0.5, 0.45), (1.0, 0.42), (2.0, 0.38), (3.0, 0.36), (4.0, 0.35), (5.0, 0.34), (6.0, 0.33), (7.0, 0.30)),
}


MAX_SATIN_SPACING = 0.50   # mm: lockerer deckt Satin nicht mehr (Stoff scheint durch), auch ohne Vlies


def table_spacing(width: float, group: str, scale: float = 1.0, loosen: float = 1.0) -> float:
    """Reihenabstand: Melco-Tabelle × Objekt-Dichte (`scale`, vom Nutzer gewählt) × Stoff/Vlies
    (`loosen`). Stoff/Vlies lockern höchstens bis MAX_SATIN_SPACING – eine vom Nutzer bewusst
    lockerer gestellte Dichte bleibt dagegen unangetastet."""
    base = melco_spacing(width, group) * scale
    s = base * loosen
    return s if s <= base else min(s, max(base, MAX_SATIN_SPACING))


def melco_spacing(width: float, group: str = "woven") -> float:
    """Reihenabstand (mm) für eine Säule der Breite `width` nach Melco-Tabelle (linear interpoliert)."""
    tab = MELCO_DENSITY.get(group, MELCO_DENSITY["woven"])
    if width <= tab[0][0]:
        return tab[0][1]
    for (w0, s0), (w1, s1) in zip(tab, tab[1:]):
        if width <= w1:
            return s0 + (s1 - s0) * (width - w0) / (w1 - w0)
    return tab[-1][1]


def _respace(cross, spacing_at):
    """Querschnitte neu verteilen: Abstand je Stelle = spacing_at(Breite)/2 (Zickzack wechselt je
    Querschnitt die Seite → Einstiche auf einer Kante liegen spacing_at auseinander)."""
    if len(cross) < 3:
        return cross
    s = [0.0]
    for (c0, _, _), (c1, _, _) in zip(cross, cross[1:]):
        s.append(s[-1] + dist(c0, c1))
    total = s[-1]
    if total < 1e-6:
        return cross

    def at(t):
        j = max(0, min(len(s) - 2, bisect.bisect_right(s, t) - 1))
        seg = s[j + 1] - s[j]
        u = 0.0 if seg < 1e-9 else min(1.0, max(0.0, (t - s[j]) / seg))
        a, b = cross[j], cross[j + 1]
        return tuple((a[k][0] + (b[k][0] - a[k][0]) * u, a[k][1] + (b[k][1] - a[k][1]) * u) for k in range(3))

    out = [cross[0]]
    t = 0.0
    while True:
        c, L, R = out[-1]
        t += max(0.1, spacing_at(dist(L, R)) / 2.0)
        if t >= total - 0.05:
            break
        out.append(at(t))
    out.append(cross[-1])
    return out


def _edge_walk(cross, inset: float = 0.45) -> list[Pt]:
    """Kantenlauf: entlang der linken Kante hin, entlang der rechten zurück (stabilisiert beide Ränder)."""
    def ins(c, p):
        d = dist(c, p)
        if d < inset * 2:
            return c
        return (c[0] + (p[0] - c[0]) * (d - inset) / d, c[1] + (p[1] - c[1]) * (d - inset) / d)
    left = [ins(c, L) for c, L, _ in cross]
    right = [ins(c, R) for c, _, R in reversed(cross)]
    return resample_path(left + right, 2.0)


def _underlay(cross, width_avg: float, spacing: float, style: str = "auto") -> list[Pt]:
    """Unterlage je nach Stil: Mittellauf, Kantenlauf, Zickzack oder Kante + Zickzack."""
    if style in ("auto", "auto-knit", "auto-heavy", "auto-light"):
        style = auto_underlay_style(width_avg, knit={"auto": "woven", "auto-knit": "light",
                                                     "auto-heavy": "heavy", "auto-light": "none"}[style])
    if style == "kante":
        return _edge_walk(cross)
    centers = [c for c, _, _ in cross]
    out = _edge_walk(cross) if style == "kante+zickzack" else resample_path(centers, 2.0)
    if style == "kante+zickzack":
        # Kantenlauf endet am Start → Zickzack läuft hin (Satin kommt dann zurück)
        cross = list(reversed(cross))
    if style in ("zickzack", "kante+zickzack"):
        back = list(reversed(cross))
        zz = []
        step = max(1, int(round(2.2 / (spacing / 2))))
        for i, (c, L, R) in enumerate(back[::step]):
            inset = 0.45
            def ins(p):
                d = dist(c, p)
                if d < inset * 2:
                    return c
                return (c[0] + (p[0] - c[0]) * (d - inset) / d, c[1] + (p[1] - c[1]) * (d - inset) / d)
            zz.append(ins(L) if i % 2 == 0 else ins(R))
        if zz:
            out.extend(subdivide(out[-1], zz[0], 3.0))
            for p in zz[1:]:
                out.extend(subdivide(out[-1], p, 7.0))
    return out


def _pinch_end_caps(cross, n_taper: int = 5):
    """Für 3D-Puff-Foam: Verjüngt die ersten und letzten Querschnitte einer offenen Satinsäule
    keilförmig zur Mitte hin ('Pinch-Cap'), damit der 3D-Schaumstoff an den Säulenenden komplett
    eingeschlossen und sauber perforiert wird."""
    if len(cross) < 4:
        return cross
    c0, c_last = cross[0][0], cross[-1][0]
    if dist(c0, c_last) < 0.6:
        return cross  # geschlossener Ring braucht keine End-Caps
    out = list(cross)
    # Zusätzliche dichte Perforations-Stiche am Start- und Endrand
    for end_idx, direction in ((0, 1), (-1, -1)):
        c, L, R = out[end_idx]
        cap_steps = []
        for k in range(1, n_taper + 1):
            t = k / (n_taper + 1)  # von Spitze (schmal) zu voller Breite
            Lk = (c[0] + (L[0] - c[0]) * t, c[1] + (L[1] - c[1]) * t)
            Rk = (c[0] + (R[0] - c[0]) * t, c[1] + (R[1] - c[1]) * t)
            cap_steps.append((c, Lk, Rk))
        if end_idx == 0:
            out = cap_steps + out
        else:
            out = out + list(reversed(cap_steps))
    return out


def _puff_perforation_underlay(cross) -> list[Pt]:
    """Spezielle 3D-Puff-Unterlage: Läuft mit kurzen, scharfen Perforationsstichen (1.2 mm)
    entlang beider Säulenkanten (L und R), um den Schaumstoff vor dem Satin-Deckstich anzuritzen."""
    left_rail = [L for _, L, _ in cross]
    right_rail = [R for _, _, R in reversed(cross)]
    return resample_path(left_rail + right_rail, 1.2)


def satin_runs(geom, spacing: float = 0.4, pull_comp: float = 0.15, max_stitch: float = 7.0,
               underlay: bool = True, start: Pt | None = None, puff_3d: bool = False,
               underlay_style: str = "auto", pull_pct: float = 0.0,
               end_hint: Pt | None = None, glyph: str = "", glyph_template: str = "auto",
               density_group: str | None = None, density_scale: float = 1.0,
               density_loosen: float = 1.0) -> SatinResult:
    """density_group: None = fester Reihenabstand `spacing`; "woven"/"light"/"heavy" = Abstand nach
    Säulenbreite wie Melco (MELCO_DENSITY), mal density_scale."""
    res = SatinResult()
    leftovers = []
    from .fill import _travel, inner_path  # lokale Abhängigkeit vermeiden
    polys = polygons_of(clean(geom, 0.05))
    template_cols = None
    if glyph and glyph_template != "off" and len(polys) == 1 and not puff_3d:
        from .glyph_template import template_columns
        template_cols = template_columns(polys[0], glyph, spacing, glyph_template)
    res.template = template_cols is not None
    for pi, poly in enumerate(polys):
        branches = [] if template_cols is not None else skeleton_branches(poly)
        prepared_poly = prep(poly.buffer(0.05))
        rings = [poly.buffer(-0.2).exterior] if not poly.buffer(-0.2).is_empty and isinstance(poly.buffer(-0.2), Polygon) else [poly.exterior]
        covered_parts = []
        covered = None
        # längste Äste zuerst (Hauptstriche), winzige Nebenäste begrenzen
        branches.sort(key=lambda b: -len(b.pts))
        branches = branches[:18]
        segments = []
        for br in branches:
            cross_all = _rails_for_branch(poly, prepared_poly, br, spacing, pull_comp, covered, pull_pct)
            for cross in _split_runs(cross_all):
                quads = []
                for (c0, L0, R0), (c1, L1, R1) in zip(cross, cross[1:]):
                    q = Polygon([L0, R0, R1, L1])
                    if q.is_valid and q.area > 0:
                        quads.append(q)
                if not quads:
                    continue
                cov = unary_union(quads).buffer(0.05)
                covered_parts.append(cov)
                segments.append(cross)
            if covered_parts:
                cu = unary_union(covered_parts)
                covered = _PreparedWrap(prep(cu.buffer(-0.25)), cu)
        if template_cols is not None:
            done = None
            for cross in template_cols:
                cross = _template_pull(poly, cross, pull_comp, pull_pct)
                if done is not None and TEMPLATE_CLIP_JOINS:
                    cross = _trim_covered_ends(cross, done)
                    cross = _shorten_into_done(cross, done_geom)
                    if len(cross) < 2:
                        continue
                # konvexe Hülle je Viereck: im Fächer kreuzen sich die Zuschläge, das Viereck wäre
                # ungültig und die Fläche fehlte (→ unnötige Flick-Füllung)
                quads = [MultiPoint([L0, R0, R1, L1]).convex_hull for (_, L0, R0), (_, L1, R1) in zip(cross, cross[1:])]
                quads = [q for q in quads if q.area > 0]
                if quads:
                    covered_parts.append(unary_union(quads).buffer(0.05))
                    done_geom = unary_union(covered_parts).buffer(-0.1)
                    done = prep(done_geom)
                segments.append(cross)
        # Reihenfolge: nächster Einstieg

        def make_seq(cross):
            widths = [dist(L, R) for _, L, R in cross]
            wavg = sum(widths) / len(widths)
            seq: list[Pt] = []
            if density_group and not puff_3d:
                cross = _respace(cross, lambda w: table_spacing(w, density_group, density_scale, density_loosen))
            if puff_3d:
                cross = _pinch_end_caps(cross, n_taper=5)
                seq.extend(_puff_perforation_underlay(cross))
                seq.extend(_zigzag(cross, max_stitch=max(max_stitch, 10.0), short_stitch=False))
            else:
                if underlay and wavg > 1.2:
                    ul = _underlay(cross, wavg, spacing, underlay_style)
                    if template_cols is not None and dist(ul[-1], cross[0][0]) > dist(ul[-1], cross[-1][0]):
                        # Vorlagen-Säulen wie bei Ink/Stitch: Unterlage hin und zurück, dann läuft
                        # der Satin vom Anfang zum Ende – die Säule „bewegt“ die Nadel weiter, und
                        # der Weg zur nächsten Säule muss nicht sichtbar über fertigen Satin laufen.
                        ul = ul + list(reversed(ul))[1:]
                    seq.extend(ul)
                    # Satin startet dort, wo die Unterlage endet
                    if dist(ul[-1], cross[0][0]) > dist(ul[-1], cross[-1][0]):
                        cross = list(reversed(cross))
                seq.extend(_zigzag(cross, max_stitch))
            return seq

        # Reihenfolge der Äste: kürzeste Gesamtwege, Ausstieg Richtung nächstes Objekt
        # (dann ist der Weg zum nächsten Buchstaben kurz: Faden ziehen statt schneiden)
        cur = start if not res.runs else res.runs[-1][-1]
        hint = end_hint if pi == len(polys) - 1 else None
        if template_cols is not None:
            # Reihenfolge der Vorlage beibehalten (sie bestimmt, welche Säule oben liegt und die
            # Nähte verdeckt); nur die Richtung jeder Säule wird so gewählt, dass der Weg kurz ist.
            # Schlitze schliessen (R: Bauch berührt den Stamm nur fast) – darüber darf der Weg
            # … und alles, was die Säulen ohnehin bedecken (die R-Verbindung stickt über den Schlitz)
            closed_poly = polygons_of(unary_union([poly] + covered_parts).buffer(0.2).buffer(-0.2))
            closed_poly = max(closed_poly, key=lambda q: q.area) if closed_poly else poly
            body = closed_poly.buffer(0.05)

            _plen: dict = {}

            def path_len(a, b, _cache=_plen, route=False):
                # echte Weglänge durchs Innere: Luftlinie täuscht, wenn ein Loch (R-Bauch) dazwischen liegt
                key = (round(a[0], 2), round(a[1], 2), round(b[0], 2), round(b[1], 2))
                if key not in _cache:
                    if body.contains(LineString([a, b])):
                        _cache[key] = (dist(a, b), [a, b])
                    else:
                        tr = inner_path(closed_poly, a, b, 2.5, inset=0.1)
                        _cache[key] = (60.0, [a, b]) if tr is None else (
                            sum(dist(p, q) for p, q in zip([a] + tr, tr)), [a] + list(tr))
                return _cache[key][1] if route else _cache[key][0]
            ordered = _fixed_order(segments, make_seq, cur, hint, path_len)
        else:
            ordered = _order_segments(segments, make_seq, cur, hint, prepared_poly)
        col_areas = None
        if template_cols is not None and len(ordered) == len(segments):
            col_areas = []
            for cross in segments:
                qs = [Polygon([L0, R0, R1, L1]) for (_, L0, R0), (_, L1, R1) in zip(cross, cross[1:])]
                col_areas.append(unary_union([q for q in qs if q.is_valid and q.area > 0]))
        segments = []
        run: list[Pt] = []
        for si, seq in enumerate(ordered):
            if not seq:
                continue
            if run:
                tr = None
                if col_areas is not None:
                    # Weg unter den Säulen, die noch kommen (wie die Verbindungsstiche in
                    # Profi-Schriften): so verschwindet er, statt über fertigem Satin zu liegen
                    future = unary_union(col_areas[si:]).buffer(0.2).intersection(poly)
                    region = unary_union([future, Point(run[-1]).buffer(0.9).intersection(poly)])
                    if not region.is_empty:
                        tr = inner_path(region, run[-1], seq[0], 2.5, inset=0.12)
                    if tr is None and body.contains(LineString([run[-1], seq[0]])):
                        tr = subdivide(run[-1], seq[0], 2.5)
                    if tr is None:
                        tr = inner_path(closed_poly, run[-1], seq[0], 2.5, inset=0.1)
                if tr is None:
                    tr = _travel(poly, prepared_poly, rings, run[-1], seq[0], 2.5)
                if tr is None:
                    # Buchstabe am Stück: Weg durchs Innere statt Trim (verschwindet unter dem Satin)
                    tr = inner_path(poly, run[-1], seq[0], 2.5)
                if tr is None:
                    res.runs.append(run)
                    run = list(seq)
                else:
                    run.extend(tr)
                    run.extend(seq[1:] if tr else seq)
            else:
                run = list(seq)
            cur = run[-1]
        if run:
            res.runs.append(run)
        if template_cols is not None:
            # Profi-Aufbau: der Buchstabe ist die Schrift – kleine Abweichungen zum Logo-Umriss
            # werden nicht mit Füllstichen geflickt (das gäbe wieder zwei Schichten)
            pass
        elif covered_parts:
            left = poly.difference(unary_union(covered_parts).buffer(0.1))
            left = clean(left, 0.8)
            # nur nennenswerte Teile (keine Splitter)
            left = clean(left.buffer(-0.25).buffer(0.35), 0.8)
            if not left.is_empty:
                leftovers.append(left)
        else:
            leftovers.append(poly)
    res.leftover = unary_union(leftovers) if leftovers else None
    if start is not None and res.runs and not puff_3d:
        res.runs[0] = _hidden_entry(polys, start, res.runs[0])
    return res


WIDE_PULL_FROM = 5.0      # mm: ab dieser Säulenbreite zusätzlicher Zugausgleich
WIDE_PULL_PER_MM = 0.02   # mm je Seite und mm Breite darüber (13 mm Säule: +0.16 mm je Seite)


def wide_pull(width: float) -> float:
    """Breite Satinsäulen ziehen sich deutlich stärker ein als schmale (der Faden spannt über
    eine längere Strecke). Ab 5 mm wächst der Zugausgleich mit der Breite – wie die automatische
    Zugkompensation professioneller Programme."""
    return WIDE_PULL_PER_MM * max(0.0, width - WIDE_PULL_FROM)


TEMPLATE_DEDUP = 0.30   # mm: zurückgenommene Querschnitt-Enden näher als das werden ausgelassen


def _template_pull(poly, cross, pull_comp: float, pull_pct: float):
    """Zugausgleich für Vorlagen-Säulen: beide Seiten quer zur Säule nach aussen schieben."""
    out = []
    for c, L, R in cross:
        # Vorlagen-Querschnitte, die über die Form hinausragen (Säulenende neben einer Bucht,
        # z. B. R-Stamm unten), auf die Kante zurücknehmen: sonst liegen dort freie Stiche
        dL, dR = poly.distance(Point(L)), poly.distance(Point(R))
        if dL > 0.3 or dR > 0.3:
            if poly.distance(Point(c)) >= 0.05:
                continue   # ganzer Querschnitt neben der Form (Vorlage passt hier nicht)
            if dL > 0.3:
                L = _clamp_out(poly, c, L, 0.05)
            if dR > 0.3:
                R = _clamp_out(poly, c, R, 0.05)
            c = ((L[0] + R[0]) / 2, (L[1] + R[1]) / 2)
            if dist(L, R) < 0.5:
                continue   # nur ein Stummel bliebe: würde an der Ecke Stiche häufen
            if out and (dist(L, out[-1][1]) < TEMPLATE_DEDUP or dist(R, out[-1][2]) < TEMPLATE_DEDUP):
                continue   # zurückgenommene Enden fallen auf denselben Eckpunkt: nicht häufen
        w = dist(L, R)
        if w < 1e-9:
            continue
        pc = pull_comp + pull_pct * w + wide_pull(w)
        ux, uy = (R[0] - L[0]) / w, (R[1] - L[1]) / w
        L2 = (L[0] - ux * pc, L[1] - uy * pc)
        R2 = (R[0] + ux * pc, R[1] + uy * pc)
        if pc > 0:
            # Begrenzen darf nur den Zuschlag kürzen, nie die gemessene Kante nach innen ziehen
            Lc, Rc = _clamp_out(poly, c, L2, pc), _clamp_out(poly, c, R2, pc)
            L2 = Lc if dist(Lc, R) >= w else L
            R2 = Rc if dist(Rc, L) >= w else R
        out.append((c, L2, R2))
    return out


def _trim_covered_ends(cross, done, keep: int = 2):
    """Anfang/Ende einer Säule, die ganz auf schon gestickten Säulen liegen, weglassen (bis auf
    `keep` Querschnitte Überlappung, damit die Naht zu bleibt). Sonst lägen an Ecken ganze Fächer
    langer Stiche doppelt übereinander (E unten links, Serifen oben)."""
    inside = [done.contains(LineString([L, R])) for _, L, R in cross]
    a = 0
    while a < len(cross) and inside[a]:
        a += 1
    b = len(cross)
    while b > a and inside[b - 1]:
        b -= 1
    if a == len(cross):
        return []
    return cross[max(0, a - keep):min(len(cross), b + keep)]


def _shorten_into_done(cross, done_geom, frac: float = 0.3):
    """An den Säulenenden (Fächer an Serifen, Ansatz an einen Stamm): Der Teil eines Querschnitts,
    der auf einer schon gestickten Säule liegt, wird weggelassen – bis auf JOIN_OVERLAP, damit die
    Naht zu bleibt. Sonst laufen lange Stiche quer über den fertigen Satin (E-Ecken, R-Serife).
    Bleibt von einem Endquerschnitt fast nichts übrig, fällt er ganz weg."""
    if done_geom is None or done_geom.is_empty or len(cross) < 4:
        return cross
    n = len(cross)
    k = max(2, int(n * frac))
    pd = prep(done_geom)
    out = []
    for i, (c, L, R) in enumerate(cross):
        if k <= i < n - k:
            out.append((c, L, R))
            continue
        seg = LineString([L, R])
        if not pd.intersects(seg):
            out.append((c, L, R))
            continue
        free = seg.difference(done_geom)
        pieces = [g for g in getattr(free, "geoms", [free]) if g.geom_type == "LineString" and g.length > 0]
        full = seg.length
        if not pieces:
            out.append(None)
            continue
        best = max(pieces, key=lambda g: g.length)
        if best.length >= full - 0.05:
            out.append((c, L, R))
            continue
        a, b = (seg.project(Point(p)) for p in (best.coords[0], best.coords[-1]))
        a, b = min(a, b), max(a, b)
        # nur dort verlängern, wo der Schnitt an fertigen Satin grenzt (nicht am Buchstabenrand)
        a = max(0.0, a - JOIN_OVERLAP) if a > 0.02 else a
        b = min(full, b + JOIN_OVERLAP) if b < full - 0.02 else b
        if b - a < 0.35:
            out.append(None)
            continue
        pa, pb = seg.interpolate(a), seg.interpolate(b)
        L2, R2 = (pa.x, pa.y), (pb.x, pb.y)
        out.append((((L2[0] + R2[0]) / 2, (L2[1] + R2[1]) / 2), L2, R2))
    # weggefallene Querschnitte nur an den Enden entfernen (in der Mitte bliebe sonst ein Loch)
    a, b = 0, len(out)
    while a < b and out[a] is None:
        a += 1
    while b > a and out[b - 1] is None:
        b -= 1
    res = []
    for i in range(a, b):
        res.append(out[i] if out[i] is not None else cross[i])
    return res


def _fixed_order(segments, make_seq, cur, hint, path_len=None):
    """Säulen in gegebener Reihenfolge (Vorlage); je Säule die Richtung so, dass die Wege
    *insgesamt* kurz sind (DP über alle Richtungen, nicht nur der nächste Schritt).
    Mit Unterlage endet eine Säule dort, wo sie anfängt – darum zählt die Vorausschau."""
    cands = []
    for si, cross in enumerate(segments):
        cs = []
        for cr in (cross, list(reversed(cross))):
            sq = make_seq(cr)
            if not sq:
                continue
            cs.append(sq)
            if si == len(segments) - 1 and hint is not None:
                # Letzte Säule: ein Stich mehr über das Ende, damit die Nadel auf der Seite
                # steht, die zum nächsten Buchstaben zeigt (kurzer Sprung statt Schnitt)
                _, L, R = cr[-1]
                other = R if dist(sq[-1], L) < dist(sq[-1], R) else L
                if dist(sq[-1], other) > 0.3:
                    cs.append(sq + [other])
        if cs:
            cands.append(cs)
    if not cands:
        return []
    # Fertig gestickte Fläche vor Säule i: ein Weg darüber bliebe als Faden auf dem Satin sichtbar
    # (E: Arm nach rechts sticken und oben drüber zurück zum Stamm) → teuer machen
    done_before = [None]
    acc = []
    for cross in segments[:-1]:
        qs = [MultiPoint([L0, R0, R1, L1]).convex_hull for (_, L0, R0), (_, L1, R1) in zip(cross, cross[1:])]
        acc.append(unary_union([q for q in qs if q.area > 0]).buffer(-0.15))
        done_before.append(unary_union(acc))

    def over_done(i, a, b):
        dn = done_before[i] if i < len(done_before) else None
        if dn is None or dn.is_empty or dist(a, b) < 0.5:
            return 0.0
        pts = [a, b]
        if path_len is not None:
            try:
                pts = path_len(a, b, route=True)
            except TypeError:
                pass
        if len(pts) < 2:
            return 0.0
        return 2.0 * LineString(pts).intersection(dn).length

    # best[k] = (Kosten, Pfad) für die aktuelle Säule in Richtung k
    best = [((dist(cur, s[0]) if cur is not None else 0.0), [k]) for k, s in enumerate(cands[0])]
    for i in range(1, len(cands)):
        nb = []
        for k, s in enumerate(cands[i]):
            opts = [(best[j][0] + (path_len or dist)(cands[i - 1][j][-1], s[0])
                     + over_done(i, cands[i - 1][j][-1], s[0]), best[j][1] + [k])
                    for j in range(len(best))]
            nb.append(min(opts, key=lambda t: t[0]))
        best = nb
    if hint is not None:
        def hcost(e):
            dh = dist(e, hint)
            # weiter weg vom nächsten Buchstaben droht ein Schnitt: das wiegt schwerer als Weg
            return 1.5 * dh + 1.5 * max(0.0, dh - 5.0)
        best = [(c + hcost(cands[-1][path[-1]][-1]), path) for c, path in best]
    _, path = min(best, key=lambda t: t[0])
    return [cands[i][k] for i, k in enumerate(path)]


def _hidden_entry(polys, start: Pt, run: list[Pt]) -> list[Pt]:
    """Einstieg unter dem eigenen Satin: an der Stelle einsteigen, die der Nadel am nächsten
    liegt, und von dort mit Laufstichen durchs Innere zum eigentlichen Anfang laufen. Der Weg
    wird danach vom Satin zugedeckt. So bleibt der Sprung vom vorigen Buchstaben kurz (Faden
    ziehen statt schneiden), auch wenn der Buchstabe auf der anderen Seite beginnen muss."""
    from shapely.geometry import Point
    from shapely.ops import nearest_points

    from .fill import inner_path
    d0 = dist(start, run[0])
    if d0 < 1.5:
        return run
    poly = min(polys, key=lambda p: p.distance(Point(run[0])))
    inner = poly.buffer(-0.3)
    if inner.is_empty:
        return run
    entry = nearest_points(inner, Point(start))[0]
    entry = (entry.x, entry.y)
    if dist(start, entry) > d0 - 0.3:
        return run
    tr = inner_path(poly, entry, run[0], 2.0, max_len=40.0)
    if tr is None:
        return run
    return [entry] + tr[:-1] + run


def _order_segments(segments, make_seq, cur, hint, inside=None):
    """Stickfolgen der Äste in guter Reihenfolge.

    Bis DP_MAX_SEGMENTS Äste exakt (Bitmasken-DP über Reihenfolge und Richtung): minimiert die Summe der
    Verbindungswege, den Einstieg von `cur` und – mit `hint` – den Weg vom Ende zum nächsten
    Objekt. Darüber gierig (nächster Einstieg). Ringe (O, 0) beginnen bei `hint` bzw. `cur`."""
    n = len(segments)
    if n == 0:
        return []
    if n == 1 and _is_ring(segments[0]):
        sg = segments[0]
        ref = hint if hint is not None else cur
        k = 0 if ref is None else min(range(len(sg) - 1), key=lambda j: dist(ref, sg[j][0]))
        return [make_seq(sg[k:] + sg[1:k + 1]) if k else make_seq(sg)]
    opts = []
    for sg in segments:
        o = []
        for rv in (False, True):
            sq = make_seq(list(reversed(sg)) if rv else sg)
            o.append(sq if sq else None)
        opts.append(o)
    if n > DP_MAX_SEGMENTS:
        # Gierig, aber der Ast, der am nächsten beim folgenden Objekt endet, kommt zuletzt
        out, left, c = [], list(range(n)), cur
        last = None
        if hint is not None:
            cands = [(dist(opts[i][rv][-1], hint), i, rv) for i in range(n) for rv in (0, 1) if opts[i][rv]]
            if cands:
                _, li, lrv = min(cands)
                last = opts[li][lrv]
                left.remove(li)
        while left:
            best = None
            for i in left:
                for rv in (0, 1):
                    sq = opts[i][rv]
                    if sq is None:
                        continue
                    d = 0.0 if c is None else dist(c, sq[0])
                    if best is None or d < best[0]:
                        best = (d, i, rv)
            if best is None:
                break
            _, i, rv = best
            left.remove(i)
            out.append(opts[i][rv])
            c = opts[i][rv][-1]
        if last is not None:
            out.append(last)
        return out
    def hop(a, b):
        """Wegkosten: gerade durch die Form ≈ Länge; sonst Umweg (Kontur/Inneres) oder Trim."""
        d = dist(a, b)
        if d < 1.2 or inside is None or inside.contains(LineString([a, b])):
            return d
        return 2.5 * d + 3.0

    # Flächen der Äste: ein Weg über einen schon gestickten Ast bliebe als Strich auf dem
    # Satin sichtbar → in der DP (die weiss, was schon gestickt ist) bestrafen.
    areas = []
    for sg in segments:
        cs = [c for c, _, _ in sg]
        w = sum(dist(L, R) for _, L, R in sg) / max(len(sg), 1)
        areas.append(LineString(cs).buffer(max(w / 2, 0.3)) if len(cs) >= 2 else None)
    hop_memo: dict = {}

    def hop_cost(i, rv, j, rj, mask):
        k = (i, rv, j, rj)
        if k not in hop_memo:
            a, b = opts[i][rv][-1], opts[j][rj][0]
            base = hop(a, b)
            over = 0
            if dist(a, b) > 1.2:
                ln = LineString([a, b])
                for m, ar in enumerate(areas):
                    if m != j and ar is not None and ln.intersection(ar).length > 0.8:
                        over |= 1 << m
            hop_memo[k] = (base, over, dist(a, b))
        base, over, d = hop_memo[k]
        if over & mask:
            base += 1.5 * d + 2.0
        return base

    INF = float("inf")
    full = (1 << n) - 1
    cost = {}
    prev = {}
    for i in range(n):
        for rv in (0, 1):
            sq = opts[i][rv]
            if sq is None:
                continue
            if cur is None:
                cost[(1 << i, i, rv)] = 0.0
            else:
                # Einstieg weit weg vom vorherigen Objekt kostet einen Fadenschnitt
                ds = dist(cur, sq[0])
                cost[(1 << i, i, rv)] = 0.5 * ds + (30.0 if ds > START_JUMP_MM else 0.0)
    for mask in range(1, full + 1):
        for i in range(n):
            if not mask & (1 << i):
                continue
            for rv in (0, 1):
                c0 = cost.get((mask, i, rv))
                if c0 is None:
                    continue
                e = opts[i][rv][-1]
                for j in range(n):
                    if mask & (1 << j):
                        continue
                    for rj in (0, 1):
                        sq = opts[j][rj]
                        if sq is None:
                            continue
                        key = (mask | (1 << j), j, rj)
                        c = c0 + hop_cost(i, rv, j, rj, mask)
                        if c < cost.get(key, INF):
                            cost[key] = c
                            prev[key] = (mask, i, rv)
    best = None
    for (mask, i, rv), c in cost.items():
        if mask != full:
            continue
        if hint is not None:
            # Ende weit weg vom nächsten Objekt kostet einen Fadenschnitt → stark bestrafen
            dh = dist(opts[i][rv][-1], hint)
            c += dh + (60.0 if dh > EXIT_JUMP_MM else 0.0)
        if best is None or c < best[0]:
            best = (c, (mask, i, rv))
    if best is None:
        return [o for o in (opts[i][0] or opts[i][1] for i in range(n)) if o]
    key = best[1]
    seqs = []
    while key is not None:
        _, i, rv = key
        seqs.append(opts[i][rv])
        key = prev.get(key)
    return list(reversed(seqs))


def _is_ring(cross) -> bool:
    """Querschnitte einer geschlossenen Säule (Anfang = Ende)."""
    return len(cross) > 8 and dist(cross[0][0], cross[-1][0]) < 0.3


class _PreparedWrap:
    def __init__(self, prepared, geom=None):
        self.p = prepared
        self.geom = geom   # ungepufferte Fläche der schon gelegten Äste

    def contains(self, pt):
        return self.p is not None and self.p.contains(pt)
