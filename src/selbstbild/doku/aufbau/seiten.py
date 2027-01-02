"""Seiten des Aufbau-Schritts fuer den Notizordner (`Doku/Aufbau/`), ihre lokale Ablage und die Zeilen fuer `Zustand`.

`bauen` ist rein: gleiche Eingaben, gleicher Text. Einzige Angabe zum Stand ist die Zeile `Stand:`. Alles Gerechnete
(Diagramm, Listen, Tabellen, Zahlen) steht in genau einem Block `<!-- graph:begin aufbau -->` je Seite, der Text des
Sprachmodells davor. Namen und Modelltexte sind nicht vertrauenswuerdig und werden maskiert.

Ablage: Der Aufbau-Schritt legt die Seiten lokal ab (`ablegen`), der naechste Notizen-Lauf des Ticks holt sie (`laden`)
und schreibt sie ueber `rowboat.notizen_schreiben`. Im lokalen Ordner liegen:
- `aufbau-seiten-<repo>-<inhalt>/`       die Seiten eines Inhalts
- `aufbau-seiten-<repo>.json`            der Zeiger: Ordner, Pfade mit sha256, Zustandszeilen, Hash des Inhalts und Hash
                                         des zuletzt an Rowboat uebergebenen Inhalts
- `aufbau-seiten-<repo>.kopie.json`      Kopie des letzten Zeigers, falls er unlesbar wird
Der Schreiber loescht Notizen, die ein Lauf nicht mehr liefert. Ist die Ablage beschaedigt, liefert `laden` deshalb keine
Seite, nennt aber jeden bekannten Pfad als ausgefallen, auch die aus dem Manifest des Schreibers. Aufrufer halten die
Sperre des Loops.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import re
import shutil
import unicodedata
from collections import Counter
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from .. import rowboat, rowboat_seiten
from ..graph import Graph
from ..konfig import Konfig
from ..render_ketten import MARKER_BEGIN, MARKER_END
from ..rowboat import INDEX_NAME, Notiz
from ..stand import lokaler_ordner, repo_schluessel
from . import diagramm
from .einheiten import WURZEL_BEREICH, bereich_von
from .speicher import Eintrag

__all__ = [
    "AUFBAU", "SYSTEM_REL", "TEILUNG_AB", "abdeckung", "ablegen", "bauen", "bekannte_pfade", "geschrieben_merken",
    "index_link", "laden", "offen_fuer_rowboat", "zeiger_pfad", "zustand_zeilen",
]

SEITEN_FASSUNG = "3"  # von Hand erhoehen, wenn dieselben Eingaben andere Seiten ergeben
AUFBAU = "Aufbau"  # Unterordner unter `konfig.rowboat_notizen`
SYSTEM = "VibeMind"
SYSTEM_REL = f"{AUFBAU}/{SYSTEM}.md"
BLOCK_BEGIN = MARKER_BEGIN.format(block="aufbau")
TEILUNG_AB = 60  # Tabellenzeilen, ab denen ein Bereich je Unterordner eine Seite bekommt
MAX_NAMEN_JE_ZELLE = 8
DIREKT = "(direkt)"  # Dateien direkt im Ordner des Bereichs
AUSSEN = "(äußeres Repo)"
FOLGT = "Beschreibung folgt."
ALLE_AUSGENOMMEN = "Alle Dateien sind ausgenommen."
OHNE_VERBINDUNGEN = "Verbindungen zwischen den Spaces sind in der Karte noch nicht zugeordnet."
OHNE_AUFRUFE = "Kein Diagramm: Hier sind keine Aufrufe belegt. Erfasst werden nur Aufrufe in Python."
TABELLEN_KOPF = ("| Datei | Was sie tut | Routen | MCP-Werkzeuge |", "|---|---|---|---|")
ZUSTAND_KOPF = ("| Space | gesamt | fertig | offen | ausgenommen | zurückgestellt | Abdeckung |",
                "|---|---|---|---|---|---|---|")
_MASKEN = str.maketrans({z: f"&#{ord(z)};" for z in "\\|`[]*"} | {"&": "&amp;", "<": "&lt;", ">": "&gt;"})
_NAMEN_ARTEN = ("definiert_route", "registriert")  # Spalten „Routen“ und „MCP-Werkzeuge“


# ---------- Text ----------

def _einzeilig(text: str) -> str:
    """Eine Zeile ohne Steuerzeichen und einzelne Surrogate (die liessen sich nicht als UTF-8 schreiben)."""
    return " ".join("".join(
        " " if unicodedata.category(z) in diagramm._STEUERZEICHEN else z for z in text).split())


def _maskiert(text: str) -> str:
    """Text fuer Absatz, Tabellenzelle, Liste oder Ueberschrift: kein Zeichen beendet die Zelle oder den Block oder wird
    Link, Bild oder HTML."""
    return _einzeilig(text).translate(_MASKEN)


def _dateizelle(name: str) -> str:
    """Als Code, damit `__init__.py` nicht fett wird; ein Name mit Sonderzeichen maskiert statt als Code."""
    maskiert = _maskiert(name)
    return f"`{maskiert}`" if maskiert == name else maskiert


_RANDSTRICH = re.compile(r"(?<![A-Za-z0-9])_|_(?![A-Za-z0-9])")


def _ohne_randstrich(name: str) -> str:
    """Der Editor von Rowboat liest `_name_` und `__name__` auch in einem Link als kursiv oder fett: der Link ist
    dort kaputt, und beim Speichern wird `*name*` daraus. Ein `_`, das nicht zwischen zwei Buchstaben oder Ziffern
    steht, wird deshalb `-`; am Rand faellt es weg. Bleibt nichts oder ein fuer Windows reservierter Name: `Ordner`
    davor."""
    klar = rowboat.sicherer_name(_RANDSTRICH.sub("-", name).strip("-"))
    return f"Ordner-{klar.strip('_')}".rstrip("-") if klar.startswith("_") or klar.endswith("_") else klar


def _seitennamen(namen: Iterable[str], belegt: Collection[str] = ()) -> dict[str, str]:
    """Name -> Dateiname ohne `.md` aus `[A-Za-z0-9._-]`, mit `_` nur zwischen zwei Buchstaben oder Ziffern (siehe
    `_ohne_randstrich`). Fallen mehrere zusammen (auch nur in Gross-/Kleinschreibung) oder ist der Name `belegt`,
    bekommt jeder von ihnen einen kurzen Hash seines Originals."""
    roh = {n: _ohne_randstrich(re.sub(r"[^A-Za-z0-9._-]", "_", "Wurzel" if n == WURZEL_BEREICH else n))
           for n in set(namen)}
    anzahl = Counter(x.casefold() for x in (*roh.values(), *belegt))
    return {n: name if anzahl[name.casefold()] == 1 else
            f"{name[:110]}-{hashlib.sha256(n.encode('utf-8', 'surrogatepass')).hexdigest()[:6]}"
            for n, name in roh.items()}


# ---------- Zahlen ----------

def abdeckung(eintraege: Iterable[Eintrag]) -> str:
    """Anteil `fertig` an allen nicht ausgenommenen Dateien, abgerundet; `–`, wenn es keine gibt."""
    zahl = Counter(e.zustand for e in eintraege)
    nenner = zahl.total() - zahl["ausgenommen"]
    return f"{100 * zahl['fertig'] // nenner} %" if nenner else "–"


def _gruende_zeilen(eintraege: Collection[Eintrag]) -> list[str]:
    zeilen: list[str] = []
    for zustand, titel in (("ausgenommen", "Ausgenommen"), ("zurueckgestellt", "Zurückgestellt")):
        gruende = Counter(e.grund or "ohne Grund" for e in eintraege if e.zustand == zustand)
        if gruende:
            einzeln = ", ".join(f"{_maskiert(g)}: {n}" for g, n in sorted(gruende.items()))
            zeilen += ["", f"{titel}: {gruende.total()} ({einzeln})"]
    return zeilen


def _nicht_erfasst_zeilen(je_endung: Mapping[str, int]) -> list[str]:
    """Haeufigste Endung zuerst. Steht gleich unter dem Text, damit ihn niemand fuer den ganzen Ordner haelt."""
    if not je_endung:
        return []
    einzeln = ", ".join(f"{_maskiert(x) or 'ohne Endung'}: {n}"
                        for x, n in sorted(je_endung.items(), key=lambda p: (-p[1], p[0])))
    return [f"Nicht erfasst, weil kein Code: {sum(je_endung.values())} ({einzeln})", ""]


def _abweichung_text(zahl: int | None) -> str:
    return "unbekannt" if zahl is None else f"ja, {zahl} Commits" if zahl else "nein"


def zustand_zeilen(dateien: Mapping[str, Mapping[str, Eintrag]], abweichung: Mapping[str, int | None],
                   zurueckgestellt: Sequence[str] = ()) -> list[str]:
    """Zeilen des Abschnitts „Aufbau-Abdeckung“ der Seite `Zustand`: Tabelle je Space (zaehlt nur Dateien), dann eine
    Zeile je Repo und je zurueckgestellter Stufe (`zurueckgestellt`: Kennungen)."""
    zeilen = list(ZUSTAND_KOPF)
    for space in sorted(dateien):
        eintraege = dateien[space].values()
        zahl = Counter(e.zustand for e in eintraege)
        zeilen.append(f"| {_maskiert(space)} | {zahl.total()} | {zahl['fertig']} | {zahl['offen']} | "
                      f"{zahl['ausgenommen']} | {zahl['zurueckgestellt']} | {abdeckung(eintraege)} |")
    if abweichung or zurueckgestellt:
        zeilen.append("")
    zeilen += [f"- {_maskiert(repo) or AUSSEN} – PC-Stand weicht vom Hauptzweig ab: {_abweichung_text(abweichung[repo])}"
               for repo in sorted(abweichung)]
    return zeilen + [f"- Zurückgestellte Stufe: {_maskiert(kennung)}" for kennung in zurueckgestellt]


# ---------- Seiten ----------

def _teile(rel: str, wurzel: str | None, bereich: str) -> list[str]:
    """Pfadteile unterhalb der Space-Wurzel. Ohne bekannte Wurzel beginnen sie beim ersten Ordner, der wie der Bereich
    heisst."""
    teile = rel.split("/")
    if wurzel is not None:
        praefix = [] if wurzel in ("", ".") else wurzel.split("/")
        if teile[:len(praefix)] == praefix:
            return teile[len(praefix):]
    return teile[teile.index(bereich):] if bereich in teile[:-1] else teile[-1:]


class _Bauer:
    def __init__(self, texte: Mapping[str, Mapping[str, str]], graph: Graph, stand_hinweis: str,
                 wurzeln: Mapping[str, str], ordner: str,
                 nicht_erfasst: Mapping[str, Mapping[str, Mapping[str, int]]],
                 stand_je_space: Mapping[str, str]) -> None:
        self.nicht_erfasst = nicht_erfasst
        self.stand_je_space = {space: _maskiert(hinweis) for space, hinweis in stand_je_space.items()}
        self.texte, self.graph, self.wurzeln = texte, graph, wurzeln
        self.stand, self.ordner = _maskiert(stand_hinweis), ordner.strip("/")
        self.notizen: list[Notiz] = []
        self.namen_je_datei = self._namen_je_datei()

    def _namen_je_datei(self) -> dict[tuple[str, str], set[str]]:
        """(Kantenart, Datei) -> Namen der Routen bzw. Werkzeuge. Gelesen werden die Kanten jedes Knotens der
        Datei, nicht nur die ihres Moduls: `bauen._Bau.quelle` haengt sie an das Symbol, wenn es eines gibt, und nur sonst
        an das Modul."""
        namen: dict[tuple[str, str], set[str]] = {}
        for e in self.graph.kanten.values():
            quelle = self.graph.knoten.get(e.von)
            if e.art in _NAMEN_ARTEN and quelle is not None and quelle.datei:
                ziel = self.graph.knoten.get(e.nach)
                name = ziel.name if ziel is not None else e.nach.split(":", 1)[-1]
                namen.setdefault((e.art, quelle.datei), set()).add(name)
        return namen

    # ----- Bausteine -----

    def unlesbar_zeilen(self, dateien: Collection[str], wurzel: str | None) -> list[str]:
        namen = sorted(rel.removeprefix(f"{wurzel}/") if wurzel else rel for rel in dateien
                       if (k := self.graph.knoten.get(f"modul:{rel}")) is not None and "unlesbar" in k.attribute)
        return ["", f"Nicht lesbar für die Karte, Aufrufe und Routen fehlen: {', '.join(map(_dateizelle, namen))}"
                ] if namen else []

    def link(self, pfad: str) -> str:
        return f"[[{self.ordner}/{pfad}]]"

    def stufentext(self, kennung: str, feld: str, eintraege: Iterable[Eintrag]) -> str:
        """`kurz` oder `text` einer Stufe, noch unmaskiert; ohne Text ein fester Satz."""
        text = (self.texte.get(kennung) or {}).get(feld)
        if text:
            return text
        zustaende = {e.zustand for e in eintraege}
        return ALLE_AUSGENOMMEN if zustaende == {"ausgenommen"} else FOLGT

    def absatz(self, kennung: str, eintraege: Iterable[Eintrag]) -> str:
        return _maskiert(self.stufentext(kennung, "text", eintraege))

    def seite(self, pfad: str, titel: str, zurueck: str, absatz: str | None, block: Sequence[str],
              space: str | None = None) -> None:
        """Seite anlegen; `space` bestimmt die Zeile `Stand:`, ohne ihn (Systemseite) gilt der allgemeine Hinweis."""
        stand = self.stand if space is None else self.stand_je_space.get(space, self.stand)
        inhalt = "\n".join([
            f"# {titel}", "", f"Zurück: {self.link(zurueck)}", "", f"Stand: {stand}", "",
            *([absatz, ""] if absatz else []), BLOCK_BEGIN, "", *block, "", MARKER_END]) + "\n"
        kopf = rowboat_seiten._kopf(hashlib.sha256(inhalt.encode("utf-8")).hexdigest())
        self.notizen.append(Notiz(f"{pfad}.md", kopf + inhalt))

    @staticmethod
    def diagramm(block: str, sonst: str | None = OHNE_AUFRUFE) -> list[str]:
        """Zeilen des Diagramms; ohne Pfeil sagt es nichts, dann steht dort nur der Satz `sonst`. Ein Dateiname in einer
        Beschriftung darf keinen Kommentar oeffnen (`#lt;` ist die Mermaid-Schreibweise)."""
        if diagramm.hat_kanten(block):
            return [block.replace("<!--", "#lt;!--")]
        return [sonst] if sonst else []

    def zelle_namen(self, art: str, rel: str) -> str:
        namen = sorted(self.namen_je_datei.get((art, rel), ()))
        rest = len(namen) - MAX_NAMEN_JE_ZELLE
        return ", ".join([*map(_maskiert, namen[:MAX_NAMEN_JE_ZELLE]), *([f"+ {rest}"] if rest > 0 else [])])

    def tabelle(self, zeilen: Mapping[str, Eintrag], wurzel: str | None) -> list[str]:
        aus = ["", "## Dateien", "", *TABELLEN_KOPF]
        for rel in sorted(zeilen):
            e = zeilen[rel]
            tut = e.kurz or (f"zurückgestellt ({e.grund or 'ohne Grund'})" if e.zustand == "zurueckgestellt" else FOLGT)
            name = rel.removeprefix(f"{wurzel}/") if wurzel else rel
            aus.append(f"| {_dateizelle(name)} | {_maskiert(tut)} | {self.zelle_namen('definiert_route', rel)} | "
                       f"{self.zelle_namen('registriert', rel)} |")
        return aus

    # ----- Ebenen -----

    def bereich(self, space: str, name: str, pfad: str, zurueck: str, dateien: Mapping[str, Eintrag]) -> None:
        wurzel = self.wurzeln.get(space)
        zeilen = {rel: e for rel, e in dateien.items() if e.zustand != "ausgenommen"}
        titel = f"Bereich {_maskiert(name)} im Space {_maskiert(space)}"
        block = [*_nicht_erfasst_zeilen(self.nicht_erfasst.get(space, {}).get(name, {})),
                 *self.diagramm(diagramm.bereich(self.graph, list(zeilen)), OHNE_AUFRUFE if zeilen else None)]
        if len(zeilen) >= TEILUNG_AB:
            block += ["", "## Unterordner", ""]
            gruppen: dict[str, dict[str, Eintrag]] = {}
            for rel, e in dateien.items():
                teile = _teile(rel, wurzel, name)
                gruppen.setdefault(teile[1] if len(teile) > 2 else DIREKT, {})[rel] = e
            # ein Unterordner nur mit ausgenommenen Dateien hat keine Zeile und keine Seite; sie zaehlen unten mit
            gruppen = {g: d for g, d in gruppen.items() if d.keys() & zeilen.keys()}
            namen = _seitennamen(gruppen)
            for gruppe in sorted(gruppen):
                teil = {rel: e for rel, e in gruppen[gruppe].items() if rel in zeilen}
                unterpfad = f"{pfad}/{namen[gruppe]}"
                block.append(f"- {self.link(unterpfad)} – {_maskiert(gruppe)}: {len(teil)} Dateien")
                self.seite(unterpfad, f"{titel}, Unterordner {_maskiert(gruppe)}", pfad, None, [
                    *self.diagramm(diagramm.bereich(self.graph, list(teil))), *self.tabelle(teil, wurzel),
                    *_gruende_zeilen(gruppen[gruppe].values()), *self.unlesbar_zeilen(teil, wurzel)], space)
        elif zeilen:
            block += self.tabelle(zeilen, wurzel)
        block += _gruende_zeilen(dateien.values())
        block += self.unlesbar_zeilen(zeilen, wurzel)
        self.seite(pfad, titel, zurueck, self.absatz(f"bereich:{space}/{name}", dateien.values()), block, space)

    def space(self, space: str, pfad: str, bereiche: Mapping[str, Mapping[str, Eintrag]],
              alle: Collection[Eintrag]) -> None:
        bereich_von_datei = {rel: name for name, dateien in bereiche.items() for rel, e in dateien.items()
                             if e.zustand != "ausgenommen"}
        block = [*self.diagramm(diagramm.space(self.graph, space, bereich_von_datei)), "", "## Bereiche", ""]
        namen = _seitennamen(bereiche)
        for name in sorted(bereiche):
            unterpfad = f"{pfad}/{namen[name]}"
            kurz = self.stufentext(f"bereich:{space}/{name}", "kurz", bereiche[name].values())
            block.append(f"- {self.link(unterpfad)} – {_maskiert(kurz)}")
            self.bereich(space, name, unterpfad, pfad, bereiche[name])
        if not bereiche:
            block.append("Keine Bereiche.")
        ohne_code = {b: sum(z.values()) for b, z in self.nicht_erfasst.get(space, {}).items() if b not in bereiche}
        if ohne_code:
            einzeln = ", ".join(f"{_maskiert(b)} ({n} Dateien)" for b, n in sorted(ohne_code.items()))
            block += ["", f"Ordner ohne Code, deshalb ohne Seite: {einzeln}"]
        self.seite(pfad, f"Space {_maskiert(space)}", f"{AUFBAU}/{SYSTEM}", self.absatz(f"space:{space}", alle), block,
                   space)

    def system(self, dateien: Mapping[str, Mapping[str, Eintrag]], bereich: Mapping[str, str]) -> None:
        block = self.diagramm(diagramm.system(self.graph, list(dateien)),
                              OHNE_VERBINDUNGEN if len(dateien) > 1 else None)
        block += ["", "## Spaces", ""]
        namen = _seitennamen(dateien, belegt=(SYSTEM,))
        for space in sorted(dateien):
            pfad, alle = f"{AUFBAU}/{namen[space]}", dateien[space].values()
            kurz = self.stufentext(f"space:{space}", "kurz", alle)
            block.append(f"- {self.link(pfad)} – {_maskiert(kurz)} (Abdeckung: {abdeckung(alle)})")
            self.space(space, pfad, self.nach_bereich(space, dateien[space], bereich), alle)
        if not dateien:
            block.append("Keine Spaces.")
        self.seite(f"{AUFBAU}/{SYSTEM}", SYSTEM, INDEX_NAME, self.absatz("system", ()), block)

    def nach_bereich(self, space: str, dateien: Mapping[str, Eintrag], bereich: Mapping[str, str]
                     ) -> dict[str, dict[str, Eintrag]]:
        """Bereich -> Dateien. Kennt der heutige Baum eine Datei nicht (Entfernen-Sperre in `speicher.abgleichen`),
        ergibt sich ihr Bereich aus der Wurzel; ohne Wurzel wird sie wie in `baum.stufen` uebergangen."""
        aus: dict[str, dict[str, Eintrag]] = {}
        wurzel = self.wurzeln.get(space)
        for rel, e in dateien.items():
            name = bereich.get(rel)
            if name is None and wurzel is not None:
                try:
                    name = bereich_von(rel, wurzel)
                except ValueError:  # liegt nicht unter der Wurzel
                    pass
            if name is not None:
                aus.setdefault(name, {})[rel] = e
        return aus


def bauen(dateien: Mapping[str, Mapping[str, Eintrag]], bereich: Mapping[str, str],
          texte: Mapping[str, Mapping[str, str]], graph: Graph, *, stand_hinweis: str,
          wurzeln: Mapping[str, str] = {}, ordner: str = "Doku",
          nicht_erfasst: Mapping[str, Mapping[str, Mapping[str, int]]] = {},
          stand_je_space: Mapping[str, str] = {}) -> list[Notiz]:
    """Alle Aufbau-Seiten, sortiert nach `rel` (relativ zum Notizordner), fertig fuer `notizen_schreiben(zusatz=...)`.

    `dateien`: Space -> `rel` -> Eintrag; `bereich`: `rel` -> Bereich; `texte`: Kennung der Stufe -> `{"kurz", "text"}`;
    `wurzeln`: Space -> Wurzelpfad, damit Dateinamen relativ dazu stehen; `ordner`: der Notizordner in den Links
    (`konfig.rowboat_notizen`); `nicht_erfasst`: Space -> Bereich -> Endung -> Zahl (`einheiten.nicht_erfasst`);
    `stand_je_space`: Space -> Stand-Hinweis seiner Seiten, sonst gilt `stand_hinweis` wie auf der Systemseite."""
    bauer = _Bauer(texte, graph, stand_hinweis, wurzeln, ordner, nicht_erfasst, stand_je_space)
    bauer.system(dateien, bereich)
    return sorted(bauer.notizen, key=lambda n: n.rel)


def index_link(ordner: str = "Doku") -> str:
    """Zeile fuer `zusatz_links` von `notizen_schreiben`, wie `rowboat_seiten.index_links`."""
    return f"[[{ordner}/{SYSTEM_REL.removesuffix('.md')}]] – Aufbau"


# ---------- Ablage (lokal) ----------

@dataclass(frozen=True)
class _Zeiger:
    ordner: str
    seiten: tuple[tuple[str, str], ...]  # (rel, sha256 der Datei), sortiert
    zustand: tuple[str, ...]
    inhalt: str  # `_inhalt_hash(seiten, zustand)`
    uebergeben: str | None  # `inhalt` der letzten Uebergabe an Rowboat


def _praefix(konfig: Konfig) -> str:
    return f"aufbau-seiten-{repo_schluessel(konfig.repo)}"


def zeiger_pfad(konfig: Konfig) -> Path:
    return lokaler_ordner(konfig) / f"{_praefix(konfig)}.json"


def _kopie_pfad(konfig: Konfig) -> Path:
    return lokaler_ordner(konfig) / f"{_praefix(konfig)}.kopie.json"


def _inhalt_hash(seiten: Sequence[tuple[str, str]], zustand: Sequence[str]) -> str:
    return hashlib.sha256(json.dumps([list(map(list, seiten)), list(zustand)]).encode("ascii")).hexdigest()


def _zeiger_lesen(pfad: Path) -> _Zeiger | None:
    """None, wenn die Datei fehlt, unlesbar ist oder ihr Inhalt nicht zu ihrem eigenen Hash passt."""
    try:
        roh = json.loads(pfad.read_bytes().decode("utf-8"))
        z = _Zeiger(str(roh["ordner"]), tuple((str(s["rel"]), str(s["sha256"])) for s in roh["seiten"]),
                    tuple(map(str, roh["zustand"])), str(roh["inhalt"]), roh["uebergeben"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return z if z.inhalt == _inhalt_hash(z.seiten, z.zustand) else None


def _zeiger_schreiben(konfig: Konfig, z: _Zeiger) -> None:
    """Zeiger, dann seine Kopie; jede Datei fuer sich atomar (`os.replace`)."""
    doc = {**dataclasses.asdict(z), "version": 1, "seiten": [{"rel": rel, "sha256": sha} for rel, sha in z.seiten]}
    daten = (json.dumps(doc, ensure_ascii=False, indent=1, sort_keys=True) + "\n").encode("utf-8")
    rowboat._atomar(zeiger_pfad(konfig), daten)
    rowboat._atomar(_kopie_pfad(konfig), daten)


def _letzter_zeiger(konfig: Konfig) -> _Zeiger | None:
    return _zeiger_lesen(zeiger_pfad(konfig)) or _zeiger_lesen(_kopie_pfad(konfig))


def _seiten_lesen(konfig: Konfig, z: _Zeiger) -> list[Notiz] | None:
    """Alle Seiten des Zeigers; None, sobald eine fehlt oder nicht zu ihrem Hash passt."""
    notizen: list[Notiz] = []
    for rel, sha in z.seiten:
        try:
            daten = (lokaler_ordner(konfig) / z.ordner / rel).read_bytes()
        except (OSError, ValueError):
            return None
        if hashlib.sha256(daten).hexdigest() != sha:
            return None
        notizen.append(Notiz(rel, daten.decode("utf-8")))
    return notizen


def _ordner_schreiben(ziel: Path, daten: Mapping[str, bytes]) -> None:
    """Neuer Ordner neben dem Ziel, dann umbenennen; ein vorhandener (beschaedigter) gleichen Namens wird ersetzt."""
    temp = ziel.with_name(f"{ziel.name}.{os.getpid()}.tmp")
    shutil.rmtree(temp, ignore_errors=True)
    try:
        for rel, inhalt in daten.items():
            datei = temp / rel
            datei.parent.mkdir(parents=True, exist_ok=True)
            datei.write_bytes(inhalt)
        temp.mkdir(parents=True, exist_ok=True)  # auch ohne Seiten
        if ziel.exists():
            shutil.rmtree(ziel)
        os.replace(temp, ziel)
    except BaseException:
        shutil.rmtree(temp, ignore_errors=True)
        raise


def ablegen(konfig: Konfig, notizen: Sequence[Notiz], zustand: Sequence[str]) -> bool:
    """Seiten und Zustandszeilen ablegen; True, wenn sich der Inhalt geaendert hat. Eine beschaedigte Ablage desselben
    Inhalts wird dabei neu geschrieben (Rueckgabe False). Ein Schreibfehler wirft `OSError`."""
    daten = {n.rel: n.text.encode("utf-8") for n in sorted(notizen, key=lambda n: n.rel)}
    seiten = tuple((rel, hashlib.sha256(inhalt).hexdigest()) for rel, inhalt in daten.items())
    inhalt = _inhalt_hash(seiten, zustand)
    alt = _letzter_zeiger(konfig)
    neu = _Zeiger(f"{_praefix(konfig)}-{inhalt[:12]}", seiten, tuple(zustand), inhalt,
                  alt.uebergeben if alt is not None else None)
    seiten_da = _seiten_lesen(konfig, neu) is not None
    if seiten_da and all(_zeiger_lesen(p) == neu for p in (zeiger_pfad(konfig), _kopie_pfad(konfig))):
        return False
    basis = lokaler_ordner(konfig)
    if not seiten_da:
        _ordner_schreiben(basis / neu.ordner, daten)
    _zeiger_schreiben(konfig, neu)
    for pfad in basis.glob(f"{_praefix(konfig)}-*"):
        if pfad.name != neu.ordner and pfad.is_dir():
            shutil.rmtree(pfad, ignore_errors=True)
    return alt is None or alt.inhalt != inhalt


def bekannte_pfade(konfig: Konfig) -> list[str]:
    """Jeder Aufbau-Pfad, den es im Notizordner geben kann: aus Zeiger, Kopie und dem Manifest des Schreibers (nur was
    dort steht, kann er loeschen)."""
    pfade = {rel for z in (_zeiger_lesen(zeiger_pfad(konfig)), _zeiger_lesen(_kopie_pfad(konfig))) if z is not None
             for rel, _ in z.seiten}
    manifest = rowboat._manifest_laden(rowboat.manifest_pfad(konfig))
    if not isinstance(manifest, str):
        pfade |= {rel for rel in manifest if rel.startswith(f"{AUFBAU}/")}
    return sorted(pfade)


def laden(konfig: Konfig) -> tuple[list[Notiz], list[str], list[str]]:
    """(Seiten, ausgefallene Pfade, Zustandszeilen). Fehlt der Zeiger oder ist er oder eine Seite unlesbar: keine Seite,
    dafuer `bekannte_pfade` als ausgefallen. Wurde noch nie etwas abgelegt, ist alles leer."""
    zeiger = _zeiger_lesen(zeiger_pfad(konfig))
    notizen = _seiten_lesen(konfig, zeiger) if zeiger is not None else None
    if zeiger is not None and notizen is not None:
        return notizen, [], list(zeiger.zustand)
    letzter = zeiger or _letzter_zeiger(konfig)
    return [], bekannte_pfade(konfig), list(letzter.zustand) if letzter is not None else []


def offen_fuer_rowboat(konfig: Konfig) -> bool:
    """Liegt ein Inhalt bereit, der noch nicht uebergeben ist, oder fehlt die Systemseite im Notizordner (Aus- und wieder
    Einschalten raeumt die Seiten weg)? Ohne lesbaren Zeiger: nein."""
    zeiger = _zeiger_lesen(zeiger_pfad(konfig))
    if zeiger is None:
        return False
    systemseite = konfig.rowboat_wissen / konfig.rowboat_notizen / SYSTEM_REL
    return zeiger.inhalt != zeiger.uebergeben or (bool(zeiger.seiten) and not systemseite.is_file())


def geschrieben_merken(konfig: Konfig) -> None:
    """Den abgelegten Inhalt als uebergeben vermerken; ohne lesbaren Zeiger nichts."""
    zeiger = _zeiger_lesen(zeiger_pfad(konfig))
    if zeiger is not None and zeiger.inhalt != zeiger.uebergeben:
        _zeiger_schreiben(konfig, dataclasses.replace(zeiger, uebergeben=zeiger.inhalt))
