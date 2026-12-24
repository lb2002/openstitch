"""Tests for logo digitizing upgrades, fabric underlay, auto-optimizer, CLI, MCP server, and Live GUI Bridge."""
from __future__ import annotations

import base64
import json
import math
import os

import cv2
import numpy as np
import pytest
from shapely.geometry import Point, Polygon

from openstitch.agent_api import (
    op_digitize_image,
    op_export,
    op_import_svg,
    op_render_preview,
)
from openstitch.analysis import auto_optimize_design, simulate_stitchout
from openstitch.cli import run_cli
from openstitch.core.design import ColumnObject, Design, FillObject, SatinObject, optimize_object_order
from openstitch.core.stitchplan import Thread
from openstitch.engine.pro_tools import import_svg
from openstitch.mcp_server import handle_rpc
from openstitch.text import TextObject, default_font


def _make_antialiased_logo_png(path: str) -> str:
    """Create a realistic 2-color anti-aliased PNG logo (navy badge + gold bar on white bg)."""
    img = np.full((360, 360, 3), 255, dtype=np.uint8)
    # Anti-aliased navy circle + gold inner stripe (LINE_AA generates real edge halos)
    cv2.circle(img, (180, 180), 130, (77, 36, 20), -1, lineType=cv2.LINE_AA)   # BGR navy
    cv2.circle(img, (180, 180), 92, (255, 255, 255), 14, lineType=cv2.LINE_AA)  # white ring
    cv2.rectangle(img, (105, 162), (255, 198), (23, 163, 232), -1, lineType=cv2.LINE_AA)  # BGR gold
    # Light Gaussian blur simulates real web PNG anti-aliasing
    img = cv2.GaussianBlur(img, (3, 3), 0.7)
    cv2.imwrite(path, img)
    return path


def test_antialiased_logo_digitize_and_verified_export(tmp_path):
    logo = _make_antialiased_logo_png(str(tmp_path / "logo.png"))
    proj = str(tmp_path / "logo.ostitch")
    res = op_digitize_image(
        logo, proj, width_mm=85.0, colors=3, fabric="pique", catalog="Madeira Polyneon 40", optimize=True
    )
    assert os.path.isfile(proj)
    assert res["design"]["fabric"] == "pique"
    assert res["design"]["stitch_count"] > 500
    assert res["design"]["color_blocks"] <= 4  # no anti-alias halo color explosion
    assert res["simulation"]["ok"]
    assert res["simulation"]["score"] >= 75

    # Export and verify DST + PES + EXP
    from openstitch.io.project import load_project
    d = load_project(proj)
    for ext in ("dst", "pes", "exp"):
        out = str(tmp_path / f"logo.{ext}")
        exp = op_export(d, out, verify=True)
        assert exp["bytes"] > 100
        assert exp["verification"]["stitches"] > 500


def test_svg_stroke_as_column_and_overlap(tmp_path):
    svg = tmp_path / "badge.svg"
    svg.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="100mm" height="100mm" viewBox="0 0 100 100">'
        '<rect x="10" y="10" width="80" height="80" fill="#14244d"/>'
        '<path d="M20 50 L50 20 L80 50" fill="none" stroke="#e8a317" stroke-width="4"/>'
        '</svg>',
        encoding="utf-8",
    )
    d = import_svg(str(svg), target_width_mm=80.0, stroke_as_column=True, overlap_mm=0.25, optimize_colors=True, fabric="woven")
    cols = [o for o in d.objects if isinstance(o, ColumnObject)]
    assert len(cols) == 1
    assert cols[0].width == pytest.approx(4.0, abs=0.1)
    assert d.build_plan().stitch_count > 500


def test_fabric_aware_underlay_leather_vs_towel():
    poly = Point(0, 0).buffer(18.0)
    th = Thread((20, 36, 77), "Navy")
    d_leather = Design(objects=[FillObject(th, geom=poly, spacing=0.45, underlay=True)], fabric="leather")
    d_towel = Design(objects=[FillObject(th, geom=poly, spacing=0.45, underlay=True)], fabric="towel")
    st_leather = d_leather.build_plan().stitch_count
    st_towel = d_towel.build_plan().stitch_count
    # Towel needs heavy knockdown + cross-lattice underlay; leather skips perforating lattice
    assert st_towel > st_leather * 1.15


def test_spatial_routing_reduces_travel_and_preserves_overlap():
    th_a = Thread((20, 36, 77), "Navy")
    th_b = Thread((232, 163, 23), "Gold")
    # 4 disjoint squares of same color placed out of spatial order
    s1 = FillObject(th_a, name="s1", geom=Polygon([(0, 0), (8, 0), (8, 8), (0, 8)]))
    s2 = FillObject(th_a, name="s2", geom=Polygon([(60, 0), (68, 0), (68, 8), (60, 8)]))
    s3 = FillObject(th_a, name="s3", geom=Polygon([(12, 0), (20, 0), (20, 8), (12, 8)]))
    s4 = FillObject(th_a, name="s4", geom=Polygon([(48, 0), (56, 0), (56, 8), (48, 8)]))
    ordered = optimize_object_order([s1, s2, s3, s4])
    xs = [o.bounds()[0] for o in ordered]
    assert xs == [0.0, 12.0, 48.0, 60.0]

    # Overlapping different-color object must NOT swap behind the base
    base = FillObject(th_a, name="base", geom=Polygon([(0, 0), (30, 0), (30, 30), (0, 30)]))
    top = FillObject(th_b, name="top", geom=Polygon([(5, 5), (25, 5), (25, 25), (5, 25)]))
    top2 = FillObject(th_a, name="top2", geom=Polygon([(10, 10), (20, 10), (20, 20), (10, 20)]))
    res = optimize_object_order([base, top, top2])
    assert [o.name for o in res] == ["base", "top", "top2"]


def test_auto_optimizer_fixes_flawed_design():
    th = Thread((20, 36, 77), "Navy")
    # Flawed design: too big for the hoop + dense fill without knockout + tiny non-micro text
    # (the machine centres the design, so only the size can overflow the hoop)
    d = Design(name="Flawed", fabric="woven")
    d.objects.append(FillObject(th, name="Dense", geom=Polygon([(0, 0), (150, 0), (150, 150), (0, 150)]),
                                spacing=0.25, knockout=False))
    d.objects.append(TextObject(th, name="Tiny", text="AB", font=default_font(), height=3.5, mode="satin",
                                transform=(1, 0, 0, 1, 75, 75)))
    res = auto_optimize_design(d, max_passes=4)
    assert res.after_score > res.before_score
    assert res.after_report.ok
    assert any("outside_hoop" == f.code for f in res.before_report.findings)
    assert not any("outside_hoop" == f.code for f in res.after_report.findings)
    assert d.objects[1].is_micro


def test_cli_end_to_end(tmp_path, capsys):
    proj = str(tmp_path / "cli_test.ostitch")
    png = str(tmp_path / "preview.png")
    dst = str(tmp_path / "out.dst")
    pdf = str(tmp_path / "sheet.pdf")

    assert run_cli(["presets"]) == 0
    presets = json.loads(capsys.readouterr().out)
    assert "fabrics" in presets and "hoops" in presets

    assert run_cli(["new", proj, "--name", "LogoTest", "--fabric", "woven"]) == 0
    capsys.readouterr()

    assert run_cli(["add-column", proj, "--points", "[[-20,0],[0,-15],[20,0]]", "--width", "3.5", "--color", "#14244d"]) == 0
    capsys.readouterr()

    assert run_cli(["add-text", proj, "TEST", "--height", "4.0", "--y", "14", "--color", "#e8a317"]) == 0
    added = json.loads(capsys.readouterr().out)["added"]
    assert added["params"]["font"] == "builtin:micro"

    assert run_cli(["edit", proj, "#0", "--param", "spacing=0.38", "--name", "Arc"]) == 0
    edited = json.loads(capsys.readouterr().out)["edited"]
    assert edited["name"] == "Arc"
    assert edited["params"]["spacing"] == pytest.approx(0.38)

    assert run_cli(["optimize", proj]) == 0
    opt = json.loads(capsys.readouterr().out)
    assert opt["simulation"]["ok"]

    assert run_cli(["render", proj, "-o", png, "--ppm", "6"]) == 0
    ren = json.loads(capsys.readouterr().out)
    assert os.path.isfile(ren["png_path"])

    assert run_cli(["export", proj, "-o", dst, "--pdf", pdf]) == 0
    exp = json.loads(capsys.readouterr().out)
    assert os.path.isfile(dst) and os.path.isfile(pdf)
    assert exp["verification"]["stitches"] > 100


def test_mcp_server_protocol_and_image_return(tmp_path):
    init = handle_rpc({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}})
    assert init["result"]["serverInfo"]["name"] == "openstitch-mcp"

    tools = handle_rpc({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})["result"]["tools"]
    names = {t["name"] for t in tools}
    assert {"openstitch_digitize_image", "openstitch_import_svg", "openstitch_render_preview",
            "openstitch_auto_optimize", "openstitch_export", "openstitch_live_bridge"} <= names

    res_read = handle_rpc({"jsonrpc": "2.0", "id": 3, "method": "resources/read", "params": {"uri": "openstitch://presets"}})
    assert "woven" in res_read["result"]["contents"][0]["text"]

    proj = str(tmp_path / "mcp.ostitch")
    logo = _make_antialiased_logo_png(str(tmp_path / "mcp_logo.png"))
    r1 = handle_rpc({
        "jsonrpc": "2.0", "id": 4, "method": "tools/call",
        "params": {"name": "openstitch_digitize_image", "arguments": {"image_path": logo, "out_path": proj, "width_mm": 80}},
    })
    assert not r1["result"]["isError"]

    r2 = handle_rpc({
        "jsonrpc": "2.0", "id": 5, "method": "tools/call",
        "params": {"name": "openstitch_render_preview", "arguments": {"project_path": proj, "out_png": str(tmp_path / "p.png"), "return_image": True}},
    })
    blocks = r2["result"]["content"]
    assert len(blocks) == 2
    assert blocks[1]["type"] == "image" and blocks[1]["mimeType"] == "image/png"
    assert base64.b64decode(blocks[1]["data"]).startswith(b"\x89PNG")


def test_live_gui_bridge_loopback(qtbot_or_qapp=None):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QEventLoop, QTimer
    from PySide6.QtWidgets import QApplication
    import threading
    from openstitch.bridge import call_live_bridge
    from openstitch.ui.main_window import MainWindow

    app = QApplication.instance() or QApplication([])
    win = MainWindow(defer_starter=False, show_tour_on_init=False)
    win.canvas.design = Design(name="BridgeTest")
    assert win.start_live_bridge(port=0)
    port = win._live_bridge.port
    assert port > 0

    results = {}

    def client_worker():
        results["ping"] = call_live_bridge("ping", {}, port=port)
        results["shape"] = call_live_bridge(
            "add_shape", {"obj_kind": "fill", "circle": {"cx": 0, "cy": 0, "r": 12}, "color_hex": "#14244d"}, port=port
        )
        results["sim"] = call_live_bridge("simulate", {}, port=port)

    t = threading.Thread(target=client_worker, daemon=True)
    t.start()
    while t.is_alive():
        app.processEvents()
    t.join(timeout=5.0)

    win.stop_live_bridge()
    win.close()
    assert results["ping"]["status"] == "alive"
    assert results["shape"]["kind"] == "fill"
    assert results["sim"]["ok"]
    assert results["sim"]["stitch_count"] > 100
