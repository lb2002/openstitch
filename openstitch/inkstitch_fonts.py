"""Ink/Stitch-Schriften als Buchstaben-Vorlage.

Ink/Stitch (Open Source, GPL) liefert über 100 von Hand digitalisierte Stickschriften mit: je
Buchstabe Satinsäulen mit Schienen und Sprossen, Verbindungs-Steppstiche und Füllungen, in
Stickreihenfolge. Der Probestick TREEMONT mit „Marcellus SC“ zeigte: diese Buchstaben sind
sauberer als alles, was eine automatische Umwandlung aus TrueType-Umrissen liefert.

Dieses Modul liest die Schriften direkt aus einer lokalen Ink/Stitch-Installation (es wird nichts
mitgeliefert oder kopiert) und übernimmt nur die *Form* (Schienen, Sprossen, Wege, Reihenfolge).
Dichte, Unterlage, Zugausgleich und Stichlänge kommen aus dem OpenStitch-Profil für Stoff und
Vlies – die Werte in den Schriftdateien (Dichte 0.3 mm, Zugausgleich 0.3 mm) sind für Baumwolle
ohne Vlies zu dicht (Probestick: starker Zug).

Spezifikation einer Schrift: ``inkstitch:<Ordnername>``, z. B. ``inkstitch:marcelusSC_FI``.
"""
from __future__ import annotations

import json
import math
import os
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from functools import lru_cache

from .engine.geom import dist

Pt = tuple[float, float]

PREFIX = "inkstitch:"
DISPLAY_PREFIX = "Ink/Stitch · "

NS = {
    "svg": "http://www.w3.org/2000/svg",
    "inkscape": "http://www.inkscape.org/namespaces/inkscape",
    "sodipodi": "http://sodipodi.sourceforge.net/DTD/sodipodi-0.dtd",
    "inkstitch": "http://inkstitch.org/namespace",
}
_INK = "{%s}" % NS["inkscape"]
_ISN = "{%s}" % NS["inkstitch"]
_SODI = "{%s}" % NS["sodipodi"]

PX_MM = 25.4 / 96.0


def is_inkstitch_font(spec: str | None) -> bool:
    return bool(spec) and str(spec).startswith(PREFIX)


def font_roots() -> list[str]:
    """Ordner, in denen Ink/Stitch-Schriften liegen können (nur vorhandene)."""
    roots: list[str] = []
    env = os.environ.get("OPENSTITCH_INKSTITCH_FONTS", "")
    roots += [p for p in env.split(os.pathsep) if p]
    rel = os.path.join("inkscape", "extensions", "inkstitch", "inkstitch", "fonts")
    if sys.platform.startswith("win"):
        roots.append(os.path.join(os.environ.get("APPDATA", ""), rel))
    elif sys.platform == "darwin":
        roots.append(os.path.expanduser(os.path.join("~/Library/Application Support/org.inkscape.Inkscape/config", rel)))
    roots.append(os.path.expanduser(os.path.join("~/.config", rel)))
    out = []
    for r in roots:
        if r and os.path.isdir(r) and r not in out:
            out.append(r)
    return out


@lru_cache(maxsize=1)
def _font_dirs() -> dict[str, str]:
    """Ordnername → Pfad aller gefundenen Schriften (erste Fundstelle gewinnt)."""
    out: dict[str, str] = {}
    for root in font_roots():
        try:
            names = sorted(os.listdir(root))
        except OSError:
            continue
        for n in names:
            p = os.path.join(root, n)
            if os.path.isfile(os.path.join(p, "font.json")):
                out.setdefault(n, p)
    return out


def list_inkstitch_fonts() -> dict[str, str]:
    """Anzeigename → Spezifikation (``inkstitch:<ordner>``)."""
    out = {}
    for n, p in _font_dirs().items():
        try:
            with open(os.path.join(p, "font.json"), encoding="utf-8") as f:
                name = json.load(f).get("name") or n
        except (OSError, ValueError):
            name = n
        out[DISPLAY_PREFIX + name] = PREFIX + n
    return out


# --------------------------------------------------------------- Datenmodell
@dataclass
class Element:
    kind: str                       # "satin" | "run" | "fill"
    paths: list[list[Pt]]           # satin: [schiene0, schiene1, sprosse…]; run: [weg…]; fill: Ringe
    attrs: dict = field(default_factory=dict)

    def mapped(self, f) -> "Element":
        return Element(self.kind, [[f(p) for p in path] for path in self.paths], self.attrs)


@dataclass
class Glyph:
    elements: list[Element]


@dataclass
class InkFont:
    name: str
    folder: str
    leading: float
    adv_default: float
    adv_space: float
    adv: dict
    kerning: dict
    glyphs: dict
    baseline_y: float
    cap_units: float
    letter_case: str = ""

    def glyph_for(self, ch: str) -> Glyph | None:
        if self.letter_case == "upper":
            ch = ch.upper()
        elif self.letter_case == "lower":
            ch = ch.lower()
        g = self.glyphs.get(ch)
        if g is None and ch.upper() in self.glyphs:
            g = self.glyphs[ch.upper()]
        if g is None and ch.lower() in self.glyphs:
            g = self.glyphs[ch.lower()]
        return g

    def advance(self, ch: str) -> float:
        if ch == " ":
            return self.adv_space
        return float(self.adv.get(ch, self.adv_default))


# --------------------------------------------------------------- SVG lesen
def _style(el) -> dict:
    st = {}
    for k in ("fill", "stroke", "display"):
        if k in el.attrib:
            st[k] = el.attrib[k].strip()
    for part in el.attrib.get("style", "").split(";"):
        if ":" in part:
            k, v = part.split(":", 1)
            st[k.strip().lower()] = v.strip()
    return st


def _guides(root) -> dict[str, float]:
    """Hilfslinien (Inkscape: Position mit y nach oben ab Dokumentunterkante)."""
    out = {}
    for g in root.iter(_SODI + "guide"):
        lab = (g.get(_INK + "label") or "").strip().lower()
        pos = g.get("position", "")
        try:
            _, y = (float(v) for v in pos.replace(" ", "").split(","))
        except ValueError:
            continue
        if lab:
            out[lab] = y
    return out


def _parse_glyph_layer(layer, mat) -> Glyph:
    from .engine.pro_tools import _apply_mat, _mat_mul, _parse_svg_path_d, _parse_transform

    elements: list[Element] = []

    def walk(el, m, inherited):
        tag = el.tag.split("}")[-1]
        if tag in ("defs", "metadata", "title", "desc", "namedview", "symbol"):
            return
        own = _style(el)
        if own.get("display", "").lower() == "none":
            return  # ausgeblendete Hilfsformen (Vorlage, Umriss) stickt Ink/Stitch nicht
        st = {**inherited, **{k: v for k, v in own.items() if k in ("fill", "stroke")}}
        m2 = _mat_mul(m, _parse_transform(el.get("transform")))
        if tag == "g":
            for c in el:
                walk(c, m2, st)
            return
        if tag != "path":
            return  # <use> (Ink/Stitch-Befehlssymbole), Text usw. ignorieren
        if el.get(_INK + "connector-type") or el.get(_INK + "connection-start"):
            return  # Verbindungslinie eines Befehlssymbols
        subs = [(_apply_mat(m2, pts), closed) for pts, closed in _parse_svg_path_d(el.get("d", ""))]
        subs = [(p, c) for p, c in subs if len(p) >= 2]
        if not subs:
            return
        attrs = {k[len(_ISN):]: v for k, v in el.attrib.items() if k.startswith(_ISN)}
        if attrs.get("satin_column", "").lower() == "true":
            if len(subs) >= 2:
                elements.append(Element("satin", [p for p, _ in subs], attrs))
            return
        fill = st.get("fill", "black")
        if fill and fill.lower() not in ("none", "transparent") and any(c for _, c in subs):
            elements.append(Element("fill", [p for p, c in subs if c], attrs))
        stroke = st.get("stroke", "none")
        if stroke and stroke.lower() not in ("none", "transparent"):
            for p, c in subs:
                elements.append(Element("run", [p + [p[0]] if c else p], attrs))

    for c in layer:
        walk(c, mat, {})
    return Glyph(elements)


@lru_cache(maxsize=16)
def load_font(spec: str) -> InkFont:
    from .engine.pro_tools import _IDENT, _parse_transform

    folder_name = spec[len(PREFIX):] if is_inkstitch_font(spec) else spec
    # Nur Schriften aus den bekannten Ink/Stitch-Ordnern: die Angabe stammt aus Projektdateien
    # und darf keinen beliebigen Pfad öffnen (kein „..“, keine Laufwerks-/Netzwerkpfade)
    folder = _font_dirs().get(folder_name)
    if folder is None:
        raise FileNotFoundError(f"Ink/Stitch-Schrift {folder_name!r} nicht gefunden")
    with open(os.path.join(folder, "font.json"), encoding="utf-8") as f:
        meta = json.load(f)
    variant = meta.get("default_variant") or "→"
    svgs = [os.path.join(folder, f"{variant}.svg")]
    if not os.path.isfile(svgs[0]):
        # neuere Schriften: Ordner je Schreibrichtung mit mehreren SVG-Dateien (Hiragana, Katakana …)
        sub = os.path.join(folder, variant)
        svgs = sorted(os.path.join(sub, n) for n in os.listdir(sub) if n.endswith(".svg")) if os.path.isdir(sub) else []
    if not svgs:
        svgs = sorted(os.path.join(folder, n) for n in os.listdir(folder) if n.endswith(".svg"))
    if not svgs:
        for n in sorted(os.listdir(folder)):
            sub = os.path.join(folder, n)
            if os.path.isdir(sub):
                svgs = sorted(os.path.join(sub, m) for m in os.listdir(sub) if m.endswith(".svg"))
                if svgs:
                    break
    if not svgs:
        raise FileNotFoundError(f"Ink/Stitch-Schrift {folder_name!r}: keine SVG-Datei")
    glyphs: dict[str, Glyph] = {}
    root = None
    for path in svgs:
        r = ET.parse(path).getroot()
        if root is None:
            root = r
        for layer in r.iter("{%s}g" % NS["svg"]):
            lab = layer.get(_INK + "label") or ""
            if not lab.startswith("GlyphLayer-"):
                continue
            name = lab[len("GlyphLayer-"):]
            g = _parse_glyph_layer(layer, _parse_transform(layer.get("transform")) if layer.get("transform") else _IDENT)
            if g.elements:
                glyphs.setdefault(name, g)
    vb = [float(v) for v in (root.get("viewBox") or "").replace(",", " ").split()] or [0.0] * 4
    if len(vb) == 4 and vb[3] > 0:
        doc_h = vb[3]
    else:
        from .engine.pro_tools import _svg_len
        doc_h = _svg_len(root.get("height"), 0.0)
    guides = _guides(root)
    baseline = doc_h - guides.get("baseline", 0.0)
    cap = None
    if "caps" in guides:
        cap = guides["caps"] - guides.get("baseline", 0.0)
    # Nachmessen am H (I, E, T …): die Hilfslinien mancher Schriften stimmen nicht (Vorlage aus
    # einer anderen Schrift kopiert). Weicht die Messung > 15 % ab, gilt die Messung.
    for ref in ("H", "I", "E", "T", "L", "N"):
        if ref in glyphs:
            ys = [p[1] for e in glyphs[ref].elements for path in e.paths for p in path]
            m_base, m_cap = max(ys), max(ys) - min(ys)
            if not cap or cap <= 0 or abs(baseline - m_base) > 0.15 * m_cap or abs(cap - m_cap) > 0.15 * m_cap:
                baseline, cap = m_base, m_cap
            break
    cap = cap if cap and cap > 0 else float(meta.get("units_per_em", 100)) * 0.7
    return InkFont(
        name=meta.get("name") or folder_name, folder=folder,
        leading=float(meta.get("leading") or meta.get("units_per_em") or doc_h or 100),
        adv_default=float(meta.get("horiz_adv_x_default") or meta.get("units_per_em") or 100),
        adv_space=float(meta.get("horiz_adv_x_space") or 0.3 * (meta.get("units_per_em") or 100)),
        adv={k: float(v) for k, v in (meta.get("horiz_adv_x") or {}).items()},
        kerning={k: float(v) for k, v in (meta.get("kerning_pairs") or {}).items()},
        glyphs=glyphs, baseline_y=baseline, cap_units=cap,
        letter_case=meta.get("letter_case") or "")


# --------------------------------------------------------------- Satz
def layout(text: str, spec: str, cap_mm: float, letter_spacing: float = 0.0):
    """→ Liste (zeichen, [Element in mm, Grundlinie y=0, y nach unten], mitte_x), Zeilen zentriert."""
    font = load_font(spec)
    s = cap_mm / font.cap_units
    out = []
    for li, line in enumerate(text.split("\n")):
        x = 0.0
        prev = None
        row = []
        for ch in line:
            if prev is not None:
                x += font.kerning.get(f"{prev} {ch}", 0.0) * s
            adv = font.advance(ch) * s
            g = font.glyph_for(ch) if ch.strip() else None
            if g is not None:
                y0 = li * font.leading * s
                ox = x

                def f(p, ox=ox, y0=y0):
                    return (ox + p[0] * s, y0 + (p[1] - font.baseline_y) * s)
                row.append((ch, [e.mapped(f) for e in g.elements], x + adv / 2))
            x += adv + letter_spacing
            prev = ch
        shift = -(x - letter_spacing) / 2 if line else 0.0
        out.extend((ch, [e.mapped(lambda p, d=shift: (p[0] + d, p[1])) for e in els], cx + shift)
                   for ch, els, cx in row)
    return out


def element_geom(e: Element):
    """Fläche, die ein Element bedeckt (für Auswahl, Abdeckung, Vorschau)."""
    from shapely.geometry import LineString, Polygon
    from shapely.ops import unary_union

    if e.kind == "satin":
        r0, r1 = _rails(e)
        p = Polygon(list(r0) + list(reversed(r1)))
        return p if p.is_valid else p.buffer(0)
    if e.kind == "fill":
        from .engine.geom import clean
        polys = [Polygon(r) for r in e.paths if len(r) >= 3]
        g = None
        for p in polys:
            p = p.buffer(0)
            g = p if g is None else g.symmetric_difference(p)
        return clean(g, 0.01) if g is not None else Polygon()
    return unary_union([LineString(p).buffer(0.2) for p in e.paths if len(p) >= 2])


def _split_rails(paths: list[list[Pt]]):
    """Schienen und Sprossen einer Satinsäule. Die Reihenfolge der Teilpfade ist in den
    Schriften nicht festgelegt (Sprossen stehen oft zwischen den Schienen): Schienen sind das
    Paar, das jede andere Linie kreuzt und sich selbst höchstens an den Enden berührt."""
    if len(paths) <= 2:
        return paths[0], paths[-1], []
    from shapely.geometry import LineString, Point
    lines = [LineString(p) for p in paths]
    n = len(lines)
    best = None
    for i in range(n):
        for j in range(i + 1, n):
            others = [k for k in range(n) if k not in (i, j)]
            if not all(lines[k].intersects(lines[i]) and lines[k].intersects(lines[j]) for k in others):
                continue
            inter = lines[i].intersection(lines[j])
            ends = [Point(p) for p in (paths[i][0], paths[i][-1], paths[j][0], paths[j][-1])]
            touches_mid = not inter.is_empty and any(
                min(q.distance(e) for e in ends) > 0.5
                for q in (getattr(inter, "geoms", None) or [inter]))
            key = (touches_mid, -(len(paths[i]) + len(paths[j])), i, j)
            if best is None or key < best[0]:
                best = (key, i, j)
    if best is None:
        return paths[0], paths[1], paths[2:]
    _, i, j = best
    return paths[i], paths[j], [p for k, p in enumerate(paths) if k not in (i, j)]


def _rails(e: Element):
    r0, r1, _ = _split_rails(e.paths)
    rev = e.attrs.get("reverse_rails", "none")
    if rev in ("first", "both"):
        r0 = r0[::-1]
    if rev in ("second", "both"):
        r1 = r1[::-1]
    if rev == "none" and dist(r0[0], r1[0]) + dist(r0[-1], r1[-1]) > dist(r0[0], r1[-1]) + dist(r0[-1], r1[0]):
        r1 = r1[::-1]  # Schienen gegenläufig gezeichnet (Ink/Stitch dreht sie automatisch)
    if e.attrs.get("swap_satin_rails", "").lower() == "true":
        r0, r1 = r1, r0
    return r0, r1


# --------------------------------------------------------------- Stiche
def satin_seq(e: Element, *, pull_comp: float, density_group: str, density_scale: float,
              density_loosen: float = 1.0,
              max_stitch: float, underlay_style: str, underlay: bool = True) -> list[Pt]:
    """Eine Satinsäule wie in Ink/Stitch: Unterlage hin und zurück, dann der Satin vom Anfang
    der Schienen zum Ende (die Schrift ist darauf digitalisiert: der nächste Verbindungsweg
    beginnt am Säulenende)."""
    from .engine.geom import resample_path
    from .engine.glyph_template import _pairs
    from .engine.satin import _respace, _underlay, _zigzag, table_spacing

    r0, r1 = _rails(e)
    rungs = [p for p in _split_rails(e.paths)[2] if len(p) >= 2]
    pairs = _pairs(r0, r1, rungs, 0.05)
    cross = []
    for L, R in pairs:
        w = dist(L, R)
        c = ((L[0] + R[0]) / 2, (L[1] + R[1]) / 2)
        if w > 1e-6 and pull_comp > 0:
            ux, uy = (R[0] - L[0]) / w, (R[1] - L[1]) / w
            L = (L[0] - ux * pull_comp, L[1] - uy * pull_comp)
            R = (R[0] + ux * pull_comp, R[1] + uy * pull_comp)
        cross.append((c, L, R))
    if len(cross) < 2:
        return []
    cross = _respace(cross, lambda w: table_spacing(w, density_group, density_scale, density_loosen))
    widths = [dist(L, R) for _, L, R in cross]
    wavg = sum(widths) / len(widths)
    seq: list[Pt] = []
    if underlay and wavg > 1.2:
        ul = _underlay(cross, wavg, table_spacing(wavg, density_group), underlay_style)
        if ul and dist(ul[-1], cross[0][0]) > 1.0:
            back = resample_path([ul[-1]] + [c for c, _, _ in reversed(cross)], 2.5)
            ul = ul + back[1:]
        seq.extend(ul)
    seq.extend(_zigzag(cross, max_stitch))
    return seq


def run_seq(e: Element, max_len: float | None = None) -> list[Pt]:
    from .engine.geom import adaptive_run
    from .engine.running import bean_path

    path = e.paths[0]
    try:
        L = float(e.attrs.get("running_stitch_length_mm", 2.0))
        tol = float(e.attrs.get("running_stitch_tolerance_mm", 0.2))
        rep = int(float((e.attrs.get("bean_stitch_repeats", "") or "0").split()[0]))
    except ValueError:
        L, tol, rep = 2.0, 0.2, 0
    if max_len is not None:
        L = max_len
    pts = adaptive_run(path, max_len=max(0.8, L), tol=max(0.05, min(tol, 0.3)))
    if rep > 0 and len(pts) >= 2:
        pts = bean_path(pts, rep)
    return pts
