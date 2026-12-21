"""Zusätzliche, praxisnahe Testdesigns für das Industrie-Audit (Logos, Schrift, schwierige Säulen)."""
from __future__ import annotations

import math
import os

from shapely.geometry import LineString, Point, Polygon, box

from openstitch.core.design import ColumnObject, Design, FillObject, RunObject, SatinObject
from openstitch.core.stitchplan import Thread
from openstitch.text import TextObject

NAVY = Thread((20, 40, 110), "Navy")
RED = Thread((200, 30, 30), "Rot")
GOLD = Thread((235, 180, 30), "Gold")
WHITE = Thread((245, 245, 245), "Weiss")
GREEN = Thread((30, 150, 70), "Grün")

SERIF = next((p for p in (r"C:\Windows\Fonts\timesbd.ttf", r"C:\Windows\Fonts\georgiab.ttf",
                          "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf") if os.path.exists(p)), "")


def _d(*objs, name="x"):
    return Design(name=name, objects=list(objs))


def _leaf(length=40.0, width=14.0, n=60):
    top = [(-length / 2 + length * i / n, width / 2 * math.sin(math.pi * i / n)) for i in range(n + 1)]
    bot = [(x, -y) for x, y in reversed(top[1:-1])]
    return Polygon(top + bot)


def _taper(length=50.0, w0=1.0, w1=6.0, n=50):
    up, dn = [], []
    for i in range(n + 1):
        t = i / n
        x = -length / 2 + length * t
        yc = 8 * math.sin(t * math.pi)
        w = w0 + (w1 - w0) * math.sin(t * math.pi)
        up.append((x, yc + w / 2))
        dn.append((x, yc - w / 2))
    return Polygon(up + dn[::-1])


def _s_curve(r=9.0, w=5.0):
    a = [(r * math.cos(t / 40 * math.pi), r * math.sin(t / 40 * math.pi) - r) for t in range(0, 41)]
    b = [(-r * math.cos(t / 40 * math.pi), r - r * math.sin(t / 40 * math.pi)) for t in range(0, 41)]
    return LineString(a + b[1:]).buffer(w / 2, cap_style=2)


def _dumbbell():
    return Point(-18, 0).buffer(10).union(Point(18, 0).buffer(10)).union(box(-18, -2.5, 18, 2.5))


def designs():
    out = {
        "text_treemont_10": lambda: _d(TextObject(NAVY, text="TREEMONT", height=10.0)),
        "text_treemont_25": lambda: _d(TextObject(NAVY, text="Treemont", height=25.0)),
        "satin_taper": lambda: _d(SatinObject(RED, geom=_taper())),
        "satin_s_tight": lambda: _d(SatinObject(NAVY, geom=_s_curve())),
        "satin_9mm": lambda: _d(SatinObject(GOLD, geom=LineString([(-30, 0), (30, 0)]).buffer(4.5, cap_style=2))),
        "satin_leaf": lambda: _d(SatinObject(GREEN, geom=_leaf())),
        "column_circle": lambda: _d(ColumnObject(RED, geom=Point(0, 0).buffer(20).exterior, width=3.0)),
        "fill_dumbbell": lambda: _d(FillObject(NAVY, geom=_dumbbell(), angle=0)),
        "fill_leaf_radial": lambda: _d(FillObject(GREEN, geom=_leaf(50, 30), direction="radial")),
        "badge_fill_satin_border": lambda: _d(
            FillObject(NAVY, geom=box(-30, -20, 30, 20), angle=45),
            SatinObject(GOLD, geom=box(-31.5, -21.5, 31.5, 21.5).difference(box(-28.5, -18.5, 28.5, 18.5))),
            TextObject(WHITE, text="TEAM", height=12.0)),
        "logo_circle_run_outline": lambda: _d(
            FillObject(RED, geom=Point(0, 0).buffer(20), angle=30),
            RunObject(NAVY, geom=Point(0, 0).buffer(20).exterior, repeats=1)),
    }
    if SERIF:
        out["text_serif_12"] = lambda: _d(TextObject(NAVY, text="TREEMONT", height=12.0, font=SERIF))
    return out
