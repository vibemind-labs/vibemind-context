"""Speicher des Aufbau-Schritts: Antworten des Sprachmodells (lokal), Stand je Space (im Repo) und der Abgleich.

- `aufbau-antworten.jsonl` im lokalen Ordner (`stand.lokaler_ordner`): jede gepruefte Antwort, sofort angehaengt, damit
  keine bezahlte Antwort zweimal gekauft wird. Bei gleichem Schluessel gewinnt die spaetere Zeile.
- `docs/selbstdoku/<kennung>.jsonl` im aeusseren Repo: ein `Eintrag` je Datei (bzw. je Stufe unter `_stufen`), das Feld
  `kennung` jeder Zeile ist der Pfad der Datei bzw. die Kennung der Stufe. Dieses Modul liest die Datei und liefert
  ihren Text; geschrieben und committet wird sie vom Schreibvorgang des Loops.

Ein Antwort-Speicher, der da ist, sich aber nicht lesen laesst, ist ein `OSError` und kein leerer: sonst gaelte jede
bezahlte Antwort als nie gekauft. Kaputte Zeilen werden in beiden Dateien uebergangen. Getrennt wird nur an
`\\n`: `str.splitlines` wuerde auch an Zeichen wie U+2028 trennen, die unmaskiert in einem JSON-Text stehen duerfen.
"""

from __future__ import annotations

import dataclasses
import json
import os
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from ..konfig import Konfig
from ..stand import lokaler_ordner
from .einheiten import Einheit

__all__ = [
    "FASSUNG", "STAND_ORDNER", "Abgleich", "Eintrag", "abgleichen", "antwort_holen", "antwort_merken",
    "antwort_schluessel", "antworten_pruefen", "schluessel", "stand_laden", "stand_pfad", "stand_text",
]

FASSUNG = "1"  # Prompt-Fassung; eine Aenderung macht den Antwort-Speicher kalt
STAND_ORDNER = "docs/selbstdoku"  # im aeusseren Repo, NICHT unter docs/graph
ANTWORTEN_DATEI = "aufbau-antworten.jsonl"
ZUSTAENDE = frozenset({"offen", "fertig", "zurueckgestellt", "ausgenommen"})
FEHLEND_MAX_PROZENT = 20  # fehlen mehr der bisherigen Eintraege, wird nichts entfernt
PRUEFPUNKT_FEHLEND = "aufbau_viele_dateien_fehlen"


@dataclass
class Eintrag:
    zustand: str  # offen | fertig | zurueckgestellt | ausgenommen
    fingerabdruck: str | None = None
    kurz: str | None = None  # bei `offen` die bisherige Beschreibung
    lauf: str | None = None
    commit: str | None = None
    grund: str | None = None
    fehlversuche: int = 0


@dataclass(frozen=True)
class Abgleich:
    offen: tuple[str, ...]  # alle offenen Eintraege nach dem Abgleich, sortiert
    war_fertig: frozenset[str]  # davon die, deren Beschreibung durch eine Aenderung veraltet ist
    entfernt: tuple[str, ...]
    pruefpunkt: str | None


def _objekte(pfad: Path) -> Iterator[dict[str, object]]:
    """JSON-Objekte einer JSONL-Datei; fehlt sie: keine. Kaputte Zeilen fallen weg. Nicht lesbar: `OSError`."""
    try:
        zeilen = pfad.read_bytes().split(b"\n")
    except FileNotFoundError:
        return
    for zeile in zeilen:
        try:
            objekt = json.loads(zeile.decode("utf-8"))
        except ValueError:  # auch UnicodeDecodeError
            continue
        if isinstance(objekt, dict):
            yield objekt


# ---------- Antwort-Speicher (lokal) ----------

def schluessel(art: str, fingerabdruck: str) -> str:
    """Schluessel einer Antwort, z. B. `schluessel("datei", <sha256>)`; gilt nur fuer die heutige `FASSUNG`."""
    return json.dumps([art, fingerabdruck, FASSUNG], ensure_ascii=False)


def _antworten_pfad(konfig: Konfig) -> Path:
    return lokaler_ordner(konfig) / ANTWORTEN_DATEI


def antworten_pruefen(konfig: Konfig) -> None:
    """Vor einem Kauf: laesst sich der Speicher lesen und zum Anhaengen oeffnen? Sonst `OSError`. Aendert keine Antwort;
    fehlt die Datei, entsteht sie leer."""
    pfad = _antworten_pfad(konfig)
    pfad.parent.mkdir(parents=True, exist_ok=True)
    with pfad.open("ab+") as f:
        f.seek(0)
        f.read(1)


def antwort_holen(konfig: Konfig, schluessel: str) -> str | None:
    treffer: str | None = None
    for e in _objekte(_antworten_pfad(konfig)):
        antwort = e.get("antwort")
        if e.get("schluessel") == schluessel and isinstance(antwort, str):
            treffer = antwort  # der letzte Eintrag gewinnt
    return treffer


def antwort_schluessel(konfig: Konfig) -> frozenset[str]:
    """Schluessel aller gemerkten Antworten: fuer viele Fragen auf einmal, ohne die Datei je Frage zu lesen."""
    return frozenset(str(e["schluessel"]) for e in _objekte(_antworten_pfad(konfig))
                     if isinstance(e.get("schluessel"), str) and isinstance(e.get("antwort"), str))


def antwort_merken(konfig: Konfig, schluessel: str, antwort: str) -> None:
    """Haengt die Antwort an. Endet die Datei mitten in einer Zeile (Absturz), beginnt vorher eine neue."""
    pfad = _antworten_pfad(konfig)
    pfad.parent.mkdir(parents=True, exist_ok=True)
    # ASCII-JSON: auch ein einzelnes Surrogat aus einer Modellantwort laesst sich so schreiben
    zeile = json.dumps({"schluessel": schluessel, "antwort": antwort}, sort_keys=True).encode("ascii") + b"\n"
    with pfad.open("ab+") as f:
        if f.seek(0, os.SEEK_END) > 0:
            f.seek(-1, os.SEEK_END)
            if f.read(1) != b"\n":
                zeile = b"\n" + zeile
        f.write(zeile)


# ---------- Stand je Space (im Repo) ----------

def stand_pfad(repo: Path, kennung: str) -> Path:
    """`kennung`: Space-Name oder `_stufen`."""
    return repo / STAND_ORDNER / f"{kennung}.jsonl"


def _eintrag(objekt: Mapping[str, object]) -> Eintrag | None:
    """Eintrag aus einer Zeile; None bei unbekanntem Zustand oder falschem Typ. Unbekannte Felder werden ignoriert."""
    zustand, fehlversuche = objekt.get("zustand"), objekt.get("fehlversuche", 0)
    if not isinstance(zustand, str) or zustand not in ZUSTAENDE or not isinstance(fehlversuche, int):
        return None
    texte: dict[str, str | None] = {}
    for feld in ("fingerabdruck", "kurz", "lauf", "commit", "grund"):
        wert = objekt.get(feld)
        if wert is not None and not isinstance(wert, str):
            return None
        texte[feld] = wert
    return Eintrag(zustand, **texte, fehlversuche=fehlversuche)


def stand_laden(repo: Path, kennung: str) -> dict[str, Eintrag]:
    """Fehlt die Datei oder ist sie nicht lesbar: leer."""
    stand: dict[str, Eintrag] = {}
    try:
        objekte = list(_objekte(stand_pfad(repo, kennung)))
    except OSError:
        return stand
    for objekt in objekte:
        name, eintrag = objekt.get("kennung"), _eintrag(objekt)
        if isinstance(name, str) and eintrag is not None:
            stand[name] = eintrag
    return stand


def stand_text(eintraege: Mapping[str, Eintrag]) -> str:
    """Ganzer Dateiinhalt: eine Zeile je Eintrag, sortiert; leere Felder und null Fehlversuche fehlen."""
    zeilen: list[str] = []
    for name in sorted(eintraege):
        felder = {feld: wert for feld, wert in dataclasses.asdict(eintraege[name]).items()
                  if wert is not None and not (feld == "fehlversuche" and wert == 0)}
        zeilen.append(json.dumps({**felder, "kennung": name}, ensure_ascii=False, sort_keys=True) + "\n")
    return "".join(zeilen)


# ---------- Abgleich ----------

def _abgeglichen(alt: Eintrag | None, einheit: Einheit) -> Eintrag:
    """Eintrag einer vorhandenen Datei nach dem Abgleich; `alt` selbst, wenn sich nichts geaendert hat."""
    if einheit.ausnahme is not None:
        return Eintrag("ausgenommen", einheit.fingerabdruck, grund=einheit.ausnahme)
    if alt is None or alt.zustand == "ausgenommen":
        return Eintrag("offen", einheit.fingerabdruck)
    if alt.fingerabdruck == einheit.fingerabdruck:
        return alt
    return dataclasses.replace(
        alt, zustand="offen", fingerabdruck=einheit.fingerabdruck, grund=None, fehlversuche=0)


def abgleichen(stand: dict[str, Eintrag], einheiten: Sequence[Einheit], *, baum_leer: bool) -> Abgleich:
    """Gleicht `stand` an Ort und Stelle mit den heutigen Dateien ab.

    Entfernen-Sperre: Ist der Baum leer oder fehlen mehr als 20 % der bisherigen Eintraege, wird nichts entfernt und
    `pruefpunkt` gesetzt; neue und geaenderte Dateien werden trotzdem uebernommen.
    """
    bisher = len(stand)
    fehlend = sorted(stand.keys() - {einheit.rel for einheit in einheiten})
    gesperrt = baum_leer or len(fehlend) * 100 > bisher * FEHLEND_MAX_PROZENT

    war_fertig: set[str] = set()
    for einheit in einheiten:
        alt = stand.get(einheit.rel)
        neu = stand[einheit.rel] = _abgeglichen(alt, einheit)
        if alt is not None and alt.zustand == "fertig" and neu.zustand == "offen":
            war_fertig.add(einheit.rel)

    if not gesperrt:
        for rel in fehlend:
            del stand[rel]
    return Abgleich(
        offen=tuple(sorted(rel for rel, eintrag in stand.items() if eintrag.zustand == "offen")),
        war_fertig=frozenset(war_fertig),
        entfernt=() if gesperrt else tuple(fehlend),
        pruefpunkt=PRUEFPUNKT_FEHLEND if gesperrt else None,
    )
