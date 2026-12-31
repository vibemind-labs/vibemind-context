"""Karte (Graph) fuer den Aufbau-Schritt, gebaut am Hauptbaum (Selbstdoku Stufe 1).

Derselbe Bau wie im Tick (`tick._Lauf._voll`): SQL-Definitionen, Manifeste, `bauen.graph_bauen`, Belegzeilen und
Ereignisse, aber aus dem Hauptbaum und nur fuer die Spaces des Aufbau-Schritts. Ketten, Dienste und die uebrigen Spaces
kommen aus dem im Hauptbaum committeten `docs/graph/graph.json` (so rekonstruiert auch der Loop ohne Vollgraph); fehlt
es, enthaelt die Karte nur die gebauten Spaces. Danach bleibt nur, was belegt ist (`belegt`), auch in der Karte des
Loops, wenn sie einspringt.

Die Karte liegt nur lokal: `aufbau-karte-<hash>.json` im lokalen Ordner des Loops. Der Hash deckt die Space-Liste, den
Commit und den eingestellten Zweig jedes Repos, in dem einer dieser Spaces liegt oder das in einem dieser Spaces liegt,
den Inhalt des Basis-Graphs, die Python-Version und `KARTEN_FASSUNG`; andere Commits im aeusseren Repo (auch die des Loops) bauen nicht neu.
Es bleibt nur die zuletzt gebaute. Aufrufer halten die Sperre des Loops.
"""

from __future__ import annotations

import ctypes
import hashlib
import json
import sys
from collections import Counter
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .. import bauen, korpus, render_ketten
from ..extraktoren import ereignisse as ereignisse_ex
from ..extraktoren import sql as sql_ex
from ..graph import Graph, mit_schlank
from ..konfig import Konfig
from ..schluessel import schwaerzen
from ..schreibvorgang import GRAPH_JSON, SUBMODUL
from ..stand import lokaler_ordner, stand_laden, vollgraph_laden
from . import belegt
from .einstellung import AufbauEinstellung
from .hauptbaum import Hauptbaum, repo_der_wurzel, repos_der_wurzeln

__all__ = ["MIN_FREI_MB", "Bau", "bau_noetig", "freier_speicher_mb", "karte", "neu_bauen", "speicher_spitze_mb"]

DATEI = "aufbau-karte-"
KARTEN_FASSUNG = "3"  # von Hand erhoehen, wenn sich die Ausgabe der Extraktoren oder der Schluessel aendert
PYTHON = f"{sys.version_info[0]}.{sys.version_info[1]}"  # neuere Schreibweisen liest erst ein neueres `ast`
KEINE_KARTE = "keine Karte verfügbar"
MIN_FREI_MB = 1800  # darunter kein Bau: mit 26 Spaces braucht er rund 750 MB, und der PC hat noch anderes zu tun
MAX_GRUND = 200


@dataclass(frozen=True)
class Bau:
    """Am Hauptbaum gebaute Karte. `fehler`: Pruefpunkte `*_fehler` des Baus je Art; ein gescheiterter Extraktor bricht
    ihn nicht ab, der Karte fehlen dann seine Knoten und Kanten."""

    graph: Graph
    hinweis: str
    fehler: Mapping[str, int]

    @property
    def fehlerpunkte(self) -> int:
        return sum(self.fehler.values())

    @property
    def meldung(self) -> str | None:
        """Eine Zeile zu den Fehlerpunkten; None bei einer vollstaendigen Karte."""
        if not self.fehler:
            return None
        return f"Karte: {self.fehlerpunkte} Fehlerpunkt(e) beim Bau ({', '.join(sorted(self.fehler))}) – unvollständig"


def _repo_von(hb: Hauptbaum, space: str) -> str:
    """Innerstes Repo (repo-relativ, "" = aussen), in dem die Wurzel des Space liegt."""
    return repo_der_wurzel(hb.commits, hb.konfig.spaces[space].wurzel)


def _repos_von(hb: Hauptbaum, spaces: list[str]) -> list[str]:
    """Repos, deren Dateien in die Karte dieser Spaces eingehen: je Space das Repo seiner Wurzel und alle darunter."""
    return sorted(repos_der_wurzeln(hb.commits, [hb.konfig.spaces[n].wurzel for n in spaces]))


def _pfad(konfig: Konfig, e: AufbauEinstellung, hb: Hauptbaum) -> Path:
    spaces = sorted(set(e.spaces))
    repos = _repos_von(hb, spaces)
    basis = hb.wurzel / GRAPH_JSON
    schluessel = json.dumps({
        "fassung": KARTEN_FASSUNG, "python": PYTHON, "spaces": spaces,
        "commits": {r: hb.commits[r] for r in repos},
        "zweige": {r: z for r, z in hb.zweige if r in repos},
        "wurzeln": {n: hb.konfig.spaces[n].wurzel for n in spaces},
        "ausschluss": [sorted(hb.konfig.ausschluss_namen), sorted(hb.konfig.ausschluss_pfade)],
        "basis": hashlib.sha256(basis.read_bytes()).hexdigest() if basis.is_file() else "fehlt",
    }, sort_keys=True)
    return lokaler_ordner(konfig) / f"{DATEI}{hashlib.sha256(schluessel.encode('utf-8')).hexdigest()[:12]}.json"


def _als_bau(graph: Graph, fehler: Mapping[str, int], e: AufbauEinstellung, hb: Hauptbaum) -> Bau:
    """Der Hinweis nennt den Stand des Repos, in dem der erste Space liegt (ohne Space: aussen)."""
    repo = _repo_von(hb, e.spaces[0]) if e.spaces else ""
    zweig = dict(hb.zweige).get(repo)
    art = f"Zweig {zweig}" if zweig else "Hauptzweig" if hb.quelle.get(repo) == "hauptzweig" else "HEAD"
    return Bau(graph, f"{art} {hb.commits[repo][:7]}{', unvollständig' if fehler else ''}", fehler)


def _belegen(graph: Graph, konfig: Konfig, spaces: Sequence[str], sql_defs: Collection[str]) -> None:
    belegt.aufrufe_belegen(graph, konfig, spaces)
    belegt.tabellen_belegen(graph, sql_defs)
    belegt.routen_ergaenzen(graph, konfig, spaces)


def _bauen(e: AufbauEinstellung, hb: Hauptbaum) -> tuple[Graph, dict[str, int]]:
    """(Graph, Zahl der `*_fehler`-Pruefpunkte je Art)."""
    mess = hb.konfig
    spaces = sorted(set(e.spaces))
    unbekannt = [n for n in spaces if n not in mess.spaces]
    if unbekannt:
        raise bauen.BauFehler(f"Space nicht konfiguriert: {', '.join(unbekannt)}")
    datei = hb.wurzel / GRAPH_JSON
    basis = Graph.laden(datei) if datei.is_file() else None
    sql_defs = sql_ex.sql_definitionen(mess)[0]
    manifeste = {n: korpus.manifest_bauen(mess.spaces[n], mess, hb.commits[_repo_von(hb, n)])
                 for n in spaces}
    graph, punkte = bauen.graph_bauen(mess, spaces, basis, manifeste, sql_defs=sql_defs,
                                      commit_aussen=hb.commits[""], commit_sub=hb.commits.get(SUBMODUL, ""))
    graph = render_ketten.belege_auffrischen(graph, manifeste, mess, sql_defs)
    bauen.ereignisse_einbauen(graph, ereignisse_ex.ereignisse_lesen(mess, hb.wurzel) if mess.ereignisse else [])
    _belegen(graph, mess, spaces, sql_defs)
    return graph, dict(Counter(p.art for p in punkte if p.art.endswith("_fehler")))


def _merken(ziel: Path, graph: Graph, fehler: Mapping[str, int]) -> None:
    """Karte mit ihren Fehlerpunkten ablegen und aeltere entfernen (auch halb geschriebene). Ein Fehler kostet nur
    einen Neubau."""
    try:
        graph.speichern(ziel, datetime.now().astimezone().isoformat(),
                        zusatz={"fehlerpunkte": dict(fehler)})
        for alt in ziel.parent.glob(f"{DATEI}*.json*"):
            if alt != ziel:
                alt.unlink(missing_ok=True)
    except OSError:
        pass


def neu_bauen(konfig: Konfig, e: AufbauEinstellung, hb: Hauptbaum) -> Bau:
    """Karte ohne Blick in den Zwischenspeicher am Hauptbaum bauen und ablegen. Wirft, wenn der Bau scheitert."""
    graph, fehler = _bauen(e, hb)
    _merken(_pfad(konfig, e, hb), graph, fehler)
    return _als_bau(graph, fehler, e, hb)


def _gemerkt(ziel: Path) -> tuple[Graph, dict[str, int]] | None:
    try:
        doc = json.loads(ziel.read_text(encoding="utf-8"))
        return Graph.aus_doc(doc), {str(art): int(n) for art, n in doc["fehlerpunkte"].items()}
    except Exception:  # noqa: BLE001 - fehlt oder unlesbar: neu bauen
        return None


def _grund(fehler: Exception) -> str:
    """Fehlertyp und Meldung in einer Zeile; erst schwaerzen, dann kuerzen (sonst bliebe ein halber Schluessel)."""
    text = " ".join(schwaerzen(str(fehler)).split())
    return f"{type(fehler).__name__}: {text[:MAX_GRUND]}" if text else type(fehler).__name__


def _karte_des_loops(konfig: Konfig, e: AufbauEinstellung) -> tuple[Graph, str]:
    """Wie `tick._Lauf._notizen`: Repo-Graph, mit den Symbolen des lokalen Vollgraphs, wenn er zum Stand passt. Der
    Hinweis nennt den aeusseren Commit, aus dem die Symbole stammen."""
    try:
        graph = Graph.laden(konfig.repo / GRAPH_JSON)
        commit = graph.commit_aussen
        stand = stand_laden(konfig)
        voll = vollgraph_laden(konfig, stand.vollgraph_kennung if stand else None)
        if voll is not None:
            graph, commit = mit_schlank(voll.graph, graph), voll.graph.commit_aussen
        _belegen(graph, konfig, [n for n in dict.fromkeys(e.spaces) if n in konfig.spaces],
                 sql_ex.sql_definitionen(konfig)[0])
    except Exception:  # noqa: BLE001 - ohne Karte entstehen die Seiten ohne gerechnete Teile
        return Graph(), KEINE_KARTE
    return graph, f"Stand des Loops {commit[:7]}"


def karte(konfig: Konfig, e: AufbauEinstellung, hb: Hauptbaum, *,
          melden: Callable[[str], None] | None = None) -> tuple[Graph, str]:
    """(Karte, Stand-Hinweis fuer die Seiten): `Hauptzweig <sha7>`, `Zweig <name> <sha7>` (Bezugszweig
    eingestellt), `HEAD <sha7>` (Repo ohne Hauptzweig der Gegenstelle) oder `Stand des Loops <sha7>`; nach
    einem teilweise gescheiterten Bau mit `, unvollständig`.

    Scheitert der Bau am Hauptbaum, gilt die Karte des Loops, ohne sie ein leerer Graph mit `KEINE_KARTE`; kein
    Fehler des Baus wird geworfen. `melden` bekommt je Aufruf hoechstens eine Zeile: den Grund des Rueckfalls oder die
    Fehlerpunkte der Karte (auch einer gemerkten)."""
    zeile: str | None = None
    ergebnis: tuple[Graph, str] | None = None
    if e.karte == "hauptzweig":
        try:
            gemerkt = _gemerkt(_pfad(konfig, e, hb))
            bau = _als_bau(*gemerkt, e, hb) if gemerkt is not None else neu_bauen(konfig, e, hb)
            ergebnis, zeile = (bau.graph, bau.hinweis), bau.meldung
        except Exception as fehler:  # noqa: BLE001 - jeder Fehler des Baus fuehrt auf die Karte des Loops
            zeile = f"Karte: Bau am Hauptbaum gescheitert, es gilt die Karte des Loops ({_grund(fehler)})"
    if zeile is not None and melden is not None:
        melden(zeile)
    return ergebnis if ergebnis is not None else _karte_des_loops(konfig, e)


def bau_noetig(konfig: Konfig, e: AufbauEinstellung, hb: Hauptbaum) -> bool:
    """Muesste `karte` fuer diesen Stand neu bauen?"""
    return e.karte == "hauptzweig" and not _pfad(konfig, e, hb).is_file()


# ---------- Messung ----------

def freier_speicher_mb() -> int | None:
    """Freier Arbeitsspeicher des Rechners in MB; None ausserhalb von Windows oder wenn er nicht lesbar ist."""
    if sys.platform != "win32":
        return None

    class _Stand(ctypes.Structure):  # MEMORYSTATUSEX
        _fields_ = [("laenge", ctypes.c_ulong), ("auslastung", ctypes.c_ulong), ("gesamt", ctypes.c_ulonglong),
                    ("frei", ctypes.c_ulonglong), ("_rest", ctypes.c_ulonglong * 5)]

    s = _Stand(laenge=ctypes.sizeof(_Stand))
    return int(s.frei // 2**20) if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(s)) else None


def speicher_spitze_mb() -> float | None:
    """Spitze des Arbeitsspeichers dieses Prozesses in MB; None, wenn sie nicht lesbar ist. Nicht aus
    `analyse.lauf`: dessen Import laedt numpy und igraph und verfaelschte die Messung."""
    try:
        if sys.platform != "win32":
            import resource

            spitze = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
            return round(spitze / (2**20 if sys.platform == "darwin" else 1024), 1)
        from ctypes import wintypes

        class _Zaehler(ctypes.Structure):  # PROCESS_MEMORY_COUNTERS
            _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                        ("PeakWorkingSetSize", ctypes.c_size_t), ("_rest", ctypes.c_size_t * 7)]

        z = _Zaehler(cb=ctypes.sizeof(_Zaehler))
        prozess = ctypes.WinDLL("kernel32").GetCurrentProcess
        prozess.restype = wintypes.HANDLE
        lesen = ctypes.WinDLL("psapi").GetProcessMemoryInfo
        lesen.argtypes = [wintypes.HANDLE, ctypes.POINTER(_Zaehler), wintypes.DWORD]
        lesen.restype = wintypes.BOOL
        return round(z.PeakWorkingSetSize / 2**20, 1) if lesen(prozess(), ctypes.byref(z), z.cb) else None
    except Exception:  # noqa: BLE001 - die uebrigen Messwerte gelten auch ohne
        return None
