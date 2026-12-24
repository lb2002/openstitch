"""Stoff-Profile für den Probestick und die Auto-Einstellungen.

`stiffness`: Dehnwiderstand relativ zu gewebter Baumwolle (1.0).
`pull_factor`: Faktor auf die Zugkompensation. `density_factor`: Faktor auf den Reihenabstand
(> 1 = lockerer). `max_layers`: ab wie vielen Fadenlagen der Stoff leidet."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Fabric:
    id: str
    stiffness: float
    pull_factor: float
    density_factor: float
    max_layers: float
    topping: bool = False        # wasserlösliche Folie empfohlen (hoher Flor)
    stabilizer: str = "cutaway"  # 'cutaway' | 'tearaway' | 'none'
    needle: str = "75/11"


FABRICS: list[Fabric] = [
    Fabric("woven", 1.0, 1.0, 1.0, 4.5, stabilizer="tearaway"),
    Fabric("denim", 1.8, 1.1, 1.0, 5.5, stabilizer="tearaway", needle="90/14"),
    Fabric("twill_cap", 1.4, 1.1, 1.0, 5.0, stabilizer="tearaway", needle="80/12"),
    Fabric("pique", 0.65, 1.5, 1.05, 4.0),
    Fabric("jersey", 0.45, 2.0, 1.15, 3.2),
    Fabric("fleece", 0.55, 2.2, 1.1, 3.8, topping=True),
    Fabric("towel", 0.6, 1.6, 0.95, 4.5, topping=True, needle="80/12"),
    Fabric("leather", 1.6, 0.7, 1.3, 2.6, stabilizer="none"),
    Fabric("silk", 0.7, 1.3, 1.2, 2.8, stabilizer="tearaway", needle="65/9"),
]

DEFAULT_FABRIC = FABRICS[0]


# Gemessener Faktor je Stoff (siehe analysis.calibrate); 1.0 = noch nicht gemessen
_pull_scale: dict[str, float] = {}


def pull_scale(fid: str) -> float:
    return _pull_scale.get(fid, 1.0)


def set_pull_scale(fid: str, value: float | None) -> None:
    if value is None:
        _pull_scale.pop(fid, None)
    else:
        _pull_scale[fid] = float(value)


def fabric_by_id(fid: str | None) -> Fabric:
    return next((f for f in FABRICS if f.id == fid), DEFAULT_FABRIC)


# ---------------------------------------------------------------------------
# Stichprofil: Stoff + Vlies (Stickvlies/Backing) + Rahmen → alle technischen Werte an einer Stelle
# ---------------------------------------------------------------------------
STABILIZERS = ("auto", "cutaway", "tearaway", "none")

KNITS = ("jersey", "pique", "fleece", "towel")
HEAVY = ("fleece", "towel")


@dataclass(frozen=True)
class StitchProfile:
    """Technische Werte für einen Stickauftrag (wie „Fabric Style“ in Melco DesignShop / Wilcom
    „Auto Fabric“). Wird von ``Design`` an jedes Objekt gegeben – auch an die Buchstaben im Text.

    density_factor   Faktor auf den Reihenabstand (> 1 = lockerer, weniger Fäden, weniger Zug)
    pull_factor      Faktor auf die Zugkompensation
    group            Dichte-/Unterlage-Tabelle: woven | light | heavy
    underlay         Unterlage-Stärke: normal | light (ohne Vlies: Kantenlauf statt dichtem Zickzack)
    satin_max        breiteste Satinsäule (mm), darüber Split-Satin
    max_layers       ab so vielen Fadenlagen leidet der Stoff (Dichte-Wächter)
    """
    fabric: str
    stabilizer: str
    group: str
    density_factor: float
    pull_factor: float
    underlay: str
    satin_max: float
    max_layers: float
    fill_spacing: float        # empfohlener Reihenabstand der Füllung (mm)
    satin_density_factor: float = 1.0  # Faktor auf die Satin-Tabelle (Maschenware steckt schon in `group`)


def stitch_profile(fabric_id: str | None, stabilizer: str = "auto", hoop_boost: float = 1.0) -> StitchProfile:
    """Profil für Stoff + Vlies.

    Erkenntnisse aus den Probesticks (Dez. 2026): Satin auf Baumwoll-Hoodie OHNE Vlies hat den
    Stoff stark zusammengezogen – zu dicht, zu viel Faden auf zu wenig Halt. Ohne Vlies daher:
    Satin ~15 % lockerer (Füllungen nicht, siehe unten), leichte Unterlage (Kantenlauf statt Zickzack-Gitter, das selbst
    nochmals Faden und Zug bringt), schmalere Satinsäulen, weniger Fadenlagen erlaubt."""
    fab = fabric_by_id(fabric_id)
    stab = stabilizer if stabilizer in STABILIZERS else "auto"
    if stab == "auto":
        stab = fab.stabilizer
    group = "heavy" if fab.id in HEAVY else ("light" if fab.id in KNITS else "woven")
    density = fab.density_factor
    pull = fab.pull_factor * pull_scale(fab.id)
    underlay = "normal"
    satin_max = 7.0
    max_layers = fab.max_layers
    satin_extra = 1.0
    if stab == "none" and fab.id != "leather":
        # Ohne Vlies: Satin lockerer (er hat gezogen), Unterlage nur zum Fixieren, schmalere
        # Säulen. Füllungen NICHT lockerer: das Ahornblatt auf demselben Hoodie war gut und
        # „darf etwas dichter sein“ – Tatami verteilt den Zug über versetzte Einstiche.
        satin_extra = 1.15 if fab.id in KNITS else 1.08
        underlay = "light"
        satin_max = 6.0 if fab.id in KNITS else 6.5
        max_layers *= 0.8
    elif stab == "tearaway" and fab.id in KNITS:
        # Abreissvlies hält Maschenware nach dem Abreissen nicht: etwas lockerer
        density *= 1.06
        max_layers *= 0.9
    fill = round(0.40 * density, 3)
    # Die Satin-Tabellen je Gruppe enthalten Maschenware schon; nur gewebte Sonderstoffe (Seide,
    # Leder) und das Vlies verschieben sie zusätzlich.
    satin_df = (density if group == "woven" else density / fab.density_factor) * satin_extra
    return StitchProfile(fab.id, stab, group, round(density, 4), round(pull * hoop_boost, 4),
                         underlay, satin_max, round(max_layers, 2), fill, round(satin_df, 4))
