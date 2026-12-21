"""Speichern/Laden von editierbaren OpenStitch-Projekten (.ostitch) und Produktionsblatt-Export."""
from __future__ import annotations

import datetime as _dt
import json
import os

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import (
    QColor, QFont, QFontDatabase, QFontMetrics, QImage, QPageLayout, QPageSize, QPainter, QPdfWriter, QPen,
)
from shapely.errors import GEOSException

from .. import APP_NAME, __version__
from ..core.design import HOOPS, Design, Hoop, Settings, object_from_dict
from ..core.fabric import fabric_by_id
from ..core.stitchplan import StitchPlan
from ..i18n import fmt_int, machine_display_name, tr
from ..render import draw_plan, render_image


def save_project(design: Design, path: str) -> None:
    data = {
        "app": APP_NAME,
        "version": __version__,
        "name": design.name,
        "fabric": design.fabric,
        "stabilizer": design.stabilizer,
        "hoop": {
            "name": design.hoop.name,
            "width": design.hoop.width,
            "height": design.hoop.height,
            "round": design.hoop.round,
            "mode": design.hoop.mode,
            "margin_mm": design.hoop.margin_mm,
        },
        "settings": design.settings.__dict__,
        "objects": [o.to_dict() for o in design.objects],
    }
    # Erst in eine Temp-Datei schreiben: ein Fehler mitten im Schreiben darf das alte Projekt nicht zerstören
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def _load_hoop(h: dict) -> Hoop:
    hoop = Hoop(str(h.get("name", "Rahmen")), float(h.get("width", 150)), float(h.get("height", 150)),
                bool(h.get("round", True)), str(h.get("mode", "medium")), float(h.get("margin_mm", 4.5)))
    if not (10 <= hoop.width <= 2000 and 10 <= hoop.height <= 2000):
        raise ValueError("invalid hoop size")
    return hoop


def _load_settings(values: dict) -> Settings:
    st = Settings(**{k: v for k, v in values.items() if k in Settings.__annotations__})
    st.max_stitch = min(max(float(st.max_stitch), 1.0), 12.7)
    st.min_trim = min(max(float(st.min_trim), 0.0), 50.0)
    st.jump_no_trim = min(max(float(st.jump_no_trim), 0.0), 12.0)
    st.needles = max(1, int(st.needles))
    if st.trim_policy not in Settings.TRIM_POLICIES:
        st.trim_policy = "minimal"
    return st


def _stabilizer(v) -> str:
    from ..core.fabric import STABILIZERS
    return v if v in STABILIZERS else "auto"


def load_project(path: str) -> Design:
    """Lädt ein Projekt. Beschädigte Dateien ergeben einen ValueError mit lesbarem Text."""
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            data = json.load(f)
        objs = [object_from_dict(od) for od in data.get("objects", [])]
        return Design(objects=objs, hoop=_load_hoop(data.get("hoop", {})),
                      settings=_load_settings(data.get("settings", {})), name=str(data.get("name", "Projekt")),
                      fabric=fabric_by_id(data.get("fabric")).id,
                      stabilizer=_stabilizer(data.get("stabilizer")))
    except OSError:
        raise
    except (ValueError, KeyError, TypeError, AttributeError, IndexError, GEOSException) as exc:
        raise ValueError(tr("err_project_damaged").format(name=os.path.basename(path))) from exc


_PDF_FONT_CACHE: list[str] = []


def _ensure_pdf_font_family() -> str:
    """Register a real TrueType font so QPdfWriter embeds crisp glyphs even in QT_QPA_PLATFORM=offscreen."""
    if _PDF_FONT_CACHE:
        return _PDF_FONT_CACHE[0]
    candidates = [
        # Windows
        (r"C:\Windows\Fonts\segoeui.ttf", r"C:\Windows\Fonts\segoeuib.ttf"),
        (r"C:\Windows\Fonts\arial.ttf", r"C:\Windows\Fonts\arialbd.ttf"),
        (r"C:\Windows\Fonts\calibri.ttf", r"C:\Windows\Fonts\calibrib.ttf"),
        # macOS
        ("/System/Library/Fonts/Supplemental/Arial.ttf", "/System/Library/Fonts/Supplemental/Arial Bold.ttf"),
        ("/Library/Fonts/Arial.ttf", "/Library/Fonts/Arial Bold.ttf"),
        # Linux
        ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
        ("/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
         "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"),
    ]
    for reg, bold in candidates:
        if os.path.isfile(reg):
            fid = QFontDatabase.addApplicationFont(reg)
            if os.path.isfile(bold):
                QFontDatabase.addApplicationFont(bold)
            fams = QFontDatabase.applicationFontFamilies(fid)
            if fams:
                _PDF_FONT_CACHE.append(fams[0])
                return fams[0]
    _PDF_FONT_CACHE.append("Arial")
    return "Arial"


def _auto_preview_bg(plan: StitchPlan) -> tuple[int, int, int]:
    """Choose a dark slate proofing backdrop if the design has light/white threads, else warm cloth."""
    if not plan.blocks:
        return (245, 243, 238)
    light_stitches = 0
    total_stitches = 0
    for b in plan.blocks:
        r, g, bl = b.thread.color
        lum = 0.299 * r + 0.587 * g + 0.114 * bl
        cnt = sum(1 for s in b.stitches if s.cmd == 0)
        total_stitches += cnt
        if lum >= 205:
            light_stitches += cnt
    if total_stitches > 0 and (light_stitches / total_stitches) >= 0.25:
        return (29, 36, 48)
    return (245, 243, 238)


def export_worksheet_pdf(
    design: Design,
    plan: StitchPlan,
    path: str,
    machine_name: str | None = None,
    preview_bg: tuple[int, int, int] | None = None,
) -> None:
    """Erzeugt ein druckfertiges Produktionsblatt (A4 PDF, 300 DPI) inkl. 1:1 Positionier-Schablone."""
    mach_str = machine_name or getattr(design.settings, "machine_name", "Universal Standard (15 Nadeln)")
    mach_str = machine_display_name(mach_str)
    max_nd = max(1, getattr(design.settings, "needles", 15))
    fab = fabric_by_id(design.fabric)
    fam = _ensure_pdf_font_family()

    pdf = QPdfWriter(path)
    pdf.setPageSize(QPageSize(QPageSize.A4))
    pdf.setResolution(300)
    p = QPainter(pdf)
    p.setRenderHint(QPainter.Antialiasing, True)
    W, H = pdf.width(), pdf.height()
    m = int(W * 0.055)
    inner_w = W - 2 * m

    def make_font(pt: float, bold: bool = False) -> QFont:
        f = QFont(fam)
        f.setPointSizeF(pt)
        f.setBold(bold)
        return f

    def draw_fit(rect: QRectF, text: str, font: QFont, color: QColor,
                 align: int = int(Qt.AlignLeft | Qt.AlignVCenter)):
        p.save()
        p.setClipRect(rect)
        p.setFont(font)
        p.setPen(color)
        fm = QFontMetrics(font, pdf)
        elided = fm.elidedText(text, Qt.ElideRight, max(10, int(rect.width())))
        p.drawText(rect, align, elided)
        p.restore()

    # ---- Header ----
    draw_fit(QRectF(m, m, inner_w, 95), tr("pdf_title").format(design.name), make_font(15, True), QColor(20, 24, 32))
    now_str = _dt.datetime.now().strftime(tr("pdf_date_fmt"))
    draw_fit(
        QRectF(m, m + 90, inner_w, 55),
        tr("pdf_created").format(app=f"{APP_NAME} Studio {__version__}", date=now_str),
        make_font(8.5), QColor(100, 108, 120),
    )

    # Subtle accent divider line
    p.setPen(QPen(QColor(215, 220, 228), 3))
    p.drawLine(m, m + 155, W - m, m + 155)

    # ---- Kennzahlen-Box (2 x 4 Grid) ----
    x0, y0, x1, y1 = plan.bounds()
    bw, bh = x1 - x0, y1 - y0
    box_y = m + 185
    box_h = 250
    p.setPen(QPen(QColor(212, 218, 226), 3))
    p.setBrush(QColor(248, 249, 252))
    p.drawRoundedRect(QRectF(m, box_y, inner_w, box_h), 18, 18)

    stats = [
        (tr("pdf_total_stitches"), fmt_int(plan.stitch_count)),
        (tr("pdf_size"), f"{bw:.1f} x {bh:.1f} mm"),
        (tr("pdf_color_changes"), tr("pdf_blocks_val").format(plan.color_changes, len(plan.blocks))),
        (tr("pdf_trims"), f"{plan.trim_count}"),
        (tr("pdf_hoop"), f"{design.hoop.display_name} ({design.hoop.width:.0f}x{design.hoop.height:.0f})"),
        (tr("pdf_runtime").format(design.settings.machine_spm),
         f"{plan.estimated_minutes(design.settings.machine_spm):.1f} {tr('stats_min')}"),
        (tr("pdf_thread_usage"), f"{plan.thread_length_m():.1f} m"),
        (tr("pdf_machine"), mach_str),
    ]
    pad_x = 32
    col_w = (inner_w - 2 * pad_x) / 4.0
    for idx, (k, v) in enumerate(stats):
        r, c = divmod(idx, 4)
        cx = m + pad_x + c * col_w
        cy = box_y + 22 + r * 112
        draw_fit(QRectF(cx, cy, col_w - 20, 40), k, make_font(7.5), QColor(105, 112, 124))
        draw_fit(QRectF(cx, cy + 40, col_w - 20, 56), v, make_font(9.5, True), QColor(20, 24, 32))

    # ---- Vorschau links + Farbsequenz rechts ----
    mid_y = box_y + box_h + 55
    prev_w = int(inner_w * 0.50)
    prev_h = int(inner_w * 0.44)
    bg = preview_bg if preview_bg is not None else _auto_preview_bg(plan)
    p.setPen(QPen(QColor(205, 212, 222), 3))
    p.setBrush(QColor(*bg))
    p.drawRoundedRect(QRectF(m, mid_y, prev_w, prev_h), 18, 18)

    img: QImage = render_image(plan, px_per_mm=12.0, margin_mm=4.0, background=bg)
    scaled = img.scaled(prev_w - 44, prev_h - 44, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    ix = m + (prev_w - scaled.width()) // 2
    iy = mid_y + (prev_h - scaled.height()) // 2
    p.drawImage(ix, iy, scaled)

    # Subtle alignment crosshair ticks on preview border
    cx_prev, cy_prev = m + prev_w // 2, mid_y + prev_h // 2
    tick_col = QColor(160, 175, 195, 150) if sum(bg) < 350 else QColor(120, 130, 145, 150)
    p.setPen(QPen(tick_col, 2))
    p.drawLine(cx_prev, mid_y + 8, cx_prev, mid_y + 28)
    p.drawLine(cx_prev, mid_y + prev_h - 28, cx_prev, mid_y + prev_h - 8)
    p.drawLine(m + 8, cy_prev, m + 28, cy_prev)
    p.drawLine(m + prev_w - 28, cy_prev, m + prev_w - 8, cy_prev)

    # Nadel-/Farbsequenz-Tabelle rechts (exakt innerhalb inner_w!)
    tx = m + prev_w + 48
    tw = W - m - tx
    draw_fit(QRectF(tx, mid_y, tw, 52), tr("pdf_sequence").format(max_nd), make_font(10.5, True), QColor(20, 24, 32))

    needle_map: dict[str, int] = {}
    for b in plan.blocks:
        if b.thread.hex not in needle_map:
            needle_map[b.thread.hex] = (len(needle_map) % max_nd) + 1

    ry = mid_y + 68
    row_h = 92
    for bi, b in enumerate(plan.blocks[:10]):
        if ry + row_h > mid_y + prev_h + 20:
            break
        n_st = sum(1 for s in b.stitches if s.cmd == 0)
        needle = needle_map[b.thread.hex]
        p.setPen(QPen(QColor(175, 180, 190), 2))
        p.setBrush(QColor(*b.thread.color))
        p.drawRoundedRect(QRectF(tx, ry + 8, 56, 56), 10, 10)

        label = b.thread.name or b.thread.hex
        if b.thread.code and b.thread.code not in label:
            label = f"{label} ({b.thread.code})"
        draw_fit(QRectF(tx + 72, ry + 2, tw - 74, 42), f"{bi + 1}. {tr('needle')} {needle}: {label}",
                 make_font(8.5, True), QColor(20, 24, 32))
        draw_fit(QRectF(tx + 72, ry + 42, tw - 74, 36),
                 f"{fmt_int(n_st)} {tr('stats_stitches')}  |  {b.thread.hex.upper()}"
                 + (f"  |  {b.thread.brand}" if b.thread.brand else ""),
                 make_font(7.5), QColor(100, 108, 120))
        ry += row_h

    # ---- Operator Setup Bar (Fabric, Stabilizer, Needle, Topping) ----
    op_y = mid_y + prev_h + 50
    op_h = 135
    p.setPen(QPen(QColor(212, 218, 226), 3))
    p.setBrush(QColor(248, 249, 252))
    p.drawRoundedRect(QRectF(m, op_y, inner_w, op_h), 16, 16)
    setup_cols = [
        ("Fabric Profile", fab.id.replace("_", " ").title()),
        ("Stabilizer", fab.stabilizer.title()),
        ("Needle", f"{fab.needle} (Ballpoint for knits)"),
        ("Topping", "Water-soluble film" if fab.topping or fab.id in ("pique", "jersey") else "Optional"),
    ]
    sc_w = (inner_w - 64) / 4.0
    for idx, (k, v) in enumerate(setup_cols):
        sx = m + 32 + idx * sc_w
        draw_fit(QRectF(sx, op_y + 20, sc_w - 16, 36), k, make_font(7.5), QColor(105, 112, 124))
        draw_fit(QRectF(sx, op_y + 56, sc_w - 16, 52), v, make_font(9.0, True), QColor(20, 24, 32))

    # ---- 1:1 True-Size Placement Template (300 DPI -> 11.811 px/mm) ----
    tpl_y = op_y + op_h + 55
    tpl_h = H - m - tpl_y
    px_per_mm_1to1 = 300.0 / 25.4
    if tpl_h > 300 and bw > 0 and bh > 0:
        draw_fit(
            QRectF(m, tpl_y, inner_w, 48),
            f"1:1 Actual-Size Placement Template ({bw:.1f} x {bh:.1f} mm — Print at 100% Scale)",
            make_font(9.5, True), QColor(20, 24, 32),
        )
        box_tpl_y = tpl_y + 54
        box_tpl_h = H - m - box_tpl_y
        # Printer-friendly clean white template area (saves ink when printing at 100% scale!)
        p.setPen(QPen(QColor(185, 192, 204), 3, Qt.DashLine))
        p.setBrush(QColor(255, 255, 255))
        p.drawRoundedRect(QRectF(m, box_tpl_y, inner_w, box_tpl_h), 16, 16)

        # Fit 1:1 if it fits inside box, otherwise scale down and label clearly
        need_w = bw * px_per_mm_1to1
        need_h = bh * px_per_mm_1to1
        scale_1to1 = 1.0
        if need_w > inner_w - 160 or need_h > box_tpl_h - 160:
            scale_1to1 = min((inner_w - 160) / need_w, (box_tpl_h - 160) / need_h)
        ppm = px_per_mm_1to1 * scale_1to1
        tcx = m + inner_w * 0.5
        tcy = box_tpl_y + box_tpl_h * 0.5

        # Compact contrast patch tightly behind the logo when stitching white/light thread
        if sum(bg) < 350:
            pw = (bw + 12.0) * ppm
            ph = (bh + 12.0) * ppm
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(*bg))
            p.drawRoundedRect(QRectF(tcx - pw * 0.5, tcy - ph * 0.5, pw, ph), 18, 18)

        # Full-span crosshair axes through exact design center for physical hooping alignment
        p.setPen(QPen(QColor(145, 155, 170), 2, Qt.DashLine))
        p.drawLine(int(m + 24), int(tcy), int(W - m - 24), int(tcy))
        p.drawLine(int(tcx), int(box_tpl_y + 24), int(tcx), int(box_tpl_y + box_tpl_h - 24))

        p.save()
        p.translate(tcx - ((x0 + x1) * 0.5) * ppm, tcy - ((y0 + y1) * 0.5) * ppm)
        p.scale(ppm, ppm)
        draw_plan(p, plan, realistic=True, show_jumps=False, px_per_mm=ppm)
        p.restore()

        # Center target reticle & ruler labels
        p.setPen(QPen(QColor(220, 45, 55, 180), 3))
        p.drawLine(int(tcx - 24), int(tcy), int(tcx + 24), int(tcy))
        p.drawLine(int(tcx), int(tcy - 24), int(tcx), int(tcy + 24))
        draw_fit(
            QRectF(m + 24, box_tpl_y + box_tpl_h - 52, inner_w - 48, 40),
            f"Center crosshair = hoop origin (0, 0)  |  Scale: {scale_1to1 * 100:.0f}%  |  {bw:.1f} x {bh:.1f} mm",
            make_font(7.5), QColor(100, 108, 120), int(Qt.AlignCenter),
        )

    p.end()
