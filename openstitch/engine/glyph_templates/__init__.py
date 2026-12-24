"""Buchstaben-Vorlagen (Aufbau handdigitalisierter Stickschriften), siehe engine/glyph_template.py.

Als Python-Module statt JSON, damit sie in jedem Paket (pip, PyInstaller-.exe) sicher dabei sind."""
from . import caesarus_sc, dejavu_serif, violin_serif

TEMPLATES = {"caesarus_sc": caesarus_sc.DATA, "dejavu_serif": dejavu_serif.DATA, "violin_serif": violin_serif.DATA}
