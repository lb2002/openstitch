"""Lokale Buchstaben-Vorlagen aus eigenen Melco-DesignShop-Alphabeten (.ofa).

Die .ofa-Dateien sind lizenziert und werden NICHT mitgeliefert: dieses Modul liest sie nur, wenn sie
lokal vorhanden sind (Ordner data/linus_usb im Projekt oder Umgebungsvariable OPENSTITCH_MELCO_DIR).
Name einer Vorlage: "melco:<schrift>", z. B. "melco:flare_serif" (Dateiname klein, Leerzeichen → _).

Format: RIFF "OFA9", je Zeichen ein Chunk "CH" + Unicode-Codepunkt (u16), darin nach 20 Byte
zlib-gepacktes DesignShop-XML. Säulen = Column1/Column2 mit FirstPointList/SecondPointList
(PostScript-artig: "x y m", "x y L", "x1 y1 x2 y2 x3 y3 c|C"), Column2 zusätzlich DirectionPoints
(Seg/Frac je Schiene) = Stichrichtung. Walk-Objekte (Unterlage/Wege) werden ignoriert – die Engine
macht ihre eigene Unterlage."""
from __future__ import annotations

import functools
import math
import os
import re
import struct
import zlib
from pathlib import Path
from xml.etree import ElementTree as ET


def _dirs() -> list[Path]:
    out = []
    env = os.environ.get("OPENSTITCH_MELCO_DIR")
    if env:
        out.append(Path(env))
    out.append(Path(__file__).resolve().parents[2] / "data" / "linus_usb")
    return [d for d in out if d.is_dir()]


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")


@functools.cache
def available() -> dict[str, Path]:
    """slug → Pfad aller lokal gefundenen .ofa-Alphabete."""
    found = {}
    for d in _dirs():
        for p in sorted(d.rglob("*")):
            if p.suffix.lower() == ".ofa":
                found.setdefault(_slug(p.stem), p)
    return found


def _bez(p0, p1, p2, p3, n=8):
    return [((1 - t) ** 3 * p0[0] + 3 * (1 - t) ** 2 * t * p1[0] + 3 * (1 - t) * t * t * p2[0] + t ** 3 * p3[0],
             (1 - t) ** 3 * p0[1] + 3 * (1 - t) ** 2 * t * p1[1] + 3 * (1 - t) * t * t * p2[1] + t ** 3 * p3[1])
            for t in (k / n for k in range(1, n + 1))]


def _path(text: str):
    """→ (Punkte, Segmente) – Segmente = Punktlisten je Zeichenbefehl (für Seg/Frac)."""
    pts, segs, buf = [], [], []

    def flush(op):
        nonlocal buf
        P = [(buf[i], -buf[i + 1]) for i in range(0, len(buf) - 1, 2)]   # y nach unten wie die Vorlagen
        buf = []
        if not P:
            return
        if not pts:
            pts.append(P[0])
            P = P[1:]
            if not P:
                return
        if op in ("c", "C") and len(P) == 3:
            seg = _bez(pts[-1], *P)
        else:
            seg = P
        segs.append([pts[-1]] + seg)
        pts.extend(seg)

    for t in (text or "").split():
        try:
            buf.append(float(t))
        except ValueError:
            if t == "m" and pts:
                break       # zweiter Teilpfad: nicht unterstützt
            flush(t)
    flush("L")
    return pts, segs


def _at(segs, k: int, frac: float):
    if not segs:
        return None
    seg = segs[max(0, min(len(segs) - 1, k))]
    lens = [math.dist(a, b) for a, b in zip(seg, seg[1:])]
    tot = sum(lens)
    t = frac * tot
    for (a, b), l in zip(zip(seg, seg[1:]), lens):
        if t <= l or l == lens[-1]:
            u = 0 if l < 1e-9 else min(1.0, t / l)
            return (a[0] + (b[0] - a[0]) * u, a[1] + (b[1] - a[1]) * u)
        t -= l
    return seg[-1]


def _rung(a, b, ext=0.25):
    dx, dy = b[0] - a[0], b[1] - a[1]
    return [[a[0] - dx * ext, a[1] - dy * ext], [b[0] + dx * ext, b[1] + dy * ext]]


def _chunks(data: bytes):
    out = []

    def walk(o, end):
        while o + 8 <= end:
            cid = data[o:o + 4]
            sz = struct.unpack_from("<I", data, o + 4)[0]
            if cid in (b"RIFF", b"LIST"):
                walk(o + 12, o + 8 + sz)
            else:
                out.append((cid, data[o + 8:o + 8 + sz]))
            o += 8 + sz + (sz & 1)
    walk(12, len(data))
    return out


def _letter_columns(xml: str) -> list[dict]:
    root = ET.fromstring(xml)
    ol = root.find(".//ObjectList")
    cols = []
    if ol is None:
        return cols
    for ob in ol:
        if ob.tag not in ("Column1", "Column2"):
            continue
        r0, s0 = _path(ob.findtext("FirstPointList"))
        r1, s1 = _path(ob.findtext("SecondPointList"))
        if len(r0) < 2 or len(r1) < 2:
            continue
        rungs = []
        if ob.tag == "Column1" and len(s0) == len(s1):
            # Column1: Schienen-Knoten gehören paarweise zusammen
            for a, b in zip(s0[:-1], s1[:-1]):
                rungs.append(_rung(a[-1], b[-1]))
        for dp in ob.findall(".//DirectionPoint"):
            try:
                a = _at(s0 if dp.findtext("OutlineIndex1", "0") == "0" else s1,
                        int(dp.findtext("Seg1")), float(dp.findtext("Frac1")))
                b = _at(s1 if dp.findtext("OutlineIndex2", "1") == "1" else s0,
                        int(dp.findtext("Seg2")), float(dp.findtext("Frac2")))
            except (TypeError, ValueError):
                continue
            if a and b:
                rungs.append(_rung(a, b))
        cols.append({"r0": [list(p) for p in r0], "r1": [list(p) for p in r1], "rungs": rungs})
    return cols


@functools.cache
def melco_glyphs(name: str) -> dict:
    """Vorlage "melco:<slug>" → {Zeichen: [Säulen]} im Format von engine/glyph_templates."""
    slug = name.split(":", 1)[1] if name.startswith("melco:") else name
    path = available().get(slug)
    if path is None:
        raise KeyError(name)
    glyphs = {}
    for cid, body in _chunks(path.read_bytes()):
        if not cid.startswith(b"CH") or b"LTR1" not in body[:16]:
            continue
        ch = chr(struct.unpack_from("<H", cid, 2)[0])
        if ch in glyphs:
            continue
        z = body.find(b"x\x9c")
        try:
            cols = _letter_columns(zlib.decompress(body[z:]).decode("latin-1"))
        except (zlib.error, ET.ParseError, ValueError):
            continue
        if cols:
            glyphs[ch] = cols
    return glyphs
