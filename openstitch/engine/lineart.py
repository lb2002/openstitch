"""Strichzeichnungen (Umriss-Stickerei) vorbereiten, wie es ein Profi von Hand macht.

Gelernt am Hoodie-Motiv vom Dez. 2026 (13 Versionen bis zur fertigen Datei):

- keine Linie versehentlich doppelt: Stücke, die auf einer schon vorhandenen Linie liegen, fallen weg
- Linien, die sich treffen sollen, treffen sich bündig: ein Ende knapp vor (oder knapp über) einer
  anderen Linie wird auf die Linie gezogen
- an Abzweigungen (T) und Kreuzungen entsteht ein Knoten: die Wegsuche kann dort abbiegen, das Motiv
  braucht weniger Sprünge und geschlossene Formen laufen in einem Zug
- zwischen getrennten Teilen: entweder bündig (≤ BUTT_MM) oder ein Sprung, der lang genug für die
  Schere ist (≥ SCISSOR_MIN_MM). Kurze gestickte Verbindungen ausserhalb der Zeichnung sind sichtbar.
"""
from __future__ import annotations

from shapely.geometry import LineString, MultiLineString, Point
from shapely.ops import linemerge, substring, unary_union

from .geom import Pt, dist, lines_of

BUTT_MM = 0.6          # so nah = gilt als Berührung, darf direkt weitergestickt werden
SCISSOR_MIN_MM = 3.0   # kürzere Sprungfäden lassen sich nach dem Sticken kaum abschneiden
SNAP_MM = 0.8          # Linienende so nah an einer anderen Linie → bündig anschliessen
DUP_TOL_MM = 0.3       # so nah an einer früheren Linie = dieselbe Linie
DUP_MIN_MM = 1.5       # erst ab dieser Länge gilt es als Doppel (Kreuzungen bleiben)


def _ls(coords) -> LineString | None:
    c = [tuple(map(float, p[:2])) for p in coords]
    if len(c) < 2:
        return None
    ln = LineString(c)
    return ln if ln.length > 0.05 else None


def remove_duplicates(lines: list[LineString], tol: float = DUP_TOL_MM,
                      min_len: float = DUP_MIN_MM) -> list[LineString]:
    """Abschnitte, die (fast) genau auf einer früheren Linie liegen, entfernen.

    Kreuzungen bleiben: dort liegt eine Linie nur über ~2·tol auf der anderen."""
    kept: list[LineString] = []
    for ln in lines:
        parts = [ln]
        if kept:
            near = unary_union(kept).buffer(tol, cap_style=2)
            inside = ln.intersection(near)
            dup = [g for g in lines_of(linemerge(lines_of(inside)) if not inside.is_empty else inside)
                   if g.length >= min_len]
            if dup:
                rest = ln.difference(unary_union(dup).buffer(0.02, cap_style=2))
                parts = [p for p in lines_of(rest) if p.length > 0.5]
        kept.extend(parts)
    return kept


def _end_dir(ln: LineString, at_end: bool, back: float = 0.8):
    L = ln.length
    if at_end:
        a = ln.interpolate(max(0.0, L - back))
        b = Point(ln.coords[-1])
    else:
        a = ln.interpolate(min(L, back))
        b = Point(ln.coords[0])
    dx, dy = b.x - a.x, b.y - a.y
    d = max((dx * dx + dy * dy) ** 0.5, 1e-9)
    return dx / d, dy / d


def snap_ends(lines: list[LineString], snap: float = SNAP_MM) -> list[LineString]:
    """Linienenden, die knapp vor einer anderen Linie aufhören oder knapp darüber hinausstehen,
    bündig auf diese Linie setzen."""
    out = list(lines)
    for i in range(len(out)):
        for at_end in (False, True):
            ln = out[i]
            if ln.length < 2 * snap:
                continue
            coords = list(ln.coords)
            p = Point(coords[-1] if at_end else coords[0])
            others = [o for j, o in enumerate(out) if j != i]
            if not others:
                continue
            other = unary_union(others)
            d = other.distance(p)
            if d < 1e-3 or d > snap:
                # Überstand? Das Endstück kreuzt eine andere Linie knapp vor dem Ende
                tail = substring(ln, ln.length - snap, ln.length) if at_end else substring(ln, 0, snap)
                hit = tail.intersection(other)
                if hit.is_empty or d < 1e-3:
                    continue
                pts = [g for g in getattr(hit, "geoms", [hit]) if g.geom_type == "Point"]
                if not pts:
                    continue
                q = min(pts, key=lambda g: g.distance(p))
                s = ln.project(q)
                out[i] = substring(ln, 0, s) if at_end else substring(ln, s, ln.length)
                continue
            # knapp davor: bis zur Linie verlängern, wenn das ungefähr in Strichrichtung liegt
            from shapely.ops import nearest_points
            q = nearest_points(other, p)[0]
            ux, uy = _end_dir(ln, at_end)
            vx, vy = q.x - p.x, q.y - p.y
            if (ux * vx + uy * vy) < -0.3 * d:
                continue  # Linie liegt hinter dem Ende: nicht zurückbiegen
            if at_end:
                coords.append((q.x, q.y))
            else:
                coords.insert(0, (q.x, q.y))
            out[i] = LineString(coords)
    return out


def split_at_nodes(lines: list[LineString], tol: float = 0.05) -> list[LineString]:
    """Linien an Abzweigungen (fremdes Ende auf der Linie) und Kreuzungen teilen."""
    ends = [Point(c) for ln in lines for c in (ln.coords[0], ln.coords[-1])]
    out: list[LineString] = []
    for i, ln in enumerate(lines):
        cuts: set[float] = set()
        L = ln.length
        for p in ends:
            if ln.distance(p) <= tol:
                s = ln.project(p)
                if 0.3 < s < L - 0.3:
                    cuts.add(round(s, 3))
        for j, o in enumerate(lines):
            if j == i:
                continue
            hit = ln.intersection(o)
            for g in getattr(hit, "geoms", [hit]):
                if g.geom_type == "Point":
                    s = ln.project(g)
                    if 0.3 < s < L - 0.3:
                        cuts.add(round(s, 3))
        if not cuts:
            out.append(ln)
            continue
        marks = [0.0] + sorted(cuts) + [L]
        for a, b in zip(marks, marks[1:]):
            if b - a > 1e-3:
                out.append(substring(ln, a, b))
    return [o for o in out if o.length > 0.05]


def prepare_lines(lines, snap: float = SNAP_MM, dedupe: bool = True) -> list[list[Pt]]:
    """Strichzeichnung bereinigen: Doppel weg, Enden bündig, Knoten an Abzweigungen."""
    ls = [g for g in (_ls(c) for c in lines) if g is not None]
    if len(ls) < 2:
        return [list(g.coords) for g in ls]
    if dedupe:
        ls = remove_duplicates(ls)
    ls = snap_ends(ls, snap)
    ls = split_at_nodes(ls)
    return [list(g.coords) for g in ls]


def gap_cost(d: float) -> float:
    """Kosten eines Übergangs zwischen zwei Teilen: bündig oder scherenlang ist gut, dazwischen
    (sichtbarer Kurzweg oder unschneidbarer Kurzfaden) wird gemieden."""
    if d <= BUTT_MM or d >= SCISSOR_MIN_MM:
        return d
    return d + 3.0 * SCISSOR_MIN_MM


def as_multiline(lines: list[list[Pt]]) -> MultiLineString:
    return MultiLineString([LineString(c) for c in lines if len(c) >= 2])


__all__ = ["BUTT_MM", "SCISSOR_MIN_MM", "prepare_lines", "remove_duplicates", "snap_ends",
           "split_at_nodes", "gap_cost", "dist"]
