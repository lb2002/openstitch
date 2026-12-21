"""Testdateien v14 (Engine-Stand „Industriestandard“, 21.12.2026).

TREEMONT in Ink/Stitch-Marcellus (Form aus der Schrift, Dichte/Unterlage aus dem Profil),
EST. / 2021 als einfache Linie mit ~4 mm Stichen, Ahornblatt aus v11 mit neuer Füllung.
Aufruf: .venv/Scripts/python exports/industrie_v14/build_v14.py
"""
import os, sys
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))
from openstitch.io.project import load_project, save_project
from openstitch.io.formats import export_plan, verify_exported_file
from openstitch.text import TextObject
from openstitch.core.design import FillObject
from preview import save_preview

SRC = os.path.join(ROOT, "exports", "treemont_hoodie_100mm", "TREEMONT_100mm_v11_caesarus_hoodie.ostitch")
FONT = "inkstitch:marcelusSC_FI"


def build(width_mm: float, stabilizer: str, tag: str):
    d = load_project(SRC)
    white = d.objects[0].thread
    leaf = [o for o in d.objects if o.name.startswith("Maple Leaf")]
    # Massstab: v11 ist 100 mm breit
    k = width_mm / 100.0
    t = TextObject(white, text="TREEMONT", font=FONT, height=20.0)
    x0, y0, x1, y1 = t.world_geom().bounds
    t.height = 20.0 * width_mm / (x1 - x0)
    x0, y0, x1, y1 = t.world_geom().bounds
    t.transform = (1.0, 0.0, 0.0, 1.0, 0.0, -3.1 * k - y1)
    t.name = "TREEMONT (Ink/Stitch Marcellus)"
    est = TextObject(white, text="EST.", font=FONT, height=5.0 * k, mode="run")
    yr = TextObject(white, text="2021", font=FONT, height=5.0 * k, mode="run")
    est.transform = (1.0, 0.0, 0.0, 1.0, -14.5 * k, 10.0 * k)
    yr.transform = (1.0, 0.0, 0.0, 1.0, 21.7 * k, 10.0 * k)
    est.name, yr.name = "EST.", "2021"
    for o in leaf:
        o.transform = (k, 0.0, 0.0, k, 0.0, 0.0)
        if isinstance(o, FillObject):
            o.spacing = 0.40
    d.objects = [t, est, yr] + leaf
    d.stabilizer = stabilizer
    plan = d.build_plan()
    base = os.path.join(HERE, f"TREEMONT_{width_mm:.0f}mm_v14_{tag}")
    save_project(d, base + ".ostitch")
    export_plan(plan, base + ".exp")
    rep = verify_exported_file(base + ".exp", plan)
    save_preview(plan, base + "_vorschau.png", 14)
    bx = plan.bounds()
    print(f"{os.path.basename(base)}: {plan.stitch_count} Stiche, {plan.trim_count} Trims, "
          f"{len(plan.blocks)} Farben, {bx[2]-bx[0]:.1f} x {bx[3]-bx[1]:.1f} mm, ~{plan.estimated_minutes():.1f} min, "
          f"Prüfung: {rep.get('ok', rep)}")


if __name__ == "__main__":
    build(100.0, "none", "hoodie_ohne_vlies")
    build(134.0, "none", "hoodie_ohne_vlies")
    build(100.0, "tearaway", "mit_reissvlies")
    build(100.0, "cutaway", "hoodie_schneidvlies_498")
    build(134.0, "cutaway", "hoodie_schneidvlies_498")
