"""Einstellung des Aufbau-Schritts: Abschnitt `doku.aufbau` der Regeldatei mit den Vorgaben (Selbstdoku Stufe 1)."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, time

from .. import erstbefuellung
from ..konfig import Konfig, SpaceKonfig

__all__ = ["AufbauEinstellung", "einstellung", "fuer_aufbau", "im_fenster", "zweig_fuer"]

AGENT_VORGABE = "doku-beschreiber"
MODELL_VORGABE = "haiku"
VON_VORGABE = "22:00"
BIS_VORGABE = "00:00"
JE_LAUF_VORGABE = 10
JE_LAUF_FENSTER_VORGABE = 20
RESERVE_VORGABE = 100
ENDUNGEN_VORGABE = (".py", ".ts", ".tsx", ".js", ".sql", ".ps1", ".sh")
AUSSCHLUSS_VORGABE = ("*seed*", "*fixture*", "*dump*", "*beispiel-daten*")
MAX_ZEICHEN_VORGABE = 24000
KARTE_VORGABE = "hauptzweig"


@dataclass(frozen=True)
class AufbauEinstellung:
    aktiv: bool
    spaces: tuple[str, ...]
    agent: str
    modell: str
    von: time
    bis: time
    je_lauf: int
    je_lauf_fenster: int
    reserve: int
    endungen: frozenset[str]
    ausschluss: tuple[str, ...]
    max_zeichen: int
    karte: str  # hauptzweig | loop
    zweige: tuple[tuple[str, str], ...] = ()  # (Repo-Pfad relativ zum aeusseren Repo, "" = aussen; Zweigname)
    ausschluss_pfade: tuple[str, ...] = ()  # nur dieser Schritt, zusaetzlich zu `Konfig.ausschluss_pfade`


def einstellung(konfig: Konfig) -> AufbauEinstellung:
    """`konfig.aufbau` (in `konfig._aufbau_pruefen` validiert) mit den Vorgaben."""
    roh = konfig.aufbau
    return AufbauEinstellung(
        aktiv=roh.get("aktiv", False),
        spaces=tuple(roh.get("spaces", ())),
        agent=roh.get("agent", AGENT_VORGABE),
        modell=roh.get("modell", MODELL_VORGABE),
        von=time.fromisoformat(roh.get("von", VON_VORGABE)),
        bis=time.fromisoformat(roh.get("bis", BIS_VORGABE)),
        je_lauf=roh.get("je_lauf", JE_LAUF_VORGABE),
        je_lauf_fenster=roh.get("je_lauf_fenster", JE_LAUF_FENSTER_VORGABE),
        reserve=roh.get("reserve", RESERVE_VORGABE),
        endungen=frozenset(roh.get("endungen", ENDUNGEN_VORGABE)),
        ausschluss=tuple(roh.get("ausschluss", AUSSCHLUSS_VORGABE)),
        max_zeichen=roh.get("max_zeichen", MAX_ZEICHEN_VORGABE),
        karte=roh.get("karte", KARTE_VORGABE),
        zweige=tuple(roh.get("zweige", {}).items()),
        ausschluss_pfade=tuple(roh.get("ausschluss_pfade", ())),
    )


def fuer_aufbau(konfig: Konfig) -> Konfig:
    """`konfig`, wie der Aufbau-Schritt sie sieht: dazu die Spaces aus `aufbau.wurzeln` und die Pfade aus
    `aufbau.ausschluss_pfade`. Der uebrige Loop (KETTEN.md, Judge, Graph) kennt beide nicht: jeder Space unter
    `doku.spaces` kostet dort eigene Pruefungen."""
    wurzeln = konfig.aufbau.get("wurzeln", {})
    return replace(
        konfig,
        spaces=konfig.spaces | {name: SpaceKonfig(name, wurzel, "decorator") for name, wurzel in wurzeln.items()},
        ausschluss_pfade=konfig.ausschluss_pfade | set(einstellung(konfig).ausschluss_pfade))


def zweig_fuer(e: AufbauEinstellung, repo_rel: str) -> str | None:
    """Eingestellter Bezugszweig dieses Repos; None = Hauptzweig der Gegenstelle."""
    return dict(e.zweige).get(repo_rel)


def im_fenster(e: AufbauEinstellung, jetzt: datetime) -> bool:
    """Ortszeit von `jetzt` in `[von, bis)`, dieselbe Regel wie `erstbefuellung.im_fenster`; `bis` 00:00 heisst bis
    Mitternacht (23:59 zaehlt noch, 00:00 nicht mehr)."""
    return erstbefuellung.im_fenster(erstbefuellung.ErstEinstellung(e.aktiv, e.von, e.bis, e.agent), jetzt)
