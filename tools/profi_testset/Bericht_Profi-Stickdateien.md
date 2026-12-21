# Profi-Stickdateien: was es gibt, was die Profis machen, wo unsere Engine steht

Stand 20.12.2026, Abend.

## 1. Was ich heruntergeladen habe

**Frei lizenzierte, von Hand digitalisierte Stickdaten gibt es fast nur an einer Stelle: bei den Ink/Stitch-Schriften.**

| Quelle | Inhalt | Lizenz | Nutzen |
|---|---|---|---|
| Ink/Stitch embroidery-fonts | 147 Schriften, ~27 500 Buchstaben, 82 000 Satinsäulen, 83 000 Läufe, 17 000 Füllflächen. Jede Säule mit Schienen, Sprossen (= Stichrichtung), Dichte, Zugkompensation, Unterlage, Reihenfolge | meist SIL OFL, einige CC-BY-SA, 8 CC-BY-NC-SA | **Hauptquelle**, alles ausgewertet |
| Ink/Stitch-Website | 30 Musterdateien (alle Stichtypen: Satin, Tatami, Ripple, Kreuzstich …) + Workshop-Dateien | GPL | Beispiele für Füllungen |
| EmbroidePy/samples | Dieselbe Zufallsdatei in 30 Formaten | frei | nur Format-Tests |
| DasUnicorn/embroidery | 1 Design (DST/PES/VP3) | CC-BY-NC-SA | Hobby-Qualität |
| c3d2/embroidery-patterns | wenige Muster | CC0 | klein |

Bewusst **nicht** geladen: Sammlungen „kostenloser“ kommerzieller Designs auf GitHub (ohne Lizenz, oft Raubkopien) und Händler-Freebies (nur private Nutzung). Codeberg und die Uni-Genf-Emoji-Sammlung (CC-BY-SA) sind aus der Cloud gesperrt, die kann ich bei Bedarf über dein Gerät holen.

## 2. Was die Profis machen (gemessen an 143 Schriften)

**Breite → Einstellungen** (effektive Säulenbreite bei der vorgesehenen Grösse):

| Säulenbreite | Dichte | Zugkompensation | Unterlage |
|---|---|---|---|
| unter 1,2 mm | 0,25 mm | 0,1 mm | Mittellauf (oder Kantenlauf) |
| 1,2–1,6 mm | 0,25–0,4 mm | 0,2 mm | gemischt |
| 1,6–7 mm | 0,4 mm (Serifenschriften oft 0,3) | 0,2 mm | **Zickzack** (50–80 %), Kantenlauf 10–30 % |
| über 7 mm | Zickzack-Unterlage, Säule meist geteilt | – | Zickzack |

Weitere Regeln aus den Daten:

1. **Kleine Schrift (5–8 mm) als Satin geht**: Jede kleine Profi-Variante (z. B. „Bathaus Small“, „Computer Small“) nimmt Dichte 0,25, fast keine Zugkompensation, nur Mittellauf – und verlangt **dünnes Garn (60er) und Nadel 60**. Mit 40er Garn bleibt der Steppstich für EST./2021 richtig.
2. **Nie schneiden im Buchstaben**: Nur 0,1 % der Buchstaben haben einen Schnitt.
3. **Verbindungen verstecken**: 71 % aller Läufe sind Wege, die eine spätere Säule zudeckt. Das typische Muster ist Lauf → Säule → Lauf → Säule.
4. **Stossen statt überlappen**: Säulen überlappen im Mittel nur 2 % ihrer Fläche.
5. **Stichrichtung**: Bei waagrechten und senkrechten Strichen liegen die Stiche senkrecht zur Säule (2–5° Abweichung). **Bei schrägen Strichen weichen die Profis im Mittel 12–15° ab**: Die Stiche drehen sich zur geraden Endkante (Grund- oder Oberlinie). Bei Bögen (C, S, U) bleiben sie senkrecht.
6. **Ecken wie beim L**: eine Säule mit gefächerten Stichen um die Ecke, keine zwei Stücke.

Volle Tabellen: `daten/profi_regeln.md`, `daten/regeln_nach_breite.md`.

## 3. Der Testsatz

14 Profi-Schriften × 36 Zeichen (A–Z, 0–9) × 2 Grössen (10 mm wie TREEMONT, 25 mm). Die Engine bekommt nur den **Umriss** des Buchstabens und wird am Aufbau des Profis gemessen. Ein Lauf dauert etwa eine Minute. Er liegt im Repo unter `tools/profi_testset/`, mit Anleitung im README.

| Messgrösse | Profi | Engine vorher | Engine jetzt |
|---|---|---|---|
| Stichrichtung: mittlere Abweichung | 5° | 12,5° | 12,1° |
| Stiche mehr als 20° schief | 14 % | 30 % | 29 % |
| Deckung der Buchstabenfläche | 96 % | 93 % | 93 % |
| Flick-Füllung (nicht als Säule gefasst) | 0 | 3,4 mm²/Buchstabe | 3,3 |
| Schnitte im Buchstaben | 0 | 0 (nur Schlussschnitt) | 0 |

Kontrolle, dass die Messung stimmt: Mit der Caesarus-Vorlage auf der Caesarus-Schrift erreicht die Engine 6° und 5 % schiefe Stiche, also praktisch Profi-Niveau. **Auf anderen Schriften macht die Caesarus-Vorlage es aber schlechter (13,3° statt 12,3°, viermal mehr Überstand).** Eine einzige Vorlage passt also nicht auf alle Schriften.

## 4. Was ich in die Engine eingebaut habe

**Endschnitt-Regel** (`engine/satin.py`, `END_ALIGN`): Endet ein gerader, schräger Strich an einer geraden Kante, drehen die Stiche zu dieser Kante. Gehen beide Enden auf gerade Kanten (X, V, Z, W), dreht sich der ganze Strich gleichmässig. Bögen und runde Enden bleiben wie bisher. Ergebnis: 152 Buchstaben besser, 65 leicht schlechter, insgesamt besser. Am meisten bringt es bei X, Z, V, W und Y. Bilder: `bilder/vorher_X_Z_V.png`, `bilder/nachher_X_Z_V.png`. Dazu kommen 3 neue Tests, alle 204 Tests sind grün.

## 5. Was die Messung als Nächstes zeigt (`bilder/offen_L_U_K.png`)

1. **Kreuzungen (X, K)**: Die Engine teilt das X in 4 Stücke. Der Profi stickt einen Balken durch und setzt den anderen in 2 Stücken an.
2. **Ecken (L, Z, 2, 4)**: Die Engine macht 2 Säulen plus Flick-Füllung. Der Profi macht eine Säule mit Fächer.
3. **Abgerundete Enden**: Sie werden mit kleinen Füllflächen geflickt, statt dass die Säule ausläuft.

## 6. Eigenes kleines Modell (Schritt 2)

- **Freie Datensätze mit echten Stichdateien gibt es nicht.** Die Forschung (MSEmbGAN, EmbroMaster, EmbroiderAnything) arbeitet mit Bildern oder sagt nur Regionen und Stichart voraus, nicht die Stiche selbst. Die einzigen grossen Datensätze sind Bilder ohne klare Lizenz.
- **Aber wir haben genau die richtigen Daten für den schwierigen Teil**: Die Ink/Stitch-Schriften enthalten etwa 17 000 Buchstaben mit Umriss → Säulen → Stichrichtung → Reihenfolge, gezeichnet von Profis. Das ist ein Trainingssatz für „Umriss rein, Säulen raus“. Die Stiche rechnet weiterhin unsere Engine.
- Die Messung oben zeigt, dass sich das lohnt. Mit Profi-Säulen liegt die Engine bei 6°, mit dem Skelett bei 12°, und eine feste Vorlage passt nur auf ihre eigene Schrift.
- Vorschlag: zuerst ein kleines Modell, das je Umrisspunkt die Stichrichtung vorhersagt (wie ein Richtungsfeld). Das kann auf einer normalen Grafikkarte oder sogar auf der CPU trainiert werden, und gemessen wird mit diesem Testsatz.

## Fragen an dich

1. Sollen die Engine-Grundwerte an die Profi-Daten angepasst werden? Zugkompensation 0,15 → 0,2 mm und Zickzack- statt Kantenlauf-Unterlage für Säulen von 1,6–5 mm. Beides kann ich am Bildschirm nicht prüfen, nur auf einem Probestick.
2. Hast du 60er Garn und Nadeln 60/8? Dann könnten EST./2021 als feiner Satin gestickt werden wie bei den Profi-„Small“-Schriften.
3. Soll ich als Nächstes die Kreuzungen und Ecken angehen (sichtbar bei M, X, K, L) oder mit dem Modell aus Punkt 6 beginnen?
