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

**Easiest: install the plugin** (Claude Code or the ChatGPT desktop app). It sets up its own Python environment on the first start:

```bash
claude plugin marketplace add lb2002/openstitch && claude plugin install openstitch@openstitch
codex plugin marketplace add lb2002/openstitch && codex plugin add openstitch@openstitch
```

Plugin files: `.claude-plugin/` (Claude Code), `.codex-plugin/` and `.agents/plugins/marketplace.json` (ChatGPT / Codex), `plugin/launch_mcp.py` (starter, standard library only), `skills/openstitch-embroidery/` (workflow guide for the assistant). To use an existing checkout instead of the plugin's own environment, set `OPENSTITCH_PYTHON` to its Python (for example `.venv/Scripts/python.exe`).

**Manual setup:**

Add this MCP server entry (no extra packages needed beyond OpenStitch's `.venv`):

```json
{
  "mcpServers": {
    "openstitch": {
      "command": "C:\\path\\to\\openstitch\\.venv\\Scripts\\python.exe",
      "args": ["-m", "openstitch.mcp_server"]
    }
  }
}
```

Or register directly in **Claude Code** via CLI:

```bash
claude mcp add openstitch -- C:\path\to\openstitch\.venv\Scripts\python.exe -m openstitch.mcp_server
```

### Live GUI Canvas Control (Watch the AI Digitize Live)

Start OpenStitch Studio with the localhost-only bridge enabled:

```bash
python -m openstitch --bridge
```

Then any MCP client can call `openstitch_live_bridge` (e.g. `method: "digitize_image"`, `"edit_object"`, `"auto_optimize"`, `"render_preview"`, `"export"`) to edit the live window directly with full Undo/Redo support!
