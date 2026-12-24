# Profi-Testsatz (Ink/Stitch-Schriften als Massstab)

Die Ink/Stitch-Stickschriften (github.com/inkstitch/embroidery-fonts) sind von Hand digitalisiert:
jede Säule hat Schienen, Sprossen (= Stichrichtung), Dichte, Zugkompensation, Unterlage und eine
durchdachte Reihenfolge. Hier dienen 14 davon als Massstab für die Engine.

**Prinzip:** Die Engine bekommt für jeden Buchstaben nur den Umriss (wie bei einem Logo) und muss
Säulen, Richtung und Reihenfolge selbst finden. Gemessen wird gegen den Aufbau des Profis.

## Laufen lassen

    python tools/profi_testset/run_testset.py <name>                  # Skelett-Methode (glyph_template=off)
    python tools/profi_testset/run_testset.py <name> --template auto  # mit Buchstaben-Vorlagen
    python tools/profi_testset/summarize.py tools/profi_testset/res/<alt> tools/profi_testset/res/<neu>
    python tools/profi_testset/render_compare.py . bild.png 25 caesarus_SC_FI:X roman_ags:Z

Dauer: ca. 1 Minute (14 Schriften × 36 Zeichen × 10 und 25 mm).

## Messgrössen

| Name | Bedeutung | Ziel |
|---|---|---|
| Winkel° (med) | Abweichung der Satin-Stichrichtung von den Profi-Sprossen | ≈ Profi (5°) |
| >20° Anteil | Anteil Stiche, die sichtbar schief zum Profi liegen | ≈ Profi (14 %) |
| Deckung | Anteil der Buchstabenfläche unter Faden | ≥ 0.95 |
| Überstand | Faden ausserhalb des Umrisses (mm²) | klein |
| sichtb. Verb. | Verbindungsfäden ausserhalb des Buchstabens (mm) | 0 |
| Schnitte | Schnitte im Buchstaben (1 = Schlussschnitt) | 1 |
| Lagen p95 | Fadenlagen (hart ab ~4–5) | ≈ Profi |
| Flick-Füllung | Fläche, die die Engine nicht als Säule fasst und mit Füllstich flickt (mm²) | 0 |

Die Profi-Spalte ist eine Nachrechnung der Ink/Stitch-Säulen (Unterlage + Satin + Läufe), keine
echte Ink/Stitch-Ausgabe; „sichtb. Verb.“ und „Überstand“ der Profi-Spalte sind darum nur grob.

## Dateien

- `ref/*.json.gz` – Profi-Aufbau je Buchstabe (aus `pro_reference.py`), Lizenzen in `lizenzen/`
  (meist SIL OFL 1.1; emilio_20_simple/geneva_simple CC-BY-SA, excalibur Public Domain).
  Nur für Tests/Messungen, nicht als Schrift ausliefern ohne Lizenzhinweis.
- `analyze_fonts.py` – wertet alle 147 Schriften aus (Parameter, Breiten, Reihenfolge, Überlappung)
- `aggregate.py`, `rules_effective.py`, `angle_study.py` – Regeln aus der Auswertung
- `pro_benchmark.py` – Messung je Buchstabe, `run_testset.py` – alles parallel, `summarize.py` – Tabelle
