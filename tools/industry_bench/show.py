"""Bild eines Testdesigns mit Problemstellen: Fadenlagen > 3.5 rot, sichtbare Wege blau, Nester gelb.

    python tools/industry_bench/show.py <design> out.png [px_per_mm]
"""
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.abspath(os.path.join(HERE, "..", "..")))
sys.path.insert(0, HERE)

import cv2  # noqa: E402
import numpy as np  # noqa: E402
from scipy.spatial import cKDTree  # noqa: E402

import bench  # noqa: E402
from openstitch.analysis.stitches import Trace, layers_map  # noqa: E402
from openstitch.core.stitchplan import Cmd  # noqa: E402
from openstitch.engine.geom import polygons_of  # noqa: E402


def render(design, plan, path, px=12.0):
    t = Trace.of(plan)
    seg, blk = t.sewn_segments()
    area, band = bench.target_geom(design)
    x0, y0 = seg[:, [0, 2]].min() - 3, seg[:, [1, 3]].min() - 3
    x1, y1 = seg[:, [0, 2]].max() + 3, seg[:, [1, 3]].max() + 3
    W, H = int((x1 - x0) * px), int((y1 - y0) * px)
    img = np.full((H, W, 3), 255, np.uint8)
    P = lambda a: np.round((np.asarray(a)[:, :2] - (x0, y0)) * px * 16).astype(np.int32)  # noqa: E731
    for g in (area, band):
        if g is None:
            continue
        for p in polygons_of(g):
            cv2.polylines(img, [P(p.exterior.coords)] + [P(r.coords) for r in p.interiors], True,
                          (0, 170, 0), 1, cv2.LINE_AA, 4)
    lay = layers_map(seg, x0, y0, int((x1 - x0) / 0.5) + 1, int((y1 - y0) / 0.5) + 1, 0.5, 0.27)
    for iy, ix in zip(*np.nonzero(lay > 3.5)):
        a = (int(ix * 0.5 * px), int(iy * 0.5 * px))
        b = (int((ix + 1) * 0.5 * px), int((iy + 1) * 0.5 * px))
        cv2.rectangle(img, a, b, (180, 180, 255) if lay[iy, ix] < 4.5 else (90, 90, 255), -1)
    want = area if band is None else (band if area is None else area.union(band))
    tol = want.buffer(bench.OVER_TOL)
    from shapely.geometry import Point
    from shapely.prepared import prep
    pt = prep(tol)
    for (ax, ay, bx, by) in seg:
        col = (60, 60, 60)
        if not pt.contains(Point((ax + bx) / 2, (ay + by) / 2)):
            col = (255, 80, 0)
        cv2.line(img, tuple(P([(ax, ay)])[0]), tuple(P([(bx, by)])[0]), col, 1, cv2.LINE_AA, 4)
    for i in np.nonzero(t.cmd == Cmd.JUMP)[0]:
        if i > 0:
            cv2.line(img, tuple(P([(t.x[i - 1], t.y[i - 1])])[0]), tuple(P([(t.x[i], t.y[i])])[0]),
                     (200, 0, 200), 1, cv2.LINE_AA, 4)
    pen = np.column_stack((t.x[t.cmd == Cmd.STITCH], t.y[t.cmd == Cmd.STITCH]))
    cnt = cKDTree(pen).query_ball_point(pen, bench.HOT_R, return_length=True)
    for (x, y) in pen[cnt > 8]:
        cv2.circle(img, tuple(P([(x, y)])[0]), int(px * 0.4), (0, 200, 255), 2, cv2.LINE_AA, 4)
    cv2.imwrite(path, img)


if __name__ == "__main__":
    from PySide6.QtCore import QCoreApplication
    app = QCoreApplication.instance() or QCoreApplication(sys.argv)
    name, out = sys.argv[1], sys.argv[2]
    px = float(sys.argv[3]) if len(sys.argv) > 3 else 12.0
    d = bench.corpus()[name]()
    render(d, d.build_plan(), out, px)
    print(out)
