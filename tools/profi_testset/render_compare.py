"""Bild: Profi (links) vs Engine (rechts) für einzelne Buchstaben.
python render_compare.py <repo> <out.png> <höhe> font:ch [font:ch ...]"""
import sys, json, math, os
sys.argv_saved = list(sys.argv)
REPO = sys.argv[1]
sys.argv = [sys.argv[0], REPO]
sys.path.insert(0, __import__("os").path.dirname(__file__))
import pro_benchmark as pb
import matplotlib; matplotlib.use("Agg")
import matplotlib.pyplot as plt
args = sys.argv_saved
out, H, items = args[2], float(args[3]), args[4:]
tpl = "off"
if "--template" in items:
    i = items.index("--template"); tpl = items[i + 1]; items = items[:i] + items[i + 2:]
fig, axes = plt.subplots(len(items), 2, figsize=(8, 4 * len(items)), squeeze=False)
for row, it in enumerate(items):
    font, ch = it.split(":")
    ref = pb._load_ref(os.path.join(os.path.dirname(os.path.abspath(__file__)), "ref", font + ".json.gz"))
    g = ref["glyphs"]; href = g.get("H") or g.get("I")
    ys = [y for o in href if o["kind"] == "satin" for x, y in o["r0"] + o["r1"]]
    s = H / (max(ys) - min(ys))
    objs = g[ch]
    pts = [p for o in objs for k in ("r0", "r1") if k in o for p in o[k]]
    mx = min(p[0] for p in pts); my = min(p[1] for p in pts)
    objs = pb.transform_ref(objs, s, -mx * s, -my * s)
    outl = pb.outline(objs)
    _, pro_runs = pb.pro_metrics(objs)
    r, plan = pb.bench_glyph(objs, tpl, ch=ch)
    for ax, title in ((axes[row][0], "Profi (%s)" % font), (axes[row][1], "OpenStitch-Engine")):
        polys = [outl] if outl.geom_type == "Polygon" else list(outl.geoms)
        for p in polys:
            x, y = p.exterior.xy; ax.fill(x, y, color="#eee", zorder=0)
        ax.set_aspect("equal"); ax.invert_yaxis(); ax.axis("off"); ax.set_title(title, fontsize=10)
    ax = axes[row][0]
    cmap = plt.get_cmap("viridis")
    prev = None
    for i, run in enumerate(pro_runs):
        c = cmap(i / max(len(pro_runs) - 1, 1))
        xs, ys_ = [q[0] for q in run], [q[1] for q in run]
        ax.plot(xs, ys_, lw=0.35, color=c)
        if prev is not None and run:
            ax.plot([prev[0], run[0][0]], [prev[1], run[0][1]], lw=0.6, color="red", ls=":")
        if run: prev = run[-1]
    ax = axes[row][1]
    from openstitch.core.stitchplan import Cmd
    st = [s_ for b in plan.blocks for s_ in b.stitches]
    n = len(st)
    prev = None
    for i, s_ in enumerate(st):
        if s_.cmd == Cmd.STITCH:
            if prev is not None:
                ax.plot([prev[0], s_.x], [prev[1], s_.y], lw=0.35, color=cmap(i / max(n - 1, 1)))
            prev = (s_.x, s_.y)
        elif s_.cmd in (Cmd.JUMP, Cmd.TRIM):
            if prev is not None and s_.cmd == Cmd.JUMP:
                ax.plot([prev[0], s_.x], [prev[1], s_.y], lw=0.6, color="red", ls=":")
            prev = None if s_.cmd == Cmd.TRIM else (s_.x, s_.y)
    e = r
    axes[row][1].set_title("Engine: Winkel %.0f°, >20°: %.0f%%" % (e["winkel_med"] or 0, 100 * (e["winkel_p20"] or 0)), fontsize=10)
plt.tight_layout(); plt.savefig(out, dpi=110)
print(out)
