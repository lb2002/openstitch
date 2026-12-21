"""Industrie-Regeln aus den Probesticks Dez. 2026 (TREEMONT v12/v13, Stage Life v5, Ahornblatt).

- kleine Schrift als einfache Linie mit langen Stichen (statt vieler kurzer)
- möglichst wenig Fadenschnitte (eine Farbe: keiner bis zum Schluss)
- Stoff + Vlies bestimmen Dichte, Unterlage, Zugausgleich
- Füllung: Wege verdeckt, nichts ausserhalb der Form, Spitzen ohne Überlauf
- Ink/Stitch-Schriften als Vorlage (Säulen, Wege, Reihenfolge aus der Schrift)
"""
import json
import math
import os

import pytest
from shapely.geometry import LineString, Point, Polygon, box

from openstitch.core.design import Design, FillObject, SatinObject
from openstitch.core.fabric import stitch_profile
from openstitch.core.stitchplan import Cmd, Thread
from openstitch.engine.geom import adaptive_run, sharp_tips, tip_safe_grow
from openstitch.text import TextObject

BLACK = Thread((0, 0, 0))


# --------------------------------------------------------------- Steppstich mit Toleranz
def test_adaptive_run_lange_stiche_auf_geraden():
    pts = adaptive_run([(0, 0), (20, 0)], max_len=4.0)
    seg = [math.dist(a, b) for a, b in zip(pts, pts[1:])]
    assert max(seg) <= 4.0 + 1e-6
    assert min(seg) > 3.5  # gleichmässig, keine Kurzstiche
    assert pts[0] == (0, 0) and pts[-1] == (20, 0)


def test_adaptive_run_behaelt_ecken_und_folgt_boegen():
    corner = [(0, 0), (10, 0), (10, 10)]
    pts = adaptive_run(corner, max_len=4.0)
    assert any(math.dist(p, (10, 0)) < 1e-6 for p in pts)
    arc = [(5 * math.cos(t / 40 * math.pi), 5 * math.sin(t / 40 * math.pi)) for t in range(41)]
    pts = adaptive_run(arc, max_len=4.0, tol=0.15)
    line = LineString(arc)
    for a, b in zip(pts, pts[1:]):
        mid = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
        assert line.distance(Point(mid)) <= 0.2


def test_kleine_schrift_einfache_linie_mit_langen_stichen():
    t = TextObject(BLACK, text="EST. 2021", height=3.5)
    assert t.is_run and t.run_repeats == 0
    runs = t.runs()
    seg = [math.dist(a, b) for r in runs for a, b in zip(r, r[1:])]
    assert max(seg) <= 4.0 + 1e-6
    # früher > 200 Stiche (alle ~1 mm), jetzt eine Linie mit Toleranz
    assert sum(len(r) for r in runs) < 150


# --------------------------------------------------------------- Fadenschnitte
def _two_blocks(policy):
    d = Design()
    d.settings.trim_policy = policy
    d.objects.append(FillObject(BLACK, geom=box(0, 0, 10, 10)))
    d.objects.append(FillObject(BLACK, geom=box(30, 0, 40, 10)))
    return d.build_plan()


def test_eine_farbe_kein_schnitt_bis_zum_schluss():
    plan = _two_blocks("minimal")
    trims = [s for s in plan.blocks[0].stitches if s.cmd == Cmd.TRIM]
    assert len(trims) == 1  # nur der Endschnitt
    assert plan.blocks[0].stitches[-1].cmd == Cmd.TRIM


def test_trim_policy_alle_schneidet_lange_wege():
    plan = _two_blocks("alle")
    trims = [s for s in plan.blocks[0].stitches if s.cmd == Cmd.TRIM]
    assert len(trims) >= 2


# --------------------------------------------------------------- Stoff & Vlies
def test_ohne_vlies_lockerer_und_leichte_unterlage():
    mit = stitch_profile("woven", "tearaway")
    ohne = stitch_profile("woven", "none")
    # Satin lockerer (hat gezogen), Füllung nicht (Ahornblatt war gut, darf dichter sein)
    assert ohne.satin_density_factor > mit.satin_density_factor
    assert ohne.density_factor == mit.density_factor
    assert ohne.underlay == "light"
    assert ohne.satin_max < mit.satin_max or ohne.satin_max <= 6.5
    strick = stitch_profile("jersey", "none")
    assert strick.satin_density_factor >= 1.15


def test_vlies_wirkt_auch_auf_text():
    def stitches(stab):
        d = Design()
        d.stabilizer = stab
        d.objects.append(TextObject(BLACK, text="HI", height=20.0, mode="satin"))
        return d.build_plan().stitch_count
    assert stitches("none") < stitches("cutaway")


# --------------------------------------------------------------- Füllung
def _star():
    pts = []
    for i in range(10):
        r = 30 if i % 2 == 0 else 12
        a = math.pi / 2 + i * math.pi / 5
        pts.append((r * math.cos(a), -r * math.sin(a)))
    return Polygon(pts)


def test_fuellung_bleibt_in_der_form():
    """Weder Reihenwechsel der Unterlage noch Wege dürfen über eine Bucht laufen."""
    d = Design()
    d.objects.append(FillObject(BLACK, geom=_star(), angle=10))
    plan = d.build_plan()
    g = _star().buffer(0.3)
    st = plan.blocks[0].stitches
    out = 0.0
    for a, b in zip(st, st[1:]):
        if b.cmd != Cmd.STITCH:
            continue
        if not g.contains(Point((a.x + b.x) / 2, (a.y + b.y) / 2)):
            out += math.dist((a.x, a.y), (b.x, b.y))
    assert out < 1.0


def test_spitzen_ohne_ueberlauf():
    star = _star()
    tips = sharp_tips(star, max_deg=75)
    assert len(tips) == 5
    grown = tip_safe_grow(star, 0.4, 0.0, max_deg=75)
    for t in tips:
        # an der Spitze kein Zuschlag, dazwischen schon
        assert grown.exterior.distance(Point(t)) < 0.05 or not grown.contains(Point(t).buffer(0.3))
    assert grown.area > star.area


def test_grosse_flaechen_etwas_lockerer():
    assert FillObject.size_density_factor(box(0, 0, 20, 20)) == 1.0
    assert 1.04 < FillObject.size_density_factor(box(0, 0, 200, 200)) <= 1.05


# --------------------------------------------------------------- Ink/Stitch-Schriften
_SVG = """<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" xmlns:inkscape="http://www.inkscape.org/namespaces/inkscape"
     xmlns:sodipodi="http://sodipodi.sourceforge.net/DTD/sodipodi-0.dtd"
     xmlns:inkstitch="http://inkstitch.org/namespace" viewBox="0 0 100 100" width="100" height="100">
  <sodipodi:namedview>
    <sodipodi:guide position="0,0" orientation="0,1" inkscape:label="baseline"/>
    <sodipodi:guide position="0,80" orientation="0,1" inkscape:label="caps"/>
  </sodipodi:namedview>
  <g inkscape:groupmode="layer" inkscape:label="GlyphLayer-I" style="display:none">
    <path d="M 10,20 L 30,20" style="display:none;fill:none;stroke:#000"/>
    <path d="M 10,100 L 10,20 M 5,60 L 25,60 M 20,100 L 20,20 M 5,90 L 25,90"
          inkstitch:satin_column="True" style="fill:none;stroke:#000"/>
    <path d="M 20,20 L 40,20" inkstitch:running_stitch_length_mm="2" style="fill:none;stroke:#000"/>
  </g>
</svg>"""


@pytest.fixture
def mini_font(tmp_path, monkeypatch):
    from openstitch import inkstitch_fonts as ink
    root = tmp_path / "fonts"
    f = root / "mini"
    f.mkdir(parents=True)
    (f / "font.json").write_text(json.dumps({
        "name": "Mini", "units_per_em": 100, "leading": 100, "horiz_adv_x_default": 40,
        "horiz_adv_x_space": 30, "horiz_adv_x": {"I": 40}, "kerning_pairs": {"I I": -5},
        "default_variant": "→"}), encoding="utf-8")
    (f / "→.svg").write_text(_SVG, encoding="utf-8")
    monkeypatch.setenv("OPENSTITCH_INKSTITCH_FONTS", str(root))
    ink._font_dirs.cache_clear()
    ink.load_font.cache_clear()
    yield "inkstitch:mini"
    ink._font_dirs.cache_clear()
    ink.load_font.cache_clear()


def test_inkstitch_schrift_wird_gefunden_und_gemessen(mini_font):
    from openstitch import inkstitch_fonts as ink
    assert ink.list_inkstitch_fonts()["Ink/Stitch · Mini"] == mini_font
    f = ink.load_font(mini_font)
    assert f.baseline_y == pytest.approx(100.0)
    assert f.cap_units == pytest.approx(80.0)
    kinds = [e.kind for e in f.glyphs["I"].elements]
    assert kinds == ["satin", "run"]  # ausgeblendete Hilfslinie ignoriert


def test_inkstitch_schienen_und_sprossen_in_beliebiger_reihenfolge(mini_font):
    from openstitch import inkstitch_fonts as ink
    e = ink.load_font(mini_font).glyphs["I"].elements[0]
    r0, r1, rungs = ink._split_rails(e.paths)
    xs = sorted({round(r0[0][0]), round(r1[0][0])})
    assert xs == [10, 20] and len(rungs) == 2


def test_inkstitch_text_stickt_saeulen_im_profil(mini_font):
    t = TextObject(BLACK, text="II", font=mini_font, height=16.0)
    d = Design()
    d.objects.append(t)
    plan = d.build_plan()
    pts = [(s.x, s.y) for s in plan.blocks[0].stitches if s.cmd == Cmd.STITCH]
    ys = [p[1] for p in pts]
    # Versalhöhe 16 mm: Säule von y=-16 bis 0 (plus Zugausgleich)
    assert -17.0 < min(ys) < -15.0 and -0.5 < max(ys) < 1.0
    # Melco-Dichte statt der 0.3 mm aus der Schrift: Säulenbreite 2 mm → ~0.40 mm
    assert 60 < len(pts) < 400
    # eine Farbe: nur der Endschnitt
    assert plan.trim_count == 1


# --------------------------------------------------------------- Runde 2 (Nachmittag)
def test_export_rundet_absolut_ohne_drift(tmp_path):
    """VP3/PES bilden Deltas: ungerundete Werte liessen den Fehler über tausende Stiche wachsen."""
    from openstitch.analysis.roundtrip import check_format
    from openstitch.analysis import corpus
    plan = corpus.build("stack_badge").build_plan()
    for ext in ("vp3", "pes", "dst"):
        r = check_format(plan, ext)
        assert r.ok, (ext, r.problems)
        assert r.max_error_mm <= 0.08, (ext, r.max_error_mm)


def test_jackenruecken_mehr_zugausgleich():
    assert FillObject.size_pull_factor(box(0, 0, 100, 100)) == pytest.approx(1.0)
    assert FillObject.size_pull_factor(box(0, 0, 220, 220)) == pytest.approx(2.0)
    assert 1.0 < FillObject.size_pull_factor(box(0, 0, 170, 300)) < 2.0


def test_satin_dichte_vom_nutzer_bleibt_vlies_wird_gedeckelt():
    from openstitch.engine.satin import MAX_SATIN_SPACING, melco_spacing, table_spacing
    base = melco_spacing(3.0, "woven")
    # ohne Vlies (lockern ×1.3): höchstens bis MAX_SATIN_SPACING
    assert table_spacing(3.0, "woven", 1.0, 1.3) == pytest.approx(min(base * 1.3, max(base, MAX_SATIN_SPACING)))
    # bewusst locker gestellt (0.8 mm statt 0.4): bleibt
    assert table_spacing(3.0, "woven", 2.0, 1.0) == pytest.approx(base * 2.0)
    # dichter machen geht immer
    assert table_spacing(3.0, "woven", 1.0, 0.8) == pytest.approx(base * 0.8)


def test_weg_zum_naechsten_objekt_liegt_unter_dem_was_noch_kommt():
    """Zwei Satinsäulen auf einer Fläche gleicher Farbe: der Weg zwischen ihnen soll unter der
    noch folgenden Fläche liegen, nicht oben auf Fertigem (und ohne Schnitt)."""
    d = Design()
    d.objects.append(SatinObject(BLACK, geom=box(0, 0, 3, 20)))
    d.objects.append(SatinObject(BLACK, geom=box(15, 0, 18, 20)))
    d.objects.append(FillObject(BLACK, geom=box(-2, -2, 20, 22)))
    plan = d.build_plan()
    assert plan.trim_count == 1


def test_vorlagen_saeule_ragt_nicht_neben_den_buchstaben():
    """Arial Bold „R“ 10 mm: die Fuss-Säule der Vorlage stand 2 mm neben dem Stamm."""
    t = TextObject(BLACK, text="R", height=10.0)
    d = Design()
    d.objects.append(t)
    plan = d.build_plan()
    g = t.world_geom().buffer(0.6)
    st = plan.blocks[0].stitches
    for a, b in zip(st, st[1:]):
        if b.cmd != Cmd.STITCH:
            continue
        mid = Point((a.x + b.x) / 2, (a.y + b.y) / 2)
        assert g.contains(mid), (a, b)


def test_breite_satinsaeule_mehr_zugausgleich():
    from openstitch.engine.satin import satin_runs, wide_pull
    assert wide_pull(4.0) == 0.0 and wide_pull(13.0) == pytest.approx(0.16)
    g = LineString([(-30, 0), (30, 0)]).buffer(6.5, cap_style=2)
    pts = [p for r in satin_runs(g, pull_comp=0.15, underlay=False).runs for p in r]
    ys = [abs(p[1]) for p in pts if abs(p[0]) < 20]
    # Kante: 6.5 + 0.15 + 0.16 je Seite
    assert max(ys) == pytest.approx(6.81, abs=0.08)


def test_schrift_auf_fuellung_leichte_unterlage():
    """Text auf einer Füllung: die Füllung hält den Stoff schon, oben nur leichte Unterlage."""
    def count(with_fill):
        d = Design()
        if with_fill:
            d.objects.append(FillObject(Thread((0, 0, 128)), geom=box(-90, -60, 90, 20)))
        t = TextObject(BLACK, text="TEAM", height=45.0)  # Striche > 4 mm: sonst Kante+Zickzack
        d.objects.append(t)
        plan = d.build_plan()
        return t._on_fill, sum(1 for s in plan.blocks[-1].stitches if s.cmd == Cmd.STITCH)
    on, n_on = count(True)
    off, n_off = count(False)
    assert on and not off
    assert n_on < n_off
