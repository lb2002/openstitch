---
name: openstitch-embroidery
description: Use when the user wants to digitize a logo or image for machine embroidery, import an SVG or Ink/Stitch file, edit or check an embroidery design, or export DST, PES, EXP, JEF, VP3 or U01 files with the OpenStitch MCP tools.
---

# Embroidery with OpenStitch

The `openstitch` MCP server works on `.ostitch` project files on the user's computer. The first
start installs the engine into its own Python environment. That can take a few minutes. If a tool
call times out right after installing the plugin, wait and try again.

## Workflow for a logo

1. Create the project from the artwork:
   - Raster image (PNG, JPG): `openstitch_digitize_image` with the final width in mm, the number
     of thread colours and the fabric (for example `pique`, `woven`, `fleece`).
   - Vector file (SVG, also Ink/Stitch files): `openstitch_import_svg`. Ink/Stitch settings such
     as fill method, row spacing, satin spacing, underlay and stops are kept.
2. Look at it: `openstitch_render_preview` shows a 3D thread preview. `openstitch_inspect` lists
   the objects with their numbers, types and settings.
3. Check it: `openstitch_simulate` runs the virtual stitch-out (fabric pull, density, short
   stitches, jumps) and gives a score and findings.
4. Improve it: `openstitch_auto_optimize`, or change single objects with `openstitch_edit_object`
   (for example convert a fill to satin, change density, angle or underlay). Aim for a score of
   at least 95 with no serious findings.
5. Export: `openstitch_export` to the format of the user's machine, with `verify=true`. Melco
   machines read EXP, Brother PES, Tajima DST, Janome JEF, Pfaff and Husqvarna VP3, Barudan U01.

## Good practice

- Ask for the real size in mm before digitizing. Text smaller than about 5 mm high does not stitch
  cleanly as satin.
- Name the fabric: stretchy fabrics (jersey, fleece) need more underlay and pull compensation.
- For appliqué, set "machine stops afterwards" on the placement line and on the tack-down
  (`stop_after`), so the machine pauses to place and trim the fabric.
- Do not invent thread brands or machine settings. Ask the user.
