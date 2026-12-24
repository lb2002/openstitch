"""Vergleich zweier Audit-Läufe: python tools/industry_bench/compare.py base neu [--all]"""
import json
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
KEYS = ["score", "edge_pull", "cover_pull", "over_pull_mm", "hot_max", "layers_p99", "short_pct",
        "visible_travel_mm", "excess_trims", "trims", "stitches"]


def load(tag):
    with open(os.path.join(HERE, "res", f"{tag}.json"), encoding="utf-8") as f:
        return json.load(f)


def main():
    a, b = load(sys.argv[1]), load(sys.argv[2])
    names = [n for n in a if n in b]
    print(f"{'Design':24} " + " ".join(f"{k[:10]:>21}" for k in KEYS[:7]))
    for n in sorted(names, key=lambda n: b[n].get("score", 0)):
        if "--all" not in sys.argv and abs(a[n].get("score", 0) - b[n].get("score", 0)) < 0.05 and b[n].get("score", 0) > 97:
            continue
        cells = []
        for k in KEYS[:7]:
            va, vb = a[n].get(k), b[n].get(k)
            cells.append(f"{'-' if va is None else f'{va:.3g}':>9} → {'-' if vb is None else f'{vb:.3g}':<9}")
        print(f"{n:24} " + " ".join(cells))
    print()
    for k in KEYS:
        va = [a[n][k] for n in names if k in a[n] and k in b[n]]
        vb = [b[n][k] for n in names if k in a[n] and k in b[n]]
        if va:
            print(f"{k:20} Mittel {np.mean(va):9.3f} → {np.mean(vb):9.3f}   Summe {np.sum(va):10.1f} → {np.sum(vb):10.1f}")


if __name__ == "__main__":
    main()
