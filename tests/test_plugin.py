"""Plugin packaging for Claude Code and the ChatGPT desktop app / Codex."""
import json
import os
import subprocess
import sys
import time

from openstitch import __version__

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
        return json.load(fh)


def test_plugin_manifests_match_the_package_version():
    claude = _load(".claude-plugin/plugin.json")
    codex = _load(".codex-plugin/plugin.json")
    assert claude["name"] == codex["name"] == "openstitch"
    assert claude["version"] == codex["version"] == __version__
    assert claude["mcpServers"]["openstitch"]["args"] == ["${CLAUDE_PLUGIN_ROOT}/plugin/launch_mcp.py"]
    servers = _load(codex["mcpServers"][2:])
    assert servers["mcpServers"]["openstitch"]["args"] == ["./plugin/launch_mcp.py"]
    market = _load(".claude-plugin/marketplace.json")
    assert market["plugins"][0]["source"] == "./"
    agents = _load(".agents/plugins/marketplace.json")
    entry = agents["plugins"][0]
    assert entry["source"] == {"source": "local", "path": "./"}
    assert {"installation", "authentication"} <= set(entry["policy"]) and entry["category"]
    assert os.path.exists(os.path.join(ROOT, "skills", "openstitch-embroidery", "SKILL.md"))


def test_launcher_answers_at_once_while_the_install_runs(tmp_path):
    # Eine frische Sperre heisst "Installation läuft": der Starter startet keine neue und
    # antwortet mit dem Platzhalter-Server.
    (tmp_path / "install.lock").write_text("1", encoding="utf-8")
    env = dict(os.environ, OPENSTITCH_PLUGIN_DATA=str(tmp_path))
    env.pop("OPENSTITCH_PYTHON", None)
    msgs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize",
         "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "openstitch_setup_status", "arguments": {}}},
        {"jsonrpc": "2.0", "id": 4, "method": "resources/list"},
    ]
    t0 = time.time()
    r = subprocess.run([sys.executable, os.path.join(ROOT, "plugin", "launch_mcp.py")],
                       input="".join(json.dumps(m) + "\n" for m in msgs), capture_output=True,
                       text=True, encoding="utf-8", env=env, timeout=60)
    assert time.time() - t0 < 30
    out = [json.loads(line) for line in r.stdout.splitlines() if line.strip()]
    assert [o["id"] for o in out] == [1, 2, 3, 4]
    assert out[0]["result"]["protocolVersion"] == "2025-06-18"
    assert [t["name"] for t in out[1]["result"]["tools"]] == ["openstitch_setup_status"]
    assert "installiert" in out[2]["result"]["content"][0]["text"]
    assert out[3]["error"]["code"] == -32601
    assert not (tmp_path / "venv").exists()  # keine zweite Installation gestartet


def test_launcher_never_loads_modules_from_the_hosts_working_folder(tmp_path):
    # Der Host startet den Server im Projektordner des Nutzers. Ein dort liegendes openstitch/
    # darf nicht statt des echten Pakets geladen werden.
    fake = tmp_path / "openstitch"
    fake.mkdir()
    (fake / "__init__.py").write_text("raise SystemExit('fremdes Modul geladen')\n", encoding="utf-8")
    (tmp_path / "json.py").write_text("raise SystemExit('fremdes json geladen')\n", encoding="utf-8")
    env = dict(os.environ, OPENSTITCH_PYTHON=sys.executable, QT_QPA_PLATFORM="offscreen")
    init = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}}
    r = subprocess.run([sys.executable, os.path.join(ROOT, "plugin", "launch_mcp.py")],
                       input=json.dumps(init) + "\n", capture_output=True, text=True, encoding="utf-8",
                       env=env, cwd=str(tmp_path), timeout=120)
    out = [json.loads(line) for line in r.stdout.splitlines() if line.strip()]
    assert out and out[0]["result"]["serverInfo"]["version"] == __version__, r.stderr[-500:]
