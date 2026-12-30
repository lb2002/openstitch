"""Strichzeichnungen und Passer-Test (Hoodie-Lehren Dez. 2026)."""
import math

from shapely.geometry import LineString

from openstitch.analysis.registration import registration_plan
from openstitch.core.stitchplan import Cmd
from openstitch.engine.lineart import prepare_lines, remove_duplicates, snap_ends
from openstitch.engine.routing import route_lines


def test_duplicate_piece_is_dropped():
    a = LineString([(0, 0), (40, 0)])
    b = LineString([(-5, 0.1), (20, 0.1)])         # liegt 15+ mm auf a
    out = remove_duplicates([a, b])
    assert abs(sum(l.length for l in out) - 45) < 0.5


def test_crossing_is_kept():
    a = LineString([(0, 0), (40, 0)])
    b = LineString([(20, -10), (20, 10)])
    out = remove_duplicates([a, b])
    assert abs(sum(l.length for l in out) - 60) < 1e-6


def test_end_short_of_line_snaps_flush():
    a = LineString([(0, 0), (40, 0)])
    b = LineString([(20, 10), (20, 0.5)])          # hört 0.5 mm vor a auf
    out = snap_ends([a, b])
    assert out[1].distance(a) < 1e-6


def test_t_junction_routes_without_long_double():
    lines = prepare_lines([[(0, 0), (40, 0)], [(20, 10), (20, 0.5)]])
    runs = route_lines(lines, start=(0, 0))
    total = sum(LineString(r).length for r in runs)
    assert total <= 50 + 3.0 + 1e-6               # höchstens kurz doppelt


def test_registration_test_file():
    for v in "AB":
        p = registration_plan(v)
        assert p.trim_count == 0 and len(p.blocks) == 1
        x0, y0, x1, y1 = p.bounds()
        assert max(x1 - x0, y1 - y0) <= 90 and abs(x0 + x1) < 1e-6 and abs(y0 + y1) < 1e-6
        st = p.blocks[0].stitches
        sewn = [s for s in st if s.cmd == Cmd.STITCH]
        # Kreuz am Anfang und am Schluss deckungsgleich
        first = [(s.x, s.y) for s in sewn[:60]]
        last = [(s.x, s.y) for s in sewn[-60:]]
        assert set(first) & set(last)
        jumps = [(a, b) for a, b in zip(st, st[1:]) if b.cmd == Cmd.JUMP]
        assert max(math.dist((a.x, a.y), (b.x, b.y)) for a, b in jumps) > 50


def test_tie_stays_on_curved_path():
    from openstitch.engine.running import tie_along
    # Kreisbogen mit sehr kurzen ersten Stichen: Lock-Punkte müssen auf dem Bogen liegen
    arc = [(10 * math.cos(t / 40), 10 * math.sin(t / 40)) for t in range(30)]
    for p in tie_along(arc):
        assert abs(math.hypot(*p) - 10) < 0.02


def test_hoop_edge_warning_and_centering():
    from shapely.geometry import Point
    from openstitch.analysis.report import simulate_stitchout
    from openstitch.core.design import HOOPS, Design, RunObject
    from openstitch.core.stitchplan import Thread
    th = Thread((0, 0, 0), "s")
    # 80-mm-Kreis im 9-cm-Rahmen: nur 5 mm Rand → Warnung
    d = Design(objects=[RunObject(th, geom=Point(0, 0).buffer(40).exterior, repeats=1)], hoop=HOOPS[0])
    codes = {f.code for f in simulate_stitchout(d, d.build_plan()).findings}
    assert "near_hoop_edge" in codes
    # 40-mm-Kreis weit weg vom Ursprung gezeichnet: passt trotzdem (Maschine zentriert)
    d = Design(objects=[RunObject(th, geom=Point(0, 60).buffer(20).exterior, repeats=1)], hoop=HOOPS[1])
    codes = {f.code for f in simulate_stitchout(d, d.build_plan()).findings}
    assert "outside_hoop" not in codes and "near_hoop_edge" not in codes


def test_redwork_every_line_exactly_twice_closed():
    arms = [[(0, 0), (10, 0)], [(0, 0), (-10, 0)], [(0, 0), (0, 10)], [(0, 0), (0, -10)]]
    runs = route_lines(arms, start=(-12, 0), redwork=True)
    assert len(runs) == 1
    assert abs(LineString(runs[0]).length - 80) < 1e-6
    assert runs[0][0] == runs[0][-1]


def test_svg_import_skips_inkstitch_helpers(tmp_path):
    from openstitch.engine.pro_tools import import_svg
    svg = tmp_path / "ink.svg"
    svg.write_text('''<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink"
      xmlns:inkscape="http://www.inkscape.org/namespaces/inkscape" width="60mm" height="60mm" viewBox="0 0 60 60">
      <defs><symbol id="inkstitch_trim"><path d="M0 0 L5 5" stroke="#000"/></symbol>
            <symbol id="inkstitch_ignore_layer"><path d="M0 0 L5 5" stroke="#000"/></symbol></defs>
      <g inkscape:groupmode="layer"><rect x="10" y="10" width="40" height="40" fill="#c00"/>
        <use xlink:href="#inkstitch_trim" x="20" y="20"/>
        <path d="M0 0 L30 30" stroke="#000" inkscape:connection-start="#a"/></g>
      <g inkscape:groupmode="layer"><use xlink:href="#inkstitch_ignore_layer"/>
        <circle cx="30" cy="30" r="20" fill="#00c"/></g>
      <g id="__inkstitch_stitch_plan__"><path d="M0 0 L60 60 L0 60" stroke="#0c0" fill="none"/></g>
    </svg>''', encoding="utf-8")
    d = import_svg(str(svg), target_width_mm=None)
    assert len(d.objects) == 1


def test_svg_import_inkstitch_satin_column_and_manual_stitch(tmp_path):
    from openstitch.core.design import SatinObject, StitchesObject
    from openstitch.engine.pro_tools import import_svg
    svg = tmp_path / "sat.svg"
    svg.write_text('''<svg xmlns="http://www.w3.org/2000/svg" xmlns:inkstitch="http://inkstitch.org/namespace"
      width="60mm" height="60mm" viewBox="0 0 60 60">
      <path d="M10 10 L50 10 M10 16 L50 16 M20 9 L20 17" fill="none" stroke="#c00" stroke-width="0.26"
            inkstitch:satin_column="true"/>
      <path d="M10 40 L20 45 L30 40 L40 45" fill="none" stroke="#00c" stroke-width="0.26"
            inkstitch:stroke_method="manual_stitch"/>
    </svg>''', encoding="utf-8")
    d = import_svg(str(svg), target_width_mm=None)
    sat = [o for o in d.objects if isinstance(o, SatinObject)]
    man = [o for o in d.objects if isinstance(o, StitchesObject)]
    assert len(sat) == 1 and abs(sat[0].geom.area - 40 * 6) < 5
    assert len(man) == 1 and len(man[0].stitch_runs[0]) == 4


def test_svg_import_inkstitch_ripple_between_rails(tmp_path):
    from openstitch.core.design import RunObject
    from openstitch.engine.pro_tools import import_svg
    svg = tmp_path / "rip.svg"
    svg.write_text('''<svg xmlns="http://www.w3.org/2000/svg" xmlns:inkstitch="http://inkstitch.org/namespace"
      width="60mm" height="60mm" viewBox="0 0 60 60">
      <path d="M10 10 L50 10 M10 30 L50 30" fill="none" stroke="#080" stroke-width="0.26"
            inkstitch:stroke_method="ripple_stitch" inkstitch:line_count="11"/>
    </svg>''', encoding="utf-8")
    d = import_svg(str(svg), target_width_mm=None)
    runs = [o for o in d.objects if isinstance(o, RunObject)]
    assert len(runs) == 1
    plan = d.build_plan()
    ys = sorted({round(s.y) for b in plan.blocks for s in b.stitches})
    # 11 Linien von y=10 bis y=30 im Abstand 2 mm, als ein Zug ohne Sprung
    assert len([y for y in ys if -11 <= y <= 11]) >= 10
    assert plan.trim_count <= 1


def test_svg_import_inkstitch_fill_params_guides_and_ignore(tmp_path):
    from openstitch.core.design import FillObject
    from openstitch.engine.pro_tools import import_svg
    svg = tmp_path / "ink.svg"
    svg.write_text('''<svg xmlns="http://www.w3.org/2000/svg" xmlns:inkstitch="http://inkstitch.org/namespace"
      xmlns:inkscape="http://www.inkscape.org/namespaces/inkscape" xmlns:xlink="http://www.w3.org/1999/xlink"
      width="100mm" height="100mm" viewBox="0 0 100 100">
      <rect id="a" x="5" y="5" width="20" height="20" fill="#f00" inkstitch:angle="30"
            inkstitch:row_spacing_mm="2.1" inkstitch:fill_underlay="False"/>
      <g>
        <rect id="b" x="40" y="5" width="20" height="20" fill="#00f" inkstitch:fill_method="2"/>
        <path d="M40 30 L60 50" fill="none" stroke="#000" style="marker-start:url(#inkstitch-guide-line-marker)"/>
      </g>
      <rect id="c" x="70" y="5" width="20" height="20" fill="#0f0" inkstitch:angle="0"/>
      <g><path inkscape:connection-start="#u1" inkscape:connection-end="#c" d="M0 0 L1 1" fill="none" stroke="#000"/>
         <use id="u1" xlink:href="#inkstitch_ignore_object"/></g>
      <path d="M10 60 L90 60 L90 90 L10 90 Z" fill="none" stroke="#080" inkstitch:stroke_method="ripple_stitch"
            inkstitch:line_count="5"/>
    </svg>''', encoding="utf-8")
    d = import_svg(str(svg), target_width_mm=None)
    fills = [o for o in d.objects if isinstance(o, FillObject)]
    # rect c ist ignoriert, die Führungslinie wird nicht gestickt
    assert len(fills) == 3 and len(d.objects) == 3
    a, b, rip = fills
    assert a.angle == -30.0 and a.spacing == 2.1 and not a.underlay and not a.knockout
    assert b.angle == 45.0  # Richtung der Führungslinie
    assert rip.pattern == "kontur" and 2.5 <= rip.spacing <= 3.0  # 15 mm Tiefe / 5 Ringe
    d.build_plan()


def test_svg_import_inkstitch_satin_guided_ripple_circular_fill_and_chain(tmp_path):
    """Ink/Stitch-Schmetterling-Funktionen: Satin-Führung einer Ripple-Linie wird nicht gestickt,
    die Ripple-Linie liegt auf jeder Sprosse; Kreisfüllung um den Zielpunkt; eine Kette vieler
    kleiner Stücke in Zeichenreihenfolge wird in einem Zug gestickt."""
    import math
    from openstitch.core.design import FillObject, RunObject
    from openstitch.core.stitchplan import Cmd
    from openstitch.engine.pro_tools import import_svg
    svg = tmp_path / "ink2.svg"
    chain = " ".join(f"M {10 + 2.4 * k} 95 l 2 0" for k in range(30))  # 30 Stücke, Lücken 0.4 mm
    svg.write_text(f'''<svg xmlns="http://www.w3.org/2000/svg" xmlns:inkstitch="http://inkstitch.org/namespace"
      xmlns:inkscape="http://www.inkscape.org/namespaces/inkscape" xmlns:xlink="http://www.w3.org/1999/xlink"
      width="100mm" height="100mm" viewBox="0 0 100 100">
      <g>
        <path d="M 10 10 L 90 10 M 10 20 L 90 20" fill="none" stroke="#333" inkstitch:satin_column="True"
              style="marker-start:url(#inkstitch-guide-line-marker)"/>
        <path d="M 50 10 Q 53 15 50 20" fill="none" stroke="#c00" inkstitch:stroke_method="ripple_stitch"
              inkstitch:min_line_dist_mm="2"/>
      </g>
      <g>
        <rect id="r" x="20" y="40" width="40" height="40" fill="#0a0" inkstitch:fill_method="circular_fill"
              inkstitch:row_spacing_mm="2"/>
        <path inkscape:connection-start="#t" inkscape:connection-end="#r" d="M0 0 L1 1" fill="none" stroke="#000"/>
        <use id="t" xlink:href="#inkstitch_target_point" x="25" y="45"/>
      </g>
      <path d="{chain}" fill="none" stroke="#00c"/>
    </svg>''', encoding="utf-8")
    d = import_svg(str(svg), target_width_mm=None)
    colors = {o.thread.color for o in d.objects}
    assert len(d.objects) == 3 and len(colors) == 3  # Führung nicht gestickt
    rip, circ, ch = d.objects
    g = rip.world_geom()
    assert isinstance(rip, RunObject) and g.bounds[2] - g.bounds[0] > 70  # über die ganze Führung
    assert isinstance(circ, FillObject) and circ.pattern == "kreis" and circ.radial_center is not None
    cx, cy = circ.radial_center
    x0, y0, x1, y1 = circ.world_geom().bounds
    assert abs(cx - (x0 + 5)) < 0.6 and abs(cy - (y0 + 5)) < 0.6  # Zielpunkt 5 mm von der Ecke
    runs = circ.runs(None)
    assert runs and all(abs(math.dist(p, (cx, cy)) - math.dist(r[0], (cx, cy))) < 60 for r in runs for p in r[:1])
    assert isinstance(ch, RunObject) and len(ch.runs(None)) == 1  # Kette in einem Zug
    plan = d.build_plan()
    assert sum(1 for b in plan.blocks for s in b.stitches if s.cmd == Cmd.STITCH) > 100


def test_svg_import_inkstitch_running_and_satin_settings(tmp_path):
    """Ink/Stitch-Datei: Steppstich mit Stichlänge, zwei Durchgängen und gezeichneter Richtung;
    Satinsäule mit Zickzack-Abstand, Zugausgleich und Unterlage aus dem Ink/Stitch-Dialog."""
    from openstitch.core.design import RunObject, SatinObject
    from openstitch.engine.pro_tools import import_svg
    svg = tmp_path / "ink.svg"
    svg.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" xmlns:inkstitch="http://inkstitch.org/namespace" '
        'width="100mm" height="100mm" viewBox="0 0 100 100">'
        '<path d="M 10 10 L 60 10" fill="none" stroke="#000" stroke-width="0.3" '
        'inkstitch:running_stitch_length_mm="3" inkstitch:repeats="2"/>'
        '<path d="M 60 30 L 10 30" fill="none" stroke="#000" stroke-width="0.3"/>'
        '<path d="M 10 50 L 80 50 M 10 53 L 80 53" fill="none" stroke="#c00" stroke-width="0.3" '
        'inkstitch:satin_column="True" inkstitch:zigzag_spacing_mm="1.5" inkstitch:pull_compensation_mm="0.5" '
        'inkstitch:pull_compensation_percent="10" inkstitch:zigzag_underlay="True"/>'
        '</svg>', encoding="utf-8")
    d = import_svg(str(svg), target_width_mm=None, stroke_as_column=True)
    runs = [o for o in d.objects if isinstance(o, RunObject)]
    sat = [o for o in d.objects if isinstance(o, SatinObject)]
    assert len(runs) == 2 and len(sat) == 1
    a, b = runs
    assert a.repeats == 0 and abs(a.stitch_len - 3.0) < 1e-6 and a.keep_direction and b.keep_direction
    ra = a.runs((100.0, 100.0))[0]   # auch wenn der Start näher am Ende liegt: wie gezeichnet
    assert math.dist(ra[0], ra[-1]) < 0.01   # hin und zurück: endet am Anfang
    rb = b.runs((-100.0, -100.0))[0]
    assert rb[0][0] > rb[-1][0]   # von rechts nach links wie gezeichnet
    s = sat[0]
    assert abs(s.spacing - 1.5) < 1e-6 and s.density_mode == "konstant"
    assert abs(s.pull_comp - 0.5) < 1e-6 and abs(s.pull_pct - 10.0) < 1e-6
    assert s.underlay and s.underlay_style == "zickzack"
    d.build_plan()


def test_svg_import_inkstitch_e_stitch(tmp_path):
    """Ink/Stitch-E-Stich: je Abstand erste Schiene -> zweite Schiene -> zurück, kein dichter Satin."""
    from openstitch.core.design import SatinObject, StitchesObject
    from openstitch.engine.pro_tools import import_svg
    svg = tmp_path / "e.svg"
    svg.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" xmlns:inkstitch="http://inkstitch.org/namespace" '
        'width="100mm" height="100mm" viewBox="0 0 100 100">'
        '<path d="M 10 50 L 50 50 M 10 53 L 50 53" fill="none" stroke="#c00" stroke-width="0.3" '
        'inkstitch:satin_column="True" inkstitch:satin_method="e_stitch" inkstitch:zigzag_spacing_mm="2"/>'
        '</svg>', encoding="utf-8")
    d = import_svg(str(svg), target_width_mm=None, stroke_as_column=True)
    assert not [o for o in d.objects if isinstance(o, SatinObject)]
    st = [o for o in d.objects if isinstance(o, StitchesObject)]
    assert len(st) == 1
    pts = [p for r in st[0].runs(None) for p in r]
    assert len(pts) == 3 * 21   # 40 mm / 2 mm -> 21 Paare, je drei Einstiche
    ys = sorted({round(p[1], 1) for p in pts})
    assert len(ys) == 2 and abs(ys[1] - ys[0] - 3.0) < 0.05
    a0, b0, a1, a2 = pts[0], pts[1], pts[2], pts[3]
    assert a0 == a1 and abs(b0[1] - a0[1]) > 2.9 and abs(a2[0] - a0[0] - 2.0) < 0.05
    d.build_plan()


def test_svg_import_e_stitch_copies_share_the_file_budget(tmp_path):
    """Viele <use>-Kopien einer E-Stich-Säule: das Datei-Budget greift, statt endlos Stiche zu erzeugen."""
    import pytest
    from openstitch.engine import pro_tools
    from openstitch.engine.pro_tools import import_svg
    uses = "".join(f'<use href="#e" x="0" y="{i * 0.01}"/>' for i in range(400))
    svg = tmp_path / "many.svg"
    svg.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" xmlns:inkstitch="http://inkstitch.org/namespace" '
        'width="1000mm" height="100mm" viewBox="0 0 1000 100"><defs>'
        '<path id="e" d="M 0 50 L 1000 50 M 0 53 L 1000 53" fill="none" stroke="#c00" stroke-width="0.3" '
        'inkstitch:satin_column="True" inkstitch:satin_method="e_stitch" inkstitch:zigzag_spacing_mm="0.3"/>'
        '</defs>' + uses + '</svg>', encoding="utf-8")
    assert 400 * 3 * 3000 > pro_tools._SVG_MAX_RIPPLE_POINTS
    with pytest.raises(ValueError):
        import_svg(str(svg), target_width_mm=None, stroke_as_column=True)


def test_meander_fill_is_one_simple_line_inside_and_imported_from_inkstitch(tmp_path):
    """Mäanderfüllung: eine geschlossene Linie ohne Kreuzung, ganz in der Fläche, gleichmässig
    verteilt; Ink/Stitch „meander fill“ wird zu diesem Muster (mit Zickzack-Breite)."""
    from shapely.geometry import Point, box
    from openstitch.core.design import FillObject
    from openstitch.engine.fill import fill_runs, meander_fill_runs
    from openstitch.engine.pro_tools import import_svg
    g = Point(0, 0).buffer(25).difference(box(-4, -30, 4, 0))
    runs = meander_fill_runs(g, 2.0, 2.5, start=(0, 25))
    assert len(runs) == 1
    line = LineString(runs[0])
    assert line.is_simple and g.buffer(0.05).contains(line)
    assert line.buffer(1.5).intersection(g).area / g.area > 0.85   # keine grossen Löcher
    assert meander_fill_runs(g, 2.0, 2.5, start=(0, 25)) == runs     # gleiche Form, gleiche Linie
    zz = meander_fill_runs(g, 2.0, 2.5, zigzag_width=3.0)
    assert sum(len(r) for r in zz) > 3 * len(runs[0])
    assert fill_runs(box(0, 0, 40, 1.4), 0, 2.0, 2.5, "maeander")    # zu schmal: normale Füllung
    svg = tmp_path / "m.svg"
    svg.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" xmlns:inkstitch="http://inkstitch.org/namespace" '
        'width="60mm" height="60mm" viewBox="0 0 60 60"><path d="M 5 5 H 55 V 55 H 5 Z" fill="#c00" '
        'inkstitch:fill_method="meander_fill" inkstitch:meander_scale_percent="80" '
        'inkstitch:zigzag_width_mm="4"/></svg>', encoding="utf-8")
    d = import_svg(str(svg), target_width_mm=None)
    fo = d.objects[0]
    assert isinstance(fo, FillObject) and fo.pattern == "maeander" and abs(fo.spacing - 1.0) < 1e-6
    from openstitch.core.design import object_from_dict
    assert fo.zigzag_width == 4.0 and object_from_dict(fo.to_dict()).zigzag_width == 4.0
    d.build_plan()


def test_svg_import_inkstitch_stop_after_keeps_applique_steps(tmp_path):
    """Ink/Stitch „Stopp danach“ (Applikation): Platzierungslinie, Halt, Heftstich, Halt, Satin –
    auch in gleicher Farbe je ein eigener Block (= Farbwechsel/Stopp im Maschinenformat), und das
    Sortieren nach Farben schiebt nichts über einen Halt."""
    from openstitch.core.design import object_from_dict
    from openstitch.engine.pro_tools import import_svg
    svg = tmp_path / "app.svg"
    svg.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" xmlns:inkstitch="http://inkstitch.org/namespace" '
        'width="100mm" height="100mm" viewBox="0 0 100 100">'
        '<circle cx="50" cy="50" r="20" fill="none" stroke="#c00" stroke-width="0.3" inkstitch:stop_after="True"/>'
        '<circle cx="50" cy="50" r="20" fill="none" stroke="#c00" stroke-width="0.3" inkstitch:stop_after="True"/>'
        '<path d="M 30 50 A 20 20 0 1 0 70 50 A 20 20 0 1 0 30 50 M 33 50 A 17 17 0 1 0 67 50 A 17 17 0 1 0 33 50" '
        'fill="none" stroke="#c00" stroke-width="0.3" inkstitch:satin_column="True"/>'
        '<circle cx="80" cy="80" r="5" fill="#c00"/>'
        '</svg>', encoding="utf-8")
    d = import_svg(str(svg), target_width_mm=None, stroke_as_column=True, optimize_colors=True)
    assert [o.stop_after for o in d.objects][:2] == [True, True]
    assert not any(o.stop_after for o in d.objects[2:])
    assert object_from_dict(d.objects[0].to_dict()).stop_after
    plan = d.build_plan()
    assert len(plan.blocks) == 3   # alles Rot, aber zwei Halte: drei Blöcke
    assert all(b.thread.hex == plan.blocks[0].thread.hex for b in plan.blocks)
