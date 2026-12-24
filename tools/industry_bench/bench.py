"""Industrie-Audit: strenge Messung der Stichqualität gegen Branchenregeln.

Der eingebaute virtuelle Probestick (`openstitch.analysis`) meldet nur grobe Fehler und gibt fast
jedem Testdesign 100 Punkte. Dieses Audit misst feiner, so wie ein Profi-Digitalisierer eine Datei
beurteilt:

  Kante nach Zug   Deckt der Faden nach dem simulierten Stoffzug die Form bis an den Rand?
                   (fehlende Zugkompensation → Buchstaben werden schmal, Lücken zur Kontur)
  Überstand        Faden ausserhalb der Form nach dem Zug (zu viel Kompensation, Fransen)
  Nadelnester      Einstiche im Umkreis von 0,4 mm (Löcher, Fadenbruch); Profi: höchstens ~8
  Lagen p99        Fadenlagen in 0,5-mm-Zellen ("komische Überlagerungen" an Kanten und Stössen)
  Kurzstiche       Anteil Stiche < 0,3 mm ohne Vernähstiche
  Sichtbare Wege   Stichlänge ausserhalb jeder gewollten Fläche (Verbindungsfäden)
  Unnötige Schnitte  Schnitte über die Zahl der getrennten Teile je Farbe hinaus
  Vernähen         Läufe vor Schnitt/Farbwechsel ohne Vernähstich
  Formate          Export-Rundlauf DST/EXP/PES/JEF/VP3

    python tools/industry_bench/bench.py <tag> [--only a,b] [--no-pull]

Ergebnis: tools/industry_bench/res/<tag>.json und eine Tabelle auf der Konsole.
"""
from __future__ import annotations

import json
import math
import os
import sys
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.environ.get("OS_REPO") or os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, REPO)
sys.path.insert(0, HERE)

import cv2  # noqa: E402
import numpy as np  # noqa: E402
from scipy.spatial import cKDTree  # noqa: E402
from shapely.ops import unary_union  # noqa: E402

from openstitch.analysis.pull import simulate_pull  # noqa: E402
from openstitch.analysis.stitches import Trace, layers_map  # noqa: E402
from openstitch.core.fabric import fabric_by_id  # noqa: E402
from openstitch.core.stitchplan import Cmd  # noqa: E402
from openstitch.engine.geom import polygons_of  # noqa: E402

PX = 10.0           # Pixel je mm
THREAD_W = 0.32     # wirksame Fadenbreite No. 40 (mm)
HOT_R = 0.40
EDGE_BAND = 0.6     # mm: Kantenstreifen innerhalb der Form
OVER_TOL = 0.25     # mm: so viel Überstand ist Fadenrundung, kein Fehler


def target_geom(design):
    """Fläche, die Faden bekommen soll: Füll-/Satinflächen; Läufe als 0.5-mm-Band."""
    polys, lines = [], []
    for o in design.objects:
        if not o.visible:
            continue
        fp = o.footprint() if hasattr(o, "footprint") else None
        if fp is not None and not fp.is_empty and polygons_of(fp):
            polys.append(fp)
            continue
        g = o.world_geom()
        if g is not None and not g.is_empty:
            lines.append(g.buffer(0.5))
    area = unary_union(polys) if polys else None
    band = unary_union(lines) if lines else None
    return area, band


def _mask_poly(geom, x0, y0, w, h):
    img = np.zeros((h, w), np.uint8)
    if geom is None or geom.is_empty:
        return img
    for p in polygons_of(geom):
        rings = [np.round((np.asarray(p.exterior.coords)[:, :2] - (x0, y0)) * PX * 16).astype(np.int32)]
        rings += [np.round((np.asarray(r.coords)[:, :2] - (x0, y0)) * PX * 16).astype(np.int32) for r in p.interiors]
        cv2.fillPoly(img, rings, 255, cv2.LINE_8, 4)
    return img


def _mask_seg(seg, x0, y0, w, h):
    img = np.zeros((h, w), np.uint8)
    t = max(1, int(round(THREAD_W * PX)))
    a = np.round((seg[:, :2] - (x0, y0)) * PX * 16).astype(np.int32)
    b = np.round((seg[:, 2:] - (x0, y0)) * PX * 16).astype(np.int32)
    for p, q in zip(a.tolist(), b.tolist()):
        cv2.line(img, p, q, 255, t, cv2.LINE_8, 4)
    return img


def _tie_mask(t: Trace) -> np.ndarray:
    """Stiche, die zu Vernähungen gehören (erste/letzte 4 Stiche je Lauf)."""
    m = np.zeros(len(t.x), bool)
    for r in t.runs():
        m[r[:5]] = True
        m[r[-5:]] = True
    return m


def audit(design, plan, pull: bool = True) -> dict:
    t = Trace.of(plan)
    out: dict = {"stitches": int(plan.stitch_count), "trims": int(plan.trim_count),
                 "colors": len(plan.blocks)}
    out["jumps"] = int(np.count_nonzero(t.cmd == Cmd.JUMP))
    seg, sblock = t.sewn_segments()
    if len(seg) == 0:
        return out
    length = np.hypot(seg[:, 2] - seg[:, 0], seg[:, 3] - seg[:, 1])
    # Index des Endstichs je Segment, um Vernähstiche auszuklammern
    idx = np.nonzero(t.cmd == Cmd.STITCH)[0]
    idx = idx[idx > 0]
    keep = np.isin(t.cmd[idx - 1], (Cmd.STITCH, Cmd.JUMP)) & (t.block[idx - 1] == t.block[idx])
    end_i = idx[keep]
    tie = _tie_mask(t)[end_i]
    body = ~tie & (length > 1e-6)
    out["short_pct"] = float(100.0 * np.mean(length[body] < 0.3)) if body.any() else 0.0
    out["long_pct"] = float(100.0 * np.mean(length > 7.0))
    out["thread_m"] = float(length.sum() / 1000.0)
    # Strichzeichnungen: doppelt gestickte Länge und unschneidbar kurze Sprünge
    if all((o.kind == "run" or (o.kind == "text" and getattr(o, "is_run", False)))
           and not getattr(o, "repeats", 0) and not getattr(o, "redwork", 0) for o in design.objects):
        # doppelt: Stellen, an denen der Faden ein zweites Mal (≥ 2 mm später) dieselbe Linie
        # abfährt (Abtastung alle 0.2 mm, ohne Vernähstiche)
        body_seg = seg[body]
        smp, arc, s0 = [], [], 0.0
        for a, b, c, d in body_seg:
            L = math.hypot(c - a, d - b)
            n = max(1, int(L / 0.2))
            for k in range(n):
                tt = (k + 0.5) / n
                smp.append((a + (c - a) * tt, b + (d - b) * tt))
                arc.append(s0 + L * tt)
            s0 += L
        smp, arc = np.array(smp), np.array(arc)
        tr = cKDTree(smp)
        dbl = 0
        for i, nb in enumerate(tr.query_ball_point(smp, 0.15)):
            if any(abs(arc[j] - arc[i]) > 2.0 for j in nb):
                dbl += 1
        out["double_mm"] = float(dbl * s0 / max(len(smp), 1))
        jx = t.x[t.cmd == Cmd.JUMP]
        short = 0
        st_i = np.nonzero(t.cmd == Cmd.JUMP)[0]
        for k in st_i:
            if k > 0 and t.cmd[k - 1] != Cmd.JUMP:
                e = k
                while e + 1 < len(t.cmd) and t.cmd[e + 1] == Cmd.JUMP:
                    e += 1
                dj = math.hypot(t.x[e] - t.x[k - 1], t.y[e] - t.y[k - 1])
                if 0.6 < dj < 3.0:
                    short += 1
        out["short_jumps"] = short

    # Nadelnester
    pen = np.column_stack((t.x[t.cmd == Cmd.STITCH], t.y[t.cmd == Cmd.STITCH]))
    tree = cKDTree(pen)
    cnt = tree.query_ball_point(pen, HOT_R, return_length=True)
    out["hot_max"] = int(cnt.max())
    out["hot_p999"] = float(np.percentile(cnt, 99.9))
    out["hot_over8"] = int(np.count_nonzero(cnt > 8))

    # Fadenlagen
    x0, y0 = seg[:, [0, 2]].min() - 3, seg[:, [1, 3]].min() - 3
    w = int(np.ceil((seg[:, [0, 2]].max() + 3 - x0) / 0.5)) + 1
    h = int(np.ceil((seg[:, [1, 3]].max() + 3 - y0) / 0.5)) + 1
    lay = layers_map(seg, x0, y0, w, h, 0.5, 0.27)
    cov = lay[lay > 0.3]
    out["layers_p99"] = float(np.percentile(cov, 99)) if len(cov) else 0.0
    out["layers_max"] = float(lay.max())

    # Kante / Überstand / sichtbare Wege
    area, band = target_geom(design)
    want = unary_union([g for g in (area, band) if g is not None])
    bx0, by0, bx1, by1 = want.bounds
    x0 = min(bx0, seg[:, [0, 2]].min()) - 2
    y0 = min(by0, seg[:, [1, 3]].min()) - 2
    W = int((max(bx1, seg[:, [0, 2]].max()) + 2 - x0) * PX) + 1
    H = int((max(by1, seg[:, [1, 3]].max()) + 2 - y0) * PX) + 1
    if W * H > 60_000_000:
        return out
    want_m = _mask_poly(want, x0, y0, W, H) > 0
    tol_m = _mask_poly(want.buffer(OVER_TOL), x0, y0, W, H) > 0
    variants = [("raw", seg)]
    if pull and area is not None:
        fab = fabric_by_id(getattr(design, "fabric", "woven"))
        pr = simulate_pull(t, fab)
        if pr is not None:
            px, py = t.x.copy(), t.y.copy()
            px[pr.idx] += pr.dx
            py[pr.idx] += pr.dy
            tp = Trace(px, py, t.cmd, t.block)
            pseg, _ = tp.sewn_segments()
            variants.append(("pull", pseg))
            out["pull_p95"] = float(pr.p95_shift)
    # sichtbare Wege: Segmente, deren Mittelpunkt (nach dem Stoffzug) ausserhalb jeder gewollten
    # Fläche liegt. Vor dem Zug liegen Kanten absichtlich um die Zugkompensation draussen.
    vseg = variants[-1][1]
    vlen = np.hypot(vseg[:, 2] - vseg[:, 0], vseg[:, 3] - vseg[:, 1])
    mid = ((vseg[:, :2] + vseg[:, 2:]) / 2 - (x0, y0)) * PX
    mi = np.clip(mid.astype(int), 0, [W - 1, H - 1])
    outside = ~tol_m[mi[:, 1], mi[:, 0]]
    out["visible_travel_mm"] = float(vlen[outside].sum())
    if area is not None:
        area_m = _mask_poly(area, x0, y0, W, H) > 0
        core = area.buffer(-EDGE_BAND)
        edge_m = area_m & ~(_mask_poly(core, x0, y0, W, H) > 0)
        inner = area.buffer(-0.35)
        inner_m = _mask_poly(inner, x0, y0, W, H) > 0
        perim = sum(p.length for p in [area.boundary]) or 1.0
        for name, sg in variants:
            th = _mask_seg(sg, x0, y0, W, H) > 0
            if inner_m.any():
                out[f"cover_{name}"] = float(np.count_nonzero(th & inner_m) / np.count_nonzero(inner_m))
            if edge_m.any():
                out[f"edge_{name}"] = float(np.count_nonzero(th & edge_m) / np.count_nonzero(edge_m))
            over_px = np.count_nonzero(th & ~tol_m)
            out[f"over_{name}_mm"] = float(over_px / (PX * PX) / perim)   # mittlerer Überstand (mm)

    # Unnötige Schnitte: Teile je Farbblock
    parts = 0
    for b in plan.blocks:
        geoms = []
        for o in design.objects:
            if o.id in b.object_ids and o.visible:
                fp = o.footprint() if hasattr(o, "footprint") else None
                g = fp if fp is not None and not fp.is_empty else o.world_geom()
                if g is not None and not g.is_empty:
                    geoms.append(g.buffer(1.0))
        parts += max(1, len(polygons_of(unary_union(geoms)))) if geoms else 1
    out["parts"] = parts
    out["excess_trims"] = max(0, out["trims"] - parts)

    # Vernähen vor Schnitt
    missing = 0
    for r in t.runs():
        x, y = t.x[r], t.y[r]
        if len(r) < 4:
            continue
        for xs, ys in ((x[:5], y[:5]), (x[::-1][:5], y[::-1][:5])):
            if max(np.ptp(xs), np.ptp(ys)) > 2.0 and np.hypot(xs[2:] - xs[0], ys[2:] - ys[0]).min() > 0.4:
                missing += 1
    out["lock_missing"] = missing
    return out


def score(m: dict) -> float:
    """Strenge Industrie-Punktzahl (100 = keine Abweichung von den Branchenregeln)."""
    s = 100.0
    c = m.get("edge_pull", m.get("edge_raw"))
    if c is not None:
        s -= max(0.0, 0.92 - c) * 150         # Kante nach Zug: 92 % gilt als sauber
    c = m.get("cover_pull", m.get("cover_raw"))
    if c is not None:
        s -= max(0.0, 0.96 - c) * 150
    o = m.get("over_pull_mm", m.get("over_raw_mm"))
    if o is not None:
        s -= max(0.0, o - 0.05) * 120
    s -= max(0, m.get("hot_max", 0) - 8) * 1.5
    s -= max(0.0, m.get("layers_p99", 0) - 3.5) * 8
    s -= max(0.0, m.get("short_pct", 0) - 0.5) * 3
    s -= max(0.0, m.get("long_pct", 0) - 0.5) * 3
    s -= min(20.0, m.get("visible_travel_mm", 0) * 0.5)
    s -= 3 * m.get("excess_trims", 0)
    s -= 2 * min(m.get("lock_missing", 0), 5)
    s -= min(15.0, 0.3 * m.get("double_mm", 0))   # Linien doppelt: dicker als der Rest
    s -= 2 * m.get("short_jumps", 0)              # Sprungfaden zu kurz für die Schere
    return round(max(0.0, s), 1)


def corpus():
    from openstitch.analysis import corpus as C
    import extra_designs
    d = dict(C.designs())
    d.update(extra_designs.designs())
    return d


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    tag = argv[0] if argv and not argv[0].startswith("--") else "aktuell"
    only = argv[argv.index("--only") + 1].split(",") if "--only" in argv else None
    pull = "--no-pull" not in argv
    from PySide6.QtCore import QCoreApplication
    app = QCoreApplication.instance() or QCoreApplication(sys.argv)  # noqa: F841
    res = {}
    for name, fac in corpus().items():
        if only and name not in only:
            continue
        t0 = time.time()
        try:
            d = fac()
            plan = d.build_plan()
            m = audit(d, plan, pull=pull)
        except Exception as e:  # noqa: BLE001
            m = {"error": repr(e)}
        m["secs"] = round(time.time() - t0, 1)
        m["score"] = score(m) if "error" not in m else 0.0
        res[name] = m
        print(f"{name:22} {m['score']:6.1f}  " + "  ".join(
            f"{k}={v:.3g}" if isinstance(v, float) else f"{k}={v}" for k, v in m.items()
            if k in ("edge_pull", "cover_pull", "over_pull_mm", "hot_max", "layers_p99", "short_pct",
                     "visible_travel_mm", "excess_trims", "lock_missing", "double_mm", "short_jumps",
                     "jumps", "error")), flush=True)
    os.makedirs(os.path.join(HERE, "res"), exist_ok=True)
    with open(os.path.join(HERE, "res", f"{tag}.json"), "w", encoding="utf-8") as f:
        json.dump(res, f, indent=1)
    sc = [m["score"] for m in res.values()]
    print(f"\nIndustrie-Score {tag}: Mittel {np.mean(sc):.1f}, Minimum {min(sc):.1f}, n={len(sc)}")


if __name__ == "__main__":
    main()
