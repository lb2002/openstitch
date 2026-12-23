"""Steppstich, Dreifachstich (Bean) und Motivstich entlang von Pfaden."""
from __future__ import annotations

from .geom import Pt, resample_path


def running_stitch(coords: list[Pt], stitch_len: float = 2.5, closed: bool = False) -> list[Pt]:
    return resample_path(coords, stitch_len, closed=closed)


def bean_stitch(coords: list[Pt], stitch_len: float = 2.5, repeats: int = 1,
                closed: bool = False) -> list[Pt]:
    """Dreifachstich: jeder Stich wird vor-zurück-vor genäht (repeats=1 → 3-fach)."""
    pts = running_stitch(coords, stitch_len, closed)
    if repeats <= 0 or len(pts) < 2:
        return pts
    out = [pts[0]]
    for a, b in zip(pts, pts[1:]):
        out.append(b)
        for _ in range(repeats):
            out.append(a)
            out.append(b)
    return out


def tie_stitches(p: Pt, toward: Pt | None, length: float = 1.0, side: float = 0.0) -> list[Pt]:
    """Vernähstiche (Lock) am Anfang/Ende eines Stichzugs.

    Früher: 4× im selben Loch hin und her (0.6 mm). Das hält schlecht – der Faden geht immer
    durch dasselbe Loch und kann wieder herausrutschen – und zersticht auf Maschenware das
    Loch. Jetzt ein kleines Dreieck in drei verschiedene Löcher entlang der Stichrichtung
    (wie „Triangle Lock“ in Profi-Software): Der Faden verschlingt sich mit dem Unterfaden an
    drei Stellen, der folgende Stichzug deckt die Stiche zu.

    Standard jetzt side=0: die drei Löcher liegen AUF der Linie (wie Ink/Stitch/Wilcom). Das seitliche
    Dreieck war bei Steppschrift als kleine „Pfeilspitze“ an jedem Strichende sichtbar."""
    if toward is None:
        return [p, (p[0] + length, p[1]), p, (p[0] + length, p[1]), p]
    dx, dy = toward[0] - p[0], toward[1] - p[1]
    d = max((dx * dx + dy * dy) ** 0.5, 1e-9)
    # Feste Grösse (nur die Richtung zählt): alle drei Stiche ≥ 0.45 mm, sonst
    # wären es Kurzstiche, die den Faden aufscheuern
    L = length
    ux, uy = dx / d, dy / d
    nx, ny = -uy, ux
    a = (p[0] + ux * L + nx * side, p[1] + uy * L + ny * side)
    b = (p[0] + ux * L * 0.5 - nx * side, p[1] + uy * L * 0.5 - ny * side)
    return [p, a, b, p]


def tie_along(path: list[Pt], length: float = 1.0) -> list[Pt]:
    """Vernähstiche genau auf dem Stichweg (auch in Kurven): path[0] ist der Ein- bzw.
    Ausstich, die Löcher liegen 1.0 und 0.5 mm entlang des Wegs. Bei kurzen ersten Stichen
    in einer Kurve lag der Lock bisher auf der Sehne neben der Linie (kleiner Zacken)."""
    if len(path) < 2 or path[0] == path[-1] and len(path) == 2:
        return tie_stitches(path[0], None, length)

    def at(s):
        acc = 0.0
        for a, b in zip(path, path[1:]):
            d = ((b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2) ** 0.5
            if acc + d >= s and d > 0:
                t = (s - acc) / d
                return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)
            acc += d
        return path[-1]
    total = sum(((b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2) ** 0.5 for a, b in zip(path, path[1:]))
    if total < 0.6 * length:
        return tie_stitches(path[0], path[-1], length)
    L = min(length, total)
    return [path[0], at(L), at(0.5 * L), path[0]]


def bean_path(pts: list[Pt], repeats: int = 1) -> list[Pt]:
    """Bohnenstich auf einem fertigen Stichzug: jeder Stich vor-zurück-vor.

    Abschnitte, die der Zug ein zweites Mal abfährt (Rückweg aus einer Sackgasse), bleiben
    einfach: sonst lägen dort 6 Fäden übereinander."""
    if repeats <= 0 or len(pts) < 2:
        return list(pts)
    seen: set = set()

    def key(a, b):
        ka = (round(a[0], 2), round(a[1], 2))
        kb = (round(b[0], 2), round(b[1], 2))
        return (ka, kb) if ka <= kb else (kb, ka)

    out = [pts[0]]
    for a, b in zip(pts, pts[1:]):
        out.append(b)
        k = key(a, b)
        if k in seen:
            continue
        seen.add(k)
        for _ in range(repeats):
            out.append(a)
            out.append(b)
    return out
