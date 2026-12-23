"""Foto → Umriss-Stickerei (Linienzeichnung als Steppstich oder Bohnenstich).

Für Motive wie ein Porträt, ein Tier oder ein Gebäude als feine Linienzeichnung auf einem
Pullover. Ablauf:

1. Bild glätten, ohne Kanten zu verwischen (bilateraler Filter), Kontrast ausgleichen (CLAHE).
2. Linien finden: XDoG („eXtended Difference of Gaussians“, Winnemöller 2012) liefert
   zeichnungsähnliche Striche; Canny-Kanten (Schwellen automatisch aus dem Median) ergänzen
   harte Umrisse. Ein optionaler Vordergrund-Schnitt (GrabCut) entfernt Hintergrund-Gekrakel.
3. Aufräumen: kleine Flecken weg, Lücken schliessen, auf 1 Pixel ausdünnen, Sporne kappen.
4. Skelett in Linienzüge zerlegen (Knoten = Enden und Kreuzungen), vereinfachen
   (Douglas-Peucker) und leicht glätten, sehr kurze Striche verwerfen.
5. Linien als Netz absticken (engine.routing): verbundene Linien in einem Zug, Verbindungen
   doppelt gestickt statt Sprung + Schnitt.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import cv2
import numpy as np
from shapely.geometry import LineString, MultiLineString
from skimage.morphology import skeletonize

from ..core.design import Design, RunObject
from ..core.stitchplan import Thread
from ..engine.geom import Pt, dist

_N8 = [(-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1)]


@dataclass
class OutlineParams:
    width_mm: float = 90.0        # Breite des fertigen Motivs
    detail: float = 0.5           # 0 = nur Hauptumrisse … 1 = viele Details
    min_stroke_mm: float = 3.0    # kürzere Striche weglassen (Krümel, Haare, Textur)
    simplify_mm: float = 0.25     # Douglas-Peucker-Toleranz
    bridge_mm: float = 2.5        # Lücken bis zu dieser Länge schliessen (Strich läuft weiter)
    stitch_len: float = 2.0       # Steppstich-Länge
    bean: int = 1                 # 0 = einfach, 1 = Bohnenstich (kräftiger), 2 = Redwork (jede Linie 2×)
    mode: str = "auto"            # "photo" | "drawing" (fertige Strichzeichnung) | "auto"
    subject_only: bool = False    # Vordergrund freistellen (GrabCut), Hintergrund ignorieren
    color: tuple = (20, 20, 20)
    caption: str = ""             # Text darunter, z. B. Datum und Spruch (mehrere Zeilen mit \n)
    caption_height_mm: float = 5.0
    caption_font: str | None = None


def _xdog(gray: np.ndarray, sigma: float, k: float = 1.6, p: float = 20.0,
          eps: float = -0.02, phi: float = 10.0) -> np.ndarray:
    g = gray.astype(np.float32) / 255.0
    a = cv2.GaussianBlur(g, (0, 0), sigma)
    b = cv2.GaussianBlur(g, (0, 0), sigma * k)
    d = (1 + p) * a - p * b
    out = np.where(d >= eps, 1.0, 1.0 + np.tanh(phi * (d - eps)))
    return out  # 1 = hell, < 1 = Linie


def _subject_mask(bgr: np.ndarray) -> np.ndarray:
    h, w = bgr.shape[:2]
    mask = np.zeros((h, w), np.uint8)
    rect = (int(w * 0.05), int(h * 0.05), int(w * 0.9), int(h * 0.9))
    bg, fg = np.zeros((1, 65), np.float64), np.zeros((1, 65), np.float64)
    try:
        cv2.grabCut(bgr, mask, rect, bg, fg, 4, cv2.GC_INIT_WITH_RECT)
    except cv2.error:
        return np.ones((h, w), bool)
    m = (mask == cv2.GC_FGD) | (mask == cv2.GC_PR_FGD)
    m = cv2.dilate(m.astype(np.uint8), np.ones((9, 9), np.uint8)) > 0
    return m


def _is_drawing(gray: np.ndarray) -> bool:
    """Erkennt eine Strichzeichnung: fast nur Weiss/Papier plus wenig dunkle Linien."""
    light = (gray > 200).mean()
    dark = (gray < 90).mean()
    return light > 0.75 and dark < 0.2 and light + dark > 0.9


def line_mask(rgba: np.ndarray, p: OutlineParams) -> np.ndarray:
    """Binäre Linienmaske (True = Linie) in Arbeitsauflösung."""
    rgb = rgba[..., :3]
    h, w = rgb.shape[:2]
    scale = 700.0 / max(h, w)
    if scale < 1.0:
        rgb = cv2.resize(rgb, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)
    bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    raw0 = gray
    gray = cv2.bilateralFilter(gray, 9, 40, 7)
    gray = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(gray)
    det = float(np.clip(p.detail, 0.0, 1.0))
    if _is_drawing(raw0) if p.mode == "auto" else p.mode == "drawing":
        # Fertige Strichzeichnung (Skizze, Tablet-Zeichnung, Ausmalbild): dunkle Linien direkt
        # übernehmen, die Mittellinie wird später gestickt.
        raw = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
        t, _ = cv2.threshold(raw, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        m = raw < float(np.clip(t, 80, 200)) + 0.5
        n, lab, stats, _ = cv2.connectedComponentsWithStats(m.astype(np.uint8), 8)
        keep = np.zeros(n, bool)
        keep[1:] = stats[1:, cv2.CC_STAT_AREA] >= 6
        return keep[lab]
    sigma = 2.2 - 1.4 * det                      # wenig Detail → grobe Striche
    xd = _xdog(gray, sigma)
    lines = xd < (0.55 + 0.25 * det)
    med = float(np.median(gray))
    lo, hi = int(max(0, (1.0 - 0.33) * med)), int(min(255, (1.0 + 0.33) * med))
    blur = cv2.GaussianBlur(gray, (0, 0), 2.6 - 1.6 * det)
    canny = cv2.Canny(blur, lo, hi) > 0
    m = lines | canny
    if rgba.shape[2] == 4 and (rgba[..., 3] < 250).any():
        a = rgba[..., 3]
        if scale < 1.0:
            a = cv2.resize(a, (m.shape[1], m.shape[0]), interpolation=cv2.INTER_AREA)
        m &= a > 128
        # Umriss eines freigestellten Motivs immer mitnehmen
        edge = cv2.morphologyEx((a > 128).astype(np.uint8), cv2.MORPH_GRADIENT, np.ones((3, 3), np.uint8)) > 0
        m |= edge
    if p.subject_only:
        m &= _subject_mask(bgr)
    m = cv2.morphologyEx(m.astype(np.uint8), cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8)) > 0
    # kleine Krümel entfernen
    n, lab, stats, _ = cv2.connectedComponentsWithStats(m.astype(np.uint8), 8)
    min_px = max(12, int(30 * (1.2 - det)))
    keep = np.zeros(n, bool)
    keep[1:] = stats[1:, cv2.CC_STAT_AREA] >= min_px
    return keep[lab]


def _neighbors(sk, r, c):
    h, w = sk.shape
    for dr, dc in _N8:
        rr, cc = r + dr, c + dc
        if 0 <= rr < h and 0 <= cc < w and sk[rr, cc]:
            yield rr, cc


def trace_skeleton(sk: np.ndarray) -> list[list[tuple[int, int]]]:
    """Zerlegt ein 1-Pixel-Skelett in Linienzüge zwischen Knoten (Ende/Kreuzung)."""
    deg = {}
    pts = np.argwhere(sk)
    for r, c in pts:
        deg[(r, c)] = sum(1 for _ in _neighbors(sk, r, c))
    nodes = {p for p, d in deg.items() if d != 2}
    visited_edges = set()
    paths = []

    def walk(a, b):
        path = [a, b]
        prev, cur = a, b
        while cur not in nodes:
            nxt = [q for q in _neighbors(sk, *cur) if q != prev and q not in path[-3:]]
            if not nxt:
                break
            prev, cur = cur, nxt[0]
            path.append(cur)
            if len(path) > 100000:
                break
        return path

    for n in nodes:
        for nb in _neighbors(sk, *n):
            key = (n, nb) if n <= nb else (nb, n)
            if key in visited_edges:
                continue
            path = walk(n, nb)
            visited_edges.add(key)
            if len(path) >= 2:
                e = (path[-1], path[-2]) if path[-1] <= path[-2] else (path[-2], path[-1])
                visited_edges.add(e)
                paths.append(path)
    # reine Ringe (keine Knoten)
    seen = {p for path in paths for p in path}
    for r, c in pts:
        p = (r, c)
        if p in seen or deg[p] != 2:
            continue
        ring = [p]
        prev, cur = None, p
        while True:
            nxt = [q for q in _neighbors(sk, *cur) if q != prev and q not in ring[-2:]]
            if not nxt:
                break
            prev, cur = cur, nxt[0]
            if cur == p:
                ring.append(p)
                break
            if cur in seen or cur in ring:
                break
            ring.append(cur)
        seen.update(ring)
        if len(ring) >= 4:
            paths.append(ring)
    return paths


def bridge_gaps(sk: np.ndarray, max_px: float, max_angle_deg: float = 50.0) -> np.ndarray:
    """Schliesst Lücken zwischen Strichen: Ein Linienende wird mit dem nächsten Skelettpunkt
    eines *anderen* Strichs verbunden, wenn dieser höchstens ``max_px`` entfernt ist und ungefähr
    in Verlängerung des Strichs liegt (Gestaltgesetz der guten Fortsetzung). So werden aus
    abgerissenen Kantenstücken durchgehende Linien – weniger Einzelstücke, weniger Sprünge."""
    sk = sk.copy()
    n, lab = cv2.connectedComponents(sk.astype(np.uint8), connectivity=8)
    if n <= 2:
        return sk
    h, w = sk.shape
    pts = np.argwhere(sk)
    ends = []
    for r, c in pts:
        if sum(1 for _ in _neighbors(sk, r, c)) == 1:
            ends.append((r, c))
    if not ends:
        return sk
    cos_max = math.cos(math.radians(max_angle_deg))
    R = int(math.ceil(max_px))
    joined = 0
    for r, c in ends:
        # Richtung: vom Punkt ~6 px zurück entlang des Strichs
        prev, cur, k = None, (r, c), 0
        while k < 6:
            nx = [q for q in _neighbors(sk, *cur) if q != prev]
            if len(nx) != 1:
                break
            prev, cur = cur, nx[0]
            k += 1
        if k < 2:
            continue
        dr, dc = r - cur[0], c - cur[1]
        nrm = math.hypot(dr, dc)
        dr, dc = dr / nrm, dc / nrm
        r0, r1, c0, c1 = max(0, r - R), min(h, r + R + 1), max(0, c - R), min(w, c + R + 1)
        win = np.argwhere(sk[r0:r1, c0:c1])
        my = lab[r, c]
        best, best_s = None, math.inf
        for rr, cc in win:
            rr += r0
            cc += c0
            if lab[rr, cc] == my or lab[rr, cc] == 0:
                continue
            vr, vc = rr - r, cc - c
            d = math.hypot(vr, vc)
            if d > max_px or d < 1:
                continue
            cs = (vr * dr + vc * dc) / d
            if cs < cos_max:
                continue
            s = d * (2.0 - cs)
            if s < best_s:
                best, best_s = (rr, cc), s
        if best is not None:
            line = np.zeros((h, w), np.uint8)
            cv2.line(line, (c, r), (best[1], best[0]), 1, 1)
            sk |= line > 0
            # Komponenten zusammenführen, damit nicht beide Enden aufeinander zielen
            lab[lab == lab[best]] = my
            joined += 1
    return skeletonize(sk) if joined else sk


def _smooth(pts: list[Pt], it: int = 1) -> list[Pt]:
    for _ in range(it):
        if len(pts) < 3:
            return pts
        out = [pts[0]]
        for a, b in zip(pts, pts[1:]):
            out.append((0.75 * a[0] + 0.25 * b[0], 0.75 * a[1] + 0.25 * b[1]))
            out.append((0.25 * a[0] + 0.75 * b[0], 0.25 * a[1] + 0.75 * b[1]))
        out.append(pts[-1])
        pts = out
    return pts


def outline_lines(rgba: np.ndarray, p: OutlineParams) -> list[list[Pt]]:
    """Linienzüge in mm (Mitte des Motivs = 0/0)."""
    m = line_mask(rgba, p)
    sk = skeletonize(m)
    h, w = sk.shape
    mm_per_px = p.width_mm / w
    if p.bridge_mm > 0:
        sk = bridge_gaps(sk, p.bridge_mm / mm_per_px)
    paths = trace_skeleton(sk)
    out = []
    for path in paths:
        pts = [((c - w / 2) * mm_per_px, (r - h / 2) * mm_per_px) for r, c in path]
        ls = LineString(pts)
        if ls.length < p.min_stroke_mm * 0.35:
            continue
        ls = ls.simplify(p.simplify_mm, preserve_topology=False)
        pts = _smooth(list(ls.coords), 1)
        out.append(pts)
    # sehr kurze freie Striche (nicht mit anderen verbunden) weglassen
    ends = {}
    for i, l in enumerate(out):
        for q in (l[0], l[-1]):
            ends.setdefault((round(q[0], 1), round(q[1], 1)), []).append(i)

    def connected(i):
        l = out[i]
        return any(len(ends.get((round(q[0], 1), round(q[1], 1)), [])) > 1 for q in (l[0], l[-1]))
    keep = []
    for i, l in enumerate(out):
        L = LineString(l).length
        if L >= p.min_stroke_mm or (connected(i) and L >= 0.6):
            keep.append(l)
    # „Zielbreite“ = Breite des gestickten Motivs (nicht des Bildes mit Rand)
    if keep:
        xs = [x for l in keep for x, _ in l]
        ys = [y for l in keep for _, y in l]
        w = max(xs) - min(xs)
        if w > 1e-6:
            k = p.width_mm / w
            cx, cy = (max(xs) + min(xs)) / 2, (max(ys) + min(ys)) / 2
            keep = [[((x - cx) * k, (y - cy) * k) for x, y in l] for l in keep]
    return keep


def outline_design(rgba: np.ndarray, p: OutlineParams | None = None) -> Design:
    """Fertiges Design: ein Bohnenstich-/Steppstich-Objekt mit allen Linien."""
    p = p or OutlineParams()
    lines = outline_lines(rgba, p)
    obj = RunObject(Thread(tuple(p.color), "Umriss"), geom=MultiLineString(lines) if lines else None,
                    stitch_len=p.stitch_len, repeats=1 if p.bean == 1 else 0,
                    redwork=1 if p.bean == 2 else 0)
    obj.name = "Umriss"
    objs = [obj] if lines else []
    if p.caption.strip():
        objs.extend(_caption_objects(p, obj.bounds() if lines else None))
    return Design(objects=objs)


def _caption_objects(p: OutlineParams, motif_bounds):
    """Datum/Spruch unter dem Motiv: als Steppschrift (Bohnenstich) in derselben Farbe,
    zentriert, Zeile für Zeile. Kleine Schrift als Satin würde auf dem Pulli den Stoff
    zerstechen (siehe TREEMONT „EST. 2021“), als Steppschrift bleibt sie fein und weich."""
    from ..text import TextObject, default_font
    out = []
    font = p.caption_font or default_font()
    h = p.caption_height_mm
    y = (motif_bounds[3] if motif_bounds else 0.0) + max(3.0, 0.8 * h)
    cx = (motif_bounds[0] + motif_bounds[2]) / 2 if motif_bounds else 0.0
    for line in [l.strip() for l in p.caption.splitlines() if l.strip()]:
        t = TextObject(Thread(tuple(p.color), "Umriss"), text=line, font=font, height=h, mode="run")
        t.run_repeats = 1 if p.bean == 1 else 0
        t.name = f"Text: {line}"
        b = t.bounds()
        t.transform = (1, 0, 0, 1, cx - (b[0] + b[2]) / 2, y - b[1])
        out.append(t)
        y += h * 1.45
    return out
