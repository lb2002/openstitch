"""Baut die Buchstaben-Vorlagen (engine/glyph_templates/*.json) aus einer Ink/Stitch-Stickschrift.

Ink/Stitch-Schriften (github.com/inkstitch/embroidery-fonts) sind von Hand digitalisiert: jeder
Buchstabe besteht aus Satinsäulen (zwei Schienen + Sprossen) in einer durchdachten Reihenfolge.
Wir übernehmen davon nur den *Aufbau* (welche Säulen, Richtung, Reihenfolge, wo sie sich
überlappen). Die Breiten kommen später aus dem echten Umriss des Logos.

    python tools/build_glyph_templates.py <font-ordner>/ltr.svg <name> [Zeichen]
"""
from __future__ import annotations

import json
import os
import sys
import xml.etree.ElementTree as ET

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from shapely.geometry import LineString

from openstitch.engine.pro_tools import (
    _IDENT,
    _apply_mat,
    _mat_mul,
    _parse_svg_path_d,
    _parse_transform,
)

LABEL = "{http://www.inkscape.org/namespaces/inkscape}label"
INK = "{http://inkstitch.org/namespace}"
DEFAULT_CHARS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789&?!.,-/"


def _rails_and_rungs(subs):
    """Wie Ink/Stitch: Sprossen schneiden genau zwei andere Pfade, Schienen sind der Rest."""
    lines = [LineString(p) for p in subs]
    if len(subs) <= 2:
        return subs[:2], []
    counts = [sum(lines[i].intersects(lines[j]) for j in range(len(lines)) if j != i) for i in range(len(lines))]
    if len(subs) == 3:
        rails = [i for i in range(3) if counts[i] == 1]
    else:
        rails = [i for i in range(len(subs)) if counts[i] > 2]
    if len(rails) != 2:
        rails = sorted(range(len(subs)), key=lambda i: -lines[i].length)[:2]
        rails.sort()
    rungs = [subs[i] for i in range(len(subs)) if i not in rails]
    return [subs[i] for i in rails], rungs


def build(svg_path: str, chars: str = DEFAULT_CHARS) -> dict:
    root = ET.parse(svg_path).getroot()
    glyphs: dict[str, list] = {}

    def walk(el, m, glyph):
        t = el.get("transform")
        if t:
            m = _mat_mul(m, _parse_transform(t))
        lab = el.get(LABEL) or ""
        if lab.startswith("GlyphLayer-"):
            glyph = lab[len("GlyphLayer-"):]
            glyphs[glyph] = []
        if el.tag.endswith("path") and glyph is not None and el.get("d") \
                and el.get(INK + "satin_column") == "True":
            subs = [list(_apply_mat(m, pts)) for pts, _closed in _parse_svg_path_d(el.get("d"))]
            subs = [s for s in subs if len(s) >= 2]
            rails, rungs = _rails_and_rungs(subs)
            if len(rails) == 2:
                glyphs[glyph].append({
                    "r0": [[round(x, 2), round(y, 2)] for x, y in rails[0]],
                    "r1": [[round(x, 2), round(y, 2)] for x, y in rails[1]],
                    "rungs": [[[round(x, 2), round(y, 2)] for x, y in r] for r in rungs],
                })
        for c in el:
            walk(c, m, glyph)

    walk(root, _IDENT, None)
    return {ch: cols for ch, cols in glyphs.items() if ch in chars and cols}


def _license_text(name: str) -> str:
    p = os.path.join(os.path.dirname(__file__), "..", "openstitch", "engine", "glyph_templates", "LICENSE-%s.txt" % name)
    with open(p, encoding="utf-8") as f:
        return f.read()


def _license_name(name: str) -> str:
    t = _license_text(name)
    if "CC-BY-SA" in t or "by-sa" in t:
        return "CC BY-SA 4.0 (Ink/Stitch-Bearbeitung), siehe LICENSE-%s.txt" % name
    return "SIL Open Font License 1.1, siehe LICENSE-%s.txt" % name


if __name__ == "__main__":
    src, name = sys.argv[1], sys.argv[2]
    chars = sys.argv[3] if len(sys.argv) > 3 else DEFAULT_CHARS
    data = {"name": name, "source": "Ink/Stitch embroidery-fonts: " + os.path.basename(os.path.dirname(src)),
            "license": _license_name(name),
            "glyphs": build(src, chars)}
    out = os.path.join(os.path.dirname(__file__), "..", "openstitch", "engine", "glyph_templates", name + ".py")
    with open(out, "w", encoding="utf-8") as f:
        f.write('"""Buchstaben-Vorlage (Ink/Stitch-Stickschrift), Lizenz siehe LICENSE-%s.txt.\n'
                'Erzeugt mit tools/build_glyph_templates.py – nicht von Hand ändern."""\n# flake8: noqa\n' % name)
        f.write("DATA = " + json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n")
        # Lizenztext im Modul: so ist er auch in der .exe dabei (PyInstaller packt nur .py sicher ein)
        f.write("LICENSE_TEXT = " + json.dumps(_license_text(name), ensure_ascii=False) + "\n")
    print(out, len(data["glyphs"]), "Zeichen – in glyph_templates/__init__.py in TEMPLATES eintragen")
