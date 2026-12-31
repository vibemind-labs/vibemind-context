"""Stufen ueber den Dateien: Bereich (erster Unterordner), Space, System, und das Hochreichen.

Eine Stufe wird aus den Kurzfassungen (`kurz`) ihrer Kinder geschrieben. Ihr Fingerabdruck haengt nur an diesen Texten:
Aendert sich eine Datei, ihre Kurzfassung aber nicht, bleibt die Stufe darueber, wie sie ist. `stufen` rechnet nur; ob
eine Stufe faellig ist, entscheidet der Aufrufer am Fingerabdruck im Stand der Stufen (`_stufen`). Weil die Kinder von
Space und System aus diesem Stand kommen, wird die naechste Stufe erst nach einer neuen Kurzfassung darunter faellig.

`stufe_schreiben` geht denselben Weg wie `beschreiber.beschreiben`: erst der Antwort-Speicher, dann hoechstens ein
Modellaufruf, dessen Antwort `stufe_pruefen` und `ausgabe_sauber` bestehen muss.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from .. import judge
from ..konfig import Konfig
from .beschreiber import (
    ADRESSEN_REGEL,
    DATEN_HINWEIS,
    KURZ_ZIEL,
    MARKUP_REGEL,
    UMBRUCH,
    antwort_lesen,
    ausgabe_sauber,
    hat_markup,
    hat_verbotene_zeichen,
    kurz_pruefen,
)
from .einstellung import AufbauEinstellung
from .speicher import Eintrag, antwort_holen, antwort_merken, schluessel

__all__ = [
    "TEXT_MAX_WOERTER", "TEXT_ZIEL_WOERTER", "Stufe", "kinder_fingerabdruck", "ordnen", "prompt_stufe", "stufe_pruefen",
    "stufe_schreiben", "stufen",
]

# Wie bei `KURZ_ZIEL`: verlangt wird weniger, als angenommen wird, sonst fallen bezahlte Antworten knapp durch
TEXT_ZIEL_WOERTER = 120
TEXT_MAX_WOERTER = 180
_FELDER = frozenset({"kurz", "text"})
_VERBOTENE_TEILE = ("```", "<!--", "-->")
_VERBOTENE_ANFAENGE = ("#", "|")


@dataclass(frozen=True)
class Stufe:
    kennung: str  # bereich:<space>/<bereich> | space:<space> | system
    art: str  # bereich | space | system
    kinder: tuple[tuple[str, str], ...]  # (rel der Datei bzw. Kennung der Stufe, kurz), sortiert
    fingerabdruck: str  # `kinder_fingerabdruck(kinder)`


# ---------- Baum ----------

def kinder_fingerabdruck(kinder: Sequence[tuple[str, str]]) -> str:
    """sha256 ueber die sortierten Paare als JSON; unabhaengig von der Reihenfolge der Eingabe."""
    return hashlib.sha256(json.dumps(sorted(kinder)).encode("ascii")).hexdigest()


def _stufe(kennung: str, art: str, kinder: Sequence[tuple[str, str]]) -> Stufe:
    return Stufe(kennung, art, tuple(sorted(kinder)), kinder_fingerabdruck(kinder))


def _mit_kurz(ebene: Sequence[Stufe], stufen_stand: Mapping[str, Eintrag]) -> list[tuple[str, str]]:
    """Die Stufen einer Ebene als Kinder der naechsten: nur die, deren Kurzfassung schon im Stand steht."""
    paare: list[tuple[str, str]] = []
    for stufe in ebene:
        eintrag = stufen_stand.get(stufe.kennung)
        if eintrag is not None and eintrag.kurz:
            paare.append((stufe.kennung, eintrag.kurz))
    return paare


def stufen(dateien: Mapping[str, Mapping[str, Eintrag]], bereich: Mapping[str, str],
           stufen_stand: Mapping[str, Eintrag]) -> list[Stufe]:
    """Alle Stufen mit mindestens einem Kind: Bereiche, dann Spaces, dann System, je Ebene nach Namen sortiert.

    `dateien`: Space -> `rel` -> Eintrag; `bereich`: `rel` -> Bereich (`Einheit.bereich`), eine Datei ohne Bereich wird
    uebergangen. Ein Eintrag im Stand, dessen Stufe es heute nicht mehr gibt, zaehlt nicht als Kind.
    """
    bereiche: list[Stufe] = []
    spaces: list[Stufe] = []
    for space in sorted(dateien):
        je_bereich: dict[str, list[tuple[str, str]]] = {}
        for rel, eintrag in dateien[space].items():
            if eintrag.kurz and eintrag.zustand != "ausgenommen" and rel in bereich:
                je_bereich.setdefault(bereich[rel], []).append((rel, eintrag.kurz))
        eigene = [_stufe(f"bereich:{space}/{name}", "bereich", je_bereich[name]) for name in sorted(je_bereich)]
        bereiche.extend(eigene)
        kinder = _mit_kurz(eigene, stufen_stand)
        if kinder:
            spaces.append(_stufe(f"space:{space}", "space", kinder))
    kinder = _mit_kurz(spaces, stufen_stand)
    return [*bereiche, *spaces, *([_stufe("system", "system", kinder)] if kinder else [])]


def ordnen(offen: Sequence[str], war_fertig: Collection[str], eingehend: Mapping[str, int],
           rang: Mapping[str, int] = {}) -> list[str]:
    """Reihenfolge der offenen Dateien: geaenderte zuerst (alphabetisch), dann die uebrigen nach `rang` (Platz ihres
    Space, damit einer nach dem anderen fertig wird), nach der Zahl der eingehenden Aufrufe und alphabetisch."""
    geaendert = sorted(name for name in offen if name in war_fertig)
    rest = sorted((name for name in offen if name not in war_fertig),
                  key=lambda name: (rang.get(name, 0), -eingehend.get(name, 0), name))
    return [*geaendert, *rest]


# ---------- Prompt ----------

def _stufen_name(stufe: Stufe) -> str:
    if stufe.art == "bereich":
        # ein Bereich ist genau ein Ordnername, der Name des Space darf `/` enthalten
        space, _, name = stufe.kennung.removeprefix("bereich:").rpartition("/")
        return f"Bereich {name} im Space {space}"
    return f"Space {stufe.kennung.removeprefix('space:')}" if stufe.art == "space" else "System"


def _kind_name(stufe: Stufe, kennung: str) -> str:
    """Name eines Kindes ohne den Vorsatz der Kennung: Pfad der Datei, Name des Bereichs oder des Space."""
    if stufe.art == "space":
        return kennung.removeprefix(f"bereich:{stufe.kennung.removeprefix('space:')}/")
    return kennung.removeprefix("space:") if stufe.art == "system" else kennung


def _abschnitt(ueberschrift: str, name: str, inhalt: str | None) -> list[str]:
    return [f"## {ueberschrift}", judge._block(name, inhalt), ""] if inhalt else []


def prompt_stufe(stufe: Stufe, kanten: Sequence[str], alt: Mapping[str, str] | None) -> str:
    bisher = [
        *_abschnitt("Bisherige Kurzfassung", "KURZ_BISHER", (alt or {}).get("kurz")),
        *_abschnitt("Bisheriger Text", "TEXT_BISHER", (alt or {}).get("text")),
    ]
    regel_bisher = ["- Stimmen die bisherigen Fassungen noch, gib sie unverändert zurück."] if bisher else []
    kinder = "\n".join(f"{_kind_name(stufe, kennung)}: {kurz}" for kennung, kurz in stufe.kinder)
    return "\n".join([
        "Du beschreibst einen Teil eines Software-Projekts für die Projektdokumentation: Was leistet dieser Teil als",
        "Ganzes? Grundlage sind die Kurzfassungen seiner Bestandteile.",
        "",
        *DATEN_HINWEIS,
        "",
        *_abschnitt("Beschriebener Teil", "STUFE", _stufen_name(stufe)),
        *_abschnitt("Bestandteile (Name: Kurzfassung)", "KINDER", kinder),
        *_abschnitt("Aufrufe zwischen den Bestandteilen", "KANTEN", "\n".join(kanten)),
        *bisher,
        "## Regeln",
        f"- `kurz`: genau ein Satz auf Deutsch, höchstens {KURZ_ZIEL} Zeichen, eine Zeile.",
        f"- `text`: ein Absatz auf Deutsch, höchstens {TEXT_ZIEL_WOERTER} Wörter, einfacher Fließtext ohne Listen,",
        "  Überschriften und Code.",
        "- Sag, was der Teil leistet und wie seine Bestandteile zusammenwirken, für jemanden, der den Code nicht",
        "  kennt; erfinde nichts dazu.",
        *MARKUP_REGEL,
        *ADRESSEN_REGEL,
        *regel_bisher,
        "- Antworte NUR mit diesem JSON-Objekt und nichts sonst, ohne Text davor oder danach:",
        '  {"kurz": "...", "text": "..."}',
    ])


# ---------- Antwort ----------

def _text_pruefen(roh: str) -> tuple[str | None, str | None]:
    """Ein Wert des Feldes `text` als ein Absatz: jeder Umbruch wird ein Leerzeichen."""
    zeilen = UMBRUCH.split(roh.strip())
    text = " ".join(z.strip() for z in zeilen if z.strip())
    if not text:
        return None, "ungueltig:text_leer"
    if len(text.split()) > TEXT_MAX_WOERTER:
        return None, "ungueltig:text_laenge"
    if any(teil in text for teil in _VERBOTENE_TEILE) or any(
            z.lstrip().startswith(_VERBOTENE_ANFAENGE) for z in zeilen):
        return None, "ungueltig:text_form"
    if any(hat_verbotene_zeichen(z) for z in zeilen):  # die Zeilen selbst: `strip` hat Tabs am Rand schon entfernt
        return None, "ungueltig:zeichen"
    if hat_markup(text):
        return None, "ungueltig:text_markup"
    return text, None


def stufe_pruefen(roh: str) -> tuple[dict[str, str] | None, str | None]:
    """`({"kurz", "text"}, None)` oder `(None, grund)`: die Gruende von `beschreiber.antwort_pruefen` und
    `ungueltig:text_leer|text_laenge|text_form|text_markup`."""
    daten, grund = antwort_lesen(roh, _FELDER)
    if daten is None:
        return None, grund
    kurz, grund = kurz_pruefen(daten["kurz"])
    if kurz is None:
        return None, grund
    text, grund = _text_pruefen(daten["text"])
    if text is None:
        return None, grund
    return {"kurz": kurz, "text": text}, None


# ---------- Aufruf ----------

def stufe_schreiben(stufe: Stufe, kanten: Sequence[str], alt: Mapping[str, str] | None, konfig: Konfig,
                    e: AufbauEinstellung, *, laufzeit: Callable[..., Any], budget: Any, jetzt: datetime,
                    nicht_gemerkt: Callable[[OSError], None] | None = None
                    ) -> tuple[dict[str, str] | None, str, bool]:
    """`({"kurz", "text"}, "ok", aus_speicher)` oder `(None, grund, False)`; wirft nie. Gruende und `nicht_gemerkt` wie
    bei `beschreiber.beschreiben`. Der Text einer Stufe liegt nur im Antwort-Speicher: laesst er sich nicht merken, ist
    die Stufe im naechsten Schritt wieder faellig."""
    geprueft: list[dict[str, str]] = []

    def annehmen(roh: str) -> str | None:
        antwort, grund = stufe_pruefen(roh)
        if antwort is None:
            return grund
        grund = ausgabe_sauber(antwort["kurz"]) or ausgabe_sauber(antwort["text"])
        if grund is None:
            geprueft.append(antwort)
        return grund

    try:
        merkmal = schluessel("stufe", stufe.fingerabdruck)
        try:
            gemerkt = antwort_holen(konfig, merkmal)
        except OSError as fehler:
            return None, f"speicher:{type(fehler).__name__}", False
        if gemerkt is not None:
            antwort, _ = antwort_lesen(gemerkt, _FELDER)
            if antwort is not None:  # sonst kaputt: neu kaufen, die spaetere Zeile gewinnt
                return antwort, "ok", True
        roh, grund = judge.abo_aufruf(prompt_stufe(stufe, kanten, alt), konfig, e.agent, laufzeit=laufzeit,
                                      budget=budget, jetzt=jetzt, annehmen=annehmen, modell=e.modell)
        if roh is None:
            return None, grund, False
        antwort = geprueft[-1]
        try:
            antwort_merken(konfig, merkmal,
                           json.dumps(antwort, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
        except OSError as fehler:  # die Antwort ist bezahlt und gut
            if nicht_gemerkt is not None:
                nicht_gemerkt(fehler)
        return antwort, "ok", False
    except Exception as fehler:  # noqa: BLE001 - nichts wirft aus dem Aufbau-Schritt in den Tick
        return None, f"fehler:{type(fehler).__name__}", False
