"""Localhost-only Live GUI Bridge for OpenStitch Studio (127.0.0.1 JSON-RPC over TCP).

Runs directly on Qt's main event loop via `QTcpServer` (100% thread-safe with PySide6
UI widgets, undo history, and canvas repainting). Enables an AI agent via `openstitch-mcp`
or `openstitch-cli` to inspect and live-edit the open Studio canvas while the user watches.

Security: binds strictly to `127.0.0.1` (loopback only) and is opt-in (started via
`--bridge` CLI flag or programmatically).
"""
from __future__ import annotations

import json
import os
import socket
import tempfile
from typing import Any

from PySide6.QtCore import QObject
from PySide6.QtNetwork import QHostAddress, QTcpServer, QTcpSocket

from .agent_api import (
    _select_catalog,
    op_add_column,
    op_add_shape,
    op_add_text,
    op_delete_object,
    op_edit_object,
    op_export,
    op_render_preview,
    op_reorder_objects,
    op_set_context,
    report_to_dict,
    summarize_design,
)
from .analysis import auto_optimize_design, simulate_stitchout
from .auto.digitize import AutoParams, auto_digitize, load_image
from .auto.palette import CATALOG_PALETTES, set_active_palette
from .core.fabric import fabric_by_id
from .engine.pro_tools import import_svg
from .io.project import load_project, save_project

DEFAULT_BRIDGE_PORT = 47621


class LiveGuiBridge(QObject):
    """Loopback JSON-RPC bridge attached to a live `MainWindow`."""

    def __init__(self, win, port: int = DEFAULT_BRIDGE_PORT):
        super().__init__(win)
        self._win = win
        self._port = int(port)
        self._server = QTcpServer(self)
        self._server.newConnection.connect(self._on_connection)
        self._buffers: dict[QTcpSocket, bytes] = {}

    @property
    def is_listening(self) -> bool:
        return self._server.isListening()

    @property
    def port(self) -> int:
        return int(self._server.serverPort()) if self.is_listening else self._port

    def start(self) -> bool:
        if self._server.isListening():
            return True
        return self._server.listen(QHostAddress.LocalHost, self._port)

    def stop(self) -> None:
        for sock in list(self._buffers):
            sock.close()
        self._buffers.clear()
        if self._server.isListening():
            self._server.close()

    def _on_connection(self) -> None:
        while self._server.hasPendingConnections():
            sock = self._server.nextPendingConnection()
            self._buffers[sock] = b""
            sock.readyRead.connect(lambda s=sock: self._on_ready_read(s))
            sock.disconnected.connect(lambda s=sock: self._on_disconnected(s))

    def _on_disconnected(self, sock: QTcpSocket) -> None:
        self._buffers.pop(sock, None)
        sock.deleteLater()

    def _on_ready_read(self, sock: QTcpSocket) -> None:
        self._buffers[sock] = self._buffers.get(sock, b"") + bytes(sock.readAll())
        while b"\n" in self._buffers[sock]:
            line, rest = self._buffers[sock].split(b"\n", 1)
            self._buffers[sock] = rest
            if not line.strip():
                continue
            if not line.lstrip().startswith(b"{"):
                # Kein JSON (z. B. eine HTTP-Anfrage einer Webseite an localhost): Verbindung
                # sofort schliessen, damit der Rest der Anfrage nicht als Befehl gelesen wird
                self._buffers[sock] = b""
                sock.abort()
                return
            resp = self._handle_line(line.decode("utf-8", errors="replace"))
            payload = (json.dumps(resp, ensure_ascii=False) + "\n").encode("utf-8")
            sock.write(payload)
            sock.flush()

    def _refresh_ui(self, snapshot_label: str | None = None) -> None:
        if snapshot_label and hasattr(self._win, "_snapshot"):
            # Refresh sidebar/plan/canvas after mutation
            pass
        if hasattr(self._win, "_refresh_list"):
            self._win._refresh_list()
        if hasattr(self._win, "rebuild_plan"):
            self._win.rebuild_plan()
            if hasattr(self._win, "wait_for_plan"):
                self._win.wait_for_plan()
        elif hasattr(self._win, "canvas"):
            self._win.canvas.update()

    def _handle_line(self, line: str) -> dict[str, Any]:
        try:
            req = json.loads(line)
            method = req.get("method", "")
            params = req.get("params") or {}
            res = self._dispatch(method, params)
            return {"ok": True, "result": res}
        except Exception as exc:
            return {"ok": False, "error": str(exc), "type": type(exc).__name__}

    def _dispatch(self, method: str, p: dict[str, Any]) -> Any:
        win = self._win
        design = win.canvas.design

        if method == "ping":
            return {"status": "alive", "port": self.port, "design_name": design.name, "objects": len(design.objects)}

        if method == "inspect":
            return summarize_design(design, getattr(win.canvas, "plan", None))

        if method == "open_project":
            loaded = load_project(p["path"])
            win.canvas.design = loaded
            self._refresh_ui()
            return summarize_design(win.canvas.design)

        if method == "save_project":
            save_project(design, p["path"])
            return {"saved": os.path.abspath(p["path"])}

        if method == "digitize_image":
            _select_catalog(p.get("catalog"))
            rgba = load_image(p["image_path"])
            ap = AutoParams(
                width_mm=float(p.get("width_mm", 90.0)),
                colors=int(p.get("colors", 6)),
                fabric=str(p.get("fabric", design.fabric)),
                remove_background=bool(p.get("remove_background", True)),
                smoothing=int(p.get("smoothing", 2)),
                density=float(p.get("density", 0.42)),
                overlap_mm=float(p.get("overlap_mm", 0.35)),
                outline=bool(p.get("outline", False)),
            )
            res = auto_digitize(rgba, ap)
            new_d = res.design
            new_d.name = os.path.splitext(os.path.basename(p["image_path"]))[0]
            if p.get("optimize", True):
                auto_optimize_design(new_d)
            win.canvas.design = new_d
            self._refresh_ui()
            return summarize_design(new_d)

        if method == "import_svg":
            new_d = import_svg(
                p["svg_path"],
                target_width_mm=p.get("width_mm", 90.0),
                stroke_as_column=bool(p.get("stroke_as_column", True)),
                optimize_colors=bool(p.get("optimize_colors", True)),
                overlap_mm=float(p.get("overlap_mm", 0.25)),
                fabric=str(p.get("fabric", design.fabric)),
            )
            if p.get("optimize", True):
                auto_optimize_design(new_d)
            win.canvas.design = new_d
            self._refresh_ui()
            return summarize_design(new_d)

        if method == "set_context":
            if hasattr(win, "_snapshot"):
                win._snapshot("AI: Set Context")
            info = op_set_context(
                design,
                fabric=p.get("fabric"),
                hoop=p.get("hoop"),
                machine=p.get("machine"),
                needles=p.get("needles"),
                center=bool(p.get("center", False)),
                scale_to_width_mm=p.get("scale_to_width_mm"),
                name=p.get("name"),
            )
            self._refresh_ui()
            return info

        if method == "edit_object":
            if hasattr(win, "_snapshot"):
                win._snapshot("AI: Edit Object")
            tr_xy = tuple(p["translate_mm"]) if p.get("translate_mm") else None
            info = op_edit_object(
                design,
                p["selector"],
                params=p.get("params"),
                color_hex=p.get("color_hex"),
                catalog=p.get("catalog"),
                name=p.get("name"),
                visible=p.get("visible"),
                translate_mm=tr_xy,
                scale=p.get("scale"),
                rotate_deg=p.get("rotate_deg"),
                convert_kind=p.get("convert_kind"),
            )
            self._refresh_ui()
            return info

        if method == "add_text":
            if hasattr(win, "_snapshot"):
                win._snapshot("AI: Add Text")
            info = op_add_text(
                design,
                p["text"],
                height_mm=float(p.get("height_mm", 10.0)),
                font=p.get("font"),
                color_hex=p.get("color_hex", "#14244d"),
                catalog=p.get("catalog"),
                x_mm=float(p.get("x_mm", 0.0)),
                y_mm=float(p.get("y_mm", 0.0)),
                arc_radius=float(p.get("arc_radius", 0.0)),
                letter_spacing=float(p.get("letter_spacing", 0.0)),
                name=p.get("name"),
            )
            self._refresh_ui()
            return info

        if method == "add_column":
            if hasattr(win, "_snapshot"):
                win._snapshot("AI: Add Column")
            info = op_add_column(
                design,
                p["points"],
                width_mm=float(p.get("width_mm", 3.0)),
                color_hex=p.get("color_hex", "#14244d"),
                catalog=p.get("catalog"),
                spacing=float(p.get("spacing", 0.4)),
                pull_comp=float(p.get("pull_comp", 0.15)),
                underlay=bool(p.get("underlay", True)),
                name=p.get("name", "Satin Column"),
            )
            self._refresh_ui()
            return info

        if method == "add_shape":
            if hasattr(win, "_snapshot"):
                win._snapshot("AI: Add Shape")
            info = op_add_shape(
                design,
                obj_kind=p.get("obj_kind", "fill"),
                polygon=p.get("polygon"),
                holes=p.get("holes"),
                line=p.get("line"),
                circle=p.get("circle"),
                rect=p.get("rect"),
                color_hex=p.get("color_hex", "#14244d"),
                catalog=p.get("catalog"),
                angle=float(p.get("angle", 45.0)),
                spacing=float(p.get("spacing", 0.42)),
                name=p.get("name", "Shape"),
            )
            self._refresh_ui()
            return info

        if method == "delete_object":
            if hasattr(win, "_snapshot"):
                win._snapshot("AI: Delete Object")
            info = op_delete_object(design, p["selector"])
            self._refresh_ui()
            return info

        if method == "reorder_objects":
            if hasattr(win, "_snapshot"):
                win._snapshot("AI: Reorder")
            info = op_reorder_objects(design, order=p.get("order"), optimize=bool(p.get("optimize", True)))
            self._refresh_ui()
            return info

        if method == "simulate":
            plan = design.build_plan()
            fab = fabric_by_id(p["fabric"]) if p.get("fabric") else fabric_by_id(design.fabric)
            rep = simulate_stitchout(design, plan, fab, needles=p.get("needles"))
            return report_to_dict(design, plan, rep, include_formats=bool(p.get("check_formats", False)))

        if method == "auto_optimize":
            if hasattr(win, "_snapshot"):
                win._snapshot("AI: Auto-Optimize")
            opt = auto_optimize_design(
                design,
                max_passes=int(p.get("max_passes", 4)),
                fit_to_hoop=bool(p.get("fit_to_hoop", True)),
                auto_micro_text=bool(p.get("auto_micro_text", True)),
                optimize_order=bool(p.get("optimize_order", True)),
            )
            self._refresh_ui()
            plan = design.build_plan()
            return {
                "before_score": opt.before_score,
                "after_score": opt.after_score,
                "passes": opt.passes,
                "changes": opt.changes,
                "simulation": report_to_dict(design, plan, opt.after_report),
            }

        if method == "render_preview":
            out_png = p.get("out_png") or os.path.join(tempfile.gettempdir(), "openstitch_live_preview.png")
            return op_render_preview(
                design,
                out_png,
                px_per_mm=float(p.get("px_per_mm", 8.0)),
                realistic=bool(p.get("realistic", True)),
                show_jumps=bool(p.get("show_jumps", False)),
                show_hoop=bool(p.get("show_hoop", True)),
                show_findings=bool(p.get("show_findings", True)),
                highlight_selector=p.get("highlight_selector"),
            )

        if method == "export":
            return op_export(
                design,
                p["out_path"],
                verify=bool(p.get("verify", True)),
                pdf_worksheet=p.get("pdf_worksheet"),
            )

        raise ValueError(f"Unknown bridge method: {method!r}")


def call_live_bridge(method: str, params: dict[str, Any] | None = None,
                     port: int = DEFAULT_BRIDGE_PORT, timeout: float = 30.0) -> dict[str, Any]:
    """Client helper to send a single JSON-RPC request to a running OpenStitch Studio GUI."""
    payload = (json.dumps({"method": method, "params": params or {}}, ensure_ascii=False) + "\n").encode("utf-8")
    with socket.create_connection(("127.0.0.1", int(port)), timeout=timeout) as sock:
        sock.sendall(payload)
        chunks = []
        while True:
            data = sock.recv(65536)
            if not data:
                break
            chunks.append(data)
            if b"\n" in data:
                break
    raw = b"".join(chunks).split(b"\n", 1)[0].decode("utf-8", errors="replace")
    if not raw.strip():
        raise ConnectionError("Empty response from OpenStitch Live GUI Bridge")
    resp = json.loads(raw)
    if not resp.get("ok"):
        raise RuntimeError(resp.get("error", "Live bridge error"))
    return resp["result"]
