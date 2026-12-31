"""Regeln aus der Auswertung der Ink/Stitch-Profischriften (tools/profi_testset)."""
import math

from shapely.geometry import Polygon

from openstitch.engine import satin as S


def _diag_stroke():
    # schräger Strich (≈ 55°), oben und unten waagrecht abgeschnitten wie bei X, V, Z
    return Polygon([(0, 20), (4, 20), (14, 0), (10, 0)])


def test_end_cut_dreht_stiche_an_gerader_endkante():
    res = S.satin_runs(_diag_stroke(), 0.4, 0.0, 7.0, False, None, glyph_template="off")
    pts = [p for r in res.runs for p in r]
    # Stiche nahe der unteren Endkante (y > 18.5) sollen nahezu waagrecht liegen
    near = [(a, b) for a, b in zip(pts, pts[1:]) if a[1] > 18.5 and b[1] > 18.5 and math.dist(a, b) > 1.5]
    assert near
    ang = [abs(math.degrees(math.atan2(b[1] - a[1], b[0] - a[0]))) % 180 for a, b in near]
    dev = sorted(min(x, 180 - x) for x in ang)
    assert dev[len(dev) // 2] < 15


def test_end_cut_aus_bei_runder_endung():
    # runde Enden: keine Drehung (Profis bleiben dort senkrecht)
    from shapely.geometry import LineString
    g = LineString([(0, 0), (10, 14)]).buffer(1.6)
    arr = [(0.0, 0.0)]
    br = S.Branch(pts=[(0.0, 0.0), (5.0, 7.0), (10.0, 14.0)], hw=[1.6, 1.6, 1.6], leaf_start=True, leaf_end=True)
    import numpy as np
    arr = np.array([(t * 10, t * 14) for t in np.linspace(0, 1, 40)])
    assert S._end_cut_devs(g, arr, br) is None


def test_end_cut_abschaltbar(monkeypatch):
    monkeypatch.setattr(S, "END_ALIGN", False)
    import numpy as np
    arr = np.array([(t * 10, t * 20) for t in np.linspace(0, 1, 40)])
    br = S.Branch(pts=[(0.0, 0.0), (10.0, 20.0)], hw=[2.0, 2.0], leaf_start=True, leaf_end=True)
    assert S._end_cut_devs(_diag_stroke(), arr, br) is None

def test_melco_dichte_nach_breite():
    """Schmale Säulen lockerer, breite dichter (Melco-Fabric-Styles); 'konstant' bleibt bei spacing."""
    import statistics
    from shapely.geometry import box
    from openstitch.engine.satin import satin_runs, auto_underlay_style

    def gap(w, group):
        r = satin_runs(box(0, 0, 20, w), 0.4, 0.0, 7.0, underlay=False, density_group=group)
        xs = sorted(p[0] for run in r.runs for p in run if p[1] < w / 2)
        return statistics.median([b - a for a, b in zip(xs, xs[1:]) if b - a > 0.05])

    assert abs(gap(1.0, "woven") - 0.47) < 0.02
    assert abs(gap(5.0, "woven") - 0.36) < 0.02
    assert gap(1.0, "heavy") < gap(1.0, "woven")
    assert abs(gap(1.0, None) - 0.40) < 0.02
    assert auto_underlay_style(1.5, "woven") == "mitte"
    assert auto_underlay_style(1.5, "heavy") == "zickzack"
    assert auto_underlay_style(3.0, "light") == "zickzack"


def test_template_rejected_when_rungs_run_along_the_stroke():
    """Times-Bold-M: die Vorlage legte die Sprossen der dicken Diagonale fast längs zum Strich
    (dicker, unruhiger Strich). So eine Vorlage wird verworfen, das Skelett übernimmt."""
    from openstitch.engine.glyph_template import MIN_RUNG_ANGLE, _min_rung_angle
    across = [((0.0, y), (-1.0, y), (1.0, y)) for y in [i * 0.4 for i in range(30)]]
    along = [((0.0, y), (-0.3, y - 2.0), (0.3, y + 2.0)) for y in [i * 0.4 for i in range(30)]]
    assert _min_rung_angle([across]) > 85
    assert _min_rung_angle([across, along]) < MIN_RUNG_ANGLE
    assert _min_rung_angle([along[:10]]) == 90.0  # kurze Säulen (Serifen, Fächer) zählen nicht


def test_fill_under_column_end_has_no_bare_gap():
    """Eine Säule endet flach. Ihre Fläche (für das Aussparen der Füllung darunter) darf keine
    runde Kappe haben, sonst bleibt hinter dem Säulenende ein Halbkreis nackter Stoff."""
    from shapely.geometry import LineString, box
    from shapely.ops import unary_union
    from openstitch.core.design import ColumnObject, Design, FillObject, Thread
    from openstitch.core.stitchplan import Cmd
    d = Design()
    d.objects.append(FillObject(Thread((200, 30, 30), "r"), geom=box(-20, -10, 20, 10)))
    d.objects.append(ColumnObject(Thread((20, 20, 200), "b"), geom=LineString([(-30, 0), (0, 0)]), width=5.0))
    segs = []
    for b in d.build_plan().blocks:
        for a, c in zip(b.stitches, b.stitches[1:]):
            if c.cmd == Cmd.STITCH:
                segs.append(LineString([(a.x, a.y), (c.x, c.y)]).buffer(0.2))
    probe = box(0.3, -2.0, 2.4, 2.0)
    assert unary_union(segs).intersection(probe).area / probe.area > 0.97


def test_contour_fill_starts_at_entry_and_ends_at_next_object():
    """Konturfüllung: äusserster Ring beginnt beim Einstieg; folgt gleich ein Objekt derselben
    Farbe, läuft sie von innen nach aussen und endet am Rand bei diesem Objekt (kein Sprung)."""
    from shapely.geometry import LineString, Point
    from openstitch.core.design import Design, FillObject, RunObject
    from openstitch.core.stitchplan import Thread
    from openstitch.engine.fill import contour_fill_runs
    red = Thread((204, 0, 0), "Rot")
    g = Point(0, 0).buffer(10)
    rs = contour_fill_runs(g, 0.6, 2.5, start=(0, -10))
    assert Point(rs[0][0]).distance(Point(0, -10)) < 1.0
    f = FillObject(red, geom=g, pattern="kontur", underlay=False)
    nxt = RunObject(red, geom=LineString([(10.5, 0), (20, 0)]), keep_direction=True)
    f._exit_hint = Design._exit_hint(f, [nxt])
    assert f._exit_hint == (10.5, 0.0)
    runs = f.runs((0, -10))
    assert Point(runs[-1][-1]).distance(Point(10.5, 0)) < 1.5


def test_circular_fill_starts_at_the_entry():
    """Kreisfüllung beginnt beim Einstieg (vorher am entferntesten Punkt vom nächsten Objekt, dann
    lief der Weg dorthin oft als Sprung) und endet nie weiter weg vom nächsten Objekt als ohne."""
    from shapely.geometry import LineString, Point, box
    from openstitch.core.design import Design, FillObject, RunObject
    from openstitch.core.stitchplan import Thread
    red = Thread((204, 0, 0), "Rot")
    g = box(0, 0, 30, 12)
    nxt = RunObject(red, geom=LineString([(-1, 6), (-10, 6)]), keep_direction=True)
    for entry in ((15, 13), (31, 6)):
        f = FillObject(red, geom=g, pattern="kreis", underlay=False, radial_center=(15, 6))
        plain = f.runs(entry)
        f._exit_hint = Design._exit_hint(f, [nxt])
        runs = f.runs(entry)
        assert Point(runs[0][0]).distance(Point(entry)) <= Point(plain[0][0]).distance(Point(entry)) + 0.5 or \
            Point(runs[0][0]).distance(Point(entry)) < 3.0
        assert Point(runs[-1][-1]).distance(Point(-1, 6)) <= Point(plain[-1][-1]).distance(Point(-1, 6)) + 0.5
