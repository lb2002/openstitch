"""Zero-dependency Model Context Protocol (MCP) Server for OpenStitch Studio.

Speaks standard MCP JSON-RPC 2.0 over stdio (compatible with Claude Code, Claude Desktop,
Antigravity, Cursor, and MCP Inspector) with no extra third-party MCP SDK required.

Supports both:
- Headless project editing (`.ostitch` files via `openstitch.agent_api`)
- Live GUI canvas control (`live_call` / `bridge_port` talking to a running OpenStitch
  Studio window started with `python -m openstitch --bridge`).

Usage:
    python -m openstitch.mcp_server
"""
from __future__ import annotations

import base64
import json
import os
import sys
import tempfile
from typing import Any

from . import APP_NAME, __version__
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
)
from .analysis import auto_optimize_design, simulate_stitchout
from .bridge import DEFAULT_BRIDGE_PORT, call_live_bridge
from .core.fabric import fabric_by_id
from .io.project import save_project

PROTOCOL_VERSION = "2024-11-05"


def _save_project_out(design, project_path: str, out_path: str | None = None) -> str:
    target = out_path or project_path
    if not target.lower().endswith(".ostitch"):
        target = os.path.splitext(target)[0] + ".ostitch"
    save_project(design, target)
    return os.path.abspath(target)


TOOLS: list[dict[str, Any]] = [
    {
        "name": "openstitch_presets",
        "description": "List supported fabrics, hoops, embroidery machine profiles, thread catalogs (Madeira/Isacord/Gunold/Brother), export formats, and built-in fonts.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "openstitch_new_project",
        "description": "Create a new empty OpenStitch (.ostitch) embroidery project.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "out_path": {"type": "string", "description": "Output .ostitch file path"},
                "name": {"type": "string", "default": "Untitled"},
                "fabric": {"type": "string", "default": "woven", "description": "woven, denim, twill_cap, pique, jersey, fleece, towel, leather, silk"},
                "hoop": {"type": "string", "description": "Hoop name, mode, '150x150', or 'round:120'"},
            },
            "required": ["out_path"],
        },
    },
    {
        "name": "openstitch_digitize_image",
        "description": "Auto-digitize a PNG/JPG/WebP logo image into an editable .ostitch embroidery project with anti-alias halo removal, corner-preserving curve smoothing, real thread catalog matching, and closed-loop stitch-out optimization.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "image_path": {"type": "string", "description": "Input raster logo image path"},
                "out_path": {"type": "string", "description": "Output .ostitch project path"},
                "width_mm": {"type": "number", "default": 90.0, "description": "Target embroidered width in mm"},
                "colors": {"type": "integer", "default": 6, "description": "Maximum thread colors"},
                "fabric": {"type": "string", "default": "woven"},
                "hoop": {"type": "string"},
                "catalog": {"type": "string", "description": "Thread catalog name (e.g. 'Madeira Polyneon 40', 'Isacord 40')"},
                "remove_background": {"type": "boolean", "default": True},
                "smoothing": {"type": "integer", "default": 2, "minimum": 0, "maximum": 4},
                "satin_max_mm": {"type": "number", "default": 6.0},
                "overlap_mm": {"type": "number", "default": 0.35},
                "density": {"type": "number", "default": 0.42},
                "outline": {"type": "boolean", "default": False},
                "optimize": {"type": "boolean", "default": True},
            },
            "required": ["image_path", "out_path"],
        },
    },
    {
        "name": "openstitch_import_svg",
        "description": "Import a vector SVG logo directly into an editable .ostitch project (wide strokes become mitered satin ColumnObjects, fills become Satin or Tatami, thin strokes become bean-stitch runs).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "svg_path": {"type": "string"},
                "out_path": {"type": "string"},
                "width_mm": {"type": "number", "default": 90.0, "description": "Target width in mm (null to keep physical SVG size)"},
                "fabric": {"type": "string", "default": "woven"},
                "hoop": {"type": "string"},
                "catalog": {"type": "string"},
                "stroke_as_column": {"type": "boolean", "default": True},
                "overlap_mm": {"type": "number", "default": 0.25},
                "optimize": {"type": "boolean", "default": True},
            },
            "required": ["svg_path", "out_path"],
        },
    },
    {
        "name": "openstitch_inspect",
        "description": "Inspect an OpenStitch project (.ostitch), SVG, or embroidery file: lists all objects with IDs, kinds, colors, bounds, editable parameters, and stitch statistics.",
        "inputSchema": {
            "type": "object",
            "properties": {"project_path": {"type": "string"}},
            "required": ["project_path"],
        },
    },
    {
        "name": "openstitch_set_context",
        "description": "Update design-level settings: fabric profile, hoop size, machine profile, needle count, centering, or scaling the whole design to a target width in mm.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_path": {"type": "string"},
                "out_path": {"type": "string"},
                "fabric": {"type": "string"},
                "hoop": {"type": "string"},
                "machine": {"type": "string"},
                "needles": {"type": "integer"},
                "center": {"type": "boolean", "default": False},
                "scale_to_width_mm": {"type": "number"},
                "name": {"type": "string"},
                "stabilizer": {"type": "string", "description": "auto, cutaway, tearaway, none (none: satin looser, light underlay)"},
                "trim_policy": {"type": "string", "description": "minimal (one colour: no trims, connecting threads), standard, alle"},
            },
            "required": ["project_path"],
        },
    },
    {
        "name": "openstitch_edit_object",
        "description": "Surgically edit one embroidery object: change parameters (angle, spacing, pull_comp, underlay, pattern, width, max_stitch, knockout), thread color, transform (translate/scale/rotate), visibility, or convert stitch kind (fill <-> satin <-> run <-> applique).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_path": {"type": "string"},
                "selector": {"description": "Object id (int), '#index' (e.g. '#0'), or exact object name"},
                "out_path": {"type": "string"},
                "params": {"type": "object", "description": "Dict of object parameter overrides"},
                "color_hex": {"type": "string", "description": "Hex color like '#14244d'"},
                "catalog": {"type": "string", "description": "Optional thread catalog to snap color_hex to"},
                "name": {"type": "string"},
                "visible": {"type": "boolean"},
                "stop_after": {"type": "boolean", "description": "Machine stops after this object (appliqué: place or trim the fabric). Written as a colour change."},
                "translate_mm": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
                "scale": {"type": "number"},
                "rotate_deg": {"type": "number"},
                "convert_kind": {"type": "string", "enum": ["fill", "satin", "run", "applique"]},
            },
            "required": ["project_path", "selector"],
        },
    },
    {
        "name": "openstitch_add_text",
        "description": "Add embroidered lettering or curved arc text (automatically uses single-line OpenStitch Micro font below 5 mm height for crisp legibility).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_path": {"type": "string"},
                "text": {"type": "string"},
                "out_path": {"type": "string"},
                "height_mm": {"type": "number", "default": 10.0},
                "font": {"type": "string", "description": "'micro' for OpenStitch Micro or path to TTF/OTF"},
                "color_hex": {"type": "string", "default": "#14244d"},
                "catalog": {"type": "string"},
                "x_mm": {"type": "number", "default": 0.0},
                "y_mm": {"type": "number", "default": 0.0},
                "arc_radius": {"type": "number", "default": 0.0},
                "letter_spacing": {"type": "number", "default": 0.0},
                "name": {"type": "string"},
            },
            "required": ["project_path", "text"],
        },
    },
    {
        "name": "openstitch_add_column",
        "description": "Add a manual mitered satin column (ColumnObject, like Wilcom Input A) along a polyline of [x, y] mm coordinates.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_path": {"type": "string"},
                "points": {"type": "array", "items": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2}},
                "out_path": {"type": "string"},
                "width_mm": {"type": "number", "default": 3.0},
                "color_hex": {"type": "string", "default": "#14244d"},
                "catalog": {"type": "string"},
                "spacing": {"type": "number", "default": 0.4},
                "pull_comp": {"type": "number", "default": 0.15},
                "underlay": {"type": "boolean", "default": True},
                "name": {"type": "string", "default": "Satin Column"},
            },
            "required": ["project_path", "points"],
        },
    },
    {
        "name": "openstitch_add_shape",
        "description": "Add a vector shape (circle, rect, polygon, or line) as a Fill, Satin, or Run object.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_path": {"type": "string"},
                "out_path": {"type": "string"},
                "obj_kind": {"type": "string", "enum": ["fill", "satin", "run"], "default": "fill"},
                "circle": {"type": "object", "properties": {"cx": {"type": "number"}, "cy": {"type": "number"}, "r": {"type": "number"}}, "required": ["r"]},
                "rect": {"type": "object", "properties": {"x": {"type": "number"}, "y": {"type": "number"}, "w": {"type": "number"}, "h": {"type": "number"}}, "required": ["w", "h"]},
                "polygon": {"type": "array", "items": {"type": "array", "items": {"type": "number"}}},
                "holes": {"type": "array"},
                "line": {"type": "array", "items": {"type": "array", "items": {"type": "number"}}},
                "color_hex": {"type": "string", "default": "#14244d"},
                "catalog": {"type": "string"},
                "angle": {"type": "number", "default": 45.0},
                "spacing": {"type": "number", "default": 0.42},
                "name": {"type": "string", "default": "Shape"},
            },
            "required": ["project_path"],
        },
    },
    {
        "name": "openstitch_delete_object",
        "description": "Remove an object from a project by id, '#index', or name.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_path": {"type": "string"},
                "selector": {},
                "out_path": {"type": "string"},
            },
            "required": ["project_path", "selector"],
        },
    },
    {
        "name": "openstitch_reorder_objects",
        "description": "Optimize stitch order (minimize color changes and travel trims without breaking overlap z-order) or apply an explicit object order.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_path": {"type": "string"},
                "out_path": {"type": "string"},
                "optimize": {"type": "boolean", "default": True},
                "order": {"type": "array"},
            },
            "required": ["project_path"],
        },
    },
    {
        "name": "openstitch_simulate",
        "description": "Run the virtual stitch-out physics & machine-rule simulator. Returns score (0-100), stitch/trim counts, fabric pull shift, misregistration, density peaks, and exact (x, y) mm findings.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_path": {"type": "string"},
                "fabric": {"type": "string"},
                "needles": {"type": "integer"},
                "check_formats": {"type": "boolean", "default": False},
            },
            "required": ["project_path"],
        },
    },
    {
        "name": "openstitch_auto_optimize",
        "description": "Run closed-loop stitch-out optimization: iterates simulate -> fix (hoop fit, micro text, split-satin, density/knockout, pull comp/underlay, color/trim order) -> verify, saving only improvements.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_path": {"type": "string"},
                "out_path": {"type": "string"},
                "max_passes": {"type": "integer", "default": 4},
                "fit_to_hoop": {"type": "boolean", "default": True},
                "auto_micro_text": {"type": "boolean", "default": True},
                "optimize_order": {"type": "boolean", "default": True},
            },
            "required": ["project_path"],
        },
    },
    {
        "name": "openstitch_render_preview",
        "description": "Render a realistic 3D thread stitch-out preview PNG (with optional hoop boundary, jump lines, simulator warning markers, and object highlight) so you can visually inspect the embroidery quality.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_path": {"type": "string"},
                "out_png": {"type": "string", "description": "Optional output PNG path (defaults to a temp PNG)"},
                "px_per_mm": {"type": "number", "default": 8.0},
                "show_jumps": {"type": "boolean", "default": False},
                "show_hoop": {"type": "boolean", "default": True},
                "show_findings": {"type": "boolean", "default": True},
                "highlight_selector": {},
                "return_image": {"type": "boolean", "default": True, "description": "Also embed the PNG as an MCP image content block"},
            },
            "required": ["project_path"],
        },
    },
    {
        "name": "openstitch_export",
        "description": "Export a machine-ready embroidery file (DST, PES, EXP, JEF, VP3, U01, XXX, SVG, PNG, CSV), independently verify the exported stitches, and optionally generate a production PDF worksheet.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_path": {"type": "string"},
                "out_path": {"type": "string", "description": "Target machine file path (.dst, .pes, .exp, .jef, .vp3, .u01, ...)"},
                "verify": {"type": "boolean", "default": True},
                "pdf_worksheet": {"type": "string", "description": "Optional production worksheet PDF path"},
            },
            "required": ["project_path", "out_path"],
        },
    },
    {
        "name": "openstitch_live_bridge",
        "description": "Send a live command directly to an open OpenStitch Studio desktop GUI started with `--bridge` (localhost-only). Methods: ping, inspect, open_project, save_project, digitize_image, import_svg, set_context, edit_object, add_text, add_column, add_shape, delete_object, reorder_objects, simulate, auto_optimize, render_preview, export.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "method": {"type": "string"},
                "params": {"type": "object", "default": {}},
                "port": {"type": "integer", "default": DEFAULT_BRIDGE_PORT},
            },
            "required": ["method"],
        },
    },
]


def dispatch_tool(name: str, args: dict[str, Any]) -> list[dict[str, Any]]:
    """Execute one MCP tool call and return MCP `content` blocks."""
    args = args or {}
    if name == "openstitch_presets":
        res = op_list_presets()
    elif name == "openstitch_new_project":
        res = op_new_project(
            args["out_path"],
            name=args.get("name", "Untitled"),
            fabric=args.get("fabric", "woven"),
            hoop=args.get("hoop"),
        )
    elif name == "openstitch_digitize_image":
        res = op_digitize_image(
            args["image_path"],
            args["out_path"],
            width_mm=float(args.get("width_mm", 90.0)),
            colors=int(args.get("colors", 6)),
            fabric=args.get("fabric", "woven"),
            hoop=args.get("hoop"),
            catalog=args.get("catalog"),
            remove_background=bool(args.get("remove_background", True)),
            smoothing=int(args.get("smoothing", 2)),
            satin_max_mm=float(args.get("satin_max_mm", 6.0)),
            overlap_mm=float(args.get("overlap_mm", 0.35)),
            density=float(args.get("density", 0.42)),
            outline=bool(args.get("outline", False)),
            optimize=bool(args.get("optimize", True)),
        )
    elif name == "openstitch_import_svg":
        res = op_import_svg(
            args["svg_path"],
            args["out_path"],
            width_mm=args.get("width_mm", 90.0),
            fabric=args.get("fabric", "woven"),
            hoop=args.get("hoop"),
            catalog=args.get("catalog"),
            stroke_as_column=bool(args.get("stroke_as_column", True)),
            overlap_mm=float(args.get("overlap_mm", 0.25)),
            optimize=bool(args.get("optimize", True)),
        )
    elif name == "openstitch_inspect":
        res = op_inspect(args["project_path"])
    elif name == "openstitch_set_context":
        d = load_any_design(args["project_path"])
        info = op_set_context(
            d,
            fabric=args.get("fabric"),
            hoop=args.get("hoop"),
            machine=args.get("machine"),
            needles=args.get("needles"),
            center=bool(args.get("center", False)),
            scale_to_width_mm=args.get("scale_to_width_mm"),
            name=args.get("name"),
            stabilizer=args.get("stabilizer"),
            trim_policy=args.get("trim_policy"),
        )
        saved = _save_project_out(d, args["project_path"], args.get("out_path"))
        res = {"project": saved, "design": info}
    elif name == "openstitch_edit_object":
        d = load_any_design(args["project_path"])
        tr_xy = tuple(args["translate_mm"]) if args.get("translate_mm") else None
        edited = op_edit_object(
            d,
            args["selector"],
            params=args.get("params"),
            color_hex=args.get("color_hex"),
            catalog=args.get("catalog"),
            name=args.get("name"),
            visible=args.get("visible"),
            translate_mm=tr_xy,
            scale=args.get("scale"),
            rotate_deg=args.get("rotate_deg"),
            convert_kind=args.get("convert_kind"),
            stop_after=args.get("stop_after"),
        )
        saved = _save_project_out(d, args["project_path"], args.get("out_path"))
        res = {"project": saved, "edited": edited}
    elif name == "openstitch_add_text":
        d = load_any_design(args["project_path"])
        added = op_add_text(
            d,
            args["text"],
            height_mm=float(args.get("height_mm", 10.0)),
            font=args.get("font"),
            color_hex=args.get("color_hex", "#14244d"),
            catalog=args.get("catalog"),
            x_mm=float(args.get("x_mm", 0.0)),
            y_mm=float(args.get("y_mm", 0.0)),
            arc_radius=float(args.get("arc_radius", 0.0)),
            letter_spacing=float(args.get("letter_spacing", 0.0)),
            name=args.get("name"),
        )
        saved = _save_project_out(d, args["project_path"], args.get("out_path"))
        res = {"project": saved, "added": added}
    elif name == "openstitch_add_column":
        d = load_any_design(args["project_path"])
        added = op_add_column(
            d,
            args["points"],
            width_mm=float(args.get("width_mm", 3.0)),
            color_hex=args.get("color_hex", "#14244d"),
            catalog=args.get("catalog"),
            spacing=float(args.get("spacing", 0.4)),
            pull_comp=float(args.get("pull_comp", 0.15)),
            underlay=bool(args.get("underlay", True)),
            name=args.get("name", "Satin Column"),
        )
        saved = _save_project_out(d, args["project_path"], args.get("out_path"))
        res = {"project": saved, "added": added}
    elif name == "openstitch_add_shape":
        d = load_any_design(args["project_path"])
        added = op_add_shape(
            d,
            obj_kind=args.get("obj_kind", "fill"),
            polygon=args.get("polygon"),
            holes=args.get("holes"),
            line=args.get("line"),
            circle=args.get("circle"),
            rect=args.get("rect"),
            color_hex=args.get("color_hex", "#14244d"),
            catalog=args.get("catalog"),
            angle=float(args.get("angle", 45.0)),
            spacing=float(args.get("spacing", 0.42)),
            name=args.get("name", "Shape"),
        )
        saved = _save_project_out(d, args["project_path"], args.get("out_path"))
        res = {"project": saved, "added": added}
    elif name == "openstitch_delete_object":
        d = load_any_design(args["project_path"])
        info = op_delete_object(d, args["selector"])
        saved = _save_project_out(d, args["project_path"], args.get("out_path"))
        res = {"project": saved, **info}
    elif name == "openstitch_reorder_objects":
        d = load_any_design(args["project_path"])
        info = op_reorder_objects(d, order=args.get("order"), optimize=bool(args.get("optimize", True)))
        saved = _save_project_out(d, args["project_path"], args.get("out_path"))
        res = {"project": saved, "design": info}
    elif name == "openstitch_simulate":
        d = load_any_design(args["project_path"])
        fab = fabric_by_id(args["fabric"]) if args.get("fabric") else fabric_by_id(d.fabric)
        plan = d.build_plan()
        rep = simulate_stitchout(d, plan, fab, needles=args.get("needles"))
        res = report_to_dict(d, plan, rep, include_formats=bool(args.get("check_formats", False)))
    elif name == "openstitch_auto_optimize":
        d = load_any_design(args["project_path"])
        opt = auto_optimize_design(
            d,
            max_passes=int(args.get("max_passes", 4)),
            fit_to_hoop=bool(args.get("fit_to_hoop", True)),
            auto_micro_text=bool(args.get("auto_micro_text", True)),
            optimize_order=bool(args.get("optimize_order", True)),
        )
        saved = _save_project_out(d, args["project_path"], args.get("out_path"))
        plan = d.build_plan()
        res = {
            "project": saved,
            "before_score": opt.before_score,
            "after_score": opt.after_score,
            "passes": opt.passes,
            "changes": opt.changes,
            "simulation": report_to_dict(d, plan, opt.after_report),
        }
    elif name == "openstitch_render_preview":
        d = load_any_design(args["project_path"])
        out_png = args.get("out_png") or os.path.join(tempfile.gettempdir(), "openstitch_preview.png")
        res = op_render_preview(
            d,
            out_png,
            px_per_mm=float(args.get("px_per_mm", 8.0)),
            show_jumps=bool(args.get("show_jumps", False)),
            show_hoop=bool(args.get("show_hoop", True)),
            show_findings=bool(args.get("show_findings", True)),
            highlight_selector=args.get("highlight_selector"),
        )
        content: list[dict[str, Any]] = [{"type": "text", "text": json.dumps(res, ensure_ascii=False, indent=2)}]
        if args.get("return_image", True) and os.path.isfile(res["png_path"]):
            with open(res["png_path"], "rb") as f:
                b64 = base64.b64encode(f.read()).decode("ascii")
            content.append({"type": "image", "data": b64, "mimeType": "image/png"})
        return content
    elif name == "openstitch_export":
        d = load_any_design(args["project_path"])
        res = op_export(
            d,
            args["out_path"],
            verify=bool(args.get("verify", True)),
            pdf_worksheet=args.get("pdf_worksheet"),
        )
    elif name == "openstitch_live_bridge":
        res = call_live_bridge(
            args["method"],
            args.get("params") or {},
            port=int(args.get("port", DEFAULT_BRIDGE_PORT)),
        )
    else:
        raise ValueError(f"Unknown MCP tool: {name!r}")

    return [{"type": "text", "text": json.dumps(res, ensure_ascii=False, indent=2)}]


def handle_rpc(msg: dict[str, Any]) -> dict[str, Any] | None:
    """Process one JSON-RPC 2.0 MCP message and return a response dict (or None for notifications)."""
    req_id = msg.get("id")
    method = msg.get("method", "")
    params = msg.get("params") or {}

    if method == "notifications/initialized" or (req_id is None and method.startswith("notifications/")):
        return None

    def ok(result: Any) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": req_id, "result": result}

    def err(code: int, message: str) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}

    if method == "initialize":
        client_ver = params.get("protocolVersion") or PROTOCOL_VERSION
        return ok({
            "protocolVersion": client_ver,
            "capabilities": {"tools": {"listChanged": False}, "resources": {"listChanged": False}},
            "serverInfo": {"name": "openstitch-mcp", "version": __version__},
            "instructions": (
                f"{APP_NAME} Studio MCP Server. Workflow for real logos: "
                "1) digitize_image or import_svg into a .ostitch project; "
                "2) render_preview + simulate to visually & physically inspect stitch quality; "
                "3) edit_object / auto_optimize until score >= 95 and findings are clean; "
                "4) export to DST/PES/EXP/JEF/VP3/U01 with verify=true."
            ),
        })

    if method == "ping":
        return ok({})

    if method == "tools/list":
        return ok({"tools": TOOLS})

    if method == "tools/call":
        tool_name = params.get("name", "")
        tool_args = params.get("arguments") or {}
        try:
            content = dispatch_tool(tool_name, tool_args)
            return ok({"content": content, "isError": False})
        except Exception as exc:
            return ok({
                "content": [{"type": "text", "text": json.dumps({"error": str(exc), "type": type(exc).__name__})}],
                "isError": True,
            })

    if method == "resources/list":
        return ok({
            "resources": [{
                "uri": "openstitch://presets",
                "name": "OpenStitch Presets",
                "description": "Supported fabrics, hoops, machine profiles, thread catalogs, and export formats.",
                "mimeType": "application/json",
            }]
        })

    if method == "resources/read":
        uri = params.get("uri", "")
        if uri == "openstitch://presets":
            return ok({
                "contents": [{
                    "uri": uri,
                    "mimeType": "application/json",
                    "text": json.dumps(op_list_presets(), ensure_ascii=False, indent=2),
                }]
            })
        return err(-32602, f"Unknown resource URI: {uri!r}")

    return err(-32601, f"Method not found: {method!r}")


def serve_stdio() -> None:
    """Run the MCP JSON-RPC 2.0 loop over stdin/stdout (newline-delimited JSON)."""
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError as exc:
            resp = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": f"Parse error: {exc}"}}
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()
            continue
        resp = handle_rpc(msg)
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()


def main() -> None:
    serve_stdio()


if __name__ == "__main__":
    main()
