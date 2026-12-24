"""Geschlossener Optimierungs-Loop: Virtueller Probestick → gezielte Korrekturen → Verifikation.

Nutzt `simulate_stitchout()`, um typische Stickprobleme automatisch zu beheben, ohne
die visuelle Absicht des Designs zu zerstören (z. B. Überdichte, zu lange Satinstiche,
Passer-Lücken durch Stoffzug, Rahmenüberschreitung, unleserliche Kleinschrift, unnötige Farbwechsel).
"""
from __future__ import annotations

import copy
from dataclasses import dataclass, field

from ..core.design import ColumnObject, Design, FillObject, SatinObject, optimize_object_order
from ..core.fabric import fabric_by_id
from ..fonts_micro import MICRO_SPEC
from .report import Report, simulate_stitchout


@dataclass
class OptimizationResult:
    before_score: int
    after_score: int
    passes: int
    changes: list[str] = field(default_factory=list)
    before_report: Report | None = None
    after_report: Report | None = None


def _fit_inside_hoop(design: Design) -> str | None:
    """Zentriert das Design und skaliert es nur dann herunter, wenn es über den Rahmen hinausragt."""
    b = design.bounds()
    if b == (0, 0, 0, 0):
        return None
    x0, y0, x1, y1 = b
    w, h = x1 - x0, y1 - y0
    if w <= 1e-6 or h <= 1e-6:
        return None
    hoop = design.hoop
    safe_w = max(10.0, hoop.width - 2.0 * hoop.margin_mm - 2.0)
    safe_h = max(10.0, hoop.height - 2.0 * hoop.margin_mm - 2.0)

    # Erst zentrieren
    cx, cy = (x0 + x1) * 0.5, (y0 + y1) * 0.5
    scale = 1.0
    if hoop.round:
        rad = max(5.0, hoop.width * 0.5 - hoop.margin_mm - 1.0)
        # Eckradius der Bounding-Box konservativ prüfen
        corner_r = ((w * 0.5) ** 2 + (h * 0.5) ** 2) ** 0.5
        if corner_r > rad:
            scale = rad / corner_r
    else:
        scale = min(1.0, safe_w / w, safe_h / h)

    if abs(cx) < 0.2 and abs(cy) < 0.2 and scale >= 0.999:
        return None

    from ..text import TextObject
    for o in design.objects:
        a, bb, d, e, tx, ty = o.transform
        nx, ny = (tx - cx) * scale, (ty - cy) * scale
        if isinstance(o, TextObject):
            o.height *= scale
            o.letter_spacing *= scale
            o.arc_radius *= scale
            o.transform = (a, bb, d, e, nx, ny)
        else:
            o.transform = (a * scale, bb * scale, d * scale, e * scale, nx, ny)
    design.invalidate()
    if scale < 0.999:
        return f"Centered and scaled design by {scale * 100:.1f}% to fit inside hoop '{hoop.name}'"
    return f"Centered design inside hoop '{hoop.name}'"


def auto_optimize_design(
    design: Design,
    *,
    max_passes: int = 4,
    fit_to_hoop: bool = True,
    auto_micro_text: bool = True,
    optimize_order: bool = True,
    needles: int | None = None,
) -> OptimizationResult:
    """Optimiert ein Design iterativ anhand des virtuellen Probesticks.

    Verändert `design` direkt, aber übernimmt jeden Schritt nur, wenn er das Ergebnis
    nicht verschlechtert (Score >= bisheriger Bestwert oder Fehlerzahl sinkt)."""
    fabric = fabric_by_id(design.fabric)
    before_plan = design.build_plan()
    before_rep = simulate_stitchout(design, before_plan, fabric, needles=needles)
    best_rep = before_rep
    changes: list[str] = []

    if optimize_order and len(design.objects) > 1:
        reordered = optimize_object_order(design.objects)
        if [o.id for o in reordered] != [o.id for o in design.objects]:
            old_objs = list(design.objects)
            design.objects = reordered
            design.invalidate()
            cand_rep = simulate_stitchout(design, design.build_plan(), fabric, needles=needles)
            if cand_rep.score >= best_rep.score or (cand_rep.ok and not best_rep.ok):
                old_c = best_rep.metrics.get("colors", 0)
                new_c = cand_rep.metrics.get("colors", 0)
                old_t = best_rep.metrics.get("trims", 0)
                new_t = cand_rep.metrics.get("trims", 0)
                changes.append(f"Optimized stitch order (color blocks {old_c}->{new_c}, trims {old_t}->{new_t})")
                best_rep = cand_rep
            else:
                design.objects = old_objs
                design.invalidate()

    passes_run = 0
    for p_idx in range(max_passes):
        codes = {f.code for f in best_rep.findings}
        if best_rep.score >= 98 and best_rep.ok:
            break
        passes_run = p_idx + 1
        snap_objs = copy.deepcopy(design.objects)
        pass_changes: list[str] = []

        if "outside_hoop" in codes and fit_to_hoop:
            msg = _fit_inside_hoop(design)
            if msg:
                pass_changes.append(msg)

        if "small_text" in codes and auto_micro_text:
            from ..text import TextObject
            switched = 0
            for o in design.objects:
                if isinstance(o, TextObject) and o.visible and o.height < 4.5 and not o.is_micro:
                    o.font = MICRO_SPEC
                    switched += 1
            if switched:
                pass_changes.append(f"Switched {switched} small text object(s) (<4.5 mm) to OpenStitch Micro font")

        if "long_float" in codes or "over_max_stitch" in codes:
            clamped = 0
            for o in design.objects:
                if isinstance(o, SatinObject) and o.max_stitch > 6.8:
                    o.max_stitch = 6.5
                    clamped += 1
                elif isinstance(o, FillObject) and o.stitch_len > 4.5:
                    o.stitch_len = 4.0
                    clamped += 1
            if clamped:
                pass_changes.append(f"Enabled split-satin / tightened max stitch length on {clamped} object(s)")

        if "too_dense" in codes or "needle_pileup" in codes:
            relaxed = 0
            knockouts = 0
            for o in design.objects:
                if isinstance(o, FillObject):
                    if not o.knockout:
                        o.knockout = True
                        knockouts += 1
                    if o.spacing < 0.56:
                        o.spacing = round(min(0.56, o.spacing + 0.04), 3)
                        relaxed += 1
                elif isinstance(o, (SatinObject, ColumnObject)) and o.spacing < 0.52:
                    o.spacing = round(min(0.52, o.spacing + 0.03), 3)
                    relaxed += 1
            if knockouts:
                pass_changes.append(f"Enabled hidden-stitch knockout on {knockouts} fill(s)")
            if relaxed:
                pass_changes.append(f"Relaxed stitch spacing (+0.03-0.04 mm) on {relaxed} dense object(s)")

        if "registration_gap" in codes or "puckering" in codes:
            tuned = 0
            for o in design.objects:
                if isinstance(o, FillObject):
                    if o.pull_comp < 0.50:
                        o.pull_comp = round(min(0.50, o.pull_comp + 0.05), 3)
                        tuned += 1
                    if not o.underlay and fabric.id != "leather":
                        o.underlay = True
                        tuned += 1
                elif isinstance(o, (SatinObject, ColumnObject)) and o.pull_comp < 0.45:
                    o.pull_comp = round(min(0.45, o.pull_comp + 0.04), 3)
                    tuned += 1
            if tuned:
                pass_changes.append(f"Increased pull compensation / underlay stabilization on {tuned} object(s)")

        if not pass_changes:
            break

        design.invalidate()
        cand_rep = simulate_stitchout(design, design.build_plan(), fabric, needles=needles)
        err_before = sum(1 for f in best_rep.findings if f.severity == "error")
        err_after = sum(1 for f in cand_rep.findings if f.severity == "error")
        if err_after < err_before or (err_after == err_before and cand_rep.score > best_rep.score):
            best_rep = cand_rep
            changes.extend(pass_changes)
        else:
            # Rückgängig machen, falls kein Fortschritt
            design.objects = snap_objs
            design.invalidate()
            break

    return OptimizationResult(
        before_score=before_rep.score,
        after_score=best_rep.score,
        passes=passes_run,
        changes=changes,
        before_report=before_rep,
        after_report=best_rep,
    )
