"""Passer-Test: trennt Schrittverlust der Maschine von Stoffverzug.

Ablauf (eine Nadel, keine Schnittbefehle, ohne Unterlage und Zugausgleich, zentriert auf 0/0):

1. Fadenkreuz 60 × 60 mm aus Steppstich
2. vier 10-mm-Quadrate in den Ecken (Füllung), jedes mit Steppstich-Rahmen davor und danach
3. lange Sprünge (> 50 mm) in X und Y, hin und zurück
4. dasselbe Fadenkreuz noch einmal, deckungsgleich

Variante „B“ stickt Quadrate und Sprünge in umgekehrter Reihenfolge.

Auswertung: Liegen die beiden Kreuze bzw. Rahmen auf doppeltem Vlies oder festem Stoff
versetzt, verliert die Maschine Schritte (Pantograph, Rahmenhalter). Nur auf Strick versetzt:
der Stoff verzieht sich im Rahmen.
"""
from __future__ import annotations

from ..core.stitchplan import Cmd, ColorBlock, Stitch, StitchPlan, Thread
from ..engine.geom import Pt
from ..engine.running import running_stitch

CROSS = 30.0      # halbe Kreuzlänge (60 mm)
SQ = 10.0         # Quadratseite
SQ_C = 37.0       # Quadratmitte (Quadrate reichen bis 42 mm → Motiv 84 × 84 mm)
RUN = 2.5         # Steppstichlänge
FILL_ROW = 0.4    # Reihenabstand der Füllung
FILL_ST = 3.5     # max. Stichlänge in der Füllung


def _square_ring(cx: float, cy: float) -> list[Pt]:
    h = SQ / 2
    return [(cx - h, cy - h), (cx + h, cy - h), (cx + h, cy + h), (cx - h, cy + h), (cx - h, cy - h)]


def _square_fill(cx: float, cy: float) -> list[Pt]:
    """Tatami-artige Füllung (waagrechte Reihen, Stiche ≤ FILL_ST), ohne Zugausgleich."""
    h = SQ / 2
    pts: list[Pt] = []
    n = int(round(SQ / FILL_ROW))
    for r in range(n + 1):
        y = cy - h + r * SQ / n
        xs = [cx - h, cx + h] if r % 2 == 0 else [cx + h, cx - h]
        k = int(-(-SQ // FILL_ST))
        row = [(xs[0] + (xs[1] - xs[0]) * i / k, y) for i in range(k + 1)]
        # Einstiche Reihe für Reihe versetzen (kein Graben im Stoff)
        if r % 3 == 1:
            row = [row[0]] + [(x + (xs[1] - xs[0]) / k / 3, y) for x, _ in row[1:-1]] + [row[-1]]
        pts.extend(row if not pts else row)
    return pts


def _cross() -> list[list[Pt]]:
    return [running_stitch([(-CROSS, 0.0), (CROSS, 0.0)], RUN),
            running_stitch([(0.0, -CROSS), (0.0, CROSS)], RUN)]


def registration_plan(variant: str = "A", thread: Thread | None = None) -> StitchPlan:
    thread = thread or Thread((240, 240, 240), "Weiss")
    block = ColorBlock(thread)
    st = block.stitches

    def jump(p: Pt):
        st.append(Stitch(p[0], p[1], Cmd.JUMP))

    def sew(pts: list[Pt], lock: bool = True):
        if not st or (st[-1].x, st[-1].y) != tuple(pts[0]):
            jump(pts[0])
        if lock and len(pts) > 1:
            # kurze Vernähung auf der Linie (vor-zurück-vor)
            a, b = pts[0], pts[1]
            m = (a[0] + (b[0] - a[0]) * 0.4, a[1] + (b[1] - a[1]) * 0.4)
            for q in (m, a):
                st.append(Stitch(q[0], q[1]))
        for q in pts[1:]:
            st.append(Stitch(q[0], q[1]))
        if lock and len(pts) > 1:
            a, b = pts[-1], pts[-2]
            m = (a[0] + (b[0] - a[0]) * 0.4, a[1] + (b[1] - a[1]) * 0.4)
            for q in (m, a):
                st.append(Stitch(q[0], q[1]))

    corners = [(-SQ_C, -SQ_C), (SQ_C, -SQ_C), (SQ_C, SQ_C), (-SQ_C, SQ_C)]
    jumps = [(-SQ_C, -SQ_C), (SQ_C, -SQ_C), (-SQ_C, -SQ_C), (-SQ_C, SQ_C), (-SQ_C, -SQ_C),
             (SQ_C, SQ_C), (-SQ_C, -SQ_C)]           # 74 mm in X, in Y und diagonal, hin und zurück

    def squares(order):
        for c in order:
            sew(running_stitch(_square_ring(*c), RUN))
            sew(_square_fill(*c))
            sew(running_stitch(_square_ring(*c), RUN))

    def long_jumps():
        for p in jumps:
            jump(p)

    for line in _cross():
        sew(line)
    if variant.upper() == "B":
        long_jumps()
        squares(list(reversed(corners)))
    else:
        squares(corners)
        long_jumps()
    for line in _cross():
        sew(line)
    plan = StitchPlan()
    plan.blocks.append(block)
    return plan


def write_registration_test(path: str, variant: str = "A") -> StitchPlan:
    """Passer-Test als Datei schreiben (EXP/DST/PES … nach Endung). Ohne Schnittbefehle."""
    from ..io.formats import export_plan
    plan = registration_plan(variant)
    export_plan(plan, path)
    return plan
