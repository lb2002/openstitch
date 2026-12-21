"""TREEMONT v11 mit lokaler Melco-Vorlage (flare_serif) rechnen. Nur lokal ausführen (lizenzierte .ofa)."""
import os, sys
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from PySide6.QtWidgets import QApplication
app = QApplication([])
from openstitch.io import project
from openstitch.io.formats import export_plan, verify_exported_file
from openstitch.render import render_image

out = os.path.join(ROOT, "exports", "treemont_hoodie_100mm")
tpl = sys.argv[1] if len(sys.argv) > 1 else "direkt:melco:flare_serif"
tag = tpl.split(":")[-1]
for v in ["hoodie", "tasche"]:
    d = project.load_project(os.path.join(out, f"TREEMONT_100mm_v10_{v}.ostitch"))
    for o in d.objects:
        if o.kind == "satin" and o.name.startswith("TREEMONT - "):
            o.glyph_template = tpl
            o.density_mode = "nach_breite"
            o.pull_comp = max(o.pull_comp, 0.3)
    d.settings.jump_no_trim = 8.0
    d.invalidate()
    p = d.build_plan()
    name = f"TREEMONT_100mm_v11_{tag}_{v}"
    project.save_project(d, os.path.join(out, name + ".ostitch"))
    export_plan(p, os.path.join(out, name + ".exp"))
    vv = verify_exported_file(os.path.join(out, name + ".exp"), p)
    print(name, "stiche", p.stitch_count, "schnitte", p.trim_count,
          "min", round(p.estimated_minutes(), 1), "maxstep", vv["max_step_mm"])
    render_image(p, px_per_mm=12, background=(222, 212, 190)).save(os.path.join(out, f"vorschau_{name}.png"))
