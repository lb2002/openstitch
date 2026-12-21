"""Profi-Testsatz: misst die OpenStitch-Engine an von Hand digitalisierten Ink/Stitch-Schriften.

Für jeden Buchstaben bekommt die Engine nur den UMRISS (wie bei einem Logo) und muss selbst
Säulen, Richtung und Reihenfolge finden. Verglichen wird mit dem Aufbau des Profis:

  winkel_med   mittlere Abweichung der Satin-Stichrichtung von den Profi-Sprossen (Grad)
  winkel_p20   Anteil Satinstiche mit > 20° Abweichung (sieht unruhig/schief aus)
  deckung      Anteil der Buchstabenfläche, der von Faden bedeckt ist
  ueberstand   Fadenfläche ausserhalb des Umrisses (mm²) – fransige Kanten
  sichtbar_mm  Verbindungsfäden ausserhalb des Buchstabens (mm)
  schnitte / spruenge   im Buchstaben (Profi: 0)
  lagen_p95    Fadenlagen (95. Perzentil) – hart/kugelsicher ab ~4
  stiche       Stichzahl (Profi-Schätzung daneben)

Aufruf: python pro_benchmark.py <openstitch-repo> <ref.json> <höhe_mm> [Zeichen] [--template auto|off]
"""
import sys, os, json, math, time
import numpy as np
from shapely.geometry import LineString, Polygon, Point, box
from shapely.ops import unary_union
from shapely import affinity

REPO = sys.argv[1]
sys.path.insert(0, REPO)
from openstitch.core.design import Design, SatinObject, Settings
from openstitch.core.stitchplan import Thread, Cmd

THREAD_W = 0.35
CELL = 0.1


def col_poly(o):
    try:
        return Polygon(o["r0"] + o["r1"][::-1]).buffer(0)
    except Exception:
        return None


def pair_field(o, step=0.25):
    """Profi-Stichrichtung: Schienenpunkte paarweise (zwischen Sprossen nach Bogenlänge)."""
    a, b = LineString(o["r0"]), LineString(o["r1"])
    if Point(o["r0"][0]).distance(Point(o["r1"][0])) > Point(o["r0"][0]).distance(Point(o["r1"][-1])):
        b = LineString(o["r1"][::-1])
    # Sprossen teilen die Schienen in Abschnitte
    cuts_a, cuts_b = [0.0], [0.0]
    for r in o.get("rungs", []):
        rl = LineString(r)
        ia, ib = rl.intersection(a), rl.intersection(b)
        if ia.is_empty or ib.is_empty:
            continue
        pa = ia if ia.geom_type == "Point" else ia.centroid
        pb = ib if ib.geom_type == "Point" else ib.centroid
        cuts_a.append(a.project(pa)); cuts_b.append(b.project(pb))
    cuts_a.append(a.length); cuts_b.append(b.length)
    order = np.argsort(cuts_a)
    cuts_a = [cuts_a[i] for i in order]; cuts_b = [cuts_b[i] for i in order]
    mids, dirs = [], []
    for k in range(len(cuts_a) - 1):
        la, lb = cuts_a[k + 1] - cuts_a[k], cuts_b[k + 1] - cuts_b[k]
        n = max(2, int(max(la, abs(lb)) / step))
        for t in np.linspace(0, 1, n):
            pa = a.interpolate(cuts_a[k] + la * t); pb = b.interpolate(cuts_b[k] + lb * t)
            dx, dy = pb.x - pa.x, pb.y - pa.y
            if math.hypot(dx, dy) < 0.05:
                continue
            mids.append(((pa.x + pb.x) / 2, (pa.y + pb.y) / 2)); dirs.append(math.atan2(dy, dx))
    return mids, dirs


def transform_ref(objs, s, dx, dy):
    def T(pts):
        return [[x * s + dx, y * s + dy] for x, y in pts]
    out = []
    for o in objs:
        o2 = dict(o)
        for k in ("r0", "r1"):
            if k in o: o2[k] = T(o[k])
        if "rungs" in o: o2["rungs"] = [T(r) for r in o["rungs"]]
        if "lines" in o: o2["lines"] = [T(l) for l in o["lines"]]
        if "rings" in o: o2["rings"] = [T(r) for r in o["rings"]]
        out.append(o2)
    return out


def outline(objs):
    parts = []
    for o in objs:
        if o["kind"] == "satin":
            p = col_poly(o)
            if p is not None and not p.is_empty: parts.append(p)
        elif o["kind"] == "fill":
            for r in o["rings"]:
                if len(r) > 2: parts.append(Polygon(r).buffer(0))
    if not parts:
        return None
    u = unary_union(parts).buffer(0.02).buffer(-0.02)
    return u


def segments(plan):
    seg, prev = [], None
    trims = jumps = 0
    for b in plan.blocks:
        for s in b.stitches:
            if s.cmd == Cmd.STITCH:
                if prev is not None:
                    seg.append((prev[0], prev[1], s.x, s.y))
                prev = (s.x, s.y)
            elif s.cmd == Cmd.JUMP:
                if prev is not None and math.hypot(s.x - prev[0], s.y - prev[1]) > 0.05:
                    jumps += 1
                prev = None if prev is None else prev
                prev = (s.x, s.y)
                prev = None
            elif s.cmd == Cmd.TRIM:
                trims += 1; prev = None
    return np.array(seg) if seg else np.zeros((0, 4)), trims, jumps


def raster(geom, x0, y0, w, h):
    import cv2
    m = np.zeros((h, w), np.uint8)
    polys = [geom] if geom.geom_type == "Polygon" else list(geom.geoms)
    for p in polys:
        ext = np.array([[(x - x0) / CELL, (y - y0) / CELL] for x, y in p.exterior.coords], np.int32)
        cv2.fillPoly(m, [ext], 1)
        for i in p.interiors:
            hole = np.array([[(x - x0) / CELL, (y - y0) / CELL] for x, y in i.coords], np.int32)
            cv2.fillPoly(m, [hole], 0)
    return m.astype(bool)


def thread_layers(seg, x0, y0, w, h):
    out = np.zeros((h, w), float)
    if len(seg) == 0:
        return out
    dx, dy = seg[:, 2] - seg[:, 0], seg[:, 3] - seg[:, 1]
    L = np.hypot(dx, dy)
    n = np.maximum(np.ceil(L / (CELL * 0.5)).astype(int), 1)
    rep = np.repeat(np.arange(len(seg)), n)
    k = np.concatenate([(np.arange(m) + 0.5) / m for m in n])
    px = seg[rep, 0] + dx[rep] * k; py = seg[rep, 1] + dy[rep] * k
    ix = np.clip(((px - x0) / CELL).astype(int), 0, w - 1); iy = np.clip(((py - y0) / CELL).astype(int), 0, h - 1)
    np.add.at(out, (iy, ix), (L / n)[rep])
    out = out * THREAD_W / (CELL * CELL)
    # Faden hat Breite: auf Nachbarzellen verteilen
    import cv2
    return cv2.blur(out, (3, 3))


def bench_glyph(objs, template, spacing=0.4, ch=""):
    out = outline(objs)
    if out is None or out.is_empty:
        return None
    obj = SatinObject(thread=Thread((0, 0, 0)), geom=out, glyph_template=template,
                      glyph=ch if template != "off" else "")
    obj.underlay = True
    d = Design(objects=[obj])
    t0 = time.time()
    try:
        plan = d.build_plan()
    except Exception as e:
        return dict(error=repr(e)[:200])
    dt = time.time() - t0
    seg, trims, jumps = segments(plan)
    r = metrics_from_seg(seg, out, objs, trims, jumps, plan.stitch_count)
    # Restflächen: Teile, die die Engine nicht als Säule fassen konnte und mit Füllstich flickt
    try:
        from openstitch.engine.satin import satin_runs
        sr = satin_runs(out, 0.4, 0.15, 7.0, True, None, glyph=ch if template != "off" else "", glyph_template=template)
        r["rest_mm2"] = float(sr.leftover.area) if sr.leftover is not None else 0.0
        r["stuecke"] = len(sr.runs)
    except Exception:
        r["rest_mm2"] = None
    r["saeulen_profi"] = sum(1 for o in objs if o["kind"] == "satin"); r["sek"] = dt
    return r, plan


def _resample(pts, step):
    ls = LineString(pts)
    if ls.length == 0: return [tuple(pts[0])]
    n = max(1, int(math.ceil(ls.length / step)))
    return [ls.interpolate(ls.length * i / n).coords[0] for i in range(n + 1)]


def _pv(p, k, d):
    try: return float(p.get(k, d))
    except Exception: return d


def pro_stitches(objs):
    """Näherung der Profi-Stiche (wie Ink/Stitch sie aus den Säulen rechnet): Unterlage, Satin, Läufe.
    Liefert eine Liste von Polylinien in Stickreihenfolge."""
    out = []
    for o in objs:
        p = o.get("p", {})
        if o["kind"] == "satin":
            sp = _pv(p, "zigzag_spacing_mm", 0.4)
            pc = _pv(p, "pull_compensation_mm", 0.0)
            mids, dirs = pair_field(o, step=sp / 2)
            if not mids: continue
            pairs = []
            a, b = LineString(o["r0"]), LineString(o["r1"])
            m2, d2 = pair_field(o, step=sp / 2)
            # Punkte der Paare zurückrechnen: Mitte ± halbe Breite entlang Richtung
            for (mx, my), ang in zip(m2, d2):
                # Breite aus nächstem Schienenabstand
                pt = Point(mx, my)
                hw = (a.distance(pt) + b.distance(pt)) / 2 + pc / 2
                ux, uy = math.cos(ang), math.sin(ang)
                pairs.append(((mx - ux * hw, my - uy * hw), (mx + ux * hw, my + uy * hw)))
            seq = []
            centers = [((l[0] + r[0]) / 2, (l[1] + r[1]) / 2) for l, r in pairs]
            if p.get("center_walk_underlay") in ("True", "true"):
                seq += _resample(centers, 2.0) + _resample(centers[::-1], 2.0)
            if p.get("contour_underlay") in ("True", "true"):
                ins = 0.4
                L = [(c[0] + (l[0] - c[0]) * max(0, 1 - ins / max(math.dist(c, l), 1e-6)), c[1] + (l[1] - c[1]) * max(0, 1 - ins / max(math.dist(c, l), 1e-6))) for c, (l, r) in zip(centers, pairs)]
                R = [(c[0] + (r[0] - c[0]) * max(0, 1 - ins / max(math.dist(c, r), 1e-6)), c[1] + (r[1] - c[1]) * max(0, 1 - ins / max(math.dist(c, r), 1e-6))) for c, (l, r) in zip(centers, pairs)]
                seq += _resample(L, 2.0) + _resample(R[::-1], 2.0)
            if p.get("zigzag_underlay") in ("True", "true"):
                k = max(1, int(round(3.0 / (sp / 2))))
                zz = []
                for i, (l, r) in enumerate(pairs[::-1][::k]):
                    c = ((l[0] + r[0]) / 2, (l[1] + r[1]) / 2)
                    q = l if i % 2 == 0 else r
                    zz.append((c[0] + (q[0] - c[0]) * 0.8, c[1] + (q[1] - c[1]) * 0.8))
                seq += zz
                pairs_dir = pairs[::-1] if len(zz) else pairs
                # danach läuft der Satin wieder vorwärts
            for i, (l, r) in enumerate(pairs):
                seq.append(l if i % 2 == 0 else r)
            out.append(seq)
        elif o["kind"] == "run":
            step = _pv(p, "running_stitch_length_mm", 2.5)
            rep = int(_pv(p, "bean_stitch_repeats", 0) or 0)
            for ln in o["lines"]:
                pts = _resample(ln, step)
                if rep:
                    pts2 = [pts[0]]
                    for q0, q1 in zip(pts, pts[1:]):
                        for _ in range(rep):
                            pts2 += [q1, q0]
                        pts2.append(q1)
                    pts = pts2
                out.append(pts)
        else:
            sp = _pv(p, "row_spacing_mm", 0.25)
            from openstitch.engine.fill import fill_runs
            try:
                poly = unary_union([Polygon(r).buffer(0) for r in o["rings"] if len(r) > 2])
                ang = _pv(p, "angle", 0.0)
                out += [list(r) for r in fill_runs(poly, ang, sp, _pv(p, "max_stitch_length_mm", 3.0), "standard")]
            except Exception:
                pass
    return out


def metrics_from_seg(seg, out, objs, trims, jumps, stitch_count):
    x0, y0, x1, y1 = out.buffer(2).bounds
    w, h = int((x1 - x0) / CELL) + 1, int((y1 - y0) / CELL) + 1
    mask = raster(out, x0, y0, w, h)
    lay = thread_layers(seg, x0, y0, w, h)
    covered = lay > 0.6
    deckung = float((covered & mask).sum() / max(mask.sum(), 1))
    ueber = float((covered & ~raster(out.buffer(0.25), x0, y0, w, h)).sum() * CELL * CELL)
    from shapely.prepared import prep
    pb = prep(out.buffer(0.3))
    vis = 0.0
    for a0, b0, a1, b1 in seg:
        L = math.hypot(a1 - a0, b1 - b0)
        if L >= 0.3 and not pb.contains(Point((a0 + a1) / 2, (b0 + b1) / 2)):
            vis += L
    mids, dirs = [], []
    for o in objs:
        if o["kind"] == "satin":
            m, dd = pair_field(o); mids += m; dirs += dd
    wm = wp20 = None
    if mids and len(seg):
        from scipy.spatial import cKDTree
        tree = cKDTree(np.array(mids)); dirs = np.array(dirs)
        L = np.hypot(seg[:, 2] - seg[:, 0], seg[:, 3] - seg[:, 1])
        s2 = seg[(L > 0.9) & (L < 9)]
        if len(s2):
            mid = np.c_[(s2[:, 0] + s2[:, 2]) / 2, (s2[:, 1] + s2[:, 3]) / 2]
            dist, idx = tree.query(mid)
            ang = np.arctan2(s2[:, 3] - s2[:, 1], s2[:, 2] - s2[:, 0])
            diff = np.degrees(np.abs((ang - dirs[idx] + np.pi / 2) % np.pi - np.pi / 2))[dist < 1.0]
            if len(diff):
                wm = float(np.median(diff)); wp20 = float((diff > 20).mean())
    inside = lay[mask]
    return dict(winkel_med=wm, winkel_p20=wp20, deckung=deckung, ueberstand=ueber, sichtbar_mm=vis,
                schnitte=trims, spruenge=jumps, lagen_p95=float(np.percentile(inside, 95)) if inside.size else 0,
                stiche=int(stitch_count))


def pro_metrics(objs):
    out = outline(objs)
    runs = pro_stitches(objs)
    # innerhalb eines Objekts gestickt; Wechsel > 3 mm = Sprung (wie Ink/Stitch min_jump_stitch_length)
    segl, jumps, n = [], 0, 0
    prev = None
    for r in runs:
        if prev is not None and r and math.dist(prev, r[0]) > 3.0:
            jumps += 1; prev = None
        for q in r:
            if prev is not None:
                segl.append((prev[0], prev[1], q[0], q[1]))
            prev = q; n += 1
    seg = np.array(segl) if segl else np.zeros((0, 4))
    return metrics_from_seg(seg, out, objs, 0, jumps, n), runs


def _load_ref(path):
    import gzip
    op = gzip.open if path.endswith(".gz") else open
    with op(path, "rt", encoding="utf-8") as f:
        return json.load(f)


def main():
    ref = _load_ref(sys.argv[2])
    H = float(sys.argv[3])
    chars = sys.argv[4] if len(sys.argv) > 4 and not sys.argv[4].startswith("--") else "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
    template = "off"
    if "--template" in sys.argv:
        template = sys.argv[sys.argv.index("--template") + 1]
    g = ref["glyphs"]
    href = g.get("H") or g.get("I")
    ys = [y for o in href if o["kind"] == "satin" for x, y in o["r0"] + o["r1"]]
    s = H / (max(ys) - min(ys))
    res = {}
    for ch in chars:
        if ch not in g:
            continue
        objs = g[ch]
        pts = [p for o in objs for k in ("r0", "r1") if k in o for p in o[k]] + \
              [p for o in objs for r in o.get("rings", []) for p in r]
        if not pts:
            continue
        mx = min(p[0] for p in pts); my = min(p[1] for p in pts)
        objs = transform_ref(objs, s, -mx * s, -my * s)
        rr = bench_glyph(objs, template, ch=ch)
        if rr is None: continue
        r, plan = rr if isinstance(rr, tuple) else (rr, None)
        pm, _ = pro_metrics(objs)
        r = {"engine": r, "profi": pm}
        res[ch] = r
        f = lambda d: {k: (round(v, 2) if isinstance(v, float) else v) for k, v in d.items() if k in ("winkel_med", "winkel_p20", "deckung", "ueberstand", "sichtbar_mm", "schnitte", "lagen_p95", "stiche")}
        print(ch, "E", json.dumps(f(r["engine"])) if "error" not in r["engine"] else r["engine"], "\n  P", json.dumps(f(r["profi"])), flush=True)
    json.dump(dict(font=ref["font"], height=H, template=template, glyphs=res), sys.stdout if False else open(
        os.environ.get("OUT", "/tmp/bench.json"), "w"), indent=1)


if __name__ == "__main__":
    main()
