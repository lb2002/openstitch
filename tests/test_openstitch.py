"""Automatisierte Tests für OpenStitch."""
from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
import cv2
import numpy as np
from PySide6.QtWidgets import QApplication
from shapely.geometry import LineString, MultiLineString, Point, box

from openstitch.auto.digitize import AutoParams, auto_digitize
from openstitch.core.design import Design, FillObject, RunObject, SatinObject
from openstitch.core.stitchplan import Thread
from openstitch.analysis import simulate_stitchout
from openstitch.io.exp import exp_bytes
from openstitch.io.fat12 import IMAGE_SIZE, Fat12Image
from openstitch.io.formats import export_plan, import_file, verify_exported_file
from openstitch.io.project import export_worksheet_pdf, load_project, save_project
from openstitch.text import TextObject
from openstitch.ui.main_window import MainWindow
from openstitch.core.machines import MACHINE_PROFILES
from openstitch.engine.pro_tools import create_applique_objects, import_svg
from openstitch.auto.photostitch import PhotoStitchParams, generate_photostitch

_app = QApplication.instance() or QApplication(sys.argv)


def test_engine_and_formats(tmp_path):
    d = Design(name="TestDesign")
    d.objects.append(FillObject(Thread((200, 20, 20), "Rot"), geom=Point(0, 0).buffer(18), angle=30))
    d.objects.append(SatinObject(Thread((20, 40, 200), "Blau"), geom=LineString([(-15, 0), (15, 0)]).buffer(2.2)))
    d.objects.append(RunObject(Thread((20, 20, 20), "Schwarz"), geom=box(-20, -20, 20, 20).exterior, repeats=1))
    d.objects.append(TextObject(Thread((240, 200, 20), "Gold"), text="AB", height=12.0))

    plan = d.build_plan()
    assert plan.stitch_count > 500
    assert len(plan.blocks) == 4

    # Projekt speichern & laden
    proj_file = str(tmp_path / "test.ostitch")
    save_project(d, proj_file)
    d2 = load_project(proj_file)
    assert len(d2.objects) == 4

    # Melco EXP & Tajima DST exportieren + wieder importieren
    exp_file = str(tmp_path / "TEST.EXP")
    dst_file = str(tmp_path / "TEST.DST")
    export_plan(plan, exp_file, trim_mode="both")
    export_plan(plan, dst_file)
    d_imp = import_file(exp_file)
    assert len(d_imp.objects) >= 1

    # PDF-Produktionsblatt
    pdf_file = str(tmp_path / "sheet.pdf")
    export_worksheet_pdf(d, plan, pdf_file)
    assert os.path.getsize(pdf_file) > 1000


def test_fat12_floppy_image():
    img = Fat12Image()
    raw = b"\x10\x10\x80\x80\x07\x00" * 50
    saved_name = img.add_file("mein_logo.exp", raw)
    assert saved_name == "MEIN_LOG.EXP"
    assert len(img.to_bytes()) == IMAGE_SIZE
    img2 = Fat12Image(img.to_bytes())
    assert img2.read_file("MEIN_LOG.EXP") == raw
    assert img2.delete_file("MEIN_LOG.EXP") is True
    assert img2.list_files() == []


def test_auto_digitizer_and_gui():
    rgba = np.full((240, 320, 4), 255, dtype=np.uint8)
    cv2.circle(rgba, (160, 120), 85, (210, 40, 40, 255), -1)
    cv2.putText(rgba, "OK", (110, 140), cv2.FONT_HERSHEY_SIMPLEX, 2.0, (255, 255, 255, 255), 8)
    res = auto_digitize(rgba, AutoParams(width_mm=60, colors=3))
    plan = res.design.build_plan()
    assert plan.stitch_count > 300
    assert len(exp_bytes(plan)) > 600

    win = MainWindow()
    win.wait_for_plan()
    assert win.canvas.plan.stitch_count > 500
    assert simulate_stitchout(win.canvas.design, win.canvas.plan, needles=10).score > 0
    app_objs = create_applique_objects(win.canvas.design.objects[0])
    assert len(app_objs) == 3
    assert len(MACHINE_PROFILES) >= 8

    # Contour-Fill + 3D-Puff-Foam + PhotoStitch testen
    c_fill = FillObject(Thread((30, 160, 60), "Grün"), geom=Point(0, 0).buffer(12), pattern="kontur")
    assert len(c_fill.runs()) >= 1
    puff_satin = SatinObject(Thread((200, 30, 30), "Rot"), geom=LineString([(-12, 0), (12, 0)]).buffer(2.2), puff_3d=True)
    assert len(puff_satin.runs()) >= 1
    ps_design = generate_photostitch(rgba, PhotoStitchParams(width_mm=60, mode="mono"))
    assert ps_design.build_plan().stitch_count > 100
    win.close()


def test_all_machine_formats_binary_verification(tmp_path):
    """Exportiert ein komplexes Design in alle wichtigen Binärformate und verifiziert sie unabhängig."""
    win = MainWindow(show_tour_on_init=False)
    plan = win.wait_for_plan()
    assert plan.stitch_count > 4000

    for ext in ("exp", "dst", "pes", "jef", "vp3", "xxx", "u01"):
        out_path = str(tmp_path / f"OpenStitch_Logo.{ext}")
        export_plan(plan, out_path)
        rep = verify_exported_file(out_path, plan)
        assert rep["stitches"] >= int(plan.stitch_count * 0.90)
        assert rep["bytes"] > 1000
        # Auch den vollständigen Re-Import in ein editierbares OpenStitch-Design prüfen:
        reimp = import_file(out_path)
        assert len(reimp.objects) >= 1
        assert reimp.build_plan().stitch_count >= int(plan.stitch_count * 0.85)
    win.close()


def test_interactive_gui_usage_and_undo_redo():
    """Simuliert echte Maus- und Tastaturbedienung auf der Leinwand inkl. Undo/Redo-Konsistenz."""
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QKeyEvent, QMouseEvent

    win = MainWindow(show_tour_on_init=False)
    canvas = win.canvas
    initial_count = len(canvas.design.objects)

    # 1. Tastenkürzel 'F' auf der Leinwand drücken → Werkzeug wechselt synchron zu Tatami-Fläche
    ev_f = QKeyEvent(QKeyEvent.KeyPress, Qt.Key_F, Qt.NoModifier, "f")
    canvas.keyPressEvent(ev_f)
    assert canvas.tool == "draw_fill"
    assert win.act_tool_fill.isChecked() is True

    # 2. Ein Dreieck auf der Leinwand zeichnen und mit Enter abschließen
    canvas._draw_pts = [(-15.0, -15.0), (15.0, -15.0), (0.0, 15.0)]
    ev_enter = QKeyEvent(QKeyEvent.KeyPress, Qt.Key_Return, Qt.NoModifier, "\r")
    canvas.keyPressEvent(ev_enter)
    assert len(canvas.design.objects) == initial_count + 1
    assert canvas.tool == "select"
    assert win.act_tool_select.isChecked() is True

    # 3. Undo (Strg+Z) muss das gezeichnete Dreieck wieder entfernen!
    win.action_undo()
    assert len(canvas.design.objects) == initial_count

    # 4. Redo (Strg+Y) stellt es wieder her
    win.action_redo()
    assert len(canvas.design.objects) == initial_count + 1

    # 5. Entf-Taste auf der Leinwand löscht das ausgewählte Objekt (mit Undo-Snapshot)
    ev_del = QKeyEvent(QKeyEvent.KeyPress, Qt.Key_Delete, Qt.NoModifier, "")
    canvas.keyPressEvent(ev_del)
    assert len(canvas.design.objects) == initial_count
    win.action_undo()
    assert len(canvas.design.objects) == initial_count + 1
    win.close()



def test_language_switch_and_thread_catalogs():
    from openstitch.auto.palette import CATALOG_PALETTES, nearest_thread, set_active_palette
    from openstitch.i18n import set_lang, tr

    names = [p.name for p in CATALOG_PALETTES]
    assert any("Madeira" in n for n in names) and any("Isacord" in n for n in names)
    assert any("Gunold" in n for n in names) and any("Brother" in n for n in names)
    for pal in CATALOG_PALETTES:
        assert len(pal.threads) >= 25
        set_active_palette(pal)
        t = nearest_thread((200, 20, 30))
        assert t.code and t.brand

    win = MainWindow(show_tour_on_init=False)
    for lang, expected in (("en", "Machine:"), ("fr", "Machine :"), ("es", "Máquina:"), ("de", "Maschine:")):
        win.cmb_lang.setCurrentIndex(next(i for i in range(win.cmb_lang.count()) if win.cmb_lang.itemData(i) == lang))
        assert tr("lbl_machine") == expected
        assert win.btn_play.text() == tr("btn_play")
    # Katalogwechsel baut das Farbfeld neu auf
    win.cmb_catalog.setCurrentIndex(1)
    assert win.swatch_grid.count() >= 25
    set_lang("de")
    win.close()


def _max_stitch_len(plan):
    import math
    from openstitch.core.stitchplan import Cmd
    longest = 0.0
    for b in plan.blocks:
        prev = None
        for s in b.stitches:
            if s.cmd == Cmd.STITCH and prev is not None:
                longest = max(longest, math.hypot(s.x - prev[0], s.y - prev[1]))
            if s.cmd in (Cmd.STITCH, Cmd.JUMP):
                prev = (s.x, s.y)
    return longest


def test_no_stray_stitches_after_trim():
    """Nach Trim + Sprung darf die Nadel nicht von der alten Position aus weiternähen."""
    t = Thread((200, 30, 30), "Rot")
    for obj in (SatinObject(t, geom=LineString([(-30, 0), (30, 0)]).buffer(2.5)),
                FillObject(t, geom=Point(0, 0).buffer(30), angle=30)):
        d = Design()
        d.objects.append(obj)
        plan = d.build_plan()
        assert plan.trim_count >= 1
        assert _max_stitch_len(plan) <= d.settings.max_stitch + 1e-6


def test_undo_keeps_ids_and_coalesces_spinbox_edits():
    win = MainWindow(show_tour_on_init=False)
    d = win.canvas.design
    obj = next(o for o in d.objects if o.kind == "fill")
    win.canvas.selected = obj
    ids_before = [o.id for o in d.objects]
    depth = len(win._undo_stack)
    # Spinbox-Ziehen: viele valueChanged-Signale → genau ein Undo-Schritt
    for v in (0.45, 0.46, 0.47, 0.48):
        win._set_obj_attr(obj, "spacing", v)
    win._set_obj_attr(obj, "spacing", 0.48)  # unverändert → kein Snapshot
    assert len(win._undo_stack) == depth + 1
    win.action_undo()
    assert [o.id for o in d.objects] == ids_before
    assert win.canvas.selected.id == obj.id
    restored = next(o for o in d.objects if o.id == obj.id)
    assert restored.spacing != 0.48
    win.close()


def test_loaded_design_syncs_hoop_combo(tmp_path):
    from openstitch.core.design import HOOPS
    win = MainWindow(show_tour_on_init=False)
    d = Design(name="Jacke")
    d.hoop = HOOPS[8]
    d.objects.append(FillObject(Thread((10, 10, 10)), geom=Point(0, 0).buffer(10)))
    path = str(tmp_path / "jacke.ostitch")
    save_project(d, path)
    win.set_design(load_project(path), reset_undo=True)
    assert win.cmb_hoop.currentData() is win.canvas.design.hoop
    assert win.canvas.design.hoop.mode == "jacket"
    win.close()


def test_fit_to_hoop_keeps_text_scale():
    win = MainWindow(show_tour_on_init=False)
    t = TextObject(Thread((0, 0, 0)), text="AB", height=10.0)
    t.transform = (2.0, 0.0, 0.0, 2.0, 0.0, 0.0)  # per Griff auf 200 % gezogen
    win.set_design(Design(objects=[t]), reset_undo=True)
    from openstitch.core.design import m_scale
    h_before = t.height
    w_before = t.bounds()[2] - t.bounds()[0]
    win.action_fit_to_hoop()
    obj = win.canvas.design.objects[0]
    s = obj.height / h_before
    # Der Einpass-Faktor landet in height, die per Griff gezogenen 200 % bleiben im Transform
    assert abs(m_scale(obj.transform) - 2.0) < 1e-6
    w_after = obj.bounds()[2] - obj.bounds()[0]
    assert abs(w_after - w_before * s) < 0.05 * w_after
    win.close()


def test_single_objects_need_no_internal_trims():
    """Unterlage → Deckstich und Satin-Endkappen → Säule laufen verdeckt, ohne Trim."""
    t = Thread((200, 30, 30), "Rot")
    for obj in (FillObject(t, geom=Point(0, 0).buffer(30), angle=30),
                SatinObject(t, geom=LineString([(-30, 0), (30, 0)]).buffer(2.5))):
        d = Design()
        d.objects.append(obj)
        plan = d.build_plan()
        assert plan.trim_count == 1  # nur der Schlussschnitt
        assert _max_stitch_len(plan) <= d.settings.max_stitch + 1e-6


def test_plan_is_built_in_background():
    """Editieren blockiert nicht: der Plan wird im Hintergrund gerechnet und danach übernommen."""
    win = MainWindow(show_tour_on_init=False)
    win.wait_for_plan()
    before = win.canvas.plan
    obj = next(o for o in win.canvas.design.objects if o.kind == "fill")
    win._snapshot("test")
    obj.spacing = 0.8
    win.rebuild_plan()
    plan = win.wait_for_plan()
    assert plan is not before and plan.stitch_count < before.stitch_count
    # mehrere schnelle Änderungen: nur der neueste Stand wird übernommen
    for sp in (0.5, 0.6, 0.7):
        obj.spacing = sp
        win.rebuild_plan()
    final = win.wait_for_plan()
    d = Design(objects=[o.snapshot() for o in win.canvas.design.objects], hoop=win.canvas.design.hoop)
    assert final.stitch_count == d.build_plan().stitch_count
    win.close()


def test_density_guard_keeps_fill_turn_points():
    """Reihenwende-Punkte am Rand sind keine Mikrostiche – sonst franst die Kontur aus."""
    import math
    from openstitch.core.stitchplan import Cmd, Stitch
    from openstitch.engine.density_guard import optimize_stitches_for_melco
    zig = [Stitch(0, -1, Cmd.JUMP)]
    for k in range(20):  # Tatami-artige Reihen im Abstand 0.4 mm
        y = k * 0.4
        xs = (0.0, 10.0) if k % 2 == 0 else (10.0, 0.0)
        zig += [Stitch(xs[0], y), Stitch(5.0, y), Stitch(xs[1], y)]
    out = optimize_stitches_for_melco(zig)
    ends = [s for s in out if s.cmd == Cmd.STITCH and s.x in (0.0, 10.0)]
    assert len(ends) == 40
    # echte Mikrostiche auf gerader Strecke werden weiterhin entfernt
    line = [Stitch(0, 0, Cmd.JUMP), Stitch(1, 0), Stitch(1.1, 0), Stitch(2, 0), Stitch(3, 0)]
    assert len(optimize_stitches_for_melco(line)) == 4


def test_satin_underlay_styles():
    from openstitch.engine.satin import auto_underlay_style
    assert auto_underlay_style(1.5) == "mitte"
    assert auto_underlay_style(3.5) == "kante"
    assert auto_underlay_style(6.0) == "kante+zickzack"
    t = Thread((20, 40, 200), "Blau")
    counts = {}
    for style in ("mitte", "kante", "zickzack", "kante+zickzack"):
        o = SatinObject(t, geom=LineString([(-20, 0), (20, 0)]).buffer(3.0), underlay_style=style)
        d = Design(objects=[o])
        plan = d.build_plan()
        counts[style] = plan.stitch_count
        assert plan.trim_count == 1 and _max_stitch_len(plan) <= d.settings.max_stitch
    # Kantenlauf läuft hin und zurück → mehr Stiche als nur die Mitte
    assert counts["kante"] > counts["mitte"] and counts["kante+zickzack"] > counts["kante"]
    # alte Projekte ohne underlay_style laden weiter (Default "auto")
    from openstitch.core.design import object_from_dict
    dct = SatinObject(t, geom=Point(0, 0).buffer(2)).to_dict()
    dct.pop("underlay_style")
    assert object_from_dict(dct).underlay_style == "auto"


def test_jef_export_keeps_trims(tmp_path):
    import pyembroidery as pe
    d = Design()
    t = Thread((200, 30, 30), "Rot")
    for x in (-30, 0, 30):  # drei getrennte Flächen gleicher Farbe → Trims dazwischen
        d.objects.append(FillObject(t, geom=Point(x, 0).buffer(6)))
    plan = d.build_plan()
    path = str(tmp_path / "t.jef")
    export_plan(plan, path)
    raw = open(path, "rb").read()
    assert raw.count(b"\x80\x02\x00\x00\x80\x02\x00\x00\x80\x02\x00\x00") >= plan.trim_count - 1


def test_color_sort_respects_overlaps():
    from openstitch.core.design import color_sorted
    red, blue = Thread((200, 0, 0)), Thread((0, 0, 200))
    a = FillObject(red, geom=Point(-30, 0).buffer(5))
    b = FillObject(blue, geom=Point(0, 0).buffer(5))
    c = FillObject(red, geom=Point(30, 0).buffer(5))
    assert [o.id for o in color_sorted([a, b, c])] == [a.id, c.id, b.id]
    # c liegt jetzt auf b → darf nicht unter b rutschen
    c2 = FillObject(red, geom=Point(4, 0).buffer(5))
    assert [o.id for o in color_sorted([a, b, c2])] == [a.id, b.id, c2.id]


def test_quality_doctor_round_hoop_uses_real_radius():
    from openstitch.core.design import HOOPS
    d = Design(objects=[FillObject(Thread((1, 1, 1)), geom=Point(0, 0).buffer(64))])
    d.hoop = HOOPS[2]  # rund 15 cm → Radius 75 mm; Kreis r=64 passt (Bounding-Box-Ecke wäre 90 mm)
    assert "outside_hoop" not in {f.code for f in simulate_stitchout(d, d.build_plan(), physics=False).findings}


def test_column_object_stitches_perpendicular_and_round_trips(tmp_path):
    import math
    from openstitch.core.design import ColumnObject
    from openstitch.core.stitchplan import Cmd
    line = LineString([(-20, 0), (0, 0), (15, 10)])
    col = ColumnObject(Thread((10, 120, 60), "Grün"), geom=line, width=3.0)
    d = Design(objects=[col])
    plan = d.build_plan()
    assert plan.stitch_count > 100 and _max_stitch_len(plan) <= d.settings.max_stitch + 1e-6
    # Auf dem geraden Stück (x < -3) stehen die Satinstiche senkrecht zur Linie (also vertikal)
    pts = [(s.x, s.y) for s in plan.blocks[0].stitches if s.cmd == Cmd.STITCH]
    vertical = [abs(b[1] - a[1]) / max(1e-9, math.dist(a, b)) for a, b in zip(pts, pts[1:])
                if -17 < a[0] < -3 and -17 < b[0] < -3 and math.dist(a, b) > 2.5]
    assert vertical and sum(vertical) / len(vertical) > 0.95
    assert col.bounds()[3] - col.bounds()[1] > 3.0 * 0.9 + 10  # Breite fliesst in die Bounds ein
    path = str(tmp_path / "col.ostitch")
    save_project(d, path)
    c2 = load_project(path).objects[0]
    assert c2.kind == "column" and abs(c2.width - 3.0) < 1e-9


# --- Weniger Schnitte: Buchstaben am Stück, kleine Schrift als Steppstich -------------------
def _trims_inside(obj):
    from openstitch.core.design import Design
    from openstitch.core.stitchplan import Cmd
    plan = Design(objects=[obj]).build_plan()
    return sum(1 for b in plan.blocks for s in b.stitches if s.cmd == Cmd.TRIM) - 1


def test_serif_satin_letters_need_no_inner_trims():
    from openstitch.text import TextObject, default_font
    from openstitch.core.stitchplan import Thread
    serif = "/usr/share/fonts/truetype/liberation/LiberationSerif-Regular.ttf"
    import os
    font = serif if os.path.exists(serif) else default_font()
    for ch in "TREON":
        t = TextObject(Thread((0, 0, 0), "k"), text=ch, font=font, height=10, mode="satin")
        assert _trims_inside(t) == 0, ch


def test_satin_as_run_stitches_each_letter_in_one_go():
    from shapely.geometry import box
    from shapely.ops import unary_union
    from openstitch.core.design import SatinObject
    from openstitch.core.stitchplan import Thread
    # „E“ aus Balken, 5 mm hoch
    e = unary_union([box(0, 0, 0.7, 5), box(0, 0, 3, 0.7), box(0, 2.15, 2.4, 2.85), box(0, 4.3, 3, 5)])
    s = SatinObject(Thread((0, 0, 0), "k"), geom=e, as_run=True)
    runs = s.runs()
    assert len(runs) == 1
    # alle vier Striche werden erreicht (Enden der Arme liegen auf dem Lauf)
    pts = runs[0]
    for end in ((2.6, 0.35), (2.0, 2.5), (2.6, 4.65), (0.35, 0.3)):
        assert min(((p[0] - end[0]) ** 2 + (p[1] - end[1]) ** 2) ** 0.5 for p in pts) < 0.6, end
    sat = SatinObject(Thread((0, 0, 0), "k"), geom=e)
    # Einstichlöcher zählen (Bohnenstich trifft dieselben Löcher mehrfach)
    holes = {(round(p[0], 2), round(p[1], 2)) for r in runs for p in r}
    assert len(holes) < sum(len(r) for r in sat.runs()) / 2


def test_small_text_auto_is_running_stitch():
    from openstitch.text import TextObject
    from openstitch.core.stitchplan import Thread
    t = TextObject(Thread((0, 0, 0), "k"), text="EST. 2021", height=3.0)
    assert t.is_run
    big = TextObject(Thread((0, 0, 0), "k"), text="EST", height=8.0)
    assert not big.is_run


def test_short_gaps_between_letters_are_jumps_without_trim():
    from openstitch.core.design import Design
    from openstitch.core.stitchplan import Cmd
    from openstitch.text import TextObject, default_font
    from openstitch.core.stitchplan import Thread
    t = TextObject(Thread((0, 0, 0), "k"), text="TREEMONT", font=default_font(), height=10, mode="satin")
    d = Design(objects=[t])
    trims = sum(1 for b in d.build_plan().blocks for s in b.stitches if s.cmd == Cmd.TRIM)
    d.settings.trim_policy = "standard"
    d.settings.jump_no_trim = 0.0          # altes Verhalten: jeder Sprung wird geschnitten
    d.invalidate()
    trims_old = sum(1 for b in d.build_plan().blocks for s in b.stitches if s.cmd == Cmd.TRIM)
    assert trims < trims_old
    assert trims <= trims_old - 3


def test_satin_pull_pct_widens_columns():
    from shapely.geometry import box
    from openstitch.core.design import SatinObject
    from openstitch.core.stitchplan import Thread
    bar = box(-10, -1, 10, 1)

    def width(o):
        ys = [p[1] for r in o.runs() for p in r]
        return max(ys) - min(ys)
    plain = SatinObject(Thread((0, 0, 0), "k"), geom=bar, pull_comp=0.0, pull_pct=0.0)
    comp = SatinObject(Thread((0, 0, 0), "k"), geom=bar, pull_comp=0.0, pull_pct=10.0)
    assert width(comp) > width(plain) + 0.3


def test_fill_ends_next_to_following_object_of_same_color():
    """Blatt + Stiel: Die Füllung läuft auf den Stiel zu, dazwischen braucht es keinen Schnitt."""
    from openstitch.core.stitchplan import Cmd, Thread
    red = Thread((200, 0, 30), "r")
    leaf = FillObject(red, geom=box(-10, -20, 10, 0))
    stem = SatinObject(red, geom=box(-0.8, -1.0, 0.8, 6))   # Stiel ragt ins Blatt
    d = Design(objects=[leaf, stem])
    trims = sum(1 for b in d.build_plan().blocks for s in b.stitches if s.cmd == Cmd.TRIM)
    assert trims == 1   # nur am Ende der Farbe


def test_treemont_satin_has_no_trims_between_letters():
    from openstitch.core.stitchplan import Cmd, Thread
    from openstitch.text import TextObject, default_font
    t = TextObject(Thread((0, 0, 0), "k"), text="TREEMONT", font=default_font(), height=10, mode="satin")
    d = Design(objects=[t])
    trims = sum(1 for b in d.build_plan().blocks for s in b.stitches if s.cmd == Cmd.TRIM)
    assert trims <= 2


def test_bean_run_triples_each_stitch_but_not_backtracks():
    from openstitch.engine.running import bean_path
    line = [(0.0, 0.0), (1.0, 0.0), (2.0, 0.0), (1.0, 0.0), (1.0, 1.0)]
    out = bean_path(line, 1)
    # 4 Segmente, eines davon (2→1) ist Rückweg: 3 Segmente dreifach, 1 einfach
    assert len(out) == 1 + 3 * 3 + 1
    assert out[0] == (0.0, 0.0) and out[-1] == (1.0, 1.0)


def test_period_is_stitched_as_visible_dot():
    from shapely.geometry import Point
    from openstitch.engine.centerline import centerline_runs
    dot = Point(0, 0).buffer(0.45)
    runs = centerline_runs(dot, run_len=1.0)
    assert len(runs) == 1 and len(runs[0]) >= 5
    xs = [p[0] for p in runs[0]]
    assert max(xs) - min(xs) > 0.4


def test_hairline_satin_is_widened_to_minimum_column():
    from openstitch.engine.satin import MIN_COLUMN_MM
    from openstitch.core.stitchplan import Thread
    hair = box(-8, -0.3, 8, 0.3)    # 0.6 mm Haarstrich
    o = SatinObject(Thread((0, 0, 0), "k"), geom=hair, pull_comp=0.0, underlay=False)
    ys = [p[1] for r in o.runs() for p in r if abs(p[0]) < 6]
    assert max(ys) - min(ys) >= MIN_COLUMN_MM - 0.05


def test_short_stitch_alternates_in_tight_inner_curve():
    from openstitch.engine.satin import _zigzag
    # Fächer: alle linken Einstiche fast im selben Punkt (enge Innenkurve)
    cross = []
    for i in range(12):
        c = (0.2 * i, 1.0)
        cross.append((c, (0.0, 0.0), (0.2 * i, 2.0)))
    pts = _zigzag(cross, 7.0)
    left = [p for i, p in enumerate(pts) if i % 2 == 0]
    at_pivot = sum(1 for p in left if abs(p[0]) < 1e-9 and abs(p[1]) < 1e-9)
    assert at_pivot <= len(left) // 2 + 1   # jeder zweite wird gekürzt


def test_branch_rails_stop_shortly_inside_existing_column():
    from shapely.geometry import box
    from openstitch.engine.satin import JOIN_OVERLAP, _clamp_into
    stem = box(-1, -5, 1, 5)
    p = _clamp_into(stem, (4.0, 0.0), (-1.0, 0.0), JOIN_OVERLAP)
    assert abs(p[0] - (1.0 - JOIN_OVERLAP)) < 1e-6
    assert _clamp_into(stem, (4.0, 0.0), (2.0, 0.0), JOIN_OVERLAP) == (2.0, 0.0)


def test_route_lines_draws_connected_net_in_one_go():
    from openstitch.engine.routing import route_lines
    # Stern aus 4 Armen + loses Stück: Netz in einem Zug, Teilstück separat
    arms = [[(0, 0), (10, 0)], [(0, 0), (-10, 0)], [(0, 0), (0, 10)], [(0, 0), (0, -10)]]
    runs = route_lines(arms + [[(30, 0), (40, 0)]], start=(-12, 0))
    # Stern: zwei Züge mit einem Sprung dazwischen statt 20 mm doppelt (gleichmässige Dicke)
    assert len(runs) == 3
    star = MultiLineString([LineString(r) for r in runs[:2]])
    assert abs(star.length - 40) < 1e-6          # nichts doppelt
    for a in arms:
        assert star.buffer(0.01).contains(LineString(a))
    assert runs[0][0] == (-10.0, 0.0)  # beginnt beim Ende nahe am Start


def test_bridge_gaps_joins_dashed_line():
    from skimage.morphology import skeletonize
    from openstitch.auto.outline import bridge_gaps
    m = np.zeros((40, 200), bool)
    for x0 in range(10, 190, 30):
        m[20, x0:x0 + 24] = True       # Striche mit 6 px Lücke
    sk = bridge_gaps(skeletonize(m), 8)
    n, _ = cv2.connectedComponents(sk.astype(np.uint8), connectivity=8)
    assert n - 1 == 1


def test_outline_from_line_drawing_is_continuous():
    from openstitch.auto.outline import OutlineParams, outline_design
    img = np.full((400, 400, 3), 255, np.uint8)
    cv2.circle(img, (200, 200), 150, (0, 0, 0), 5)
    cv2.line(img, (200, 50), (200, 350), (0, 0, 0), 5)
    rgba = np.dstack([img, np.full((400, 400), 255, np.uint8)])
    d = outline_design(rgba, OutlineParams(width_mm=60, bean=0))
    plan = d.build_plan()
    # Kreis + Durchmesser hängen zusammen → ein Zug ohne Schnitt dazwischen
    assert plan.trim_count <= 1
    assert plan.stitch_count > 100


def _make_logo_pdf(path, with_text=False):
    matplotlib = pytest.importorskip("matplotlib")  # nur zum Erzeugen der Test-PDF
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.font_manager import FontProperties
    from matplotlib.patches import Circle, PathPatch
    from matplotlib.textpath import TextPath
    fig = plt.figure(figsize=(4, 2))
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_xlim(0, 4)
    ax.set_ylim(0, 2)
    ax.axis("off")
    ax.add_patch(Circle((0.6, 1), 0.45, color="#d01818"))
    ax.add_patch(PathPatch(TextPath((1.2, 0.75), "STAGE", size=0.55, prop=FontProperties(weight="bold")),
                           color="#101010", lw=0))
    if with_text:
        ax.text(1.2, 0.2, "LIFE", fontsize=20)
    fig.savefig(path)
    plt.close(fig)


def test_pdf_logo_vectors_imported(tmp_path):
    from openstitch.io.pdf_vector import import_vector_logo, pdf_to_svg
    f = tmp_path / "logo.pdf"
    _make_logo_pdf(str(f))
    res = pdf_to_svg(str(f))
    assert res.complete and res.paths >= 2
    assert abs(res.width_mm - 101.6) < 0.5          # echte Grösse (4 Zoll)
    d, _ = import_vector_logo(str(f), target_width_mm=80)
    colors = {o.thread.color for o in d.objects}
    assert any(c[0] > 150 and c[1] < 80 for c in colors)   # Rot erkannt
    assert any(max(c) < 60 for c in colors)                # Schwarz erkannt
    b = d.bounds()
    assert abs((b[2] - b[0]) - 80) < 3
    assert d.build_plan().stitch_count > 500


def test_pdf_with_real_text_falls_back_to_image(tmp_path):
    from openstitch.io.pdf_vector import pdf_to_svg, render_pdf_page
    f = tmp_path / "logo_text.pdf"
    _make_logo_pdf(str(f), with_text=True)
    res = pdf_to_svg(str(f))
    assert res.text_objects >= 1 and not res.complete and res.notes
    img = render_pdf_page(str(f), px_long_side=600)
    assert img.shape == (300, 600, 4)
    # Kreis wird rot gerendert (Kanalreihenfolge RGB)
    r, g, b = img[150, 90, :3]
    assert r > 150 and g < 80 and b < 80


def test_sharp_skeleton_corner_is_split_into_two_columns():
    from openstitch.engine.satin import skeleton_branches
    v = LineString([(0, 0), (4, 10), (8, 0)]).buffer(0.9, cap_style=2, join_style=1)
    brs = skeleton_branches(v)
    corner = [b for b in brs if b.corner_start or b.corner_end]
    assert len(corner) >= 2
    # gerader Balken bleibt eine Säule
    bar = skeleton_branches(box(0, 0, 10, 1.6))
    assert not any(b.corner_start or b.corner_end for b in bar)


def test_object_order_minimises_gaps_and_trims():
    from openstitch.core.design import optimize_object_order
    th = Thread((0, 0, 0), "k")
    xs = [0, 40, 10, 30, 20]
    objs = [FillObject(th, geom=box(x, 0, x + 6, 6)) for x in xs]
    order = [o.geom.bounds[0] for o in optimize_object_order(objs)]
    assert order in ([0, 10, 20, 30, 40], [40, 30, 20, 10, 0])


def test_tie_stitches_use_distinct_holes_along_path():
    from openstitch.engine.running import tie_stitches
    pts = tie_stitches((0.0, 0.0), (5.0, 0.0))
    assert pts[0] == pts[-1] == (0.0, 0.0)
    holes = {(round(x, 2), round(y, 2)) for x, y in pts}
    assert len(holes) == 3
    assert all(x >= 0 for x, _ in pts)      # Richtung des folgenden Zugs: wird zugedeckt


def test_export_dialog_runs_quality_check():
    from openstitch.ui.export_dialog import ExportDialog
    w = MainWindow()
    th = Thread((0, 0, 0), "k")
    w.set_design(Design(objects=[FillObject(th, geom=box(0, 0, 20, 10))]))
    w.wait_for_plan()
    dlg = ExportDialog(w)
    assert "/100" in dlg.lbl_quality.text()
    assert dlg.quality_errors == 0


def test_outline_with_caption_below():
    from openstitch.auto.outline import OutlineParams, outline_design
    img = np.full((300, 300, 3), 255, np.uint8)
    cv2.circle(img, (150, 150), 100, (0, 0, 0), 4)
    rgba = np.dstack([img, np.full((300, 300), 255, np.uint8)])
    d = outline_design(rgba, OutlineParams(width_mm=50, caption="14.02.2026\nfür immer"))
    assert len(d.objects) == 3
    motif, l1, l2 = d.objects
    assert l1.bounds()[1] > motif.bounds()[3] and l2.bounds()[1] > l1.bounds()[3]
    assert abs((l1.bounds()[0] + l1.bounds()[2]) / 2 - (motif.bounds()[0] + motif.bounds()[2]) / 2) < 1.0
    assert d.build_plan().stitch_count > 200


def test_glyph_template_builds_t_like_pro_font():
    """T nach Profi-Vorlage: zwei Balkenhälften, Stamm, Fuss – Stiche quer zum Strich, keine Flicken."""
    from openstitch.engine.glyph_template import template_columns, glyph_from_name
    from openstitch.engine.satin import satin_runs
    from openstitch.text import glyph_shapes
    from openstitch.engine.geom import polygons_of
    import glob
    serif = (glob.glob("/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf") or [None])[0]
    assert glyph_from_name("TREEMONT - T") == "T" and glyph_from_name("Blatt") == ""
    if serif is None:
        return
    ch, g, _ = glyph_shapes("T", serif, 10)[0]
    poly = polygons_of(g)[0]
    cols = template_columns(poly, "T", 0.4)
    assert cols is not None and len(cols) >= 3
    # Stamm: Stiche (L→R) liegen waagrecht, also quer zum senkrechten Strich
    stem = max(cols, key=lambda c: abs(c[0][0][1] - c[-1][0][1]))
    for _, L, R in stem[len(stem) // 4: 3 * len(stem) // 4]:
        assert abs(R[1] - L[1]) < 0.35 * abs(R[0] - L[0]) + 0.05
    res = satin_runs(poly, 0.4, 0.15, 7.0, True, None, glyph="T")
    assert res.template and len(res.runs) == 1        # am Stück, kein Schnitt im Buchstaben
    assert res.leftover is None or res.leftover.is_empty


def test_glyph_template_falls_back_for_unknown_shapes():
    """Passt die Vorlage nicht (anderer Buchstabe / Form), bleibt es bei der Skelett-Methode."""
    from shapely.geometry import box
    from openstitch.engine.satin import satin_runs
    res = satin_runs(box(0, 0, 2, 10), 0.4, 0.15, 7.0, True, None, glyph="O")
    assert not res.template and res.runs
    res = satin_runs(box(0, 0, 2, 10), 0.4, 0.15, 7.0, True, None, glyph="T", glyph_template="off")
    assert not res.template


def test_satin_glyph_survives_project_roundtrip(tmp_path):
    from openstitch.core.design import SatinObject
    from openstitch.core.stitchplan import Thread
    from openstitch.io import project
    from shapely.geometry import box
    d = Design(objects=[SatinObject(Thread((0, 0, 0), "k"), geom=box(0, 0, 2, 10), glyph="I", glyph_template="off")])
    f = tmp_path / "g.ostitch"
    project.save_project(d, str(f))
    o = project.load_project(str(f)).objects[0]
    assert o.glyph == "I" and o.glyph_template == "off"


def test_radial_fill_follows_lobes_like_a_leaf():
    """Blatt mit Lappen: radial = jeder Lappen eigener Winkel zur Spitze, am Stück gestickt."""
    from shapely.geometry import Polygon
    from openstitch.core.stitchplan import Cmd, Thread
    from openstitch.engine.fill import radial_sectors
    # Dreilappiges „Blatt“: Lappen nach links, oben, rechts; Basis unten bei (0, 0)
    leaf = Polygon([(0, 0), (-9, -4), (-3, -5), (-2, -11), (0, -6), (2, -11), (3, -5), (9, -4)]).buffer(0.6)
    secs = radial_sectors(leaf, (0.0, 0.0))
    assert len(secs) >= 3
    angles = sorted(round(a) for _, a in secs)
    assert min(angles) < 45 and max(angles) > 135      # links und rechts gegensätzlich
    f = FillObject(Thread((200, 0, 30), "r"), geom=leaf, direction="radial", radial_center=(0.0, 0.0))
    plan = Design(objects=[f]).build_plan()
    trims = sum(1 for b in plan.blocks for s in b.stitches if s.cmd == Cmd.TRIM)
    assert trims <= 1 and plan.stitch_count > 100
