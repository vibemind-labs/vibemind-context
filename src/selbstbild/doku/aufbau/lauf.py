"""Der Aufbau-Schritt als Ganzes: ein Aufruf von `schritt` beschreibt, was offen ist, und committet den Stand.

Ablauf: Kopf und Stand-Dateien des Repos pruefen, Hauptbaum bereitstellen, Dateien der Spaces mit dem Stand im Repo
abgleichen, Karte, Dateien beschreiben, Stufen schreiben, Stand committen, Seiten ablegen. Erst der Commit, dann die
Seiten: sie lassen sich aus dem Stand jederzeit ohne Aufruf neu bauen, gezaehlte Fehlversuche nicht.
Der Aufrufer haelt die Sperre des Loops (`tick.tick`, `aufbau --einmal`).

Wann ein Modellaufruf erlaubt ist:
- eine geaenderte Datei (offen und mit Kurzfassung, bis sie neu beschrieben ist) und eine faellige Stufe: zu jeder
  Tageszeit
- jede andere offene Datei (Erstlauf): nur im Fenster und nur, solange mehr als `reserve` Aufrufe des Tages uebrig sind
- insgesamt hoechstens `je_lauf` (im Fenster `je_lauf_fenster`) Aufrufe, keiner mehr nach `ZEITGRENZE_S`
Antworten aus dem Speicher kosten nichts; fuer sie gilt nur die Zeitgrenze.

Nur eine unbrauchbare Antwort (`ungueltig:…`, `unsauber:…`) ist ein Fehlversuch der Datei oder Stufe. Jede andere
Stoerung (claude fehlt, Exit-Code, Zeitueberschreitung …) beendet die Aufrufe dieses Schritts, ohne etwas zu zaehlen;
danach bremst `stoerungen` (Pause fuer alle, Ruhe fuer die gestoerte Datei oder Stufe).

Gekauft wird nur, was sich merken laesst: Vor dem ersten Aufruf muss sich der Antwort-Speicher zum Anhaengen oeffnen
und die Stoerungs-Datei (die Bremse) schreiben lassen. Scheitert das Merken danach trotzdem, gilt die Antwort in diesem
Schritt, es folgt kein weiterer Aufruf, und die Pause bremst die naechsten Schritte. Ist der Speicher nicht lesbar, endet
der Schritt vor der Karte.

Eine Stufe wartet, bis darunter nichts mehr offen oder faellig ist, damit sie nicht in jedem Schritt des Erstlaufs neu
geschrieben wird; so lange behaelt sie ihren Text. Was ruht, haelt sie nicht auf.

Lokal liegt `aufbau-stand-<repo>.json`: Commits, Einstellungen und Stand-Dateien des letzten Schritts und ob Arbeit
uebrig war. Passt alles, endet der naechste Schritt, ohne eine Datei des Space zu lesen.

Zwischen Schreiben und Commit liegt lokal `aufbau-schreibt-<repo>.json` (Pfad -> sha256 des neuen Inhalts). Findet ein
Schritt die Marke vor, ist der vorige dazwischen abgestuerzt: was genau so daliegt, setzt er auf den committeten Inhalt.

`AufbauErgebnis.abbruch` nennt den ersten Grund: `kein_space`, `kopf`, `stand_fremd`, `hauptbaum:<grund>`, `budget`,
`budget:<grund>`, `aufruf:<grund>`, `speicher`, `pause`, `zeit`, `commit`, `seiten` oder `fehler:<Typ>`. Nach
`budget…`, `aufruf…`, `pause`, `zeit` und einem nicht schreibbaren `speicher` wird gespeichert und committet, was fertig
ist.
"""

from __future__ import annotations

import dataclasses
import functools
import hashlib
import json
import re
import subprocess
import time
from collections import Counter, defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from itertools import chain
from pathlib import Path
from typing import Any

from .. import judge, messbaum, umschreiben
from ..graph import Graph
from ..konfig import Konfig
from ..prozesse import run_mit_baumende
from ..pruefliste import pruefliste_ergaenzen
from ..schreibvorgang import kopf_pruefen
from ..stand import _atomar, lokaler_ordner, repo_schluessel, stand_laden
from ..typen import Pruefpunkt
from . import baum, beschreiber, diagramm, hauptbaum, karte, seiten, speicher
from .einheiten import Einheit, bereich_von, einheiten, nicht_erfasst
from .einstellung import AufbauEinstellung, einstellung, fuer_aufbau, im_fenster, zweig_fuer
from .hauptbaum import Hauptbaum
from .speicher import Eintrag
from .stoerungen import Stoerungen

__all__ = ["AufbauErgebnis", "schritt", "seiten_hinweis", "status"]

ZEITGRENZE_S = 240
MAX_FEHLVERSUCHE = 3
MAX_LISTE = 40  # so viele Zeilen je Aufrufliste im Prompt
MAX_GRUND = 160
MAX_KENNUNGEN = 20  # zurueckgestellte Stufen, die `status` beim Namen nennt
FEHLVERSUCH = ("ungueltig:", "unsauber:")  # nur diese Gruende liegen an der Datei oder Stufe selbst
STUFEN = "_stufen"  # Kennung der Stand-Datei der Stufen
LETZTER_TEXT = "stufe-letzter-text"  # Art im Antwort-Speicher, dazu die Kennung der Stufe
UNVOLLSTAENDIG = ", unvollständig"  # Zusatz der Karte nach einem teilweise gescheiterten Bau
_COMMIT_IM_HINWEIS = re.compile(r" [0-9a-f]{7}(?=(?:, unvollständig)?$)")

Melden = Callable[[str], None]


@dataclass(frozen=True)
class AufbauErgebnis:
    beschrieben: int  # Dateien mit neuer Beschreibung vom Modell
    aus_speicher: int  # Dateien, deren Beschreibung aus dem Antwort-Speicher kam
    stufen: int  # geschriebene Stufen (Aufruf oder Speicher)
    offen: int  # offene Dateien aller Spaces nach dem Schritt
    abbruch: str | None
    commit: str | None
    aufrufe: int = 0  # Modellaufrufe, auch gescheiterte
    abgelehnt: Mapping[str, int] = field(default_factory=dict)  # Grund -> bezahlte, aber unbrauchbare Antworten
    # Gesamtzahlen des Stands, kein Ergebnis dieses Schritts: beim Vergleich zweier Ergebnisse zaehlen sie nicht
    zurueckgestellt_dateien: int = field(default=0, compare=False)
    zurueckgestellt_stufen: int = field(default=0, compare=False)

    def zeile(self) -> str:
        """Abschlusszeile fuer das Log: auch ein Schritt, der nur Unbrauchbares gekauft hat, ist so zu erkennen."""
        gruende = ", ".join(f"{grund}: {n}" for grund, n in self.abgelehnt.items())
        return (f"Aufbau: {self.beschrieben} Datei(en) beschrieben, {self.aus_speicher} aus dem Speicher, {self.stufen} "
                f"Stufe(n), {self.offen} offen; {self.aufrufe} Aufruf(e), {sum(self.abgelehnt.values())} Antwort(en) "
                f"abgelehnt{f' ({gruende})' if gruende else ''}; zurückgestellt: {self.zurueckgestellt_dateien} "
                f"Datei(en), {self.zurueckgestellt_stufen} Stufe(n)"
                + (f"; Abbruch: {self.abbruch}" if self.abbruch else ""))


# ---------- Kleine Helfer ----------

def _leise(melden: Melden | None) -> Melden:
    """`melden`, das nie wirft (z. B. geschlossene Ausgabe)."""
    def sicher(zeile: str) -> None:
        try:
            if melden is not None:
                melden(zeile)
        except Exception:  # noqa: BLE001 - eine Meldung darf den Schritt nicht umwerfen
            pass

    return sicher


def _lauf_kennung(konfig: Konfig, jetzt: datetime) -> str:
    """Kennung des Laufs wie `tick._Lauf.lauf`. Hat der Tick mit diesem `jetzt` seinen Stand schon gespeichert, gilt
    dessen Nummer, sonst die naechste."""
    stand = stand_laden(konfig)
    nummer = 1 if stand is None else stand.lauf_nr + (stand.letzter_tick != jetzt.isoformat())
    return f"{jetzt:%Y-%m-%dT%H:%M:%S}#{nummer}"


def _tageszahlen(konfig: Konfig, agent: str, budget: Any, jetzt: datetime) -> tuple[int, int] | str:
    """(Grenze, heute) des Agenten aus dem Budget-Waechter, sonst der Grund `budget:…`."""
    if budget is None:
        budget, grund = judge.budget_laden(konfig)
        if budget is None:
            return grund or "budget:modul_fehlt"
    try:
        for eintrag in budget.tagesstand(jetzt=jetzt)["agenten"]:
            if eintrag.get("agent") == agent:
                return int(eintrag["grenze"]), int(eintrag["heute"])
    except Exception:  # noqa: BLE001 - ohne Zahlen kein Aufruf
        return "budget:nicht_lesbar"
    return "budget:unbekannter_agent"


def _repo_der_datei(commits: Mapping[str, str], rel: str) -> str:
    """Innerstes Repo (repo-relativ, "" = aussen), in dem die Datei liegt."""
    return max((r for r in commits if r and rel.startswith(f"{r}/")), key=len, default="")


def _stand_rel(kennung: str) -> str:
    return speicher.stand_pfad(Path(), kennung).as_posix()


def _bytes(pfad: Path) -> bytes | None:
    try:
        return pfad.read_bytes()
    except FileNotFoundError:
        return None


# ---------- Stand-Hinweise ----------

def seiten_hinweis(karten_hinweis: str) -> str:
    """Hinweis der Karte ohne Commit-Kennung: sonst schriebe jeder Commit am Bezugszweig alle Seiten neu."""
    return _COMMIT_IM_HINWEIS.sub("", karten_hinweis)


def _repo_hinweise(e: AufbauEinstellung, hb: Hauptbaum) -> dict[str, str]:
    """Repo mit mindestens einer gewaehlten Space-Wurzel -> Hinweis mit Commit-Kennung, z. B. `Hauptzweig 1a2b3c4`."""
    return {karte._repo_von(hb, space): karte._als_bau(Graph(), {}, dataclasses.replace(e, spaces=(space,)), hb).hinweis
            for space in e.spaces}


def _seiten_staende(e: AufbauEinstellung, hb: Hauptbaum, karten_hinweis: str) -> tuple[str, dict[str, str]]:
    """(Hinweis der Systemseite, Space -> Hinweis seiner Seiten), ohne Commit-Kennungen.

    Die Karte nennt nur das Repo des ersten Space; andere Spaces koennen in Repos mit anderem Bezugszweig liegen. Stammt
    die Karte nicht vom Hauptbaum (Karte des Loops, keine Karte), gilt ihr Hinweis fuer alle Seiten."""
    allgemein = seiten_hinweis(karten_hinweis)
    zusatz = UNVOLLSTAENDIG if karten_hinweis.endswith(UNVOLLSTAENDIG) else ""
    if not e.spaces or karten_hinweis.removesuffix(zusatz) != karte._als_bau(Graph(), {}, e, hb).hinweis:
        return allgemein, {}
    je_repo = {repo: seiten_hinweis(hinweis) for repo, hinweis in _repo_hinweise(e, hb).items()}
    je_space = {space: je_repo[karte._repo_von(hb, space)] for space in sorted(set(e.spaces))}
    anzahl = Counter(je_space.values())
    meist = min(anzahl, key=lambda h: (-anzahl[h], h))
    andere = ", ".join(f"{space} ({h})" for space, h in je_space.items() if h != meist)
    return (f"{meist}{f', außer {andere}' if andere else ''}{zusatz}",
            {space: f"{h}{zusatz}" for space, h in je_space.items()})


def _bezug(e: AufbauEinstellung, repo: str, checkout: Path) -> str | None:
    """Bezugszweig wie von `hauptzweig` (`origin/<name>`); None, wenn es keinen gibt oder git scheitert."""
    zweig = zweig_fuer(e, repo)
    if zweig is not None:
        return f"origin/{zweig}"
    try:
        return hauptbaum.hauptzweig(checkout)
    except messbaum.MessbaumFehler:
        return None


def _abweichung(konfig: Konfig, e: AufbauEinstellung, repo: str) -> int | None:
    checkout = konfig.repo / repo
    bezug = _bezug(e, repo, checkout)
    return hauptbaum.abweichung(checkout, bezug) if bezug is not None else None


# ---------- Aufrufe aus der Karte ----------

class _Aufrufe:
    """`ruft_auf` der Karte je Datei, ohne Aufrufe innerhalb einer Datei."""

    def __init__(self, graph: Graph) -> None:
        self.graph = graph
        self.eingehend: Counter[str] = Counter()
        self.symbol_zeilen: defaultdict[str, list[int]] = defaultdict(list)
        self._ruft: defaultdict[str, defaultdict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
        self._gerufen: defaultdict[str, defaultdict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
        for k in graph.knoten.values():
            zeile = k.attribute.get("zeile", "")
            if k.typ == "symbol" and k.datei and zeile.isdecimal():
                self.symbol_zeilen[k.datei].append(int(zeile))
        for kante in graph.kanten.values():
            von, nach = graph.knoten.get(kante.von), graph.knoten.get(kante.nach)
            if (kante.art != "ruft_auf" or von is None or nach is None or not von.datei or not nach.datei
                    or von.datei == nach.datei):
                continue
            self.eingehend[nach.datei] += 1
            self._ruft[von.datei][nach.datei].add(nach.name.rsplit(".", 1)[-1])
            self._gerufen[nach.datei][von.datei].add(von.name.rsplit(".", 1)[-1])

    @staticmethod
    def _zeilen(je_datei: Mapping[str, set[str]]) -> list[str]:
        return [f"{datei} ({', '.join(sorted(je_datei[datei]))})" for datei in sorted(je_datei)][:MAX_LISTE]

    def ruft(self, rel: str) -> list[str]:
        """Aufgerufene Dateien mit den Namen der aufgerufenen Symbole."""
        return self._zeilen(self._ruft.get(rel, {}))

    def wird_gerufen(self, rel: str) -> list[str]:
        """Aufrufende Dateien mit den Namen der aufrufenden Symbole."""
        return self._zeilen(self._gerufen.get(rel, {}))

    def kanten(self, stufe: baum.Stufe, bereich: Mapping[str, str]) -> list[str]:
        """Aufrufe zwischen den Kindern einer Stufe, die haeufigsten zuerst; beim System die Ketten-Hops."""
        namen = {kennung: baum._kind_name(stufe, kennung) for kennung, _ in stufe.kinder}
        knoten = self.graph.knoten.values()
        gruppe: dict[str, str | None]
        if stufe.art == "system":
            gruppe = {k.id: k.space for k in knoten if f"space:{k.space}" in namen}
        elif stufe.art == "space":
            space = stufe.kennung.removeprefix("space:")
            gruppe = {k.id: bereich[k.datei] for k in knoten if k.space == space and k.datei in bereich
                      and f"bereich:{space}/{bereich[k.datei]}" in namen}
        else:
            gruppe = {k.id: k.datei for k in knoten if k.datei in namen}
        paare = diagramm._gezaehlt(self.graph, "hop" if stufe.art == "system" else "ruft_auf", gruppe)
        return [f"{von} ruft {nach} ({n})"
                for (von, nach), n in sorted(paare.items(), key=lambda p: (-p[1], p[0]))[:MAX_LISTE]]


# ---------- Merker fuer den fruehen Ausstieg (lokal) ----------

def _merker_pfad(konfig: Konfig) -> Path:
    return lokaler_ordner(konfig) / f"aufbau-stand-{repo_schluessel(konfig.repo)}.json"


def _merker_kopf(konfig: Konfig, e: AufbauEinstellung, hb: Hauptbaum) -> dict[str, object]:
    """Wovon das Ergebnis eines Schritts abhaengt. Die Stand-Dateien gehoeren dazu, damit ein zurueckgesetzter oder von
    Hand geaenderter Stand auffaellt."""
    einstellungen = json.dumps([
        [[s, konfig.spaces[s].wurzel] for s in e.spaces], sorted(e.zweige), sorted(e.endungen), list(e.ausschluss),
        e.max_zeichen, e.modell, e.karte, sorted(konfig.ausschluss_namen), sorted(konfig.ausschluss_pfade),
        konfig.rowboat_notizen, speicher.FASSUNG, beschreiber.KURZ_MAX, karte.KARTEN_FASSUNG, karte.PYTHON,
        seiten.SEITEN_FASSUNG])
    stand = hashlib.sha256()
    for kennung in (*e.spaces, STUFEN):
        daten = _bytes(speicher.stand_pfad(konfig.repo, kennung))
        stand.update(b"-" if daten is None else hashlib.sha256(daten).digest())
    return {"commits": {r: hb.commits[r] for r in karte._repos_von(hb, list(e.spaces))},
            "einstellungen": hashlib.sha256(einstellungen.encode("ascii")).hexdigest(), "stand": stand.hexdigest()}


def _ablage_heil(konfig: Konfig) -> bool:
    notizen, ausgefallen, _ = seiten.laden(konfig)
    return bool(notizen) and not ausgefallen


def _nichts_zu_tun(konfig: Konfig, e: AufbauEinstellung, hb: Hauptbaum, fenster: bool) -> int | None:
    """Zahl der wartenden Erstlauf-Dateien, wenn dieser Schritt nichts tun kann; sonst None."""
    try:
        merker = json.loads(_merker_pfad(konfig).read_text(encoding="utf-8"))
        wartend = merker["wartend"]
        passt = merker == {**_merker_kopf(konfig, e, hb), "arbeit_uebrig": False, "wartend": wartend}
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if not passt or not isinstance(wartend, int) or (wartend and fenster) or not _ablage_heil(konfig):
        return None
    return wartend


# ---------- Stand-Dateien im Repo ----------

def _schreibt_pfad(konfig: Konfig) -> Path:
    return lokaler_ordner(konfig) / f"aufbau-schreibt-{repo_schluessel(konfig.repo)}.json"


def _zuruecksetzen(repo: Path, summen: Mapping[str, str], melden: Melden) -> bool:
    """Jeden Pfad, dessen Inhalt noch genau die genannte sha256 hat, auf seinen Inhalt in HEAD bringen (dort unbekannte
    loeschen). Alles andere gehoert jemand anderem und bleibt. False, wenn das bei einem Pfad gescheitert ist."""
    geklappt = True
    for rel, summe in summen.items():
        try:
            daten = _bytes(repo / rel)
            if daten is None or hashlib.sha256(daten).hexdigest() != summe:
                continue
            if umschreiben._git(repo, "ls-tree", "--name-only", "HEAD", "--", rel).text.strip():
                umschreiben._git(repo, "checkout", "-q", "HEAD", "--", rel)
            else:
                umschreiben._git(repo, "rm", "--cached", "-q", "--ignore-unmatch", "--", rel)
                (repo / rel).unlink()
        except (OSError, umschreiben.GitFehler) as fehler:
            geklappt = False
            melden(f"Aufbau: {rel} nicht zurückgesetzt ({type(fehler).__name__})")
    return geklappt


def _absturz_heilen(konfig: Konfig, melden: Melden) -> None:
    """Reste eines Schritts, der zwischen Schreiben und Commit abgestuerzt ist, zuruecksetzen; die Marke geht erst weg,
    wenn das geklappt hat."""
    marke = _schreibt_pfad(konfig)
    try:
        roh = json.loads(marke.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return
    except ValueError:
        roh = None
    # nur Pfade im Stand-Ordner: die Marke darf nie eine andere Datei des Repos treffen
    summen = {rel: summe for rel, summe in roh.items() if rel.startswith(f"{speicher.STAND_ORDNER}/")
              and ".." not in rel.split("/") and isinstance(summe, str)} if isinstance(roh, dict) else {}
    melden("Aufbau: der vorige Schritt endete vor dem Commit – seine Stand-Dateien werden zurückgesetzt")
    if _zuruecksetzen(konfig.repo, summen, melden):
        marke.unlink(missing_ok=True)


def _hindernis(konfig: Konfig, pfade: Sequence[str], melden: Melden, *, heilen: bool = False) -> str | None:
    """`kopf` oder `stand_fremd`, wenn der Schritt hier nicht schreiben und committen darf."""
    grund = kopf_pruefen(konfig.repo, konfig.zweig)
    if grund is not None:
        melden(f"Aufbau: {grund} – Stand wird nicht geschrieben")
        return "kopf"
    if heilen:
        _absturz_heilen(konfig, melden)
    fremd = umschreiben.fremde_aenderungen(konfig.repo, pfade)
    if fremd:
        melden(f"Aufbau: nicht committete Änderung an {', '.join(fremd)} – Stand wird nicht geschrieben")
        return "stand_fremd"
    return None


# ---------- Der Schritt ----------

class _Schritt:
    def __init__(self, konfig: Konfig, e: AufbauEinstellung, hb: Hauptbaum, *, jetzt: datetime,
                 laufzeit: Callable[..., Any], budget: Any, zeit_um: Callable[[], bool], melden: Melden) -> None:
        self.konfig, self.e, self.hb, self.jetzt = konfig, e, hb, jetzt
        self.budget, self.zeit_um, self.melden = budget, zeit_um, melden
        self._laufzeit = laufzeit
        self.lauf = _lauf_kennung(konfig, jetzt)
        self.fenster = im_fenster(e, jetzt)
        self.hoechstens = e.je_lauf_fenster if self.fenster else e.je_lauf
        self.aufrufe = 0
        self.abgelehnt: Counter[str] = Counter()
        self.gesperrt = False  # kein Aufruf mehr in diesem Schritt (Budget, Werkzeug, Antwort-Speicher oder Pause)
        self.speicher_geprueft = False  # vor dem ersten Aufruf
        self.speicher_defekt = False  # nicht schreibbar oder nicht lesbar
        self.speicher_unlesbar = False  # ohne die gemerkten Absaetze keine neuen Seiten
        self.bekannt: set[str] = set()  # Schluessel im Antwort-Speicher, beim Beginn des Schritts
        self.gefragte_inhalte: set[str] = set()  # Schluessel, fuer die dieser Schritt eine Antwort gekauft hat
        self._saetze: dict[str, str] = {}  # gekaufte Saetze je Schluessel, auch wenn das Merken gescheitert ist
        self.stoerungen = Stoerungen(konfig, jetzt=jetzt, melden=melden)
        self.uebergangen: set[str] = set()  # Dateien und Stufen, die nach Stoerungen ruhen
        self.gefragte_stufen: set[str] = set()  # in diesem Schritt: kein zweiter Aufruf
        self._texte: dict[str, dict[str, str]] = {}  # gefundene und gekaufte Stufentexte je Speicher-Schluessel
        self.beschrieben = self.aus_speicher = self.n_stufen = 0
        self.abbruch: str | None = None
        self.commit: str | None = None
        self.alt: dict[str, bytes | None] = {}  # Stand-Datei (repo-relativ) -> Bytes vor dem Einlesen
        self.dateien: dict[str, dict[str, Eintrag]] = {}
        self.bereich: dict[str, str] = {}
        self.einheit: dict[str, Einheit] = {}  # heutige Dateien, die beschrieben werden
        self.geaendert: set[str] = set()  # heutige offene Dateien, die schon einmal beschrieben waren
        self.unlesbar = False
        self.stufen_stand = self._laden(STUFEN)

    # ----- Zahlen und Grenzen -----

    def offene(self) -> list[str]:
        return [rel for stand in self.dateien.values() for rel, x in stand.items() if x.zustand == "offen"]

    def ergebnis(self) -> AufbauErgebnis:
        return AufbauErgebnis(
            self.beschrieben, self.aus_speicher, self.n_stufen, len(self.offene()), self.abbruch, self.commit,
            self.aufrufe, dict(sorted(self.abgelehnt.items())), _anzahl(self.dateien, "zurueckgestellt"),
            len(self.zurueckgestellte_stufen()))

    def abbrechen(self, grund: str) -> None:
        self.abbruch = self.abbruch or grund  # der erste Grund zaehlt

    @functools.cached_property
    def tageszahlen(self) -> tuple[int, int] | str:
        return _tageszahlen(self.konfig, self.e.agent, self.budget, self.jetzt)

    def darf_rufen(self, *, erstlauf: bool) -> bool:
        """Erlauben Fenster, Zahl der Aufrufe und Budget jetzt einen Aufruf? Die Zeit prueft der Aufrufer danach."""
        if self.gesperrt or self.aufrufe >= self.hoechstens or (erstlauf and not self.fenster):
            return False
        if isinstance(self.tageszahlen, str):
            self.gesperrt = True
            self.abbrechen(self.tageszahlen)
            return False
        grenze, heute = self.tageszahlen
        if erstlauf and grenze - (heute + self.aufrufe) <= self.e.reserve:
            return False
        if self.stoerungen.pausiert:
            self.gesperrt = True
            self.abbrechen("pause")
            return False
        if not self.speicher_geprueft:
            try:
                speicher.antworten_pruefen(self.konfig)
            except OSError as fehler:  # was sich nicht merken laesst, wird nicht gekauft
                self.speicher_aus(f"Antwort-Speicher nicht schreibbar ({type(fehler).__name__}) – kein Aufruf")
                return False
            try:
                self.stoerungen.speichern()
            except OSError as fehler:  # ohne Bremse kaufte nach einem Fehler jeder Schritt dasselbe neu
                self.speicher_aus(f"Störungs-Datei nicht schreibbar ({type(fehler).__name__}) – kein Aufruf")
                return False
            self.speicher_geprueft = True
        return True

    def speicher_aus(self, was: str, *, unlesbar: bool = False) -> None:
        """Der Antwort-Speicher (oder die Datei seiner Bremse) ist ausgefallen: kein Aufruf mehr, eine Meldung."""
        if not self.speicher_defekt:
            self.melden(f"Aufbau: {was}")
        self.speicher_defekt = self.gesperrt = True
        self.speicher_unlesbar = self.speicher_unlesbar or unlesbar
        self.abbrechen("speicher")

    def nicht_gemerkt(self, fehler: OSError) -> None:
        """Eine Antwort ist bezahlt, steht aber nicht im Speicher. Ohne Pause kaufte jeder Schritt sie neu."""
        self.speicher_aus(f"Antwort-Speicher nicht schreibbar, Antwort nicht gemerkt ({type(fehler).__name__})")
        self.stoerungen.pause_beginnen("speicher")

    def ruht(self, name: str, fingerabdruck: str | None) -> bool:
        if not self.stoerungen.ruht(name, fingerabdruck):
            return False
        self.uebergangen.add(name)
        return True

    def zeit_vorbei(self) -> bool:
        if self.zeit_um():
            self.abbrechen("zeit")
            return True
        return False

    def laufzeit(self, *args: Any, **kwargs: Any) -> Any:
        """Der echte Modellbefehl, gezaehlt."""
        self.aufrufe += 1
        return self._laufzeit(*args, **kwargs)

    def angenommen(self, name: str, fingerabdruck: str | None, grund: str, aus_speicher: bool) -> bool:
        """False, wenn die Anfrage am Budget, am Antwort-Speicher oder am Werkzeug gescheitert ist: Abbruch, aber kein
        Fehlversuch."""
        if grund == "ok" or grund.startswith(FEHLVERSUCH):
            if grund != "ok":
                self.abgelehnt[grund] += 1
            self.stoerungen.geantwortet(
                name, aufruf_gelungen=grund == "ok" and not aus_speicher and not self.speicher_defekt)
            return True
        if grund.startswith("speicher:"):
            self.speicher_aus(f"Antwort-Speicher nicht lesbar ({grund.removeprefix('speicher:')})", unlesbar=True)
            return False
        self.gesperrt = True
        if grund.startswith("budget:"):
            self.abbrechen("budget")
        else:
            self.abbrechen(f"aufruf:{grund}")
            self.stoerungen.merken(name, fingerabdruck)
        return False

    # ----- Einlesen -----

    def _laden(self, kennung: str) -> dict[str, Eintrag]:
        self.alt[_stand_rel(kennung)] = _bytes(speicher.stand_pfad(self.konfig.repo, kennung))
        return _freigegeben(speicher.stand_laden(self.konfig.repo, kennung))

    def abgleichen(self) -> None:
        punkte: list[Pruefpunkt] = []
        for space in self.e.spaces:
            wurzel = self.hb.konfig.spaces[space].wurzel
            stand = self.dateien[space] = self._laden(space)
            bisher = set(stand)
            heute = einheiten(self.hb.wurzel, space, wurzel, self.e, ausschluss_namen=self.konfig.ausschluss_namen,
                              ausschluss_pfade=self.konfig.ausschluss_pfade)
            abgleich = speicher.abgleichen(stand, heute, baum_leer=not heute)
            self.einheit.update({x.rel: x for x in heute if x.ausnahme is None})
            self.geaendert |= {rel for rel in abgleich.offen if rel in self.einheit
                               and (stand[rel].kurz or rel in abgleich.war_fertig)}
            self.bereich.update(_bereiche(stand, heute, wurzel))
            if abgleich.pruefpunkt is not None and bisher:
                fehlend = len(bisher - {x.rel for x in heute})
                punkte.append(Pruefpunkt(abgleich.pruefpunkt, f"Space {space}: {fehlend} von {len(bisher)} bisherigen "
                                         "Dateien fehlen am Bezugszweig; nichts entfernt"))
        if punkte:
            pruefliste_ergaenzen(self.konfig, punkte, [], voll=False, lauf=self.lauf)

    # ----- Dateien -----

    def _satz(self, merkmal: str) -> str | None:
        """Satz einer Datei, in diesem Schritt gekauft oder aus dem Antwort-Speicher."""
        if merkmal not in self._saetze and merkmal in self.bekannt:
            try:
                return speicher.antwort_holen(self.konfig, merkmal)
            except OSError as fehler:
                self.speicher_aus(f"Antwort-Speicher nicht lesbar ({type(fehler).__name__})", unlesbar=True)
        return self._saetze.get(merkmal)

    def beschreiben(self, aufrufe: _Aufrufe, *, gestoerte: bool) -> None:
        """Offene Dateien beschreiben: entweder die gesunden oder die mit einer Stoerung im letzten Versuch."""
        stand_von = {rel: stand for stand in self.dateien.values() for rel in stand}
        # ein offener Eintrag ohne heutige Datei (Entfernen-Sperre) wird uebergangen
        offen = [rel for rel in self.offene() if rel in self.einheit
                 and self.stoerungen.gestoert(rel, self.einheit[rel].fingerabdruck) == gestoerte]
        platz = {space: i for i, space in enumerate(self.e.spaces)}
        rang = {rel: platz[space] for space, stand in self.dateien.items() for rel in stand}
        for rel in baum.ordnen(offen, self.geaendert, aufrufe.eingehend, rang):
            einheit = self.einheit[rel]
            merkmal = speicher.schluessel("datei", einheit.fingerabdruck or "")
            satz = self._satz(merkmal)
            if satz is None and (merkmal in self.gefragte_inhalte or self.ruht(rel, einheit.fingerabdruck)
                                 or not self.darf_rufen(erstlauf=rel not in self.geaendert)):
                continue
            if self.zeit_vorbei():
                return
            alt = stand_von[rel][rel]
            try:
                inhalt = (self.hb.wurzel / rel).read_bytes().decode("utf-8")
            except (OSError, UnicodeDecodeError) as fehler:  # kein Aufruf, kein Fehlversuch: naechster Schritt
                self.unlesbar = True
                self.melden(f"Aufbau: {rel} nicht lesbar ({type(fehler).__name__})")
                continue
            kurz, grund, aus_speicher = (satz, "ok", True) if satz is not None else beschreiber.beschreiben(
                einheit, inhalt, self.konfig, self.e, ruft=aufrufe.ruft(rel), wird_gerufen=aufrufe.wird_gerufen(rel),
                symbol_zeilen=aufrufe.symbol_zeilen.get(rel, ()), kurz_alt=alt.kurz, laufzeit=self.laufzeit,
                budget=self.budget, jetzt=self.jetzt, nicht_gemerkt=self.nicht_gemerkt)
            if not aus_speicher:
                self.gefragte_inhalte.add(merkmal)
            if not self.angenommen(rel, einheit.fingerabdruck, grund, aus_speicher):
                continue
            if kurz is None:
                stand_von[rel][rel] = _gescheitert(alt, einheit.fingerabdruck, grund)
                continue
            self._saetze[merkmal] = kurz
            self.aus_speicher += aus_speicher
            self.beschrieben += not aus_speicher
            stand_von[rel][rel] = Eintrag("fertig", einheit.fingerabdruck, kurz, self.lauf,
                                          self.hb.commits[_repo_der_datei(self.hb.commits, rel)])

    # ----- Stufen -----

    def stufen(self) -> list[baum.Stufe]:
        return baum.stufen(self.dateien, self.bereich, self.stufen_stand)

    def zurueckgestellte_stufen(self) -> list[str]:
        return _zurueckgestellte_stufen(self.stufen(), self.stufen_stand)

    def _stufentext(self, fingerabdruck: str | None) -> dict[str, str] | None:
        """`{"kurz", "text"}` einer Stufe, in diesem Schritt gekauft oder aus dem Antwort-Speicher."""
        return self._text_holen(speicher.schluessel("stufe", fingerabdruck or ""))

    def _text_holen(self, merkmal: str) -> dict[str, str] | None:
        if merkmal not in self._texte:
            try:
                roh = speicher.antwort_holen(self.konfig, merkmal)
            except OSError as fehler:
                self.speicher_aus(f"Antwort-Speicher nicht lesbar ({type(fehler).__name__})", unlesbar=True)
                return None
            text = beschreiber.antwort_lesen(roh, {"kurz", "text"})[0] if roh is not None else None
            if text is None:
                return None
            self._texte[merkmal] = text
        return self._texte[merkmal]

    def faellig(self, stufe: baum.Stufe) -> bool:
        x = self.stufen_stand.get(stufe.kennung)
        if x is None or x.fingerabdruck != stufe.fingerabdruck:
            return True
        return x.zustand != "zurueckgestellt" and (
            x.zustand != "fertig" or self._stufentext(stufe.fingerabdruck) is None)

    def faellige(self) -> list[baum.Stufe]:
        """Faellige Stufen, unter denen nichts mehr offen oder faellig ist. Zurueckgestelltes, Ausgenommenes, Ruhendes
        und Eintraege ohne heutige Datei halten nichts auf."""
        wartend: set[str] = set()
        for space, stand in self.dateien.items():
            for rel, x in stand.items():
                if x.zustand == "offen" and rel in self.einheit and not self.stoerungen.ruht(rel, x.fingerabdruck):
                    wartend |= {f"bereich:{space}/{self.bereich[rel]}", f"space:{space}", "system"}
        faellig = [s for s in self.stufen() if self.faellig(s)]
        for s in faellig:
            if s.art == "system" or self.stoerungen.ruht(s.kennung, s.fingerabdruck):
                continue
            wartend.add("system")
            if s.art == "bereich":  # ein Bereich ist genau ein Ordnername, der Space darf `/` enthalten
                wartend.add(f"space:{s.kennung.removeprefix('bereich:').rpartition('/')[0]}")
        return [s for s in faellig if s.kennung not in wartend]

    def stufen_schreiben(self, aufrufe: _Aufrufe, *, gestoerte: bool) -> None:
        """Faellige Stufen schreiben, von unten nach oben; ohne `gestoerte` nur die gesunden."""
        for art in ("bereich", "space", "system"):
            # je Ebene neu gerechnet: eine neue Kurzfassung darunter aendert den Fingerabdruck
            for stufe in self.faellige():
                name, fingerabdruck = stufe.kennung, stufe.fingerabdruck
                if stufe.art != art or (not gestoerte and self.stoerungen.gestoert(name, fingerabdruck)):
                    continue
                if self._stufentext(fingerabdruck) is None and (
                        name in self.gefragte_stufen or self.ruht(name, fingerabdruck)
                        or not self.darf_rufen(erstlauf=False)):
                    continue
                if self.zeit_vorbei():
                    return
                alt = self.stufen_stand.get(name) or Eintrag("offen")
                antwort, grund, aus_speicher = baum.stufe_schreiben(
                    stufe, aufrufe.kanten(stufe, self.bereich), self._alter_text(name, alt), self.konfig, self.e,
                    laufzeit=self.laufzeit, budget=self.budget, jetzt=self.jetzt, nicht_gemerkt=self.nicht_gemerkt)
                if not aus_speicher:
                    self.gefragte_stufen.add(name)
                if not self.angenommen(name, fingerabdruck, grund, aus_speicher):
                    continue
                if antwort is None:
                    self._text_aufheben(name, alt)
                    self.stufen_stand[name] = _gescheitert(alt, fingerabdruck, grund)
                    continue
                self.n_stufen += 1
                # auch wenn das Merken gescheitert ist: die Seiten nehmen den Text, und die Stufe ist nicht mehr faellig
                self._texte[speicher.schluessel("stufe", fingerabdruck)] = antwort
                self.stufen_stand[name] = Eintrag("fertig", fingerabdruck, antwort["kurz"], self.lauf)

    def _text_aufheben(self, kennung: str, alt: Eintrag) -> None:
        """Vor dem ersten Fehlversuch den letzten guten Text unter der Kennung der Stufe merken: danach steht im Stand
        der Fingerabdruck, an dem sie scheitert, und ueber ihn ist der Text nicht mehr zu finden."""
        text = self._stufentext(alt.fingerabdruck)
        if text is None:
            return
        merkmal = speicher.schluessel(LETZTER_TEXT, kennung)
        self._texte[merkmal] = text
        try:
            speicher.antwort_merken(self.konfig, merkmal, json.dumps(text, ensure_ascii=False, sort_keys=True))
        except OSError as fehler:
            self.nicht_gemerkt(fehler)

    def _alter_text(self, kennung: str, x: Eintrag) -> dict[str, str]:
        """Letzte gute Fassung einer Stufe, auch nach Fehlversuchen."""
        return (self._stufentext(x.fingerabdruck) or self._text_holen(speicher.schluessel(LETZTER_TEXT, kennung))
                or ({"kurz": x.kurz} if x.kurz else {}))

    # ----- Seiten -----

    def seiten_ablegen(self, graph: Graph, karten_hinweis: str) -> None:
        """Seiten aus dem Stand bauen und ablegen. Scheitert das, bleibt der Commit gueltig; der Abbruch verhindert den
        fruehen Ausstieg, bis ein Schritt sie ohne Aufruf nachgeholt hat."""
        try:
            self._seiten_ablegen(graph, karten_hinweis)
        except Exception as fehler:  # noqa: BLE001 - jeder Fehler wird zum Grund
            self.melden(f"Aufbau: Seiten nicht abgelegt ({karte._grund(fehler)})")
            self.abbrechen("seiten")
            self.stoerungen.pause_beginnen("seiten")

    def _seiten_ablegen(self, graph: Graph, karten_hinweis: str) -> None:
        texte = {s.kennung: self._alter_text(s.kennung, self.stufen_stand[s.kennung]) for s in self.stufen()
                 if s.kennung in self.stufen_stand}
        if self.speicher_unlesbar:  # sonst verloeren die abgelegten Seiten ihre Absaetze
            return
        allgemein, je_space = _seiten_staende(self.e, self.hb, karten_hinweis)
        notizen = seiten.bauen(
            self.dateien, self.bereich, texte, graph, stand_hinweis=allgemein, stand_je_space=je_space,
            wurzeln={s: self.hb.konfig.spaces[s].wurzel for s in self.e.spaces}, ordner=self.konfig.rowboat_notizen,
            nicht_erfasst={s: nicht_erfasst(
                self.hb.wurzel, self.hb.konfig.spaces[s].wurzel, self.e, ausschluss_namen=self.konfig.ausschluss_namen,
                ausschluss_pfade=self.konfig.ausschluss_pfade) for s in self.e.spaces})
        hinweise = _repo_hinweise(self.e, self.hb)
        zusatz = UNVOLLSTAENDIG if karten_hinweis.endswith(UNVOLLSTAENDIG) else ""
        zustand = seiten.zustand_zeilen(self.dateien, {r: _abweichung(self.konfig, self.e, r) for r in hinweise},
                                        self.zurueckgestellte_stufen())
        zustand += [f"- Dokumentierter Stand {seiten._maskiert(r) or seiten.AUSSEN}: {hinweise[r]}{zusatz}"
                    for r in sorted(hinweise)]
        if self.e.ausschluss_pfade:
            ausgelassen = ", ".join(map(seiten._maskiert, sorted(self.e.ausschluss_pfade)))
            zustand.append(f"- Ausgelassen, nicht beschrieben: {ausgelassen}")
        seiten.ablegen(self.konfig, notizen, zustand)
        self.stoerungen.gelungen("seiten")

    # ----- Commit -----

    def committen(self) -> None:
        """Die geaenderten Stand-Dateien schreiben und genau sie committen; bei jedem Fehler bleibt nichts liegen."""
        hindernis = _hindernis(self.konfig, list(self.alt), self.melden)  # seit dem Beginn des Schritts neu?
        if hindernis is not None:
            self.abbrechen(hindernis)
            return
        neu = {_stand_rel(k): speicher.stand_text(x) for k, x in ((STUFEN, self.stufen_stand), *self.dateien.items())}
        # ein Checkout mit `core.autocrlf` hat CRLF, der committete Inhalt ist trotzdem derselbe
        geaendert = {rel: text for rel, text in neu.items()
                     if text.encode("utf-8") != (self.alt[rel] or b"").replace(b"\r\n", b"\n")}
        if not geaendert:
            return
        summen = {rel: hashlib.sha256(text.encode("utf-8")).hexdigest() for rel, text in geaendert.items()}
        marke = _schreibt_pfad(self.konfig)
        try:
            _atomar(marke, json.dumps(summen, ensure_ascii=False, indent=1, sort_keys=True) + "\n")
            for rel, text in geaendert.items():
                umschreiben.schreiben(self.konfig.repo, rel, text, erwartet_alt=self.alt[rel] or b"")
            self.commit = umschreiben.committen(
                self.konfig.repo, list(geaendert),
                f"docs(selbstdoku): {self.beschrieben + self.aus_speicher} Dateien beschrieben, "
                f"{len(self.offene())} offen", erwartet=summen)
        except BaseException as fehler:
            if _zuruecksetzen(self.konfig.repo, summen, self.melden):
                marke.unlink(missing_ok=True)
            if not isinstance(fehler, Exception):
                raise
            if isinstance(fehler, umschreiben.CommitUnbestaetigt) and fehler.dateien_ok:
                self.commit = fehler.sha
            self.melden(f"Aufbau: Commit gescheitert ({karte._grund(fehler)}) – Stand auf dem committeten Inhalt")
            self.abbrechen("commit")
            self.stoerungen.pause_beginnen("commit")
        else:
            marke.unlink(missing_ok=True)
            self.stoerungen.gelungen("commit")

    # ----- Ablauf -----

    def laufen(self) -> None:
        # ab hier gilt der alte Merker nicht mehr: nach einem Absturz soll der naechste Schritt nicht frueh aussteigen
        _merker_pfad(self.konfig).unlink(missing_ok=True)
        self.abgleichen()
        try:
            self.bekannt = set(speicher.antwort_schluessel(self.konfig))
        except OSError as fehler:  # jede bezahlte Antwort gaelte sonst als nie gekauft
            self.speicher_aus(f"Antwort-Speicher nicht lesbar ({type(fehler).__name__}) – kein Schritt", unlesbar=True)
            return
        graph, hinweis = karte.karte(self.konfig, self.e, self.hb, melden=self.melden)
        aufrufe = _Aufrufe(graph)
        for gestoerte in (False, True):  # was zuletzt gestoert war, erst nach allem Gesunden
            for arbeit in (self.beschreiben, self.stufen_schreiben):
                if self.abbruch != "zeit":
                    arbeit(aufrufe, gestoerte=gestoerte)
        if self.uebergangen:
            namen = ", ".join(sorted(self.uebergangen))
            self.melden(f"Aufbau: nach wiederholter Störung 24 Stunden übergangen: {namen}")
        self.committen()
        self.seiten_ablegen(graph, hinweis)
        self._merken()

    def _merken(self) -> None:
        offen = self.offene()
        uebrig = (self.abbruch is not None or self.unlesbar or any(rel in self.geaendert for rel in offen)
                  or bool(self.faellige()))
        _atomar(_merker_pfad(self.konfig), json.dumps(
            {**_merker_kopf(self.konfig, self.e, self.hb), "arbeit_uebrig": uebrig, "wartend": len(offen)},
            ensure_ascii=False, indent=1, sort_keys=True) + "\n")


def _bereiche(stand: Mapping[str, Eintrag], heute: Sequence[Einheit], wurzel: str) -> dict[str, str]:
    """Datei -> Bereich fuer alle heutigen Dateien und jeden Eintrag im Stand, der unter der Wurzel liegt."""
    aus = {x.rel: x.bereich for x in heute}
    for rel in stand.keys() - aus.keys():
        try:
            aus[rel] = bereich_von(rel, wurzel)
        except ValueError:  # die Wurzel des Space wurde verlegt
            pass
    return aus


def _freigegeben(stand: dict[str, Eintrag]) -> dict[str, Eintrag]:
    """Derselbe Stand; was an einer strengeren Regel als der heutigen gescheitert ist (`grund_ueberholt`), steht wieder
    offen und zaehlt von vorn. Alles andere Zurueckgestellte wartet weiter auf einen neuen Fingerabdruck."""
    for name, x in stand.items():
        if x.zustand == "zurueckgestellt" and beschreiber.grund_ueberholt(x.grund):
            stand[name] = dataclasses.replace(x, zustand="offen", grund=None, fehlversuche=0)
    return stand


def _gescheitert(alt: Eintrag, fingerabdruck: str | None, grund: str) -> Eintrag:
    """Fehlversuch zaehlen; ein neuer Fingerabdruck beginnt von vorn. Der dritte stellt zurueck."""
    versuche = (alt.fehlversuche if alt.fingerabdruck == fingerabdruck else 0) + 1
    return dataclasses.replace(
        alt, zustand="zurueckgestellt" if versuche >= MAX_FEHLVERSUCHE else "offen", fingerabdruck=fingerabdruck,
        grund=grund, fehlversuche=versuche)


def _anzahl(dateien: Mapping[str, Mapping[str, Eintrag]], zustand: str) -> int:
    return sum(x.zustand == zustand for x in chain.from_iterable(stand.values() for stand in dateien.values()))


def _zurueckgestellte_stufen(stufen: Sequence[baum.Stufe], stand: Mapping[str, Eintrag]) -> list[str]:
    """Kennungen der heutigen Stufen, die nach drei Fehlversuchen am heutigen Fingerabdruck liegen bleiben."""
    return [s.kennung for s in stufen if (x := stand.get(s.kennung)) is not None and x.zustand == "zurueckgestellt"
            and x.fingerabdruck == s.fingerabdruck]


def _ohne_arbeit(konfig: Konfig, e: AufbauEinstellung, abbruch: str | None, offen: int | None = None
                 ) -> AufbauErgebnis:
    """Ergebnis eines Schritts, der vor dem Einlesen endet, mit den Zahlen aus dem Stand im Repo."""
    dateien = {s: speicher.stand_laden(konfig.repo, s) for s in e.spaces}
    bereich: dict[str, str] = {}
    for space, stand in dateien.items():
        bereich.update(_bereiche(stand, (), konfig.spaces[space].wurzel))
    stufen_stand = speicher.stand_laden(konfig.repo, STUFEN)
    stufen = _zurueckgestellte_stufen(baum.stufen(dateien, bereich, stufen_stand), stufen_stand)
    return AufbauErgebnis(0, 0, 0, _anzahl(dateien, "offen") if offen is None else offen, abbruch, None,
                          zurueckgestellt_dateien=_anzahl(dateien, "zurueckgestellt"),
                          zurueckgestellt_stufen=len(stufen))


def schritt(konfig: Konfig, *, jetzt: datetime, laufzeit: Callable[..., Any] = subprocess.run, budget: Any = None,
            uhr: Callable[[], float] = time.monotonic, melden: Melden | None = None) -> AufbauErgebnis:
    """Ein Aufbau-Schritt (siehe Moduldoku); wirft nie. `laufzeit` fuehrt nur den Modellbefehl aus; die Vorgabe
    wird durch `run_mit_baumende` ersetzt, denn unter Windows wartet `subprocess.run` nach seiner Zeitgrenze unbegrenzt
    auf Enkel, die die Ausgabe offen halten. `budget` None laedt den Budget-Waechter wie `judge.abo_aufruf`, `uhr` misst die
    Zeitgrenze."""
    if laufzeit is subprocess.run:
        laufzeit = run_mit_baumende
    melden = _leise(melden)
    lauf: _Schritt | None = None
    try:
        e = einstellung(konfig)
        if not e.aktiv:
            return AufbauErgebnis(0, 0, 0, 0, None, None)
        konfig = fuer_aufbau(konfig)
        start = uhr()
        for space in e.spaces:
            if space not in konfig.spaces:
                melden(f"Aufbau: Space {space} ist nicht konfiguriert – übergangen")
        e = dataclasses.replace(e, spaces=tuple(s for s in dict.fromkeys(e.spaces) if s in konfig.spaces))
        if not e.spaces:
            melden("Aufbau: kein konfigurierter Space in doku.aufbau.spaces; Abbruch: kein_space")
            return AufbauErgebnis(0, 0, 0, 0, "kein_space", None)
        hindernis = _hindernis(konfig, [_stand_rel(k) for k in (*e.spaces, STUFEN)], melden, heilen=True)
        if hindernis is not None:  # was nicht gespeichert werden kann, wird auch nicht gekauft
            return _ohne_arbeit(konfig, e, hindernis)
        try:
            hb = hauptbaum.bereitstellen(konfig, jetzt=jetzt, spaces=e.spaces)
        except (messbaum.MessbaumFehler, OSError) as fehler:
            grund = fehler.grund if isinstance(fehler, messbaum.MessbaumFehler) else type(fehler).__name__
            melden(f"Aufbau: Hauptbaum nicht bereit ({karte._grund(fehler)})")
            return _ohne_arbeit(konfig, e, f"hauptbaum:{karte.schwaerzen(grund)[:MAX_GRUND]}")
        wartend = _nichts_zu_tun(konfig, e, hb, im_fenster(e, jetzt))
        if wartend is not None:
            return _ohne_arbeit(konfig, e, None, wartend)
        if karte.bau_noetig(konfig, e, hb):
            frei = karte.freier_speicher_mb()
            if frei is not None and frei < karte.MIN_FREI_MB:
                melden(f"Aufbau: nur {frei} MB Arbeitsspeicher frei, für den Bau der Karte sollen es "
                       f"{karte.MIN_FREI_MB} sein – nächster Schritt")
                return _ohne_arbeit(konfig, e, "speicher_knapp")
        lauf = _Schritt(konfig, e, hb, jetzt=jetzt, laufzeit=laufzeit, budget=budget,
                        zeit_um=lambda: uhr() - start >= ZEITGRENZE_S, melden=melden)
        lauf.laufen()
        erg = lauf.ergebnis()
        melden(erg.zeile())
        return erg
    except Exception as fehler:  # noqa: BLE001 - nichts wirft aus dem Aufbau-Schritt in den Tick
        melden(f"Aufbau: {karte._grund(fehler)}")
        bisher = lauf.ergebnis() if lauf is not None else AufbauErgebnis(0, 0, 0, 0, None, None)
        erg = dataclasses.replace(bisher, abbruch=f"fehler:{type(fehler).__name__}")
        if lauf is not None:  # was bis dahin bezahlt wurde, soll zu sehen sein
            melden(erg.zeile())
        return erg


# ---------- Status (nur lesend) ----------

def _vorhandener_baum(konfig: Konfig, e: AufbauEinstellung) -> Hauptbaum | None:
    """Der Hauptbaum, wie ihn der letzte Schritt hinterlassen hat; None, wenn es noch keinen gibt."""
    wurzel = hauptbaum._wurzel(konfig)
    commits = messbaum._zustand_lesen(wurzel.with_name(f"{wurzel.name}.json")).get("commits")
    if not (wurzel / ".git").is_file() or not isinstance(commits, dict) or not commits.get(""):
        return None
    zweige = dict(e.zweige)
    quelle = {r: "zweig" if r in zweige else "hauptzweig" if _bezug(e, r, konfig.repo / r) else "head" for r in commits}
    return Hauptbaum(dataclasses.replace(konfig, repo=wurzel), wurzel, {str(r): str(c) for r, c in commits.items()},
                     quelle, False, tuple(sorted(zweige.items())))


def _status_hinweis(konfig: Konfig, e: AufbauEinstellung, hb: Hauptbaum, repo: str, hinweis: str) -> str:
    """Der Hinweis, mit Zusatz, wenn der Baum nicht auf dem hier bekannten Stand des Bezugszweigs steht."""
    checkout = konfig.repo / repo
    bezug = _bezug(e, repo, checkout)
    try:
        ziel = hauptbaum._commit(checkout, f"{hauptbaum.FERN}{bezug}" if bezug else "HEAD", 30)
    except messbaum.MessbaumFehler:
        ziel = None
    return hinweis if ziel == hb.commits[repo] else f"{hinweis}, Messbaum steht woanders"


def status(konfig: Konfig, e: AufbauEinstellung, *, jetzt: datetime, budget: Any = None) -> dict[str, object]:
    """Zahlen je Space, Zurueckgestelltes, Ruhendes, Pause, Budget heute und Stand des Hauptbaums. Holt und schreibt
    nichts, ruft kein Modell und braucht keine Sperre. Jeder Space aus `e.spaces` muss konfiguriert sein."""
    konfig = fuer_aufbau(konfig)
    hb = _vorhandener_baum(konfig, e)
    stoerungen = Stoerungen(konfig, jetzt=jetzt, melden=lambda _zeile: None)  # liest nur
    dateien: dict[str, dict[str, Eintrag]] = {}
    bereich: dict[str, str] = {}
    for space in dict.fromkeys(e.spaces):
        stand = dateien[space] = _freigegeben(speicher.stand_laden(konfig.repo, space))
        heute: list[Einheit] = []
        if hb is not None:  # nur im Speicher: so saehe der Stand nach dem naechsten Abgleich aus
            heute = list(einheiten(hb.wurzel, space, konfig.spaces[space].wurzel, e,
                                   ausschluss_namen=konfig.ausschluss_namen, ausschluss_pfade=konfig.ausschluss_pfade))
            speicher.abgleichen(stand, heute, baum_leer=not heute)
        bereich.update(_bereiche(stand, heute, konfig.spaces[space].wurzel))
    stufen_stand = _freigegeben(speicher.stand_laden(konfig.repo, STUFEN))
    stufen = baum.stufen(dateien, bereich, stufen_stand)
    ruhende_stufen = [s.kennung for s in stufen if stoerungen.ruht(s.kennung, s.fingerabdruck)]
    zeilen: list[dict[str, object]] = []
    ruhend = len(ruhende_stufen)
    for space, stand in dateien.items():
        zahl = Counter(x.zustand for x in stand.values())
        ruhende = sum(x.zustand == "offen" and stoerungen.ruht(rel, x.fingerabdruck) for rel, x in stand.items())
        ruhend += ruhende
        zeilen.append({"space": space, "gesamt": len(stand),
                       **{z: zahl[z] for z in ("fertig", "offen", "ausgenommen", "zurueckgestellt")},
                       "abdeckung": seiten.abdeckung(stand.values()),
                       # der Name eines Space darf `/` enthalten, der eines Bereichs nicht
                       "ruhend": ruhende + sum(k == f"space:{space}" or k.rpartition("/")[0] == f"bereich:{space}"
                                               for k in ruhende_stufen),
                       "gruende": dict(sorted(Counter(x.grund or "ohne Grund" for x in stand.values()
                                                      if x.zustand == "zurueckgestellt").items()))})
    zurueckgestellt = _zurueckgestellte_stufen(stufen, stufen_stand)
    pause_bis = stoerungen.pause_bis
    zahlen = _tageszahlen(konfig, e.agent, budget, jetzt)
    return {
        "spaces": zeilen,
        "zurueckgestellt": {"dateien": _anzahl(dateien, "zurueckgestellt"), "stufen": len(zurueckgestellt),
                            "kennungen": zurueckgestellt[:MAX_KENNUNGEN]},
        "ruhend": ruhend,
        "pause_bis": pause_bis.isoformat() if pause_bis is not None else None,
        "budget": None if isinstance(zahlen, str) else {"agent": e.agent, "grenze": zahlen[0], "heute": zahlen[1]},
        "stand": {} if hb is None else {
            repo: _status_hinweis(konfig, e, hb, repo, hinweis) for repo, hinweis in _repo_hinweise(e, hb).items()},
        "aktiv": e.aktiv,
    }
