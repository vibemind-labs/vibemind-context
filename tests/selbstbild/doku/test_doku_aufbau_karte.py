"""Selbstdoku Stufe 1, Task 3: Karte am Hauptzweig, Zwischenspeicher, Rueckfall auf die Karte des Loops, Messbefehl.
Dieselben kleinen Git-Repos wie in Task 2 (aussen -> sub, `sub` auf einem Arbeitszweig)."""
from __future__ import annotations

import dataclasses
import json
import sys
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from test_doku_aufbau_hauptbaum import (JETZT, Repos, _commit, _git, _neu, _sha, repos,  # noqa: F401  (Fixture `repos`)
                                       zweig_anlegen)

from selbstbild.doku import __main__ as cli
from selbstbild.doku import bauen, korpus, stand
from selbstbild.doku.aufbau import karte as karte_modul
from selbstbild.doku.aufbau.einstellung import AufbauEinstellung, einstellung
from selbstbild.doku.aufbau.hauptbaum import Hauptbaum, bereitstellen
from selbstbild.doku.aufbau.karte import karte
from selbstbild.doku.graph import Graph, Kante, Knoten, kante_id
from selbstbild.doku.konfig import Konfig

DIENST = "def helfer():\n    return 1\n\n\ndef start():\n    return helfer()\n"


def _einst(konfig: Konfig, **neu: Any) -> AufbauEinstellung:
    return dataclasses.replace(einstellung(konfig), **{"spaces": ("a",), "karte": "hauptzweig", **neu})


def _hb(r: Repos) -> Hauptbaum:
    return bereitstellen(r.konfig, jetzt=JETZT)


def _dateien(g: Graph) -> set[str]:
    return {k.datei for k in g.knoten.values() if k.datei}


def _speicher(konfig: Konfig) -> list[str]:
    return sorted(p.name for p in stand.lokaler_ordner(konfig).glob("aufbau-karte-*"))


def _loop_graph(r: Repos, commit: str = "c" * 40) -> Graph:
    """Schlanker Graph des Loops, wie er im echten Checkout liegt."""
    g = Graph(commit_aussen=commit)
    g.knoten_hinzu(Knoten("space:a", "space", "a", space="a"))
    g.speichern(r.aussen / "docs" / "graph" / "graph.json", "2026-12-27T00:00:00+00:00")
    return g


@pytest.fixture
def welt(repos: Repos) -> Repos:  # noqa: F811
    """`origin/main` von `sub` bekommt dienst.py; der Arbeitszweig bleibt ohne sie und hat neu.py."""
    _commit(repos.gegenstelle, "dienst.py", DIENST)
    _commit(repos.sub, "neu.py", "def neu():\n    return 2\n")
    _commit(repos.aussen, "config/dienste.yaml", "dienste: {}\n")  # ohne Register waere jede Karte unvollstaendig
    return dataclasses.replace(repos, sha_origin_main=_sha(repos.gegenstelle))


@pytest.fixture
def bauten(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """Zaehlt die echten Graph-Bauten (je Bau die Space-Liste)."""
    echt: Callable[..., Any] = bauen.graph_bauen
    aufrufe: list[list[str]] = []

    def gezaehlt(konfig: Konfig, spaces: list[str], *a: Any, **kw: Any) -> Any:
        aufrufe.append(list(spaces))
        return echt(konfig, spaces, *a, **kw)

    monkeypatch.setattr(bauen, "graph_bauen", gezaehlt)
    return aufrufe


@pytest.fixture
def bau_kaputt(monkeypatch: pytest.MonkeyPatch) -> None:
    def wirft(*_: Any, **__: Any) -> Any:
        raise bauen.BauFehler("kaputt")

    monkeypatch.setattr(bauen, "graph_bauen", wirft)


@pytest.fixture
def extraktor_kaputt(monkeypatch: pytest.MonkeyPatch) -> None:
    """Zwei Extraktoren werfen im echten `graph_bauen`; der Bau laeuft weiter und meldet Pruefpunkte."""
    def wirft(*_: Any, **__: Any) -> Any:
        raise RuntimeError("Extraktor")

    monkeypatch.setattr(bauen.routen, "routen_extrahieren", wirft)
    monkeypatch.setattr(bauen.mcp_werkzeuge, "mcp_werkzeuge", wirft)
    monkeypatch.setattr(bauen.compose_ex, "compose_lesen", wirft)


FEHLERZEILE = "Karte: 3 Fehlerpunkt(e) beim Bau (compose_fehler, extraktor_fehler) – unvollständig"


# ---------- Karte am Hauptzweig ----------

def test_karte_am_hauptbaum_kennt_nur_dateien_des_hauptzweigs(welt):
    hb = _hb(welt)
    graph, hinweis = karte(welt.konfig, _einst(welt.konfig), hb)
    assert "sub/dienst.py" in _dateien(graph) and "sub/neu.py" not in _dateien(graph)
    assert [d for d in _dateien(graph) if not (hb.wurzel / d).exists()] == []
    assert any(k.art == "ruft_auf" for k in graph.kanten.values())
    assert hinweis == f"Hauptzweig {welt.sha_origin_main[:7]}"
    assert graph.commit_aussen == _sha(welt.aussen)


def _unbelegtes(repo: Path) -> dict[str, str]:
    return {"summe.py": "class Summe:\n    def update(self): ...\n",
            "seite.py": "from starlette.routing import Route\nLOG = 'sales.invalid'\n\n\n"
                        "def f(d):\n    d.update()\n\n\nroutes = [Route('/x', f)]\n"}


def _arten(g: Graph) -> set[tuple[str, str]]:
    return {(k.art, k.nach) for k in g.kanten.values() if k.art in ("ruft_auf", "liest_schreibt", "definiert_route")}


def test_karte_zeigt_nur_belegtes_und_kennt_routenlisten(welt):
    for name, text in _unbelegtes(welt.gegenstelle).items():
        _commit(welt.gegenstelle, name, text)
    graph, _ = karte(welt.konfig, _einst(welt.konfig), _hb(welt))
    assert _arten(graph) == {("ruft_auf", "symbol:a:dienst.helfer"), ("definiert_route", "route:GET /x@a")}


def test_auch_die_karte_des_loops_zeigt_nur_belegtes(welt):
    for name, text in _unbelegtes(welt.sub).items():
        _commit(welt.sub, name, text)
    voll = bauen.graph_bauen(welt.konfig, ["a"], None, {"a": korpus.manifest_bauen(
        welt.konfig.spaces["a"], welt.konfig, "d" * 40)}, sql_defs={}, commit_aussen="d" * 40, commit_sub="")[0]
    assert len(_arten(voll)) == 2
    voll.speichern(welt.aussen / "docs" / "graph" / "graph.json", "x")
    graph, hinweis = karte(welt.konfig, _einst(welt.konfig, karte="loop"), _hb(welt))
    assert hinweis.startswith("Stand des Loops ") and _arten(graph) == {("definiert_route", "route:GET /x@a")}


def test_hinweis_nennt_head_ohne_hauptzweig(welt):
    _git(welt.sub, "remote", "set-head", "origin", "-d")
    hb = _hb(welt)
    assert hb.quelle["sub"] == "head"
    assert karte(welt.konfig, _einst(welt.konfig), hb)[1] == f"HEAD {_sha(welt.sub)[:7]}"


def test_ketten_und_ereignisse_kommen_aus_dem_hauptbaum(welt):
    """Wie beim Loop: Hops aus dem committeten docs/graph/graph.json, Ereignisse frisch gelesen."""
    basis = Graph()
    for name in ("a", "b"):
        basis.knoten_hinzu(Knoten(f"space:{name}", "space", name, space=name))
    hop = kante_id("hop", "space:a", "space:b", "K1", 1)
    basis.kante_hinzu(Kante(hop, "hop", "space:a", "space:b", "seed", attribute={"kette": "K1", "nr": 1}))
    basis.speichern(welt.aussen / "docs" / "graph" / "graph.json", "x")
    _commit(welt.aussen, "reg.yml", "spaces:\n  a:\n    events:\n      a.start: {tool: starten}\n")
    _git(welt.aussen, "add", "docs")
    _git(welt.aussen, "commit", "-q", "-m", "graph")
    konfig = dataclasses.replace(
        welt.konfig, ereignisse=({"yaml": "reg.yml", "pfad": "spaces.*.events", "werkzeug": "tool"},))
    graph, _ = karte(konfig, _einst(konfig), bereitstellen(konfig, jetzt=JETZT))
    assert hop in graph.kanten and "ereignis:a:a.start" in graph.knoten


# ---------- Zwischenspeicher ----------

def test_zweiter_aufruf_gleicher_commits_baut_nicht_neu(welt, bauten):
    e, hb = _einst(welt.konfig), _hb(welt)
    erst, h1 = karte(welt.konfig, e, hb)
    zweit, h2 = karte(welt.konfig, e, hb)
    assert bauten == [["a"]]
    assert erst.digest() == zweit.digest() and h1 == h2
    assert len(_speicher(welt.konfig)) == 1


def test_commit_aussen_ohne_neuen_basis_graph_baut_nicht_neu(welt, bauten):
    """Die Commits des Loops im aeusseren Repo betreffen den Space nicht."""
    e, hb = _einst(welt.konfig), _hb(welt)
    karte(welt.konfig, e, hb)
    _commit(welt.aussen, "README.md", "neu\n")
    hb2 = _hb(welt)
    assert hb2.commits[""] != hb.commits[""] and hb2.commits["sub"] == hb.commits["sub"]
    assert karte(welt.konfig, e, hb2)[1] == f"Hauptzweig {welt.sha_origin_main[:7]}"
    assert bauten == [["a"]]


def test_neuer_basis_graph_baut_neu(welt, bauten):
    """Neue Ketten-Hops kommen an, auch wenn sich am Space nichts aendert; fehlend zaehlt als eigener Stand."""
    e = _einst(welt.konfig)
    karte(welt.konfig, e, _hb(welt))
    for commit in ("c" * 40, "d" * 40):
        _loop_graph(welt, commit)
        _git(welt.aussen, "add", "docs")
        _git(welt.aussen, "commit", "-q", "-m", "graph")
        karte(welt.konfig, e, _hb(welt))
    assert len(bauten) == 3 and len(_speicher(welt.konfig)) == 1


def test_neuer_commit_im_repo_des_space_baut_neu_und_ersetzt_die_alte_datei(welt, bauten):
    e = _einst(welt.konfig)
    karte(welt.konfig, e, _hb(welt))
    alt = _speicher(welt.konfig)
    neu = _commit(welt.gegenstelle, "zweit.py", "def zweit():\n    return 3\n")
    graph, hinweis = karte(welt.konfig, e, bereitstellen(welt.konfig, jetzt=JETZT + timedelta(minutes=31)))
    assert len(bauten) == 2 and "sub/zweit.py" in _dateien(graph) and hinweis == f"Hauptzweig {neu[:7]}"
    assert len(_speicher(welt.konfig)) == 1 and _speicher(welt.konfig) != alt


def test_neue_fassung_der_extraktoren_baut_neu(welt, bauten, monkeypatch):
    e, hb = _einst(welt.konfig), _hb(welt)
    karte(welt.konfig, e, hb)
    assert karte_modul.KARTEN_FASSUNG == "3"
    monkeypatch.setattr(karte_modul, "KARTEN_FASSUNG", "4")
    karte(welt.konfig, e, hb)
    assert len(bauten) == 2


def test_anderes_python_baut_neu(welt, bauten, monkeypatch):
    """`ast` liest je Version andere Dateien (f-Strings nach PEP 701 erst ab 3.12)."""
    e, hb = _einst(welt.konfig), _hb(welt)
    karte(welt.konfig, e, hb)
    assert karte_modul.PYTHON == f"{sys.version_info[0]}.{sys.version_info[1]}"
    monkeypatch.setattr(karte_modul, "PYTHON", "9.9")
    karte(welt.konfig, e, hb)
    assert len(bauten) == 2


def test_andere_space_liste_ist_eine_andere_karte(welt, bauten):
    konfig = dataclasses.replace(welt.konfig, spaces={
        **welt.konfig.spaces, "b": dataclasses.replace(welt.konfig.spaces["a"], name="b")})
    hb = bereitstellen(konfig, jetzt=JETZT)
    karte(konfig, _einst(konfig), hb)
    karte(konfig, _einst(konfig, spaces=("b", "a")), hb)
    karte(konfig, _einst(konfig, spaces=("a", "b")), hb)  # Reihenfolge zaehlt nicht
    assert bauten == [["a"], ["a", "b"]]


def test_kaputte_zwischendatei_wird_neu_gebaut(welt, bauten):
    e, hb = _einst(welt.konfig), _hb(welt)
    karte(welt.konfig, e, hb)
    (stand.lokaler_ordner(welt.konfig) / _speicher(welt.konfig)[0]).write_text("kaputt", encoding="utf-8")
    graph, hinweis = karte(welt.konfig, e, hb)
    assert len(bauten) == 2 and hinweis.startswith("Hauptzweig ") and "sub/dienst.py" in _dateien(graph)


def test_nicht_speicherbare_karte_gilt_trotzdem(welt, monkeypatch):
    def voll(*_: Any, **__: Any) -> None:
        raise OSError("Platte voll")

    hb = _hb(welt)
    monkeypatch.setattr(Graph, "speichern", voll)
    graph, hinweis = karte(welt.konfig, _einst(welt.konfig), hb)
    assert hinweis.startswith("Hauptzweig ") and "sub/dienst.py" in _dateien(graph)


# ---------- Rueckfall ----------

def test_bau_scheitert_faellt_auf_loop_karte_zurueck(welt, bau_kaputt):
    loop = _loop_graph(welt)
    graph, hinweis = karte(welt.konfig, _einst(welt.konfig), _hb(welt))
    assert hinweis == "Stand des Loops ccccccc" and graph.digest() == loop.digest()
    assert _speicher(welt.konfig) == []


def test_unbekannter_space_faellt_auf_loop_karte_zurueck(welt):
    _loop_graph(welt)
    assert karte(welt.konfig, _einst(welt.konfig, spaces=("fehlt",)), _hb(welt))[1] == "Stand des Loops ccccccc"


def test_loop_karte_nimmt_den_passenden_vollgraph(welt, bauten):
    """`karte: loop` baut nichts; Symbole und Stand kommen aus dem lokalen Vollgraph, wenn er zum Stand passt."""
    _loop_graph(welt)
    voll = Graph(commit_aussen="d" * 40)
    voll.knoten_hinzu(Knoten("modul:sub/lib.py", "modul", "lib", space="a", datei="sub/lib.py"))
    kennung = stand.vollgraph_kennung("d" * 40, None, "L1")
    stand.vollgraph_schreiben(welt.konfig, voll, "x", kennung=kennung)
    stand.stand_schreiben(welt.konfig, stand.Stand(vollgraph_kennung=kennung))
    graph, hinweis = karte(welt.konfig, _einst(welt.konfig, karte="loop"), _hb(welt))
    assert set(graph.knoten) == {"modul:sub/lib.py", "space:a"} and hinweis == "Stand des Loops ddddddd"
    assert bauten == []


@pytest.mark.parametrize("inhalt", [None, "kaputt"])
def test_ohne_jede_karte_leerer_graph_mit_hinweis(welt, bau_kaputt, inhalt):
    if inhalt is not None:
        (welt.aussen / "docs" / "graph").mkdir(parents=True)
        (welt.aussen / "docs" / "graph" / "graph.json").write_text(inhalt, encoding="utf-8")
    graph, hinweis = karte(welt.konfig, _einst(welt.konfig), _hb(welt))
    assert not graph.knoten and not graph.kanten and hinweis == "keine Karte verfügbar"


# ---------- Meldungen ----------

def test_vollstaendige_karte_meldet_nichts(welt):
    zeilen: list[str] = []
    e, hb = _einst(welt.konfig), _hb(welt)
    for _ in range(2):  # gebaut, dann gemerkt
        karte(welt.konfig, e, hb, melden=zeilen.append)
    assert zeilen == []


def test_gescheiterter_bau_meldet_typ_und_gekuerzten_text(welt, monkeypatch):
    geheim = "ghp_" + "a" * 36

    def wirft(*_: Any, **__: Any) -> Any:
        # der Schluessel liegt auf der Kuerzungsgrenze: erst schwaerzen, dann kuerzen
        raise ValueError("kaputte\nZeile " + "x" * 165 + " " + geheim + " " + "y" * 300)

    monkeypatch.setattr(bauen, "graph_bauen", wirft)
    _loop_graph(welt)
    zeilen: list[str] = []
    assert karte(welt.konfig, _einst(welt.konfig), _hb(welt), melden=zeilen.append)[1] == "Stand des Loops ccccccc"
    assert len(zeilen) == 1 and "\n" not in zeilen[0]
    assert "ValueError: kaputte Zeile xxx" in zeilen[0] and "ghp_" not in zeilen[0] and "yyy" not in zeilen[0]
    assert len(zeilen[0]) < 300


def test_teilweise_gescheiterter_bau_wird_gemeldet_auch_aus_dem_speicher(welt, bauten, extraktor_kaputt):
    e, hb = _einst(welt.konfig), _hb(welt)
    erwartet = f"Hauptzweig {welt.sha_origin_main[:7]}, unvollständig"
    for _ in range(2):
        zeilen: list[str] = []
        graph, hinweis = karte(welt.konfig, e, hb, melden=zeilen.append)
        assert zeilen == [FEHLERZEILE] and hinweis == erwartet and "sub/dienst.py" in _dateien(graph)
    assert bauten == [["a"]]


# ---------- Messbefehl ----------

def _messen(r: Repos, *mehr: str) -> int:
    return cli.main(["aufbau", "--konfig", str(r.aussen / "config" / "doku_loop.yaml"), "--graph-messen", *mehr],
                    werkzeuge={"jetzt": lambda: JETZT})


def test_graph_messen_gibt_json(welt, bauten, capsys):
    assert _messen(welt, "--spaces", "a") == 0
    assert _messen(welt, "--spaces", "a") == 0  # misst immer einen frischen Bau
    zeilen = capsys.readouterr().out
    daten, ende = json.JSONDecoder().raw_decode(zeilen)
    assert json.loads(zeilen[ende:]).keys() == daten.keys() == {
        "dauer_s", "speicher_mb", "knoten", "kanten", "stand", "fehlerpunkte"}
    assert daten["fehlerpunkte"] == 0
    assert daten["dauer_s"] >= 0 and daten["speicher_mb"] > 1
    assert daten["knoten"] > 0 and daten["kanten"] > 0
    assert daten["stand"] == f"Hauptzweig {welt.sha_origin_main[:7]}"
    assert len(bauten) == 2
    assert not (stand.lokaler_ordner(welt.konfig) / stand.SPERRE_DATEI).exists()


def test_graph_messen_zeigt_fehlerpunkte(welt, extraktor_kaputt, capsys):
    assert _messen(welt, "--spaces", "a") == 0
    aus = capsys.readouterr()
    daten = json.loads(aus.out)
    assert daten["fehlerpunkte"] == 3 and daten["stand"].endswith(", unvollständig")
    assert FEHLERZEILE in aus.err


def test_graph_messen_ohne_lesbaren_speicher_ist_null(welt, monkeypatch, capsys):
    monkeypatch.setattr(karte_modul, "speicher_spitze_mb", lambda: None)
    assert _messen(welt, "--spaces", "a") == 0
    assert json.loads(capsys.readouterr().out)["speicher_mb"] is None


def test_graph_messen_bei_belegter_sperre_exit_2(welt, bauten, capsys):
    with stand.sperre(stand.lokaler_ordner(welt.konfig)) as frei:
        assert frei and _messen(welt, "--spaces", "a") == 2
    aus = capsys.readouterr()
    assert aus.out == "" and "Sperre" in aus.err and bauten == []


def test_graph_messen_misst_nie_die_karte_des_loops(welt, bau_kaputt, capsys):
    _loop_graph(welt)
    assert _messen(welt, "--spaces", "a") == 1
    aus = capsys.readouterr()
    assert aus.out == "" and "BauFehler" in aus.err


@pytest.mark.parametrize("mehr", [(), ("--spaces", " , "), ("--spaces", "a,fehlt")])
def test_graph_messen_ohne_gueltige_spaces_exit_2(welt, bauten, capsys, mehr):
    assert _messen(welt, *mehr) == 2
    aus = capsys.readouterr()
    assert aus.out == "" and "Konfigfehler" in aus.err and bauten == []


def test_aufbau_ohne_modus_ist_ein_aufruffehler(welt, capsys):
    with pytest.raises(SystemExit):
        cli.main(["aufbau", str(welt.aussen)])
    assert "--graph-messen" in capsys.readouterr().err


def test_speicher_spitze_ist_lesbar():
    wert = karte_modul.speicher_spitze_mb()
    assert wert is not None and 1 < wert < 1024 * 1024


# ---------- Bezugszweig je Repo (Task 2b) ----------

def test_hinweis_nennt_zweig(welt, bauten):
    sha = zweig_anlegen(welt)
    e = _einst(welt.konfig)
    assert karte(welt.konfig, e, _hb(welt))[1] == f"Hauptzweig {welt.sha_origin_main[:7]}"
    hb = bereitstellen(welt.konfig, jetzt=JETZT, zweige={"sub": "feat/x"})
    for _ in range(2):  # gebaut, dann gemerkt
        graph, hinweis = karte(welt.konfig, e, hb)
        assert hinweis == f"Zweig feat/x {sha[:7]}" and "sub/zweig_a.py" in _dateien(graph)
    assert len(bauten) == 2  # anderer Commit im Repo des Space: neue Karte


def test_hinweis_mit_zweig_behaelt_unvollstaendig(welt, extraktor_kaputt):
    sha = zweig_anlegen(welt)
    hb = bereitstellen(welt.konfig, jetzt=JETZT, zweige={"sub": "feat/x"})
    assert karte(welt.konfig, _einst(welt.konfig), hb)[1] == f"Zweig feat/x {sha[:7]}, unvollständig"


def test_hinweis_nur_beim_repo_des_ersten_space(welt):
    """Eine Einstellung fuer ein anderes Repo (hier aussen) aendert den Hinweis nicht."""
    _git(welt.aussen, "update-ref", "refs/remotes/origin/feat/y", "HEAD")
    hb = bereitstellen(welt.konfig, jetzt=JETZT, zweige={"": "feat/y"})
    assert hb.zweige == (("", "feat/y"),)
    assert karte(welt.konfig, _einst(welt.konfig), hb)[1] == f"Hauptzweig {welt.sha_origin_main[:7]}"


def test_cli_zweig_option(welt, capsys):
    sha = zweig_anlegen(welt)
    assert _messen(welt, "--spaces", "a", "--zweig", "sub=feat/x") == 0
    daten = json.loads(capsys.readouterr().out)
    assert daten["stand"] == f"Zweig feat/x {sha[:7]}"
    assert daten.keys() == {"dauer_s", "speicher_mb", "knoten", "kanten", "stand", "fehlerpunkte"}


def test_cli_zweig_ersetzt_die_regeldatei(welt, capsys):
    datei = welt.aussen / "config" / "doku_loop.yaml"
    with datei.open("a", encoding="utf-8") as f:
        f.write("aufbau: {zweige: {sub: feat/x}}\n")
    zweig_anlegen(welt)
    zweig_anlegen(welt, "feat/y")
    assert _messen(welt, "--spaces", "a") == 0
    assert json.loads(capsys.readouterr().out)["stand"].startswith("Zweig feat/x ")
    assert _messen(welt, "--spaces", "a", "--zweig", "sub=feat/y") == 0
    assert json.loads(capsys.readouterr().out)["stand"].startswith("Zweig feat/y ")


@pytest.mark.parametrize("mehr", [("kaputt",), ("sub=",), ("sub=-x",), ("../x=main",), ("sub=a", "sub=b")])
def test_cli_ungueltiger_zweig_exit_2(welt, bauten, capsys, mehr):
    assert _messen(welt, "--spaces", "a", *(f"--zweig={z}" for z in mehr)) == 2
    aus = capsys.readouterr()
    assert aus.out == "" and "--zweig" in aus.err and bauten == []


@pytest.mark.parametrize("zweig", ["sub=feat/gibt-es-nicht", "sbu=main", "=main"])
def test_cli_zweig_ohne_ziel_ist_ein_fehler(welt, bauten, capsys, zweig):
    assert _messen(welt, "--spaces", "a", "--zweig", zweig) == 1
    aus = capsys.readouterr()
    assert aus.out == "" and "MessbaumFehler" in aus.err and bauten == []


# ---------- Repos unterhalb der Space-Wurzel im Schluessel (Nachtrag Task 2b) ----------

@pytest.fixture
def innen(welt: Repos, tmp_path: Path) -> Path:
    """Gegenstelle von `sub/innen`, einem Submodul innerhalb des Space `a`; `feat/i` hat eine Datei mehr."""
    gegenstelle = _neu(tmp_path / "q_innen", "i.py", DIENST)
    _git(gegenstelle, "checkout", "-q", "-b", "feat/i")
    _commit(gegenstelle, "nur_zweig.py", DIENST)
    _git(gegenstelle, "checkout", "-q", "main")
    _git(welt.sub, "submodule", "add", "-q", str(gegenstelle), "innen")
    _git(welt.sub, "commit", "-q", "-m", "innen")
    return gegenstelle


def test_karte_mit_zweig_im_space_gilt_nicht_ohne_die_einstellung(welt, innen, bauten):
    e = _einst(welt.konfig)
    mit = bereitstellen(welt.konfig, jetzt=JETZT, zweige={"sub/innen": "feat/i"})
    assert "sub/innen/nur_zweig.py" in _dateien(karte(welt.konfig, e, mit)[0])
    dateien = _dateien(karte(welt.konfig, e, _hb(welt))[0])
    assert "sub/innen/i.py" in dateien and "sub/innen/nur_zweig.py" not in dateien
    assert len(bauten) == 2


def test_neuer_commit_im_submodul_des_space_baut_neu(welt, innen, bauten):
    e = _einst(welt.konfig)
    karte(welt.konfig, e, _hb(welt))
    karte(welt.konfig, e, _hb(welt))
    assert len(bauten) == 1
    _commit(innen, "frisch.py", DIENST)
    hb = bereitstellen(welt.konfig, jetzt=JETZT + timedelta(minutes=31))
    assert "sub/innen/frisch.py" in _dateien(karte(welt.konfig, e, hb)[0]) and len(bauten) == 2


def test_schluessel_nennt_nur_repos_und_zweige_des_space(welt, innen):
    """Auch bei gleichen Commits ist eine Einstellung im Space eine andere Karte; eine ausserhalb nicht."""
    e, hb = _einst(welt.konfig), _hb(welt)

    def pfad(*zweige: tuple[str, str]) -> Path:
        return karte_modul._pfad(welt.konfig, e, dataclasses.replace(hb, zweige=zweige))

    assert pfad(("", "feat/y")) == pfad()
    assert len({pfad(), pfad(("sub", "main")), pfad(("sub/innen", "main"))}) == 3
    fremd = dataclasses.replace(hb, commits={**hb.commits, "sub2": "a" * 40, "": "b" * 40})
    assert karte_modul._pfad(welt.konfig, e, fremd) == pfad()


def test_andere_ausschluesse_oder_wurzeln_sind_eine_andere_karte(welt, bauten):
    konfig, hb = welt.konfig, _hb(welt)
    e = _einst(konfig)
    karte(konfig, e, hb)
    enger = dataclasses.replace(hb, konfig=dataclasses.replace(hb.konfig, ausschluss_pfade=frozenset({"sub/weg"})))
    karte(konfig, e, enger)
    assert len(bauten) == 2
