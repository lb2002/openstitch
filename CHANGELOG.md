# Changelog

## v0.6.2

### Stitching
- Circular fill in jagged shapes (leaves): when no path inside the shape connects two arcs, the thread now runs just inside the edge, as the normal fill already does, instead of jumping.
- Circular fill starts where the needle enters and, if that is shorter, runs backwards, so it ends near the next object of the same colour.
- Ink/Stitch poppy sample: 15 → 13 jumps. Butterfly sample: slightly less thread. All other samples unchanged.

## v0.6.1

### Plugin for Claude Code and the ChatGPT desktop app
- OpenStitch can now be installed straight from this repository as a plugin. Claude Code: `claude plugin marketplace add lb2002/openstitch`, then `claude plugin install openstitch@openstitch`. ChatGPT desktop app / Codex: `codex plugin marketplace add lb2002/openstitch`, then `codex plugin add openstitch@openstitch`.
- The plugin starts the OpenStitch MCP server on your own computer. The first start sets up its own Python environment (about 5 minutes). Meanwhile a stand-in answers at once with a progress tool, so the app does not give up waiting.
- A guide for the assistant (skill) explains the workflow: import or digitize, preview, virtual stitch-out, improve, export.
- MCP: `openstitch_edit_object` can set "machine stops afterwards" (`stop_after`), and `openstitch_inspect` shows it.

## v0.6.0

### Appliqué: machine stops
- New object setting **"Machine stops afterwards"** in the properties panel. After the object, the machine stops, for example so the fabric can be placed or trimmed. The stitch file gets a colour change there, even when the colour stays the same. This is how Ink/Stitch and the machine formats mark a stop.
- Ink/Stitch `stop_after="True"` is imported. Ink/Stitch appliqué sample: the same 7 sections as in Ink/Stitch (placement line, stop, tack-down, stop, cover satin and so on). Before, it had 4 sections and the machine would have stitched straight through.
- Sorting by colour never moves an object across a stop, because the order there is the work sequence.

### Ink/Stitch import
- Columns that the digitizer marked as satin stay satin up to 20 mm wide (before: 12 mm, wider ones became a fill). Ink/Stitch puff sample: thread 3.5 → 9.6 m (Ink/Stitch: 12.4 m), and it now looks like the Ink/Stitch result.

## v0.5.9

### Speed
- Hidden travel inside a fill (the path under rows that are not yet stitched) searched the whole open area every time. For very complex areas (more than 600 corners, for example cross-stitch charts with many islands) it now searches only the strip around the straight line in which a path of the allowed length can lie. Cross-stitch chart sample at 200 mm: 169 → 55 seconds.
- Side effect: the path search gives up less often on such areas. Same sample: jumps 102 → 56, with about 1 % more stitches.
- Simple areas are calculated exactly as before. 34 of the 36 Ink/Stitch samples give byte-identical files.

## v0.5.8

### Ink/Stitch import
- **E-stitch:** a satin column with `satin_method="e_stitch"` becomes an E-stitch, the stitch used to hold appliqués. Before, it became a dense satin. At each spacing the needle goes from the first rail to the second and back, and in between it runs along the first rail (`_|_|_|`), as in Ink/Stitch. The spacing comes from `zigzag_spacing_mm` (Ink/Stitch default 0.4 mm). Pull compensation is applied per side.
- E-stitches count against the same file-wide limit as ripple lines, including all `<use>` copies. A crafted file with very many copies stops with an error instead of generating millions of stitches.
- 11 of the 36 Ink/Stitch samples use E-stitches. Dense crane: 25.8k → 24.6k stitches, jumps 5 → 4. Crane: 18.6k → 17.4k stitches, jumps 9 → 7.

### Fewer jumps
- When a single running stitch is the last one before the next object in the same colour, it now runs in the direction that ends near that object. Ink/Stitch iris sample: jumps 18 → 17.

### Checked
- Robustness run over 36 sample files in 3 variants each: no crashes. 99 of 108 runs stitch out, the same count as before. The other 9 stop with an input error.

## v0.5.7

### Fewer jumps
- Contour fill: the outer ring started at an arbitrary point of the outline, and the fill always ended in the middle. Now the outer ring starts at the entry point. When the next object has the same colour and is close, the fill runs from the inside out and ends at the edge next to that object, as Ink/Stitch "inner to outer" does. Ink/Stitch sunflower sample: jumps 18 → 15 (Ink/Stitch: 11).
- A fill now ends where the next object begins when that object has a fixed start, such as a running stitch in the drawn direction from an Ink/Stitch file.

### Checked
- All 36 Ink/Stitch samples: changes only where intended. Industry audit unchanged (98.1).

## v0.5.6

### Fill
- New fill pattern "maeander" (meander, also called stippling). One curved line fills the shape evenly at the row spacing, never crosses itself and ends where it started. Method: a random spanning tree over a grid of 2 × spacing, then one pass around the thickened tree, then smoothing. The same shape always gives the same line.
- Optional zigzag along the meander line (`zigzag_width`), for the fur look of Ink/Stitch.
- A shape too narrow for a meander gets a normal fill instead of nothing. Very large shapes use a coarser grid, so the calculation stays under about 5 seconds.

### Ink/Stitch import
- `fill_method="meander_fill"` becomes the meander pattern. The line spacing comes from `meander_scale_percent`, the zigzag from `zigzag_width_mm`, the stitch length from `running_stitch_length_mm`. Grumpy cat sample: thread 23 → 44 m (Ink/Stitch: 58 m), coverage of the Ink/Stitch result 87 → 89 %, and the fur now looks the same.

### Checked
- The robustness test for fills now also covers the circular and meander patterns: 400 random shapes, nothing stitched outside the shape.
- Three samples that differed a lot from Ink/Stitch (guided fill, monochrome ripple, peacock) are artefacts of the Ink/Stitch reference files. There, Ink/Stitch stitched its own visible stitch plan preview as a second copy. For the peacock, our colour blocks match the first half of the Ink/Stitch file almost exactly (17,339 / 14,793 / 13,485 against 18,179 / 15,111 / 13,480 stitches).

## v0.5.5

### Ink/Stitch import: settings as the digitizer set them
- Satin columns keep the zigzag spacing, pull compensation (fixed amount and percent per side) and underlay chosen in the Ink/Stitch dialog. They stay satin columns even when they are wider than our own satin limit. Crane sample: the feathers are now as wide as in Ink/Stitch (4.0 vs 4.1 mm stitch length).
- Running stitches use the stitch length, number of passes and bean stitch repeats set in Ink/Stitch, instead of always a triple stitch. They also run in the drawn direction, because the digitizer placed start and end so the objects join without jumps. Crane: thread 48 → 42.6 m (Ink/Stitch 43.3 m), jumps 48 → 9 (Ink/Stitch 2).
- Ripple stitch uses the set stitch length, and the computed ripple lines are simplified with a 0.1 mm tolerance as Ink/Stitch does. Before, every computed point became a needle penetration (0.8 mm stitches). Heart sample: 14,100 → 6,500 stitches (Ink/Stitch 5,400), iris 13,700 → 8,600 (8,500).

### Fixed
- Security: choosing the nearest satin guide for a ripple now counts against the import budget, so a crafted SVG with huge guides cannot keep the import busy.

### Checked
- All 36 Ink/Stitch samples: stitch count, jumps and thread are closer to Ink/Stitch or unchanged. Where they differ, it is because we add underlay to satins that have no underlay settings at all.

## v0.5.4

### Ink/Stitch import
- Satin columns marked as guide lines steer a ripple stitch and are no longer stitched themselves. The ripple line is laid onto every rung of its satin guide (spacing from `min_line_dist_mm` or `line_count`), as Ink/Stitch does. Ink/Stitch butterfly sample: 18 → 3 colour changes, 18 → 3 trims, coverage of the Ink/Stitch result 97 %.
- Circular fill (`fill_method="circular_fill"`): concentric circles around the target point command (otherwise the middle of the shape), ring spacing growing from `row_spacing_mm` to `end_row_spacing_mm`. The stitch length follows the curvature (chord at most 0.2 mm off the circle). Arcs are joined by a path inside along the edge instead of jumps. Ink/Stitch poppy sample: thread 60 m (Ink/Stitch 55 m), coverage 98 %.
- A line made of many pieces that follow each other in drawing order (for example an Inkscape pattern along a path) is stitched in one go; gaps up to 3 mm are bridged with a stitch. Butterfly thorn border: 545 pieces, jumps 71 → 6 (Ink/Stitch 5), jumps too short for scissors 25 → 1.

### Fill
- New fill pattern "kreis" (circular), with centre point and optional end spacing.

### Fixed
- A column ends flat, but its outline had round caps. Fills underneath were cut out in a half circle behind the column end, leaving bare fabric (19 % of that spot). The outline now ends flat like the stitches. Industry audit: tight satin curve 87 → 100, average 97.8 → 98.1.

## v0.5.3

### Text
- A letter template whose satin stitches would run almost along the stroke (thick diagonal of the Times Bold M and N) is rejected; the letter is built from its own shape instead. Industry audit, 12 mm serif text: 82.5 → 93.4 points (thread layers 5.3 → 4.3, needle nests 10 → 7); average over 48 designs 97.6 → 97.8. Unchanged on the 1008 hand-digitised Ink/Stitch letters.

### Speed
- Hidden travel in fills with many islands (cross-stitch charts) prepares only the island it uses, recognises the same shape again by its contents, and checks straight connections without buffering the whole area: Ink/Stitch cross-stitch sample 100 s → 54 s, with identical stitches, jumps and trims.

### Fixed
- A sliver shape with practically no area (left over from some imports) no longer produces stitches up to 3 mm outside the shape; it is skipped. Found by the random shape test.

### Checked
- All 36 Ink/Stitch sample motifs, each imported in three more variants (25, 60 and 200 mm, without satin columns, colour optimisation, overlap): no crash. Three motifs contain nothing stitchable; Ink/Stitch reports the same.

## v0.5.2

Measured on all 36 Ink/Stitch sample motifs (before 12).

### SVG import
- **Ink/Stitch fill settings are taken over**: fill angle, row spacing (up to 3 mm, e.g. for colour blends made of sparse rows), underlay on/off and contour fill. Fills digitised in Ink/Stitch stay fills, and overlaps the digitiser planned are no longer knocked out.
- **Guided fill**: rows follow the direction of the guide line; the guide line itself is no longer stitched.
- **"Ignore object" command** from Ink/Stitch is respected; old files with numeric fill methods are read correctly.
- **Closed ripple shapes** become rings with the number of lines set in Ink/Stitch, instead of a dense fill (ripple lady: 26 900 → 14 500 stitches, Ink/Stitch 12 600).

### Speed
- Line art cleanup only compares neighbouring lines: the Ink/Stitch butterfly sample goes from 275 s to 8 s, with the same stitched area.
- Hidden travel inside fills: the shortest-path search stops early on routes that cannot stay short, and each shape is prepared once. Large fill motifs are 1.4–2.4 times faster (Ink/Stitch cat 29 s → 12 s, poppy 32 s → 23 s).
- Fix: hidden travel inside shapes that consist of several parts was always rejected.

## v0.5.1

### SVG import
- **Ink/Stitch ripple stitch between two rails** is now taken over: the lines between the rails are laid out as Ink/Stitch does (line count, spacing exponent, flip) and stitched in one go. The two Ink/Stitch sample motifs that were at 28 % (peacock, heart) now reach 88 % and 84 % of Ink/Stitch's stitched area, so all 11 sample motifs are at 84–100 %.

## v0.5.0

Engine work towards industry standard, measured on an audit bench of 47 designs and against 14
hand-digitised Ink/Stitch fonts (over 1000 letters).

### SVG import
- SVG import understands Ink/Stitch files: its stitch-plan preview, density plan, command symbols and ignored layers are no longer stitched; satin columns drawn as two rails become satin areas; manual stitches are kept stitch for stitch. On 11 Ink/Stitch sample motifs the stitched area now matches Ink/Stitch at 87–100 % for nine of them (before 20–87 %). Two stay at 28 %: their feathers are Ink/Stitch ripple effects built from open guide lines, which OpenStitch does not have yet.

### Line art and photo outlines
- **No line is stitched twice by accident.** Pieces that lie on an existing line are dropped, ends that stop just short of a line are joined flush, and junctions become real nodes.
- **Even line weight.** Doubled paths to avoid a jump are limited to 3 mm. Gaps between parts are either flush or at least 3 mm, long enough to cut.
- **Redwork** (as in Ink/Stitch and Hatch): every line exactly twice, start equals end, very few jumps. Available as a third stitch option for photo outlines; triple stitch stays the default.
- Short joins are only stitched directly when they run on the drawing.

### Stitch quality
- Lock stitches follow the stitch path, also in curves (no small zigzags at line ends).
- Fills never trim inside one connected shape; travel runs under later objects of the same colour.
- Wide satin and large fills get extra pull compensation; satin density follows the stabiliser profile.
- Letter templates from Ink/Stitch fonts; Ink/Stitch fonts installed on your computer can be used.
- Export without rounding drift (VP3 drifted by up to 0.25 mm).

### Checks
- **New warning when the design comes within 10 mm of the hoop.**
- The hoop check now centres the design like the machine does. Designs drawn away from 0/0 were wrongly reported as too big.
- **Registration test file** (`openstitch.analysis.registration`): a cross before and after squares and long jumps tells machine step loss apart from fabric distortion.

### Security
- Ink/Stitch fonts are only loaded from the known Ink/Stitch font folders.
- The live bridge drops connections that do not speak its JSON protocol.

### Licences
- Bundled letter templates now carry their licence text inside the app. The `dejavu_serif` template is correctly marked CC BY-SA 4.0. See `THIRD_PARTY_NOTICES.md`.

## v0.4.0

### Virtual stitch-out
- **Check design (`F7`) replaces the old Doctor.** You get a score out of 100, findings in plain language, a Show button that jumps to the spot and a Fix button where a one-click fix exists.
- **Fabric pull simulation.** A spring model shows how thread tension pulls the fabric in, with a preview you can exaggerate. Earlier objects move when later ones are stitched, so it can warn about gaps between a fill and its outline. Until you calibrate a fabric, this is an estimate.
- **Fixed rules and estimates are labelled.** Findings from the stitches are exact; only fabric pull is an estimate.
- **Calibration with real fabric.** Stitch a small test bar, measure it, enter the width. The simulation and pull compensation then use the measured value for that fabric.
- **Export check.** Every machine format is written, read back with an independent parser and compared stitch by stitch.
- **Command line:** `python -m openstitch.analysis design.dst --fabric jersey --formats`.

### Stitch quality fixes found by the simulator
- **Satin density now works.** Spacing above about 0.4 mm had no effect, and needle holes along satin edges were uneven.
- Split satin no longer exceeds the maximum stitch length (it could by 17 %).
- The density guard can no longer turn repeated lines into 13 mm stitches, and it keeps lock stitches at run ends.
- Degenerate column lines can no longer throw stitches far off the shape.
- Hidden travel along a shape's edge no longer cuts across holes at the ring's start corner.
- **VP3 files with an accented thread name (such as Grün) were corrupted** and could not be read back. Thread names are now written in plain characters in all formats.
- Damaged project files give a clear message instead of crashing plan building.

### New
- **Real fabric choice** (cotton, denim, cap, piqué, T-shirt, fleece, towel, leather, silk). It sets pull compensation and density, and tells you which stabilizer and needle to use.
- **Hidden stitches are skipped.** A fill no longer stitches under a later object that fully covers it, which saves stitches and avoids board-stiff spots. It keeps running 1 mm under the edge so no gaps open, and thin objects such as lettering keep their fill.
- **Send to machine.** Picks the right format for your machine, finds USB sticks, offers short names for older machines, lists the thread order, verifies the saved file and never overwrites silently.
- **Micro font tuned with a legibility measure.** `l` and `I` now differ, `A`, `e`, `4` have more open counters and `a` is easier to tell from `o`. From 3 mm every counter stays open; at 2.5 mm `e` and `4` are tight.
- Fixed: the text dialog refused heights under 4 mm, so 2.5 mm lettering could only be set afterwards. It now has a live preview and suggests the Micro font for small text.

### Easier to use
- **Start page** with four clear ways in, sample designs and recent files.
- **The window fits a laptop.** It needed 2212 px of width and now fits 1280 px.
- **Light theme** next to the dark one, and a redesigned layout with a shorter toolbar.
- **One Open dialog** for projects, embroidery files, SVG and images.
- **Autosave with crash recovery**, and a crash report instead of a silent exit.
- **Five more languages:** Italian, Portuguese, Dutch, Polish and Turkish. These are machine translations, so corrections from native speakers are very welcome.
- The app starts in your system language, otherwise English. The tour is translated.
- Help menu: keyboard shortcuts, report a problem, about.
- Your machine choice is remembered.

### Project
- Random shape tests, damaged file tests and a monkey test that clicks through the real window. Long versions run weekly.
- Linux download in releases. Every pull request now builds and self-tests the app on Windows, macOS (Apple Silicon and Intel) and Linux.
- The README explains how to open the unsigned app on a Mac.

## v0.3.0 (2026-10-28)

### New
- **OpenStitch Micro: an embroidery font for small lettering from 2.5 mm.** Single-stroke glyphs are stitched as a triple run below 5.5 mm and as narrow satin columns above, the way commercial small-text fonts work. Outline fonts converted from TrueType fill in below about 4.5 mm. It covers A–Z, a–z, 0–9, punctuation and German/French/Spanish accents. Pick it in the text dialog; it is listed first.
- **Real satin columns.** The satin tool (`S`) now stitches exactly perpendicular to the line you draw, with adjustable width, density, pull compensation and underlay. Short stitches on tight curves and corner handling are built in. Previously the line was thickened to a fixed 3.2 mm polygon and its centre line re-guessed from pixels.

### Stitch quality fixes
- **No more stray stitches across the design.** After a trim inside one colour, the next run was split from the *old* needle position, which sewed stitches of up to 50 mm straight across finished areas. This affected every export with more than one run per colour.
- **Far fewer trims.** Underlay, the travel to the top-fill entry point, and satin end caps are now joined with running stitches hidden under the later stitching. A single fill or satin object needs 1 trim instead of 3.
- **Clean fill edges.** The density guard removed tatami row-turn points as "micro-stitches", which made fill outlines ragged. Turn points are now always kept.
- **JEF (Janome) export now cuts threads.** pyembroidery drops trims in JEF files by default; they are now written as three zero-length jumps (the Janome convention).
- **Satin underlay types**, chosen automatically by column width like commercial software: centre walk (≤ 2 mm), edge walk (≤ 4.5 mm), edge walk + zigzag (wider). Each style can be picked per object.

### Editor
- Stitch plans are built in a **background thread**, so editing stays responsive on large designs.
- The simulator draws only new stitches each frame (about 7× faster), and the heatmap is cached.
- Undo/redo keeps object identity and selection, so undo no longer regenerates the whole design. Dragging a spin box counts as one undo step, and show/hide can be undone.
- The inspector no longer loses your input while you type.
- Node editing no longer jumps between nodes, drops parts of multi-part shapes, or moves text to the origin.
- Fit-to-hoop and Scale keep text rotation and size.
- Hoop and machine selection follow the loaded design. Auto-digitize uses the current hoop and can be cancelled.
- Unsaved-changes prompt on New/Open/Import/Drop/Close. Project saves are atomic, and save/export errors are reported.

- **Colour sort that respects stacking:** "Optimise colour order" only moves an object to an earlier block of the same colour when nothing it skips overlaps it.
- **Round-hoop checks use the real stitch radius.** Bounding-box corners overestimated round designs by up to 41 %.

### SVG import (rewritten)
- `transform` on elements and groups (matrix, translate, scale, rotate, skew).
- Full path syntax, including arcs (`A`), smooth curves (`S`/`T`) and compact number notation.
- Style inheritance, `fill="none"`, gradients (first stop colour), the full CSS colour-name list, `display:none`.
- `<use>`/`<symbol>`, ellipse, line, rounded rect and polyline. `<defs>`, `<clipPath>` and `<mask>` content is no longer stitched.
- evenodd and nonzero fill rules. Strokes become a bean run (< 1.2 mm) or a satin outline (wider).
- Optional real-world size from width/height/viewBox. Protection against `<use>` expansion bombs.

### Melco floppy images (FAT12)
- Adding a file is transactional: if it fails, the image is left unchanged.
- Long names get Windows-style `~1` short names with VFAT long-name entries.
- Zero-byte files work, and corrupt or cyclic FAT chains are detected.
- The floppy dialog asks before replacing a file with the same 8.3 name.

### Languages
- All dialogs, message boxes, inspector parameters, hoop and machine names, the Quality Doctor and the PDF production sheet are now translated (DE/EN/FR/ES).
- Numbers use each language's own thousands separator.

### Project
- CI tests on Python 3.10 and 3.12.
