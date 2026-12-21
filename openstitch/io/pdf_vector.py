"""PDF- und Illustrator-Logos (.pdf, .ai) als Vektoren übernehmen.

Logos kommen von Agenturen oft als PDF oder AI (ab Illustrator 9 ist eine .ai-Datei intern ein
PDF). Vektoren sind viel besser als ein Pixelbild: Kanten exakt, Farben exakt, Grösse bekannt.

Ablauf: Mit pdfium (pypdfium2) werden alle Pfad-Objekte der Seite gelesen – Punkte, Bézier-
Kurven, Füll- und Linienfarbe, Linienbreite, Füllregel, Transformationsmatrix (auch in
verschachtelten Form-XObjects). Daraus entsteht eine SVG-Datei in echter Grösse (mm), die der
bewährte SVG-Import (engine.pro_tools.import_svg) zu Stickobjekten macht.

Enthält die Seite Schrift als echte Schriftzeichen oder eingebettete Pixelbilder, lassen sich
diese nicht als Pfad lesen. Dann wird die Seite stattdessen hochauflösend gerendert und über die
Bild-Digitalisierung verarbeitet (``render_pdf_page``).
"""
from __future__ import annotations

import ctypes
import os
import tempfile
from dataclasses import dataclass, field

import numpy as np

PT_TO_MM = 25.4 / 72.0


@dataclass
class PdfVectorResult:
    svg: str | None                       # SVG-Text (None, wenn keine Pfade gefunden)
    paths: int = 0                         # übernommene Pfade
    text_objects: int = 0                  # Schriftzeichen-Objekte (nicht übernommen)
    image_objects: int = 0                 # eingebettete Pixelbilder (nicht übernommen)
    width_mm: float = 0.0
    height_mm: float = 0.0
    notes: list[str] = field(default_factory=list)

    @property
    def complete(self) -> bool:
        """True, wenn das Logo vollständig aus Vektorpfaden besteht."""
        return self.svg is not None and self.text_objects == 0 and self.image_objects == 0


def _mat_mul(a, b):
    """Affine Matrizen (a,b,c,d,e,f) wie in PDF: x' = a*x + c*y + e, y' = b*x + d*y + f; a∘b."""
    a1, b1, c1, d1, e1, f1 = a
    a2, b2, c2, d2, e2, f2 = b
    return (a1 * a2 + b1 * c2, a1 * b2 + b1 * d2,
            c1 * a2 + d1 * c2, c1 * b2 + d1 * d2,
            e1 * a2 + f1 * c2 + e2, e1 * b2 + f1 * d2 + f2)


def _matrix(raw, obj):
    m = raw.FS_MATRIX()
    if raw.FPDFPageObj_GetMatrix(obj, m):
        return (m.a, m.b, m.c, m.d, m.e, m.f)
    return (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


def _color(raw, obj, getter):
    r, g, b, a = (ctypes.c_uint() for _ in range(4))
    if not getter(obj, r, g, b, a):
        return None
    return r.value, g.value, b.value, a.value


def _path_d(raw, obj, m, page_h):
    """Pfad als SVG-``d`` in Seitenkoordinaten (y nach unten, Einheit pt)."""
    n = raw.FPDFPath_CountSegments(obj)
    x, y = ctypes.c_float(), ctypes.c_float()
    a, b, c, d, e, f = m

    def tp(px, py):
        return a * px + c * py + e, page_h - (b * px + d * py + f)

    out = []
    pend = []
    for i in range(n):
        seg = raw.FPDFPath_GetPathSegment(obj, i)
        raw.FPDFPathSegment_GetPoint(seg, x, y)
        t = raw.FPDFPathSegment_GetType(seg)
        X, Y = tp(x.value, y.value)
        if t == raw.FPDF_SEGMENT_MOVETO:
            out.append(f"M{X:.3f} {Y:.3f}")
        elif t == raw.FPDF_SEGMENT_LINETO:
            out.append(f"L{X:.3f} {Y:.3f}")
        elif t == raw.FPDF_SEGMENT_BEZIERTO:
            pend.append((X, Y))
            if len(pend) == 3:
                (x1, y1), (x2, y2), (x3, y3) = pend
                out.append(f"C{x1:.3f} {y1:.3f} {x2:.3f} {y2:.3f} {x3:.3f} {y3:.3f}")
                pend = []
        if raw.FPDFPathSegment_GetClose(seg):
            out.append("Z")
    return " ".join(out)


def pdf_to_svg(path: str, page_index: int = 0) -> PdfVectorResult:
    import pypdfium2 as pdfium
    import pypdfium2.raw as raw

    pdf = pdfium.PdfDocument(path)
    try:
        if page_index >= len(pdf):
            raise ValueError(f"Seite {page_index + 1} gibt es nicht (Datei hat {len(pdf)} Seiten).")
        page = pdf[page_index]
        page_w, page_h = page.get_size()
        res = PdfVectorResult(svg=None, width_mm=page_w * PT_TO_MM, height_mm=page_h * PT_TO_MM)
        elems: list[str] = []

        def visit(obj, ctm):
            t = raw.FPDFPageObj_GetType(obj)
            m = _mat_mul(_matrix(raw, obj), ctm)
            if t == raw.FPDF_PAGEOBJ_FORM:
                for k in range(raw.FPDFFormObj_CountObjects(obj)):
                    visit(raw.FPDFFormObj_GetObject(obj, k), m)
                return
            if t == raw.FPDF_PAGEOBJ_TEXT:
                res.text_objects += 1
                return
            if t == raw.FPDF_PAGEOBJ_IMAGE or t == raw.FPDF_PAGEOBJ_SHADING:
                res.image_objects += 1
                return
            if t != raw.FPDF_PAGEOBJ_PATH:
                return
            fillmode, stroke = ctypes.c_int(), ctypes.c_int()
            raw.FPDFPath_GetDrawMode(obj, fillmode, stroke)
            d = _path_d(raw, obj, m, page_h)
            if not d:
                return
            attrs = []
            fc = _color(raw, obj, raw.FPDFPageObj_GetFillColor) if fillmode.value else None
            if fc and fc[3] > 0:
                attrs.append(f'fill="#{fc[0]:02x}{fc[1]:02x}{fc[2]:02x}"')
                if fc[3] < 255:
                    attrs.append(f'fill-opacity="{fc[3] / 255:.3f}"')
                if fillmode.value == raw.FPDF_FILLMODE_ALTERNATE:
                    attrs.append('fill-rule="evenodd"')
            else:
                attrs.append('fill="none"')
            sc = _color(raw, obj, raw.FPDFPageObj_GetStrokeColor) if stroke.value else None
            if sc and sc[3] > 0:
                w = ctypes.c_float()
                raw.FPDFPageObj_GetStrokeWidth(obj, w)
                scale = (abs(m[0] * m[3] - m[1] * m[2])) ** 0.5 or 1.0
                attrs.append(f'stroke="#{sc[0]:02x}{sc[1]:02x}{sc[2]:02x}" '
                             f'stroke-width="{max(w.value, 0.1) * scale:.3f}"')
            if 'fill="none"' in attrs and not any(a.startswith("stroke=") for a in attrs):
                return
            elems.append(f'<path d="{d}" {" ".join(attrs)}/>')
            res.paths += 1

        ident = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
        for k in range(raw.FPDFPage_CountObjects(page.raw)):
            visit(raw.FPDFPage_GetObject(page.raw, k), ident)

        # Weisser Seitenhintergrund (ganzseitiges weisses Rechteck) ist kein Teil des Logos
        elems = [e for e in elems if not _is_page_background(e, page_w, page_h)]
        res.paths = len(elems)
        if res.text_objects:
            res.notes.append(f"{res.text_objects} Schriftzeichen-Objekte sind echte Schrift, nicht Pfade "
                             "(in Illustrator: Schrift → In Pfade umwandeln).")
        if res.image_objects:
            res.notes.append(f"{res.image_objects} eingebettete Pixelbilder/Verläufe können nicht als Vektor "
                             "übernommen werden.")
        if elems:
            res.svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{res.width_mm:.3f}mm" '
                       f'height="{res.height_mm:.3f}mm" viewBox="0 0 {page_w:.3f} {page_h:.3f}">\n'
                       + "\n".join(elems) + "\n</svg>\n")
        return res
    finally:
        pdf.close()


def _is_page_background(elem: str, w: float, h: float) -> bool:
    if 'fill="#ffffff"' not in elem or "stroke=" in elem:
        return False
    import re
    nums = [float(v) for v in re.findall(r"-?\d+\.?\d*", elem.split('d="')[1].split('"')[0])]
    xs, ys = nums[0::2], nums[1::2]
    if not xs:
        return False
    return (max(xs) - min(xs)) >= 0.95 * w and (max(ys) - min(ys)) >= 0.95 * h


def render_pdf_page(path: str, page_index: int = 0, px_long_side: int = 2400) -> np.ndarray:
    """Seite als RGBA-Bild (weisser Hintergrund → transparent, für die Bild-Digitalisierung)."""
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(path)
    try:
        page = pdf[page_index]
        w, h = page.get_size()
        scale = px_long_side / max(w, h)
        img = page.render(scale=scale, may_draw_forms=True, rev_byteorder=True).to_numpy()
    finally:
        pdf.close()
    img = np.ascontiguousarray(img[..., :3])
    return np.dstack([img, np.full(img.shape[:2], 255, np.uint8)])


def import_vector_logo(path: str, target_width_mm: float | None = None, fabric: str = "woven",
                       page_index: int = 0, **svg_kwargs):
    """PDF/AI → Design (über SVG). Gibt (Design | None, PdfVectorResult) zurück; None heisst:
    keine brauchbaren Vektoren – dann ``render_pdf_page`` + Bild-Digitalisierung verwenden."""
    from ..engine.pro_tools import import_svg

    res = pdf_to_svg(path, page_index)
    if res.svg is None:
        return None, res
    fd, tmp = tempfile.mkstemp(suffix=".svg")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(res.svg)
        d = import_svg(tmp, target_width_mm=target_width_mm, fabric=fabric, **svg_kwargs)
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass
    d.name = os.path.splitext(os.path.basename(path))[0]
    return d, res
