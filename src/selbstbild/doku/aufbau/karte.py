"""Karte (Graph) fuer den Aufbau-Schritt, gebaut am Hauptbaum (Selbstdoku Stufe 1).

Derselbe Bau wie im Tick (`tick._Lauf._voll`): SQL-Definitionen, Manifeste, `bauen.graph_bauen`, Belegzeilen und
Ereignisse, aber aus dem Hauptbaum und nur fuer die Spaces des Aufbau-Schritts. Ketten, Dienste und die uebrigen Spaces
kommen aus dem im Hauptbaum committeten `docs/graph/graph.json` (so rekonstruiert auch der Loop ohne Vollgraph); fehlt
es, enthaelt die Karte nur die gebauten Spaces.

Die Karte liegt nur lokal: `aufbau-karte-<hash>.json` im lokalen Ordner des Loops. Der Hash deckt die Space-Liste, den
Commit jedes Repos, in dem einer dieser Spaces liegt, den Inhalt des Basis-Graphs und `KARTEN_FASSUNG`; andere Commits
im aeusseren Repo (auch die des Loops) bauen nicht neu. Es bleibt nur die zuletzt gebaute. Aufrufer halten die Sperre
des Loops.
"""

from __future__ import annotations

import ctypes
import hashlib
import json
import sys
from datetime import datetime
from pathlib import Path

from .. import bauen, korpus, render_ketten
from ..extraktoren import ereignisse as ereignisse_ex
from ..extraktoren import sql as sql_ex
from ..graph import Graph, mit_schlank
from ..konfig import Konfig
from ..schreibvorgang import GRAPH_JSON, SUBMODUL
from ..stand import lokaler_ordner, stand_laden, vollgraph_laden
from .einstellung import AufbauEinstellung
from .hauptbaum import Hauptbaum

__all__ = ["karte", "neu_bauen", "speicher_spitze_mb"]

DATEI = "aufbau-karte-"
KARTEN_FASSUNG = "1"  # von Hand erhoehen, wenn sich die Ausgabe der Extraktoren aendert
KEINE_KARTE = "keine Karte verfügbar"


def _repo_von(hb: Hauptbaum, space: str) -> str:
    """Innerstes Repo (repo-relativ, "" = aussen), in dem die Wurzel des Space liegt."""
    wurzel = hb.konfig.spaces[space].wurzel
    return max((r for r in hb.commits if r and f"{wurzel}/".startswith(f"{r}/")), key=len, default="")


def _pfad(konfig: Konfig, e: AufbauEinstellung, hb: Hauptbaum) -> Path:
    spaces = sorted(set(e.spaces))
    basis = hb.wurzel / GRAPH_JSON
    schluessel = json.dumps({
        "fassung": KARTEN_FASSUNG, "spaces": spaces,
        "commits": {r: hb.commits[r] for r in (_repo_von(hb, n) for n in spaces)},
        "basis": hashlib.sha256(basis.read_bytes()).hexdigest() if basis.is_file() else "fehlt",
    }, sort_keys=True)
    return lokaler_ordner(konfig) / f"{DATEI}{hashlib.sha256(schluessel.encode('utf-8')).hexdigest()[:12]}.json"


def _hinweis(e: AufbauEinstellung, hb: Hauptbaum) -> str:
    """Stand des Repos, in dem der erste Space liegt (ohne Space: aussen)."""
    repo = _repo_von(hb, e.spaces[0]) if e.spaces else ""
    return f"{'Hauptzweig' if hb.quelle.get(repo) == 'hauptzweig' else 'HEAD'} {hb.commits[repo][:7]}"


def _bauen(e: AufbauEinstellung, hb: Hauptbaum) -> Graph:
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
    graph, _ = bauen.graph_bauen(mess, spaces, basis, manifeste, sql_defs=sql_defs,
                                 commit_aussen=hb.commits[""], commit_sub=hb.commits.get(SUBMODUL, ""))
    graph = render_ketten.belege_auffrischen(graph, manifeste, mess, sql_defs)
    bauen.ereignisse_einbauen(graph, ereignisse_ex.ereignisse_lesen(mess, hb.wurzel) if mess.ereignisse else [])
    return graph


def _merken(ziel: Path, graph: Graph) -> None:
    """Karte ablegen und aeltere entfernen (auch halb geschriebene). Ein Fehler kostet nur einen Neubau."""
    try:
        graph.speichern(ziel, datetime.now().astimezone().isoformat())
        for alt in ziel.parent.glob(f"{DATEI}*.json*"):
            if alt != ziel:
                alt.unlink(missing_ok=True)
    except OSError:
        pass


def neu_bauen(konfig: Konfig, e: AufbauEinstellung, hb: Hauptbaum) -> tuple[Graph, str]:
    """Karte ohne Blick in den Zwischenspeicher am Hauptbaum bauen und ablegen. Wirft, wenn der Bau scheitert."""
    graph = _bauen(e, hb)
    _merken(_pfad(konfig, e, hb), graph)
    return graph, _hinweis(e, hb)


def _gemerkt(ziel: Path) -> Graph | None:
    try:
        return Graph.laden(ziel)
    except Exception:  # noqa: BLE001 - fehlt oder unlesbar: neu bauen
        return None


def _karte_des_loops(konfig: Konfig) -> tuple[Graph, str]:
    """Wie `tick._Lauf._notizen`: Repo-Graph, mit den Symbolen des lokalen Vollgraphs, wenn er zum Stand passt. Der
    Hinweis nennt den aeusseren Commit, aus dem die Symbole stammen."""
    try:
        graph = Graph.laden(konfig.repo / GRAPH_JSON)
        commit = graph.commit_aussen
        stand = stand_laden(konfig)
        voll = vollgraph_laden(konfig, stand.vollgraph_kennung if stand else None)
        if voll is not None:
            graph, commit = mit_schlank(voll.graph, graph), voll.graph.commit_aussen
    except Exception:  # noqa: BLE001 - ohne Karte entstehen die Seiten ohne gerechnete Teile
        return Graph(), KEINE_KARTE
    return graph, f"Stand des Loops {commit[:7]}"


def karte(konfig: Konfig, e: AufbauEinstellung, hb: Hauptbaum) -> tuple[Graph, str]:
    """(Karte, Stand-Hinweis fuer die Seiten): `Hauptzweig <sha7>`, `HEAD <sha7>` (Repo ohne Hauptzweig der
    Gegenstelle) oder `Stand des Loops <sha7>`. Wirft nie: scheitert der Bau am Hauptbaum, gilt die Karte des Loops,
    ohne sie ein leerer Graph mit `KEINE_KARTE`."""
    if e.karte == "hauptzweig":
        try:
            graph = _gemerkt(_pfad(konfig, e, hb))
            return (graph, _hinweis(e, hb)) if graph is not None else neu_bauen(konfig, e, hb)
        except Exception:  # noqa: BLE001 - jeder Fehler des Baus fuehrt auf die Karte des Loops
            pass
    return _karte_des_loops(konfig)


# ---------- Messung ----------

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
