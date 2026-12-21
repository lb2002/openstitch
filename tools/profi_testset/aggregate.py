"""Fasst die Schriften-Analyse (an/*.jsonl) zu Profi-Regeln zusammen."""
import sys, json, glob, collections, math
import numpy as np

rows, fonts = [], {}
for f in glob.glob(sys.argv[1] + "/*.jsonl"):
    for l in open(f):
        d = json.loads(l)
        if d["kind"] == "font": fonts[d["font"]] = d["meta"]
        elif d["kind"] == "glyph": rows.append(d)

def fv(p, k, default):
    v = p.get(k)
    try: return float(v)
    except Exception: return default

def b(p, k):
    return str(p.get(k, "False")).lower() == "true"

sat, runs, fills = [], [], []
for g in rows:
    for s in g["satins"]: s["font"] = g["font"]; sat.append(s)
    for r in g["run_objs"]: r["font"] = g["font"]; runs.append(r)
    for x in g["fills"]: x["font"] = g["font"]; fills.append(x)

def q(a, ps=(10, 25, 50, 75, 90)):
    a = np.array([x for x in a if x is not None and not math.isnan(x)])
    return "n=%d " % len(a) + " ".join("p%d=%.2f" % (p, np.percentile(a, p)) for p in ps) if len(a) else "n=0"

out = []
P = out.append
P("# Profi-Regeln aus %d Ink/Stitch-Schriften (%d Buchstaben)\n" % (len(fonts), len(rows)))
P("Objekte: %d Satinsäulen, %d Laufstiche, %d Füllflächen\n" % (len(sat), len(runs), len(fills)))
# Lizenz
lic = collections.Counter((m.get("font_license") or "?") for m in fonts.values())
P("## Lizenzen der Schriften\n" + "\n".join("- %s: %d" % kv for kv in lic.most_common()) + "\n")
# Satin
P("## Satinsäulen\n")
P("- Breite (Median je Säule, mm, bei Originalgrösse): " + q([s["w_med"] for s in sat]))
P("- Dichte zigzag_spacing_mm (fehlend = Ink/Stitch-Standard 0.4): " + q([fv(s["p"], "zigzag_spacing_mm", 0.4) for s in sat]))
P("- Zugkompensation pull_compensation_mm (fehlend = 0): " + q([fv(s["p"], "pull_compensation_mm", 0.0) for s in sat]))
P("- Zugkompensation %% pull_compensation_percent (fehlend = 0): " + q([fv(s["p"], "pull_compensation_percent", 0.0) for s in sat]))
P("- short_stitch_distance_mm: " + q([fv(s["p"], "short_stitch_distance_mm", 0.25) for s in sat]))
P("- short_stitch_inset (%%): " + q([fv(s["p"], "short_stitch_inset", 15) for s in sat]))
P("- max_stitch_length_mm (Split): " + q([fv(s["p"], "max_stitch_length_mm", float('nan')) for s in sat]))
P("- Säulenlänge mm: " + q([s["length"] for s in sat]))
P("- Sprossen je Säule: " + q([s["rungs"] for s in sat]))
P("")
# Unterlage nach Breite
P("### Unterlage nach Säulenbreite (Anteil der Säulen)\n")
P("| Breite mm | n | Mittellauf | Kantenlauf | Zickzack | keine | Dichte p50 | Zug mm p50 |")
P("|---|---|---|---|---|---|---|---|")
bins = [0, 1, 1.5, 2, 3, 4, 5, 7, 100]
for lo, hi in zip(bins, bins[1:]):
    ss = [s for s in sat if lo <= s["w_med"] < hi]
    if not ss: continue
    cw = np.mean([b(s["p"], "center_walk_underlay") for s in ss]); ct = np.mean([b(s["p"], "contour_underlay") for s in ss])
    zz = np.mean([b(s["p"], "zigzag_underlay") for s in ss])
    none = np.mean([not (b(s["p"], "center_walk_underlay") or b(s["p"], "contour_underlay") or b(s["p"], "zigzag_underlay")) for s in ss])
    P("| %.1f–%.1f | %d | %.0f%% | %.0f%% | %.0f%% | %.0f%% | %.2f | %.2f |" % (lo, hi, len(ss), cw * 100, ct * 100, zz * 100, none * 100,
        np.median([fv(s["p"], "zigzag_spacing_mm", 0.4) for s in ss]), np.median([fv(s["p"], "pull_compensation_mm", 0.0) for s in ss])))
P("")
# Läufe
P("## Laufstiche\n")
P("- Stichlänge running_stitch_length_mm (Std. 2.5): " + q([fv(r["p"], "running_stitch_length_mm", 2.5) for r in runs]))
P("- Bohnenstich-Wiederholungen bean_stitch_repeats: " + q([fv(r["p"], "bean_stitch_repeats", 0) for r in runs]))
P("- Länge je Lauf mm: " + q([r["length"] for r in runs]))
P("")
P("## Füllungen\n")
P("- Reihenabstand row_spacing_mm (Std. 0.25): " + q([fv(x["p"], "row_spacing_mm", 0.25) for x in fills]))
P("- max. Stichlänge: " + q([fv(x["p"], "max_stitch_length_mm", 3.0) for x in fills]))
P("")
# Aufbau je Buchstabe
P("## Aufbau je Buchstabe\n")
P("- Objekte je Buchstabe: " + q([g["n"] for g in rows]))
P("- Satinsäulen je Buchstabe (nur Satin-Schriften): " + q([len(g["satins"]) for g in rows if len(g["satins"]) > 0]))
P("- Schnitt-/Stopp-Befehle je Buchstabe: " + q([g["cmds"] for g in rows], (50, 90, 99)) + "  (Anteil Buchstaben mit Schnitt: %.1f%%)" % (100 * np.mean([g["cmds"] > 0 for g in rows])))
gaps = [x for g in rows for x in g["gaps"] if x is not None]
P("- Abstand Ende→Anfang zwischen aufeinanderfolgenden Objekten (mm): " + q(gaps, (50, 75, 90, 95, 99)))
P("- Anteil Übergänge ≤ 1 mm: %.0f%%, ≤ 2 mm: %.0f%%, > 5 mm: %.1f%%" % (100 * np.mean(np.array(gaps) <= 1), 100 * np.mean(np.array(gaps) <= 2), 100 * np.mean(np.array(gaps) > 5)))
hr = sum(g["hidden_runs"] for g in rows); rr = sum(g["runs"] for g in rows)
P("- Laufstiche, die später von Satin/Füllung zugedeckt werden (Verbindungsläufe): %d von %d (%.0f%%)" % (hr, rr, 100 * hr / max(rr, 1)))
ov = [x for g in rows for x in g["overlaps"]]
P("- Überlappung zweier Säulen (Fläche / kleinere Säule): " + q(ov, (25, 50, 75, 90)) + "; Paare mit Überlappung je Buchstabe: " + q([len(g["overlaps"]) for g in rows if g["satins"]], (50, 90)))
# typische Sequenzen
seqs = collections.Counter(g["kinds"].replace("r", "r").replace("s", "s") for g in rows if g["satins"])
P("- Häufigste Abfolgen (s=Satin, r=Lauf, f=Füllung): " + ", ".join("%s ×%d" % kv for kv in seqs.most_common(12)))
P("")
# Schriften-Tabelle
P("## Schriften\n")
P("| Schrift | Lizenz | Buchst. | Satin | Lauf | Füll | Dichte p50 | Zug p50 | Schnitte/Bst |")
P("|---|---|---|---|---|---|---|---|---|")
byf = collections.defaultdict(list)
for g in rows: byf[g["font"]].append(g)
for f in sorted(byf):
    gs = byf[f]; s_ = [s for g in gs for s in g["satins"]]
    P("| %s | %s | %d | %d | %d | %d | %s | %s | %.2f |" % (f, (fonts.get(f, {}).get("font_license") or "?")[:28], len(gs), len(s_),
        sum(len(g["run_objs"]) for g in gs), sum(len(g["fills"]) for g in gs),
        "%.2f" % np.median([fv(s["p"], "zigzag_spacing_mm", 0.4) for s in s_]) if s_ else "-",
        "%.2f" % np.median([fv(s["p"], "pull_compensation_mm", 0) for s in s_]) if s_ else "-",
        np.mean([g["cmds"] for g in gs])))
print("\n".join(out))
