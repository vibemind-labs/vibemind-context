"""Einheiten des Aufbau-Schritts: welche Dateien eines Space beschrieben werden, welche nicht und warum.

Der Durchlauf folgt `korpus.dateien`: ausgeschlossene Ordner fallen VOR dem Betreten weg und erscheinen gar nicht;
Verknuepfungen (Symlinks, unter Windows auch Junctions) werden nie verfolgt. Jede uebrige Datei mit Code-Endung wird
eine `Einheit`; `ausnahme` nennt den ersten zutreffenden Grund in der Reihenfolge `test`, `erzeugt`, `leer`, `daten`,
`zu_gross`, `nicht_lesbar`, `geheimnis`.

Dateien, deren Name `inventar.darf_oeffnen` verbietet, werden nie geoeffnet; ihr Fingerabdruck ist None.
"""

from __future__ import annotations

import fnmatch
import hashlib
import os
import stat
from collections import Counter
from collections.abc import Collection
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from ...funde.inventar import darf_oeffnen
from ..konfig import STANDARD_AUSSCHLUSS_NAMEN
from ..korpus import _pfad_ausgeschlossen, ist_testdatei
from ..schluessel import schluessel_muster
from .einstellung import AufbauEinstellung

__all__ = ["Einheit", "bereich_von", "einheiten", "nicht_erfasst"]

WURZEL_BEREICH = "(Wurzel)"
MAX_BYTES = 1024 * 1024  # ab dieser Groesse `zu_gross`
AUSSCHLUSS_ORDNER = frozenset({*STANDARD_AUSSCHLUSS_NAMEN, ".next", "coverage"})
_TEST_ENDEN = (".test.ts", ".test.tsx", ".test.js", ".spec.ts", ".spec.tsx", ".spec.js")
_ERZEUGT_ENDEN = (".d.ts", ".min.js")
_BOM = b"\xef\xbb\xbf"


@dataclass(frozen=True)
class Einheit:
    rel: str  # relativ zum Baum, mit `/`
    space: str
    bereich: str  # erster Unterordner unter der Space-Wurzel, sonst `(Wurzel)`
    fingerabdruck: str | None  # sha256 der Bytes; None, wenn nicht lesbar oder nicht geoeffnet
    ausnahme: str | None  # test | erzeugt | leer | daten | zu_gross | nicht_lesbar | geheimnis


def _unter_wurzel(rel: str, wurzel_rel: str) -> PurePosixPath:
    return PurePosixPath(rel).relative_to(PurePosixPath(wurzel_rel))


def bereich_von(rel: str, wurzel_rel: str) -> str:
    """Erster Unterordner von `rel` unter `wurzel_rel`; liegt die Datei direkt in der Wurzel: `(Wurzel)`."""
    teile = _unter_wurzel(rel, wurzel_rel).parts
    return teile[0] if len(teile) > 1 else WURZEL_BEREICH


def _ist_verknuepfung(pfad: str) -> bool:
    """Symlink oder Windows-Junction (`os.walk` betritt Junctions vor Python 3.12 trotz `followlinks=False`)."""
    try:
        st = os.lstat(pfad)
    except OSError:
        return False  # os.walk uebergeht unlesbare Ordner, `_einordnen` meldet unlesbare Dateien
    return stat.S_ISLNK(st.st_mode) or (
        getattr(st, "st_reparse_tag", 0) == getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", -1))


def _dateien(wurzel: Path, ausschluss_namen: Collection[str], ausschluss_pfade: Collection[str]) -> list[Path]:
    ordnernamen = AUSSCHLUSS_ORDNER.union(ausschluss_namen)
    suffixe = [tuple(p.split("/")) for p in ausschluss_pfade]
    ergebnis: list[Path] = []
    for ordner, unterordner, namen in os.walk(
        wurzel, topdown=True, onerror=lambda _fehler: None, followlinks=False
    ):
        unterordner[:] = [
            u for u in unterordner
            if u not in ordnernamen
            and not _pfad_ausgeschlossen(os.path.join(ordner, u), suffixe)
            and not _ist_verknuepfung(os.path.join(ordner, u))
        ]
        ergebnis.extend(
            Path(ordner, n) for n in namen if not _ist_verknuepfung(os.path.join(ordner, n))
        )
    return ergebnis


def _ist_code(name: str, e: AufbauEinstellung) -> bool:
    return name.lower().endswith(tuple(x.lower() for x in e.endungen))


def _grund_aus_pfad(innen: PurePosixPath) -> str | None:
    """`test` oder `erzeugt` nach Ordnern und Dateiname unterhalb der Space-Wurzel."""
    name = innen.name.lower()
    if ist_testdatei(innen.as_posix()) or "__tests__" in innen.parts[:-1] or name.endswith(_TEST_ENDEN):
        return "test"
    return "erzeugt" if name.endswith(_ERZEUGT_ENDEN) else None


def _ist_daten(innen: PurePosixPath, muster: tuple[str, ...]) -> bool:
    return any(fnmatch.fnmatchcase(teil.lower(), m.lower()) for teil in innen.parts for m in muster)


def _ist_leer(name: str, inhalt: bytes) -> bool:
    """0 Bytes; bei `__init__.py` auch nur Leerzeilen und `#`-Zeilen."""
    if not inhalt:
        return True
    zeilen = (z.strip() for z in inhalt.removeprefix(_BOM).splitlines())
    return name == "__init__.py" and all(not z or z.startswith(b"#") for z in zeilen)


def _grund_aus_inhalt(inhalt: bytes) -> str | None:
    try:
        text = inhalt.decode("utf-8")
    except UnicodeDecodeError:
        return "nicht_lesbar"
    if "\0" in text:
        return "nicht_lesbar"
    return "geheimnis" if schluessel_muster(text) else None


def _fingerabdruck(pfad: Path) -> str:
    """sha256 in Stuecken, damit auch sehr grosse Dateien nicht ganz im Speicher liegen."""
    h = hashlib.sha256()
    with pfad.open("rb") as f:
        while stueck := f.read(MAX_BYTES):
            h.update(stueck)
    return h.hexdigest()


def _einordnen(pfad: Path, innen: PurePosixPath, muster: tuple[str, ...]) -> tuple[str | None, str | None]:
    """(Ausnahme, Fingerabdruck) einer Datei; wirft nicht."""
    grund = _grund_aus_pfad(innen)
    daten = "daten" if _ist_daten(innen, muster) else None
    try:
        groesse = pfad.stat().st_size
        leer = "leer" if groesse == 0 else None
        zu_gross = "zu_gross" if groesse >= MAX_BYTES else None
        if not darf_oeffnen(pfad.name):  # vor jedem Oeffnen
            return grund or leer or daten or zu_gross or "geheimnis", None
        if zu_gross:
            return grund or daten or zu_gross, _fingerabdruck(pfad)
        with pfad.open("rb") as f:
            inhalt = f.read()
    except OSError:
        return grund or daten or "nicht_lesbar", None
    if grund is None and _ist_leer(pfad.name, inhalt):
        grund = "leer"
    grund = grund or daten or _grund_aus_inhalt(inhalt)
    return grund, None if grund == "nicht_lesbar" else hashlib.sha256(inhalt).hexdigest()


def einheiten(
    baum: Path, space: str, wurzel_rel: str, e: AufbauEinstellung, *,
    ausschluss_namen: Collection[str] = (), ausschluss_pfade: Collection[str] = (),
) -> list[Einheit]:
    """Alle Code-Dateien des Space unter `baum/wurzel_rel`, sortiert nach `rel`, auch die ausgenommenen.

    `ausschluss_namen` und `ausschluss_pfade` sind die Felder der `Konfig` und gelten wie in `korpus.dateien`
    (Ordnername bzw. Pfad-Suffix in ganzen Segmenten), zusaetzlich zu `AUSSCHLUSS_ORDNER`.
    """
    ergebnis: list[Einheit] = []
    for pfad in _dateien(baum / wurzel_rel, ausschluss_namen, ausschluss_pfade):
        if not _ist_code(pfad.name, e):
            continue
        rel = pfad.relative_to(baum).as_posix()
        ausnahme, fingerabdruck = _einordnen(pfad, _unter_wurzel(rel, wurzel_rel), e.ausschluss)
        ergebnis.append(Einheit(rel, space, bereich_von(rel, wurzel_rel), fingerabdruck, ausnahme))
    return sorted(ergebnis, key=lambda einheit: einheit.rel)


def nicht_erfasst(
    baum: Path, wurzel_rel: str, e: AufbauEinstellung, *,
    ausschluss_namen: Collection[str] = (), ausschluss_pfade: Collection[str] = (),
) -> dict[str, dict[str, int]]:
    """Bereich -> Endung (`.md`; leer ohne Endung) -> Zahl der Dateien, die keine Code-Endung haben und deshalb keine
    Einheit werden. Versteckte Dateien (`.gitkeep`) zaehlen nicht."""
    zahl: dict[str, Counter[str]] = {}
    for pfad in _dateien(baum / wurzel_rel, ausschluss_namen, ausschluss_pfade):
        if not _ist_code(pfad.name, e) and not pfad.name.startswith("."):
            bereich = bereich_von(pfad.relative_to(baum).as_posix(), wurzel_rel)
            zahl.setdefault(bereich, Counter())[pfad.suffix.lower()] += 1
    return {bereich: dict(z) for bereich, z in zahl.items()}
