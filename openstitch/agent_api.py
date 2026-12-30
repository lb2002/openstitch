"""Headless JSON-in / JSON-out API for OpenStitch Studio.

Single source of truth shared by:
- the unified CLI (`openstitch.cli`),
- the Model Context Protocol server (`openstitch.mcp_server`), and
- the optional Live GUI Bridge (`openstitch.bridge`).

Every function works cleanly on an in-memory `Design` or a `.ostitch` project file and
returns compact, token-efficient JSON-serializable dicts (never dumping tens of thousands
of raw stitch coordinates into an AI context window).
"""
from __future__ import annotations

import math
import os
import sys
from typing import Any

from shapely import affinity
from shapely.geometry import LineString, MultiLineString, Point, Polygon

from . import APP_NAME, __version__
from .analysis import auto_optimize_design, simulate_stitchout
from .analysis.roundtrip import check_all as check_all_formats
from .auto.digitize import AutoParams, auto_digitize, load_image
from .auto.palette import CATALOG_PALETTES, nearest_thread, set_active_palette
from .core.design import (
    HOOPS,
    ColumnObject,
    Design,
    EmbObject,
    FillObject,
    Hoop,
    RunObject,
    SatinObject,
    compose,
    optimize_object_order,
)
from .core.fabric import FABRICS, fabric_by_id
from .core.machines import MACHINE_PROFILES
from .core.stitchplan import StitchPlan, Thread
from .engine.geom import clean, main_axis_angle, polygons_of
from .engine.pro_tools import create_applique_objects, import_svg
from .fonts_micro import MICRO_SPEC
from .io.formats import FORMAT_NAMES, WRITE_EXT, export_plan, import_file, verify_exported_file
from .io.project import export_worksheet_pdf, load_project, save_project
from .text import TextObject, default_font


def ensure_qt_app():
    """Ensure a Qt application instance exists for headless rendering / PDF / font operations."""
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance()
    if app is None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        app = QApplication(sys.argv[:1] or ["openstitch"])
    return app


def _select_catalog(catalog: str | None) -> None:
    if not catalog:
        return
    cl = catalog.strip().lower()
    for pal in CATALOG_PALETTES:
        if cl == pal.name.lower() or cl == pal.brand.lower() or cl in pal.name.lower() or cl in pal.brand.lower():
            set_active_palette(pal)
            return


def _thread_from_spec(color_hex: str | None, catalog: str | None = None) -> Thread:
    if not color_hex:
        return Thread((20, 36, 77), "Navy")
    t = Thread.from_hex(color_hex)
    if catalog:
        _select_catalog(catalog)
        return nearest_thread(t.color)
    return t


def _find_hoop(spec: str | None) -> Hoop | None:
    if not spec:
        return None
    s = spec.strip().lower()
    for h in HOOPS:
        if h.name.lower() == s or s in h.name.lower() or h.mode.lower() == s:
            return h
    # Custom format: "150x150" or "round:120"
    if s.startswith("round:"):
        d = float(s.split(":", 1)[1])
        return Hoop(f"Round {d:.0f} mm", d, d, round=True, mode="small" if d <= 125 else ("large" if d >= 180 else "medium"))
    if "x" in s:
        parts = s.split("x", 1)
        try:
            w, h = float(parts[0]), float(parts[1])
            mode = "small" if max(w, h) <= 125 else ("jacket" if max(w, h) >= 260 else ("large" if max(w, h) >= 180 else "medium"))
            return Hoop(f"Custom {w:.0f}x{h:.0f} mm", w, h, round=False, mode=mode)
        except ValueError:
            pass
    return None


def _resolve_object(design: Design, selector: int | str) -> tuple[int, EmbObject]:
    """Resolve an object by its numeric `id`, 0-based list index (`#0` or index), or exact name."""
    if isinstance(selector, int):
        for i, o in enumerate(design.objects):
            if o.id == selector:
                return i, o
        if 0 <= selector < len(design.objects):
            return selector, design.objects[selector]
        raise KeyError(f"Object not found: {selector!r}")
    s = str(selector).strip()
    if s.startswith("#") and s[1:].isdigit():
        idx = int(s[1:])
        if 0 <= idx < len(design.objects):
            return idx, design.objects[idx]
    if s.isdigit():
        return _resolve_object(design, int(s))
    for i, o in enumerate(design.objects):
        if o.name == s:
            return i, o
    raise KeyError(f"Object not found: {selector!r}")


def load_any_design(path: str) -> Design:
    ext = os.path.splitext(path)[1].lower()
    if ext == ".ostitch":
        return load_project(path)
    if ext == ".svg":
        return import_svg(path, stroke_as_column=True, optimize_colors=True, overlap_mm=0.25)
    return import_file(path)


def summarize_object(idx: int, obj: EmbObject) -> dict[str, Any]:
    x0, y0, x1, y1 = obj.bounds()
    params = {}
    for attr, *_ in getattr(obj, "PARAMS", ()):
        params[attr] = getattr(obj, attr)
    return {
        "index": idx,
        "id": obj.id,
        "kind": obj.kind,
        "name": obj.name,
        "visible": obj.visible,
        "stop_after": bool(getattr(obj, "stop_after", False)),
        "thread": obj.thread.to_dict(),
        "bounds_mm": [round(x0, 2), round(y0, 2), round(x1, 2), round(y1, 2)],
        "width_mm": round(x1 - x0, 2),
        "height_mm": round(y1 - y0, 2),
        "params": params,
    }


def summarize_design(design: Design, plan: StitchPlan | None = None) -> dict[str, Any]:
    if plan is None:
        plan = design.build_plan()
    x0, y0, x1, y1 = design.bounds()
    return {
        "name": design.name,
        "fabric": design.fabric,
        "stabilizer": getattr(design, "stabilizer", "auto"),
        "trim_policy": design.settings.trim_policy,
        "hoop": {
            "name": design.hoop.name,
            "width_mm": design.hoop.width,
            "height_mm": design.hoop.height,
            "round": design.hoop.round,
            "mode": design.hoop.mode,
            "margin_mm": design.hoop.margin_mm,
        },
        "bounds_mm": [round(x0, 2), round(y0, 2), round(x1, 2), round(y1, 2)],
        "width_mm": round(x1 - x0, 2),
        "height_mm": round(y1 - y0, 2),
        "object_count": len(design.objects),
        "stitch_count": plan.stitch_count,
        "color_blocks": len(plan.blocks),
        "color_changes": plan.color_changes,
        "trim_count": plan.trim_count,
        "thread_length_m": round(plan.thread_length_m(), 2),
        "estimated_minutes": round(plan.estimated_minutes(design.settings.machine_spm), 2),
        "objects": [summarize_object(i, o) for i, o in enumerate(design.objects)],
    }


def report_to_dict(design: Design, plan: StitchPlan, rep, include_formats: bool = False) -> dict[str, Any]:
    findings = []
    for f in rep.findings:
        findings.append({
            "code": f.code,
            "severity": f.severity,
            "count": f.count,
            "is_estimate": f.is_estimate,
            "where_mm": [[round(x, 2), round(y, 2)] for x, y in f.where],
            "data": {k: (round(v, 3) if isinstance(v, float) else v) for k, v in f.data.items()},
        })
    metrics = {}
    for k, v in rep.metrics.items():
        if k == "coverage":
            metrics[k] = {str(ok): round(float(ov), 3) for ok, ov in v.items()} if isinstance(v, dict) else v
        elif isinstance(v, float):
            metrics[k] = round(v, 3)
        else:
            metrics[k] = v
    out: dict[str, Any] = {
        "ok": rep.ok,
        "score": rep.score,
        "fabric": design.fabric,
        "stitch_count": plan.stitch_count,
        "color_blocks": len(plan.blocks),
        "trim_count": plan.trim_count,
        "estimated_minutes": round(plan.estimated_minutes(design.settings.machine_spm), 2),
        "thread_length_m": round(plan.thread_length_m(), 2),
        "metrics": metrics,
        "findings": findings,
    }
    if include_formats:
        out["format_roundtrip"] = [
            {"ext": rt.ext, "ok": rt.ok, "bytes": rt.bytes, "max_error_mm": round(rt.max_error_mm, 3),
             "problems": rt.problems}
            for rt in check_all_formats(plan)
        ]
    return out


# ---------------------------------------------------------------------------
# High-level project operations (used by CLI, MCP, and Bridge)
# ---------------------------------------------------------------------------
def op_list_presets() -> dict[str, Any]:
    return {
        "app": APP_NAME,
        "version": __version__,
        "fabrics": [
            {"id": f.id, "stiffness": f.stiffness, "pull_factor": f.pull_factor,
             "density_factor": f.density_factor, "max_layers": f.max_layers,
             "topping": f.topping, "stabilizer": f.stabilizer, "needle": f.needle}
            for f in FABRICS
        ],
        "hoops": [
            {"name": h.name, "width_mm": h.width, "height_mm": h.height,
             "round": h.round, "mode": h.mode, "margin_mm": h.margin_mm}
            for h in HOOPS
        ],
        "machines": [
            {"id": m.id, "name": m.name, "ext": m.native_ext, "needles": m.needles,
             "default_spm": m.default_spm, "max_stitch_mm": m.max_stitch_mm}
            for m in MACHINE_PROFILES
        ],
        "thread_catalogs": [
            {"name": pal.name, "brand": pal.brand, "colors": len(pal.threads)}
            for pal in CATALOG_PALETTES
        ],
        "export_formats": {ext: FORMAT_NAMES.get(ext, ext.upper()) for ext in WRITE_EXT},
        "builtin_fonts": {"OpenStitch Micro": MICRO_SPEC},
    }


def op_new_project(out_path: str, name: str = "Untitled", fabric: str = "woven",
                   hoop: str | None = None) -> dict[str, Any]:
    d = Design(name=name, fabric=fabric_by_id(fabric).id)
    h = _find_hoop(hoop)
    if h is not None:
        d.hoop = h
    save_project(d, out_path)
    return {"project": os.path.abspath(out_path), "design": summarize_design(d)}


def op_digitize_image(
    image_path: str,
    out_path: str,
    *,
    width_mm: float = 90.0,
    colors: int = 6,
    fabric: str = "woven",
    remove_background: bool = True,
    smoothing: int = 2,
    min_area_mm2: float = 2.0,
    satin_max_mm: float = 6.0,
    run_max_mm: float = 1.1,
    overlap_mm: float = 0.35,
    density: float = 0.42,
    outline: bool = False,
    use_palette: bool = True,
    catalog: str | None = None,
    hoop: str | None = None,
    optimize: bool = True,
) -> dict[str, Any]:
    _select_catalog(catalog)
    rgba = load_image(image_path)
    params = AutoParams(
        width_mm=width_mm,
        colors=colors,
        remove_background=remove_background,
        smoothing=smoothing,
        min_area_mm2=min_area_mm2,
        satin_max_mm=satin_max_mm,
        run_max_mm=run_max_mm,
        overlap_mm=overlap_mm,
        density=density,
        outline=outline,
        use_palette=use_palette,
        fabric=fabric,
    )
    res = auto_digitize(rgba, params)
    d = res.design
    d.name = os.path.splitext(os.path.basename(image_path))[0]
    h = _find_hoop(hoop)
    if h is not None:
        d.hoop = h
    opt_info = None
    if optimize:
        opt = auto_optimize_design(d)
        opt_info = {"before_score": opt.before_score, "after_score": opt.after_score, "changes": opt.changes}
    save_project(d, out_path)
    plan = d.build_plan()
    rep = simulate_stitchout(d, plan)
    return {
        "project": os.path.abspath(out_path),
        "design": summarize_design(d, plan),
        "optimization": opt_info,
        "simulation": report_to_dict(d, plan, rep),
    }


def op_import_svg(
    svg_path: str,
    out_path: str,
    *,
    width_mm: float | None = 90.0,
    fabric: str = "woven",
    stroke_as_column: bool = True,
    optimize_colors: bool = True,
    overlap_mm: float = 0.25,
    catalog: str | None = None,
    hoop: str | None = None,
    optimize: bool = True,
) -> dict[str, Any]:
    _select_catalog(catalog)
    if svg_path.lower().endswith((".pdf", ".ai")):
        # PDF/Illustrator: Vektorpfade direkt; mit echter Schrift/Pixelbildern als Bild digitalisieren
        from .io.pdf_vector import import_vector_logo, render_pdf_page
        d, vres = import_vector_logo(svg_path, target_width_mm=width_mm, fabric=fabric,
                                     stroke_as_column=stroke_as_column, optimize_colors=optimize_colors,
                                     overlap_mm=overlap_mm)
        if d is None or not vres.complete:
            import tempfile
            from PIL import Image
            png = os.path.join(tempfile.mkdtemp(), os.path.splitext(os.path.basename(svg_path))[0] + ".png")
            Image.fromarray(render_pdf_page(svg_path)).save(png)
            res = op_digitize_image(png, out_path, width_mm=width_mm or 90.0, fabric=fabric,
                                    catalog=catalog, hoop=hoop, optimize=optimize)
            res["note"] = "PDF als Bild digitalisiert: " + " ".join(vres.notes or ["keine Vektorpfade gefunden."])
            return res
    else:
        d = None
    d = d or import_svg(
        svg_path,
        target_width_mm=width_mm,
        stroke_as_column=stroke_as_column,
        optimize_colors=optimize_colors,
        overlap_mm=overlap_mm,
        fabric=fabric,
    )
    d.name = os.path.splitext(os.path.basename(svg_path))[0]
    h = _find_hoop(hoop)
    if h is not None:
        d.hoop = h
    opt_info = None
    if optimize:
        opt = auto_optimize_design(d)
        opt_info = {"before_score": opt.before_score, "after_score": opt.after_score, "changes": opt.changes}
    save_project(d, out_path)
    plan = d.build_plan()
    rep = simulate_stitchout(d, plan)
    return {
        "project": os.path.abspath(out_path),
        "design": summarize_design(d, plan),
        "optimization": opt_info,
        "simulation": report_to_dict(d, plan, rep),
    }


def op_inspect(project_path: str) -> dict[str, Any]:
    d = load_any_design(project_path)
    return {"project": os.path.abspath(project_path), "design": summarize_design(d)}


def op_set_context(
    design: Design,
    *,
    fabric: str | None = None,
    hoop: str | None = None,
    machine: str | None = None,
    needles: int | None = None,
    center: bool = False,
    scale_to_width_mm: float | None = None,
    name: str | None = None,
    stabilizer: str | None = None,
    trim_policy: str | None = None,
) -> dict[str, Any]:
    if name:
        design.name = name
    if fabric:
        design.fabric = fabric_by_id(fabric).id
    if stabilizer:
        from .core.fabric import STABILIZERS
        if stabilizer not in STABILIZERS:
            raise ValueError(f"Unknown stabilizer: {stabilizer!r} (one of {', '.join(STABILIZERS)})")
        design.stabilizer = stabilizer
    if trim_policy:
        if trim_policy not in design.settings.TRIM_POLICIES:
            raise ValueError(f"Unknown trim policy: {trim_policy!r} (one of {', '.join(design.settings.TRIM_POLICIES)})")
        design.settings.trim_policy = trim_policy
    if hoop:
        h = _find_hoop(hoop)
        if h is None:
            raise ValueError(f"Unknown hoop: {hoop!r}")
        design.hoop = h
    if machine:
        ml = machine.lower()
        match = next((m for m in MACHINE_PROFILES if ml == m.id.lower() or ml in m.name.lower()), None)
        if match is None:
            raise ValueError(f"Unknown machine profile: {machine!r}")
        design.settings.machine_name = match.name
        design.settings.needles = match.needles
        design.settings.machine_spm = match.default_spm
        design.settings.max_stitch = match.max_stitch_mm
    if needles is not None:
        design.settings.needles = max(1, int(needles))
    if scale_to_width_mm is not None and scale_to_width_mm > 0:
        b = design.bounds()
        cur_w = b[2] - b[0]
        if cur_w > 1e-6:
            s = float(scale_to_width_mm) / cur_w
            for o in design.objects:
                a, bb, dd, e, x, y = o.transform
                if isinstance(o, TextObject):
                    o.height *= s
                    o.letter_spacing *= s
                    o.arc_radius *= s
                    o.transform = (a, bb, dd, e, x * s, y * s)
                else:
                    o.transform = (a * s, bb * s, dd * s, e * s, x * s, y * s)
    if center:
        b = design.bounds()
        if b != (0, 0, 0, 0):
            cx, cy = (b[0] + b[2]) * 0.5, (b[1] + b[3]) * 0.5
            for o in design.objects:
                a, bb, dd, e, x, y = o.transform
                o.transform = (a, bb, dd, e, x - cx, y - cy)
    design.invalidate()
    return summarize_design(design)


def op_edit_object(
    design: Design,
    selector: int | str,
    *,
    params: dict[str, Any] | None = None,
    color_hex: str | None = None,
    catalog: str | None = None,
    name: str | None = None,
    visible: bool | None = None,
    translate_mm: tuple[float, float] | None = None,
    scale: float | None = None,
    rotate_deg: float | None = None,
    convert_kind: str | None = None,
    stop_after: bool | None = None,
) -> dict[str, Any]:
    idx, obj = _resolve_object(design, selector)

    if convert_kind and convert_kind != obj.kind:
        g = obj.world_geom()
        if convert_kind == "satin" and polygons_of(g):
            obj = SatinObject(obj.thread, name=obj.name, geom=clean(g), visible=obj.visible)
            design.objects[idx] = obj
        elif convert_kind == "fill" and polygons_of(g):
            ang = (main_axis_angle(g) + 90) % 180 - 90
            obj = FillObject(obj.thread, name=obj.name, geom=clean(g), angle=round(ang, 1), visible=obj.visible)
            design.objects[idx] = obj
        elif convert_kind == "run" and g is not None and not g.is_empty:
            lines = [LineString(p.exterior.coords) for p in polygons_of(g)]
            geom = lines[0] if len(lines) == 1 else (MultiLineString(lines) if lines else g)
            obj = RunObject(obj.thread, name=obj.name, geom=geom, repeats=1, visible=obj.visible)
            design.objects[idx] = obj
        elif convert_kind == "applique" and polygons_of(g):
            app_objs = create_applique_objects(obj)
            if app_objs:
                design.objects[idx:idx + 1] = app_objs
                design.invalidate()
                return {"converted_to_applique": len(app_objs), "objects": [summarize_object(idx + k, o) for k, o in enumerate(app_objs)]}
        else:
            raise ValueError(f"Cannot convert object kind {obj.kind!r} -> {convert_kind!r}")

    if name is not None:
        obj.name = str(name)
    if visible is not None:
        obj.visible = bool(visible)
    if stop_after is not None:
        obj.stop_after = bool(stop_after)
    if color_hex is not None:
        obj.thread = _thread_from_spec(color_hex, catalog)

    if params:
        valid = {attr: (typ, lo, hi) for attr, _lbl, typ, lo, hi, _st in getattr(obj, "PARAMS", ())}
        for k, v in params.items():
            if k not in valid:
                raise ValueError(f"Unknown parameter {k!r} for {obj.kind} (valid: {sorted(valid)})")
            typ, lo, hi = valid[k]
            if typ is bool:
                setattr(obj, k, bool(v))
            elif typ in (int, float):
                fv = float(v)
                if hi > lo:
                    fv = min(max(fv, lo), hi)
                setattr(obj, k, typ(fv))
            elif isinstance(typ, (list, tuple)):
                if v not in typ:
                    raise ValueError(f"Invalid option {v!r} for {k!r}; expected one of {typ}")
                setattr(obj, k, v)
            else:
                setattr(obj, k, str(v))

    if scale is not None and scale > 0:
        b = obj.bounds()
        cx, cy = (b[0] + b[2]) * 0.5, (b[1] + b[3]) * 0.5
        m_to = (1.0, 0.0, 0.0, 1.0, -cx, -cy)
        m_sc = (scale, 0.0, 0.0, scale, 0.0, 0.0)
        m_bk = (1.0, 0.0, 0.0, 1.0, cx, cy)
        obj.transform = compose(m_bk, compose(m_sc, compose(m_to, obj.transform)))
    if rotate_deg is not None and abs(rotate_deg) > 1e-6:
        b = obj.bounds()
        cx, cy = (b[0] + b[2]) * 0.5, (b[1] + b[3]) * 0.5
        rad = math.radians(rotate_deg)
        c, s = math.cos(rad), math.sin(rad)
        m_to = (1.0, 0.0, 0.0, 1.0, -cx, -cy)
        m_rt = (c, -s, s, c, 0.0, 0.0)
        m_bk = (1.0, 0.0, 0.0, 1.0, cx, cy)
        obj.transform = compose(m_bk, compose(m_rt, compose(m_to, obj.transform)))
    if translate_mm is not None:
        dx, dy = float(translate_mm[0]), float(translate_mm[1])
        a, bb, dd, e, x, y = obj.transform
        obj.transform = (a, bb, dd, e, x + dx, y + dy)

    design.invalidate()
    return summarize_object(idx, obj)


def op_add_text(
    design: Design,
    text: str,
    *,
    height_mm: float = 10.0,
    font: str | None = None,
    color_hex: str = "#14244d",
    catalog: str | None = None,
    x_mm: float = 0.0,
    y_mm: float = 0.0,
    arc_radius: float = 0.0,
    letter_spacing: float = 0.0,
    name: str | None = None,
) -> dict[str, Any]:
    if not font:
        font = MICRO_SPEC if height_mm < 5.0 else default_font()
    elif font.lower() in ("micro", "openstitch micro", "builtin:micro"):
        font = MICRO_SPEC
    th = _thread_from_spec(color_hex, catalog)
    obj = TextObject(
        thread=th,
        name=name or f"Text: {text[:18]}",
        text=text,
        font=font,
        height=float(height_mm),
        letter_spacing=float(letter_spacing),
        arc_radius=float(arc_radius),
        transform=(1.0, 0.0, 0.0, 1.0, float(x_mm), float(y_mm)),
    )
    design.objects.append(obj)
    design.invalidate()
    return summarize_object(len(design.objects) - 1, obj)


def op_add_column(
    design: Design,
    points: list[list[float]],
    *,
    width_mm: float = 3.0,
    color_hex: str = "#14244d",
    catalog: str | None = None,
    spacing: float = 0.4,
    pull_comp: float = 0.15,
    underlay: bool = True,
    name: str = "Satin Column",
) -> dict[str, Any]:
    if len(points) < 2:
        raise ValueError("Column requires at least 2 [x, y] points")
    th = _thread_from_spec(color_hex, catalog)
    obj = ColumnObject(
        thread=th,
        name=name,
        geom=LineString([(float(p[0]), float(p[1])) for p in points]),
        width=float(width_mm),
        spacing=float(spacing),
        pull_comp=float(pull_comp),
        underlay=bool(underlay),
    )
    design.objects.append(obj)
    design.invalidate()
    return summarize_object(len(design.objects) - 1, obj)


def op_add_shape(
    design: Design,
    *,
    obj_kind: str = "fill",
    polygon: list[list[float]] | None = None,
    holes: list[list[list[float]]] | None = None,
    line: list[list[float]] | None = None,
    circle: dict[str, float] | None = None,
    rect: dict[str, float] | None = None,
    color_hex: str = "#14244d",
    catalog: str | None = None,
    angle: float = 45.0,
    spacing: float = 0.42,
    name: str = "Shape",
) -> dict[str, Any]:
    geom = None
    if circle is not None:
        geom = Point(float(circle.get("cx", 0)), float(circle.get("cy", 0))).buffer(float(circle["r"]), quad_segs=32)
    elif rect is not None:
        x = float(rect.get("x", 0))
        y = float(rect.get("y", 0))
        w = float(rect["w"])
        h = float(rect["h"])
        geom = Polygon([(x, y), (x + w, y), (x + w, y + h), (x, y + h)])
    elif polygon is not None:
        pts = [(float(p[0]), float(p[1])) for p in polygon]
        hs = [[(float(p[0]), float(p[1])) for p in hole] for hole in (holes or [])]
        geom = clean(Polygon(pts, hs))
    elif line is not None:
        geom = LineString([(float(p[0]), float(p[1])) for p in line])
    else:
        raise ValueError("Provide one of: circle, rect, polygon, or line")

    th = _thread_from_spec(color_hex, catalog)
    if obj_kind == "run":
        if isinstance(geom, Polygon):
            geom = LineString(geom.exterior.coords)
        obj: EmbObject = RunObject(thread=th, name=name, geom=geom, repeats=1)
    elif obj_kind == "satin":
        obj = SatinObject(thread=th, name=name, geom=geom, spacing=float(spacing))
    else:
        obj = FillObject(thread=th, name=name, geom=geom, angle=float(angle), spacing=float(spacing))
    design.objects.append(obj)
    design.invalidate()
    return summarize_object(len(design.objects) - 1, obj)


def op_delete_object(design: Design, selector: int | str) -> dict[str, Any]:
    idx, obj = _resolve_object(design, selector)
    design.objects.pop(idx)
    design.invalidate()
    return {"deleted_id": obj.id, "deleted_name": obj.name, "remaining": len(design.objects)}


def op_reorder_objects(design: Design, order: list[int | str] | None = None,
                       optimize: bool = False) -> dict[str, Any]:
    if optimize:
        design.objects = optimize_object_order(design.objects)
    elif order is not None:
        new_objs = []
        seen = set()
        for sel in order:
            _, o = _resolve_object(design, sel)
            if o.id not in seen:
                new_objs.append(o)
                seen.add(o.id)
        for o in design.objects:
            if o.id not in seen:
                new_objs.append(o)
        design.objects = new_objs
    design.invalidate()
    return summarize_design(design)


def op_render_preview(
    design: Design,
    out_png: str,
    *,
    px_per_mm: float = 8.0,
    realistic: bool = True,
    show_jumps: bool = False,
    show_hoop: bool = True,
    show_findings: bool = True,
    highlight_selector: int | str | None = None,
) -> dict[str, Any]:
    """Render realistic 3D thread stitch-out PNG with optional hoop & diagnostic markers."""
    ensure_qt_app()
    from PySide6.QtCore import QPointF, QRectF, Qt
    from PySide6.QtGui import QColor, QImage, QPainter, QPen
    from .render import draw_plan

    plan = design.build_plan()
    x0, y0, x1, y1 = plan.bounds()
    if show_hoop:
        hw, hh = design.hoop.width * 0.5, design.hoop.height * 0.5
        x0, y0 = min(x0, -hw), min(y0, -hh)
        x1, y1 = max(x1, hw), max(y1, hh)
    margin = 4.0
    # Cap output image to <= 2048 px on longest side for fast multimodal LLM viewing
    span = max(x1 - x0 + 2 * margin, y1 - y0 + 2 * margin, 1.0)
    eff_ppm = min(float(px_per_mm), 2048.0 / span)
    w = max(64, int(math.ceil((x1 - x0 + 2 * margin) * eff_ppm)))
    h = max(64, int(math.ceil((y1 - y0 + 2 * margin) * eff_ppm)))

    img = QImage(w, h, QImage.Format_ARGB32_Premultiplied)
    img.fill(QColor(245, 243, 238))
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.scale(eff_ppm, eff_ppm)
    p.translate(-x0 + margin, -y0 + margin)

    if show_hoop:
        hw, hh = design.hoop.width * 0.5, design.hoop.height * 0.5
        pen = QPen(QColor(150, 155, 165), 0.6, Qt.DashLine)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        if design.hoop.round:
            p.drawEllipse(QRectF(-hw, -hh, design.hoop.width, design.hoop.height))
        else:
            p.drawRect(QRectF(-hw, -hh, design.hoop.width, design.hoop.height))

    draw_plan(p, plan, realistic=realistic, show_jumps=show_jumps, px_per_mm=eff_ppm)

    if highlight_selector is not None:
        _, obj = _resolve_object(design, highlight_selector)
        bx0, by0, bx1, by1 = obj.bounds()
        p.setPen(QPen(QColor(30, 130, 255), 0.7, Qt.SolidLine))
        p.setBrush(Qt.NoBrush)
        p.drawRect(QRectF(bx0 - 0.8, by0 - 0.8, (bx1 - bx0) + 1.6, (by1 - by0) + 1.6))

    rep = None
    if show_findings:
        rep = simulate_stitchout(design, plan)
        for f in rep.findings:
            col = QColor(225, 45, 45, 220) if f.severity == "error" else QColor(235, 145, 20, 210)
            p.setPen(QPen(col, 0.7))
            p.setBrush(Qt.NoBrush)
            for wx, wy in f.where[:8]:
                p.drawEllipse(QPointF(wx, wy), 2.2, 2.2)

    p.end()
    os.makedirs(os.path.dirname(os.path.abspath(out_png)), exist_ok=True)
    if not img.save(out_png):
        raise OSError(f"Failed to save preview PNG to {out_png}")
    return {
        "png_path": os.path.abspath(out_png),
        "width_px": w,
        "height_px": h,
        "px_per_mm": round(eff_ppm, 2),
        "stitch_count": plan.stitch_count,
        "score": rep.score if rep is not None else None,
    }


def op_export(
    design: Design,
    out_path: str,
    *,
    verify: bool = True,
    pdf_worksheet: str | None = None,
) -> dict[str, Any]:
    plan = design.build_plan()
    if plan.stitch_count == 0:
        raise ValueError("Design has 0 stitches; nothing to export.")
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    ext = os.path.splitext(out_path)[1].lower().lstrip(".")
    if ext == "png":
        return op_render_preview(design, out_path)
    exp_kw: dict[str, Any] = {}
    if ext == "exp":
        mname = getattr(design.settings, "machine_name", "")
        prof = next((m for m in MACHINE_PROFILES if m.name == mname), None)
        if prof is not None:
            exp_kw["trim_mode"] = prof.trim_mode
    export_plan(plan, out_path, **exp_kw)
    result: dict[str, Any] = {
        "exported_path": os.path.abspath(out_path),
        "format": ext.upper(),
        "bytes": os.path.getsize(out_path),
        "stitch_count": plan.stitch_count,
        "color_blocks": len(plan.blocks),
        "trim_count": plan.trim_count,
    }
    if verify and ext in ("dst", "pes", "exp", "jef", "vp3", "xxx", "u01", "pec", "tbf"):
        result["verification"] = verify_exported_file(out_path, expected_plan=plan)
    if pdf_worksheet:
        ensure_qt_app()
        export_worksheet_pdf(design, plan, pdf_worksheet)
        result["worksheet_pdf"] = os.path.abspath(pdf_worksheet)
    return result
