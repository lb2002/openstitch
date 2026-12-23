"""Linien-Netz in möglichst wenigen Zügen absticken (Redwork-Prinzip).

Eine Strichzeichnung (Umriss aus einem Foto, SVG-Konturen) besteht aus vielen Linien, die
sich an Knoten treffen. Einzeln gestickt gäbe das viele Sprünge und Schnitte. Hier werden
verbundene Linien als Graph betrachtet und in einem einzigen Zug abgefahren:

* Knoten mit ungerader Kantenzahl werden paarweise über den kürzesten Weg im Netz
  verbunden; diese Wege werden doppelt gestickt (wie beim Redwork, liegt auf der Linie
  und fällt nicht auf). Danach hat jeder Knoten gerade Kantenzahl → Euler-Tour.
* Zwei ungerade Knoten bleiben offen: dort beginnt bzw. endet der Zug (Anfang nahe am
  vorherigen Objekt, Ende möglichst nahe am nächsten).
* Teilnetze ohne Verbindung werden der Reihe nach (nächster Einstieg) gestickt.
"""
from __future__ import annotations

import heapq
import math
from collections import defaultdict

from shapely.geometry import LineString

from .geom import Pt, dist

SNAP_MM = 0.35  # Linienenden näher als das gelten als derselbe Knoten
# Höchstens so lange Wege werden doppelt gestickt, um ungerade Knoten zu paaren. Längere Doppel
# sehen dicker aus als der Rest der Zeichnung (Hoodie-Motiv Dez. 2026: „keine Linie doppelt,
# gleichmässige Dicke“) – dort lieber ein Sprung zum nächsten Zug.
DOUBLE_MAX_MM = 3.0


def _snap_key(p: Pt, tol: float) -> tuple[int, int]:
    return (int(round(p[0] / tol)), int(round(p[1] / tol)))


class _Graph:
    def __init__(self):
        self.virtual: set[int] = set()   # Sprung-Kanten (werden nicht gestickt)
        self.pos: list[Pt] = []
        self.edges: list[tuple[int, int, list[Pt]]] = []   # (u, v, coords u→v)
        self.adj: dict[int, list[int]] = defaultdict(list)  # Knoten → Kanten-Indizes
        self._index: dict = {}

    def node(self, p: Pt, tol: float) -> int:
        k = _snap_key(p, tol)
        # Nachbarzellen prüfen, damit Rundung an Zellgrenzen nicht trennt
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                n = self._index.get((k[0] + dx, k[1] + dy))
                if n is not None and dist(self.pos[n], p) <= tol:
                    return n
        n = len(self.pos)
        self.pos.append(p)
        self._index[k] = n
        return n

    def add(self, coords: list[Pt], tol: float):
        if len(coords) < 2:
            return
        u = self.node(coords[0], tol)
        v = self.node(coords[-1], tol)
        coords = [self.pos[u]] + list(coords[1:-1]) + [self.pos[v]]
        e = len(self.edges)
        self.edges.append((u, v, coords))
        self.adj[u].append(e)
        self.adj[v].append(e)

    def length(self, e: int) -> float:
        c = self.edges[e][2]
        return sum(dist(a, b) for a, b in zip(c, c[1:]))


def _components(g: _Graph) -> list[set[int]]:
    seen, comps = set(), []
    for n in range(len(g.pos)):
        if n in seen or not g.adj[n]:
            continue
        comp, stack = set(), [n]
        while stack:
            x = stack.pop()
            if x in comp:
                continue
            comp.add(x)
            for e in g.adj[x]:
                u, v, _ = g.edges[e]
                stack.append(v if u == x else u)
        seen |= comp
        comps.append(comp)
    return comps


def _dijkstra(g: _Graph, src: int, nodes: set[int]):
    d = {src: 0.0}
    prev: dict[int, tuple[int, int]] = {}
    pq = [(0.0, src)]
    while pq:
        du, u = heapq.heappop(pq)
        if du > d.get(u, math.inf):
            continue
        for e in g.adj[u]:
            a, b, _ = g.edges[e]
            v = b if a == u else a
            nd = du + g.length(e)
            if nd < d.get(v, math.inf):
                d[v] = nd
                prev[v] = (u, e)
                heapq.heappush(pq, (nd, v))
    return d, prev


def _euler(g: _Graph, edges: list[int], start: int) -> list[list[Pt]]:
    """Hierholzer über die (ggf. doppelten) Kanten; liefert die Züge (an Sprung-Kanten geteilt)."""
    inc: dict[int, list[int]] = defaultdict(list)
    for k, e in enumerate(edges):
        u, v, _ = g.edges[e]
        inc[u].append(k)
        inc[v].append(k)
    used = [False] * len(edges)
    stack = [(start, None)]
    path: list[tuple[int, int | None]] = []
    while stack:
        n, via = stack[-1]
        while inc[n] and used[inc[n][-1]]:
            inc[n].pop()
        if inc[n]:
            k = inc[n].pop()
            used[k] = True
            u, v, _ = g.edges[edges[k]]
            stack.append((v if u == n else u, k))
        else:
            path.append(stack.pop())
    path.reverse()
    tours: list[list[Pt]] = []
    pts: list[Pt] = [g.pos[path[0][0]]]
    for (a, _), (b, k) in zip(path, path[1:]):
        u, v, c = g.edges[edges[k]]
        if edges[k] in g.virtual:
            if len(pts) >= 2:
                tours.append(pts)
            pts = [g.pos[b]]
            continue
        seg = c if u == a else list(reversed(c))
        pts.extend(seg[1:])
    if len(pts) >= 2:
        tours.append(pts)
    return tours


def _tour_component(g: _Graph, comp: set[int], cur: Pt | None, hint: Pt | None,
                    redwork: bool = False) -> list[list[Pt]]:
    edges = sorted({e for n in comp for e in g.adj[n]})
    if redwork:
        # Jede Kante zweimal → alle Knoten gerade → ein geschlossener Zug ab dem Einstieg
        def near0(p):
            return min(comp, key=lambda n: dist(g.pos[n], p)) if p is not None else min(comp)
        return _euler(g, edges + edges, near0(cur))
    odd = [n for n in comp if len(g.adj[n]) % 2 == 1]
    # Start: ungerader Knoten nahe cur (dort darf der Zug offen beginnen), sonst nächster Knoten
    def near(p, cand):
        return min(cand, key=lambda n: dist(g.pos[n], p)) if p is not None else min(cand)
    start = near(cur, odd) if odd else near(cur, list(comp))
    end = None
    if len(odd) >= 2:
        rest = [n for n in odd if n != start]
        end = near(hint, rest) if hint is not None else max(rest, key=lambda n: dist(g.pos[n], g.pos[start]))
    # Übrige ungerade Knoten gierig paaren (kürzester Weg im Netz), Wege verdoppeln
    todo = [n for n in odd if n not in (start, end)]
    extra: list[int] = []
    unpaired: list[int] = []
    while todo:
        a = todo.pop()
        if not todo:
            unpaired.append(a)
            continue
        d, prev = _dijkstra(g, a, comp)
        b = min(todo, key=lambda n: d.get(n, math.inf))
        if d.get(b, math.inf) > DOUBLE_MAX_MM:
            unpaired.append(a)       # kein kurzer Doppelweg: hier endet/beginnt ein eigener Zug
            continue
        todo.remove(b)
        x = b
        while x != a and x in prev:
            px, e = prev[x]
            extra.append(e)
            x = px
    # Übrige ungerade Knoten mit Sprüngen paaren (scherenlang bevorzugt)
    from .lineart import gap_cost
    while len(unpaired) >= 2:
        a = unpaired.pop()
        b = min(unpaired, key=lambda n: gap_cost(dist(g.pos[a], g.pos[n])))
        unpaired.remove(b)
        e = len(g.edges)
        g.edges.append((a, b, [g.pos[a], g.pos[b]]))
        g.adj[a].append(e)
        g.adj[b].append(e)
        g.virtual.add(e)
        extra.append(e)
    return _euler(g, edges + extra, start)


def route_lines(lines: list[list[Pt]], start: Pt | None = None, end_hint: Pt | None = None,
                snap: float = SNAP_MM, step: float | None = None,
                redwork: bool = False) -> list[list[Pt]]:
    """Verbundene Linien als je einen Zug (Punktfolgen), Teilnetze in guter Reihenfolge.

    `step`: Stichlänge. Jede Linie wird vorab unterteilt, damit ein doppelt gestickter
    Abschnitt dieselben Einstichlöcher trifft (sauberer, schont den Stoff)."""
    from .geom import resample_path
    g = _Graph()
    for c in lines:
        c = [tuple(p) for p in c]
        if len(c) >= 2 and LineString(c).length > 1e-6:
            g.add(resample_path(c, step) if step else c, snap)
    comps = _components(g)
    out: list[list[Pt]] = []
    cur = start
    while comps:
        if cur is not None:
            # bündig oder scherenlang anschliessen; Kurzwege dazwischen meiden
            from .lineart import gap_cost
            comps.sort(key=lambda cp: gap_cost(min(dist(cur, g.pos[n]) for n in cp)))
        comp = comps.pop(0)
        hint = end_hint if not comps else None
        if comps and hint is None:
            # Ende Richtung nächstes Teilnetz
            nxt = min(comps, key=lambda cp: min(dist(g.pos[n], g.pos[m]) for n in cp for m in comp))
            hint = g.pos[min(nxt, key=lambda n: min(dist(g.pos[n], g.pos[m]) for m in comp))]
        for pts in _tour_component(g, comp, cur, hint, redwork):
            if len(pts) >= 2:
                out.append(pts)
                cur = pts[-1]
    return out
