"""Wie legen Profis die Stichrichtung in Satinsäulen? Abweichung von 'senkrecht zur Säule' je Säulenneigung."""
import sys, json, glob, math
HERE = __import__("os").path.dirname(__import__("os").path.abspath(__file__))
sys.argv = [sys.argv[0], __import__("os").path.join(HERE, "..", "..")] + sys.argv[1:]
sys.path.insert(0, HERE)
import numpy as np
import pro_benchmark as pb
from shapely.geometry import LineString
rows = []
for f in sorted(glob.glob(__import__("os").path.join(HERE, "ref", "*.json.gz"))):
    ref = pb._load_ref(f)
    for ch, objs in ref["glyphs"].items():
        if not ("A" <= ch <= "Z"): continue
        for o in objs:
            if o["kind"] != "satin": continue
            mids, dirs = pb.pair_field(o, step=0.5)
            if len(mids) < 5: continue
            M = np.array(mids)
            # Achse: Tangente der Mittellinie
            for i in range(1, len(M) - 1):
                tx, ty = M[i + 1] - M[i - 1]
                if math.hypot(tx, ty) < 0.2: continue
                axis = math.atan2(ty, tx)
                normal = axis + math.pi / 2
                dev = (dirs[i] - normal + math.pi / 2) % math.pi - math.pi / 2
                # Säulenneigung: 0 = waagrecht, 90 = senkrecht
                tilt = abs(math.degrees((axis + math.pi / 2) % math.pi - math.pi / 2))
                # Position in der Säule (0 = Ende, 0.5 = Mitte)
                pos = min(i, len(M) - 1 - i) / (len(M) - 1)
                # Stichwinkel absolut (0 = waagrecht)
                absang = math.degrees((dirs[i] + math.pi / 2) % math.pi - math.pi / 2)
                rows.append((ref["font"], tilt, math.degrees(dev), pos, absang))
A = np.array([(r[1], r[2], r[3], r[4]) for r in rows])
print("Messpunkte:", len(A))
print("| Säulenneigung | n | |Abw. senkrecht| p50 | p75 | Anteil >15° | Stich |Winkel| zu waagrecht p50 |")
print("|---|---|---|---|---|---|")
for lo, hi in [(0, 15), (15, 35), (35, 55), (55, 75), (75, 90.1)]:
    s = A[(A[:, 0] >= lo) & (A[:, 0] < hi)]
    if len(s) == 0: continue
    print("| %d–%d° | %d | %.1f° | %.1f° | %.0f%% | %.1f° |" % (lo, hi, len(s), np.median(np.abs(s[:, 1])), np.percentile(np.abs(s[:, 1]), 75), 100 * np.mean(np.abs(s[:, 1]) > 15), np.median(np.abs(s[:, 3]))))
print("\nNach Position in der Säule (nur 35–90° Neigung):")
for lo, hi in [(0, 0.05), (0.05, 0.15), (0.15, 0.3), (0.3, 0.51)]:
    s = A[(A[:, 2] >= lo) & (A[:, 2] < hi) & (A[:, 0] >= 35)]
    print("  pos %.2f–%.2f n=%d |Abw| p50 %.1f°, p75 %.1f°" % (lo, hi, len(s), np.median(np.abs(s[:, 1])), np.percentile(np.abs(s[:, 1]), 75)))
# Richtung der Abweichung bei schrägen Säulen: zieht der Profi Richtung waagrecht?
s = A[(A[:, 0] >= 20) & (A[:, 0] < 70)]
toward = []
for tilt, dev, pos, absang in s:
    perp_abs = 90 - tilt  # |Winkel| eines senkrecht-zur-Säule Stichs zur Waagrechten
    toward.append(abs(absang) < perp_abs - 2)
print("\nSchräge Säulen (20–70°): Profi-Stich flacher (näher waagrecht) als senkrecht-zur-Säule: %.0f%%" % (100 * np.mean(toward)))
