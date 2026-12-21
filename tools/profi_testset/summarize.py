"""Fasst Testsatz-Ergebnisse zusammen: python summarize.py testset/res/<tag> [testset/res/<tag2>]"""
import sys, json, glob, os
import numpy as np
KEYS = [("winkel_med", "Winkel° (med)"), ("winkel_p20", ">20° Anteil"), ("deckung", "Deckung"), ("ueberstand", "Überstand mm²"),
        ("sichtbar_mm", "sichtb. Verb. mm"), ("schnitte", "Schnitte"), ("lagen_p95", "Lagen p95"), ("stiche", "Stiche"), ("rest_mm2", "Flick-Füllung mm²")]
def load(d):
    R = {}
    for f in sorted(glob.glob(d + "/*.json")):
        j = json.load(open(f))
        R[os.path.basename(f)[:-5]] = j["glyphs"]
    return R
def agg(R, who):
    vals = {k: [] for k, _ in KEYS}
    for font, gl in R.items():
        for ch, r in gl.items():
            e = r[who]
            if "error" in e: continue
            for k, _ in KEYS:
                v = e.get(k)
                if v is None and who == "profi" and k == "rest_mm2": v = 0.0
                if v is None and who == "profi" and k == "stuecke": v = sum(1 for _ in [0]) * float("nan")
                if v is not None: vals[k].append(v)
    return {k: (np.nanmean(v) if v else float("nan")) for k, v in vals.items()}
tags = sys.argv[1:]
Rs = [load(t) for t in tags]
print("| Messgrösse | Profi | " + " | ".join(os.path.basename(t) for t in tags) + " |")
print("|---|---|" + "---|" * len(tags))
pro = agg(Rs[0], "profi"); engs = [agg(R, "engine") for R in Rs]
for k, lab in KEYS:
    print("| %s | %.2f | %s |" % (lab, pro[k], " | ".join("%.2f" % e[k] for e in engs)))
# schlechteste Buchstaben (Winkel) im letzten Lauf
R = Rs[-1]
worst = []
for font, gl in R.items():
    for ch, r in gl.items():
        e = r["engine"]
        if e.get("winkel_p20") is not None:
            worst.append((e["winkel_p20"] - (r["profi"].get("winkel_p20") or 0), font, ch, e["winkel_p20"], e["deckung"]))
worst.sort(reverse=True)
print("\nSchlechteste Buchstaben (Anteil >20° über Profi):")
for w in worst[:20]:
    print("  %-26s %s  +%.2f (engine %.2f, Deckung %.2f)" % (w[1], w[2], w[0], w[3], w[4]))
errs = sum(1 for R in Rs for gl in R.values() for r in gl.values() if "error" in r["engine"])
print("\nFehler:", errs, " Buchstaben:", sum(len(gl) for gl in Rs[-1].values()))
