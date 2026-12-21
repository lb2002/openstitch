# OpenStitch Studio — AI Agent Interface (CLI + MCP Server + Live GUI Bridge)

OpenStitch Studio can be driven directly by AI agents (**Claude Code**, **Claude Desktop**, **Antigravity**, **Cursor**) or shell scripts using a **3-layer architecture**:

1. **Unified Headless CLI (`python -m openstitch.cli`)** — deterministic JSON-in / JSON-out commands for digitizing, editing, simulating, optimizing, rendering previews, and exporting verified embroidery files.
2. **Zero-Dependency MCP Server (`python -m openstitch.mcp_server`)** — standard MCP JSON-RPC 2.0 over `stdio`, returning compact JSON diagnostics plus rendered 3D stitch-out PNG images so multimodal AI agents can *see* the stitch-out and iterate like a master digitizer.
3. **Optional Live GUI Bridge (`python -m openstitch --bridge`)** — localhost-only (`127.0.0.1:47621`) Qt-native JSON-RPC bridge so an AI agent can edit your open Studio canvas in real time while you watch and hand-tweak alongside it.

---

## 1. Quick CLI Workflow (Logo → Verified DST / PES / EXP)

```bash
# 1. Auto-digitize a PNG/JPG logo (anti-alias halo removal + smooth curves + auto-optimize)
python -m openstitch.cli digitize logo.png -o logo.ostitch --width 90 --colors 4 --fabric pique --catalog "Madeira Polyneon 40"

# Or import a vector SVG logo (wide strokes -> mitered Satin ColumnObjects!)
python -m openstitch.cli import-svg logo.svg -o logo.ostitch --width 90 --fabric woven

# 2. Inspect objects, bounds, colors, and parameters
python -m openstitch.cli inspect logo.ostitch

# 3. Render realistic 3D thread preview with hoop & warning markers
python -m openstitch.cli render logo.ostitch -o preview.png

# 4. Surgically refine individual objects (e.g. switch #2 from Tatami Fill to Satin, tweak density/angle)
python -m openstitch.cli edit logo.ostitch "#2" --convert satin --param spacing=0.38 --param pull_comp=0.25

# 5. Run virtual stitch-out physics simulation + closed-loop auto-optimizer
python -m openstitch.cli optimize logo.ostitch
python -m openstitch.cli simulate logo.ostitch --formats

# 6. Export verified machine file + production worksheet PDF
python -m openstitch.cli export logo.ostitch -o logo.dst --pdf logo_sheet.pdf
```

---

## 2. Connect to Claude Code / Claude Desktop / Antigravity (MCP)

Add this MCP server entry (no extra packages needed beyond OpenStitch's `.venv`):

```json
{
  "mcpServers": {
    "openstitch": {
      "command": "C:\\Users\\linus\\.gemini\\antigravity\\scratch\\openstitch\\.venv\\Scripts\\python.exe",
      "args": ["-m", "openstitch.mcp_server"]
    }
  }
}
```

Or register directly in **Claude Code** via CLI:

```bash
claude mcp add openstitch -- C:\Users\linus\.gemini\antigravity\scratch\openstitch\.venv\Scripts\python.exe -m openstitch.mcp_server
```

### Live GUI Canvas Control (Watch the AI Digitize Live)

Start OpenStitch Studio with the localhost-only bridge enabled:

```bash
python -m openstitch --bridge
```

Then any MCP client can call `openstitch_live_bridge` (e.g. `method: "digitize_image"`, `"edit_object"`, `"auto_optimize"`, `"render_preview"`, `"export"`) to edit the live window directly with full Undo/Redo support!
