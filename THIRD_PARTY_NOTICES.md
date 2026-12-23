# Third-party notices

OpenStitch Studio itself is licensed under the GNU AGPL-3.0-or-later (see `LICENSE`).
The following bundled data comes from other projects and keeps its own license.

## Letter templates (shipped with the app)

`openstitch/engine/glyph_templates/` holds the column structure (rails and rungs) of three
hand-digitised embroidery fonts from the Ink/Stitch project
([inkstitch/embroidery-fonts](https://github.com/inkstitch/embroidery-fonts)). Each module also
carries its full license text as `LICENSE_TEXT`, so the license ships inside the binaries too.

| Template | Source font | License | License file |
|---|---|---|---|
| `caesarus_sc` | Ink/Stitch `caesarus_SC_FI` | SIL Open Font License 1.1 | `LICENSE-caesarus_sc.txt` |
| `dejavu_serif` | Ink/Stitch `dejavufont` (adapted by @Augusa), based on DejaVu Serif | CC BY-SA 4.0 (Ink/Stitch adaptation); DejaVu / Bitstream Vera font license for the underlying font | `LICENSE-dejavu_serif.txt` |
| `violin_serif` | Ink/Stitch `violin_serif` | SIL Open Font License 1.1 | `LICENSE-violin_serif.txt` |

The `dejavu_serif` template data is a derivative of a CC BY-SA 4.0 work and is shared under
CC BY-SA 4.0 as well.

## Reference data for tests (not shipped in the app)

`tools/profi_testset/ref/` contains measurements of 14 Ink/Stitch fonts, used only to compare the
engine against hand-digitised work. Licenses are in `tools/profi_testset/lizenzen/`: mostly
SIL OFL 1.1, `emilio_20_simple` and `geneva_simple` CC BY-SA, `excalibur_KOR` public domain.

## Ink/Stitch fonts installed on your computer

If Ink/Stitch is installed, OpenStitch can read its fonts from the Ink/Stitch font folders on your
machine. Those fonts are not part of OpenStitch; their licenses are in each font folder.

## Not included

Commercial alphabets or design files (for example Melco DesignShop `.ofa` alphabets) are never
bundled. `openstitch/engine/melco_local.py` only reads such files if you have them locally.
