"""Start the OpenStitch MCP server from a plugin install (Claude Code, ChatGPT desktop app).

Uses only the standard library, so any Python 3.10+ can run it. On the first start it creates
its own virtual environment and installs OpenStitch and its dependencies into it, from the
plugin folder this file sits in. The installation runs as its own process; meanwhile a small
stand-in server answers at once with one tool that reports the progress, so the host does not
time out. Once it is done, reconnect the server. Later starts reuse the environment. After a
plugin update (new version) it installs again.

All progress messages go to stderr: stdout belongs to the MCP protocol.

Environment variables:
    OPENSTITCH_PYTHON       Use this Python (it must already have OpenStitch installed),
                            for example the .venv of a source checkout. Nothing is installed.
    OPENSTITCH_PLUGIN_DATA  Where the virtual environment is kept. Default: the plugin data
                            folder that the host passes in, or ~/.openstitch/plugin-env.

    python launch_mcp.py --install   only installs (or updates) the environment, then exits.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import time
import venv

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # plugin root = repository root
MIN_PY = (3, 10)


def log(msg: str) -> None:
    print(f"[openstitch-plugin] {msg}", file=sys.stderr, flush=True)


def plugin_version() -> str:
    try:
        with open(os.path.join(ROOT, "openstitch", "__init__.py"), encoding="utf-8") as fh:
            m = re.search(r'__version__\s*=\s*"([^"]+)"', fh.read())
        return m.group(1) if m else "0"
    except OSError:
        return "0"


def data_dir() -> str:
    d = os.environ.get("OPENSTITCH_PLUGIN_DATA", "").strip()
    if not d or "${" in d:  # Platzhalter, den der Host nicht ersetzt hat
        d = os.path.join(os.path.expanduser("~"), ".openstitch", "plugin-env")
    return os.path.abspath(d)


def venv_python(env_dir: str) -> str:
    if os.name == "nt":
        return os.path.join(env_dir, "Scripts", "python.exe")
    return os.path.join(env_dir, "bin", "python")


def _paths() -> tuple[str, str, str, str]:
    env_dir = os.path.join(data_dir(), "venv")
    stamp = os.path.join(env_dir, "openstitch-plugin-version.txt")
    logf = os.path.join(data_dir(), "install.log")
    lock = os.path.join(data_dir(), "install.lock")
    return env_dir, stamp, logf, lock


def _wanted() -> str:
    return plugin_version() + "|" + ROOT


def env_ready() -> str | None:
    """Python of the ready environment, or None if it still has to be installed."""
    env_dir, stamp, _logf, _lock = _paths()
    py = venv_python(env_dir)
    try:
        with open(stamp, encoding="utf-8") as fh:
            if fh.read().strip() == _wanted() and os.path.exists(py):
                return py
    except OSError:
        pass
    return None


def install_env() -> int:
    """Creates the environment and installs OpenStitch into it (blocking)."""
    env_dir, stamp, _logf, _lock = _paths()
    py = venv_python(env_dir)
    if not os.path.exists(py):
        log(f"Lege die Python-Umgebung an ({env_dir}) ...")
        os.makedirs(os.path.dirname(env_dir), exist_ok=True)
        venv.EnvBuilder(with_pip=True, clear=False).create(env_dir)
    log("Installiere OpenStitch und seine Bibliotheken (beim ersten Mal einige Minuten) ...")
    # -I und cwd im eigenen Datenordner: Module aus dem Arbeitsordner des Hosts werden nie geladen
    cmd = [py, "-I", "-m", "pip", "install", "--disable-pip-version-check", "--upgrade", ROOT]
    # pip schreibt nach stdout: umleiten, damit ein MCP-Kanal sauber bliebe
    r = subprocess.run(cmd, stdout=sys.stderr, stderr=sys.stderr, stdin=subprocess.DEVNULL, cwd=data_dir())
    if r.returncode != 0:
        log(f"Installation fehlgeschlagen (pip exit {r.returncode}).")
        return r.returncode
    with open(stamp, "w", encoding="utf-8") as fh:
        fh.write(_wanted())
    log("Installation fertig.")
    return 0


def _install_running() -> bool:
    _env, _stamp, _logf, lock = _paths()
    try:
        age = time.time() - os.path.getmtime(lock)
    except OSError:
        return False
    return age < 3600  # eine hängengebliebene Sperre gilt nach einer Stunde als abgelaufen


def start_background_install() -> None:
    """Starts the installation as its own process, so it keeps running if the host gives up waiting."""
    if _install_running():
        return
    _env, _stamp, logf, lock = _paths()
    os.makedirs(data_dir(), exist_ok=True)
    with open(lock, "w", encoding="utf-8") as fh:
        fh.write(str(os.getpid()))
    out = open(logf, "w", encoding="utf-8")
    kw: dict = {"stdin": subprocess.DEVNULL, "stdout": out, "stderr": out, "cwd": data_dir()}
    if os.name == "nt":
        kw["creationflags"] = 0x00000008 | 0x00000200 | 0x08000000  # DETACHED, NEW_GROUP, NO_WINDOW
    else:
        kw["start_new_session"] = True
    subprocess.Popen([sys.executable, "-I", os.path.abspath(__file__), "--install", "--unlock"], **kw)


def _setup_status_text() -> str:
    if env_ready():
        return ("OpenStitch ist fertig installiert. Bitte den MCP-Server 'openstitch' neu verbinden "
                "(Claude Code: /mcp, ChatGPT: App neu starten), dann stehen alle Stick-Werkzeuge bereit.")
    _env, _stamp, logf, _lock = _paths()
    tail = ""
    try:
        with open(logf, encoding="utf-8", errors="replace") as fh:
            tail = "".join(fh.readlines()[-3:]).strip()
    except OSError:
        pass
    if _install_running():
        return ("OpenStitch wird gerade zum ersten Mal installiert (Python-Bibliotheken, einige Minuten). "
                "Danach den MCP-Server neu verbinden. Letzte Zeilen:\n" + tail)
    return ("Die Installation von OpenStitch ist nicht fertig geworden. Protokoll: " + logf + "\n" + tail +
            "\nVon Hand: python3 plugin/launch_mcp.py --install im Plugin-Ordner.")


def serve_setup_stub() -> int:
    """Minimal MCP server while the installation runs: one tool that reports the progress."""
    import json
    tool = {"name": "openstitch_setup_status",
            "description": "OpenStitch is being installed on first use. Reports the progress and what to do next.",
            "inputSchema": {"type": "object", "properties": {}}}
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        if not isinstance(msg, dict) or "id" not in msg:
            continue  # Benachrichtigung
        method = msg.get("method")
        if method == "initialize":
            pv = (msg.get("params") or {}).get("protocolVersion") or "2024-11-05"
            res = {"protocolVersion": pv, "capabilities": {"tools": {}},
                   "serverInfo": {"name": "openstitch-setup", "version": plugin_version()}}
        elif method == "tools/list":
            res = {"tools": [tool]}
        elif method == "tools/call":
            res = {"content": [{"type": "text", "text": _setup_status_text()}]}
        elif method == "ping":
            res = {}
        else:
            out = {"jsonrpc": "2.0", "id": msg["id"], "error": {"code": -32601, "message": "Method not found"}}
            sys.stdout.write(json.dumps(out) + "\n")
            sys.stdout.flush()
            continue
        sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": res}) + "\n")
        sys.stdout.flush()
    return 0


def main() -> int:
    if sys.version_info < MIN_PY:
        log(f"OpenStitch braucht Python {MIN_PY[0]}.{MIN_PY[1]} oder neuer, gefunden: {sys.version.split()[0]}.")
        return 1
    args = sys.argv[1:]
    if "--install" in args:
        try:
            return 0 if env_ready() else install_env()
        finally:
            if "--unlock" in args:
                try:
                    os.remove(_paths()[3])
                except OSError:
                    pass
    py = os.environ.get("OPENSTITCH_PYTHON", "").strip()
    own_python = bool(py) and "${" not in py
    if own_python:
        if not os.path.exists(py):
            log(f"OPENSTITCH_PYTHON zeigt auf {py}, das gibt es nicht.")
            return 1
    else:
        py = env_ready()
        if py is None:
            start_background_install()
            return serve_setup_stub()
    env = dict(os.environ)
    env.setdefault("QT_QPA_PLATFORM", "offscreen")  # Vorschaubilder ohne Fenster rendern
    # Kindprozess erbt stdin/stdout: er spricht das MCP-Protokoll direkt mit dem Host.
    # -I: der Arbeitsordner des Hosts (das Projekt des Nutzers) kommt nicht auf sys.path, ein dort
    # liegendes openstitch/ oder json.py wird also nie geladen. -I übergeht PYTHONIOENCODING, daher -X utf8.
    # Der Arbeitsordner bleibt, damit relative Pfade in Werkzeug-Aufrufen weiter stimmen.
    cmd = [py, "-I", "-X", "utf8", "-m", "openstitch.mcp_server"]
    if own_python:
        # Eigene Python (z. B. die .venv eines Quellordners, oft ohne installiertes Paket): den
        # Plugin-Ordner ausdrücklich als Quelle anhängen, nicht den Arbeitsordner.
        cmd = [py, "-I", "-X", "utf8", "-c",
               "import sys; sys.path.append(sys.argv[1]); sys.argv[1:] = []; "
               "from openstitch.mcp_server import main; main()", ROOT]
    return subprocess.call(cmd, env=env)


if __name__ == "__main__":
    sys.exit(main())
