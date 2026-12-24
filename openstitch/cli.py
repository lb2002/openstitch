"""Unified headless CLI for OpenStitch Studio (`python -m openstitch.cli`).

Every command emits clean JSON to stdout (human-readable or pipeable into AI agents,
shell scripts, and CI) and returns exit code 0 on success or 1 on error.

Examples:
    python -m openstitch.cli presets
    python -m openstitch.cli digitize logo.png -o logo.ostitch --width 90 --colors 4 --fabric pique
    python -m openstitch.cli import-svg logo.svg -o logo.ostitch --width 95 --fabric woven
    python -m openstitch.cli inspect logo.ostitch
    python -m openstitch.cli edit logo.ostitch 0 --convert satin --param spacing=0.38 --color "#14244d"
    python -m openstitch.cli optimize logo.ostitch
    python -m openstitch.cli simulate logo.ostitch --formats
    python -m openstitch.cli render logo.ostitch -o preview.png
    python -m openstitch.cli export logo.ostitch -o logo.dst --pdf sheet.pdf
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any

from .agent_api import (
    load_any_design,
    op_add_column,
    op_add_shape,
    op_add_text,
    op_delete_object,
    op_digitize_image,
    op_edit_object,
    op_export,
    op_import_svg,
    op_inspect,
    op_list_presets,
    op_new_project,
    op_render_preview,
    op_reorder_objects,
    op_set_context,
    report_to_dict,
    summarize_design,
)
from .analysis import auto_optimize_design, simulate_stitchout
from .core.fabric import fabric_by_id
from .io.project import save_project


def _parse_kv(items: list[str] | None) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for item in items or []:
        if "=" not in item:
            raise ValueError(f"Expected key=value, got {item!r}")
        k, v = item.split("=", 1)
        k = k.strip()
        vl = v.strip().lower()
        if vl in ("true", "yes", "on"):
            out[k] = True
        elif vl in ("false", "no", "off"):
            out[k] = False
        else:
            try:
                out[k] = int(v) if v.strip().lstrip("+-").isdigit() else float(v)
            except ValueError:
                out[k] = v.strip()
    return out


def _save_if_project(design, path: str, out: str | None) -> str:
    target = out or path
    if not target.lower().endswith(".ostitch"):
        target = os.path.splitext(target)[0] + ".ostitch"
    save_project(design, target)
    return os.path.abspath(target)


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="openstitch-cli",
        description="OpenStitch Studio headless CLI (JSON output for scripts & AI agents)",
    )
    sub = ap.add_subparsers(dest="cmd", required=True)

    # presets
    sub.add_parser("presets", help="List available fabrics, hoops, machines, catalogs, and formats")

    # new
    p = sub.add_parser("new", help="Create an empty .ostitch project")
    p.add_argument("out", help="Output .ostitch path")
    p.add_argument("--name", default="Untitled")
    p.add_argument("--fabric", default="woven")
    p.add_argument("--hoop", default=None)

    # digitize (raster image -> .ostitch)
    p = sub.add_parser("digitize", help="Auto-digitize a PNG/JPG/WebP logo into an editable .ostitch project")
    p.add_argument("image", help="Input image path")
    p.add_argument("-o", "--out", required=True, help="Output .ostitch project path")
    p.add_argument("--width", type=float, default=90.0, help="Target design width in mm")
    p.add_argument("--colors", type=int, default=6, help="Max thread colors")
    p.add_argument("--fabric", default="woven", help="Fabric ID (woven, pique, jersey, fleece, towel, twill_cap, ...)")
    p.add_argument("--hoop", default=None, help="Hoop name or WxH (e.g. '150x150' or 'round:120')")
    p.add_argument("--catalog", default=None, help="Thread catalog (e.g. 'Madeira Polyneon 40')")
    p.add_argument("--smoothing", type=int, default=2, help="Contour smoothing 0..4")
    p.add_argument("--density", type=float, default=0.42, help="Base fill spacing in mm")
    p.add_argument("--satin-max", type=float, default=6.0, help="Max width in mm for satin classification")
    p.add_argument("--overlap", type=float, default=0.35, help="Overlap lip in mm against gaps")
    p.add_argument("--keep-bg", action="store_true", help="Do not auto-remove outer background")
    p.add_argument("--outline", action="store_true", help="Add satin outline around motif")
    p.add_argument("--no-optimize", action="store_true", help="Skip closed-loop post-optimization")

    # import-svg
    p = sub.add_parser("import-svg", help="Import an SVG vector logo into an editable .ostitch project")
    p.add_argument("svg", help="Input SVG path")
    p.add_argument("-o", "--out", required=True, help="Output .ostitch project path")
    p.add_argument("--width", type=float, default=90.0, help="Target width in mm (0 = preserve physical SVG size)")
    p.add_argument("--fabric", default="woven")
    p.add_argument("--hoop", default=None)
    p.add_argument("--catalog", default=None)
    p.add_argument("--overlap", type=float, default=0.25)
    p.add_argument("--no-columns", action="store_true", help="Buffer SVG strokes as polygon Satin instead of ColumnObject")
    p.add_argument("--no-optimize", action="store_true", help="Skip closed-loop post-optimization")

    # inspect
    p = sub.add_parser("inspect", help="Inspect project objects, colors, parameters, and stitch summary")
    p.add_argument("file", help="Path to .ostitch, .svg, or embroidery file")

    # context
    p = sub.add_parser("context", help="Update design fabric, hoop, machine, scale, or centering")
    p.add_argument("file", help="Path to .ostitch project")
    p.add_argument("-o", "--out", default=None)
    p.add_argument("--fabric", default=None)
    p.add_argument("--hoop", default=None)
    p.add_argument("--machine", default=None)
    p.add_argument("--needles", type=int, default=None)
    p.add_argument("--width", type=float, default=None, help="Scale full design to width in mm")
    p.add_argument("--center", action="store_true", help="Center design at hoop origin (0, 0)")
    p.add_argument("--name", default=None)
    p.add_argument("--stabilizer", default=None, choices=["auto", "cutaway", "tearaway", "none"],
                   help="Stabilizer (none: looser satin, light underlay)")
    p.add_argument("--trim-policy", dest="trim_policy", default=None, choices=["minimal", "standard", "alle"],
                   help="minimal: one colour stitched without trims (connecting threads)")

    # edit
    p = sub.add_parser("edit", help="Edit an object's parameters, color, transform, or stitch kind")
    p.add_argument("file", help="Path to .ostitch project")
    p.add_argument("object", help="Object id, #index, or name")
    p.add_argument("-o", "--out", default=None)
    p.add_argument("--param", action="append", help="Set parameter key=value (repeatable)")
    p.add_argument("--color", default=None, help="Thread hex color (e.g. #14244d)")
    p.add_argument("--catalog", default=None, help="Snap color to thread catalog")
    p.add_argument("--name", default=None)
    p.add_argument("--visible", choices=["true", "false"], default=None)
    p.add_argument("--dx", type=float, default=None)
    p.add_argument("--dy", type=float, default=None)
    p.add_argument("--scale", type=float, default=None)
    p.add_argument("--rotate", type=float, default=None)
    p.add_argument("--convert", choices=["fill", "satin", "run", "applique"], default=None)

    # add-text
    p = sub.add_parser("add-text", help="Add text / monogram object (auto-uses OpenStitch Micro below 5 mm)")
    p.add_argument("file", help="Path to .ostitch project")
    p.add_argument("text", help="Text string")
    p.add_argument("-o", "--out", default=None)
    p.add_argument("--height", type=float, default=10.0)
    p.add_argument("--font", default=None, help="Font path or 'micro'")
    p.add_argument("--color", default="#14244d")
    p.add_argument("--catalog", default=None)
    p.add_argument("--x", type=float, default=0.0)
    p.add_argument("--y", type=float, default=0.0)
    p.add_argument("--arc", type=float, default=0.0, help="Arc radius in mm (+ top arc, - bottom arc)")
    p.add_argument("--spacing", type=float, default=0.0, help="Extra letter spacing in mm")
    p.add_argument("--name", default=None)

    # add-column
    p = sub.add_parser("add-column", help="Add a mitered satin column along a JSON polyline [[x,y], ...]")
    p.add_argument("file", help="Path to .ostitch project")
    p.add_argument("--points", required=True, help="JSON array of [x, y] mm coordinates")
    p.add_argument("-o", "--out", default=None)
    p.add_argument("--width", type=float, default=3.0)
    p.add_argument("--color", default="#14244d")
    p.add_argument("--catalog", default=None)
    p.add_argument("--spacing", type=float, default=0.4)
    p.add_argument("--pull-comp", type=float, default=0.15)
    p.add_argument("--name", default="Satin Column")

    # delete
    p = sub.add_parser("delete", help="Delete an object by id, #index, or name")
    p.add_argument("file")
    p.add_argument("object")
    p.add_argument("-o", "--out", default=None)

    # reorder
    p = sub.add_parser("reorder", help="Optimize stitch order or set explicit object order")
    p.add_argument("file")
    p.add_argument("-o", "--out", default=None)
    p.add_argument("--optimize", action="store_true", help="Minimize color changes & jumps safely")
    p.add_argument("--order", nargs="*", help="Explicit list of object IDs / #indices")

    # simulate
    p = sub.add_parser("simulate", help="Run virtual stitch-out physics & rule check")
    p.add_argument("file")
    p.add_argument("--fabric", default=None)
    p.add_argument("--needles", type=int, default=None)
    p.add_argument("--formats", action="store_true", help="Also verify round-trip export to all formats")

    # optimize
    p = sub.add_parser("optimize", help="Closed-loop auto-optimization using virtual stitch-out")
    p.add_argument("file")
    p.add_argument("-o", "--out", default=None)
    p.add_argument("--passes", type=int, default=4)
    p.add_argument("--no-fit", action="store_true", help="Do not scale/center if outside hoop")
    p.add_argument("--no-order", action="store_true", help="Do not reorder objects")

    # render
    p = sub.add_parser("render", help="Render 3D thread stitch-out preview PNG (with optional finding markers)")
    p.add_argument("file")
    p.add_argument("-o", "--out", required=True, help="Output PNG path")
    p.add_argument("--ppm", type=float, default=8.0, help="Pixels per mm")
    p.add_argument("--jumps", action="store_true", help="Draw jump stitches")
    p.add_argument("--no-hoop", action="store_true")
    p.add_argument("--no-findings", action="store_true")
    p.add_argument("--highlight", default=None, help="Highlight object id / #index / name")

    # export
    p = sub.add_parser("export", help="Export machine embroidery file (DST/PES/EXP/JEF/VP3/U01) + verify")
    p.add_argument("file")
    p.add_argument("-o", "--out", required=True, help="Output file (.dst, .pes, .exp, .jef, .vp3, .u01, ...)")
    p.add_argument("--no-verify", action="store_true")
    p.add_argument("--pdf", default=None, help="Optional production worksheet PDF path")

    return ap


def run_cli(argv: list[str] | None = None) -> int:
    ap = build_parser()
    args = ap.parse_args(argv)
    try:
        if args.cmd == "presets":
            res = op_list_presets()
        elif args.cmd == "new":
            res = op_new_project(args.out, name=args.name, fabric=args.fabric, hoop=args.hoop)
        elif args.cmd == "digitize":
            res = op_digitize_image(
                args.image, args.out,
                width_mm=args.width, colors=args.colors, fabric=args.fabric,
                remove_background=not args.keep_bg, smoothing=args.smoothing,
                satin_max_mm=args.satin_max, overlap_mm=args.overlap,
                density=args.density, outline=args.outline, catalog=args.catalog,
                hoop=args.hoop, optimize=not args.no_optimize,
            )
        elif args.cmd == "import-svg":
            res = op_import_svg(
                args.svg, args.out,
                width_mm=None if args.width <= 0 else args.width,
                fabric=args.fabric, stroke_as_column=not args.no_columns,
                overlap_mm=args.overlap, catalog=args.catalog,
                hoop=args.hoop, optimize=not args.no_optimize,
            )
        elif args.cmd == "inspect":
            res = op_inspect(args.file)
        elif args.cmd == "context":
            d = load_any_design(args.file)
            info = op_set_context(
                d, fabric=args.fabric, hoop=args.hoop, machine=args.machine,
                needles=args.needles, center=args.center, scale_to_width_mm=args.width, name=args.name,
                stabilizer=args.stabilizer, trim_policy=args.trim_policy,
            )
            saved = _save_if_project(d, args.file, args.out)
            res = {"project": saved, "design": info}
        elif args.cmd == "edit":
            d = load_any_design(args.file)
            tr_xy = (args.dx or 0.0, args.dy or 0.0) if (args.dx is not None or args.dy is not None) else None
            vis = None if args.visible is None else (args.visible == "true")
            edited = op_edit_object(
                d, args.object, params=_parse_kv(args.param), color_hex=args.color,
                catalog=args.catalog, name=args.name, visible=vis, translate_mm=tr_xy,
                scale=args.scale, rotate_deg=args.rotate, convert_kind=args.convert,
            )
            saved = _save_if_project(d, args.file, args.out)
            res = {"project": saved, "edited": edited}
        elif args.cmd == "add-text":
            d = load_any_design(args.file)
            added = op_add_text(
                d, args.text, height_mm=args.height, font=args.font, color_hex=args.color,
                catalog=args.catalog, x_mm=args.x, y_mm=args.y, arc_radius=args.arc,
                letter_spacing=args.spacing, name=args.name,
            )
            saved = _save_if_project(d, args.file, args.out)
            res = {"project": saved, "added": added}
        elif args.cmd == "add-column":
            d = load_any_design(args.file)
            pts = json.loads(args.points)
            added = op_add_column(
                d, pts, width_mm=args.width, color_hex=args.color, catalog=args.catalog,
                spacing=args.spacing, pull_comp=args.pull_comp, name=args.name,
            )
            saved = _save_if_project(d, args.file, args.out)
            res = {"project": saved, "added": added}
        elif args.cmd == "delete":
            d = load_any_design(args.file)
            info = op_delete_object(d, args.object)
            saved = _save_if_project(d, args.file, args.out)
            res = {"project": saved, **info}
        elif args.cmd == "reorder":
            d = load_any_design(args.file)
            info = op_reorder_objects(d, order=args.order, optimize=args.optimize or not args.order)
            saved = _save_if_project(d, args.file, args.out)
            res = {"project": saved, "design": info}
        elif args.cmd == "simulate":
            d = load_any_design(args.file)
            fab = fabric_by_id(args.fabric) if args.fabric else fabric_by_id(d.fabric)
            plan = d.build_plan()
            rep = simulate_stitchout(d, plan, fab, needles=args.needles)
            res = report_to_dict(d, plan, rep, include_formats=args.formats)
        elif args.cmd == "optimize":
            d = load_any_design(args.file)
            opt = auto_optimize_design(
                d, max_passes=args.passes, fit_to_hoop=not args.no_fit, optimize_order=not args.no_order,
            )
            saved = _save_if_project(d, args.file, args.out)
            plan = d.build_plan()
            res = {
                "project": saved,
                "before_score": opt.before_score,
                "after_score": opt.after_score,
                "passes": opt.passes,
                "changes": opt.changes,
                "simulation": report_to_dict(d, plan, opt.after_report),
            }
        elif args.cmd == "render":
            d = load_any_design(args.file)
            res = op_render_preview(
                d, args.out, px_per_mm=args.ppm, show_jumps=args.jumps,
                show_hoop=not args.no_hoop, show_findings=not args.no_findings,
                highlight_selector=args.highlight,
            )
        elif args.cmd == "export":
            d = load_any_design(args.file)
            res = op_export(d, args.out, verify=not args.no_verify, pdf_worksheet=args.pdf)
        else:
            raise ValueError(f"Unknown command: {args.cmd}")
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    except Exception as exc:
        print(json.dumps({"error": str(exc), "type": type(exc).__name__}, ensure_ascii=False), file=sys.stderr)
        return 1


def main():
    sys.exit(run_cli())


if __name__ == "__main__":
    main()
