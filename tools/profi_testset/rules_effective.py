"""Regeln nach EFFEKTIVER Säulenbreite: Breite × typische Skalierung der Schrift (Mitte von min/max_scale)."""
import json, glob, math, sys
import numpy as np
fonts, rows = {}, []
for f in glob.glob(sys.argv[1] + "/*.jsonl"):
    for l in open(f):
        d = json.loads(l)
        if d["kind"] == "font": fonts[d["font"]] = d["meta"]
        elif d["kind"] == "glyph": rows.append(d)
def fv(p, k, d):
    try: return float(p.get(k, d))
    except Exception: return d
def b(p, k): return str(p.get(k, "False")).lower() == "true"
sat = []
for g in rows:
    m = fonts.get(g["font"], {})
    try: lo, hi = float(m.get("min_scale") or 1), float(m.get("max_scale") or 1)
    except Exception: lo = hi = 1
    sc = math.sqrt(max(lo, 0.05) * max(hi, 0.05))
    for s in g["satins"]:
        sat.append((s["w_med"] * sc, s, g["font"]))
print("| eff. Breite mm | Säulen | Schriften | Dichte p25/p50/p75 | Zug mm p50 | Mittellauf | Kantenlauf | Zickzack | keine |")
print("|---|---|---|---|---|---|---|---|---|")
bins = [0, 0.8, 1.2, 1.6, 2.0, 2.5, 3.0, 4.0, 5.0, 7.0, 99]
for lo, hi in zip(bins, bins[1:]):
    ss = [(w, s, f) for w, s, f in sat if lo <= w < hi]
    if len(ss) < 30: continue
    sp = [fv(s["p"], "zigzag_spacing_mm", 0.4) for _, s, _ in ss]
    pc = [fv(s["p"], "pull_compensation_mm", 0.0) for _, s, _ in ss]
    P = lambda k: 100 * np.mean([b(s["p"], k) for _, s, _ in ss])
    none = 100 * np.mean([not (b(s["p"], "center_walk_underlay") or b(s["p"], "contour_underlay") or b(s["p"], "zigzag_underlay")) for _, s, _ in ss])
    print("| %.1f–%.1f | %d | %d | %.2f / %.2f / %.2f | %.2f | %.0f%% | %.0f%% | %.0f%% | %.0f%% |" % (lo, hi, len(ss), len({f for *_, f in ss}),
          np.percentile(sp, 25), np.median(sp), np.percentile(sp, 75), np.median(pc), P("center_walk_underlay"), P("contour_underlay"), P("zigzag_underlay"), none))
