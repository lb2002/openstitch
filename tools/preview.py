"""Schnelle Stich-Vorschau eines Designs als PNG (für Tests und Berichte).

    python tools/preview.py <projekt.ostitch|corpus-name> out.png [px_per_mm]
"""
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))


def save_preview(plan, path, px=10.0, realistic=True):
    from PySide6.QtGui import QGuiApplication
    app = QGuiApplication.instance() or QGuiApplication(sys.argv)  # noqa: F841
    from openstitch.render import render_image
    img = render_image(plan, px_per_mm=px, realistic=realistic)
    img.save(path)
    return path


def main():
    src, out = sys.argv[1], sys.argv[2]
    px = float(sys.argv[3]) if len(sys.argv) > 3 else 10.0
    if src.endswith(".ostitch"):
        from openstitch.io.project import load_project
        d = load_project(src)
    else:
        from openstitch.analysis import corpus
        d = corpus.build(src)
    save_preview(d.build_plan(), out, px)
    print(out)


if __name__ == "__main__":
    main()
