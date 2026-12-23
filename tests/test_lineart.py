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
