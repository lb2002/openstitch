"""Analysiert Ink/Stitch-Stickschriften (von Hand digitalisiert): Parameter, Geometrie, Reihenfolge.
Aufruf: python analyze_fonts.py <fonts/src> <out.jsonl>"""
import sys, os, json, math, glob, re
import numpy as np
import svgelements as se
from shapely.geometry import LineString, Polygon, Point
from shapely.ops import unary_union

PX2MM = 25.4 / 96
INK = "{http://inkstitch.org/namespace}"
LBL = "{http://www.inkscape.org/namespaces/inkscape}label"

def num(v, d=None):
    try: return float(v)
    except Exception: return d

def subpaths(path):
    out = []
    for sp in path.as_subpaths():
        p = se.Path(sp)
        L = p.length(error=1e-3)
        if L <= 0: continue
        n = max(2, int(L / 0.3) + 1)
        pts = [p.point(t / (n - 1)) for t in range(n)]
        out.append([(q.x * PX2MM, q.y * PX2MM) for q in pts])
    return out

def rails_rungs(subs):
    lines = [LineString(s) for s in subs]
    if len(subs) <= 2: return subs[:2], subs[2:]
    cnt = [sum(lines[i].intersects(lines[j]) for j in range(len(lines)) if j != i) for i in range(len(lines))]
    if len(subs) == 3:
        rails = [i for i in range(3) if cnt[i] == 1]
    else:
        rails = [i for i in range(len(subs)) if cnt[i] > 2]
    if len(rails) != 2:
        rails = sorted(sorted(range(len(subs)), key=lambda i: -lines[i].length)[:2])
    return [subs[i] for i in rails], [subs[i] for i in range(len(subs)) if i not in rails]

def satin_info(subs):
    rails, rungs = rails_rungs(subs)
    if len(rails) != 2: return None
    a, b = LineString(rails[0]), LineString(rails[1])
    # Schienen gleich ausrichten
    if Point(rails[0][0]).distance(Point(rails[1][0])) > Point(rails[0][0]).distance(Point(rails[1][-1])):
        b = LineString(rails[1][::-1])
    n = 30
    ws = []
    for k in range(n + 1):
        pa = a.interpolate(k / n, normalized=True); pb = b.interpolate(k / n, normalized=True)
        ws.append(pa.distance(pb))
    ws = np.array(ws)
    start = ((a.coords[0][0] + b.coords[0][0]) / 2, (a.coords[0][1] + b.coords[0][1]) / 2)
    end = ((a.coords[-1][0] + b.coords[-1][0]) / 2, (a.coords[-1][1] + b.coords[-1][1]) / 2)
    try:
        poly = Polygon(list(a.coords) + list(b.coords)[::-1]).buffer(0)
    except Exception:
        poly = None
    return dict(w_med=float(np.median(ws)), w_min=float(ws[1:-1].min() if len(ws) > 2 else ws.min()),
                w_max=float(ws.max()), w_end0=float(ws[0]), w_end1=float(ws[-1]),
                length=float((a.length + b.length) / 2), rungs=len(rungs), start=start, end=end, poly=poly)

def classify(el):
    v = el.values
    if v.get(INK + "satin_column") in ("True", "true"): return "satin"
    fill = v.get("fill") or ""
    st = v.get("style", "")
    m = re.search(r"fill:([^;]+)", st)
    if m: fill = m.group(1)
    if fill and fill.lower() not in ("none", "transparent"): return "fill"
    return "run"

def analyze_font(fdir):
    meta = {}
    fj = os.path.join(fdir, "font.json")
    if os.path.exists(fj):
        try: meta = json.load(open(fj, encoding="utf-8"))
        except Exception: pass
    svgs = sorted(glob.glob(os.path.join(fdir, "*.svg"))) + sorted(glob.glob(os.path.join(fdir, "*", "*.svg")))
    svgs = [s for s in svgs if not s.endswith("preview.svg")]
    rows = []
    for svg in svgs[:1] if os.path.exists(os.path.join(fdir, "ltr.svg")) else svgs:
        if os.path.exists(os.path.join(fdir, "ltr.svg")): svg = os.path.join(fdir, "ltr.svg")
        try:
            import io
            txt = open(svg, encoding="utf-8").read().replace("display:none", "display:inline").replace('display="none"', '')
            doc = se.SVG.parse(io.StringIO(txt), reify=True, ppi=96)
        except Exception as e:
            rows.append(dict(font=os.path.basename(fdir), error=str(e))); continue
        glyph = None
        cur = None
        for el in doc.elements():
            if isinstance(el, se.Group):
                lab = el.values.get(LBL, "") or ""
                if lab.startswith("GlyphLayer-"):
                    glyph = lab[len("GlyphLayer-"):]
                    cur = dict(font=os.path.basename(fdir), glyph=glyph, objs=[], cmds=0); rows.append(cur)
                continue
            if cur is None: continue
            if isinstance(el, se.Use):
                href = el.values.get("{http://www.w3.org/1999/xlink}href", "") or el.values.get("xlink:href", "") or el.values.get("href", "")
                if "trim" in href or "stop" in href: cur["cmds"] += 1
                continue
            if not isinstance(el, se.Shape): continue
            if el.values.get("visibility") == "hidden": continue
            try: path = se.Path(el)
            except Exception: continue
            # Ink/Stitch-Kommandos (Verbinder-Pfade) überspringen
            if any(isinstance(k, str) and "connector-type" in k for k in el.values): continue
            subs = subpaths(path)
            if not subs: continue
            kind = classify(el)
            p = {k[len(INK):]: v for k, v in el.values.items() if isinstance(k, str) and k.startswith(INK)}
            o = dict(kind=kind, p=p)
            if kind == "satin":
                si = satin_info(subs)
                if not si: continue
                o.update(si)
            elif kind == "run":
                ls = [LineString(s) for s in subs if len(s) > 1]
                o["length"] = float(sum(l.length for l in ls))
                o["start"] = subs[0][0]; o["end"] = subs[-1][-1]; o["line"] = unary_union(ls)
            else:
                try:
                    polys = [Polygon(s).buffer(0) for s in subs if len(s) > 2]
                    poly = unary_union(polys)
                    o["area"] = float(poly.area); o["poly"] = poly
                    o["start"] = subs[0][0]; o["end"] = subs[0][0]
                except Exception: continue
            cur["objs"].append(o)
    return meta, rows

def glyph_stats(g):
    objs = g["objs"]
    res = dict(font=g["font"], glyph=g["glyph"], n=len(objs), cmds=g["cmds"],
               kinds="".join(o["kind"][0] for o in objs))
    gaps = []
    for a, b in zip(objs, objs[1:]):
        gaps.append(math.dist(a["end"], b["start"]) if "end" in a and "start" in b else None)
    res["gaps"] = gaps
    # versteckte Verbindungsläufe: Run, der zu >80 % unter späterem Satin/Fill liegt
    hidden = 0; runs = 0
    for i, o in enumerate(objs):
        if o["kind"] != "run" or o.get("line") is None or o["line"].length == 0: continue
        runs += 1
        later = [q["poly"] for q in objs[i + 1:] if q.get("poly") is not None and q["poly"].is_valid]
        if later:
            cov = o["line"].intersection(unary_union(later).buffer(0.2)).length / o["line"].length
            if cov > 0.8: hidden += 1
    res["runs"] = runs; res["hidden_runs"] = hidden
    # Satin-Überlappungen (Stossen): Überlapp-Fläche / kleinere Säule
    sat = [o for o in objs if o["kind"] == "satin" and o.get("poly") is not None and o["poly"].area > 0]
    ov = []
    for i in range(len(sat)):
        for j in range(i + 1, len(sat)):
            try:
                inter = sat[i]["poly"].intersection(sat[j]["poly"]).area
            except Exception:
                continue
            if inter > 0.01:
                ov.append(inter / min(sat[i]["poly"].area, sat[j]["poly"].area))
    res["overlaps"] = ov
    res["satins"] = [dict(w_med=o["w_med"], w_min=o["w_min"], w_max=o["w_max"], length=o["length"],
                          rungs=o["rungs"], p=o["p"]) for o in sat]
    res["run_objs"] = [dict(length=o["length"], p=o["p"]) for o in objs if o["kind"] == "run"]
    res["fills"] = [dict(area=o["area"], p=o["p"]) for o in objs if o["kind"] == "fill"]
    return res

if __name__ == "__main__":
    src, out = sys.argv[1], sys.argv[2]
    only = sys.argv[3:] or None
    with open(out, "w") as f:
        for fdir in sorted(glob.glob(os.path.join(src, "*"))):
            if not os.path.isdir(fdir): continue
            if only and os.path.basename(fdir) not in only: continue
            try:
                meta, rows = analyze_font(fdir)
            except Exception as e:
                print("FEHLER", fdir, e, file=sys.stderr); continue
            f.write(json.dumps(dict(font=os.path.basename(fdir), meta={k: meta.get(k) for k in
                    ("name", "font_license", "keywords", "size", "min_scale", "max_scale", "units_per_em", "leading")}, kind="font")) + "\n")
            for g in rows:
                if "error" in g:
                    f.write(json.dumps(dict(kind="error", **g)) + "\n"); continue
                f.write(json.dumps(dict(kind="glyph", **glyph_stats(g))) + "\n")
            print(os.path.basename(fdir), len(rows), file=sys.stderr)
