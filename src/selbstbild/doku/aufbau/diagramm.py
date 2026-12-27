"""Mermaid-Diagramme der Aufbau-Seiten, gerechnet aus der Karte (Selbstdoku Stufe 1). Kein Modell, keine Dateien.

Gleiche Karte, gleicher Text: Knoten und Kanten stehen sortiert nach Kennung, unabhaengig von der Einfuegereihenfolge.
Beschriftungen sind maskiert, denn Datei- und Ordnernamen sind nicht vertrauenswuerdig.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Collection, Mapping, Sequence

from ..graph import Graph

__all__ = ["MAX_KNOTEN", "bereich", "hat_kanten", "kennung", "space", "system"]

MAX_KNOTEN = 25
_MAX_KENNUNG = 40  # lesbarer Teil der Kennung
_MASKEN = str.maketrans({'"': "#quot;", "|": "#124;", "`": "#96;", "[": "#91;", "]": "#93;"})
_STEUERZEICHEN = frozenset({"Cc", "Cs", "Zl", "Zp"})  # Unicode-Kategorien, die zu einem Leerzeichen werden
_KANTEN_ZEILE = re.compile(r"^    [A-Za-z0-9_]+ -->", re.MULTILINE)  # Knotenzeilen: nach der Kennung folgt `["`
_ZUSATZ = {"tabelle": "Tabelle", "ereignis": "Ereignis", "dienst": "Dienst"}  # Knotentyp -> Vorsatz der Beschriftung

# (von, nach) -> Zahl an der Kante; None: Kante ohne Beschriftung, sie wiegt 1
_Kanten = Mapping[tuple[str, str], int | None]


def kennung(name: str) -> str:
    """Mermaid-Kennung: `k_`, lesbarer Teil, Hash des ganzen Namens. Der Hash trennt aehnliche Namen und haelt die
    Kennung von `weitere`, `leer` und Mermaid-Schluesselwoertern (`end`) fern."""
    lesbar = re.sub(r"[^A-Za-z0-9_]", "_", name)[:_MAX_KENNUNG]
    return f"k_{lesbar}_{hashlib.sha256(name.encode('utf-8', 'surrogatepass')).hexdigest()[:12]}"


def _maskiert(text: str) -> str:
    ohne_steuerzeichen = "".join(" " if unicodedata.category(z) in _STEUERZEICHEN else z for z in text)
    return ohne_steuerzeichen.translate(_MASKEN)


def _auswahl(namen: Collection[str], kanten: _Kanten, nachrangig: Collection[str] = ()) -> list[str]:
    """Die Namen, die einen eigenen Knoten bekommen: alle bis `MAX_KNOTEN`, sonst die `MAX_KNOTEN - 1` mit dem
    groessten Kantengewicht (Gleichstand: nach Namen); `nachrangig` faellt vor allen anderen weg."""
    if len(namen) <= MAX_KNOTEN:
        return sorted(namen)
    gewicht: Counter[str] = Counter()
    for (von, nach), zahl in kanten.items():
        gewicht[von] += zahl or 1
        gewicht[nach] += zahl or 1
    return sorted(namen, key=lambda n: (n in nachrangig, -gewicht[n], n))[:MAX_KNOTEN - 1]


def _block(beschriftung: Mapping[str, str], weitere: int, kanten: _Kanten) -> str:
    """Mermaid-Block aus den gewaehlten Knoten (Name -> Beschriftung); Kanten zu anderen Namen entfallen."""
    knoten = {kennung(name): _maskiert(text) for name, text in beschriftung.items()}
    if weitere:
        knoten["weitere"] = f"+ {weitere} weitere"
    if not knoten:
        knoten["leer"] = "keine Einträge"
    pfeile = {(kennung(von), kennung(nach)): "-->" if zahl is None else f"-->|{zahl}|"
              for (von, nach), zahl in kanten.items() if von in beschriftung and nach in beschriftung}
    return "\n".join([
        "```mermaid", "flowchart LR",
        *(f'    {k}["{text}"]' for k, text in sorted(knoten.items())),
        *(f"    {von} {pfeil} {nach}" for (von, nach), pfeil in sorted(pfeile.items())),
        "```"])


def hat_kanten(block: str) -> bool:
    """Enthaelt ein Block dieses Moduls mindestens eine Kante? Ein Pfeil in einer Beschriftung zaehlt nicht."""
    return _KANTEN_ZEILE.search(block) is not None


def _gezaehlt(graph: Graph, art: str, gruppe: Mapping[str, str | None]) -> Counter[tuple[str, str]]:
    """Zahl der Kanten `art` je Paar verschiedener Gruppen; `gruppe`: Knoten-ID -> Name im Diagramm."""
    paare = ((gruppe.get(e.von), gruppe.get(e.nach)) for e in graph.kanten.values() if e.art == art)
    return Counter((von, nach) for von, nach in paare if von is not None and nach is not None and von != nach)


def _dateinamen(dateien: Collection[str]) -> dict[str, str]:
    """Datei -> Dateiname; teilen sich mehrere einen Namen, so viele letzte Pfadteile, dass sie verschieden sind."""
    je_name: defaultdict[str, list[str]] = defaultdict(list)
    for datei in dateien:
        je_name[datei.rsplit("/", 1)[-1]].append(datei)
    ergebnis: dict[str, str] = {}
    for gleiche in je_name.values():
        n = 1
        while len(namen := {"/".join(d.split("/")[-n:]): d for d in gleiche}) < len(gleiche):
            n += 1
        ergebnis.update((datei, name) for name, datei in namen.items())
    return ergebnis


def bereich(graph: Graph, dateien: Sequence[str]) -> str:
    """Dateien (repo-relativ, wie `Knoten.datei`) und die Aufrufe zwischen ihren Symbolen. Eine Datei, die die Karte
    nicht kennt, steht ohne Kanten da."""
    alle = set(dateien)
    kanten = _gezaehlt(graph, "ruft_auf",
                       {k.id: k.datei for k in graph.knoten.values() if k.typ == "symbol" and k.datei in alle})
    gewaehlt = _auswahl(alle, kanten)
    return _block(_dateinamen(gewaehlt), len(alle) - len(gewaehlt), kanten)


def space(graph: Graph, space: str, bereich_von: Mapping[str, str]) -> str:
    """Bereiche und die Aufrufe zwischen ihnen, dazu Tabellen, Ereignisse und Dienste, die eine Datei dieses Space
    benutzt. `bereich_von`: Datei (wie `Knoten.datei`) -> Bereich; andere Dateien zaehlen nicht.

    `liest_schreibt` und `nutzt_dienst` gehen von Symbol oder Modul zum Ziel. `ereignis_von` geht vom Ereignis zum
    Space; die Dateien, die das Ereignis nennen, stehen nur in den Belegen der Kante."""
    bereich_je_knoten = {k.id: bereich_von[k.datei] for k in graph.knoten.values()
                         if k.typ in ("symbol", "modul") and k.space == space and k.datei is not None
                         and k.datei in bereich_von}
    kanten: dict[tuple[str, str], int | None] = {**_gezaehlt(graph, "ruft_auf", bereich_je_knoten)}
    zusatz: dict[str, str] = {}
    for e in graph.kanten.values():
        if e.art in ("liest_schreibt", "nutzt_dienst"):
            ziel = graph.knoten.get(e.nach)
            quellen = {bereich_je_knoten[e.von]} if e.von in bereich_je_knoten else set()
        elif e.art == "ereignis_von":
            ziel = graph.knoten.get(e.von)
            quellen = {bereich_von[b.file] for b in e.belege if b.file in bereich_von}
        else:
            continue
        if ziel is None or ziel.typ not in _ZUSATZ or not quellen:
            continue
        zusatz[ziel.id] = f"{_ZUSATZ[ziel.typ]} {ziel.name}"
        kanten.update({(quelle, ziel.id): None for quelle in quellen})
    beschriftung = {**{b: b for b in bereich_von.values()}, **zusatz}
    gewaehlt = _auswahl(beschriftung, kanten, nachrangig=zusatz)
    return _block({n: beschriftung[n] for n in gewaehlt}, len(beschriftung) - len(gewaehlt), kanten)


def system(graph: Graph, spaces: Sequence[str]) -> str:
    """Alle `spaces`; eine Kante zaehlt die Ketten-Hops, deren Endknoten laut Feld `space` in zwei verschiedenen von
    ihnen liegen. Die Kettenknoten des Seeds tragen heute kein `space` und geben deshalb keine Kante."""
    alle = set(spaces)
    kanten = _gezaehlt(graph, "hop", {k.id: k.space for k in graph.knoten.values() if k.space in alle})
    gewaehlt = _auswahl(alle, kanten)
    return _block({s: s for s in gewaehlt}, len(alle) - len(gewaehlt), kanten)
