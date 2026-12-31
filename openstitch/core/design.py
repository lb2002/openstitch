"""Design-Objekte (editierbar, parametrisch) und Aufbau des Stichplans."""
from __future__ import annotations

import copy
import json
import math
from dataclasses import dataclass, field
from typing import Any

from shapely import affinity, wkt
from shapely.geometry import LineString, MultiLineString, MultiPolygon, Point, Polygon, box
from shapely.ops import unary_union

from ..engine.fill import fill_runs, join_covered_runs, radial_sectors
from ..engine.geom import Pt, clean, dist, lines_of, main_axis_angle, polygons_of, directional_grow, tip_safe_grow
from ..engine.running import bean_stitch, running_stitch, tie_along, tie_stitches
from ..engine.satin import UNDERLAY_STYLES, satin_runs
from .fabric import StitchProfile, fabric_by_id, pull_scale, stitch_profile
from .stitchplan import Cmd, ColorBlock, Stitch, StitchPlan, Thread

KNIT_FABRICS = ("jersey", "pique", "fleece", "towel")  # Maschenware: dehnt sich unter dem Stich
HEAVY_KNITS = ("fleece", "towel")


def fabric_group(fab_id: str) -> str:
    """Stoffgruppe wie Melco-Fabric-Styles: woven (gewebt), light (Jersey/Piqué), heavy (Fleece/Frottee)."""
    if fab_id in HEAVY_KNITS:
        return "heavy"
    if fab_id in KNIT_FABRICS:
        return "light"
    return "woven"
IDENTITY = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)

KNOCKOUT_OVERLAP = 1.0      # mm: so weit läuft die Füllung unter dem Objekt darüber weiter
_COVER_BUF: list = [None]  # (Fläche, gepufferte Teile) des letzten _travel_inside
KNOCKOUT_MIN_AREA = 4.0     # mm²: kleinere verdeckte Stellen lohnen das Zerschneiden nicht


CONTEXT_ATTRS = ("_hoop_mode", "_fabric_id", "_profile", "_hoop_pc_boost", "_density_factor", "_on_fill")


def pass_context(child, parent) -> None:
    """Stoff-/Rahmen-Kontext an ein Hilfsobjekt weitergeben (z. B. Buchstaben eines Texts).

    Ohne das stickten Buchstaben im Text immer mit den Werten für gewebte Baumwolle – auch auf
    einem Hoodie ohne Vlies."""
    for a in CONTEXT_ATTRS:
        if hasattr(parent, a):
            setattr(child, a, getattr(parent, a))


def obj_profile(obj) -> StitchProfile:
    prof = getattr(obj, "_profile", None)
    if prof is None:
        prof = stitch_profile(getattr(obj, "_fabric_id", "woven"))
    return prof


def compose(m2, m1):
    """m2 ∘ m1 (zuerst m1)."""
    a1, b1, d1, e1, x1, y1 = m1
    a2, b2, d2, e2, x2, y2 = m2
    return (a2 * a1 + b2 * d1, a2 * b1 + b2 * e1,
            d2 * a1 + e2 * d1, d2 * b1 + e2 * e1,
            a2 * x1 + b2 * y1 + x2, d2 * x1 + e2 * y1 + y2)


def apply_m(m, p: Pt) -> Pt:
    a, b, d, e, x, y = m
    return (a * p[0] + b * p[1] + x, d * p[0] + e * p[1] + y)


def m_scale(f: float) -> float:
    a, b, d, e, _, _ = f
    return math.sqrt(abs(a * e - b * d))


_next_id = [1]


def _new_id() -> int:
    _next_id[0] += 1
    return _next_id[0]


@dataclass
class EmbObject:
    thread: Thread
    name: str = ""
    transform: tuple = IDENTITY
    visible: bool = True
    id: int = field(default_factory=_new_id)
    kind: str = "base"
    stop_after: bool = False  # Maschine hält nach diesem Objekt an (Applikation: Stoff auflegen/zuschneiden)

    # Parameter, die in der Eigenschaftsleiste erscheinen: (attr, Label, Typ, min, max, step)
    PARAMS = ()

    # --- Geometrie ---------------------------------------------------------
    def local_geom(self):
        raise NotImplementedError

    def world_geom(self):
        g = self.local_geom()
        if g is None or g.is_empty:
            return g
        return affinity.affine_transform(g, self.transform)

    def bounds(self):
        g = self.world_geom()
        if g is None or g.is_empty:
            return (0, 0, 0, 0)
        return g.bounds

    # --- Stiche ------------------------------------------------------------
    def runs(self, start: Pt | None = None) -> list[list[Pt]]:
        raise NotImplementedError

    def cache_key(self, start) -> str:
        d = self.to_dict()
        d.pop("name", None)
        d.pop("visible", None)
        s = None if start is None else (round(start[0], 1), round(start[1], 1))
        return json.dumps([d, s], sort_keys=True, default=str)

    # --- Serialisierung ----------------------------------------------------
    def base_dict(self) -> dict:
        d = {"kind": self.kind, "thread": self.thread.to_dict(), "name": self.name,
             "transform": list(self.transform), "visible": self.visible}
        if self.stop_after:
            d["stop_after"] = True
        return d

    def to_dict(self) -> dict:
        d = self.base_dict()
        for attr, *_ in self.PARAMS:
            d[attr] = getattr(self, attr)
        return d

    def footprint(self):
        """Fläche, die dieses Objekt mit Faden bedeckt (Polygone), oder None bei Laufstichen."""
        g = self.world_geom()
        return g if polygons_of(g) else None

    def covered_core(self):
        """Kernbereich, unter dem nichts gestickt werden muss (zwischengespeichert)."""
        key = (id(getattr(self, "geom", None)), self.transform, getattr(self, "width", None),
               getattr(self, "text", None), getattr(self, "height", None), getattr(self, "font", None))
        cached = getattr(self, "_core", None)
        if cached is None or cached[0] != key:
            fp = self.footprint()
            core = None if fp is None or fp.is_empty else fp.buffer(-KNOCKOUT_OVERLAP)
            cached = (key, None if core is None or core.is_empty else core)
            self._core = cached
        return cached[1]

    def clone(self):
        c = copy.deepcopy(self)
        c.id = _new_id()
        return c

    def snapshot(self):
        """Kopie mit gleicher id (für Undo/Redo) – so bleibt der Stich-Cache gültig."""
        return copy.deepcopy(self)


@dataclass
class FillObject(EmbObject):
    geom: Any = None
    angle: float = 45.0
    spacing: float = 0.40          # Industrie-Standard Tatami (Probestick Ahornblatt: 0.42 zu licht)
    stitch_len: float = 4.0
    pattern: str = "standard"
    underlay: bool = True
    pull_comp: float = 0.20
    knockout: bool = True
    direction: str = "fest"      # fest = ein Winkel; radial = je Lappen zur Spitze (Blatt, Blüte)
    radial_center: Any = None    # (x, y) in Objekt-Koordinaten, z. B. Stielansatz; None = automatisch
    zigzag_width: Any = None     # Mäander: als Zickzack dieser Breite sticken (Fell-Look), None = einfache Linie
    end_spacing: Any = None      # Kreisfüllung: Reihenabstand am äusseren Rand (None = wie spacing)
    kind: str = "fill"
    EXTRA_FIELDS = ("radial_center", "end_spacing", "zigzag_width")

    PARAMS = (("angle", "Stichwinkel (°)", float, -180, 180, 5),
              ("spacing", "Reihenabstand (mm)", float, 0.25, 3.0, 0.05),
              ("stitch_len", "Stichlänge (mm)", float, 1.5, 7.0, 0.1),
              ("pattern", "Muster", ["standard", "diagonal", "ziegel", "wellen", "kontur", "kreis", "maeander"], 0, 0, 0),
              ("underlay", "Unterlage", bool, 0, 0, 0),
              ("pull_comp", "Zugkompensation (mm)", float, 0.0, 1.0, 0.05),
              ("knockout", "Verdecktes nicht sticken", bool, 0, 0, 0),
              ("direction", "Stichrichtung", ["fest", "radial"], 0, 0, 0))

    def to_dict(self) -> dict:
        d = super().to_dict()
        if self.radial_center is not None:
            d["radial_center"] = [float(self.radial_center[0]), float(self.radial_center[1])]
        if self.end_spacing is not None:
            d["end_spacing"] = float(self.end_spacing)
        if self.zigzag_width:
            d["zigzag_width"] = float(self.zigzag_width)
        return d

    def _radial_sectors(self, g):
        """Teilflächen mit eigenem Stichwinkel (Adern vom Zentrum zur Spitze), in Weltkoordinaten."""
        from shapely.ops import polylabel
        out = []
        for poly in polygons_of(g):
            if self.radial_center is not None:
                a, b, d, e, xo, yo = self.transform
                cx, cy = self.radial_center
                c = (a * cx + b * cy + xo, d * cx + e * cy + yo)
            else:
                pl = polylabel(poly, 0.05)
                c = (pl.x, pl.y)
            out.extend(radial_sectors(poly, c))
        return out

    def local_geom(self):
        return self.geom

    def runs(self, start=None):
        g = self.world_geom()
        if g is None or g.is_empty:
            return []
        hidden = getattr(self, "_hidden", None)
        if hidden is not None:
            g = clean(g.difference(hidden))
            if g is None or g.is_empty:
                return []
        # Fläche praktisch null (entartete Splitter aus Importen): nichts zu sticken. Sonst wachsen
        # Zugausgleich und Reihenenden aus dem Nichts mehrere Millimeter über die Form hinaus.
        parts = [pg for pg in polygons_of(g) if pg.area > 1e-3]
        if not parts:
            return []
        if len(parts) == 1:
            g = parts[0]
        if len(parts) > 1 and self.direction != "radial":
            # Inseln einzeln fertig sticken (Unterlage + Deckstich), dann zur nächsten springen.
            # Erst alle Unterlagen und dann alle Deckstiche hiesse: zweimal über jede Lücke
            # springen, also doppelt so viele Schnitte (Industrie-Regel: ein Schnitt je Insel).
            out: list[list[Pt]] = []
            cur = start
            todo = list(parts)
            while todo:
                k = 0 if cur is None else min(range(len(todo)), key=lambda i: todo[i].distance(Point(cur)))
                rs = self._runs_for(todo.pop(k), cur)
                if rs:
                    out.extend(rs)
                    cur = rs[-1][-1]
            return out
        return self._runs_for(g, start)

    @staticmethod
    def size_density_factor(g) -> float:
        """Grosse Flächen etwas lockerer (wie Wilcom/Melco „Auto-Density nach Grösse“): auf 20 cm
        Fläche summiert sich der Zug jeder Reihe, die Kanten ziehen sich ein und der Stick wird
        brettig. Bis ~4 cm unverändert, ab ~10 cm +5 %."""
        try:
            x0, y0, x1, y1 = g.bounds
        except Exception:  # noqa: BLE001
            return 1.0
        size = min(x1 - x0, y1 - y0)
        return 1.0 + 0.05 * max(0.0, min(1.0, (size - 40.0) / 60.0))

    @staticmethod
    def size_pull_factor(g) -> float:
        """Zug summiert sich über die Reihenlänge: auf sehr grossen Flächen (Jackenrücken) ziehen
        sich die Kanten nach dem Sticken um fast 1 mm ein. Bis 12 cm unverändert, bei 22 cm doppelt."""
        try:
            x0, y0, x1, y1 = g.bounds
        except Exception:  # noqa: BLE001
            return 1.0
        size = min(x1 - x0, y1 - y0)
        return 1.0 + max(0.0, min(1.0, (size - 120.0) / 100.0))

    def _runs_for(self, g, start=None):
        spacing = self.spacing * getattr(self, "_density_factor", 1.0) * self.size_density_factor(g)
        # Winkel mit Objekt-Rotation mitdrehen
        a, b, d, e, _, _ = self.transform
        rot = math.degrees(math.atan2(d, a))
        ang = self.angle + rot
        out: list[list[Pt]] = []
        cur = start
        if self.underlay:
            # Stoff- & Rahmen-abhängige Unterlage (wie Wilcom Auto Fabric):
            # - Leder: keine dichte Gitter-Unterlage (Perforationsgefahr), nur dezenter Randlauf
            # - Frottee/Fleece (Flor): engeres Knockdown-Gitter gegen Einsinken
            # - Jersey/Piqué (dehnbar): engeres Stabilisierungs-Gitter + grösserer Randabstand
            # - Grosse Rahmen / Kappen: dichteres Gitter gegen Trampolin-Effekt
            hoop_mode = getattr(self, "_hoop_mode", "medium")
            fab_id = getattr(self, "_fabric_id", "woven")
            light_ul = obj_profile(self).underlay == "light"
            min_ul_area = 2.0 if hoop_mode in ("large", "jacket", "cap") or fab_id in ("fleece", "towel") else 4.0
            if fab_id == "leather":
                inset_mm = 0.65
                lat_mult = None  # kein perforierendes Gitter in Leder
            elif fab_id == "silk":
                inset_mm = 0.55
                lat_mult = 9.0
            elif fab_id in ("fleece", "towel"):
                inset_mm = 0.45
                lat_mult = 4.5
            elif fab_id in ("jersey", "pique"):
                inset_mm = 0.50
                lat_mult = 5.5
            else:
                inset_mm = 0.45
                lat_mult = 5.0 if hoop_mode in ("large", "jacket", "cap") else 7.0
            for poly in polygons_of(g):
                ins = poly.buffer(-inset_mm, join_style=2)
                for ip in polygons_of(ins):
                    if ip.area < min_ul_area:
                        continue
                    ring = list(ip.exterior.coords)
                    if cur is not None:  # am nächsten Punkt beginnen
                        k = min(range(len(ring) - 1), key=lambda i: dist(ring[i], cur))
                        ring = ring[k:-1] + ring[:k + 1]
                    edge = running_stitch(ring, 3.2)
                    out.append(edge)
                    if lat_mult is not None:
                        if light_ul:
                            lat_mult *= 1.3
                        lat = fill_runs(ip.buffer(-0.25), ang + 90, spacing=max(2.0, spacing * lat_mult),
                                        stitch_len=4.2, pattern="ziegel", start=edge[-1] if edge else cur,
                                        hidden_travel=False)
                        out.extend(lat)
                        # Bei grossen Rahmen (>200 mm) oder hohem Flor (Fleece/Frottee) gekreuzte zweite Schicht
                        cross_thr = 120.0 if fab_id in ("fleece", "towel") else 350.0
                        if light_ul:
                            cross_thr = math.inf   # ohne Vlies: kein zweites Gitter (mehr Faden = mehr Zug)
                        if (hoop_mode in ("large", "jacket") or fab_id in ("fleece", "towel")) and ip.area > cross_thr:
                            lat2 = fill_runs(ip.buffer(-0.35), ang + 45, spacing=4.2 if fab_id in ("fleece", "towel") else 4.5,
                                             stitch_len=4.8, pattern="ziegel", start=out[-1][-1] if out and out[-1] else cur,
                                             hidden_travel=False)
                            out.extend(lat2)
                    if out and out[-1]:
                        cur = out[-1][-1]
        # Rahmen-abhängiger Zuschlag auf die Zugkompensation ("Trampolin-Effekt" in grossen Rahmen / Kappen)
        hoop_pc_boost = getattr(self, "_hoop_pc_boost", 1.0) * self.size_pull_factor(g)
        # Zuschlag nicht über spitze Zacken hinaus (Ahornblatt): dort laufen die Reihen sonst über die Spitze
        top_geom = tip_safe_grow(g, self.pull_comp * hoop_pc_boost, ang, max_deg=75.0)
        # Soll die Füllung beim nächsten Objekt aufhören (z. B. beim Stiel), dann am gegenüber-
        # liegenden Ende beginnen: Die Reihen laufen so auf das nächste Objekt zu, der Schnitt entfällt.
        hint = getattr(self, "_exit_hint", None)
        top_start = cur
        if hint is not None:
            ext = list(g.convex_hull.exterior.coords) if g.convex_hull.geom_type == "Polygon" else []
            if ext:
                top_start = max(ext, key=lambda q: dist(q, hint))
        if self.direction == "radial" and self.pattern not in ("kontur", "kreis", "maeander"):
            # Jeder Lappen mit eigenem Winkel; reihum, damit die Wege kurz bleiben (kein Schnitt)
            secs = self._radial_sectors(g)
            top, cur_t = [], top_start
            todo = list(secs)
            while todo:
                k = 0 if cur_t is None else min(range(len(todo)), key=lambda i: todo[i][0].distance(Point(cur_t)))
                sp, sa = todo.pop(k)
                # Lappen leicht überlappen lassen, sonst bleibt an der Ader eine Stoff-Linie
                sg = directional_grow(sp.buffer(0.12).intersection(g.buffer(0.0)), self.pull_comp * hoop_pc_boost, sa)
                rs = fill_runs(sg, sa, spacing, self.stitch_len, self.pattern, start=cur_t)
                rs = [r for r in rs if len(r) >= 2]
                if rs:
                    top.extend(rs)
                    cur_t = rs[-1][-1]
            top = join_covered_runs(top, g.buffer(0.15)) if len(top) > 1 else top
        else:
            center = None
            if self.pattern == "kreis" and self.radial_center is not None:  # Objekt- → Weltkoordinaten
                ta, tb, tc, td, te, tf = self.transform
                cx, cy = self.radial_center
                center = (ta * cx + tb * cy + te, tc * cx + td * cy + tf)
            end_sp = None
            if self.pattern == "kreis" and self.end_spacing:
                try:
                    end_sp = max(0.2, min(5.0, float(self.end_spacing))) * spacing / max(self.spacing, 1e-6)
                except (TypeError, ValueError):
                    end_sp = None
            zw = None
            if self.pattern == "maeander" and self.zigzag_width:
                try:
                    zw = max(0.0, min(8.0, float(self.zigzag_width)))
                except (TypeError, ValueError):
                    zw = None
            inner_out = self.pattern == "kontur" and hint is not None
            kstart = top_start
            if self.pattern == "kreis":
                # Kreisfüllung: beim Einstieg beginnen (die Bögen laufen von dort weiter); ob sie
                # besser rückwärts läuft, entscheidet sich unten anhand des Ausstiegs
                u0 = [r for r in out if len(r) >= 2]
                kstart = u0[-1][-1] if u0 else (cur if cur is not None else top_start)
            top = fill_runs(top_geom, ang, spacing, self.stitch_len, self.pattern,
                            start=hint if inner_out else kstart, center=center,
                            end_spacing=end_sp, zigzag_width=zw)
            if inner_out and top:
                # Konturfüllung endet sonst in der Mitte, weit weg vom nächsten Objekt (Sprung).
                # Von innen nach aussen gestickt (wie Ink/Stitch „innen nach aussen“) endet sie am
                # Rand beim nächsten Objekt; der Einstieg innen liegt unter der eigenen Füllung.
                top = [list(reversed(r)) for r in reversed(top)]
            elif self.pattern == "kreis" and hint is not None and top:
                # Die Kreisfüllung endet, wo die Bögen gerade aufhören. Rückwärts gestickt sieht sie
                # gleich aus; so herum, dass Ein- und Ausstieg zusammen am kürzesten sind (Sprünge).
                under0 = [r for r in out if len(r) >= 2]
                ref = under0[-1][-1] if under0 else cur
                if ref is not None:
                    fwd = dist(ref, top[0][0]) + dist(top[-1][-1], hint)
                    bwd = dist(ref, top[-1][-1]) + dist(top[0][0], hint)
                    if bwd + 0.5 < fwd:
                        top = [list(reversed(r)) for r in reversed(top)]
        # Unterlage und Weg zum Deckstich-Einstieg liegen unter dem Deckstich → verbinden statt trimmen
        under = [r for r in out if len(r) >= 2]
        if under and top:
            out = join_covered_runs(under + top[:1], g) + top[1:]
        else:
            out = under + top
        return [r for r in out if len(r) >= 2]


def _glyph_from_name(name: str) -> str:
    from ..engine.glyph_template import glyph_from_name
    return glyph_from_name(name)


@dataclass
class SatinObject(EmbObject):
    geom: Any = None
    spacing: float = 0.4
    pull_comp: float = 0.15
    max_stitch: float = 7.0
    underlay: bool = True
    puff_3d: bool = False
    underlay_style: str = "auto"
    as_run: bool = False      # Steppstich entlang der Mittellinie statt Satin (kleine Schrift)
    pull_pct: float = 0.0     # zusätzlicher Zugausgleich in % der Säulenbreite je Seite (Kalibrierung!)
    run_repeats: int = 1      # Steppstich: 0 = einfach, 1 = Bohnenstich (3-fach, kräftigere Linie)
    glyph: str = ""           # Buchstabe (für den Aufbau nach Profi-Stickschrift-Vorlage)
    glyph_template: str = "auto"  # auto = passende Vorlage suchen, off = immer Skelett-Methode
    density_mode: str = "nach_breite"  # nach_breite = Reihenabstand nach Säulenbreite + Stoff (Melco), konstant = immer `spacing`
    kind: str = "satin"
    EXTRA_FIELDS = ("glyph",)

    PARAMS = (("spacing", "Dichte (mm)", float, 0.2, 3.0, 0.05),
              ("pull_comp", "Zugkompensation (mm)", float, 0.0, 0.8, 0.05),
              ("pull_pct", "Zugausgleich (% Breite je Seite)", float, 0.0, 30.0, 1.0),
              ("max_stitch", "Max. Stich / Split (mm)", float, 4.0, 12.0, 0.5),
              ("underlay", "Unterlage", bool, 0, 0, 0),
              ("underlay_style", "Unterlage-Art", UNDERLAY_STYLES, 0, 0, 0),
              ("puff_3d", "3D-Puff (Cap-Modus)", bool, 0, 0, 0),
              ("as_run", "Als Steppstich (Mittellinie)", bool, 0, 0, 0),
              ("run_repeats", "Steppstich-Stärke (0=einfach, 1=dreifach)", int, 0, 2, 1),
              ("glyph_template", "Buchstaben-Aufbau (Profi-Vorlage)",
               ["auto", "off", "direkt:caesarus_sc", "direkt:dejavu_serif", "direkt:violin_serif"], 0, 0, 0),
              ("density_mode", "Dichte-Modus", ["nach_breite", "konstant"], 0, 0, 0))

    def to_dict(self) -> dict:
        d = super().to_dict()
        if self.glyph:
            d["glyph"] = self.glyph
        return d

    def local_geom(self):
        return self.geom

    def _centerline_runs(self, g, start=None):
        """Steppstich entlang der Mittellinie (Skelett) – für kleine Schrift, bei der Satin auf
        zu kleiner Fläche den Stoff zersticht. Jede Teilfläche wird in einem Zug gestickt."""
        from ..engine.centerline import centerline_runs
        x0, y0, x1, y1 = g.bounds
        h = min(x1 - x0, y1 - y0) if max(x1 - x0, y1 - y0) > 0 else 1.0
        run_len = min(1.5, max(0.8, 0.3 * max(y1 - y0, 1.0)))
        return centerline_runs(g, run_len=run_len, start=start, bean=int(self.run_repeats),
                               end_hint=getattr(self, "_exit_hint", None))

    def runs(self, start=None):
        g = self.world_geom()
        if g is None or g.is_empty:
            return []
        if self.as_run and not self.puff_3d:
            return self._centerline_runs(g, start)
        spacing = self.spacing * getattr(self, "_density_factor", 1.0)
        pull_comp = self.pull_comp * getattr(self, "_hoop_pc_boost", 1.0)
        eff_spacing = min(spacing, 0.25) if self.puff_3d else spacing
        eff_pc = max(pull_comp, 0.32) if self.puff_3d else pull_comp
        pct = self.pull_pct / 100.0 * getattr(self, "_hoop_pc_boost", 1.0)
        prof = obj_profile(self)
        group = prof.group
        ul_style = self.underlay_style
        if ul_style == "auto":
            ul_style = "auto-light" if prof.underlay == "light" or getattr(self, "_on_fill", False) else \
                {"woven": "auto", "light": "auto-knit", "heavy": "auto-heavy"}[group]
        by_width = self.density_mode == "nach_breite" and not self.puff_3d
        res = satin_runs(
            g, eff_spacing, eff_pc, min(self.max_stitch, prof.satin_max), self.underlay, start,
            puff_3d=self.puff_3d,
            underlay_style=ul_style, pull_pct=pct,
            density_group=group if by_width else None,
            # Objekt-Dichte skaliert die Tabelle (0.40 = Melco-Standard), Stoff/Vlies verschieben sie
            density_scale=self.spacing / 0.40, density_loosen=prof.satin_density_factor,
            end_hint=getattr(self, "_exit_hint", None),
            glyph=self.glyph or getattr(self, "_glyph", "") or _glyph_from_name(self.name),
            glyph_template=self.glyph_template,
        )
        out = []
        if not self.puff_3d and res.leftover is not None and not res.leftover.is_empty:
            ang = main_axis_angle(res.leftover) + 90
            out.extend(fill_runs(res.leftover.buffer(0.15), ang, 0.42, 3.0, "standard", start=start))
        n_left = len(out)
        out.extend(res.runs)
        out = [r for r in out if len(r) >= 2]
        if n_left and len(out) > n_left:
            # Wege zwischen Füll-Resten (z. B. Säulen-Enden) und Satinstart werden vom Satin verdeckt
            out = join_covered_runs(out[:n_left + 1], g) + out[n_left + 1:]
        return out


@dataclass
class RunObject(EmbObject):
    geom: Any = None  # LineString / MultiLineString
    stitch_len: float = 2.5
    repeats: int = 0  # 0 = einfach, 1 = Dreifachstich, 2 = Fünffach
    # Redwork (wie Ink/Stitch, Hatch, Wilcom): jede Linie genau zweimal, hin und zurück. Gleich
    # dicke Linien ohne Sprünge im Netz, Anfang = Ende, Vernähstiche liegen unter dem Rückweg.
    redwork: int = 0
    # Richtung wie gezeichnet (Ink/Stitch-Dateien: der Digitizer hat Anfang und Ende so gelegt,
    # dass die Objekte ohne Sprung aneinander anschliessen)
    keep_direction: bool = False
    kind: str = "run"
    EXTRA_FIELDS = ("keep_direction",)

    PARAMS = (("stitch_len", "Stichlänge (mm)", float, 1.0, 6.0, 0.1),
              ("repeats", "Wiederholungen (0=einfach, 1=dreifach)", int, 0, 3, 1),
              ("redwork", "Redwork (jede Linie genau 2×)", int, 0, 1, 1))

    def local_geom(self):
        return self.geom

    def to_dict(self) -> dict:
        d = super().to_dict()
        if self.keep_direction:
            d["keep_direction"] = True
        return d

    def runs(self, start=None):
        g = self.world_geom()
        out = []
        lines = lines_of(g)
        if not lines:
            for p in polygons_of(g):
                lines.append(LineString(p.exterior.coords))
        if self.keep_direction and not self.redwork:
            if len(lines) > 1:
                chain = _doc_order_chain(lines, max_gap=3.0)
                if chain is not None:
                    lines = [LineString(chain)]
            for l in lines:  # Reihenfolge und Richtung wie gezeichnet
                coords = list(l.coords)
                out.append(bean_stitch(coords, self.stitch_len, self.repeats) if self.repeats else
                           running_stitch(coords, self.stitch_len))
            return out
        if len(lines) > 1 and not self.redwork:
            chain = _doc_order_chain(lines, max_gap=3.0)
            if chain is not None:  # eine Kette in Zeichenreihenfolge (z. B. Dornenrand aus vielen Stücken)
                lines = [LineString(chain)]
        if len(lines) > 1 or (self.redwork and lines):
            # Linien-Netz (Umrisszeichnung, SVG-Konturen): verbundene Linien in einem Zug,
            # Verbindungen doppelt statt Sprung + Schnitt
            from ..engine.lineart import prepare_lines
            from ..engine.routing import route_lines
            from ..engine.running import bean_path
            # Doppelte Stücke weg, Enden bündig, Knoten an Abzweigungen (wie von Hand bereinigt)
            prepared = prepare_lines([list(l.coords) for l in lines])
            for tour in route_lines(prepared, start,
                                    getattr(self, "_exit_hint", None), step=self.stitch_len,
                                    redwork=bool(self.redwork)):
                pts = tour
                if self.repeats:
                    pts = bean_path(pts, self.repeats)
                out.append(pts)
            return out
        cur = start
        while lines:
            if cur is not None:
                lines.sort(key=lambda l: min(dist(cur, l.coords[0]), dist(cur, l.coords[-1])))
            l = lines.pop(0)
            coords = list(l.coords)
            closed = dist(coords[0], coords[-1]) < 1e-6
            if cur is not None:
                if closed:
                    k = min(range(len(coords) - 1), key=lambda i: dist(coords[i], cur))
                    coords = coords[k:-1] + coords[:k + 1]
                else:
                    hint = getattr(self, "_exit_hint", None) if not lines else None
                    if hint is not None:
                        # letzte Linie: Richtung so, dass Anfahrt + Weg zum nächsten Objekt kurz bleiben
                        fwd = dist(cur, coords[0]) + dist(coords[-1], hint)
                        rev = dist(cur, coords[-1]) + dist(coords[0], hint)
                        if rev < fwd - 0.5:
                            coords.reverse()
                    elif dist(cur, coords[-1]) < dist(cur, coords[0]):
                        coords.reverse()
            pts = bean_stitch(coords, self.stitch_len, self.repeats) if self.repeats else \
                running_stitch(coords, self.stitch_len)
            out.append(pts)
            cur = pts[-1]
        return out


@dataclass
class ColumnObject(EmbObject):
    """Manuelle Satinsäule: gezeichnete Mittellinie + Breite.

    Die Stiche stehen exakt senkrecht zur gezeichneten Linie (wie „Column A/B“ in kommerziellen
    Programmen) – kein Rückraten der Mittellinie per Skelett wie beim Flächen-Satin."""
    geom: Any = None  # LineString / MultiLineString (Mittellinie)
    width: float = 3.0
    spacing: float = 0.4
    pull_comp: float = 0.15
    underlay: bool = True
    kind: str = "column"

    PARAMS = (("width", "Säulenbreite (mm)", float, 0.6, 12.0, 0.1),
              ("spacing", "Dichte (mm)", float, 0.2, 1.2, 0.05),
              ("pull_comp", "Zugkompensation (mm)", float, 0.0, 0.8, 0.05),
              ("underlay", "Unterlage", bool, 0, 0, 0))

    def local_geom(self):
        return self.geom

    def bounds(self):
        g = self.world_geom()
        if g is None or g.is_empty:
            return (0, 0, 0, 0)
        return g.buffer(self.width * m_scale(self.transform) / 2.0).bounds

    def footprint(self):
        # Flache Enden wie die Stiche: runde Kappen hätten die Füllung darunter an den Enden
        # ausgespart, ohne dass dort Säulenstiche liegen (nackter Stoff hinter dem Säulenende).
        g = self.world_geom()
        return None if g is None or g.is_empty else g.buffer(self.width * m_scale(self.transform) / 2.0,
                                                              cap_style=2, join_style=1)

    def runs(self, start=None):
        from ..engine.column import column_runs
        g = self.world_geom()
        w = self.width * m_scale(self.transform)
        out: list[list[Pt]] = []
        cur = start
        lines = lines_of(g)
        while lines:
            if cur is not None:
                lines.sort(key=lambda l: min(dist(cur, l.coords[0]), dist(cur, l.coords[-1])))
            l = lines.pop(0)
            rs = column_runs(list(l.coords), w, spacing=self.spacing * getattr(self, "_density_factor", 1.0),
                             pull_comp=self.pull_comp * getattr(self, "_hoop_pc_boost", 1.0),
                             underlay="center" if self.underlay else "none", start=cur)
            rs = [r for r in rs if len(r) >= 2]
            if rs:
                out.extend(rs)
                cur = rs[-1][-1]
        return out


@dataclass
class StitchesObject(EmbObject):
    """Importierte Stiche (z. B. aus DST/EXP). Stiche sind fix, können aber transformiert werden."""
    stitch_runs: list = field(default_factory=list)  # list[list[Pt]] lokal
    kind: str = "stitches"

    def local_geom(self):
        lines = [LineString(r) for r in self.stitch_runs if len(r) >= 2]
        return MultiLineString(lines) if lines else MultiLineString()

    def runs(self, start=None):
        return [[apply_m(self.transform, p) for p in r] for r in self.stitch_runs if len(r) >= 2]

    def to_dict(self):
        d = self.base_dict()
        d["stitch_runs"] = [[[round(x, 3), round(y, 3)] for x, y in r] for r in self.stitch_runs]
        return d


# Textobjekt ist in text.py definiert (benötigt Font-Engine), Registrierung dort.
OBJECT_TYPES: dict[str, type] = {"fill": FillObject, "satin": SatinObject, "run": RunObject, "column": ColumnObject,
                                 "stitches": StitchesObject}


def _checked_param(typ, lo, hi, val):
    """Wert aus einer Projektdatei prüfen: Zahlen in den erlaubten Bereich holen, Unsinn ablehnen."""
    if typ is bool:
        return bool(val)
    if typ in (int, float):
        v = float(val)
        if not math.isfinite(v):
            raise ValueError(f"invalid number: {val!r}")
        v = min(max(v, lo), hi) if hi > lo else v
        return typ(v)
    if isinstance(typ, (list, tuple)):
        if val not in typ:
            raise ValueError(f"unknown option: {val!r}")
        return val
    return str(val)


def object_from_dict(d: dict) -> EmbObject:
    cls = OBJECT_TYPES[d["kind"]]
    transform = tuple(float(v) for v in d.get("transform", IDENTITY))
    if len(transform) != 6 or not all(math.isfinite(v) for v in transform):
        raise ValueError("invalid transform")
    kw = {"thread": Thread.from_dict(d["thread"]), "name": str(d.get("name", "")),
          "transform": transform, "visible": bool(d.get("visible", True))}
    if d.get("stop_after"):
        kw["stop_after"] = True
    if "geom" in d:
        kw["geom"] = wkt.loads(d["geom"]) if d["geom"] else None
    if "stitch_runs" in d:
        kw["stitch_runs"] = [[tuple(p) for p in r] for r in d["stitch_runs"]]
    for attr, _label, typ, lo, hi, _step in getattr(cls, "PARAMS", ()):
        if attr in d:
            kw[attr] = _checked_param(typ, lo, hi, d[attr])
    for extra in getattr(cls, "EXTRA_FIELDS", ()):
        if extra in d:
            kw[extra] = d[extra]
    return cls(**kw)


def _geom_dict(obj: EmbObject, d: dict) -> dict:
    g = getattr(obj, "geom", None)
    if g is not None:
        d["geom"] = g.wkt
    return d


for _cls in (FillObject, SatinObject, RunObject, ColumnObject):
    _orig = _cls.to_dict

    def _to_dict(self, _orig=_orig):
        return _geom_dict(self, _orig(self))
    _cls.to_dict = _to_dict


def _doc_order_chain(lines, max_gap: float = 3.0):
    """Liegen die Teilstücke einer Linie in Zeichenreihenfolge als Kette hintereinander (jede
    Lücke höchstens max_gap mm, z. B. ein Muster-entlang-Pfad aus Hunderten Stücken), dann als
    eine Linie, Lücken mit einem Stich überbrückt (wie Ink/Stitch: kurze Sprünge werden Stiche).
    Sonst None."""
    if len(lines) < 2 or len(lines) > 20000:
        return None
    first = list(lines[0].coords)
    second = list(lines[1].coords)
    # Richtung des ersten Stücks so, dass sein Ende am zweiten liegt
    if min(dist(first[0], second[0]), dist(first[0], second[-1])) < min(dist(first[-1], second[0]), dist(first[-1], second[-1])):
        first = first[::-1]
    out = first
    for ln in lines[1:]:
        c = list(ln.coords)
        if dist(out[-1], c[-1]) < dist(out[-1], c[0]):
            c = c[::-1]
        if dist(out[-1], c[0]) > max_gap:
            return None
        out.extend(c if dist(out[-1], c[0]) > 1e-6 else c[1:])
    return out if len(out) >= 2 else None


def color_sorted(objects: list[EmbObject]) -> list[EmbObject]:
    """Farbwechsel minimieren, ohne die Überdeckung zu verändern.

    Ein Objekt darf nur dann nach vorne zu einem früheren Block gleicher Farbe rutschen, wenn es
    keines der übersprungenen Objekte berührt – sonst würde es plötzlich darunter statt darüber
    gestickt (das naive Gruppieren nach Farbe zerstört genau das)."""
    geoms = {}

    def footprint(o):
        if o.id not in geoms:
            g = o.world_geom()
            geoms[o.id] = None if g is None or g.is_empty else g.buffer(0.3)
        return geoms[o.id]

    out: list[EmbObject] = []
    for o in objects:
        pos = len(out)
        # rückwärts nach dem letzten Objekt gleicher Farbe suchen, solange nichts überlappt
        for k in range(len(out) - 1, -1, -1):
            prev = out[k]
            if o.stop_after or prev.stop_after:
                break  # nie über einen Maschinenhalt hinweg (Applikation: Reihenfolge ist Arbeitsablauf)
            if prev.thread.hex == o.thread.hex:
                pos = k + 1
                break
            fo, fp = footprint(o), footprint(prev)
            if fo is None or fp is None or fo.intersects(fp):
                break
        out.insert(pos, o)
    return out


def _order_group(group, prev, fp, center, trim_gap: float = 7.0, trim_cost: float = 25.0):
    """Reihenfolge nicht überlappender Objekte gleicher Farbe: Summe der Lücken zwischen den
    Formen minimal, und jede Lücke über ``trim_gap`` (= Fadenschnitt) kostet extra.

    Bis 9 Objekte exakt (Held-Karp über Teilmengen), darüber Nächster-Nachbar + 2-opt."""
    n = len(group)

    def gap(a, b):
        fa, fb = fp(a), fp(b)
        if fa is None or fb is None:
            return dist(center(a), center(b))
        return max(0.0, fa.distance(fb) - 0.5)

    def cost(d):
        return d + (trim_cost if d > trim_gap else 0.0)

    G = [[cost(gap(group[i], group[j])) if i != j else 0.0 for j in range(n)] for i in range(n)]
    # ohne Vorgänger: bei Gleichstand mit dem ursprünglich ersten Objekt beginnen
    S = [cost(gap(prev, group[i])) if prev is not None else (0.0 if i == 0 else 1e-3) for i in range(n)]
    if n <= 9:
        INF = float("inf")
        best = {(1 << i, i): (S[i], None) for i in range(n)}
        for mask in range(1, 1 << n):
            for i in range(n):
                cur = best.get((mask, i))
                if cur is None:
                    continue
                for j in range(n):
                    if mask & (1 << j):
                        continue
                    k = (mask | (1 << j), j)
                    c = cur[0] + G[i][j]
                    if c < best.get(k, (INF, None))[0]:
                        best[k] = (c, i)
        full = (1 << n) - 1
        end = min(range(n), key=lambda i: best[(full, i)][0])
        seq, mask, i = [], full, end
        while i is not None:
            seq.append(i)
            pi = best[(mask, i)][1]
            mask &= ~(1 << i)
            i = pi
        seq.reverse()
    else:
        rem = set(range(n))
        first = min(rem, key=lambda i: S[i]) if prev is not None else 0
        seq = [first]
        rem.discard(first)
        while rem:
            nxt = min(rem, key=lambda j: G[seq[-1]][j])
            seq.append(nxt)
            rem.discard(nxt)

        def total(sq):
            return S[sq[0]] + sum(G[a][b] for a, b in zip(sq, sq[1:]))
        improved = True
        while improved:
            improved = False
            for a in range(n - 1):
                for b in range(a + 1, n):
                    cand = seq[:a] + list(reversed(seq[a:b + 1])) + seq[b + 1:]
                    if total(cand) + 1e-9 < total(seq):
                        seq, improved = cand, True
    return [group[i] for i in seq]


def optimize_object_order(objects: list[EmbObject]) -> list[EmbObject]:
    """Minimiert Farbwechsel UND Sprünge innerhalb jedes Farbblocks, ohne Überdeckungen zu ändern.

    1. `color_sorted` gruppiert gleiche Farben, ohne überlappende Objekte zu vertauschen.
    2. Innerhalb aufeinanderfolgender, paarweise nicht überlappender Objekte derselben Farbe
       wird nach Nächster-Nachbar-Abstand sortiert (Branching-Effekt: weniger Trims & Sprünge)."""
    sorted_objs = color_sorted(objects)
    if len(sorted_objs) <= 2:
        return sorted_objs

    geoms = {}

    def fp(o: EmbObject):
        if o.id not in geoms:
            g = o.world_geom()
            geoms[o.id] = None if g is None or g.is_empty else g.buffer(0.25)
        return geoms[o.id]

    def center(o: EmbObject):
        b = o.bounds()
        return ((b[0] + b[2]) * 0.5, (b[1] + b[3]) * 0.5)

    out: list[EmbObject] = []
    i = 0
    n = len(sorted_objs)
    while i < n:
        # Maximale zusammenhängende Gruppe gleicher Farbe ohne paarweise Überlappung
        j = i + 1
        hex_c = sorted_objs[i].thread.hex
        group = [sorted_objs[i]]
        while j < n and sorted_objs[j].thread.hex == hex_c and not sorted_objs[j - 1].stop_after:
            cand = sorted_objs[j]
            fc = fp(cand)
            if fc is not None and any(fp(prev) is not None and fc.intersects(fp(prev)) for prev in group):
                break
            group.append(cand)
            j += 1
        if len(group) >= 2:
            out.extend(_order_group(group, out[-1] if out else None, fp, center))
        else:
            out.extend(group)
        i = j
    return out


# ---------------------------------------------------------------------------
# Design
# ---------------------------------------------------------------------------
@dataclass
class Hoop:
    name: str
    width: float          # mm
    height: float         # mm
    round: bool = False
    mode: str = "medium"  # 'small' | 'medium' | 'large' | 'cap' | 'jacket'
    margin_mm: float = 4.0  # Sicherheitsabstand für den Presserfuss zum Rahmenrand

    @property
    def pc_boost(self) -> float:
        """Multiplikator für Zugkompensation je nach Rahmengrösse / Einspannung."""
        return {
            "small": 0.90,   # straff gespannt, wenig Nachgeben
            "medium": 1.00,  # Standard (15 cm)
            "large": 1.20,   # 18–21 cm: stärkerer Trampolin-Effekt in der Mitte
            "jacket": 1.35,  # 30×30 cm Jackenrücken: starker Stoffzug
            "cap": 1.30,     # Kappe: gebogene Front + Mittelnaht
        }.get(self.mode, 1.0)

    @property
    def strategy_description(self) -> str:
        """Beschreibung der Rahmen-Strategie in der aktuellen UI-Sprache."""
        from ..i18n import tr  # spät importieren: vermeidet Import-Zyklen
        if self.mode in ("small", "medium", "large", "jacket", "cap"):
            return tr(f"hoop_strat_{self.mode}")
        return tr("hoop_strat_default")

    @property
    def display_name(self) -> str:
        """Übersetzter Anzeigename. `name` selbst bleibt unverändert (Projektdateien & Abgleich)."""
        key = HOOP_NAME_KEYS.get(self.name)
        if key is None:
            return self.name
        from ..i18n import tr
        return tr(key)


HOOPS = [
    Hoop("Rund 9 cm (Klein/Brust)", 90, 90, True, "small", 3.5),
    Hoop("Rund 12 cm (Brustlogo)", 120, 120, True, "small", 4.0),
    Hoop("Rund 15 cm (Standard)", 150, 150, True, "medium", 4.5),
    Hoop("Rund 18 cm (Gross)", 180, 180, True, "large", 5.0),
    Hoop("Rund 21 cm (XL)", 210, 210, True, "large", 5.0),
    Hoop("Kappe / Cap 13 × 5 cm", 130, 50, False, "cap", 3.5),
    Hoop("Wide-Cap 30 × 7 cm", 300, 70, False, "cap", 4.0),
    Hoop("Rechteck 13 × 18 cm (Haushalt)", 130, 180, False, "medium", 4.0),
    Hoop("Jackenrücken 30 × 30 cm", 300, 300, False, "jacket", 6.0),
    Hoop("Grossfeld 40 × 30 cm (Industrie)", 400, 300, False, "jacket", 6.0),
]

# Übersetzungsschlüssel für die Anzeige der Rahmennamen (Hoop.name ist der gespeicherte Schlüssel)
HOOP_NAME_KEYS: dict[str, str] = {
    "Rund 9 cm (Klein/Brust)": "hoop_round9",
    "Rund 12 cm (Brustlogo)": "hoop_round12",
    "Rund 15 cm (Standard)": "hoop_round15",
    "Rund 18 cm (Gross)": "hoop_round18",
    "Rund 21 cm (XL)": "hoop_round21",
    "Kappe / Cap 13 × 5 cm": "hoop_cap",
    "Wide-Cap 30 × 7 cm": "hoop_widecap",
    "Rechteck 13 × 18 cm (Haushalt)": "hoop_rect13x18",
    "Jackenrücken 30 × 30 cm": "hoop_jacket",
    "Grossfeld 40 × 30 cm (Industrie)": "hoop_field40x30",
}


@dataclass
class Settings:
    min_trim: float = 1.6       # Verbindungen bis hierhin werden direkt weitergestickt
    jump_no_trim: float = 7.0   # bis hierhin: Sprung ohne Schnitt (kurzer Faden, später abknipsen)
    # Schnitt-Regel: "minimal" = innerhalb einer Farbe nie schneiden (Verbindungsfäden werden am
    # Schluss von Hand abgeknipst), nur beim Farbwechsel genau ein Schnitt – so will es Linus nach den
    # Probesticks (Stage Life v5). "standard" = Sprünge über `jump_no_trim` schneiden,
    # "alle" = jeden Sprung über `min_trim` schneiden (klassisch, viele Schnitte).
    trim_policy: str = "minimal"
    tie_in: bool = True
    tie_off: bool = True
    max_stitch: float = 12.1    # mm (Maschinengrenze)
    machine_spm: int = 850
    needles: int = 15           # Universal Standard: 15 Nadeln
    machine_name: str = "Universal Standard (DST / PES / EXP · 15 Nadeln)"

    TRIM_POLICIES = ("minimal", "standard", "alle")

    def trim_threshold(self) -> float:
        """Sprünge länger als das bekommen einen Fadenschnitt (innerhalb einer Farbe)."""
        if self.trim_policy == "standard":
            return float(self.jump_no_trim)
        if self.trim_policy == "alle":
            return float(self.min_trim)
        return math.inf


@dataclass
class Design:
    objects: list[EmbObject] = field(default_factory=list)
    hoop: Hoop = field(default_factory=lambda: HOOPS[2])
    settings: Settings = field(default_factory=Settings)
    name: str = "Unbenannt"
    fabric: str = "woven"       # Stoff-Profil (siehe core.fabric)
    stabilizer: str = "auto"    # Stickvlies: auto (nach Stoff) | cutaway | tearaway | none
    _cache: dict = field(default_factory=dict, repr=False)

    def profile(self) -> StitchProfile:
        """Technische Werte für Stoff + Vlies + Rahmen (siehe core.fabric.stitch_profile)."""
        return stitch_profile(self.fabric, self.stabilizer, self.hoop.pc_boost)

    def bounds(self):
        bs = [o.bounds() for o in self.objects if o.visible]
        bs = [b for b in bs if b != (0, 0, 0, 0)]
        if not bs:
            return (0, 0, 0, 0)
        return (min(b[0] for b in bs), min(b[1] for b in bs),
                max(b[2] for b in bs), max(b[3] for b in bs))

    def _hidden_under(self, obj: EmbObject, later: list[EmbObject]):
        """Fläche von `obj`, die spätere Objekte vollständig zudecken: dort entfällt die Füllung.

        Das spart Stiche und verhindert harte Stellen. Dünne Objekte (Text, Konturen unter 2 mm)
        haben keinen Kern und bleiben unberührt: sie brauchen die Füllung als Unterlage."""
        if obj.kind != "fill" or not obj.knockout:
            return None
        x0, y0, x1, y1 = obj.bounds()
        cores = []
        for o in later:
            b = o.bounds()
            if b[2] < x0 or b[0] > x1 or b[3] < y0 or b[1] > y1:
                continue
            c = o.covered_core()
            if c is not None:
                cores.append(c)
        if not cores:
            return None
        hidden = unary_union(cores).intersection(obj.world_geom())
        return None if hidden.is_empty or hidden.area < KNOCKOUT_MIN_AREA else hidden

    @staticmethod
    def _exit_hint(obj: EmbObject, later: list[EmbObject]) -> Pt | None:
        """Punkt des nächsten Objekts gleicher Farbe, der diesem Objekt am nächsten liegt.

        Das Objekt soll dort aufhören, damit der Weg zum nächsten (z. B. zum nächsten
        Buchstaben) kurz bleibt und ohne Schnitt gezogen werden kann."""
        if not later or later[0].thread.hex != obj.thread.hex or obj.stop_after:
            return None
        from shapely.ops import nearest_points
        g, n = obj.world_geom(), later[0].world_geom()
        if g is None or n is None or g.is_empty or n.is_empty:
            return None
        if getattr(later[0], "keep_direction", False):
            # Das nächste Objekt beginnt fest am gezeichneten Anfang: dort aufhören (wie Ink/Stitch)
            ls = lines_of(n)
            if ls:
                q = ls[0].coords[0]
                if g.distance(Point(q)) <= 12.0:
                    return (q[0], q[1])
        if g.distance(n) > 12.0:
            return None  # weit weg: wird ohnehin geschnitten, dann zählt ein guter Einstieg mehr
        p = nearest_points(n, g)[0]
        return (p.x, p.y)

    @staticmethod
    def _lies_on_fill(obj: EmbObject, earlier: list[EmbObject]) -> bool:
        """Liegt ein Satin/Text ganz auf einer zuvor gestickten Füllung? Dann hält die Füllung den
        Stoff schon – Profis nehmen oben nur eine leichte Unterlage (sonst zu viele Lagen, hart)."""
        if obj.kind not in ("satin", "text", "column") or not earlier:
            return False
        g = obj.world_geom()
        if g is None or g.is_empty or g.area <= 0:
            return False
        fills = [o.world_geom() for o in earlier if o.kind == "fill"]
        fills = [f for f in fills if f is not None and not f.is_empty]
        if not fills:
            return False
        under = unary_union(fills)
        return g.intersection(under).area >= 0.9 * g.area

    def object_runs(self, obj: EmbObject, start, later: list[EmbObject] = ()) -> list[list[Pt]]:
        # Rahmen- und Stoffeinflüsse an das Objekt übergeben
        fabric = fabric_by_id(self.fabric)
        prof = self.profile()
        obj._hoop_mode = self.hoop.mode
        obj._fabric_id = fabric.id
        obj._profile = prof
        measured = pull_scale(fabric.id)
        obj._hoop_pc_boost = prof.pull_factor
        obj._density_factor = prof.density_factor
        obj._hidden = self._hidden_under(obj, later)
        obj._exit_hint = self._exit_hint(obj, later)
        hidden_key = "" if obj._hidden is None else f"{obj._hidden.area:.3f}/{obj._hidden.length:.3f}"
        hint_key = "" if obj._exit_hint is None else f"{obj._exit_hint[0]:.1f},{obj._exit_hint[1]:.1f}"
        key = obj.cache_key(start) + f"|{self.hoop.mode}|{fabric.id}|{prof.stabilizer}|{measured}|{hidden_key}|{hint_key}|{getattr(obj, '_on_fill', False)}"
        r = self._cache.get((obj.id, key))
        if r is None:
            r = obj.runs(start)
            # Im Kappen-Modus ("cap"): Läufe innerhalb eines Objekts von der Mitte (x=0) nach aussen
            # und von unten (grosse y = nah am Schirm) nach oben sortieren!
            if self.hoop.mode == "cap" and len(r) > 1:
                r = sorted(r, key=lambda run: (abs(run[0][0]) * 0.7 - run[0][1] * 0.3))
            # Cache klein halten
            for k in [k for k in self._cache if k[0] == obj.id]:
                del self._cache[k]
            self._cache[(obj.id, key)] = r
        return r

    def build_plan(self, progress=None) -> StitchPlan:
        plan = StitchPlan()
        cur: Pt | None = None
        block: ColorBlock | None = None
        s = self.settings
        vis = [o for o in self.objects if o.visible]
        # Cache-Einträge gelöschter/ersetzter Objekte verwerfen (sonst wächst er mit jedem Undo)
        live = {o.id for o in self.objects}
        for k in [k for k in self._cache if k[0] not in live]:
            del self._cache[k]
        stop_pending = False  # das vorige Objekt verlangt einen Maschinenhalt
        for i, obj in enumerate(vis):
            if progress:
                progress(i, len(vis))
            obj._on_fill = self._lies_on_fill(obj, vis[:i])
            runs = self.object_runs(obj, cur, vis[i + 1:])
            if not runs:
                stop_pending = stop_pending or (obj.stop_after and block is not None)
                continue
            if block is None or block.thread.hex != obj.thread.hex or stop_pending:
                # Halt: neuer Block, auch bei gleicher Farbe (im Maschinenformat ein Farbwechsel/Stopp)
                stop_pending = False
                if block is not None and block.stitches:
                    self._end_block(block, cur)
                block = ColorBlock(obj.thread)
                plan.blocks.append(block)
                cur_in_block = None
                block_geoms = []
                block_lines = []
            else:
                cur_in_block = cur
            block.object_ids.append(obj.id)
            g = obj.world_geom()
            if g is not None and not g.is_empty and g.geom_type in ("Polygon", "MultiPolygon"):
                block_geoms.append(g)
            elif g is not None and not g.is_empty and g.geom_type in ("LineString", "MultiLineString", "LinearRing"):
                # Strichzeichnung: ein kurzer Weg genau auf einer gezeichneten Linie fällt nicht auf
                # (nur für das direkte Weitersticken; längere Wege darauf wären doppelte Linien)
                block_lines.append(g.buffer(0.3))
            cover = unary_union(block_geoms).buffer(0.1) if block_geoms else None
            self._line_cover = unary_union(block_lines) if block_lines else None
            # Noch nicht gestickte Flächen derselben Farbe (dieses Objekt vor seinem ersten Lauf,
            # die folgenden Objekte bis zum Farbwechsel): ein Verbindungsweg darunter verschwindet
            later_same = []
            for o2 in ([] if obj.stop_after else vis[i + 1:]):
                if o2.thread.hex != obj.thread.hex:
                    break
                g2 = o2.world_geom()
                if g2 is not None and not g2.is_empty and g2.geom_type in ("Polygon", "MultiPolygon"):
                    later_same.append(g2)
                if o2.stop_after:
                    break
            fut_later = unary_union(later_same) if later_same else None
            fut_first = unary_union([x for x in (g if g is not None and not g.is_empty and g.geom_type in ("Polygon", "MultiPolygon") else None, fut_later) if x is not None]) \
                if (fut_later is not None or (g is not None and not g.is_empty)) else None
            for ri, run in enumerate(runs):
                cur_in_block = self._connect(block, cur_in_block, run, cover,
                                             future=fut_first if ri == 0 else fut_later)
                cur = cur_in_block
            if obj.stop_after:
                stop_pending = True
        if block is not None and block.stitches:
            self._end_block(block, cur)
        # Kinematik- & Stichdichten-Optimierung (verhindert Mikrostiche & Fadenklumpen)
        from ..engine.density_guard import optimize_stitches_for_melco
        for b in plan.blocks:
            b.stitches = optimize_stitches_for_melco(b.stitches)
        if progress:
            progress(len(vis), len(vis))
        return plan

    TRAVEL_ON_TOP_MAX = 25.0  # mm: so weit darf ein Verbindungslauf über eigene Farbe laufen

    def _connect(self, block: ColorBlock, cur: Pt | None, run: list[Pt], cover=None, future=None) -> Pt:
        s = self.settings
        st = block.stitches
        from ..engine.lineart import BUTT_MM
        d0 = dist(cur, run[0]) if cur is not None else 0.0
        # Direkt weitersticken nur, wenn sich die Teile berühren oder der kurze Weg auf der
        # Zeichnung liegt – sonst wäre ein kleiner gestickter Strich neben dem Motiv zu sehen
        lc = getattr(self, "_line_cover", None)
        joined = cur is not None and (d0 <= BUTT_MM or (
            d0 <= s.min_trim and cover is not None and self._on_cover(cover, cur, run[0])) or (
            d0 <= s.min_trim and lc is not None and self._on_cover(lc, cur, run[0])))
        if cur is not None and not joined and future is not None:
            # Weg unter dem, was noch kommt (wie Profis: Verbindung unter dem nächsten Objekt)
            path = self._travel_under(future, cover, cur, run[0])
            if path is not None:
                run = path[:-1] + run
                joined = True
        if (cur is not None and not joined and cover is not None
                and dist(cur, run[0]) <= self.TRAVEL_ON_TOP_MAX
                and self._on_cover(cover, cur, run[0])):
            # Der Weg liegt ganz auf Flächen derselben Farbe (z. B. von der Blattspitze zum Stiel):
            # als Steppstich darüber laufen, verschwindet im Deckstich, kein Schnitt, kein loser Faden.
            run = running_stitch([cur, run[0]], 2.0)[:-1] + run
            joined = True
        elif cur is not None and not joined and cover is not None:
            # Gerade geht nicht (Blattzacken, Buchtungen), aber vielleicht ein Weg innen herum.
            # Auch für kurze Wege: ein gezogener Faden auf der fertigen Füllung müsste man
            # sonst von Hand abknipsen.
            path = self._travel_inside(cover, cur, run[0])
            if path is not None:
                run = path[:-1] + run
                joined = True
        if cur is None:
            st.append(Stitch(run[0][0], run[0][1], Cmd.JUMP))
            if s.tie_in:
                for p in tie_along(run[:12])[1:]:
                    st.append(Stitch(p[0], p[1]))
        else:
            if joined:
                pass  # direkt weitersticken
            else:
                if s.tie_off and len(st) > 2:
                    for p in tie_along(self._tail(st))[1:]:
                        st.append(Stitch(p[0], p[1]))
                # Kurzer Weg (z. B. zum nächsten Buchstaben): Faden ziehen statt schneiden.
                # Spart den Trim, die Farbe läuft am Stück; den Faden knipst man danach ab.
                if dist(cur, run[0]) > s.trim_threshold():
                    st.append(Stitch(cur[0], cur[1], Cmd.TRIM))
                st.append(Stitch(run[0][0], run[0][1], Cmd.JUMP))
                if s.tie_in:
                    for p in tie_along(run[:12])[1:]:
                        st.append(Stitch(p[0], p[1]))
        # Nach Trim + Sprung steht die Nadel auf run[0], nicht mehr auf `cur`
        prev = cur if joined else run[0]
        if st and st[-1].cmd == Cmd.STITCH:
            # Vernähstiche o. ä. können die Nadel woanders hinterlassen haben: vom echten
            # letzten Einstich aus messen, sonst rutscht ein überlanger Stich durch
            prev = (st[-1].x, st[-1].y)
        for p in run[(0 if joined else 1):]:
            # Stiche länger als Maschinengrenze teilen
            dd = dist(prev, p)
            if dd > s.max_stitch:
                n = int(math.ceil(dd / s.max_stitch))
                for k in range(1, n):
                    st.append(Stitch(prev[0] + (p[0] - prev[0]) * k / n, prev[1] + (p[1] - prev[1]) * k / n))
            if dd > 0.05:
                st.append(Stitch(p[0], p[1]))
                prev = p
        return prev

    @staticmethod
    def _on_cover(cover, a: Pt, b: Pt) -> bool:
        """Liegt der Weg a→b auf Flächen derselben Farbe? Die Enden dürfen um den
        Zugausgleich (bis 0.5 mm) über die Form ragen, die Mitte nicht: Eine Lücke zwischen
        zwei Buchstaben gäbe sonst einen sichtbaren Strich auf dem Stoff."""
        line = LineString([a, b])
        L = line.length
        if L <= 1.2:
            return cover.distance(Point(a)) < 0.5 and cover.distance(Point(b)) < 0.5
        from shapely.ops import substring
        mid = substring(line, 0.5, L - 0.5)
        return mid.difference(cover).length <= 0.02

    def _travel_under(self, future, cover, a: Pt, b: Pt) -> list[Pt] | None:
        """Steppstich-Weg von a nach b, der unter noch nicht gestickten Flächen derselben Farbe
        liegt (an den Enden je 0.8 mm Spielraum auf dem Gestickten) – oder None."""
        from ..engine.fill import inner_path
        d = dist(a, b)
        if d <= 1.2:
            return None
        pa, pb = Point(a), Point(b)
        if future.distance(pa) > 0.8 or future.distance(pb) > 0.8:
            return None
        region = unary_union([future.buffer(0.05), pa.buffer(0.8), pb.buffer(0.8)])
        allowed = future if cover is None else unary_union([future, cover])
        region = region.intersection(allowed.buffer(0.1))
        # Nur ein Korridor um die Gerade: längere Umwege sind ohnehin nicht erlaubt, und die
        # Wegsuche bleibt bei grossen Flächen mit vielen Ecken schnell
        corridor = LineString([a, b]).buffer(max(4.0, 0.5 * d))
        region = region.intersection(corridor).simplify(0.1, preserve_topology=True)
        for poly in polygons_of(region):
            if poly.distance(pa) < 0.05 and poly.distance(pb) < 0.05:
                for inset in (0.15, 0.05, 0.0):
                    path = inner_path(poly, a, b, 2.0, inset=inset, max_len=1.6 * d + 4.0)
                    if path:
                        return list(path) if dist(path[-1], b) < 1e-6 else list(path) + [b]
        return None

    def _travel_inside(self, cover, a: Pt, b: Pt) -> list[Pt] | None:
        """Steppstich-Weg innerhalb der Flächen derselben Farbe von a nach b (oder None)."""
        from ..engine.fill import inner_path
        pa, pb = Point(a), Point(b)
        cache = _COVER_BUF[0]
        if cache is None or cache[0] is not cover:  # dieselbe Fläche für viele Wege: einmal puffern
            cache = (cover, polygons_of(cover.buffer(0.2)))
            _COVER_BUF[0] = cache
        for poly in cache[1]:
            if poly.distance(pa) < 0.8 and poly.distance(pb) < 0.8:  # Zugausgleich ragt etwas über die Form
                path = inner_path(poly, a, b, 2.0, inset=0.25, max_len=self.TRAVEL_ON_TOP_MAX)
                if path and len(path) >= 2:
                    return path
        return None

    @staticmethod
    def _tail(st, n: int = 12) -> list:
        """Die letzten genähten Punkte rückwärts (für den Endlock entlang des Wegs)."""
        out = []
        for x in reversed(st):
            if x.cmd != Cmd.STITCH:
                break
            q = (x.x, x.y)
            if not out or q != out[-1]:
                out.append(q)
            if len(out) >= n:
                break
        if len(out) < 2 and len(st) >= 2:
            out = [(st[-1].x, st[-1].y), (st[-2].x, st[-2].y)]
        return out

    def _end_block(self, block: ColorBlock, cur):
        st = block.stitches
        if self.settings.tie_off and cur is not None and len(st) > 2:
            for p in tie_along(self._tail(st))[1:]:
                st.append(Stitch(p[0], p[1]))
        if cur is not None:
            st.append(Stitch(cur[0], cur[1], Cmd.TRIM))

    # --- Farben ------------------------------------------------------------
    def threads_in_order(self) -> list[Thread]:
        out = []
        last = None
        for o in self.objects:
            if o.visible and o.thread.hex != last:
                out.append(o.thread)
                last = o.thread.hex
        return out

    def invalidate(self):
        self._cache.clear()
