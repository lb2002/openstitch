"""Zieht aus einer Ink/Stitch-Schrift die Profi-Referenz je Buchstabe (mm, Y nach unten):
Satinsäulen (Schienen + Sprossen), Läufe, Füllungen, Reihenfolge, Umriss.
Aufruf: python pro_reference.py <font-dir> <out.json> [Zeichen]"""
import sys, os, io, json
import svgelements as se
from shapely.geometry import LineString, Polygon, mapping
from shapely.ops import unary_union
sys.path.insert(0, os.path.dirname(__file__))
from analyze_fonts import subpaths, rails_rungs, classify, INK, LBL

CHARS = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789&?!"

def r2(pts):
    return [[round(x, 3), round(y, 3)] for x, y in pts]

def extract(fdir, chars=CHARS):
    svg = os.path.join(fdir, "ltr.svg")
    txt = open(svg, encoding="utf-8").read().replace("display:none", "display:inline")
    doc = se.SVG.parse(io.StringIO(txt), reify=True, ppi=96)
    glyphs, cur = {}, None
    for el in doc.elements():
        if isinstance(el, se.Group):
            lab = el.values.get(LBL, "") or ""
            if lab.startswith("GlyphLayer-"):
                g = lab[len("GlyphLayer-"):]
                cur = glyphs.setdefault(g, []) if g in chars else None
            continue
        if cur is None or not isinstance(el, se.Shape):
            continue
        if any(isinstance(k, str) and "connector-type" in k for k in el.values):
            continue
        try:
            subs = subpaths(se.Path(el))
        except Exception:
            continue
        if not subs:
            continue
        kind = classify(el)
        p = {k[len(INK):]: v for k, v in el.values.items() if isinstance(k, str) and k.startswith(INK)}
        if kind == "satin":
            rails, rungs = rails_rungs(subs)
            if len(rails) != 2:
                continue
            cur.append(dict(kind="satin", r0=r2(rails[0]), r1=r2(rails[1]), rungs=[r2(r) for r in rungs], p=p))
        elif kind == "run":
            cur.append(dict(kind="run", lines=[r2(s) for s in subs], p=p))
        else:
            cur.append(dict(kind="fill", rings=[r2(s) for s in subs], p=p))
    return {g: objs for g, objs in glyphs.items() if objs}

if __name__ == "__main__":
    fdir, out = sys.argv[1], sys.argv[2]
    chars = sys.argv[3] if len(sys.argv) > 3 else CHARS
    meta = json.load(open(os.path.join(fdir, "font.json"), encoding="utf-8"))
    data = dict(font=os.path.basename(fdir.rstrip("/")), license=meta.get("font_license"),
                size=meta.get("size"), glyphs=extract(fdir, chars))
    json.dump(data, open(out, "w"), separators=(",", ":"))
    print(out, len(data["glyphs"]))
